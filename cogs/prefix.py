import discord
from discord import app_commands
from discord.ext import commands

import config


class Prefix(commands.Cog):
    """Admins choose the text prefix for commands in their server."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="prefix", description="Show the command prefix", fallback="view")
    @commands.guild_only()
    async def prefix(self, ctx: commands.Context):
        p = self.bot.db.prefix(ctx.guild.id)
        await ctx.send(f"The prefix here is `{p}` (e.g. `{p}work`). Mentioning me always works too.",
                       ephemeral=False)

    @prefix.command(name="set", description="Admin: change the command prefix")
    @commands.guild_only()
    @app_commands.describe(new="1 to 5 characters, no spaces, e.g. ! or .")
    async def prefix_set(self, ctx: commands.Context, new: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to change the prefix.", ephemeral=False)
        new = new.strip()
        if not 1 <= len(new) <= 5 or any(c.isspace() for c in new) or new.startswith("/") or "`" in new:
            return await ctx.send("The prefix must be 1 to 5 characters, with no spaces, backticks or leading `/`.",
                                  ephemeral=False)
        await self.bot.db.set_setting(ctx.guild.id, "prefix", new)
        await ctx.send(f"The prefix is now `{new}`. If it's ever forgotten, mention me and use `prefix set`.",
                       ephemeral=False)


async def setup(bot):
    await bot.add_cog(Prefix(bot))
