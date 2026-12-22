"""!chart periods (14d, 24h, 2w) and command stats limited to games, PvP and gambling.
Module: cogs/chart.py. No other tests cover it. Instruction: "!chart 14d would give the last 2 weeks ... only
include games, pvp and gambles for command stats"."""
import time
import types
import unittest

from cogs.chart import Chart, GAME_COMMANDS


class _DB:
    def __init__(self, rows):
        self.rows, self.since = rows, None

    async def ledger_rows(self, guild_id, since):
        self.since = since
        return self.rows


class _Ctx:
    def __init__(self, rows):
        self.guild = types.SimpleNamespace(id=1, name="Test", get_member=lambda uid: None)
        self.bot = types.SimpleNamespace(db=_DB(rows))
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class ChartPeriodTests(unittest.IsolatedAsyncioTestCase):
    async def run_chart(self, view=None, period=None, rows=None):
        ctx = _Ctx(rows if rows is not None else [(1, "blackjack", 100)])
        before = time.time()
        await Chart.chart.callback(Chart(ctx.bot), ctx, view, period)
        return ctx, before

    async def test_default_is_seven_days(self):
        ctx, before = await self.run_chart()
        self.assertAlmostEqual(before - ctx.bot.db.since, 7 * 86400, delta=5)
        self.assertIn("last 7 days", ctx.sent[0][1]["embed"].description)

    async def test_period_as_first_argument(self):
        ctx, before = await self.run_chart(view="14d")
        self.assertAlmostEqual(before - ctx.bot.db.since, 14 * 86400, delta=5)
        self.assertIn("last 14 days", ctx.sent[0][1]["embed"].description)

    async def test_view_and_period_in_either_order(self):
        for view, period in (("players", "14d"), ("14d", "players")):
            ctx, _ = await self.run_chart(view=view, period=period)
            embed = ctx.sent[0][1]["embed"]
            self.assertEqual(len(embed.fields), 2, view)     # players only: gains and losses
            self.assertEqual(embed.fields[0].name, "Largest Gains by Player")

    async def test_hours_and_weeks(self):
        ctx, before = await self.run_chart(period="24h")
        self.assertAlmostEqual(before - ctx.bot.db.since, 86400, delta=5)
        ctx, before = await self.run_chart(period="2w")
        self.assertAlmostEqual(before - ctx.bot.db.since, 14 * 86400, delta=5)

    async def test_longest_period_is_the_ledger_limit(self):
        ctx, _ = await self.run_chart(period="30d")
        self.assertIsNotNone(ctx.bot.db.since)
        ctx, _ = await self.run_chart(period="31d")
        self.assertIn("kept for", ctx.sent[0][0])
        self.assertIsNone(ctx.bot.db.since)                  # no query was made

    async def test_bad_input_is_refused(self):
        for bad in ("soon", "0d", "1y"):
            ctx, _ = await self.run_chart(period=bad)
            self.assertIn("Use", ctx.sent[0][0], bad)

    async def test_command_stats_only_count_games_pvp_and_gambling(self):
        self.assertIn("blackjack", GAME_COMMANDS)
        self.assertIn("pet duel", GAME_COMMANDS)
        self.assertNotIn("work", GAME_COMMANDS)
        rows = [(1, "blackjack", -500), (2, "work", 300), (3, "pet duel", -200), (1, "", 50)]
        ctx, _ = await self.run_chart(view="commands", rows=rows)
        embed = ctx.sent[0][1]["embed"]
        self.assertIn("blackjack", embed.fields[0].value)
        self.assertNotIn("work", embed.fields[0].value)
        self.assertNotIn("work", embed.fields[1].value)

    async def test_players_still_include_all_money(self):
        rows = [(1, "work", 300), (1, "blackjack", -100)]
        ctx, _ = await self.run_chart(view="players", rows=rows)
        self.assertIn("+200", ctx.sent[0][1]["embed"].fields[0].value)


if __name__ == "__main__":
    unittest.main()
