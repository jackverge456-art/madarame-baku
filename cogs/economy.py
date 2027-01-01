import config
from reminders import RemindCard, remind_card
from favourites import ping_favourites
import activity
import petgain
import copy
import logging
import random
from typing import Optional

import discord
from discord.ext import commands
from discord.ext.commands.view import StringView

from discord import app_commands

import banmatch
from activegames import in_lobby

from config import (SLUT_COOLDOWN, SLUT_FINE_MULT, SLUT_REWARD_MULT, SLUT_SUCCESS_CHANCE, CRIME_DEBT_REDUCTION, CRIME_FINE_MULT, CRIME_REWARD_MULT, CRIME_SUCCESS_CHANCE, DEBT_MULT,
                    DIG_MULT, FISH_MULT, HUNT_MULT, PET_BONUS, PETS, RARITIES,
                    ROB_MIN_VICTIM, ROB_STEAL_MAX, ROB_STEAL_MIN, ROB_SUCCESS_CHANCE,
                    daily_amount, fmt, work_range)
from cooldowns import MAX_COOLDOWN, fmt_duration, parse_duration
from gamefmt import LIVE, WIN, card
from utils import hidden_pet_bonus, pet_pay_boost, roll_pet, roll_pet_bonuses
from cogs.pvp import start_wild_encounter


def human_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return " ".join(p for p in (f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if not h else "") if p)


# Flavour lines for /work and /exploration. {} is the amount earned.
FISH_LINES = [
    "You reeled in a big one and sold it for {}",
    "Quiet morning on the pier, and the catch was worth {}",
    "You sold a bucket of fish for {}",
]
DIG_LINES = [
    "You struck a vein of ore worth {}",
    "A dig under the old bridge turned up {} worth of gems",
    "You sold a sack of rocks, and something shiny, for {}",
]
HUNT_LINES = [
    "You tracked a deer through the woods and sold the hide for {}",
    "A quick hunt in the hills brought in {}",
    "You bagged a boar worth {}",
]
DOUBLE_PAY_TEXT = " 🎉 Double pay!"

WORK_LINES = [
    "You fixed a leaky pipe and got paid {}",
    "You delivered parcels across town and earned {}",
    "You stacked shelves all shift for {}",
    "You walked a neighbour's dogs and picked up {}",
    "You washed a mountain of dishes for {}",
    "You fixed a bike and a customer tipped {}",
]
EXPLORE_LINES = [
    "You wandered a foggy marsh and found {}",
    "You climbed a hill and found a traveller's stash worth {}",
    "You searched an old orchard and dug up {}",
    "You followed a river to a sunken chest holding {}",
    "You got lost in a market and sold a find for {}",
]


PAGE_SIZE = 10


class RankView(discord.ui.View):
    """A leaderboard, 10 players to a page. Only the person who asked can turn the pages."""

    def __init__(self, author_id: int, guild_id: int, rows: list[tuple[int, int]], title: str, money: bool = True):
        super().__init__(timeout=300)
        self.author_id, self.g, self.rows, self.title, self.money = author_id, guild_id, rows, title, money
        self.page = 0
        self.pages = max(1, -(-len(rows) // PAGE_SIZE))
        self._sync()

    def embed(self) -> discord.Embed:
        start = self.page * PAGE_SIZE
        chunk = self.rows[start:start + PAGE_SIZE]
        shown = (lambda v: fmt(v, self.g)) if self.money else (lambda v: f"{v:,}")   # invites are counts, not coins
        lines = [f"**{start + i}.** <@{uid}>: {shown(value)}" for i, (uid, value) in enumerate(chunk, 1)]
        return discord.Embed(title=f"{self.title} • page {self.page + 1}/{self.pages}",
                             description="\n".join(lines) or "Nobody yet!")

    def _sync(self):
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= self.pages - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Run the leaderboard yourself to page through it.", ephemeral=False)
            return False
        return True

    async def _turn(self, interaction: discord.Interaction, step: int):
        self.page = max(0, min(self.pages - 1, self.page + step))
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="◀ Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, -1)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._turn(interaction, 1)


def _describe(content, embed=None, embeds=None) -> str:
    """The words of one captured reply: its text, and an embed's title, description and fields."""
    parts = []
    if content:
        parts.append(str(content))
    e = embed or (embeds[0] if embeds else None)
    if e is not None:
        if e.title:
            parts.append(e.title)
        if e.description:
            parts.append(e.description)
        for f in e.fields:
            parts.append(f"{f.name}: {f.value}")
    return "\n".join(parts) or "Done."


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def pet_bonus_text(self, g: int, user_id: int, base: int) -> str:
        """Roll every owned pet for a cash bonus, pay it, and return a line to add to the reply."""
        db = self.bot.db
        wins = roll_pet_bonuses(await db.pet_collection(g, user_id), base)
        if not wins:
            return ""
        total = sum(amount for _, amount in wins)
        await db.add(g, user_id, total)
        petgain.add(total)
        per_pet: dict[str, int] = {}
        for pet_id, amount in wins:
            per_pet[pet_id] = per_pet.get(pet_id, 0) + amount
        parts = ", ".join(f"{PETS[p][1]} {PETS[p][0]} +{a:,}" for p, a in per_pet.items())
        return f"\n🐾 Pet bonus: {parts} ({fmt(total, g)} total)"

    @commands.hybrid_command(description="Claim your daily reward")
    @commands.guild_only()
    async def daily(self, ctx: commands.Context):
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        amount = daily_amount(base)
        amount += await hidden_pet_bonus(self.bot.db, g, ctx.author.id, "daily", amount)
        event = await self.bot.db.event_multiplier(g, "daily")      # an admin's double pay event
        amount *= event
        left = await self.bot.db.claim(g, ctx.author.id, "last_daily", self.bot.cooldowns.seconds(g, "daily"), amount)
        if left:
            return await ctx.send(view=remind_card(ctx, f"Come back in **{human_time(left)}** for your next daily.", left), ephemeral=False)
        msg = f"🎁 **Daily claimed!** You got **{fmt(amount, g)}**." + (DOUBLE_PAY_TEXT if event > 1 else "")
        await ctx.send(msg + await self.pet_bonus_text(g, ctx.author.id, base))

    @commands.hybrid_command(description="Work a quick job for some coins")
    @commands.guild_only()
    async def work(self, ctx: commands.Context):
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        pay = random.randint(*work_range(base))
        pay += await hidden_pet_bonus(self.bot.db, g, ctx.author.id, "work", pay)
        event = await self.bot.db.event_multiplier(g, "work")       # an admin's double pay event
        pay *= event
        left = await self.bot.db.claim(g, ctx.author.id, "last_work", self.bot.cooldowns.seconds(g, "work"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're tired. Try again in **{human_time(left)}**.", left), ephemeral=False)
        msg = "💼 " + random.choice(WORK_LINES).format(f"**{fmt(pay, g)}**") + "." + (DOUBLE_PAY_TEXT if event > 1 else "")
        msg += await self.pet_bonus_text(g, ctx.author.id, base)
        await ctx.send(msg)

    async def _earn(self, ctx: commands.Context, column: str, name: str, mult: tuple[float, float], lines: list[str]):
        """Pay out for a quick earning command (fish, dig, hunt), once per cooldown."""
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        pay = random.randint(max(1, round(base * mult[0])), max(1, round(base * mult[1])))
        pay += await hidden_pet_bonus(self.bot.db, g, ctx.author.id, name, pay)
        left = await self.bot.db.claim(g, ctx.author.id, column, self.bot.cooldowns.seconds(g, name), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You can {name} again in **{human_time(left)}**.", left),
                                  ephemeral=False)
        await ctx.send(random.choice(lines).format(f"**{fmt(pay, g)}**"), ephemeral=False)

    @commands.hybrid_command(description="Go fishing and sell your catch")
    @commands.guild_only()
    async def fish(self, ctx: commands.Context):
        await self._earn(ctx, "last_fish", "fish", FISH_MULT, FISH_LINES)

    @commands.hybrid_command(description="Dig for ore and treasure")
    @commands.guild_only()
    async def dig(self, ctx: commands.Context):
        await self._earn(ctx, "last_dig", "dig", DIG_MULT, DIG_LINES)

    @commands.hybrid_command(description="Go hunting and sell what you catch")
    @commands.guild_only()
    async def hunt(self, ctx: commands.Context):
        await self._earn(ctx, "last_hunt", "hunt", HUNT_MULT, HUNT_LINES)

    @commands.hybrid_command(description="Explore for coins. You might run into a wild pet you have to beat")
    @commands.guild_only()
    async def exploration(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        base = db.settings(g)["base_rate"]
        pet_boost, boost_rarity = pet_pay_boost(await db.pet_collection(g, uid))
        base_pay = random.randint(*work_range(base))
        pay = round(base_pay * (1 + pet_boost))
        boost_pay = pay
        pay += await hidden_pet_bonus(db, g, uid, "exploration", pay)
        left = await db.claim(g, uid, "last_exploration", self.bot.cooldowns.seconds(g, "exploration"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're tired. Try again in **{human_time(left)}**.", left), ephemeral=False)
        msg = "🧭 " + random.choice(EXPLORE_LINES).format(f"**{fmt(pay, g)}**") + "."
        if boost_rarity and boost_pay > base_pay:
            petgain.add(boost_pay - base_pay)
            msg += f"\n🐾 Your {boost_rarity} pet added **{fmt(boost_pay - base_pay, g)}**."
        msg += await self.pet_bonus_text(g, uid, base)
        owned_items = await db.items_owned(g, uid)
        lure = "mythic_lure" in owned_items
        pet_id = roll_pet(g, lure, db.best_pet_boost(g, [r.id for r in ctx.author.roles]))
        wear = await db.item_use(g, uid, "mythic_lure") if lure else None
        if wear == "broke":
            msg += "\n🎣 Your **Mythic Lure** snapped. You'll need a new one."
        elif wear == "worn":
            msg += "\n⚠️ Your **Mythic Lure** is badly worn. It could snap at any time now."
        if wear == "broke":
            activity.other(g, f"🎣 {ctx.author.mention}'s Mythic Lure snapped")
        await ctx.send(msg)
        if pet_id:
            activity.other(g, f"🧭 {ctx.author.mention} found a wild {PETS[pet_id][1]} **{PETS[pet_id][0]}** while exploring")
            await ping_favourites(ctx.channel, db, g, pet_id)
            held, limit = await db.pet_slots(g, uid)
            if held >= limit:
                return await ctx.send(f"🐾 You spot a wild {PETS[pet_id][1]} **{PETS[pet_id][0]}**, but your pets are "
                                      f"full ({held}/{limit}). It wanders off.")
            await start_wild_encounter(ctx, db, pet_id, owned_items)

    @commands.hybrid_command(description="Commit a crime for big money, but you might get caught")
    @commands.guild_only()
    async def crime(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        left = await db.claim(g, uid, "last_crime", self.bot.cooldowns.seconds(g, "crime"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"The cops are still looking for you. Lay low for **{human_time(left)}**.", left), ephemeral=False)
        base = db.settings(g)["base_rate"]
        if random.random() < CRIME_SUCCESS_CHANCE:
            reward = max(1, round(base * random.uniform(*CRIME_REWARD_MULT)))
            reward += await hidden_pet_bonus(db, g, uid, "crime", reward)
            await db.add(g, uid, reward)
            deed = random.choice(["robbed a jewelry store", "hacked a bank", "ran a street race", "pulled off a heist",
                                  "smuggled a crate of contraband", "cracked a safe"])
            msg = f"🦹 **Score!** You {deed} and got away with **{fmt(reward, g)}**!"
            return await ctx.send(msg + await self.pet_bonus_text(g, uid, base))
        fine = max(1, round(base * random.uniform(*CRIME_FINE_MULT)))
        taken, owed = await db.fine(g, uid, fine, DEBT_MULT * (1 - CRIME_DEBT_REDUCTION))
        if not owed:
            return await ctx.send(f"🚔 **Busted!** You got caught and paid a **{fmt(taken, g)}** fine.")
        await ctx.send(f"🚔 **Busted!** You paid **{fmt(taken, g)}** of your **{fmt(fine, g)}** fine. The other "
                       f"**{fmt(owed, g)}** went on your debt, and will be repaid from your future earnings.")

    @commands.hybrid_command(description="A quick hustle. Safer than crime, but it pays less on average")
    @commands.guild_only()
    async def slut(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        left = await db.claim(g, uid, "last_slut", self.bot.cooldowns.seconds(g, "slut"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"You need a break. Try again in **{human_time(left)}**.", left),
                                  ephemeral=False)
        base = db.settings(g)["base_rate"]
        if random.random() < SLUT_SUCCESS_CHANCE:
            reward = max(1, round(base * random.uniform(*SLUT_REWARD_MULT)))
            reward += await hidden_pet_bonus(db, g, uid, "slut", reward)
            await db.add(g, uid, reward)
            deed = random.choice(["ran a few errands for a shady client", "hustled tourists on the pier",
                                  "sold trinkets at a night market", "talked your way out of a bar tab",
                                  "tended bar at a rowdy party"])
            return await ctx.send(f"💸 **Nice work!** You {deed} and made **{fmt(reward, g)}**."
                                  + await self.pet_bonus_text(g, uid, base))
        fine = max(1, round(base * random.uniform(*SLUT_FINE_MULT)))
        taken, owed = await db.fine(g, uid, fine, DEBT_MULT * (1 - CRIME_DEBT_REDUCTION))
        if not owed:
            return await ctx.send(f"🚓 **Caught!** The job fell through and you paid a **{fmt(taken, g)}** fine.")
        await ctx.send(f"🚓 **Caught!** You paid **{fmt(taken, g)}** of your **{fmt(fine, g)}** fine. The other "
                       f"**{fmt(owed, g)}** went on your debt, and will be repaid from your future earnings.")

    @commands.hybrid_group(name="rate", description="See the economy base rate that rewards scale from",
                           fallback="view")
    @commands.guild_only()
    async def rate(self, ctx: commands.Context):
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        low, high = work_range(base)
        embed = discord.Embed(title="Economy rate", description=f"Base rate: **{fmt(base, g)}**")
        embed.add_field(name="Daily", value=fmt(daily_amount(base), g))
        embed.add_field(name="Work", value=f"{fmt(low, g)} to {fmt(high, g)}")
        embed.add_field(name="Crime", value=f"{fmt(round(base * CRIME_REWARD_MULT[0]), g)} to "
                                            f"{fmt(round(base * CRIME_REWARD_MULT[1]), g)} ({CRIME_SUCCESS_CHANCE:.0%}), "
                                            f"fine {fmt(round(base * CRIME_FINE_MULT[0]), g)} to "
                                            f"{fmt(round(base * CRIME_FINE_MULT[1]), g)}")
        bonus = ", ".join(f"{RARITIES[r][1]} up to {fmt(max(1, round(base * m)), g)} ({c:.0%})"
                          for r, (c, m) in PET_BONUS.items())
        embed.add_field(name="Pet bonus (max, chance per pet)", value=bonus, inline=False)
        await ctx.send(embed=embed)

    @rate.command(name="change", description="Admin: set the base rate work, daily and pet bonuses scale from")
    @app_commands.describe(amount="New base rate (default 100). Daily is 5x, work is 0.5x to 2x this")
    async def rate_change(self, ctx: commands.Context, amount: commands.Range[int, 1, 1_000_000]):
        perms = ctx.author.guild_permissions
        if not (perms.administrator):
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        g = ctx.guild.id
        await self.bot.db.set_setting(g, "base_rate", amount)
        market = self.bot.get_cog("ExclusiveMarket")
        if market is not None:
            await market.refresh(g)     # the exclusive item's price follows the new rate
        low, high = work_range(amount)
        await ctx.send(f"Base rate is now **{fmt(amount, g)}**.\n"
                       f"Daily: {fmt(daily_amount(amount), g)} | Work: {fmt(low, g)} to {fmt(high, g)}")
        await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the economy base rate to {fmt(amount, g)}")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Someone who leaves the server loses their cash (their bank and items stay)."""
        if member.bot:
            return
        db, g = self.bot.db, member.guild.id
        cash = await db.balance(g, member.id)
        if cash > 0:
            await db.remove(g, member.id, cash)
        await banmatch.member_left(self.bot, member.guild, member.id)

    @commands.hybrid_command(description="Try to steal coins from another member (risky!)")
    @commands.guild_only()
    async def rob(self, ctx: commands.Context, user: discord.Member):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        if user.bot or user.id == me.id:
            return await ctx.send("Pick a different target.", ephemeral=False)
        immune = db.settings(g).get("rob_immune_role")
        if immune and user.get_role(immune) is not None:
            return await ctx.send(f"{user.display_name} has rob immunity and can't be robbed.", ephemeral=False)
        if in_lobby(g, user.id):
            return await ctx.send(f"{user.display_name} is in a game lobby, so they can't be robbed right now.",
                                  ephemeral=False)

        reason = await banmatch.rob_reason(db, g, me.id, user.id)
        if reason:
            return await ctx.send(reason, ephemeral=False)
        victim_bal = await db.balance(g, user.id)
        if victim_bal < ROB_MIN_VICTIM:
            return await ctx.send(f"{user.display_name} is too broke to be worth robbing.", ephemeral=False)
        left = await db.claim(g, me.id, "last_rob", self.bot.cooldowns.seconds(g, "rob"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"The cops are watching you. Try again in **{human_time(left)}**.", left), ephemeral=False)

        if random.random() < ROB_SUCCESS_CHANCE:
            amount = max(1, int(victim_bal * random.uniform(ROB_STEAL_MIN, ROB_STEAL_MAX)))
            if await db.transfer(g, user.id, me.id, amount):
                return await ctx.send(f"🕵️ **Heist!** {me.mention} robbed {user.mention} and got away with **{fmt(amount, g)}**!")
            return await ctx.send(f"{user.mention} spent their coins right before you struck. Nothing to steal.")
        # Failed attempts have no penalty. The cooldown still applies.
        await ctx.send(f"🕵️ {me.mention} tried to rob {user.mention}, but got spotted and slipped away with nothing.")

    @commands.hybrid_command(name="robimmunity", description="Admin: set the role that can't be robbed (no role clears it)")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def robimmunity(self, ctx: commands.Context, role: Optional[discord.Role] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("Only administrators can set rob immunity.", ephemeral=False)
        await self.bot.db.set_setting(ctx.guild.id, "rob_immune_role", role.id if role else None)
        if role is None:
            return await ctx.send("Rob immunity is off. Anyone can be robbed.", ephemeral=False)
        await ctx.send(f"Members with {role.mention} can't be robbed.", ephemeral=False, allowed_mentions=discord.AllowedMentions.none())

    # The income commands commands runs, in the order they're shown. Rob needs a target, so it isn't here.
    DOALL_COMMANDS = ("dig", "fish", "hunt", "slut", "work", "crime", "daily", "collect", "adventure", "exploration", "train")

    @staticmethod
    def _blocked_reason(e: Exception) -> str:
        """Say why a check stopped an income command inside !all. The check classes live in bot.py, which imports
        this cog, so they are matched by name here instead of imported."""
        kind = type(e).__name__
        if kind == "ChatRecentlyActive":
            return f"General chat is busy. Try again in {int(e.retry_after + 0.999)}s."
        if kind == "IncomeBlocked":
            return "Income is blocked in this channel right now."
        if kind == "ChannelRestricted":
            return "Commands are locked in this channel." if getattr(e, "locked", False) else \
                "Can't be used in this channel."
        return str(e) or "Blocked by a rule for this channel."

    async def _run_for_all(self, ctx: commands.Context, cmd: commands.Command, fights: list) -> dict:
        """Run one income command as if the member typed it. Returns its status ('ok', 'cooldown' or 'error'), what it
        said, the cash it gained or lost, how long it's on cooldown for, and the coins its pets added."""
        said: list[str] = []
        cooling: dict = {}

        class _Sent:
            async def edit(self, **kwargs):
                pass

            async def delete(self, **kwargs):
                pass

        async def capture(content=None, **kwargs):
            view = kwargs.get("view")
            if isinstance(view, RemindCard):          # a cooldown message: keep the time left, not the text
                cooling["left"] = view.seconds
                return _Sent()
            if view is not None:
                # an interactive message (a wild pet to fight): held back and posted below the !all card, so its buttons work
                keep = {k: kwargs[k] for k in ("embed", "embeds", "view", "allowed_mentions") if k in kwargs}
                fights.append((content, keep, view))
                return _Sent()
            said.append(_describe(content, kwargs.get("embed"), kwargs.get("embeds")))
            return _Sent()

        fake = copy.copy(ctx)                    # same author, guild and channel; replies are captured instead of sent
        fake.send = capture
        fake.reply = capture
        fake.interaction = None
        fake.command = cmd
        fake.invoked_with = cmd.name
        fake.invoked_subcommand = None
        fake.subcommand_passed = None
        fake.view = StringView("")
        fake.args, fake.kwargs = [], {}
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        before = await db.balance(g, uid)
        holder = petgain.start()
        status, text = "ok", ""
        try:
            await cmd.invoke(fake)               # runs the command's own checks and cooldown, same as typing it
            text = said[-1] if said else "Done."
            if "left" in cooling:
                status = "cooldown"
        except commands.CommandOnCooldown as e:
            status, cooling["left"] = "cooldown", e.retry_after
        except commands.CheckFailure as e:       # channel locks, income-channel blocks, general chat busy
            status, text = "blocked", self._blocked_reason(e)
        except commands.CommandError as e:
            status, text = "error", f"❌ {e}"
        except Exception:
            logging.exception("all: %s failed", cmd.name)
            status, text = "error", "❌ Something went wrong."
        gain = await db.balance(g, uid) - before
        # pet coins only count when the command actually paid out; pet lines are shown once, as a total, not per command
        text = "\n".join(line for line in text.split("\n") if "🐾" not in line).strip()
        return {"status": status, "text": text, "gain": gain, "left": cooling.get("left"),
                "pets": holder[0] if status == "ok" else 0}

    @commands.hybrid_command(name="all", description="Run every income command at once and see each result (roles set by admins)")
    @commands.guild_only()
    async def all_cmd(self, ctx: commands.Context):
        db, g = self.bot.db, ctx.guild.id
        allowed = await db.doall_roles(g)
        if not allowed:
            return await ctx.send("Nobody can use all yet. An admin adds roles with `allroles add @role`.", ephemeral=False)
        if not any(r.id in allowed for r in ctx.author.roles):
            return await ctx.send("You need to be boosting kakerou to use this", ephemeral=False)
        await ctx.defer()                        # the commands take a moment between them
        results = []
        fights: list = []                        # wild pets to fight, posted below the summary card
        for name in self.DOALL_COMMANDS:
            cmd = self.bot.get_command(name)
            if cmd is None:
                continue
            results.append((name.title(), await self._run_for_all(ctx, cmd, fights)))
        ran = [(name, r) for name, r in results if r["status"] == "ok"]
        cooling = [(name, r["left"]) for name, r in results if r["status"] == "cooldown"]
        net = sum(r["gain"] for _, r in results)

        fields = []
        for name, r in ran:
            gain = r["gain"]
            if gain > 0:
                line = f"+{fmt(gain, g)}"
            elif gain < 0:
                line = f"-{fmt(-gain, g)}"
            else:
                line = "No cash change"
            # the command's own text already states the amount, so the gain line is only a fallback for empty text
            value = r['text'][:1024] if r['text'] else f"**{line}**"
            fields.append((name, value, False))
        skipped = [r["text"] for _, r in results if r["status"] in ("blocked", "error")]
        if skipped:                              # one line per distinct reason, not one per command
            reasons = list(dict.fromkeys(skipped))
            fields.append(("⛔ Didn't run", "\n".join(f"• {text}" for text in reasons)[:1024], False))
        if cooling:
            fields.append(("⏳ On cooldown", "\n".join(f"• **{name}**: {human_time(left)}" for name, left in sorted(cooling, key=lambda c: c[1]))[:1024],
                           False))
        pet_total = sum(r["pets"] for _, r in ran)
        if pet_total:
            fields.append(("🐾 Pets", f"Pets added **{fmt(pet_total, g)}** in total", False))
        fields.append(("Total bios", f"{net:,}", False))
        embed = card(ctx.author, "🧰 All", "Every income command, in one go.", fields, None, WIN if ran else LIVE)
        await ctx.send(embed=embed)
        for content, keep, view in fights:       # each wild pet fight sits below the !all card, with working buttons
            view.message = await ctx.channel.send(content, **keep)
        reminded = [left for name, left in cooling if name not in ("Daily", "Collect")]   # daily and collect don't set the reminder
        if reminded:
            longest = max(reminded)
            await ctx.send(view=remind_card(ctx, f"⏳ Longest cooldown is up in **{human_time(longest)}**.", longest, "all"))

    @commands.hybrid_command(name="allroles", description="Admin: choose which roles can use all")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def all_roles(self, ctx: commands.Context, action: str, role: Optional[discord.Role] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("Only administrators can set who uses commands.", ephemeral=False)
        db, g = self.bot.db, ctx.guild.id
        action = action.lower()
        none = discord.AllowedMentions.none()
        if action == "list":
            ids = await db.doall_roles(g)
            if not ids:
                return await ctx.send("Nobody can use all yet.", ephemeral=False)
            return await ctx.send("Roles that can use all: " + ", ".join(f"<@&{rid}>" for rid in sorted(ids)),
                                  ephemeral=False, allowed_mentions=none)
        if action not in ("add", "remove") or role is None:
            return await ctx.send("Use `allroles add @role`, `allroles remove @role` or `allroles list`.", ephemeral=False)
        if action == "add":
            await db.doall_role_add(g, role.id)
            return await ctx.send(f"{role.mention} can use all.", ephemeral=False, allowed_mentions=none)
        if await db.doall_role_remove(g, role.id):
            return await ctx.send(f"{role.mention} can no longer use all.", ephemeral=False, allowed_mentions=none)
        await ctx.send(f"{role.mention} wasn't set for all.", ephemeral=False, allowed_mentions=none)

    @commands.hybrid_command(description="Collect the income from your roles (each role has its own cooldown)")
    @commands.guild_only()
    async def collect(self, ctx: commands.Context):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        income = await db.role_income(g)
        mine = {r.id: income[r.id] for r in me.roles if r.id in income}
        if not mine:
            return await ctx.send(f"None of your roles pay income. Admins can set that with `{db.prefix(g)}income set`.",
                                  ephemeral=False)
        applied, paid, waiting = await db.role_collect(g, me.id, mine)
        if not paid:
            soonest = min(waiting, key=lambda w: w[1])
            return await ctx.send(view=remind_card(ctx, f"Your role income isn't ready yet. Next one in **{human_time(soonest[1])}**.", soonest[1], "collect"), ephemeral=False)
        extra = await hidden_pet_bonus(db, g, me.id, "collect", applied)
        if extra:
            await db.add(g, me.id, extra)
        total = sum(a for _, a in paid)
        msg = f"💰 Collected **{fmt(applied, g)}** from your roles:\n" + "\n".join(
            f"<@&{rid}>: **{fmt(amt, g)}**" for rid, amt in paid)
        if applied < total:
            msg += "\n⚠️ Your cash limit cut this payout short."
        if waiting:
            msg += "\n⏳ Still cooling down: " + ", ".join(f"<@&{rid}> ({human_time(s)})" for rid, s in waiting)
        await ctx.send(msg, allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_group(name="income", description="Income for roles, collected with /collect", fallback="view")
    @commands.guild_only()
    async def income(self, ctx: commands.Context):
        g = ctx.guild.id
        rows = await self.bot.db.role_income(g)
        if not rows:
            return await ctx.send(f"No role pays income yet. Admins can add one with `{self.bot.db.prefix(g)}income set`.",
                                  ephemeral=False)
        lines = [f"<@&{rid}>: **{fmt(amt, g)}** every " + (fmt_duration(cd) if cd else "use (no cooldown)")
                 for rid, (amt, cd) in sorted(rows.items(), key=lambda kv: -kv[1][0])]
        await ctx.send(embed=discord.Embed(title="Role income", description="\n".join(lines)),
                       allowed_mentions=discord.AllowedMentions.none())

    @income.command(name="set", description="Admin: set how much a role earns from /collect, and its cooldown")
    @commands.guild_only()
    @app_commands.describe(role="Role that earns income", amount="Coins paid each time",
                           cooldown="Time between collects, e.g. 30m, 1h, 1d (0 for none)")
    async def income_set(self, ctx: commands.Context, role: discord.Role,
                         amount: commands.Range[int, 1, 10**12], cooldown: str):
        perms = ctx.author.guild_permissions
        if not (perms.administrator):
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        seconds = parse_duration(cooldown)
        if seconds is None or seconds > MAX_COOLDOWN:
            return await ctx.send("Give a cooldown like `30m`, `1h`, `1d` or `0`.", ephemeral=False)
        g = ctx.guild.id
        await self.bot.db.role_income_set(g, role.id, amount, seconds)
        when = fmt_duration(seconds) if seconds else "use (no cooldown)"
        await ctx.send(f"{role.mention} now earns **{fmt(amount, g)}** from `/collect` every {when}.",
                       allowed_mentions=discord.AllowedMentions.none())

    @income.command(name="remove", description="Admin: stop a role earning income from /collect")
    @commands.guild_only()
    async def income_remove(self, ctx: commands.Context, role: discord.Role):
        perms = ctx.author.guild_permissions
        if not (perms.administrator):
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        if await self.bot.db.role_income_remove(ctx.guild.id, role.id):
            await ctx.send(f"{role.mention} no longer earns income.", allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send(f"{role.mention} doesn't earn income.", ephemeral=False,
                           allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_group(name="houseedge", description="Admin: give roles a better house edge on casino games",
                           fallback="view")
    @commands.guild_only()
    async def houseedge(self, ctx: commands.Context):
        rows = await self.bot.db.role_house_edges(ctx.guild.id)
        if not rows:
            return await ctx.send(f"No role has a custom house edge. The server edge is {round((1 - config.HOUSE_EDGE) * 100, 2)}%. "
                                  f"Admins can add one with `{self.bot.db.prefix(ctx.guild.id)}houseedge set @role 1`.",
                                  ephemeral=False)
        lines = [f"<@&{rid}>: **{pct:g}%**" for rid, pct in sorted(rows.items(), key=lambda kv: kv[1])]
        await ctx.send(embed=discord.Embed(title="Role house edges",
                                           description="\n".join(lines) + "\n\nA member gets the lowest edge of their roles. "
                                           f"Everyone else pays {round((1 - config.HOUSE_EDGE) * 100, 2)}%."),
                       allowed_mentions=discord.AllowedMentions.none())

    @houseedge.command(name="set", description="Admin: set the house edge percent for a role, e.g. 1 for 1%")
    @commands.guild_only()
    @app_commands.describe(role="Role that gets this edge", percent="House edge as a percent, from 0 to 99.99")
    async def houseedge_set(self, ctx: commands.Context, role: discord.Role, percent: commands.Range[float, 0.0, 99.99]):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        await self.bot.db.role_house_edge_set(ctx.guild.id, role.id, percent)
        await ctx.send(f"{role.mention} now has a **{percent:g}%** house edge on casino games.",
                       allowed_mentions=discord.AllowedMentions.none())

    @houseedge.command(name="remove", description="Admin: remove a role's custom house edge")
    @commands.guild_only()
    async def houseedge_remove(self, ctx: commands.Context, role: discord.Role):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        if await self.bot.db.role_house_edge_remove(ctx.guild.id, role.id):
            await ctx.send(f"{role.mention} is back on the server house edge.", allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send(f"{role.mention} has no custom house edge.", ephemeral=False,
                           allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_group(name="petboost", description="Admin: give roles better odds of rare pets",
                           fallback="view")
    @commands.guild_only()
    async def petboost(self, ctx: commands.Context):
        rows = await self.bot.db.role_pet_boosts(ctx.guild.id)
        if not rows:
            return await ctx.send(f"No role has a pet boost. Admins can add one with "
                                  f"`{self.bot.db.prefix(ctx.guild.id)}petboost set @role 5`.", ephemeral=False)
        lines = [f"<@&{rid}>: **+{pct:g}%**" for rid, pct in sorted(rows.items(), key=lambda kv: -kv[1])]
        await ctx.send(embed=discord.Embed(title="Role pet boosts",
                                           description="\n".join(lines) + "\n\nA member gets the best boost of their roles. "
                                           "It raises the odds of Epic and Legendary pets when exploring and at the pet merchant."),
                       allowed_mentions=discord.AllowedMentions.none())

    @petboost.command(name="set", description="Admin: set a role's pet boost, up to 10 percent")
    @commands.guild_only()
    @app_commands.describe(role="Role that gets the boost", percent="Boost as a percent, from 0 to 10")
    async def petboost_set(self, ctx: commands.Context, role: discord.Role, percent: commands.Range[float, 0.0, 10.0]):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        await self.bot.db.role_pet_boost_set(ctx.guild.id, role.id, percent)
        await ctx.send(f"{role.mention} now gets a **+{percent:g}%** boost to Epic and Legendary pets.",
                       allowed_mentions=discord.AllowedMentions.none())

    @petboost.command(name="remove", description="Admin: remove a role's pet boost")
    @commands.guild_only()
    async def petboost_remove(self, ctx: commands.Context, role: discord.Role):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        if await self.bot.db.role_pet_boost_remove(ctx.guild.id, role.id):
            await ctx.send(f"{role.mention} no longer gets a pet boost.", allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send(f"{role.mention} has no pet boost.", ephemeral=False,
                           allowed_mentions=discord.AllowedMentions.none())

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Chat money: pay a member for a message, once per cooldown. Commands don't count."""
        if message.author.bot or message.guild is None:
            return
        g = message.guild.id
        if message.content.startswith(self.bot.db.prefix(g)):
            return
        s = self.bot.db.settings(g)
        if s["chat_amount"] <= 0:
            return
        await self.bot.db.claim(g, message.author.id, "last_chat", s["chat_cooldown"], s["chat_amount"])

    @commands.hybrid_group(name="chatmoney", description="Money for chatting", fallback="view")
    @commands.guild_only()
    async def chatmoney(self, ctx: commands.Context):
        s = self.bot.db.settings(ctx.guild.id)
        if s["chat_amount"] <= 0:
            return await ctx.send("Chat money is off. Admins can turn it on with `chatmoney set`.", ephemeral=False)
        await ctx.send(f"Members earn **{fmt(s['chat_amount'], ctx.guild.id)}** for a message, once every "
                       f"{fmt_duration(s['chat_cooldown']) if s['chat_cooldown'] else 'message (no cooldown)'}.",
                       ephemeral=False)

    @chatmoney.command(name="set", description="Admin: set the chat money amount and cooldown (amount 0 turns it off)")
    @commands.guild_only()
    @app_commands.describe(amount="Coins per message (0 turns it off)", cooldown="Time between payouts, e.g. 30s, 1m")
    async def chatmoney_set(self, ctx: commands.Context, amount: commands.Range[int, 0, 10**9], cooldown: str):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
        seconds = parse_duration(cooldown)
        if seconds is None or seconds > MAX_COOLDOWN:
            return await ctx.send("Give a cooldown like `30s`, `1m` or `0`.", ephemeral=False)
        g, db = ctx.guild.id, self.bot.db
        await db.set_setting(g, "chat_amount", amount)
        await db.set_setting(g, "chat_cooldown", seconds)
        if amount == 0:
            return await ctx.send("Chat money is off.", ephemeral=False)
        await ctx.send(f"Members now earn **{fmt(amount, g)}** per message, once every "
                       f"{fmt_duration(seconds) if seconds else 'message (no cooldown)'}.", ephemeral=False)

    @commands.hybrid_group(name="leaderboard", description="Richest members in this server (net worth, cash + bank)",
                           aliases=["lb", "top"], invoke_without_command=True)
    @commands.guild_only()
    async def leaderboard(self, ctx: commands.Context):
        rows = await self.bot.db.ranked(ctx.guild.id, "net")
        view = RankView(ctx.author.id, ctx.guild.id, rows, "Leaderboard (net worth)")
        await ctx.send(embed=view.embed(), view=view, allowed_mentions=discord.AllowedMentions.none())

    @leaderboard.command(name="cash", description="Richest members by cash on hand")
    @commands.guild_only()
    async def leaderboard_cash(self, ctx: commands.Context):
        rows = await self.bot.db.ranked(ctx.guild.id, "cash")
        view = RankView(ctx.author.id, ctx.guild.id, rows, "Leaderboard (cash)")
        await ctx.send(embed=view.embed(), view=view, allowed_mentions=discord.AllowedMentions.none())

    @leaderboard.command(name="invites", description="Members who have brought in the most people who are still here")
    @commands.guild_only()
    async def leaderboard_invites(self, ctx: commands.Context):
        rows = await self.bot.db.invite_leaderboard(ctx.guild.id, 100)
        view = RankView(ctx.author.id, ctx.guild.id, rows, "Leaderboard (invites)", money=False)
        await ctx.send(embed=view.embed(), view=view, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Economy(bot))
