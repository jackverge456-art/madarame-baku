import re

import discord
from discord import app_commands
from discord.ext import commands

import config

NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
MAX_ALIASES = 50


class Aliases(commands.Cog):
    """Administrators can give any command extra names (or a shortcut with preset arguments)."""

    def __init__(self, bot):
        self.bot = bot

    async def check(self, ctx: commands.Context) -> bool:
        if ctx.author.guild_permissions.administrator:
            return True
        await ctx.send("You need the Administrator permission to manage aliases.", ephemeral=False)
        return False

    @commands.hybrid_group(name="alias", description="Manage custom command aliases", invoke_without_command=True)
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def alias(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        await ctx.send(
            f"`{p}alias add <name> <command>`: create an alias\n"
            f"`{p}alias remove <name>`: delete one\n"
            f"`{p}alias list`: show all aliases",
            ephemeral=False,
        )

    @alias.command(name="add", description="Create an alias for a command")
    @app_commands.describe(
        name="The new name, e.g. pay",
        command="The command it runs, e.g. give money (you can add fixed options, e.g. blackjack 500)",
    )
    async def alias_add(self, ctx: commands.Context, name: str, *, command: str):
        if not await self.check(ctx):
            return
        g, p = ctx.guild.id, self.bot.db.prefix(ctx.guild.id)
        name = name.strip().removeprefix(p).lower()
        if not NAME_RE.match(name):
            return await ctx.send("Alias names can use letters, numbers, `-` and `_` (up to 32 characters).",
                                  ephemeral=False)
        if self.bot.get_command(name) is not None:
            return await ctx.send(f"`{name}` is already a built-in command, so it can't be an alias.", ephemeral=False)

        target = command.strip().removeprefix("/").removeprefix(p).strip()
        first, _, rest = target.partition(" ")
        real = self.bot.get_command(first.lower())
        if real is None:
            return await ctx.send(f"I couldn't find a command called `{first}`. Use the help command to see them.",
                                  ephemeral=False)
        existing = self.bot.db.aliases(g)
        if name not in existing and len(existing) >= MAX_ALIASES:
            return await ctx.send(f"This server already has {MAX_ALIASES} aliases.", ephemeral=False)

        target = f"{real.qualified_name} {rest.strip()}".strip()
        await self.bot.db.alias_set(g, name, target)
        await ctx.send(
            f"Alias created: `{p}{name}` now runs `{p}{target}`.\n"
            f"Aliases work with the `{p}` prefix (they don't appear as slash commands).",
            ephemeral=False,
        )

    @alias.command(name="remove", description="Delete an alias")
    @app_commands.describe(name="The alias to delete")
    async def alias_remove(self, ctx: commands.Context, name: str):
        if not await self.check(ctx):
            return
        name = name.strip().removeprefix(self.bot.db.prefix(ctx.guild.id)).lower()
        if await self.bot.db.alias_remove(ctx.guild.id, name):
            return await ctx.send(f"Removed the alias `{name}`.", ephemeral=False)
        await ctx.send(f"There's no alias called `{name}`.", ephemeral=False)

    @alias.command(name="list", description="Show this server's aliases")
    async def alias_list(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        aliases = self.bot.db.aliases(ctx.guild.id)
        if not aliases:
            return await ctx.send("No aliases yet. Create one with the alias add command.", ephemeral=False)
        lines = [f"`{p}{a}` → `{p}{t}`" for a, t in sorted(aliases.items())]
        embed = discord.Embed(title="Aliases", description="\n".join(lines)[:4000])
        await ctx.send(embed=embed, ephemeral=False)


async def setup(bot):
    await bot.add_cog(Aliases(bot))
