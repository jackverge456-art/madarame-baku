"""Regression tests for builds 147-155: the daily bank tax, the home-server gate and train's pet choice."""
import os
import tempfile
import unittest
from unittest import mock

from db import Database

DAY = 24 * 60 * 60


class BankTaxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "tax.db"))
        await self.db.connect()
        for uid, bank in ((1, 25_000_000), (2, 9_999_999), (3, 60_000_000), (4, 10_000_000)):
            await self.db.conn.execute("INSERT INTO users (guild_id, user_id, balance, bank) VALUES (?, ?, 0, ?)",
                                       (7, uid, bank))
        await self.db.conn.commit()

    async def asyncTearDown(self):
        await self.db.conn.close()
        self.tmp.cleanup()

    async def bank(self, uid):
        cur = await self.db.conn.execute("SELECT bank FROM users WHERE guild_id=7 AND user_id=?", (uid,))
        return (await cur.fetchone())[0]

    async def test_first_run_only_starts_the_clock(self):
        self.assertEqual(await self.db.bank_tax_run(7, 1000.0), 0)
        self.assertEqual(await self.bank(1), 25_000_000)

    async def test_two_percent_per_ten_million_capped_at_ten(self):
        await self.db.bank_tax_run(7, 1000.0)
        taken = await self.db.bank_tax_run(7, 1000.0 + DAY)
        self.assertEqual(await self.bank(1), 24_000_000)      # 25M -> 4%
        self.assertEqual(await self.bank(2), 9_999_999)       # under 10M: untouched
        self.assertEqual(await self.bank(3), 54_000_000)      # 60M -> capped at 10%
        self.assertEqual(await self.bank(4), 9_800_000)       # exactly 10M -> 2%
        self.assertEqual(taken, 1_000_000 + 6_000_000 + 200_000)

    async def test_not_taxed_twice_in_one_day(self):
        await self.db.bank_tax_run(7, 1000.0)
        await self.db.bank_tax_run(7, 1000.0 + DAY)
        self.assertEqual(await self.db.bank_tax_run(7, 1000.0 + DAY + 60), 0)
        self.assertEqual(await self.bank(1), 24_000_000)


class JournalModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_database_stays_in_wal_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(os.path.join(tmp, "wal.db"))
            try:
                # only the "WAL mode failed" warning matters here. Other warnings (asyncio's slow-task notices
                # on a busy machine) are not about the journal mode, so they must not fail this test.
                with mock.patch("logging.warning") as wal_warning:
                    await db.connect()
                wal_warning.assert_not_called()
                async with db.conn.execute("PRAGMA journal_mode") as cur:
                    mode = (await cur.fetchone())[0]
            finally:
                if getattr(db, "conn", None) is not None:
                    await db.conn.close()      # a left-open connection keeps the test process alive
        self.assertEqual(mode.lower(), "wal")


class HomeServerGateTests(unittest.TestCase):
    class Guild:
        def __init__(self, gid):
            self.id = gid

    def setUp(self):
        self.saved = os.environ.get("GUILD_ID")

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("GUILD_ID", None)
        else:
            os.environ["GUILD_ID"] = self.saved

    def test_only_other_servers_are_blocked(self):
        from bot import _away_from_home
        os.environ["GUILD_ID"] = "111"
        self.assertFalse(_away_from_home(None))                # DMs aren't a server
        self.assertFalse(_away_from_home(self.Guild(111)))     # the home server
        self.assertTrue(_away_from_home(self.Guild(222)))      # anywhere else
        self.assertFalse(_away_from_home(self.Guild(1588674824560058512)))      # in config.EXTRA_SERVERS

    def test_nothing_blocked_without_guild_id(self):
        from bot import _away_from_home
        os.environ.pop("GUILD_ID", None)
        self.assertFalse(_away_from_home(self.Guild(222)))


class TrainPetChoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_skips_maxed_pets(self):
        from config import PETS, pet_max_level
        from utils import best_pet_level
        by_rarity = {}
        for pid, (_name, _emoji, rarity) in PETS.items():
            by_rarity.setdefault(rarity, pid)
        legendary, common = by_rarity["Legendary"], by_rarity["Common"]

        class DB:
            async def pet_levels(self, guild_id, user_id):
                return {legendary: (pet_max_level("Legendary"), 0, 0.0), common: (3, 0, 0.0)}

            async def user_favourites(self, guild_id, user_id):
                return set()

        self.assertEqual((await best_pet_level(DB(), 1, 1))[0], legendary)                 # strongest overall
        self.assertEqual((await best_pet_level(DB(), 1, 1, below_max=True))[0], common)    # strongest not maxed

    async def test_all_maxed_gives_none(self):
        from config import PETS, pet_max_level
        from utils import best_pet_level
        pid = next(iter(PETS))

        class DB:
            async def pet_levels(self, guild_id, user_id):
                return {pid: (pet_max_level(PETS[pid][2]), 0, 0.0)}

            async def user_favourites(self, guild_id, user_id):
                return set()

        self.assertIsNone(await best_pet_level(DB(), 1, 1, below_max=True))


class FavouritePetChoiceTests(unittest.IsolatedAsyncioTestCase):
    """Train, pet duels and races use your favourite pet. With no favourite, your strongest pet."""

    def pets(self):
        from config import PETS
        by_rarity = {}
        for pid, (_name, _emoji, rarity) in PETS.items():
            by_rarity.setdefault(rarity, []).append(pid)
        return by_rarity

    def db(self, levels, favourites):
        class DB:
            async def pet_levels(self, guild_id, user_id):
                return dict(levels)

            async def user_favourites(self, guild_id, user_id):
                return set(favourites)
        return DB()

    async def test_a_weaker_favourite_beats_a_stronger_pet(self):
        from utils import best_pet, best_pet_level
        p = self.pets()
        legendary, common = p["Legendary"][0], p["Common"][0]
        db = self.db({legendary: (20, 0, 0.0), common: (1, 0, 0.0)}, {common})
        self.assertEqual(await best_pet_level(db, 1, 1), (common, 1))
        self.assertEqual(await best_pet(db, 1, 1, below_max=True), common)

    async def test_strongest_of_several_favourites(self):
        from utils import best_pet
        p = self.pets()
        legendary, epic, common = p["Legendary"][0], p["Epic"][0], p["Common"][0]
        db = self.db({legendary: (20, 0, 0.0), epic: (5, 0, 0.0), common: (5, 0, 0.0)}, {epic, common})
        self.assertEqual(await best_pet(db, 1, 1), epic)

    async def test_favourite_you_no_longer_own_is_ignored(self):
        from utils import best_pet
        p = self.pets()
        legendary, common = p["Legendary"][0], p["Common"][0]
        db = self.db({legendary: (5, 0, 0.0)}, {common})
        self.assertEqual(await best_pet(db, 1, 1), legendary)

    async def test_maxed_favourites_leave_nothing_to_train(self):
        from config import pet_max_level
        from utils import best_pet
        p = self.pets()
        legendary, common = p["Legendary"][0], p["Common"][0]
        db = self.db({legendary: (3, 0, 0.0), common: (pet_max_level("Common"), 0, 0.0)}, {common})
        self.assertIsNone(await best_pet(db, 1, 1, below_max=True))    # train then says the favourite is maxed
        self.assertEqual(await best_pet(db, 1, 1), common)              # duels and races still use it


if __name__ == "__main__":
    unittest.main()
