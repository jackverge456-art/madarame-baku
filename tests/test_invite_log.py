import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import db as D  # noqa: E402


class InviteLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "bot.db")

    def run_async(self, coro):
        return asyncio.run(coro)

    def test_reward_is_stored_and_totals_add_up(self):
        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            g, inviter = 1, 100
            self.assertTrue(await database.invite_join_new(g, 201, inviter, 500))
            self.assertTrue(await database.invite_join_new(g, 202, inviter, 500))
            self.assertTrue(await database.invite_join_new(g, 203, inviter, 0))
            # a rejoin is never counted or paid twice
            self.assertFalse(await database.invite_join_new(g, 201, inviter, 500))
            # someone else's invites don't leak into this inviter's totals
            await database.invite_join_new(g, 204, 999, 500)
            self.assertEqual(await database.invite_stats(g, inviter), (3, 1000))
            self.assertEqual(await database.invite_stats(g, 999), (1, 500))
            self.assertEqual(await database.invite_stats(g, 555), (0, 0))
            await database.conn.close()
        self.run_async(scenario())

    def test_migration_adds_reward_to_an_old_table(self):
        # an invite_joins table from before this change, with rows already in it
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE invite_joins (guild_id INTEGER NOT NULL, member_id INTEGER NOT NULL, "
                     "inviter_id INTEGER NOT NULL, joined_at REAL NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, member_id))")
        conn.execute("INSERT INTO invite_joins VALUES (1, 300, 100, 0)")
        conn.commit()
        conn.close()

        async def scenario():
            database = D.Database(self.path)
            await database.connect()
            self.assertEqual(await database.invite_stats(1, 100), (1, 0))
            await database.conn.close()
        self.run_async(scenario())


if __name__ == "__main__":
    unittest.main()
