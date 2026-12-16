from reminders import remind_card
from favourites import ping_favourites
import activity
import random
from typing import Optional

import discord
from discord.ext import commands

from discord import app_commands

from config import (SLUT_COOLDOWN, SLUT_FINE_MULT, SLUT_REWARD_MULT, SLUT_SUCCESS_CHANCE, CRIME_DEBT_REDUCTION, CRIME_FINE_MULT, CRIME_REWARD_MULT, CRIME_SUCCESS_CHANCE, DEBT_MULT,
                    DIG_MULT, FISH_MULT, HUNT_MULT, PET_BONUS, PETS, RARITIES,
                    ROB_MIN_VICTIM, ROB_STEAL_MAX, ROB_STEAL_MIN, ROB_SUCCESS_CHANCE,
                    daily_amount, fmt, work_range)
from cooldowns import MAX_COOLDOWN, fmt_duration, parse_duration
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

    def __init__(self, author_id: int, guild_id: int, rows: list[tuple[int, int]], title: str):
        super().__init__(timeout=300)
        self.author_id, self.g, self.rows, self.title = author_id, guild_id, rows, title
        self.page = 0
        self.pages = max(1, -(-len(rows) // PAGE_SIZE))
        self._sync()

    def embed(self) -> discord.Embed:
        start = self.page * PAGE_SIZE
        chunk = self.rows[start:start + PAGE_SIZE]
        lines = [f"**{start + i}.** <@{uid}>: {fmt(value, self.g)}" for i, (uid, value) in enumerate(chunk, 1)]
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
        left = await self.bot.db.claim(g, ctx.author.id, "last_daily", self.bot.cooldowns.seconds(g, "daily"), amount)
        if left:
            return await ctx.send(view=remind_card(ctx, f"Come back in **{human_time(left)}** for your next daily.", left), ephemeral=False)
        msg = f"🎁 **Daily claimed!** You got **{fmt(amount, g)}**."
        await ctx.send(msg + await self.pet_bonus_text(g, ctx.author.id, base))

    @commands.hybrid_command(description="Work a quick job for some coins")
    @commands.guild_only()
    async def work(self, ctx: commands.Context):
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        pay = random.randint(*work_range(base))
        pay += await hidden_pet_bonus(self.bot.db, g, ctx.author.id, "work", pay)
        left = await self.bot.db.claim(g, ctx.author.id, "last_work", self.bot.cooldowns.seconds(g, "work"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're tired. Try again in **{human_time(left)}**.", left), ephemeral=False)
        msg = "💼 " + random.choice(WORK_LINES).format(f"**{fmt(pay, g)}**") + "."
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
            msg += f"\n🐾 Your {boost_rarity} pet added **{fmt(boost_pay - base_pay, g)}**."
        msg += await self.pet_bonus_text(g, uid, base)
        owned_items = await db.items_owned(g, uid)
        lure = "mythic_lure" in owned_items
        pet_id = roll_pet(g, lure)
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

    @commands.hybrid_command(description="Try to steal coins from another member (risky!)")
    @commands.guild_only()
    async def rob(self, ctx: commands.Context, user: discord.Member):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        if user.bot or user.id == me.id:
            return await ctx.send("Pick a different target.", ephemeral=False)
        immune = db.settings(g).get("rob_immune_role")
        if immune and user.get_role(immune) is not None:
            return await ctx.send(f"{user.display_name} has rob immunity and can't be robbed.", ephemeral=False)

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


async def setup(bot):
    await bot.add_cog(Economy(bot))
