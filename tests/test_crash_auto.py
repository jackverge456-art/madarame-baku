"""Crash auto cash-out: the multiplier moves in steps, so one step can pass both the auto target and the crash point.
A target below the crash point must still pay. Run from the project folder:
    python -m unittest tests.test_crash_auto
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cogs import arcade  # noqa: E402


class _Guild:
    id = 1


class _User:
    id = 7
    display_name = "Player"
    guild = _Guild()


def _play(auto, point):
    """Run one round with no waiting. Returns ('cash', multiplier) or ('crash', multiplier)."""
    result = {}

    async def go():
        view = arcade.CrashView(None, _User(), 1, 100_000, auto)

        async def cash(interaction):
            view.done = True
            result["end"] = ("cash", view.mult)

        async def settle():
            result["end"] = ("crash", view.mult)

        async def edit(**kwargs):
            return None

        view.cash, view._settle, view._edit, view._push = cash, settle, edit, lambda: None
        view.embed = lambda *args, **kwargs: None    # the embed needs a real Discord member
        await view.run(point)

    with mock.patch.object(arcade, "TICK_SECONDS", 0.0005):
        asyncio.run(go())
    return result["end"]


class CrashAutoCashoutTests(unittest.TestCase):
    def test_target_passed_in_the_same_step_as_the_crash_still_pays(self):
        # The reported round: auto 5.00x, crashed at 5.28x. The step went 4.65x -> 5.35x.
        self.assertEqual(_play(5.0, 5.28), ("cash", 5.0))

    def test_target_at_or_above_the_crash_point_loses(self):
        self.assertEqual(_play(5.28, 5.28)[0], "crash")
        self.assertEqual(_play(6.0, 5.28)[0], "crash")

    def test_target_well_below_the_crash_point_pays_at_the_target(self):
        self.assertEqual(_play(2.0, 9.0), ("cash", 2.0))

    def test_a_target_at_the_cap_can_be_reached(self):
        self.assertEqual(_play(arcade.CRASH_CAP, arcade.CRASH_CAP), ("cash", arcade.CRASH_CAP))

    def test_no_target_runs_until_the_crash(self):
        self.assertEqual(_play(None, 3.0), ("crash", 3.0))


if __name__ == "__main__":
    unittest.main()
