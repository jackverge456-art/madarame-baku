"""Sevens with bets: the stake is taken when the game starts, and always ends up in the right place."""
import asyncio
import os
import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import discord
from discord.ext import commands

import activegames
import db as D
from cogs import sevens as cog_module
from sevens_logic import DIFFICULTIES, SEVEN, SevensGame, choose, pot_size
from tests.test_sevens_game import RESPONSE, FakeChannel, click, member, press

G = 1


class SevensBetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)     # debug mode makes opening the database take seconds
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = D.Database(os.path.join(self.tmp.name, "bot.db"))
        await self.db.connect()
        self.people = [member(i) for i in (1, 2, 3)]
        for user in self.people:
            await self.db.adjust(G, user.id, 1_000 - await self.db.balance(G, user.id))
        activegames.ACTIVE.clear()
        self.addCleanup(activegames.ACTIVE.clear)
        patcher = mock.patch.dict("lobby._denied_at", clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        await self.db.conn.close()
        self.tmp.cleanup()

    async def cash(self):
        return [await self.db.balance(G, m.id) for m in self.people]

    async def lobby(self, *args):
        self.channel = FakeChannel()
        self.message = self.channel.message
        self.notes = []

        async def send(text=None, *, embed=None, view=None, **kwargs):
            if view is None:
                self.notes.append(text)
                return
            await self.message.edit(embed=embed, view=view)
            return self.message

        bot = SimpleNamespace(db=self.db, cooldowns=mock.MagicMock())
        ctx = SimpleNamespace(author=self.people[0], guild=SimpleNamespace(id=G), channel=self.channel, send=send, bot=bot,
                              command=SimpleNamespace(qualified_name="sevens"))
        cog = cog_module.Sevens(bot)
        self.task = asyncio.create_task(cog.sevens.callback(cog, ctx, *args))
        for _ in range(500):
            if self.message.view is not None or self.task.done():
                break
            await asyncio.sleep(0.005)
        return self.message.view

    async def table(self, joiners=0, *args):
        view = await self.lobby(*(args or ("100",)))
        for user in self.people[1:joiners + 1]:
            await press(view, "Join", user)
        await press(view, "Start now", self.people[0])
        for _ in range(500):
            if isinstance(self.message.view, cog_module.BoardView):
                return self.message.view.table
            await asyncio.sleep(0.005)
        self.fail("the table never opened")

    async def end_with(self, table, winner):
        """Give this seat one card it can play and let it play."""
        table.game.table.clear()
        table.game.hands[winner] = [(0, SEVEN)]
        table.game.turn = winner
        if winner in table.people():
            await table.human_move(winner, table.move_no, (0, SEVEN))
        else:
            async with table.lock:
                await table._advance()
        await asyncio.wait_for(self.task, 5)

    async def test_winning_alone_pays_the_pot_shown(self):
        table = await self.table(0, "100", "hard")
        self.assertEqual((await self.cash())[0], 900)
        await self.end_with(table, 0)
        self.assertEqual((await self.cash())[0], 900 + pot_size(100, 1, "hard"))
        self.assertIn(f"{pot_size(100, 1, 'hard'):,}", self.message.embed.description)
        self.assertEqual(activegames.ACTIVE, {})

    async def test_losing_to_a_bot_loses_the_bet(self):
        await self.end_with(await self.table(), 1)
        self.assertEqual(await self.cash(), [900, 1_000, 1_000])
        self.assertIn("A bot won", self.message.embed.description)

    async def test_the_winner_takes_everyones_bet(self):
        await self.end_with(await self.table(joiners=1), 1)
        self.assertEqual(await self.cash(), [900, 900 + pot_size(100, 2, "normal"), 1_000])

    async def test_a_free_game_moves_no_money(self):
        await self.end_with(await self.table(0, "easy"), 0)
        self.assertEqual(await self.cash(), [1_000] * 3)

    async def test_quitting_leaves_the_bet_in_the_pot_and_a_bot_plays_on(self):
        table = await self.table(joiners=1)
        self.assertEqual(await activegames.quit_member(G, 2, "You quit."), 1)
        self.assertIsNone(table.seat_of(2))
        await self.end_with(table, 0)
        self.assertEqual(await self.cash(), [900 + pot_size(100, 2, "normal"), 900, 1_000])

    async def test_the_game_ends_when_everyone_quits(self):
        await self.table()
        await activegames.quit_member(G, 1, "You quit.")
        await asyncio.wait_for(self.task, 5)
        self.assertEqual((await self.cash())[0], 900)

    async def test_bets_come_back_if_the_table_cant_be_shown(self):
        table = await self.table(joiners=1)
        self.message.fail = discord.HTTPException(RESPONSE, "refused")
        await table.auto_move(table.move_no)
        await asyncio.wait_for(self.task, 5)
        self.assertEqual(await self.cash(), [1_000] * 3)

    async def test_quitting_the_lobby_costs_nothing(self):
        view = await self.lobby("100")
        await press(view, "Join", self.people[1])
        await activegames.quit_member(G, 2, "You quit.")
        self.assertEqual(view.players, [self.people[0]])
        await activegames.quit_member(G, 1, "You quit.")
        await asyncio.wait_for(self.task, 5)
        self.assertEqual(await self.cash(), [1_000] * 3)
        self.assertIsNone(self.message.view)

    async def test_people_who_cant_pay_are_kept_out(self):
        await self.db.adjust(G, 2, -950)
        view = await self.lobby("100")
        await press(view, "Join", self.people[1])
        self.assertEqual(len(view.players), 1)
        await press(view, "Join", self.people[2])
        await self.db.adjust(G, 3, -950)                # spent it while waiting
        await press(view, "Start now", self.people[0])
        await asyncio.sleep(0.2)
        self.assertIn("couldn't pay", self.notes[0])
        self.assertEqual(len(self.message.view.table.players), 1)
        self.task.cancel()

    async def test_only_the_host_picks_the_difficulty(self):
        view = await self.lobby("100")
        select = view.pick_difficulty
        for user, expected in ((self.people[1], "normal"), (self.people[0], "hard")):
            with mock.patch.object(type(select), "values", ["hard"]):
                await select.callback(click(user))
            self.assertEqual(view.difficulty, expected)
        self.assertEqual([o.value for o in select.options if o.default], ["hard"])
        await press(view, "Start now", self.people[0])
        await asyncio.sleep(0.2)
        self.assertEqual(self.message.view.table.difficulty, "hard")
        self.task.cancel()

    async def test_the_words_can_come_in_either_order(self):
        for args in (("hard", "100"), ("100", "hard")):
            view = await self.lobby(*args)
            self.assertEqual((view.bet, view.difficulty), (100, "hard"))
            self.task.cancel()
        for args in (("100", "brutal"), ("banana",)):
            await self.lobby(*args)
            with self.assertRaises(commands.BadArgument):
                await self.task

    async def test_resend_posts_the_table_again(self):
        table = await self.table()
        self.message.delete = mock.AsyncMock()
        self.assertEqual(await activegames.resend_for(None, G, 1), 1)
        self.message.delete.assert_awaited()
        self.assertIs(table.message, self.channel.message)
        self.task.cancel()


class DifficultyTests(unittest.TestCase):
    def wins(self, level, games):
        rng = random.Random(7)
        won = 0
        for _ in range(games):
            game = SevensGame(["me", "b1", "b2"], rng=rng)
            while game.winner is None:
                if not game.playable_cards(game.turn):
                    game.pass_turn()
                else:
                    game.play(choose(game, "normal" if game.turn == 0 else level, {0}))
            won += game.winner == 0
        return won / games

    def test_each_level_is_harder_and_none_can_be_farmed(self):
        random.seed(7)
        rates = {level: self.wins(level, games) for level, games in (("easy", 400), ("normal", 400), ("hard", 150))}
        self.assertGreater(rates["easy"], rates["normal"] + 0.2)
        self.assertGreater(rates["normal"], rates["hard"] + 0.05)
        for level, rate in rates.items():
            self.assertLess(rate * pot_size(1000, 1, level) / 1000, 1.1, level)     # 1.1 leaves room for luck

    def test_pots(self):
        self.assertEqual([pot_size(100, 1, d) for d in DIFFICULTIES], [120, 280, 450])
        self.assertEqual({pot_size(100, 4, d) for d in DIFFICULTIES}, {400})      # no bots at a full table


if __name__ == "__main__":
    unittest.main()
