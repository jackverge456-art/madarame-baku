"""The chart command: a weekly report of money data. The top three players who gained or lost the most, and the top
three commands that earn the house the most (and that earn players the most)."""
import re
import time
from collections import defaultdict
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from db import LEDGER_DAYS
from game_info import CATEGORIES

WEEK = 7 * 24 * 3600
DAY = 24 * 3600
# command stats only count games, PvP and gambling (the sections of the help menu that bet or play)
GAME_COMMANDS = {c for section in ("Casino", "Cards", "Dice", "Risk", "Against others") for c in CATEGORIES[section]}
PERIOD = re.compile(r"^(\d{1,3})\s*([hdw])$")
UNITS = {"h": 3600, "d": DAY, "w": 7 * DAY}
VIEWS = ("players", "commands")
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

    @commands.hybrid_command(name="chart", description="Top gainers, losers and commands by money moved (default last 7 days)")
    @commands.guild_only()
    @app_commands.describe(view="Which chart to show (leave empty for both)",
                           period="How far back: 24h, 14d, 2w... (default 7d, up to 30d)")
    @app_commands.choices(view=[app_commands.Choice(name=v, value=v) for v in VIEWS])
    async def chart(self, ctx: commands.Context, view: Optional[str] = None, period: Optional[str] = None):
        # "!chart 14d", "!chart players 14d" and "!chart commands" all work, in either order
        seconds, label, chosen = WEEK, "7 days", None
        for token in (view, period):
            if token is None:
                continue
            word = token.strip().lower()
            m = PERIOD.match(word)
            if m:
                n, unit = int(m.group(1)), m.group(2)
                if n < 1:
                    return await ctx.send("Use a period like `24h`, `14d` or `2w`.")
                seconds = n * UNITS[unit]
                if seconds > LEDGER_DAYS * DAY:
                    return await ctx.send(f"Money changes are kept for {LEDGER_DAYS} days, so the longest chart is "
                                          f"`{LEDGER_DAYS}d`.")
                label = f"{n} {dict(h='hour', d='day', w='week')[unit]}{'' if n == 1 else 's'}"
            elif word in VIEWS:
                chosen = word
            else:
                return await ctx.send("Use `players` or `commands`, and a period like `24h`, `14d` or `2w`.")
        view = chosen
        g = ctx.guild.id
        rows = await self.bot.db.ledger_rows(g, time.time() - seconds)
        if not rows:
            return await ctx.send(f"No money has moved in the last {label}. Data starts from the latest build.")

        by_player: dict[int, int] = defaultdict(int)
        by_command: dict[str, int] = defaultdict(int)
        for user_id, command, delta in rows:
            by_player[user_id] += delta
            # untagged money (no command) is not a command, and only games, PvP and gambling count for command stats
            if command in GAME_COMMANDS:
                by_command[command] += delta

        def name(uid: int) -> str:
            member = ctx.guild.get_member(uid)
            return member.display_name if member else f"left ({uid})"

        embed = discord.Embed(title="Chart",
                              description=f"Period: the last {label} • {ctx.guild.name}",
                              color=discord.Color.dark_grey(), timestamp=discord.utils.utcnow())
        embed.set_footer(text="Figures are net money moved, cash and bank combined. Transfers between players net to zero. "
                              "Command stats cover games, PvP and gambling only.")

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
