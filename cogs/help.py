import discord
from discord.ext import commands

import config
from config import required_permission
from qol_rules import help_matches
from utils import has_perm


# Income is any command that gives the player money.
# LOCKED ORDER for the main help. Sections always appear in this order, and commands inside each section are listed
# smallest to biggest (by length of the name). Any new command is placed by these rules automatically. Every section
# must be one of these names. Anything else is filed under Other. Don't reorder this list or add sections without
# changing it on purpose.
SECTION_ORDER = ["Bank", "Income", "Games", "PvP", "Gambling", "Pets", "Trading", "Other"]
assert SECTION_ORDER[-1] == "Other"
INCOME_COMMANDS = {"work", "daily", "exploration", "adventure", "crime", "slut", "rob", "collect", "dig", "fish", "hunt"}
# Commands that go in a different section from their cog
COMMAND_SECTION = {"wish": "Pets", "unwish": "Pets", "wishlist": "Pets", "quit": "Other", "all": "Income", "protoporpos": "PvP"}
HIDDEN_FROM_HELP = {"help"}
COG_SECTION = {
    "Bank": "Bank", "Economy": "Bank",
    "Games": "Games", "QuitGame": "Games",
    "PvP": "PvP", "PvPGames": "PvP",
    "Casino": "Gambling", "Arcade": "Gambling",
    "Pets": "Pets", "Race": "Pets", "Spawns": "Pets", "EternalMerchant": "Pets",
    "Trading": "Trading", "ExclusiveMarket": "Trading", "Wishlist": "Trading",
    "Shop": "Other", "Repair": "Other", "Info": "Other", "Help": "Other", "LogChannels": "Other", "ChannelLock": "Other",
    "Aliases": "Other", "Autosave": "Other", "Cooldown": "Other", "Prefix": "Other", "Admin": "Other",
    "Invites": "Other", "Insights": "Other", "Bounties": "Other",
}
STAFF_PERMS = ("Administrator",)
# Referee help groups each staff command under its command group (by its first word)
REFEREE_SECTION = {
    "incomechannel": "Economy", "incomemessage": "Economy", "add": "Economy", "remove": "Economy", "set": "Economy", "maximum": "Economy", "income": "Economy",
    "rate": "Economy", "money": "Economy", "economy": "Economy", "chatmoney": "Economy", "robimmunity": "Economy",
    "pet": "Pets", "eternalmerchant": "Pets",
    "shop": "Shop",
    "banmatch": "BAN match", "payrule": "Pay limit",
    "exclusive": "Market", "stall": "Market",
    "prefix": "Server", "alias": "Server", "cooldown": "Server", "cooldowns": "Server", "log": "Server",
    "clean": "Server", "autosave": "Server", "permit": "Server", "reset": "Server",
    "forcequit": "Moderation", "invitereward": "Server", "invitelog": "Server", "announce": "Server", "undo": "Economy", "bountyboard": "Server", "servergoal": "Server", "event": "Server", "lock": "Server", "unlock": "Server", "block": "Server", "unblock": "Server", "blocked": "Server",
}


def cap(text: str) -> str:
    """Capitalise the first letter, leave the rest as it is."""
    return text[:1].upper() + text[1:]


def section_for(cog_name: str, command_name: str) -> str:
    top = command_name.split()[0]
    if top in COMMAND_SECTION:
        return COMMAND_SECTION[top]
    if top in INCOME_COMMANDS:
        return "Income"
    return COG_SECTION.get(cog_name, "Other")


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="help", description="List all commands, or search them: ,help poker", fallback="view")
    @commands.guild_only()
    async def show_help(self, ctx: commands.Context, *, query: str = ""):
        p = self.bot.db.prefix(ctx.guild.id)
        if query.strip():
            return await self.send_search(ctx, p, query.strip())
        sections: dict[str, list[str]] = {}
        for name, cog in self.bot.cogs.items():
            # leaf commands and groups that can be used on their own (e.g. "shop"), with their full spaced name
            names = [c.qualified_name for c in cog.walk_commands()
                     if not c.hidden and required_permission(c.qualified_name) is None
                     and not c.qualified_name.startswith("referee") and c.qualified_name not in HIDDEN_FROM_HELP
                     and (not isinstance(c, commands.Group) or getattr(c, "fallback", None))]
            for n in names:
                sections.setdefault(section_for(name, n), []).append(n)

        total = sum(len(v) for v in sections.values())
        embed = discord.Embed(title="Command reference", colour=discord.Colour.dark_gold(),
                              description=(f"Put `{p}` before a command, for example `{cap(config.HELP_EXAMPLE)}`.\n"
                                           f"For how a game or command works, use "
                                           f"`{p}{cap('info')} <name>`."))
        # locked: fixed section order, and any section that isn't in SECTION_ORDER goes into Other
        for stray in [s for s in sections if s not in SECTION_ORDER]:
            sections.setdefault("Other", []).extend(sections.pop(stray))
        for section in SECTION_ORDER:
            if section not in sections:
                continue
            # commands inside each section: smallest to biggest
            names = sorted(sections[section], key=lambda n: (len(n), n))
            items = [f"`{cap(n)}`" for n in names if n != "all"]
            if "all" in names:                  # the bulk-income command always sits last, and stands out
                items.append("⭐ **`All`** ⭐")
            embed.add_field(name=section, inline=False, value=" · ".join(items))
        footer = f"{total} commands"
        if any(has_perm(ctx.author, perm) for perm in STAFF_PERMS):
            footer += f" • Staff commands: {p}referee help"
        embed.set_footer(text=footer)
        await ctx.send(embed=embed)

    async def send_search(self, ctx: commands.Context, p: str, query: str):
        """,help <words>: every command whose name or description has all those words. Staff commands stay hidden."""
        found = []
        for c in self.bot.walk_commands():
            if c.hidden or required_permission(c.qualified_name) is not None or c.qualified_name.startswith("referee"):
                continue
            if isinstance(c, commands.Group) and not getattr(c, "fallback", None):
                continue
            if help_matches(query, c.qualified_name, c.description or c.short_doc or ""):
                found.append(c)
        if not found:
            return await ctx.send(f"No command matches **{query}**. Try `{p}help` for the full list.", ephemeral=False)
        found.sort(key=lambda c: c.qualified_name)
        lines = [f"`{p}{c.qualified_name}`: {c.description or c.short_doc or ''}" for c in found[:20]]
        more = f"\n-# {len(found) - 20} more matches. Try more words." if len(found) > 20 else ""
        embed = discord.Embed(title=f"Commands matching “{query}”", colour=discord.Colour.dark_gold(),
                              description="\n".join(lines) + more)
        await ctx.send(embed=embed)

    @commands.hybrid_group(name="referee", description="Commands that need special permissions")
    @commands.guild_only()
    async def referee(self, ctx: commands.Context):
        await self.send_referee(ctx)

    @referee.command(name="help", description="Commands that need special permissions")
    @commands.guild_only()
    async def help_referee(self, ctx: commands.Context):
        await self.send_referee(ctx)

    async def send_referee(self, ctx: commands.Context):
        by_section: dict[str, list[str]] = {}
        for c in sorted(self.bot.walk_commands(), key=lambda c: c.qualified_name):
            perm = required_permission(c.qualified_name)
            if perm and has_perm(ctx.author, perm) and (not isinstance(c, commands.Group) or getattr(c, "fallback", None)):
                section = REFEREE_SECTION.get(c.qualified_name.split()[0], "Other")
                by_section.setdefault(section, []).append(
                    f"`/{cap(c.qualified_name)}`: {cap(c.description or c.short_doc or '')}")
        if not by_section:
            return await ctx.send("Referee help lists staff commands, and you don't have the permission for any of them "
                                  "(Administrator).", ephemeral=False)
        # Discord caps all the text in one message's components at 4000 characters, so the list is packed into
        # pages that each stay well under that. Every page is a separate message.
        LIMIT = 3600
        intro = ("## Referee help: staff commands\nThese need special permissions, so they aren't in the main help list. "
                 "Use the prefix or `/`, e.g. `,Add money role @Members 500`.")
        # 1. split every section into small text blocks (under about 1500 characters each)
        blocks: list[str] = []
        # sections run from the fewest words to the most (words counted over the lines shown), ties by name
        def words(section: str) -> int:
            return sum(len(line.split()) for line in by_section[section])
        for section in sorted(by_section, key=lambda s: (words(s), s)):
            header, current = f"**{section}**\n", []
            for line in by_section[section]:
                candidate = header + "\n".join(current + [line])
                if current and len(candidate) > 1500:
                    blocks.append(header + "\n".join(current))
                    current = []
                current.append(line)
            blocks.append(header + "\n".join(current))
        # 2. pack the blocks into pages, the intro counting toward the first page
        pages: list[list[str]] = [[intro]]
        used = len(intro)
        for text in blocks:
            if used + len(text) > LIMIT:
                pages.append([])
                used = 0
            pages[-1].append(text)
            used += len(text)

        total = len(pages)
        for n, blocks in enumerate(pages, 1):
            items = []
            if total > 1:
                items.append(discord.ui.TextDisplay(f"-# Page {n} of {total}"))
            items.extend(discord.ui.TextDisplay(t) for t in blocks)
            view = discord.ui.LayoutView(timeout=None)
            view.add_item(discord.ui.Container(*items, accent_colour=discord.Colour.blue()))
            await ctx.send(view=view)

async def setup(bot):
    await bot.add_cog(Help(bot))
