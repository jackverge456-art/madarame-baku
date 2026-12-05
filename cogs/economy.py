from reminders import remind_card
import activity
import random
from typing import Optional

import discord
from discord.ext import commands

from discord import app_commands

from config import (CRIME_FINE_MULT, CRIME_REWARD_MULT, CRIME_SUCCESS_CHANCE, DEBT_MULT, PET_BONUS, PETS, RARITIES,
                    ROB_FINE, ROB_MIN_VICTIM, ROB_STEAL_MAX, ROB_STEAL_MIN, ROB_SUCCESS_CHANCE,
                    daily_amount, fmt, work_range)
from cooldowns import MAX_COOLDOWN, fmt_duration, parse_duration
from utils import roll_pet, roll_pet_bonuses
from cogs.pvp import start_wild_encounter


def human_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return " ".join(p for p in (f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if not h else "") if p)


# Flavour lines for /work and /exploration. {} is the amount earned.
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
        left = await self.bot.db.claim(g, ctx.author.id, "last_daily", self.bot.cooldowns.seconds(g, "daily"), amount)
        if left:
            return await ctx.send(view=remind_card(ctx, f"Come back in **{human_time(left)}** for your next daily.", left), ephemeral=True)
        msg = f"🎁 **Daily claimed!** You got **{fmt(amount, g)}**."
        await ctx.send(msg + await self.pet_bonus_text(g, ctx.author.id, base))

    @commands.hybrid_command(description="Work a quick job for some coins")
    @commands.guild_only()
    async def work(self, ctx: commands.Context):
        g = ctx.guild.id
        base = self.bot.db.settings(g)["base_rate"]
        pay = random.randint(*work_range(base))
        left = await self.bot.db.claim(g, ctx.author.id, "last_work", self.bot.cooldowns.seconds(g, "work"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're tired. Try again in **{human_time(left)}**.", left), ephemeral=True)
        msg = "💼 " + random.choice(WORK_LINES).format(f"**{fmt(pay, g)}**") + "."
        msg += await self.pet_bonus_text(g, ctx.author.id, base)
        await ctx.send(msg)

    @commands.hybrid_command(description="Explore for coins. You might run into a wild pet you have to beat")
    @commands.guild_only()
    async def exploration(self, ctx: commands.Context):
        db, g, uid = self.bot.db, ctx.guild.id, ctx.author.id
        base = db.settings(g)["base_rate"]
        pay = random.randint(*work_range(base))
        left = await db.claim(g, uid, "last_exploration", self.bot.cooldowns.seconds(g, "exploration"), pay)
        if left:
            return await ctx.send(view=remind_card(ctx, f"You're tired. Try again in **{human_time(left)}**.", left), ephemeral=True)
        msg = "🧭 " + random.choice(EXPLORE_LINES).format(f"**{fmt(pay, g)}**") + "."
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
            return await ctx.send(view=remind_card(ctx, f"The cops are still looking for you. Lay low for **{human_time(left)}**.", left), ephemeral=True)
        base = db.settings(g)["base_rate"]
        if random.random() < CRIME_SUCCESS_CHANCE:
            reward = max(1, round(base * random.uniform(*CRIME_REWARD_MULT)))
            await db.add(g, uid, reward)
            deed = random.choice(["robbed a jewelry store", "hacked a bank", "ran a street race", "pulled off a heist",
                                  "smuggled a crate of contraband", "cracked a safe"])
            msg = f"🦹 **Score!** You {deed} and got away with **{fmt(reward, g)}**!"
            return await ctx.send(msg + await self.pet_bonus_text(g, uid, base))
        fine = max(1, round(base * random.uniform(*CRIME_FINE_MULT)))
        status, amount = await db.fine(g, uid, fine, DEBT_MULT)
        if status == "paid":
            return await ctx.send(f"🚔 **Busted!** You got caught and paid a **{fmt(amount, g)}** fine.")
        await ctx.send(f"🚔 **Busted!** You couldn't cover the **{fmt(fine, g)}** fine, so **{fmt(amount, g)}** was "
                       f"added to your debt. Clear it with `{db.prefix(g)}repay`.")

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
        if not (perms.administrator or perms.manage_guild):
            return await ctx.send("You need the Manage Server permission to use that.", ephemeral=True)
        g = ctx.guild.id
        await self.bot.db.set_setting(g, "base_rate", amount)
        low, high = work_range(amount)
        await ctx.send(f"Base rate is now **{fmt(amount, g)}**.\n"
                       f"Daily: {fmt(daily_amount(amount), g)} | Work: {fmt(low, g)} to {fmt(high, g)}")
        await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the economy base rate to {fmt(amount, g)}")

    @commands.hybrid_command(description="Try to steal coins from another member (risky!)")
    @commands.guild_only()
    async def rob(self, ctx: commands.Context, user: discord.Member):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        if user.bot or user.id == me.id:
            return await ctx.send("Pick a different target.", ephemeral=True)

        victim_bal = await db.balance(g, user.id)
        if victim_bal < ROB_MIN_VICTIM:
            return await ctx.send(f"{user.display_name} is too broke to be worth robbing.", ephemeral=True)
        left = await db.claim(g, me.id, "last_rob", self.bot.cooldowns.seconds(g, "rob"))
        if left:
            return await ctx.send(view=remind_card(ctx, f"The cops are watching you. Try again in **{human_time(left)}**.", left), ephemeral=True)

        if random.random() < ROB_SUCCESS_CHANCE:
            amount = max(1, int(victim_bal * random.uniform(ROB_STEAL_MIN, ROB_STEAL_MAX)))
            if await db.transfer(g, user.id, me.id, amount):
                return await ctx.send(f"🕵️ **Heist!** {me.mention} robbed {user.mention} and got away with **{fmt(amount, g)}**!")
            return await ctx.send(f"{user.mention} spent their coins right before you struck. Nothing to steal.")

        base = db.settings(g)["base_rate"]
        robber_bal = await db.balance(g, me.id)
        fine = max(base, round(robber_bal * ROB_FINE))
        status, amount = await db.fine(g, me.id, fine, DEBT_MULT, victim=user.id)
        if status == "paid":
            return await ctx.send(f"🚔 **Busted!** {me.mention} got caught robbing {user.mention} and paid them **{fmt(amount, g)}** in damages.")
        await ctx.send(f"🚔 **Busted!** {me.mention} got caught robbing {user.mention} and couldn't cover the "
                       f"**{fmt(fine, g)}** damages, so **{fmt(amount, g)}** was added to their debt.")

    @commands.hybrid_command(description="Collect the income from your roles (each role has its own cooldown)")
    @commands.guild_only()
    async def collect(self, ctx: commands.Context):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        income = await db.role_income(g)
        mine = {r.id: income[r.id] for r in me.roles if r.id in income}
        if not mine:
            return await ctx.send(f"None of your roles pay income. Admins can set that with `{db.prefix(g)}income set`.",
                                  ephemeral=True)
        applied, paid, waiting = await db.role_collect(g, me.id, mine)
        if not paid:
            soonest = min(waiting, key=lambda w: w[1])
            return await ctx.send(view=remind_card(ctx, f"Your role income isn't ready yet. Next one in **{human_time(soonest[1])}**.", soonest[1], "collect"), ephemeral=True)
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
                                  ephemeral=True)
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
        if not (perms.administrator or perms.manage_guild):
            return await ctx.send("You need the Manage Server permission to use that.", ephemeral=True)
        seconds = parse_duration(cooldown)
        if seconds is None or seconds > MAX_COOLDOWN:
            return await ctx.send("Give a cooldown like `30m`, `1h`, `1d` or `0`.", ephemeral=True)
        g = ctx.guild.id
        await self.bot.db.role_income_set(g, role.id, amount, seconds)
        when = fmt_duration(seconds) if seconds else "use (no cooldown)"
        await ctx.send(f"{role.mention} now earns **{fmt(amount, g)}** from `/collect` every {when}.",
                       allowed_mentions=discord.AllowedMentions.none())

    @income.command(name="remove", description="Admin: stop a role earning income from /collect")
    @commands.guild_only()
    async def income_remove(self, ctx: commands.Context, role: discord.Role):
        perms = ctx.author.guild_permissions
        if not (perms.administrator or perms.manage_guild):
            return await ctx.send("You need the Manage Server permission to use that.", ephemeral=True)
        if await self.bot.db.role_income_remove(ctx.guild.id, role.id):
            await ctx.send(f"{role.mention} no longer earns income.", allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send(f"{role.mention} doesn't earn income.", ephemeral=True,
                           allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(description="Richest members in this server", aliases=["lb", "top"])
    @commands.guild_only()
    async def leaderboard(self, ctx: commands.Context):
        g = ctx.guild.id
        rows = await self.bot.db.top(g)
        lines = [f"**{i}.** <@{uid}>: {fmt(bal, g)}" for i, (uid, bal) in enumerate(rows, 1)]
        embed = discord.Embed(title="Leaderboard", description="\n".join(lines) or "Nobody yet!")
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Economy(bot))
