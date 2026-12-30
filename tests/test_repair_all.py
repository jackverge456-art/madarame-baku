"""`repair all` runs the repair loop straight away through repair_worn_items (cogs/repair.py)."""
import unittest
from unittest import mock

from config import DURABILITY, EXOTIC_ITEMS
from cogs import repair as repair_cog


class FakeDB:
    def __init__(self, owned, wear, can_pay=True):
        self.owned, self.wear, self.can_pay = owned, wear, can_pay
        self.repaired, self.broken = [], []

    async def items_owned(self, g, u):
        return set(self.owned)

    async def item_wear_uses(self, g, u, iid):
        return self.wear.get(iid, 0)

    def item_shop_price(self, g, iid):
        return 1000

    async def remove(self, g, u, amount):
        return self.can_pay

    async def item_repair_record(self, g, u, iid):
        return (0, 0)

    async def item_repair(self, g, u, iid, uses):
        self.repaired.append((iid, uses))

    async def item_break(self, g, u, iid):
        self.broken.append(iid)


def normal_item():
    return next(i for i in DURABILITY if i not in EXOTIC_ITEMS)


class RepairWornItemsTests(unittest.IsolatedAsyncioTestCase):
    async def test_repairs_every_worn_item_with_no_failure(self):
        iid = normal_item()
        db = FakeDB(owned={iid, "anvil"}, wear={iid: 5})
        with mock.patch.object(repair_cog.random, "random", return_value=0.99):
            lines = await repair_cog.repair_worn_items(db, 1, 2)
        self.assertEqual(db.repaired, [(iid, 5)])
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("🔨 Repaired"))

    async def test_skips_items_that_are_not_worn(self):
        iid = normal_item()
        db = FakeDB(owned={iid}, wear={})
        self.assertEqual(await repair_cog.repair_worn_items(db, 1, 2), [])
        self.assertEqual(db.repaired, [])

    async def test_stops_when_the_user_cannot_pay(self):
        iid = normal_item()
        db = FakeDB(owned={iid}, wear={iid: 5}, can_pay=False)
        lines = await repair_cog.repair_worn_items(db, 1, 2)
        self.assertEqual(db.repaired, [])
        self.assertTrue(lines[0].startswith("Ran out of money"))

    async def test_a_failed_repair_breaks_the_item(self):
        iid = normal_item()
        db = FakeDB(owned={iid}, wear={iid: 5})
        with mock.patch.object(repair_cog.random, "random", return_value=0.0):
            lines = await repair_cog.repair_worn_items(db, 1, 2)
        self.assertEqual(db.broken, [iid])
        self.assertEqual(db.repaired, [])
        self.assertTrue(lines[0].startswith("💥"))


if __name__ == "__main__":
    unittest.main()
