import discord
from discord.ext import commands

import config
from config import required_permission
from utils import has_perm


# Help shows commands under these categories. A cog with fewer than 3 commands is merged into a similar one.
CATEGORY = {"Casino": "Gambling", "Arcade": "Gambling", "Race": "Pets", "Help": "Info", "QuitGame": "Info", "PvP": "PvP", "PvPGames": "PvP"}
STAFF_PERMS = ("Administrator",)
MIN_SECTION = 5


def cap(text: str) -> str:
    """Capitalise the first letter, leave the rest as it is."""
    return text[:1].upper() + text[1:]


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="help", description="List all commands", fallback="view")
    @commands.guild_only()
    async def show_help(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        categories: dict[str, list[str]] = {}
        for name, cog in self.bot.cogs.items():
            # leaf commands and groups that can be used on their own (e.g. "shop"), with their full spaced name
            names = [c.qualified_name for c in cog.walk_commands()
                     if not c.hidden and required_permission(c.qualified_name) is None
                     and not c.qualified_name.startswith("referee")
                     and (not isinstance(c, commands.Group) or getattr(c, "fallback", None))]
            if names:
                categories.setdefault(CATEGORY.get(name, name), []).extend(names)
        # every section needs at least 5 commands: smaller ones are pooled into "Other", and if that is still
        # under 5 it joins the largest section
        small = [c for c in categories if len(categories[c]) < MIN_SECTION]
        if small:
            pooled = [n for c in small for n in categories.pop(c)]
            categories.setdefault("Other", []).extend(pooled)
            if len(categories["Other"]) < MIN_SECTION:
                largest = max(categories, key=lambda c: len(categories[c]))
                categories[largest].extend(categories.pop("Other"))

        total = sum(len(v) for v in categories.values())
        embed = discord.Embed(title="Command reference", colour=discord.Colour.dark_gold(),
                              description=(f"Put `{p}` before a command, for example `{p}work`.\n"
                                           f"For how a game or command works and what it pays, use `{p}info <name>`."))
        # sections in alphabetical order, commands alphabetical inside each
        for category in sorted(categories, key=lambda c: c.casefold()):
            names = sorted(categories[category], key=str.casefold)
            embed.add_field(name=cap(category), inline=False,
                            value=" · ".join(f"`{n}`" for n in names))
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
                by_perm.setdefault(perm, []).append(f"`/{c.qualified_name}`: {cap(c.description or c.short_doc or '')}")
        if not by_perm:
            return await ctx.send("Referee help lists staff commands, and you don't have the permission for any of them "
                                  "(Administrator).", ephemeral=False)
        parts = [discord.ui.TextDisplay("## Referee help: staff commands\nThese need special permissions, so they aren't in "
                                        "the main help list. Use the prefix or `/`, e.g. `,add money role @Members 500`.")]
        for perm in STAFF_PERMS:
            if perm in by_perm:
                parts.append(discord.ui.Separator())
                parts.append(discord.ui.TextDisplay(f"**{perm}**\n" + "\n".join(by_perm[perm])[:3800]))
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour.blue()))
        await ctx.send(view=view)


async def setup(bot):
    await bot.add_cog(Help(bot))
