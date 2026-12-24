"""The make-room prompt: which pet gets offered for sale when a full member wins a wild pet."""
import asyncio
import unittest

from favourites import sell_candidates


class FakeDB:
    def __init__(self, rows, favourites=()):
        self.rows = rows
        self.favourites = set(favourites)

    async def pet_list(self, guild_id, user_id):
        return list(self.rows)

    async def user_favourites(self, guild_id, user_id):
        return set(self.favourites)


def run(coro):
    return asyncio.run(coro)


class SellCandidateTests(unittest.TestCase):
    def test_worst_pet_first_lowest_rarity_then_lowest_level(self):
        db = FakeDB([("fox", 1, 4), ("mouse", 1, 5), ("mouse", 1, 2)])
        self.assertEqual(run(sell_candidates(db, 1, 1)),
                         [("mouse", 1, 2), ("mouse", 1, 5), ("fox", 1, 4)])

    def test_favourites_are_never_offered(self):
        db = FakeDB([("mouse", 1, 2), ("fox", 1, 4)], favourites={"mouse"})
        self.assertEqual(run(sell_candidates(db, 1, 1)), [("fox", 1, 4)])

    def test_exotics_are_never_offered(self):
        db = FakeDB([("kraken", 1, 60), ("fox", 1, 4)])
        self.assertEqual(run(sell_candidates(db, 1, 1)), [("fox", 1, 4)])

    def test_nothing_sellable_gives_no_candidates(self):
        db = FakeDB([("kraken", 1, 60), ("mouse", 1, 2)], favourites={"mouse"})
        self.assertEqual(run(sell_candidates(db, 1, 1)), [])


if __name__ == "__main__":
    unittest.main()
