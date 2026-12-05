from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import MAX_BET, fmt
from utils import group_help, parse_amount

AMOUNT_HELP = "A number (1000, 2k, 1.5m) or 'all'"
BAD_AMOUNT = "Enter a positive amount like `500`, `2k` or `all`."


class Bank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="money", description="Check your balance and leaderboard position",
                           aliases=["bank"], fallback="view")
    @commands.guild_only()
    async def money(self, ctx: commands.Context, user: Optional[discord.Member] = None):
        user = user or ctx.author
        g = ctx.guild.id
        cash, bank = await self.bot.db.accounts(g, user.id)
        rank, total = await self.bot.db.rank(g, user.id)
        embed = discord.Embed(title=f"{user.display_name}'s money")
        embed.add_field(name="Cash", value=fmt(cash, g))
        embed.add_field(name="Bank", value=fmt(bank, g))
        embed.add_field(name="Net worth", value=fmt(cash + bank, g))
        debt = await self.bot.db.debt(g, user.id)
        if debt:
            embed.add_field(name="Debt", value=fmt(debt, g))
        embed.set_footer(text=f"Leaderboard position: #{rank} of {total}")
        await ctx.send(embed=embed)

    @money.group(name="audit", description="Money audit log settings")
    @commands.guild_only()
    async def money_audit(self, ctx: commands.Context):
        await group_help(ctx)

    @money_audit.command(name="log", description="Manage the audit log channel for money transactions")
    @commands.guild_only()
    @app_commands.describe(channel="Channel to log to", disable="Turn the audit log off")
    async def money_audit_log(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None,
                              disable: bool = False):
        perms = ctx.author.guild_permissions
        if not (perms.administrator or perms.manage_guild):
            return await ctx.send("You need the Manage Server permission to use that.", ephemeral=True)
        db, g = self.bot.db, ctx.guild.id
        if disable:
            await db.set_setting(g, "audit_channel", None)
            return await ctx.send("Money audit log disabled.")
        if channel is None:
            current = db.settings(g)["audit_channel"]
            return await ctx.send(f"Audit log channel: <#{current}>" if current else "No audit log channel is set.")
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await ctx.send(f"I need View Channel, Send Messages and Embed Links in {channel.mention}.",
                                  ephemeral=True)
        await db.set_setting(g, "audit_channel", channel.id)
        await ctx.send(f"Money transactions will be logged in {channel.mention}.")
        await self.bot.audit(g, f"📜 {ctx.author.mention} enabled the money audit log here.")

    async def _move(self, ctx: commands.Context, amount: str, to_bank: bool):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        ok, value = parse_amount(amount)
        if not to_bank:
            # Withdrawing: anything that isn't a valid amount, or is more than they can take out, gets the max instead
            most = await db.max_withdraw(g, uid)
            if not ok or (value is not None and value > most):
                return await ctx.send(f"You can withdraw up to **{fmt(most, g)}** right now.", ephemeral=True)
        elif not ok:
            return await ctx.send(BAD_AMOUNT, ephemeral=True)
        status, n = await db.move(g, uid, value, to_bank)
        source, dest = ("cash", "bank") if to_bank else ("bank", "cash")
        if status == "empty":
            msg = f"You have nothing in your {source}."
        elif status == "insufficient":
            msg = f"You only have {fmt(n, g)} in your {source}."
        elif status == "full":
            msg = f"Your {dest} is full." if n == 0 else f"Your {dest} can only hold {fmt(n, g)} more."
        else:
            cash, bank = await db.accounts(g, uid)
            verb = "Deposited" if to_bank else "Withdrew"
            return await ctx.send(f"{verb} {fmt(n, g)}.\nCash: {fmt(cash, g)} | Bank: {fmt(bank, g)}")
        await ctx.send(msg, ephemeral=True)

    @commands.hybrid_command(description="Deposit money to your bank", aliases=["dep"])
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def deposit(self, ctx: commands.Context, amount: str):
        await self._move(ctx, amount, True)

    @commands.hybrid_command(description="Withdraw money from your bank", aliases=["with"])
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def withdraw(self, ctx: commands.Context, amount: str):
        await self._move(ctx, amount, False)

    @commands.hybrid_command(description="Pay off your debt from cash (from failed crimes and robs)")
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def repay(self, ctx: commands.Context, amount: str = "all"):
        ok, value = parse_amount(amount)
        if not ok:
            return await ctx.send(BAD_AMOUNT, ephemeral=True)
        g = ctx.guild.id
        status, paid, left = await self.bot.db.repay(g, ctx.author.id, value)
        if status == "none":
            await ctx.send("You don't owe anything.", ephemeral=True)
        elif status == "nocash":
            await ctx.send(f"You have no cash to pay your debt of {fmt(left, g)}.", ephemeral=True)
        elif status == "insufficient":
            await ctx.send(f"You only have {fmt(paid, g)} in cash.", ephemeral=True)
        else:
            await ctx.send(f"💸 {ctx.author.mention} paid **{fmt(paid, g)}** of their debt. Debt left: **{fmt(left, g)}**.")

    @commands.hybrid_group(name="give", description="Give coins to another member", fallback="coins")
    @commands.guild_only()
    async def give(self, ctx: commands.Context, user: discord.Member, amount: commands.Range[int, 1, MAX_BET]):
        g = ctx.guild.id
        if user.bot or user.id == ctx.author.id:
            return await ctx.send("Pick a different member.", ephemeral=True)
        ok = await self.bot.db.transfer(g, ctx.author.id, user.id, amount)
        if not ok:
            return await ctx.send(
                "That failed: you may not have enough coins, or they're at the max cash limit.", ephemeral=True
            )
        await ctx.send(f"{ctx.author.mention} gave {fmt(amount, g)} to {user.mention}.")

    @give.command(name="money", description="Give your money to another member (supports 2k, 1.5m, all)")
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give_money(self, ctx: commands.Context, user: discord.Member, amount: str):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        if user.bot or user.id == me.id:
            return await ctx.send("Pick a different member.", ephemeral=True)
        ok, value = parse_amount(amount)
        if not ok:
            return await ctx.send(BAD_AMOUNT, ephemeral=True)
        cash = await db.balance(g, me.id)
        value = cash if value is None else value
        if value <= 0 or value > cash:
            return await ctx.send(f"You only have {fmt(cash, g)} in cash.", ephemeral=True)
        cap = db.settings(g)["max_cash"]
        if cap is not None:
            theirs = await db.balance(g, user.id)
            if theirs + value > cap:
                room = max(cap - theirs, 0)
                return await ctx.send(f"{user.display_name} can only hold {fmt(room, g)} more cash.", ephemeral=True)
        if not await db.transfer(g, me.id, user.id, value):
            return await ctx.send("That transfer failed, try again.", ephemeral=True)
        await ctx.send(f"{me.mention} gave {fmt(value, g)} to {user.mention}.")
        await self.bot.audit(g, f"💸 {me.mention} gave {fmt(value, g)} to {user.mention}.")




async def setup(bot):
    await bot.add_cog(Bank(bot))
