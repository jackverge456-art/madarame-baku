"""Bet amounts (250k, 15%) and the 'solo' word anywhere after a game's name."""
import types
import unittest

from discord.ext import commands

import utils


class _DB:
    def __init__(self, cash, bank=0):
        self.cash, self.bank = cash, bank

    async def accounts(self, guild_id, user_id):
        return self.cash, self.bank


class BetAmountTests(unittest.IsolatedAsyncioTestCase):
    async def amount(self, text, cash=1000, bank=0, source="cash"):
        return await utils.resolve_amount(_DB(cash, bank), 1, 1, text, source)

    async def test_k_means_thousand(self):
        self.assertEqual(await self.amount("250k"), (True, 250_000))
        self.assertEqual(await self.amount("250K"), (True, 250_000))

    async def test_percent_of_cash(self):
        self.assertEqual(await self.amount("15%"), (True, 150))
        self.assertEqual(await self.amount("100%"), (True, 1000))
        self.assertEqual(await self.amount("12.5%"), (True, 125))
        self.assertEqual(await self.amount("15 %"), (True, 150))

    async def test_percent_of_bank_when_source_is_bank(self):
        self.assertEqual(await self.amount("50%", cash=10, bank=400, source="bank"), (True, 200))

    async def test_bad_percents(self):
        for text in ("0%", "101%", "-5%", "abc%", "%"):
            self.assertEqual(await self.amount(text), (False, None), text)
        self.assertEqual(await self.amount("1%", cash=50), (False, None))   # rounds down to nothing

    async def test_half_and_all_unchanged(self):
        self.assertEqual(await self.amount("half"), (True, 500))
        self.assertEqual(await self.amount("all"), (True, None))


class StripSoloTests(unittest.TestCase):
    def setUp(self):
        import bot as bot_module
        self.cls = next(c for c in vars(bot_module).values()
                        if isinstance(c, type) and "strip_solo" in vars(c))

        async def game(ctx):
            pass
        game.has_lobby = True

        async def group_cb(ctx):
            pass
        cmds = {"slot": commands.Group(group_cb, name="slot"),
                "slot machine": types.SimpleNamespace(callback=game),
                "coinflip": types.SimpleNamespace(callback=game)}
        self.fake = types.SimpleNamespace(get_command=cmds.get, solo_ids=set())

    def strip(self, content):
        msg = types.SimpleNamespace(content=content, id=42)
        self.cls.strip_solo(self.fake, msg, ",")
        return msg.content, 42 in self.fake.solo_ids

    def test_solo_after_the_bet(self):
        self.assertEqual(self.strip(",slot machine 100 solo"), (",slot machine 100", True))

    def test_solo_before_the_bet(self):
        self.assertEqual(self.strip(",slot machine solo 100"), (",slot machine 100", True))

    def test_solo_at_the_end_of_other_games(self):
        self.assertEqual(self.strip(",coinflip 50 heads solo"), (",coinflip 50 heads", True))

    def test_no_solo_leaves_the_message(self):
        self.assertEqual(self.strip(",slot machine 100"), (",slot machine 100", False))


if __name__ == "__main__":
    unittest.main()
