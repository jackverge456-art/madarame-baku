"""The chart command: a weekly report of money data. The top three players who gained or lost the most, and the top
three commands that earn the house the most (and that earn players the most)."""
import time
from collections import defaultdict
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import fmt

WEEK = 7 * 24 * 3600
BAR = 10            # longest bar, in characters
TOP = 3
NAME = 16           # longest name shown, in characters


def ranking(rows: list[tuple[str, int]]) -> str:
    """A ranked table in a code block: position, name, a bar scaled to the biggest value, and the value."""
    if not rows:
        return "```\nNo data recorded for this period.\n```"
    biggest = max(abs(v) for _, v in rows) or 1
    lines = []
    for rank, (name, value) in enumerate(rows, 1):
        length = max(1, round(abs(value) / biggest * BAR))
        lines.append(f"{rank}. {name[:NAME]:<{NAME}} {'█' * length:<{BAR}} {value:>+,}")
    return "```\n" + "\n".join(lines) + "\n```"


class Chart(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="chart", description="Weekly report: the top three gainers, losers and commands by money moved")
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

        embed = discord.Embed(title="Chart",
                              description=f"Period: the last 7 days • {ctx.guild.name}",
                              color=discord.Color.dark_grey(), timestamp=discord.utils.utcnow())
        embed.set_footer(text="Figures are net money moved, cash and bank combined. Transfers between players net to zero.")

        if view in (None, "players"):
            ranked = sorted(by_player.items(), key=lambda kv: kv[1], reverse=True)
            gains = [(name(u), v) for u, v in ranked if v > 0][:TOP]
            losses = [(name(u), v) for u, v in reversed(ranked) if v < 0][:TOP]
            embed.add_field(name="Largest Gains by Player", value=ranking(gains), inline=False)
            embed.add_field(name="Largest Losses by Player", value=ranking(losses), inline=False)

        if view in (None, "commands"):
            # the house profits when players lose: profit = minus what the players gained or lost
            house = sorted(((c, -v) for c, v in by_command.items() if -v > 0), key=lambda kv: kv[1], reverse=True)
            players = sorted(((c, -v) for c, v in by_command.items() if -v < 0), key=lambda kv: kv[1])
            embed.add_field(name="Highest House Revenue by Command", value=ranking(house[:TOP]), inline=False)
            embed.add_field(name="Highest Player Revenue by Command", value=ranking(players[:TOP]), inline=False)

        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Chart(bot))
