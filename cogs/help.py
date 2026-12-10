import discord
from discord.ext import commands

import config
from config import required_permission
from utils import has_perm


# Sections are listed in this order. Income is any command that gives the player money. Each cog maps to a section.
SECTION_ORDER = ["Bank", "Income", "Games", "PvP", "Gambling", "Pets", "Trading", "Other"]
INCOME_COMMANDS = {"work", "daily", "exploration", "adventure", "crime", "slut", "rob"}
COG_SECTION = {
    "Bank": "Bank", "Economy": "Bank",
    "Games": "Games", "QuitGame": "Games",
    "PvP": "PvP", "PvPGames": "PvP",
    "Casino": "Gambling", "Arcade": "Gambling",
    "Pets": "Pets", "Race": "Pets", "Spawns": "Pets", "EternalMerchant": "Pets",
    "Trading": "Trading", "ExclusiveMarket": "Trading", "Wishlist": "Trading",
    "Shop": "Other", "Repair": "Other", "Info": "Other", "Help": "Other", "LogChannels": "Other",
    "Aliases": "Other", "Autosave": "Other", "Cooldown": "Other", "Prefix": "Other", "Admin": "Other",
}
STAFF_PERMS = ("Administrator",)


def cap(text: str) -> str:
    """Capitalise the first letter, leave the rest as it is."""
    return text[:1].upper() + text[1:]


def section_for(cog_name: str, command_name: str) -> str:
    if command_name.split()[0] in INCOME_COMMANDS:
        return "Income"
    return COG_SECTION.get(cog_name, "Other")


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="help", description="List all commands", fallback="view")
    @commands.guild_only()
    async def show_help(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        sections: dict[str, list[str]] = {}
        for name, cog in self.bot.cogs.items():
            # leaf commands and groups that can be used on their own (e.g. "shop"), with their full spaced name
            names = [c.qualified_name for c in cog.walk_commands()
                     if not c.hidden and required_permission(c.qualified_name) is None
                     and not c.qualified_name.startswith("referee")
                     and (not isinstance(c, commands.Group) or getattr(c, "fallback", None))]
            for n in names:
                sections.setdefault(section_for(name, n), []).append(n)

        total = sum(len(v) for v in sections.values())
        embed = discord.Embed(title="Command reference", colour=discord.Colour.dark_gold(),
                              description=(f"Put `{p}` before a command, for example `{cap(config.HELP_EXAMPLE)}`.\n"
                                           f"For how a game or command works and what it pays, use "
                                           f"`{p}{cap('info')} <name>`."))
        for section in SECTION_ORDER:
            names = sections.get(section)
            if not names:
                continue
            embed.add_field(name=section, inline=False,
                            value=" · ".join(f"`{cap(n)}`" for n in sorted(names, key=str.casefold)))
        footer = f"{total} commands"
        if any(has_perm(ctx.author, perm) for perm in STAFF_PERMS):
            footer += f" • Staff commands: {p}referee help"
        embed.set_footer(text=footer)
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
        by_perm: dict[str, list[str]] = {}
        for c in sorted(self.bot.walk_commands(), key=lambda c: c.qualified_name):
            perm = required_permission(c.qualified_name)
            if perm and has_perm(ctx.author, perm) and (not isinstance(c, commands.Group) or getattr(c, "fallback", None)):
                by_perm.setdefault(perm, []).append(f"`/{cap(c.qualified_name)}`: {cap(c.description or c.short_doc or '')}")
        if not by_perm:
            return await ctx.send("Referee help lists staff commands, and you don't have the permission for any of them "
                                  "(Administrator).", ephemeral=False)
        parts = [discord.ui.TextDisplay("## Referee help: staff commands\nThese need special permissions, so they aren't in "
                                        "the main help list. Use the prefix or `/`, e.g. `,Add money role @Members 500`.")]
        for perm in STAFF_PERMS:
            if perm in by_perm:
                parts.append(discord.ui.Separator())
                parts.append(discord.ui.TextDisplay(f"**{perm}**\n" + "\n".join(by_perm[perm])[:3800]))
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.blue()))
        await ctx.send(view=view)


async def setup(bot):
    await bot.add_cog(Help(bot))
