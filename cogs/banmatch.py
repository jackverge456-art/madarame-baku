"""Admin commands for the BAN match (see banmatch.py)."""
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import banmatch as BM
from cogs.shop import find_item
from config import SHOP_ITEMS, fmt


class BanMatch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def _admin(self, ctx) -> bool:
        return ctx.author.guild_permissions.administrator

    @commands.hybrid_group(name="banmatch", description="Run the BAN match team event")
    @commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def banmatch(self, ctx: commands.Context):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        await self.status(ctx)

    @banmatch.command(name="start", description="Start a BAN match: sorts players into teams by bank balance")
    @commands.guild_only()
    @app_commands.describe(days="How long it lasts", item="The item that wins it", channel="Where gambles count",
                           prize="Coins split between the winning team (0 for none)",
                           team_start="Coins given to each team leader (default 10,000,000)")
    async def start(self, ctx: commands.Context, days: commands.Range[int, 1, 30], item: str,
                    channel: Optional[discord.TextChannel] = None, prize: commands.Range[int, 0, 10**15] = 0,
                    team_start: commands.Range[int, 0, 10**12] = 10_000_000):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        if (await self.bot.db.ban_get(ctx.guild.id) or {}).get("active"):
            return await ctx.send("A BAN match is already running. `banmatch stop` ends it.", ephemeral=False)
        item_id = find_item(item)
        if item_id is None:
            return await ctx.send(f"I don't know an item called `{item}`.", ephemeral=False)
        placed = await BM.start(self.bot.db, ctx.guild, days, item_id, (channel or ctx.channel).id, prize, team_start)
        await ctx.send(f"⚔️ **BAN match started** for {days} day(s). Win by getting **{SHOP_ITEMS[item_id][1]} "
                       f"{SHOP_ITEMS[item_id][0]}** with your team leader.\n"
                       f"{placed} players placed: the 14 richest on two teams, everyone else on the Outlaws. "
                       "Set leaders with `banmatch leader` and `banmatch coleader`.", ephemeral=False)
        await self.bot.audit(ctx.guild.id, f"⚔️ {ctx.author.mention} started a BAN match.")

    @banmatch.command(name="leader", description="Make someone the leader of their team (or of the Outlaws)")
    @commands.guild_only()
    async def leader(self, ctx: commands.Context, member: discord.Member):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        await ctx.send(await BM.set_leader(self.bot, ctx.guild, member.id, "leader"), ephemeral=False)

    @banmatch.command(name="coleader", description="Make someone the co-leader of their team (or of the Outlaws)")
    @commands.guild_only()
    async def coleader(self, ctx: commands.Context, member: discord.Member):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        await ctx.send(await BM.set_leader(self.bot, ctx.guild, member.id, "coleader"), ephemeral=False)

    @banmatch.command(name="robber", description="Allow or stop someone from robbing during the BAN match")
    @commands.guild_only()
    async def robber(self, ctx: commands.Context, member: discord.Member):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        members = await self.bot.db.ban_members(ctx.guild.id)
        if member.id not in members:
            return await ctx.send(f"{member.display_name} isn't in the BAN match.", ephemeral=False)
        now = not members[member.id]["robber"]
        await self.bot.db.ban_member_set(ctx.guild.id, member.id, robber=int(now))
        await ctx.send(f"{member.display_name} {'can now rob' if now else 'can no longer rob'} during the BAN match.",
                       ephemeral=False)

    @banmatch.command(name="stop", description="End the BAN match early with no winner")
    @commands.guild_only()
    async def stop(self, ctx: commands.Context):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        await self.bot.db.ban_set(ctx.guild.id, active=0, winner="stopped")
        await ctx.send("The BAN match was stopped. No winner.", ephemeral=False)

    @banmatch.command(name="status", description="Show the BAN match: teams, leaders and standings")
    @commands.guild_only()
    async def status_cmd(self, ctx: commands.Context):
        if not self._admin(ctx):
            return await ctx.send("You need the Administrator permission for that.", ephemeral=False)
        await self.status(ctx)

    async def status(self, ctx: commands.Context):
        g, db = ctx.guild.id, self.bot.db
        st = await db.ban_get(g)
        if not st or not st["active"]:
            return await ctx.send(f"No BAN match is running. {('Last result: ' + str(st['winner'])) if st and st['winner'] else ''}".strip(),
                                  ephemeral=False)
        members = await db.ban_members(g)
        left = max(0, st["end"] - time.time())
        e = discord.Embed(title="⚔️ BAN match", color=discord.Color.orange())
        e.description = (f"Time left: **{left / 3600:.1f}h** • Win item: {SHOP_ITEMS[st['item']][1]} "
                         f"**{SHOP_ITEMS[st['item']][0]}** • Prize: {fmt(st['prize'], g)}")
        today = BM.today()
        for team in (*BM.TEAMS, BM.OUTLAWS):
            ids = [uid for uid, m in members.items() if m["team"] == team]
            leader = next((uid for uid in ids if members[uid]["role"] == "leader"), None)
            co = next((uid for uid in ids if members[uid]["role"] == "coleader"), None)
            name = lambda uid: (ctx.guild.get_member(uid).display_name if ctx.guild.get_member(uid) else str(uid))
            money = sum(await db.accounts(g, leader)) if leader and team != BM.OUTLAWS else None
            lines = [f"Players: {len(ids)}",
                     f"Leader: {name(leader) if leader else 'not set'}",
                     f"Co-leader: {name(co) if co else 'not set'}"]
            if money is not None:
                lines.append(f"Leader's money: {fmt(money, g)}")
            dead = sum(1 for uid in ids if members[uid]["dead"])
            if dead:
                lines.append(f"Out: {dead}")
            e.add_field(name=BM.NAMES[team], value="\n".join(lines), inline=True)
        await ctx.send(embed=e, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(BanMatch(bot))
