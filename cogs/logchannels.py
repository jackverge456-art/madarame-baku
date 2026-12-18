from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from changelog import BUILD

LABELS = {
    "transactions": "money changes: game results, work, crime, shop, gifts, debt",
    "staff": "every staff (restricted) command that is run",
    "other": "pet XP, pet finds, tamed pets, broken gear",
    "invites": "every member who joins through an invite link, who invited them, how many people that inviter has brought in and the coins they've earned from invites",
    "updates": "what changed in each new build of the bot (features and fixes)",
}


class LogChannels(commands.Cog):
    """Designate the three activity logging channels. Needs Administrator."""

    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _allowed(ctx: commands.Context) -> bool:
        perms = ctx.author.guild_permissions
        return perms.administrator

    @commands.hybrid_group(name="log", description="Activity logging channels", fallback="view")
    @commands.guild_only()
    async def log(self, ctx: commands.Context):
        g, db = ctx.guild.id, self.bot.db
        lines = []
        for kind, desc in LABELS.items():
            cid = db.log_channel(g, kind)
            lines.append(f"**{kind}**: " + (f"<#{cid}>" if cid else "off") + f"\n{desc}")
        await ctx.send(embed=discord.Embed(title="Logging channels", description="\n".join(lines)),
                       allowed_mentions=discord.AllowedMentions.none())

    @log.command(name="transactions", description="Log every money change into a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to log to", disable="Turn this log off")
    async def log_transactions(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                               disable: bool = False):
        await self._set(ctx, "transactions", channel, disable)

    @log.command(name="staff", description="Log every staff command that is run into a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to log to", disable="Turn this log off")
    async def log_staff(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                        disable: bool = False):
        await self._set(ctx, "staff", channel, disable)

    @log.command(name="other", description="Log pet XP, pet finds and other activity into a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to log to", disable="Turn this log off")
    async def log_other(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                        disable: bool = False):
        await self._set(ctx, "other", channel, disable)

    @log.command(name="invites", description="Log every member who joins through an invite into a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to log to", disable="Turn this log off")
    async def log_invites(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                          disable: bool = False):
        await self._set(ctx, "invites", channel, disable)

    @log.command(name="updates", description="Post what changed in each new build into a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel for updates", disable="Turn this off")
    async def log_updates(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                          disable: bool = False):
        await self._set(ctx, "updates", channel, disable)

    async def _set(self, ctx, kind: str, channel: Optional[discord.TextChannel], disable: bool):
        if not self._allowed(ctx):
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        db, g = self.bot.db, ctx.guild.id
        if disable:
            await db.log_channel_set(g, kind, None)
            return await ctx.send(f"{kind.title()} log disabled.")
        if channel is None:
            cid = db.log_channel(g, kind)
            return await ctx.send(f"{kind.title()} log: <#{cid}>" if cid else f"No {kind} log channel is set.")
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await ctx.send(f"I need View Channel, Send Messages and Embed Links in {channel.mention}.",
                                  ephemeral=False)
        await db.log_channel_set(g, kind, channel.id)
        if kind == "updates":
            # The channel gets the current build's changes at the next check (about two minutes), and nothing older
            await db.set_build_seen(g, BUILD - 1)
            return await ctx.send(f"Updates will be posted in {channel.mention} from now on.")
        await ctx.send(f"{kind.title()} activity will be logged in {channel.mention}.")


async def setup(bot):
    await bot.add_cog(LogChannels(bot))
