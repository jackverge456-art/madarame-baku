"""The chart command: a week of money data. Who gained or lost the most, and which commands earn the house the most
(and which earn players the most)."""
import time
from collections import defaultdict
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt

WEEK = 7 * 24 * 3600
BAR = 14            # longest bar, in characters
TOP = 5


def bars(rows: list[tuple[str, int]]) -> str:
    """Rows of a name, a bar scaled to the biggest value, and the value."""
    if not rows:
        return "*Nothing recorded yet.*"
    biggest = max(abs(v) for _, v in rows) or 1
    lines = []
    for name, value in rows:
        length = max(1, round(abs(value) / biggest * BAR))
        lines.append(f"**{name[:20]}**\n{'█' * length} {value:+,}")
    return "\n".join(lines)


class Chart(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="chart", description="The last 7 days of money: who gained or lost the most, and which commands pay")
    @commands.guild_only()
    @app_commands.describe(view="Which chart to show (leave empty for both)")
    async def chart(self, ctx: commands.Context, view: Optional[Literal["players", "commands"]] = None):
        g = ctx.guild.id
        rows = await self.bot.db.ledger_rows(g, time.time() - WEEK)
        if not rows:
            return await ctx.send("No money has moved in the last 7 days. Data starts from the latest build.")

        by_player: dict[int, int] = defaultdict(int)
        by_command: dict[str, int] = defaultdict(int)
        for user_id, command, delta in rows:
            by_player[user_id] += delta
            if command and command != "other":     # untagged money (no command) is not a command
                by_command[command] += delta

        def name(uid: int) -> str:
            member = ctx.guild.get_member(uid)
            return member.display_name if member else f"left ({uid})"

        embed = discord.Embed(title="📊 The last 7 days", color=discord.Color.blurple(),
                              timestamp=discord.utils.utcnow())
        embed.set_footer(text="Money moved, cash and bank together. Transfers between players net to zero.")

        if view in (None, "players"):
            ranked = sorted(by_player.items(), key=lambda kv: kv[1], reverse=True)
            gains = [(name(u), v) for u, v in ranked if v > 0][:TOP]
            losses = [(name(u), v) for u, v in reversed(ranked) if v < 0][:TOP]
            embed.add_field(name="💰 Who gained the most", value=bars(gains), inline=False)
            embed.add_field(name="💸 Who lost the most", value=bars(losses), inline=False)

        if view in (None, "commands"):
            # the house profits when players lose: profit = minus what the players gained or lost
            house = sorted(((c, -v) for c, v in by_command.items() if -v > 0), key=lambda kv: kv[1], reverse=True)
            players = sorted(((c, -v) for c, v in by_command.items() if -v < 0), key=lambda kv: kv[1])
            embed.add_field(name="🏦 Most profitable for the house", value=bars(house[:TOP]), inline=False)
            embed.add_field(name="🎉 Most profitable for players", value=bars(players[:TOP]), inline=False)

        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Chart(bot))
