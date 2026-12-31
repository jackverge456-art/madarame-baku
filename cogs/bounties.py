"""The bounty board: three quests each day, picked the same way for everyone on a server. Finish one for a reward,
finish all three for a bonus. The board is posted in the channel an admin picks, once each day (midnight UTC).
"""
import datetime
import logging
import random
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

import bounty_market
from cogs.help import INCOME_COMMANDS
from config import fmt
from game_info import CATEGORIES
from utils import clear_channel

GAME_COMMANDS = {name for section in ("Casino", "Cards", "Dice", "Risk", "Against others") for name in CATEGORIES[section]}

# id, label, how many times, which commands count
POOL = [
    ("income", "Use 5 income commands", 5, set(INCOME_COMMANDS)),
    ("games", "Play 3 games", 3, GAME_COMMANDS),
    ("work", "Use work 3 times", 3, {"work"}),
    ("crime", "Use crime twice", 2, {"crime"}),
    ("daily", "Claim your daily", 1, {"daily"}),
]
RANDOM_BOUNTY_SECONDS = 24 * 60 * 60     # a random bounty on a random member goes up this often
RANDOM_BOUNTY_MIN = 200_000
RANDOM_BOUNTY_MAX = 600_000
REWARD_MULTIPLE = 2     # each bounty pays base rate x this
BONUS_MULTIPLE = 5      # finishing all three pays base rate x this, once a day


def today() -> int:
    return datetime.datetime.now(datetime.timezone.utc).toordinal()


def todays_quests(guild_id: int, day: int) -> list[tuple[str, str, int, set]]:
    """The same three for everyone on the server on a given day."""
    return random.Random(f"{guild_id}-{day}").sample(POOL, 3)


class Bounties(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        bounty_market.bind(bot, self.refresh_board)
        self.post_boards.start()
        self.random_bounties.start()

    def cog_unload(self):
        self.post_boards.cancel()
        self.random_bounties.cancel()

    @tasks.loop(minutes=10)
    async def random_bounties(self):
        now = time.time()
        for guild in self.bot.guilds:
            try:
                await self._maybe_random_bounty(guild, now)
            except Exception:
                logging.exception("Random bounty failed in guild %s", guild.id)

    @random_bounties.before_loop
    async def _wait_ready_random(self):
        await self.bot.wait_until_ready()

    async def _maybe_random_bounty(self, guild: discord.Guild, now: float):
        """Once a day, put a bounty on a random member for a random game, and post it on the board."""
        db, g = self.bot.db, guild.id
        if not db.log_channel(g, "bounties") or self.bot.user is None:
            return
        last = await db.random_bounty_last(g)
        if last == 0:
            await db.random_bounty_set(g, now)     # first time: start the 24 hours now, nothing posted yet
            return
        if now - last < RANDOM_BOUNTY_SECONDS:
            return
        members = []
        for uid in await db.all_user_ids(g):
            member = guild.get_member(uid)
            if member is not None and not member.bot:
                members.append(member)
        if not members:
            return
        target = random.choice(members)
        game = random.choice(bounty_market.GAMES)
        amount = random.randint(RANDOM_BOUNTY_MIN, RANDOM_BOUNTY_MAX)
        bounty_id = await db.bounty_place(g, self.bot.user.id, target.id, amount, game)
        await db.random_bounty_set(g, now)
        await self._publish(g, f"🎲 A random bounty is up: **#{bounty_id}** · **{fmt(amount, g)}** on {target.mention} "
                                f"for **{game}**. Beat them to claim it.")

    def _base(self, guild_id: int) -> int:
        return self.bot.db.settings(guild_id)["base_rate"]

    def _board_embed(self, guild_id: int, day: int) -> discord.Embed:
        e = discord.Embed(title="📋 Bounty board",
                          description="Three bounties for today. Finish one to get paid, finish all three for a bonus.\n"
                                      "Use `bounties` to see your progress. The board resets at midnight UTC.",
                          colour=discord.Color.dark_gold())
        for i, (_qid, label, _target, _cmds) in enumerate(todays_quests(guild_id, day), 1):
            e.add_field(name=f"{i}. {label}", value="Finish it to claim", inline=False)
        e.add_field(name="All three", value="Finish all three for a bonus", inline=False)
        return e

    async def _members_embed(self, guild_id: int) -> discord.Embed:
        """The open bounties players have put on each other, shown under the server board."""
        rows = await self.bot.db.bounty_open_list(guild_id, 20)
        if rows:
            lines = [f"**#{bid}** · {fmt(amount, guild_id)} on <@{target}> for {game or 'any game'} · by <@{placer}>"
                     for bid, placer, target, amount, game in rows]
        else:
            lines = ["No open bounties on members. Put one up with `placebounty`."]
        return discord.Embed(title="🎯 Bounties on members", description="\n".join(lines)[:4000],
                             colour=discord.Color.dark_gold())

    async def post_board(self, guild_id: int, channel_id: int, day: int):
        """Wipe the board channel and post the board: the server's three bounties, then the members' bounties."""
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            return
        try:
            await clear_channel(channel)
            await channel.send(embeds=[self._board_embed(guild_id, day), await self._members_embed(guild_id)],
                               allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.warning("Bounty board: couldn't post in %s", channel_id)

    async def _publish(self, guild_id: int, text: str):
        """Re-post the board, then announce. Re-posting wipes the channel, so announcing first would delete the
        announcement straight away."""
        await self.refresh_board(guild_id)
        await self._announce(guild_id, text)

    async def refresh_board(self, guild_id: int):
        """Re-post the board so the member bounties on it are current (also used by the economy wipe)."""
        channel_id = self.bot.db.log_channel(guild_id, "bounties")
        if channel_id:
            await self.post_board(guild_id, channel_id, today())

    @tasks.loop(minutes=5)
    async def post_boards(self):
        day = today()
        for guild in self.bot.guilds:
            channel_id = self.bot.db.log_channel(guild.id, "bounties")
            if not channel_id:
                continue
            if await self.bot.db.bounty_last_day(guild.id) != day:
                await self.bot.db.bounty_last_day_set(guild.id, day)
                await self.post_board(guild.id, channel_id, day)

    @post_boards.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()

    # ---- progress

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if ctx.guild is None or ctx.command is None or getattr(ctx, "refused", False):
            return
        g, u, day, db = ctx.guild.id, ctx.author.id, today(), self.bot.db
        name = ctx.command.qualified_name
        base = self._base(g)
        quests = todays_quests(g, day)
        for qid, label, target, commands_for in quests:
            if name not in commands_for and name.split()[0] not in commands_for:
                continue
            if await db.quest_bump(g, u, day, qid, target):
                await db.add(g, u, base * REWARD_MULTIPLE)     # paid quietly: no channel message, no amounts
                progress = await db.quest_progress_for(g, u, day)
                if all(progress.get(q[0], (0, False))[1] for q in quests) and await db.bounty_bonus_claim(g, u, day):
                    await db.add(g, u, base * BONUS_MULTIPLE)

    async def _announce(self, guild_id: int, text: str):
        channel_id = self.bot.db.log_channel(guild_id, "bounties")
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if channel is not None:
            try:
                await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    # ---- commands

    @commands.hybrid_command(name="bounties", description="See today's bounties and your progress")
    @commands.guild_only()
    async def bounties(self, ctx: commands.Context):
        g, u, day = ctx.guild.id, ctx.author.id, today()
        progress = await self.bot.db.quest_progress_for(g, u, day)
        lines = []
        for qid, label, target, _cmds in todays_quests(g, day):
            count, done = progress.get(qid, (0, False))
            mark = "✅" if done else "▫️"
            lines.append(f"{mark} {label} · {min(count, target)}/{target}")
        if await self.bot.db.bounty_bonus_done(g, u, day):
            bonus = "🏆 Bonus paid today."
        elif all(progress.get(q[0], (0, False))[1] for q in todays_quests(g, day)):
            bonus = "🏆 All three done. The bonus is on its way."
        else:
            bonus = "Finish all three for a bonus."
        await ctx.send(embed=discord.Embed(title="📋 Your bounties", description="\n".join(lines) + f"\n\n{bonus}",
                                           colour=discord.Color.dark_gold()))

    @commands.hybrid_command(name="bountyboard", description="Admin: post the daily bounty board in a channel")
    @commands.guild_only()
    @app_commands.describe(channel="Channel for the board", disable="Stop posting the board")
    async def bountyboard(self, ctx: commands.Context, channel: discord.TextChannel | None = None, disable: bool = False):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.")
        g, db = ctx.guild.id, self.bot.db
        if disable:
            await db.log_channel_set(g, "bounties", None)
            return await ctx.send("Bounty board turned off.")
        if channel is None:
            cid = db.log_channel(g, "bounties")
            return await ctx.send(f"Bounty board: <#{cid}>" if cid else "No bounty board channel is set.")
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await ctx.send(f"❌ I need View Channel, Send Messages and Embed Links in {channel.mention}.")
        await db.log_channel_set(g, "bounties", channel.id)
        day = today()
        await db.bounty_last_day_set(g, day)
        await self.post_board(g, channel.id, day)
        await ctx.send(f"✅ The bounty board posts in {channel.mention} every day.")
        await self.bot.audit(g, f"📋 {ctx.author.mention} set the bounty board to {channel.mention}.")

    # ---- member bounties

    @commands.hybrid_command(name="placebounty", description="Put coins on a member. Whoever beats them in a game claims it")
    @commands.guild_only()
    @app_commands.describe(member="Member to put the bounty on", amount="Coins to put up",
                           game="One game, or any (the default)")
    @app_commands.choices(game=[app_commands.Choice(name=n, value=n) for n in ["any"] + bounty_market.GAMES])
    async def placebounty(self, ctx: commands.Context, member: discord.Member,
                          amount: commands.Range[int, 1, 1_000_000_000], game: str = "any"):
        g, db = ctx.guild.id, self.bot.db
        game = game.lower().strip()
        if game not in ["any"] + bounty_market.GAMES:
            return await ctx.send("Pick a game from: any, " + ", ".join(bounty_market.GAMES) + ".")
        if member.bot:
            return await ctx.send("Bots can't have bounties.")
        if member.id == ctx.author.id:
            return await ctx.send("You can't put a bounty on yourself.")
        if not await db.remove(g, ctx.author.id, amount):
            return await ctx.send(f"You need {fmt(amount, g)} to put that bounty up.")
        bounty_id = await db.bounty_place(g, ctx.author.id, member.id, amount, None if game == "any" else game)
        where = "any game" if game == "any" else f"**{game}**"
        await ctx.send(f"🎯 Bounty **#{bounty_id}** is up: **{fmt(amount, g)}** on {member.mention} for {where}. "
                       f"Beat them to claim it.", allowed_mentions=discord.AllowedMentions.none())
        await self._publish(g, f"🎯 {ctx.author.mention} put a bounty of **{fmt(amount, g)}** on {member.mention} "
                               f"for {where} (#{bounty_id}).")

    @commands.hybrid_command(name="bountylist", description="Open bounties on members")
    @commands.guild_only()
    async def bountylist(self, ctx: commands.Context):
        g = ctx.guild.id
        rows = await self.bot.db.bounty_open_list(g, 20)
        if not rows:
            return await ctx.send("No open bounties on members. Put one up with `placebounty`.")
        lines = [f"**#{bid}** · {fmt(amount, g)} on <@{target}> for {game or 'any game'} · by <@{placer}>"
                 for bid, placer, target, amount, game in rows]
        await ctx.send(embed=discord.Embed(title="🎯 Bounties on members", description="\n".join(lines),
                                           colour=discord.Color.dark_gold()),
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="cancelbounty", description="Take back a bounty you put up")
    @commands.guild_only()
    @app_commands.describe(bounty_id="The bounty number (shown when you put it up)")
    async def cancelbounty(self, ctx: commands.Context, bounty_id: int):
        g, db = ctx.guild.id, self.bot.db
        refund = await db.bounty_cancel(g, ctx.author.id, bounty_id)
        if refund is None:
            return await ctx.send(f"You don't have an open bounty #{bounty_id}.")
        await db.add(g, ctx.author.id, refund)
        await ctx.send(f"Bounty #{bounty_id} cancelled. {fmt(refund, g)} returned to you.")
        await self.refresh_board(g)


async def setup(bot):
    await bot.add_cog(Bounties(bot))
