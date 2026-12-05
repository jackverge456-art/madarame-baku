from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt
from utils import Amount

ACCOUNTS = [app_commands.Choice(name="Cash", value="cash"), app_commands.Choice(name="Bank", value="bank")]
NO_PERM = "You need the Manage Server permission to use that."
NO_MENTIONS = discord.AllowedMentions.none()


class ConfirmView(discord.ui.View):
    def __init__(self, user: discord.abc.User):
        super().__init__(timeout=30)
        self.user = user
        self.confirmed = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This isn't for you.", ephemeral=True)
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
    """Server-management commands. Everything here needs Manage Server (reset-economy needs Administrator)."""

    def __init__(self, bot):
        self.bot = bot

    async def check(self, interaction: discord.Interaction, admin_only: bool = False) -> bool:
        perms = interaction.user.guild_permissions
        ok = perms.administrator if admin_only else (perms.administrator or perms.manage_guild)
        if not ok:
            msg = "You need the Administrator permission to use that." if admin_only else NO_PERM
            await interaction.response.send_message(msg, ephemeral=True)
        return ok

    async def confirm(self, interaction: discord.Interaction, text: str) -> bool:
        view = ConfirmView(interaction.user)
        await interaction.response.send_message(text, view=view, ephemeral=True)
        await view.wait()
        if not view.confirmed:
            await interaction.edit_original_response(content="Cancelled.", view=None)
        return view.confirmed

    # ----- settings -----

    @app_commands.command(name="set-currency", description="Set the currency symbol")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(symbol="An emoji or short text, e.g. 💎 or $")
    async def set_currency(self, interaction: discord.Interaction, symbol: app_commands.Range[str, 1, 64]):
        if not await self.check(interaction):
            return
        g = interaction.guild_id
        await self.bot.db.set_setting(g, "currency", symbol.strip())
        await interaction.response.send_message(f"Currency symbol updated. Example: {fmt(1234, g)}")
        await self.bot.audit(g, f"⚙️ {interaction.user.mention} set the currency symbol to {symbol.strip()}")

    @app_commands.command(name="set-start-balance", description="Set the starting bank balance")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(amount="What new members start with (existing members aren't affected)")
    async def set_start_balance(self, interaction: discord.Interaction,
                                amount: app_commands.Range[int, 0, 1_000_000_000]):
        if not await self.check(interaction):
            return
        g = interaction.guild_id
        await self.bot.db.set_setting(g, "start_balance", amount)
        await interaction.response.send_message(
            f"New members will now start with {fmt(amount, g)}. Existing balances are unchanged."
        )
        await self.bot.audit(g, f"⚙️ {interaction.user.mention} set the starting balance to {fmt(amount, g)}")

    @app_commands.command(name="maximum-balance", description="Set the maximum cash and/or bank balance allowed.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(cash="Max cash per member (0 = no limit)", bank="Max bank per member (0 = no limit)")
    async def maximum_balance(self, interaction: discord.Interaction,
                              cash: Optional[app_commands.Range[int, 0, 10**12]] = None,
                              bank: Optional[app_commands.Range[int, 0, 10**12]] = None):
        if not await self.check(interaction):
            return
        db, g = self.bot.db, interaction.guild_id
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
            await self.bot.audit(g, f"⚙️ {interaction.user.mention} changed the balance limits.\n{text}")
        await interaction.response.send_message(text)

    @app_commands.command(name="money-audit-log", description="Manage the audit log channel for money transactions")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(channel="Channel to log to", disable="Turn the audit log off")
    async def money_audit_log(self, interaction: discord.Interaction,
                              channel: Optional[discord.TextChannel] = None, disable: bool = False):
        if not await self.check(interaction):
            return
        db, g = self.bot.db, interaction.guild_id
        if disable:
            await db.set_setting(g, "audit_channel", None)
            return await interaction.response.send_message("Money audit log disabled.")
        if channel is None:
            current = db.settings(g)["audit_channel"]
            text = f"Audit log channel: <#{current}>" if current else "No audit log channel is set."
            return await interaction.response.send_message(text)
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await interaction.response.send_message(
                f"I need View Channel, Send Messages and Embed Links in {channel.mention}.", ephemeral=True
            )
        await db.set_setting(g, "audit_channel", channel.id)
        await interaction.response.send_message(f"Money transactions will be logged in {channel.mention}.")
        await self.bot.audit(g, f"📜 {interaction.user.mention} enabled the money audit log here.")

    # ----- adding / removing money -----

    @app_commands.command(name="add-money", description="Add money to a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(account=ACCOUNTS)
    async def add_money(self, interaction: discord.Interaction, user: discord.Member, amount: Amount,
                        account: Optional[app_commands.Choice[str]] = None):
        await self._change(interaction, user, amount, account, +1)

    @app_commands.command(name="remove-money", description="Remove money from a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(account=ACCOUNTS)
    async def remove_money(self, interaction: discord.Interaction, user: discord.Member, amount: Amount,
                           account: Optional[app_commands.Choice[str]] = None):
        await self._change(interaction, user, amount, account, -1)

    async def _change(self, interaction, user, amount, account, sign):
        if not await self.check(interaction):
            return
        if user.bot:
            return await interaction.response.send_message("Bots don't have accounts.", ephemeral=True)
        g, acct = interaction.guild_id, (account.value if account else "cash")
        applied = abs(await self.bot.db.adjust(g, user.id, sign * amount, acct))
        verb, prep = ("Added", "to") if sign > 0 else ("Removed", "from")
        note = ""
        if applied != amount:
            note = " (capped by the max limit)" if sign > 0 else " (that's all they had)"
        await interaction.response.send_message(
            f"{verb} {fmt(applied, g)} {prep} {user.mention}'s {acct}.{note}", allowed_mentions=NO_MENTIONS
        )
        await self.bot.audit(g, f"🛠️ {interaction.user.mention} {verb.lower()} {fmt(applied, g)} {prep} "
                                f"{user.mention}'s {acct}.")

    @app_commands.command(name="add-money-role", description="Add money to all members in a role")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(account=ACCOUNTS)
    async def add_money_role(self, interaction: discord.Interaction, role: discord.Role, amount: Amount,
                             account: Optional[app_commands.Choice[str]] = None):
        await self._change_role(interaction, role, amount, account, +1)

    @app_commands.command(name="remove-money-role", description="Remove money from all members in a role")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(account=ACCOUNTS)
    async def remove_money_role(self, interaction: discord.Interaction, role: discord.Role, amount: Amount,
                                account: Optional[app_commands.Choice[str]] = None):
        await self._change_role(interaction, role, amount, account, -1)

    async def _change_role(self, interaction, role, amount, account, sign):
        if not await self.check(interaction):
            return
        guild, g, acct = interaction.guild, interaction.guild_id, (account.value if account else "cash")
        await interaction.response.defer()
        if not guild.chunked:
            await guild.chunk()
        members = [m for m in role.members if not m.bot]
        if not members:
            return await interaction.followup.send(f"No (non-bot) members have {role.mention}.",
                                                   allowed_mentions=NO_MENTIONS)
        changed, total = await self.bot.db.bulk_adjust(g, [m.id for m in members], sign * amount, acct)
        verb, prep = ("Added", "to") if sign > 0 else ("Removed", "from")
        await interaction.followup.send(
            f"{verb} {fmt(abs(total), g)} in total {prep} the {acct} of {changed} member(s) with {role.mention} "
            f"({fmt(amount, g)} each, limits and zero-balances can reduce this).",
            allowed_mentions=NO_MENTIONS,
        )
        await self.bot.audit(g, f"🛠️ {interaction.user.mention} {verb.lower()} {fmt(amount, g)} {prep} everyone "
                                f"with {role.mention} ({acct}): {changed} member(s), {fmt(abs(total), g)} total.")

    # ----- stats / cleanup / resets -----

    @app_commands.command(name="economy-stats", description="Various stats for your economy")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def economy_stats(self, interaction: discord.Interaction):
        if not await self.check(interaction):
            return
        db, g = self.bot.db, interaction.guild_id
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
        embed.add_field(name="Max cash", value=limit_text(s["max_cash"], g))
        embed.add_field(name="Max bank", value=limit_text(s["max_bank"], g))
        await interaction.response.send_message(embed=embed, allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="clean-leaderboard",
                          description="Remove users from the leaderboard that have left")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def clean_leaderboard(self, interaction: discord.Interaction):
        if not await self.check(interaction):
            return
        guild, g = interaction.guild, interaction.guild_id
        # Safety: if the member cache is incomplete we'd wrongly delete people who are still here
        if guild.member_count and len(guild.members) < guild.member_count * 0.9:
            return await interaction.response.send_message(
                "I can't see the full member list right now. Make sure the **Server Members Intent** is "
                "enabled for the bot in the Developer Portal, then try again in a minute.", ephemeral=True
            )
        left = [uid for uid in await self.bot.db.all_user_ids(g) if guild.get_member(uid) is None]
        if not left:
            return await interaction.response.send_message("Nobody on the leaderboard has left.", ephemeral=True)
        if not await self.confirm(interaction, f"Remove **{len(left)}** account(s) of members who left? "
                                               f"Their money is deleted."):
            return
        await self.bot.db.delete_users(g, left)
        await interaction.edit_original_response(content=f"Removed {len(left)} account(s).", view=None)
        await self.bot.audit(g, f"🧹 {interaction.user.mention} cleaned {len(left)} departed member(s) "
                                f"from the leaderboard.")

    @app_commands.command(name="reset-money", description="Reset a members balance")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def reset_money(self, interaction: discord.Interaction, user: discord.Member):
        if not await self.check(interaction):
            return
        g = interaction.guild_id
        await self.bot.db.reset_user(g, user.id)
        start = self.bot.db.settings(g)["start_balance"]
        await interaction.response.send_message(
            f"Reset {user.mention}: cash is back to {fmt(start, g)} and their bank is empty.",
            allowed_mentions=NO_MENTIONS,
        )
        await self.bot.audit(g, f"🔄 {interaction.user.mention} reset {user.mention}'s balance.")

    @app_commands.command(name="reset-economy", description="Reset everyones balance")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def reset_economy(self, interaction: discord.Interaction):
        if not await self.check(interaction, admin_only=True):
            return
        g = interaction.guild_id
        if not await self.confirm(
            interaction,
            "⚠️ This resets **everyone's** cash and bank in this server back to the starting balance. "
            "Settings and the shop are kept. This can't be undone.",
        ):
            return
        count = await self.bot.db.reset_all(g)
        await interaction.edit_original_response(content=f"Economy reset. {count} account(s) cleared.", view=None)
        await self.bot.audit(g, f"💥 {interaction.user.mention} reset the whole economy ({count} accounts).")


async def setup(bot):
    await bot.add_cog(Admin(bot))
