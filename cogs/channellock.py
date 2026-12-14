from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config


class ChannelLock(commands.Cog):
    """Lock a channel so no command works in it, or block single commands in a channel. Needs Administrator.
    Staff commands always keep working, so a lock can't lock an admin out."""

    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _allowed(ctx: commands.Context) -> bool:
        return ctx.author.guild_permissions.administrator

    async def _deny(self, ctx):
        await ctx.send("You need the Administrator permission to use that.", ephemeral=False)

    def _resolve(self, ctx, text: str):
        """The real command for what was typed (aliases and shortcuts included), or None."""
        name = " ".join(text.lower().split())
        if self.bot.get_command(name) is None:
            first, _, rest = name.partition(" ")
            target = self.bot.db.aliases(ctx.guild.id).get(first) or config.SHORTCUTS.get(first)
            if target:
                name = f"{target} {rest}".strip()
        return self.bot.get_command(name)

    # ----- whole channel -----

    @commands.hybrid_command(name="lock", description="Lock a channel: no commands work in it")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to lock (this one if left out)")
    async def lock(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        channel = channel or ctx.channel
        if self.bot.db.is_locked(ctx.guild.id, channel.id):
            return await ctx.send(f"🔒 {channel.mention} is already locked.")
        await self.bot.db.channel_lock(ctx.guild.id, channel.id, True)
        await ctx.send(f"🔒 Commands are now locked in {channel.mention}. Use `unlock` to open it again.")

    @commands.hybrid_command(name="unlock", description="Unlock a channel so commands work in it again")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to unlock (this one if left out)")
    async def unlock(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        channel = channel or ctx.channel
        if not self.bot.db.is_locked(ctx.guild.id, channel.id):
            return await ctx.send(f"🔓 {channel.mention} isn't locked.")
        await self.bot.db.channel_lock(ctx.guild.id, channel.id, False)
        await ctx.send(f"🔓 Commands work in {channel.mention} again.")

    # ----- one command in one channel -----

    @commands.hybrid_command(name="block", description="Stop one command from being used in a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel where the command is not allowed", command="Command to block, e.g. blackjack")
    async def block(self, ctx: commands.Context, channel: discord.TextChannel, *, command: str):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        cmd = self._resolve(ctx, command)
        if cmd is None:
            return await ctx.send(f"❌ I don't know a command called `{command}`.")
        name = cmd.qualified_name
        if config.required_permission(name) is not None:
            return await ctx.send("❌ Staff commands can't be blocked.")
        if name in self.bot.db.blocked_commands(ctx.guild.id, channel.id):
            return await ctx.send(f"🚫 `{name}` is already blocked in {channel.mention}.")
        await self.bot.db.command_block(ctx.guild.id, channel.id, name, True)
        extra = " (and everything under it)" if isinstance(cmd, commands.Group) else ""
        await ctx.send(f"🚫 `{name}`{extra} can't be used in {channel.mention} now. Use `unblock` to allow it again.")

    @commands.hybrid_command(name="unblock", description="Allow a blocked command in a channel again")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to allow the command in", command="Command to unblock")
    async def unblock(self, ctx: commands.Context, channel: discord.TextChannel, *, command: str):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        cmd = self._resolve(ctx, command)
        name = cmd.qualified_name if cmd else " ".join(command.lower().split())
        if name not in self.bot.db.blocked_commands(ctx.guild.id, channel.id):
            return await ctx.send(f"`{name}` isn't blocked in {channel.mention}.")
        await self.bot.db.command_block(ctx.guild.id, channel.id, name, False)
        await ctx.send(f"✅ `{name}` works in {channel.mention} again.")

    @commands.hybrid_command(name="blocked", description="Show locked channels and blocked commands")
    @commands.guild_only()
    @app_commands.describe(channel="Only show this channel")
    async def blocked(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if not self._allowed(ctx):
            return await self._deny(ctx)
        db, g = self.bot.db, ctx.guild.id
        lines = []
        if channel is None:
            locked = sorted(db.locked_channels(g))
            if locked:
                lines.append("**🔒 Locked channels**\n" + "\n".join(f"<#{c}>" for c in locked))
            for cid, names in sorted(db.blocked_everywhere(g).items()):
                lines.append(f"**🚫 <#{cid}>**\n" + ", ".join(f"`{n}`" for n in sorted(names)))
        else:
            if db.is_locked(g, channel.id):
                lines.append(f"🔒 {channel.mention} is locked.")
            names = db.blocked_commands(g, channel.id)
            if names:
                lines.append(f"**🚫 Blocked in {channel.mention}**\n" + ", ".join(f"`{n}`" for n in sorted(names)))
        if not lines:
            return await ctx.send("Nothing is locked or blocked.")
        await ctx.send(embed=discord.Embed(title="Channel rules", description="\n\n".join(lines),
                                           color=discord.Color.orange()),
                       allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(ChannelLock(bot))
