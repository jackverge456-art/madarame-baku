import discord
from discord import app_commands
from discord.ext import commands

from config import fmt
from utils import Amount, parse_amount

AMOUNT_HELP = "A number (1000, 2k, 1.5m) or 'all'"


class Bank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(description="Check your balance and leaderboard position")
    @app_commands.guild_only()
    async def money(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        g = interaction.guild_id
        cash, bank = await self.bot.db.accounts(g, user.id)
        rank, total = await self.bot.db.rank(g, user.id)
        embed = discord.Embed(title=f"{user.display_name}'s money")
        embed.add_field(name="Cash", value=fmt(cash, g))
        embed.add_field(name="Bank", value=fmt(bank, g))
        embed.add_field(name="Net worth", value=fmt(cash + bank, g))
        embed.set_footer(text=f"Leaderboard position: #{rank} of {total}")
        await interaction.response.send_message(embed=embed)

    async def _move(self, interaction: discord.Interaction, amount: str, to_bank: bool):
        ok, value = parse_amount(amount)
        if not ok:
            return await interaction.response.send_message(
                "Enter a positive amount like `500`, `2k` or `all`.", ephemeral=True
            )
        g = interaction.guild_id
        status, n = await self.bot.db.move(g, interaction.user.id, value, to_bank)
        source, dest = ("cash", "bank") if to_bank else ("bank", "cash")
        if status == "empty":
            msg = f"You have nothing in your {source}."
        elif status == "insufficient":
            msg = f"You only have {fmt(n, g)} in your {source}."
        elif status == "full":
            msg = (f"Your {dest} is full." if n == 0
                   else f"Your {dest} can only hold {fmt(n, g)} more.")
        else:
            cash, bank = await self.bot.db.accounts(g, interaction.user.id)
            verb = "Deposited" if to_bank else "Withdrew"
            return await interaction.response.send_message(
                f"{verb} {fmt(n, g)}.\nCash: {fmt(cash, g)} | Bank: {fmt(bank, g)}"
            )
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(description="Deposit money to your bank")
    @app_commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def deposit(self, interaction: discord.Interaction, amount: str):
        await self._move(interaction, amount, True)

    @app_commands.command(description="Withdraw money from your bank")
    @app_commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def withdraw(self, interaction: discord.Interaction, amount: str):
        await self._move(interaction, amount, False)

    @app_commands.command(name="give-money", description="Give your money to another member")
    @app_commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give_money(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        db, g, me = self.bot.db, interaction.guild_id, interaction.user
        if user.bot or user.id == me.id:
            return await interaction.response.send_message("Pick a different member.", ephemeral=True)
        ok, value = parse_amount(amount)
        if not ok:
            return await interaction.response.send_message(
                "Enter a positive amount like `500`, `2k` or `all`.", ephemeral=True
            )
        cash = await db.balance(g, me.id)
        value = cash if value is None else value
        if value <= 0 or value > cash:
            return await interaction.response.send_message(
                f"You only have {fmt(cash, g)} in cash.", ephemeral=True
            )
        cap = db.settings(g)["max_cash"]
        if cap is not None:
            theirs = await db.balance(g, user.id)
            if theirs + value > cap:
                room = max(cap - theirs, 0)
                return await interaction.response.send_message(
                    f"{user.display_name} can only hold {fmt(room, g)} more cash.", ephemeral=True
                )
        if not await db.transfer(g, me.id, user.id, value):
            return await interaction.response.send_message("That transfer failed, try again.", ephemeral=True)
        await interaction.response.send_message(f"{me.mention} gave {fmt(value, g)} to {user.mention}.")
        await self.bot.audit(g, f"💸 {me.mention} gave {fmt(value, g)} to {user.mention}.")


async def setup(bot):
    await bot.add_cog(Bank(bot))
