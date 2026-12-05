import discord
from discord.ext import commands

import config
from config import required_permission
from utils import has_perm


# Help shows commands under these categories. A cog with fewer than 3 commands is merged into a similar one.
CATEGORY = {"Casino": "Gambling", "Arcade": "Gambling", "Race": "Pets", "Help": "Info", "QuitGame": "Info", "PvP": "PvP", "PvPGames": "PvP"}
STAFF_PERMS = ("Manage Server", "Manage Roles", "Administrator")


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="help", description="List all commands", fallback="view")
    @commands.guild_only()
    async def show_help(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        text = (f"Type `{p}` before any command, e.g. `{p}work` or `{p}blackjack 500`.\n"
                f"`{p}info <name>` explains any game or command: how it works, what it pays and what it needs.")
        if any(has_perm(ctx.author, perm) for perm in STAFF_PERMS):
            text += f"\nCommands that need special permissions are listed by `{p}referee help`."
        embed = discord.Embed(title="Commands", description=text)
        categories: dict[str, list[str]] = {}
        for name, cog in self.bot.cogs.items():
            # leaf commands and groups that can be used on their own (e.g. "shop"), with their full spaced name
            names = [c.qualified_name for c in cog.walk_commands()
                     if not c.hidden and required_permission(c.qualified_name) is None
                     and not c.qualified_name.startswith("referee")
                     and (not isinstance(c, commands.Group) or getattr(c, "fallback", None))]
            if names:
                categories.setdefault(CATEGORY.get(name, name), []).extend(names)
        # biggest sections first (most commands), ties broken by name
        order = sorted(categories, key=lambda c: (-len(categories[c]), c))
        for category in order:
            embed.add_field(name=category, value=" ".join(f"`{n}`" for n in sorted(categories[category], key=lambda n: (len(n), n))), inline=False)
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
                by_perm.setdefault(perm, []).append(f"`/{c.qualified_name}`: {c.description or c.short_doc or ''}")
        if not by_perm:
            return await ctx.send("Referee help lists staff commands, and you don't have the permission for any of them "
                                  "(Manage Server, Manage Roles or Administrator).", ephemeral=True)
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
