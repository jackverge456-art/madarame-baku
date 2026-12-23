"""Lobby pots: when several people join a three card poker, poker dice or war lobby, they share one game and the best
result takes the pot. Module: lobby_pot.py (no other tests cover it). Instruction: "make three card poker pvp when people
join your lobby and not three separate games against the bot ... do the same to likewise games"."""
import types
import unittest

from casino_logic import tcp_rank
from config import EXTRA_HOUSE_EDGE, HOUSE_EDGE
from lobby_pot import best_of, house_take, split_pot, take_stakes


class _Member:
    def __init__(self, uid, name):
        self.id, self.display_name = uid, name

    def __repr__(self):
        return self.display_name


class _DB:
    def __init__(self, balances):
        self.balances = dict(balances)

    async def remove(self, guild_id, user_id, amount):
        if self.balances.get(user_id, 0) < amount:
            return False
        self.balances[user_id] -= amount
        return True

    async def add(self, guild_id, user_id, amount):
        self.balances[user_id] = self.balances.get(user_id, 0) + amount


def _bot(db):
    return types.SimpleNamespace(db=db)


class BestOfTests(unittest.TestCase):
    def test_highest_score_wins(self):
        a, b, c = _Member(1, "a"), _Member(2, "b"), _Member(3, "c")
        self.assertEqual(best_of({a: 3, b: 7, c: 5}), [b])

    def test_ties_all_win(self):
        a, b, c = _Member(1, "a"), _Member(2, "b"), _Member(3, "c")
        self.assertEqual(best_of({a: 4, b: 4, c: 1}), [a, b])

    def test_three_card_straight_flush_beats_three_of_a_kind(self):
        flush = [(9, 0), (8, 0), (7, 0)]        # 9-8-7 of one suit
        trips = [(5, 0), (5, 1), (5, 2)]        # three fives
        a, b = _Member(1, "flush"), _Member(2, "trips")
        self.assertEqual(best_of({a: tcp_rank(flush), b: tcp_rank(trips)}), [a])


class SplitPotTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_winner_gets_the_pot_less_the_house_take(self):
        a = _Member(1, "a")
        db = _DB({})
        paid = await split_pot(_bot(db), 1, [a], 200)
        self.assertEqual(paid[a], house_take(200))
        self.assertEqual(db.balances[1], house_take(200))
        self.assertLess(house_take(200), 200)

    async def test_split_gives_the_leftover_coins_to_the_first_winner(self):
        a, b = _Member(1, "a"), _Member(2, "b")
        db = _DB({})
        pot = 101
        paid = await split_pot(_bot(db), 1, [a, b], pot)
        total = house_take(pot)
        self.assertEqual(paid[a] + paid[b], total)
        self.assertLessEqual(abs(paid[a] - paid[b]), 1)
        self.assertGreaterEqual(paid[a], paid[b])

    def test_house_take_matches_the_roulette_cut(self):
        self.assertEqual(house_take(1000), int(1000 * HOUSE_EDGE * (1 - EXTRA_HOUSE_EDGE)))


class TakeStakesTests(unittest.IsolatedAsyncioTestCase):
    async def test_everyone_is_charged_when_all_can_pay(self):
        a, b = _Member(1, "a"), _Member(2, "b")
        db = _DB({1: 100, 2: 100})
        ok = await take_stakes(_bot(db), 1, [a, b], 60)
        self.assertTrue(ok)
        self.assertEqual(db.balances, {1: 40, 2: 40})

    async def test_nobody_is_charged_when_one_cannot_pay(self):
        a, b, c = _Member(1, "a"), _Member(2, "b"), _Member(3, "c")
        db = _DB({1: 100, 2: 100, 3: 10})
        ok = await take_stakes(_bot(db), 1, [a, b, c], 60)
        self.assertFalse(ok)
        self.assertEqual(db.balances, {1: 100, 2: 100, 3: 10})


if __name__ == "__main__":
    unittest.main()
