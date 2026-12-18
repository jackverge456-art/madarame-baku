"""Community features:
- gift: wrap coins for another member with a message. They open it with opengift.
- Hall of fame: each month the top members are saved as that season's results. halloffame shows the last six.
- Server goal: admins set a weekly target for income commands used across the server. When it's reached, every
  member who played that week is paid a bonus.
"""
import datetime
import logging
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.help import INCOME_COMMANDS
from config import fmt

MAX_GOAL = 10**9
GOAL_BONUS_MULTIPLE = 2     # each member who played that week gets base rate x this
MAX_GIFT_MESSAGE = 200


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def season_of(moment: datetime.datetime) -> str:
    return f"{moment:%Y-%m}"


def week_key(moment: datetime.datetime) -> int:
    year, week, _ = moment.isocalendar()
    return year * 100 + week


class Community(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.check_seasons.start()

    def cog_unload(self):
        self.check_seasons.cancel()

    # ---- seasons

    @tasks.loop(hours=1)
    async def check_seasons(self):
        now = utc_now()
        current = season_of(now)
        for guild in self.bot.guilds:
            db = self.bot.db
            last = await db.season_last(guild.id)
            if last is None:
                await db.season_record(guild.id, current, [], current)     # first run: start counting from now
                continue
            if last == current:
                continue
            top = await db.top(guild.id, 10)
            await db.season_record(guild.id, last, [(uid, total) for uid, total in top], current)
            if top:
                names = ", ".join(f"<@{uid}>" for uid, _ in top[:3])
                await self.bot.audit(guild.id, f"🏆 Season {last} is over. Top three: {names}.")
                logging.info("Season %s recorded for guild %s", last, guild.id)

    @check_seasons.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="halloffame", description="The top members of the last six months")
    @commands.guild_only()
    async def halloffame(self, ctx: commands.Context):
        rows = await self.bot.db.season_history(ctx.guild.id, 6)
        if not rows:
            return await ctx.send("No seasons have finished yet. The first one is recorded at the start of next month.")
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        seasons: dict[str, list[str]] = {}
        for season, rank, uid, net in rows:
            if rank > 3:
                continue
            seasons.setdefault(season, []).append(f"{medals.get(rank, str(rank))} <@{uid}> · {fmt(net, ctx.guild.id)}")
        embed = discord.Embed(title="🏆 Hall of fame", colour=discord.Color.gold())
        for season, lines in seasons.items():
            embed.add_field(name=season, value="\n".join(lines), inline=False)
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    # ---- gifts

    @commands.hybrid_command(name="gift", description="Wrap coins for another member. They open it with opengift")
    @commands.guild_only()
    @app_commands.describe(member="Who gets the gift", amount="Coins to wrap", message="A short note (optional)")
    async def gift(self, ctx: commands.Context, member: discord.Member, amount: commands.Range[int, 1, 10**12],
                   *, message: Optional[str] = None):
        g, sender, db = ctx.guild.id, ctx.author.id, self.bot.db
        if member.bot or member.id == sender:
            return await ctx.send("Pick someone else who can open a gift.")
        if not await db.remove(g, sender, amount):
            return await ctx.send("You don't have that much cash to wrap.")
        note = (message or "").strip()[:MAX_GIFT_MESSAGE]
        gift_id = await db.gift_add(g, sender, member.id, amount, note)
        shown = f" with the note “{note}”" if note else ""
        await ctx.send(f"🎁 {ctx.author.mention} wrapped {fmt(amount, g)} for {member.mention}{shown}. "
                       f"They can open it with `opengift {gift_id}`.", allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="gifts", description="See the gifts waiting for you")
    @commands.guild_only()
    async def gifts(self, ctx: commands.Context):
        rows = await self.bot.db.gifts_unopened(ctx.guild.id, ctx.author.id)
        if not rows:
            return await ctx.send("No unopened gifts.")
        lines = []
        for gift_id, sender, amount, note in rows:
            shown = f" · “{note}”" if note else ""
            lines.append(f"**#{gift_id}** from <@{sender}> · {fmt(amount, ctx.guild.id)}{shown}")
        await ctx.send(embed=discord.Embed(title="🎁 Your gifts", description="\n".join(lines),
                                           colour=discord.Color.magenta()).set_footer(text="opengift <id> to open one, or opengift to open all"),
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="opengift", description="Open one of your gifts, or all of them")
    @commands.guild_only()
    @app_commands.describe(gift_id="The gift's number from gifts (leave empty to open all)")
    async def opengift(self, ctx: commands.Context, gift_id: Optional[int] = None):
        total = await self.bot.db.gifts_open(ctx.guild.id, ctx.author.id, gift_id)
        if not total:
            return await ctx.send("Nothing to open. Check `gifts` for your gift numbers.")
        await ctx.send(f"🎉 {ctx.author.mention} opened gifts and got **{fmt(total, ctx.guild.id)}**!",
                       allowed_mentions=discord.AllowedMentions.none())

    # ---- mini-events

    @commands.hybrid_command(name="event", description="Admin: start a mini-event for a few hours, or stop it")
    @commands.guild_only()
    @app_commands.describe(action="doublepay (work and daily pay double) or stop", hours="How long, from 1 to 24")
    async def event(self, ctx: commands.Context, action: str = "", hours: Optional[commands.Range[int, 1, 24]] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.")
        g, db = ctx.guild.id, self.bot.db
        action = action.strip().lower()
        if action == "":
            active = await db.event_active(g)
            if not active:
                return await ctx.send("No event is running. Start one with `event doublepay <hours>`.")
            kind, until = active
            return await ctx.send(f"🎉 Double pay is on until <t:{int(until)}:f> (<t:{int(until)}:R>).")
        if action == "stop":
            await db.event_clear(g)
            await ctx.send("✅ Event stopped.")
            return await self.bot.audit(g, f"🎉 {ctx.author.mention} stopped the event.")
        if action != "doublepay":
            return await ctx.send("Pick `doublepay` or `stop`.")
        if hours is None:
            return await ctx.send("Say how many hours: `event doublepay <hours>`.")
        until = time.time() + hours * 3600
        await db.event_set(g, "doublepay", until)
        await ctx.send(f"🎉 **Double pay for {hours}h!** Work and daily pay twice until <t:{int(until)}:f>.")
        await self.bot.audit(g, f"🎉 {ctx.author.mention} started double pay for {hours}h.")

    # ---- server goal

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if ctx.guild is None or ctx.command is None:
            return
        g, db = ctx.guild.id, self.bot.db
        week = week_key(utc_now())
        await db.goal_member(g, week, ctx.author.id)
        if ctx.command.qualified_name.split()[0] not in INCOME_COMMANDS:
            return
        target = await db.goal_target(g)
        if target <= 0 or not await db.goal_bump(g, week, target):
            return
        base = db.settings(g)["base_rate"]
        players = await db.goal_members(g, week)
        for uid in players:
            await db.add(g, uid, base * GOAL_BONUS_MULTIPLE)
        await ctx.channel.send(f"🎯 **Server goal reached!** {target:,} income commands this week. "
                               f"Everyone who played this week got {fmt(base * GOAL_BONUS_MULTIPLE, g)}.",
                               allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="servergoals", description="See how close the server is to this week's goal")
    @commands.guild_only()
    async def servergoals(self, ctx: commands.Context):
        g, db = ctx.guild.id, self.bot.db
        target = await db.goal_target(g)
        if target <= 0:
            return await ctx.send("No server goal is set. Admins can set one with `servergoal <target>`.")
        count, reached = await db.goal_progress_get(g, week_key(utc_now()))
        status = "✅ Reached this week!" if reached else f"{min(count, target):,} / {target:,} income commands"
        await ctx.send(embed=discord.Embed(title="🎯 Server goal", description=f"{status}\nResets every Monday (UTC).",
                                           colour=discord.Color.green() if reached else discord.Color.blurple()))

    @commands.hybrid_command(name="servergoal", description="Admin: set the weekly server goal (0 turns it off)")
    @commands.guild_only()
    @app_commands.describe(target="Income commands the server should use each week")
    async def servergoal(self, ctx: commands.Context, target: Optional[commands.Range[int, 0, MAX_GOAL]] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.")
        g, db = ctx.guild.id, self.bot.db
        if target is None:
            current = await db.goal_target(g)
            return await ctx.send(f"Server goal: {current:,} income commands a week." if current else "No server goal is set.")
        await db.goal_target_set(g, target)
        await ctx.send(f"✅ Server goal set to {target:,} income commands a week." if target else "✅ Server goal turned off.")
        await self.bot.audit(g, f"🎯 {ctx.author.mention} set the server goal to {target:,} a week.")


async def setup(bot):
    await bot.add_cog(Community(bot))
