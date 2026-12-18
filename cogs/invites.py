"""Invite rewards. When a member joins through someone's invite link, that person is paid coins (set by an admin with
invitereward). The bot compares each invite's use count before and after a join to work out which invite was used.

Needs the Manage Server permission so the bot can read the invites. A member who leaves and rejoins never pays twice.
"""
import asyncio
import logging
from typing import Optional

import discord
from discord.ext import commands

import activity
from config import fmt

MAX_REWARD = 1_000_000_000


class Invites(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # guild id -> invite code -> (uses, max uses or 0 for unlimited, inviter id or None)
        self.cache: dict[int, dict[str, tuple[int, int, Optional[int]]]] = {}
        self.locks: dict[int, asyncio.Lock] = {}

    def _lock(self, guild_id: int) -> asyncio.Lock:
        return self.locks.setdefault(guild_id, asyncio.Lock())

    async def _snapshot(self, guild: discord.Guild):
        try:
            invites = await guild.invites()
        except discord.HTTPException:
            logging.warning("Invite rewards: can't read invites in %s (needs Manage Server)", guild.name)
            return None
        return {i.code: (i.uses or 0, i.max_uses or 0, i.inviter.id if i.inviter else None) for i in invites}

    async def _refresh(self, guild: discord.Guild):
        async with self._lock(guild.id):
            snap = await self._snapshot(guild)
            if snap is not None:
                self.cache[guild.id] = snap

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self._refresh(guild)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self._refresh(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild is None:
            return
        cache = self.cache.setdefault(invite.guild.id, {})
        cache[invite.code] = (invite.uses or 0, invite.max_uses or 0, invite.inviter.id if invite.inviter else None)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        guild = member.guild
        async with self._lock(guild.id):
            before = self.cache.get(guild.id)
            now = await self._snapshot(guild)
            if now is None:
                return
            inviter = None
            if before is not None:
                # an invite whose use count went up was the one used
                for code, (uses, _max, inviter_id) in now.items():
                    if uses > before.get(code, (0, 0, None))[0]:
                        inviter = inviter_id
                        break
                # a single-use invite disappears once used: it was the one if it reached its limit
                if inviter is None:
                    for code, (uses, max_uses, inviter_id) in before.items():
                        if code not in now and max_uses and uses + 1 >= max_uses:
                            inviter = inviter_id
                            break
            self.cache[guild.id] = now

        if inviter is None or inviter == member.id:
            await self._give_back(member)
            return
        amount = await self.bot.db.invite_reward(guild.id)
        is_new = await self.bot.db.invite_join_new(guild.id, member.id, inviter, amount)
        if not is_new:
            # a rejoin: whatever was taken back when they left goes to the inviter who was first paid for them
            await self._give_back(member)
            return
        paid = 0
        if amount > 0:
            paid = await self.bot.db.adjust(guild.id, inviter, amount, "bank")   # straight into their bank
            await self.bot.db.invite_set_paid(guild.id, member.id, paid)         # what actually landed (a bank cap can cut it)
            await self.bot.audit(guild.id, f"🎉 {member.mention} joined through <@{inviter}>'s invite. "
                                           f"<@{inviter}> got {fmt(paid, guild.id)} in their bank.")
        count, earned = await self.bot.db.invite_stats(guild.id, inviter)
        earned_line = (f"**{fmt(paid, guild.id)}** paid to their bank for this join" if amount > 0
                       else "no reward for this join (invite rewards are off)")
        activity.invite(guild.id,
                        f"{member.mention} joined through <@{inviter}>'s invite.\n"
                        f"**Invites:** <@{inviter}> has brought in **{count:,}** "
                        f"{'person' if count == 1 else 'people'}.\n"
                        f"**Earned from invites:** {fmt(earned, guild.id)} in total, {earned_line}.")

    async def _give_back(self, member: discord.Member):
        """A member came back after leaving: their reward goes back to the first inviter, so each member is only ever
        worth one reward in total. Nobody else (a new inviter) gets paid."""
        guild = member.guild
        restored = await self.bot.db.invite_rejoin(guild.id, member.id)
        if restored is None:
            return
        inviter, reward = restored
        if reward <= 0:
            return
        paid = await self.bot.db.adjust(guild.id, inviter, reward, "bank")
        await self.bot.db.invite_set_paid(guild.id, member.id, paid)
        await self.bot.audit(guild.id, f"↩️ {member.mention} rejoined. <@{inviter}> got {fmt(paid, guild.id)} back in their bank.")
        activity.invite(guild.id, f"{member.mention} rejoined. <@{inviter}> got **{fmt(paid, guild.id)}** back.")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Someone who leaves takes their reward back from the inviter. A rejoin never pays again."""
        if member.bot:
            return
        guild = member.guild
        taken = await self.bot.db.invite_leave(guild.id, member.id)
        if taken is None:
            return
        inviter, reward = taken
        if reward <= 0:
            return
        removed = -await self.bot.db.adjust(guild.id, inviter, -reward, "bank")   # never takes more than they have in the bank
        await self.bot.audit(guild.id, f"↩️ {member.mention} left the server. <@{inviter}> lost "
                                       f"{fmt(removed, guild.id)} of their invite reward.")
        activity.invite(guild.id, f"{member.mention} left. <@{inviter}> lost **{fmt(removed, guild.id)}** "
                                  f"from their invite reward.")

    @commands.hybrid_command(name="invitereward",
                             description="Admin: set how many coins a member gets for each person who joins with their invite")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def invitereward(self, ctx: commands.Context, amount: Optional[int] = None):
        g = ctx.guild.id
        if amount is None:
            current = await self.bot.db.invite_reward(g)
            return await ctx.send(f"Each invite pays {fmt(current, g)}. Change it with `invitereward <amount>`, "
                                  f"or use 0 to turn invite rewards off.")
        if not 0 <= amount <= MAX_REWARD:
            return await ctx.send(f"❌ Pick an amount from 0 to {MAX_REWARD:,}.")
        await self.bot.db.invite_reward_set(g, amount)
        if amount == 0:
            await ctx.send("✅ Invite rewards are off.")
        else:
            await ctx.send(f"✅ Each invite now pays {fmt(amount, g)}.")
        await self.bot.audit(g, f"{ctx.author.mention} set the invite reward to {fmt(amount, g)}.")

    @commands.hybrid_command(name="inviteboard", description="Top members by how many people they've invited")
    @commands.guild_only()
    async def inviteboard(self, ctx: commands.Context):
        rows = await self.bot.db.invite_leaderboard(ctx.guild.id, 10)
        if not rows:
            return await ctx.send("Nobody has invited anyone yet.")
        lines = [f"**{i}.** <@{inviter}> · {n:,} invite{'s' if n != 1 else ''}"
                 for i, (inviter, n) in enumerate(rows, 1)]
        embed = discord.Embed(title="📨 Invite leaderboard", description="\n".join(lines),
                              color=discord.Color.light_grey())
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name="invitelog", description="Admin: latest members who joined through an invite")
    @commands.guild_only()
    async def invitelog(self, ctx: commands.Context, count: commands.Range[int, 1, 25] = 15):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.")
        rows = await self.bot.db.invite_recent(ctx.guild.id, count)
        if not rows:
            return await ctx.send("No invite joins logged yet.")
        lines = []
        for member_id, inviter_id, joined_at in rows:
            when = f"<t:{int(joined_at)}:R>" if joined_at else "earlier"
            lines.append(f"{when} · <@{member_id}> joined through <@{inviter_id}>")
        embed = discord.Embed(title="📜 Invite log", description="\n".join(lines), color=discord.Color.light_grey())
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Invites(bot))
