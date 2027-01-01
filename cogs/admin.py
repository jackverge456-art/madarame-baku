from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt
from utils import Amount, group_help

NO_PERM = "You need the Administrator permission to use that."
NO_MENTIONS = discord.AllowedMentions.none()
Account = Optional[Literal["cash", "bank"]]


class ConfirmView(discord.ui.View):
    def __init__(self, user: discord.abc.User):
        super().__init__(timeout=30)
        self.user = user
        self.confirmed = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This isn't for you.", ephemeral=False)
            return False
        return True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.defer()


def limit_text(value: Optional[int], g: int) -> str:
    return "No limit" if value is None else fmt(value, g)


class Admin(commands.Cog):
    """Server-management commands. Everything here needs Administrator."""

    def __init__(self, bot):
        self.bot = bot

    async def check(self, ctx: commands.Context, admin_only: bool = False) -> bool:
        perms = ctx.author.guild_permissions
        ok = perms.administrator if admin_only else (perms.administrator)
        if not ok:
            msg = "You need the Administrator permission to use that." if admin_only else NO_PERM
            await ctx.send(msg, ephemeral=False)
        return ok

    async def confirm(self, ctx: commands.Context, text: str):
        """Returns (confirmed, message). The message can be edited with the final result."""
        view = ConfirmView(ctx.author)
        msg = await ctx.send(text, view=view, ephemeral=False)
        await view.wait()
        if not view.confirmed:
            await msg.edit(content="Cancelled.", view=None)
        return view.confirmed, msg

    # ----- settings -----

    @commands.hybrid_group(name="set", description="Change server settings")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def set_group(self, ctx: commands.Context):
        await group_help(ctx)

    @set_group.command(name="currency", description="Set the currency symbol")
    @commands.guild_only()
    @app_commands.describe(symbol="An emoji or short text, e.g. 💎 or $")
    async def set_currency(self, ctx: commands.Context, *, symbol: commands.Range[str, 1, 64]):
        if not await self.check(ctx):
            return
        g = ctx.guild.id
        await self.bot.db.set_setting(g, "currency", symbol.strip())
        await ctx.send(f"Currency symbol updated. Example: {fmt(1234, g)}")
        await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the currency symbol to {symbol.strip()}")

    @set_group.group(name="start", description="Starting settings")
    @commands.guild_only()
    async def set_start(self, ctx: commands.Context):
        await group_help(ctx)

    @set_start.command(name="balance", description="Set the starting bank balance")
    @commands.guild_only()
    @app_commands.describe(amount="What new members start with (existing members aren't affected)")
    async def set_start_balance(self, ctx: commands.Context, amount: commands.Range[int, 0, 1_000_000_000]):
        if not await self.check(ctx):
            return
        g = ctx.guild.id
        await self.bot.db.set_setting(g, "start_balance", amount)
        await ctx.send(f"New members will now start with {fmt(amount, g)}. Existing balances are unchanged.")
        await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the starting balance to {fmt(amount, g)}")

    @commands.hybrid_group(name="maximum", description="Balance limits")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def maximum_group(self, ctx: commands.Context):
        await group_help(ctx)

    @maximum_group.command(name="balance", description="Set the maximum cash and/or bank balance allowed.")
    @commands.guild_only()
    @app_commands.describe(cash="Max cash per member (0 = no limit)", bank="Max bank per member (0 = no limit)")
    async def maximum_balance(self, ctx: commands.Context,
                              cash: Optional[commands.Range[int, 0, 10**12]] = None,
                              bank: Optional[commands.Range[int, 0, 10**12]] = None):
        if not await self.check(ctx):
            return
        db, g = self.bot.db, ctx.guild.id
        if cash is not None:
            await db.set_setting(g, "max_cash", cash or None)
        if bank is not None:
            await db.set_setting(g, "max_bank", bank or None)
        s = db.settings(g)
        text = f"Max cash: **{limit_text(s['max_cash'], g)}**\nMax bank: **{limit_text(s['max_bank'], g)}**"
        if cash is None and bank is None:
            text = "Current limits:\n" + text
        else:
            text = "Limits updated:\n" + text + "\nBalances already above a limit are left alone, but can't grow."
            await self.bot.audit(g, f"⚙️ {ctx.author.mention} changed the balance limits.\n{text}")
        await ctx.send(text)

    @commands.hybrid_group(name="payrule", description="Limit how much money a member can give another", fallback="status")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def payrule_group(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        await self.payrule_status(ctx)

    async def payrule_status(self, ctx: commands.Context):
        r = await self.bot.db.pay_rule(ctx.guild.id)
        g = ctx.guild.id
        await ctx.send(f"**Pay limit:** {'on' if r['enabled'] else 'off'}\n"
                       f"Limit per payment = **{fmt(r['base'], g)}** + **{r['percent']}%** of the receiver's net worth\n"
                       f"Warnings before a penalty: **{r['warnings']}**\n"
                       f"Penalty for going over: **{'on (sender reset to 0)' if r['penalty'] else 'off'}**")

    @payrule_group.command(name="on", description="Turn the pay limit on")
    @commands.guild_only()
    async def payrule_on(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, enabled=True)
        await self.bot.audit(ctx.guild.id, f"⚙️ {ctx.author.mention} turned the pay limit on.")
        await self.payrule_status(ctx)

    @payrule_group.command(name="off", description="Turn the pay limit off")
    @commands.guild_only()
    async def payrule_off(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, enabled=False)
        await self.bot.audit(ctx.guild.id, f"⚙️ {ctx.author.mention} turned the pay limit off.")
        await self.payrule_status(ctx)

    @payrule_group.command(name="base", description="Set the base amount a payment can always reach")
    @commands.guild_only()
    @app_commands.describe(amount="Base limit in coins, e.g. 300000")
    async def payrule_base(self, ctx: commands.Context, amount: commands.Range[int, 0, 10**15]):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, base=amount)
        await self.payrule_status(ctx)

    @payrule_group.command(name="percent", description="Set the percent of the receiver's net worth added to the limit")
    @commands.guild_only()
    @app_commands.describe(percent="Percent of their net worth, e.g. 125")
    async def payrule_percent(self, ctx: commands.Context, percent: commands.Range[int, 0, 100000]):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, percent=percent)
        await self.payrule_status(ctx)

    @payrule_group.command(name="warnings", description="How many warnings a player gets before a penalty")
    @commands.guild_only()
    @app_commands.describe(count="Warnings before the penalty (0 = penalty on the first attempt)")
    async def payrule_warnings(self, ctx: commands.Context, count: commands.Range[int, 0, 10]):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, warnings=count)
        await self.payrule_status(ctx)

    @payrule_group.command(name="penalty", description="Reset the sender's cash and bank to 0 when they go over the limit")
    @commands.guild_only()
    @app_commands.describe(state="on or off")
    async def payrule_penalty(self, ctx: commands.Context, state: Literal["on", "off"]):
        if not await self.check(ctx):
            return
        await self.bot.db.set_pay_rule(ctx.guild.id, penalty=(state == "on"))
        await self.payrule_status(ctx)

    def bettable(self) -> list[str]:
        """Every game that takes a bet, by name (race sets its own bets, so it's added by hand)."""
        names = {c.qualified_name for c in self.bot.walk_commands() if "bet" in c.clean_params}
        names.add("race")
        return sorted(names)

    def bettable_command(self, text: str) -> str | None:
        name = " ".join(text.strip().lower().split())
        return name if name in self.bettable() else None

    @maximum_group.command(name="bet", description="Set the most one bet can be, for every game")
    @commands.guild_only()
    @app_commands.describe(amount="Max bet for every game (0 = back to the default)")
    async def maximum_bet(self, ctx: commands.Context, amount: Optional[commands.Range[int, 0, 10**12]] = None):
        if not await self.check(ctx):
            return
        db, g = self.bot.db, ctx.guild.id
        if amount is not None:
            await db.set_setting(g, "max_bet", amount or None)
            await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the max bet for every game to {fmt(db.bet_limit(g), g)}.")
        note = " Games with their own limit (see `maximum game`) keep it." if amount else ""
        await ctx.send(f"Max bet for every game: **{fmt(db.bet_limit(g), g)}**{note}")

    @maximum_group.command(name="game", description="Set the most one bet can be for a single game")
    @commands.guild_only()
    @app_commands.describe(game="The game, e.g. blackjack or nim",
                           amount="Max bet for that game (0 = use the server limit)")
    async def maximum_game(self, ctx: commands.Context, game: str, amount: Optional[commands.Range[int, 0, 10**12]] = None):
        if not await self.check(ctx):
            return
        name = self.bettable_command(game)
        if name is None:
            return await ctx.send(f"`{game}` isn't a game with a bet. Start typing its name to see the list.", ephemeral=False)
        db, g = self.bot.db, ctx.guild.id
        if amount is not None:
            await db.game_bet_set(g, name, amount or None)
            await self.bot.audit(g, f"⚙️ {ctx.author.mention} set the max bet for `{name}` to "
                                    f"{fmt(db.bet_limit(g, name), g)}.")
        own = db.game_bet_limit(g, name)
        text = f"Max bet for **{name}**: **{fmt(db.bet_limit(g, name), g)}**"
        if own is None:
            text += " (the server limit)"
        await ctx.send(text)

    @maximum_game.autocomplete("game")
    async def maximum_game_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower().strip()
        return [app_commands.Choice(name=n, value=n) for n in self.bettable() if current in n][:25]

    # ----- adding / removing money -----

    @commands.hybrid_group(name="add", description="Add money")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def add_group(self, ctx: commands.Context):
        await group_help(ctx)

    @add_group.group(name="money", description="Add money to a member", fallback="member")
    @commands.guild_only()
    async def add_money(self, ctx: commands.Context, user: discord.Member, amount: Amount, account: Account = None):
        await self._change(ctx, user, amount, account, +1)

    @commands.hybrid_group(name="remove", fallback="member", invoke_without_command=True,
                           description="Remove money: cash first, then bank (bank goes negative if short)")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Member to remove money from", amount="Amount to remove")
    async def remove_group(self, ctx: commands.Context, user: discord.Member, amount: Amount):
        if not await self.check(ctx):
            return
        if user.bot:
            return await ctx.send("Bots don't have accounts.", ephemeral=False)
        g = ctx.guild.id
        from_cash, from_bank = await self.bot.db.debit(g, user.id, amount)
        if from_cash or from_bank:
            await self.bot.db.money_action_add(g, ctx.author.id, user.id, -from_cash, -from_bank)
        cash, bank = await self.bot.db.accounts(g, user.id)
        parts = []
        if from_cash:
            parts.append(f"{fmt(from_cash, g)} from cash")
        if from_bank:
            parts.append(f"{fmt(from_bank, g)} from bank")
        await ctx.send(f"Removed {' and '.join(parts)} from {user.mention}. "
                       f"Cash: **{fmt(cash, g)}** | Bank: **{fmt(bank, g)}**", allowed_mentions=NO_MENTIONS)
        await self.bot.audit(g, f"🛠️ {ctx.author.mention} removed {fmt(amount, g)} from {user.mention} "
                                f"(cash {fmt(from_cash, g)}, bank {fmt(from_bank, g)}). Bank now {fmt(bank, g)}.")

    @remove_group.group(name="money", description="Remove money from a member", fallback="member")
    @commands.guild_only()
    async def remove_money(self, ctx: commands.Context, user: discord.Member, amount: Amount,
                           account: Account = None):
        await self._change(ctx, user, amount, account, -1)

    async def _change(self, ctx, user, amount, account, sign):
        if not await self.check(ctx):
            return
        if user.bot:
            return await ctx.send("Bots don't have accounts.", ephemeral=False)
        g, acct = ctx.guild.id, account or "cash"
        applied = abs(await self.bot.db.adjust(g, user.id, sign * amount, acct))
        if applied:
            await self.bot.db.money_action_add(g, ctx.author.id, user.id,
                                               sign * applied if acct == "cash" else 0,
                                               sign * applied if acct == "bank" else 0)
        verb, prep = ("Added", "to") if sign > 0 else ("Removed", "from")
        note = ""
        if applied != amount:
            note = " (capped by the max limit)" if sign > 0 else " (that's all they had)"
        await ctx.send(f"{verb} {fmt(applied, g)} {prep} {user.mention}'s {acct}.{note}", allowed_mentions=NO_MENTIONS)
        await self.bot.audit(g, f"🛠️ {ctx.author.mention} {verb.lower()} {fmt(applied, g)} {prep} "
                                f"{user.mention}'s {acct}.")

    @add_money.command(name="role", description="Add money to all members in a role")
    @commands.guild_only()
    async def add_money_role(self, ctx: commands.Context, role: discord.Role, amount: Amount,
                             account: Account = None):
        await self._change_role(ctx, role, amount, account, +1)

    @remove_money.command(name="role", description="Remove money from all members in a role")
    @commands.guild_only()
    async def remove_money_role(self, ctx: commands.Context, role: discord.Role, amount: Amount,
                                account: Account = None):
        await self._change_role(ctx, role, amount, account, -1)

    async def _change_role(self, ctx, role, amount, account, sign):
        if not await self.check(ctx):
            return
        guild, g, acct = ctx.guild, ctx.guild.id, account or "cash"
        await ctx.defer()
        if not guild.chunked:
            await guild.chunk()
        members = [m for m in role.members if not m.bot]
        if not members:
            return await ctx.send(f"No (non-bot) members have {role.mention}.", allowed_mentions=NO_MENTIONS)
        changed, total = await self.bot.db.bulk_adjust(g, [m.id for m in members], sign * amount, acct)
        verb, prep = ("Added", "to") if sign > 0 else ("Removed", "from")
        await ctx.send(
            f"{verb} {fmt(abs(total), g)} in total {prep} the {acct} of {changed} member(s) with {role.mention} "
            f"({fmt(amount, g)} each, limits and zero-balances can reduce this).",
            allowed_mentions=NO_MENTIONS,
        )
        await self.bot.audit(g, f"🛠️ {ctx.author.mention} {verb.lower()} {fmt(amount, g)} {prep} everyone "
                                f"with {role.mention} ({acct}): {changed} member(s), {fmt(abs(total), g)} total.")

    # ----- stats / cleanup / resets -----

    @commands.hybrid_group(name="economy", description="Economy tools")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def economy_group(self, ctx: commands.Context):
        await group_help(ctx)

    @economy_group.command(name="stats", description="Various stats for your economy")
    @commands.guild_only()
    async def economy_stats(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        db, g = self.bot.db, ctx.guild.id
        st, s = await db.stats(g), db.settings(g)
        total = st["cash"] + st["bank"]
        embed = discord.Embed(title="Economy stats")
        embed.add_field(name="Accounts", value=f"{st['accounts']:,}")
        embed.add_field(name="Total money", value=fmt(total, g))
        embed.add_field(name="Average per account", value=fmt(total // st["accounts"] if st["accounts"] else 0, g))
        embed.add_field(name="Cash in circulation", value=fmt(st["cash"], g))
        embed.add_field(name="Stored in banks", value=fmt(st["bank"], g))
        embed.add_field(name="Richest member",
                        value=f"<@{st['richest_id']}> ({fmt(st['richest_total'], g)})" if st["richest_id"] else "-")
        embed.add_field(name="Starting balance", value=fmt(s["start_balance"], g))
        embed.add_field(name="Base rate", value=fmt(s["base_rate"], g))
        embed.add_field(name="Max cash", value=limit_text(s["max_cash"], g))
        embed.add_field(name="Max bank", value=limit_text(s["max_bank"], g))
        await ctx.send(embed=embed, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_group(name="clean", description="Clean up data")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def clean_group(self, ctx: commands.Context):
        await group_help(ctx)

    @clean_group.command(name="leaderboard", description="Remove users from the leaderboard that have left")
    @commands.guild_only()
    async def clean_leaderboard(self, ctx: commands.Context):
        if not await self.check(ctx):
            return
        guild, g = ctx.guild, ctx.guild.id
        # Safety: if the member cache is incomplete we'd wrongly delete people who are still here
        if guild.member_count and len(guild.members) < guild.member_count * 0.9:
            return await ctx.send(
                "I can't see the full member list right now. Make sure the **Server Members Intent** is "
                "enabled for the bot in the Developer Portal, then try again in a minute.", ephemeral=False
            )
        left = [uid for uid in await self.bot.db.all_user_ids(g) if guild.get_member(uid) is None]
        if not left:
            return await ctx.send("Nobody on the leaderboard has left.", ephemeral=False)
        confirmed, msg = await self.confirm(
            ctx, f"Remove **{len(left)}** account(s) of members who left? Their money is deleted."
        )
        if not confirmed:
            return
        await self.bot.db.delete_users(g, left)
        await msg.edit(content=f"Removed {len(left)} account(s).", view=None)
        await self.bot.audit(g, f"🧹 {ctx.author.mention} cleaned {len(left)} departed member(s) "
                                f"from the leaderboard.")

    @commands.hybrid_group(name="reset", description="Reset balances")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def reset_group(self, ctx: commands.Context):
        await group_help(ctx)

    @reset_group.command(name="money", description="Reset a members balance")
    @commands.guild_only()
    async def reset_money(self, ctx: commands.Context, user: discord.Member):
        if not await self.check(ctx):
            return
        g = ctx.guild.id
        await self.bot.db.reset_user(g, user.id)
        start = self.bot.db.settings(g)["start_balance"]
        await ctx.send(f"Reset {user.mention}: cash is back to {fmt(start, g)} and their bank is empty.",
                       allowed_mentions=NO_MENTIONS)
        await self.bot.audit(g, f"🔄 {ctx.author.mention} reset {user.mention}'s balance.")

    @reset_group.command(name="economy", description="Reset everyones balance")
    @commands.guild_only()
    async def reset_economy(self, ctx: commands.Context):
        if not await self.check(ctx, admin_only=True):
            return
        g = ctx.guild.id
        if (await self.bot.db.ban_get(g) or {}).get("active"):      # everyone's own money is put aside, so it would come back
            return await ctx.send("A BAN match is running. End it with `banmatch stop` first.", ephemeral=False)
        confirmed, msg = await self.confirm(
            ctx,
            "⚠️ This resets **everyone's** cash and bank in this server back to the starting balance. "
            "Settings and the shop are kept. This can't be undone.",
        )
        if not confirmed:
            return
        count = await self.bot.db.reset_all(g)
        # the wipe clears the market and bounty board channels too
        market = self.bot.get_cog("ExclusiveMarket")
        if market is not None:
            await market.clear_market(g)
        bounties = self.bot.get_cog("Bounties")
        if bounties is not None:
            await bounties.refresh_board(g)
        await msg.edit(content=f"Economy reset. {count} account(s) cleared.", view=None)
        await self.bot.audit(g, f"💥 {ctx.author.mention} reset the whole economy ({count} accounts).")


async def setup(bot):
    await bot.add_cog(Admin(bot))
