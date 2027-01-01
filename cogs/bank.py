from typing import Optional

import discord

import banmatch
from discord import app_commands
from discord.ext import commands

from config import fmt
from utils import group_help, resolve_amount

AMOUNT_HELP = "A number (1000, 2k, 1.5m, 5e6), a share like 15%, 'half' or 'all'"
BAD_AMOUNT = "Enter a positive amount like `500`, `2k`, `half` or `all`."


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
        if not (perms.administrator):
            return await ctx.send("You need the Administrator permission to use that.", ephemeral=False)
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
                                  ephemeral=False)
        await db.set_setting(g, "audit_channel", channel.id)
        await ctx.send(f"Money transactions will be logged in {channel.mention}.")
        await self.bot.audit(g, f"📜 {ctx.author.mention} enabled the money audit log here.")

    async def _move(self, ctx: commands.Context, amount: str, to_bank: bool):
        g, uid, db = ctx.guild.id, ctx.author.id, self.bot.db
        ok, value = await resolve_amount(db, g, uid, amount, "cash" if to_bank else "bank")
        if not to_bank:
            # Withdrawing: anything that isn't a valid amount, or is more than they can take out, gets the max instead
            most = await db.max_withdraw(g, uid)
            if not ok or (value is not None and value > most):
                return await ctx.send(f"You can withdraw up to **{fmt(most, g)}** right now.", ephemeral=False)
        elif not ok:
            return await ctx.send(BAD_AMOUNT, ephemeral=False)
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
        await ctx.send(msg, ephemeral=False)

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

    @commands.hybrid_group(name="give", aliases=["pay"], description="Give coins to another member", fallback="coins")
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give(self, ctx: commands.Context, user: discord.Member, amount: str):
        await self._give(ctx, user, amount)

    @give.command(name="money", description="Give your money to another member (supports 2k, 1.5m, half, all)")
    @commands.guild_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give_money(self, ctx: commands.Context, user: discord.Member, amount: str):
        await self._give(ctx, user, amount)

    async def _give(self, ctx: commands.Context, user: discord.Member, amount: str):
        db, g, me = self.bot.db, ctx.guild.id, ctx.author
        if user.bot or user.id == me.id:
            return await ctx.send("Pick a different member.", ephemeral=False)
        ok, value = await resolve_amount(db, g, me.id, amount)
        if not ok:
            return await ctx.send(BAD_AMOUNT, ephemeral=False)
        cash = await db.balance(g, me.id)
        value = cash if value is None else value
        if value <= 0 or value > cash:
            return await ctx.send(f"You only have {fmt(cash, g)} in cash.", ephemeral=False)
        reason, match_payment = await banmatch.transfer_allowed(db, g, me.id, user.id)
        if reason:
            return await ctx.send(reason, ephemeral=False)
        rule = await db.pay_rule(g)
        if rule["enabled"] and not match_payment:       # the BAN match has its own limit: once a day, teammates only
            recv_cash, recv_bank = await db.accounts(g, user.id)
            limit = rule["base"] + rule["percent"] * (recv_cash + recv_bank) // 100   # base + % of their net worth
            if value > limit:
                attempts = await db.add_pay_warning(g, me.id)
                over = f"{fmt(value, g)} to {user.mention} is over their limit of **{fmt(limit, g)}**."
                if attempts <= rule["warnings"]:
                    left = rule["warnings"] - attempts
                    await self.bot.audit(g, f"⚠️ {me.mention} tried to give {fmt(value, g)} to {user.mention} "
                                            f"(limit {fmt(limit, g)}). Warning {attempts}/{rule['warnings']}.")
                    tail = ("Going over again resets your account to 0." if rule["penalty"] and left == 0
                            else f"{left} warning(s) left before a penalty." if rule["penalty"]
                            else "Your payment was not sent.")
                    return await ctx.send(f"⚠️ Warning {attempts}/{rule['warnings']}: {over} Your payment was not sent. "
                                          f"{tail}", ephemeral=False)
                if rule["penalty"]:
                    await db.zero_accounts(g, me.id)
                    await self.bot.audit(g, f"🚫 {me.mention} went over the pay limit again. Penalty: their account "
                                            f"was reset to 0.")
                    return await ctx.send(f"🚫 {over} You've had your warnings, so your account has been reset to 0.",
                                          ephemeral=False)
                await self.bot.audit(g, f"⚠️ {me.mention} went over the pay limit again (limit {fmt(limit, g)}).")
                return await ctx.send(f"🚫 {over} Your payment was not sent.", ephemeral=False)
        cap = db.settings(g)["max_cash"]
        if cap is not None:
            theirs = await db.balance(g, user.id)
            if theirs + value > cap:
                room = max(cap - theirs, 0)
                return await ctx.send(f"{user.display_name} can only hold {fmt(room, g)} more cash.", ephemeral=False)
        if not await db.transfer(g, me.id, user.id, value):
            return await ctx.send("That transfer failed, try again.", ephemeral=False)
        if match_payment:
            await banmatch.transfer_done(db, g, me.id)
        await ctx.send(f"{me.mention} gave {fmt(value, g)} to {user.mention}.")
        await self.bot.audit(g, f"💸 {me.mention} gave {fmt(value, g)} to {user.mention}.")




async def setup(bot):
    await bot.add_cog(Bank(bot))
