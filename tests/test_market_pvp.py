"""The exclusive market never sells PvP duel gear, but still offers the exotic PvP items.
Module: cogs/exclusive.py roll_exclusive. No other tests cover it. Instruction: "Remove all pvp shop items from the
market except for the exotics"."""
import random
import unittest

from config import EXOTIC_ITEMS, SHOP_ITEMS
from cogs.exclusive import PVP_KINDS, roll_exclusive


class MarketPvPTests(unittest.TestCase):
    def rolls(self, n=4000):
        random.seed(1234)
        return [roll_exclusive(1) for _ in range(n)]

    def test_no_duel_gear_on_the_market_except_exotics(self):
        for kind, iid in self.rolls():
            if kind != "item":
                continue
            if SHOP_ITEMS[iid][2] in PVP_KINDS:
                self.assertIn(iid, EXOTIC_ITEMS, f"{iid} is PvP gear and not exotic")

    def test_exotic_pvp_gear_can_still_appear(self):
        seen = {iid for kind, iid in self.rolls() if kind == "item" and iid in EXOTIC_ITEMS}
        self.assertTrue(seen, "no exotic PvP item came up in 4000 rolls")

    def test_non_pvp_items_still_appear(self):
        seen = {iid for kind, iid in self.rolls() if kind == "item"}
        self.assertTrue({"anvil", "pet_pouch", "mythic_lure"} & seen)

    def test_pool_is_not_empty_after_the_filter(self):
        pool = {i for i, v in SHOP_ITEMS.items() if i not in EXOTIC_ITEMS and v[2] not in PVP_KINDS}
        self.assertEqual(pool, {"anvil", "pet_pouch", "mythic_lure"})


if __name__ == "__main__":
    unittest.main()
