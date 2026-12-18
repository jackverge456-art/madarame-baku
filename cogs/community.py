"""Community features: mini-events. Admins start double pay (work and daily) for a few hours, or stop it.
Gifts, the hall of fame, seasons and the server goal were removed."""
import time
from typing import Optional

from discord import app_commands
from discord.ext import commands


class Community(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---- mini-events

    @commands.hybrid_command(name="event", description="Admin: start a mini-event for a few hours, or stop it")
    @commands.guild_only()
    @app_commands.describe(action="doublepay (work and daily pay double) or stop", hours="How long, from 1 to 24")
    async def event(self, ctx: commands.Context, action: str = "", hours: Optional[commands.Range[int, 1, 24]] = None):
        if not ctx.author.guild_permissions.administrator:
            return await ctx.send("You need the Administrator permission to use that.")
        g, db = ctx.guild.id, self.bot.db
        action = action.strip().lower()
        if action == "":
            active = await db.event_active(g)
            if not active:
                return await ctx.send("No event is running. Start one with `event doublepay <hours>`.")
            kind, until = active
            return await ctx.send(f"🎉 Double pay is on until <t:{int(until)}:f> (<t:{int(until)}:R>).")
        if action == "stop":
            await db.event_clear(g)
            await ctx.send("✅ Event stopped.")
            return await self.bot.audit(g, f"🎉 {ctx.author.mention} stopped the event.")
        if action != "doublepay":
            return await ctx.send("Pick `doublepay` or `stop`.")
        if hours is None:
            return await ctx.send("Say how many hours: `event doublepay <hours>`.")
        until = time.time() + hours * 3600
        await db.event_set(g, "doublepay", until)
        await ctx.send(f"🎉 **Double pay for {hours}h!** Work and daily pay twice until <t:{int(until)}:f>.")
        await self.bot.audit(g, f"🎉 {ctx.author.mention} started double pay for {hours}h.")


async def setup(bot):
    await bot.add_cog(Community(bot))
