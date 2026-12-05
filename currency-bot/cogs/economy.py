import random

import discord
from discord import app_commands
from discord.ext import commands

from config import (DAILY_AMOUNT, DAILY_COOLDOWN, MAX_BET, ROB_COOLDOWN, ROB_FINE,
                    ROB_MIN_ROBBER, ROB_MIN_VICTIM, ROB_STEAL_MAX, ROB_STEAL_MIN,
                    ROB_SUCCESS_CHANCE, WORK_COOLDOWN, WORK_MAX, WORK_MIN, fmt)


def human_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return " ".join(p for p in (f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if not h else "") if p)


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(description="Check your balance (or someone else's)")
    @app_commands.guild_only()
    async def balance(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        bal = await self.bot.db.balance(interaction.guild_id, user.id)
        await interaction.response.send_message(f"**{user.display_name}** has {fmt(bal, interaction.guild_id)}")

    @app_commands.command(description="Claim your daily reward")
    @app_commands.guild_only()
    async def daily(self, interaction: discord.Interaction):
        left = await self.bot.db.claim(
            interaction.guild_id, interaction.user.id, "last_daily", DAILY_COOLDOWN, DAILY_AMOUNT
        )
        if left:
            return await interaction.response.send_message(
                f"Come back in **{human_time(left)}** for your next daily.", ephemeral=True
            )
        await interaction.response.send_message(f"You claimed your daily {fmt(DAILY_AMOUNT, interaction.guild_id)}!")

    @app_commands.command(description="Work a quick job for some coins")
    @app_commands.guild_only()
    async def work(self, interaction: discord.Interaction):
        pay = random.randint(WORK_MIN, WORK_MAX)
        left = await self.bot.db.claim(interaction.guild_id, interaction.user.id, "last_work", WORK_COOLDOWN, pay)
        if left:
            return await interaction.response.send_message(
                f"You're tired. Try again in **{human_time(left)}**.", ephemeral=True
            )
        await interaction.response.send_message(f"You worked hard and earned {fmt(pay, interaction.guild_id)}.")

    @app_commands.command(description="Give coins to another member")
    @app_commands.guild_only()
    async def give(self, interaction: discord.Interaction, user: discord.Member,
                   amount: app_commands.Range[int, 1, MAX_BET]):
        if user.bot or user.id == interaction.user.id:
            return await interaction.response.send_message("Pick a different member.", ephemeral=True)
        ok = await self.bot.db.transfer(interaction.guild_id, interaction.user.id, user.id, amount)
        if not ok:
            return await interaction.response.send_message("That failed: you may not have enough coins, or they're at the max cash limit.", ephemeral=True)
        await interaction.response.send_message(f"{interaction.user.mention} gave {fmt(amount, interaction.guild_id)} to {user.mention}.")

    @app_commands.command(description="Try to steal coins from another member (risky!)")
    @app_commands.guild_only()
    async def rob(self, interaction: discord.Interaction, user: discord.Member):
        db, g, me = self.bot.db, interaction.guild_id, interaction.user
        if user.bot or user.id == me.id:
            return await interaction.response.send_message("Pick a different target.", ephemeral=True)

        victim_bal = await db.balance(g, user.id)
        robber_bal = await db.balance(g, me.id)
        if victim_bal < ROB_MIN_VICTIM:
            return await interaction.response.send_message(
                f"{user.display_name} is too broke to be worth robbing.", ephemeral=True
            )
        if robber_bal < ROB_MIN_ROBBER:
            return await interaction.response.send_message(
                f"You need at least {fmt(ROB_MIN_ROBBER, interaction.guild_id)} to cover the fine if you get caught.", ephemeral=True
            )
        left = await db.claim(g, me.id, "last_rob", ROB_COOLDOWN)
        if left:
            return await interaction.response.send_message(
                f"The cops are watching you. Try again in **{human_time(left)}**.", ephemeral=True
            )

        if random.random() < ROB_SUCCESS_CHANCE:
            amount = max(1, int(victim_bal * random.uniform(ROB_STEAL_MIN, ROB_STEAL_MAX)))
            if await db.transfer(g, user.id, me.id, amount):
                return await interaction.response.send_message(
                    f"🕵️ {me.mention} robbed {user.mention} and got away with {fmt(amount, interaction.guild_id)}!"
                )
            return await interaction.response.send_message(
                f"{user.mention} spent their coins right before you struck. Nothing to steal."
            )
        fine = max(1, int(robber_bal * ROB_FINE))
        await db.transfer(g, me.id, user.id, fine)
        await interaction.response.send_message(
            f"🚔 {me.mention} got caught trying to rob {user.mention} and paid them {fmt(fine, interaction.guild_id)} in damages!"
        )

    @app_commands.command(description="Richest members in this server")
    @app_commands.guild_only()
    async def leaderboard(self, interaction: discord.Interaction):
        rows = await self.bot.db.top(interaction.guild_id)
        lines = [f"**{i}.** <@{uid}>: {fmt(bal, interaction.guild_id)}" for i, (uid, bal) in enumerate(rows, 1)]
        embed = discord.Embed(title="Leaderboard", description="\n".join(lines) or "Nobody yet!")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Economy(bot))
