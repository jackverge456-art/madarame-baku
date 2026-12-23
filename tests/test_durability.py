"""Gear durability and anvil repairs. Module: config.py (DURABILITY, REPAIR_COST_SHARE) and cogs/repair.py.
Only test_market_pvp.py mentions the anvil, and only as a market roll. Instruction: "Each item should have atleast 10 uses
before a chance of breaking happens ... the second highest has 35 ... exotics ... increasing their minimum uses by 30% ...
make anvil repairs 40% cheaper ... make the anvil itself unbreakable"."""
import unittest

from config import DURABILITY, EXOTIC_ITEMS, REPAIR_COST_SHARE, SHOP_ITEMS


def free_uses(item_id: str) -> int:
    """Uses before a break can happen. lo is the first use that can break, so there are lo - 1 free uses."""
    return DURABILITY[item_id][0] - 1


def tier_of(item_id: str) -> int:
    return SHOP_ITEMS[item_id][3]


NORMAL = [i for i in DURABILITY if i not in EXOTIC_ITEMS]


class DurabilityTests(unittest.TestCase):
    def test_every_normal_item_has_at_least_ten_free_uses(self):
        for item in NORMAL:
            with self.subTest(item=item):
                self.assertGreaterEqual(free_uses(item), 10)

    def test_lowest_tier_has_ten_free_uses_and_second_highest_has_35(self):
        self.assertEqual({free_uses(i) for i in NORMAL if tier_of(i) == 2}, {10})
        self.assertEqual({free_uses(i) for i in NORMAL if tier_of(i) == 6}, {35})

    def test_free_uses_rise_with_tier(self):
        by_tier = {}
        for i in NORMAL:
            by_tier.setdefault(tier_of(i), set()).add(free_uses(i))
        tiers = sorted(by_tier)
        for lower, higher in zip(tiers, tiers[1:]):
            self.assertLess(max(by_tier[lower]), min(by_tier[higher]), f"tier {lower} vs {higher}")

    def test_max_uses_is_twice_the_minimum_for_normal_items(self):
        for item in NORMAL:
            with self.subTest(item=item):
                lo, hi = DURABILITY[item]
                self.assertEqual(hi, 2 * lo)

    def test_exotic_minimum_is_30_percent_more_than_before_and_max_is_unchanged(self):
        for item in EXOTIC_ITEMS:
            with self.subTest(item=item):
                lo, hi = DURABILITY[item]
                self.assertEqual(lo, 47)     # was 36
                self.assertEqual(hi, 72)


class AnvilTests(unittest.TestCase):
    def test_anvil_never_wears_out(self):
        self.assertNotIn("anvil", DURABILITY)

    def test_full_repair_costs_sixty_percent_of_the_shop_price(self):
        self.assertAlmostEqual(REPAIR_COST_SHARE, 0.6)


if __name__ == "__main__":
    unittest.main()
