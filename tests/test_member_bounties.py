import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import db as D  # noqa: E402


class MemberBountyTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "bot.db")

    def test_any_game_bounty_is_claimed_by_any_win_over_the_target(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            bid = await database.bounty_place(1, placer_id=10, target_id=20, amount=500, game=None)
            claims = await database.bounty_claim(1, target_id=20, winner_id=30, game="nim")
            self.assertEqual(claims, [(bid, 500, 10)])
            self.assertEqual(await database.bounty_open_list(1, 20), [])
            await database.conn.close()
        asyncio.run(scenario())

    def test_specific_game_bounty_only_pays_for_that_game(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            bid = await database.bounty_place(1, 10, 20, 500, "carduel")
            self.assertEqual(await database.bounty_claim(1, 20, 30, "nim"), [])
            self.assertEqual(await database.bounty_claim(1, 20, 30, "carduel"), [(bid, 500, 10)])
            await database.conn.close()
        asyncio.run(scenario())

    def test_placer_cannot_claim_their_own_bounty(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            await database.bounty_place(1, placer_id=10, target_id=20, amount=500, game=None)
            self.assertEqual(await database.bounty_claim(1, 20, 10, "duel"), [])
            self.assertEqual(len(await database.bounty_open_list(1, 20)), 1)
            await database.conn.close()
        asyncio.run(scenario())

    def test_a_bounty_is_claimed_once(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            await database.bounty_place(1, 10, 20, 500, None)
            self.assertEqual(len(await database.bounty_claim(1, 20, 30, "duel")), 1)
            self.assertEqual(await database.bounty_claim(1, 20, 31, "duel"), [])
            await database.conn.close()
        asyncio.run(scenario())

    def test_cancel_only_by_the_placer_and_only_while_open(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            bid = await database.bounty_place(1, 10, 20, 500, None)
            self.assertIsNone(await database.bounty_cancel(1, 99, bid))
            self.assertEqual(await database.bounty_cancel(1, 10, bid), 500)
            self.assertIsNone(await database.bounty_cancel(1, 10, bid))
            self.assertEqual(await database.bounty_claim(1, 20, 30, "duel"), [])
            await database.conn.close()
        asyncio.run(scenario())

    def test_bounties_stay_within_their_server(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            await database.bounty_place(1, 10, 20, 500, None)
            self.assertEqual(await database.bounty_claim(2, 20, 30, "duel"), [])
            await database.conn.close()
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
