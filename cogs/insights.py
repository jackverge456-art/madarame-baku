"""Command usage counts, scheduled announcements and undoing an admin's money change.

- Usage: every command that runs is counted per server (shown on the dashboard's Command usage page).
- Announcements: admins post a message in a channel every N minutes (at least 5).
- Undo: reverses the newest money change this admin made with add money, remove money or remove.
"""
import logging
import time
import discord
from discord import app_commands
from discord.ext import commands, tasks


MIN_MINUTES, MAX_MINUTES = 5, 60 * 24 * 7
MAX_ANNOUNCEMENTS = 10


class Insights(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.run_announcements.start()

    def cog_unload(self):
        self.run_announcements.cancel()

    @staticmethod
    def _admin(ctx: commands.Context) -> bool:
        return ctx.author.guild_permissions.administrator

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if ctx.guild is None or ctx.command is None:
            return
        await self.bot.db.usage_bump(ctx.guild.id, ctx.command.qualified_name)

    # ---- undo

    @commands.hybrid_command(name="undo", description="Admin: undo your most recent add or remove money")
    @commands.guild_only()
    async def undo(self, ctx: commands.Context):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission to use that.")
        g, db = ctx.guild.id, self.bot.db
        last = await db.money_action_last(g, ctx.author.id)
        if last is None:
            return await ctx.send("There's nothing of yours to undo.")
        action_id, user_id, cash, bank = last
        # reverse what was changed: positive changes are taken back, negative ones paid back.
        # adjust() returns what actually moved (a member who already spent the cash can't go below 0)
        parts = []
        if cash:
            moved = await db.adjust(g, user_id, -cash, "cash")
            parts.append(f"cash {-moved:+,}")
        if bank:
            moved = await db.adjust(g, user_id, -bank, "bank")
            parts.append(f"bank {-moved:+,}")
        await db.money_action_mark_undone(action_id)
        await ctx.send(f"↩️ Undid that change for <@{user_id}>: " + ", ".join(parts) + ".",
                       allowed_mentions=discord.AllowedMentions.none())
        await self.bot.audit(g, f"↩️ {ctx.author.mention} undid a money change for <@{user_id}>: " + ", ".join(parts) + ".")

    # ---- announcements

    @commands.hybrid_group(name="announce", invoke_without_command=True,
                           description="Admin: post a message in a channel on a timer")
    @commands.guild_only()
    async def announce(self, ctx: commands.Context):
        await self._show_list(ctx)

    @announce.command(name="add", description="Admin: post a message in a channel every so many minutes")
    @commands.guild_only()
    @app_commands.describe(channel="Where to post", minutes="How often, from 5 to 10080", text="The message")
    async def announce_add(self, ctx: commands.Context, channel: discord.TextChannel,
                           minutes: commands.Range[int, MIN_MINUTES, MAX_MINUTES], *, text: str):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission to use that.")
        g = ctx.guild.id
        if len(await self.bot.db.announce_list(g)) >= MAX_ANNOUNCEMENTS:
            return await ctx.send(f"❌ A server can have up to {MAX_ANNOUNCEMENTS} announcements. Remove one first.")
        text = text.strip()
        if not 1 <= len(text) <= 1500:
            return await ctx.send("❌ The message must be 1 to 1500 characters.")
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages):
            return await ctx.send(f"❌ I need View Channel and Send Messages in {channel.mention}.")
        new_id = await self.bot.db.announce_add(g, channel.id, text, minutes)
        await ctx.send(f"✅ Announcement #{new_id} will post in {channel.mention} every {minutes} min. "
                       f"The first one goes out in {minutes} min.")
        await self.bot.audit(g, f"📣 {ctx.author.mention} added announcement #{new_id} to {channel.mention} "
                                f"every {minutes} min.")

    @announce.command(name="list", description="Admin: see the scheduled announcements")
    @commands.guild_only()
    async def announce_list(self, ctx: commands.Context):
        await self._show_list(ctx)

    async def _show_list(self, ctx: commands.Context):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission to use that.")
        rows = await self.bot.db.announce_list(ctx.guild.id)
        if not rows:
            return await ctx.send("No announcements are scheduled.")
        lines = []
        for aid, channel_id, text, minutes, next_at in rows:
            preview = text if len(text) <= 80 else text[:77] + "..."
            lines.append(f"**#{aid}** every {minutes} min in <#{channel_id}>, next <t:{int(next_at)}:R>\n{preview}")
        await ctx.send(embed=discord.Embed(title="📣 Announcements", description="\n\n".join(lines),
                                           color=discord.Color.light_grey()),
                       allowed_mentions=discord.AllowedMentions.none())

    @announce.command(name="remove", description="Admin: stop an announcement")
    @commands.guild_only()
    @app_commands.describe(announcement_id="The number shown by announce list")
    async def announce_remove(self, ctx: commands.Context, announcement_id: int):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission to use that.")
        if not await self.bot.db.announce_remove(ctx.guild.id, announcement_id):
            return await ctx.send(f"No announcement #{announcement_id} here.")
        await ctx.send(f"✅ Announcement #{announcement_id} removed.")
        await self.bot.audit(ctx.guild.id, f"📣 {ctx.author.mention} removed announcement #{announcement_id}.")

    @tasks.loop(seconds=30)
    async def run_announcements(self):
        now = time.time()
        for aid, guild_id, channel_id, text, minutes in await self.bot.db.announce_due(now):
            # schedule the next one first, so a failed post is never sent twice in a row
            await self.bot.db.announce_sent(aid, now + minutes * 60)
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                logging.warning("Announcement #%s: channel %s is gone", aid, channel_id)
                continue
            try:
                await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                logging.warning("Announcement #%s: couldn't post in %s", aid, channel_id)

    @run_announcements.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Insights(bot))
