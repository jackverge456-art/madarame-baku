import random
import unittest

from sevens_logic import RANKS, SEVEN, SUITS, SevensGame, bot_choice, card_name, seats_for


class SeatsTest(unittest.TestCase):
    def test_full_table_has_four_seats(self):
        self.assertEqual(seats_for(4), 4)

    def test_smaller_tables_have_three_seats(self):
        for humans in (1, 2, 3):
            self.assertEqual(seats_for(humans), 3)


class DealTest(unittest.TestCase):
    def test_four_players_get_13_cards_each(self):
        game = SevensGame(["a", "b", "c", "d"], rng=random.Random(1))
        self.assertEqual([len(h) for h in game.hands], [13, 13, 13, 13])

    def test_three_players_get_18_17_17_and_all_52_cards(self):
        game = SevensGame(["a", "b", "c"], rng=random.Random(2))
        self.assertEqual(sorted(len(h) for h in game.hands), [17, 17, 18])
        dealt = [c for h in game.hands for c in h]
        self.assertEqual(len(set(dealt)), 52)

    def test_starter_holds_the_18th_card_with_three_players(self):
        game = SevensGame(["a", "b", "c"], rng=random.Random(3))
        self.assertEqual(len(game.hands[game.turn]), 18)

    def test_rejects_wrong_player_count(self):
        with self.assertRaises(ValueError):
            SevensGame(["a", "b"])
        with self.assertRaises(ValueError):
            SevensGame(["a", "b", "c", "d", "e"])


class PlayTest(unittest.TestCase):
    def setUp(self):
        self.game = SevensGame(["a", "b", "c", "d"], rng=random.Random(4))
        # Give the current player a known hand so the test controls what is playable
        self.me = self.game.turn
        self.game.hands[self.me] = [(0, SEVEN), (0, 0), (1, 5)]

    def test_only_a_seven_opens_an_empty_suit(self):
        self.assertTrue(self.game.is_playable((0, SEVEN)))
        self.assertFalse(self.game.is_playable((0, 0)))

    def test_neighbours_of_a_row_become_playable(self):
        self.game.play((0, SEVEN))
        self.assertEqual(self.game.table[0], (SEVEN, SEVEN))
        self.assertTrue(self.game.is_playable((0, SEVEN - 1)))
        self.assertTrue(self.game.is_playable((0, SEVEN + 1)))
        self.assertFalse(self.game.is_playable((0, SEVEN + 2)))

    def test_cannot_play_a_card_not_in_hand(self):
        with self.assertRaises(ValueError):
            self.game.play((2, SEVEN))

    def test_cannot_pass_while_holding_a_playable_card(self):
        with self.assertRaises(ValueError):
            self.game.pass_turn()

    def test_can_pass_when_nothing_is_playable(self):
        self.game.hands[self.me] = [(0, 0)]
        before = self.game.turn
        self.game.pass_turn()
        self.assertNotEqual(self.game.turn, before)

    def test_turn_moves_on_after_a_play(self):
        before = self.game.turn
        self.game.play((0, SEVEN))
        self.assertEqual(self.game.turn, (before + 1) % 4)

    def test_emptying_your_hand_wins_and_stops_the_game(self):
        self.game.hands[self.me] = [(0, SEVEN)]
        self.game.play((0, SEVEN))
        self.assertEqual(self.game.winner, self.me)
        with self.assertRaises(ValueError):
            self.game.play((1, SEVEN))


class RankingTest(unittest.TestCase):
    def test_fewer_cards_ranks_higher_and_ties_share_a_place(self):
        game = SevensGame(["a", "b", "c", "d"], rng=random.Random(5))
        game.hands = [[(0, 0)] * 3, [(0, 0)] * 1, [(0, 0)] * 3, []]
        ranking = game.ranking()
        self.assertEqual(ranking[0], (1, "d", 0))
        self.assertEqual(ranking[1], (2, "b", 1))
        self.assertEqual([place for place, _, _ in ranking[2:]], [3, 3])


class TableRowsTest(unittest.TestCase):
    def test_empty_suits_show_a_dash(self):
        game = SevensGame(["a", "b", "c"], rng=random.Random(6))
        rows = game.table_rows()
        self.assertEqual([symbol for symbol, _ in rows], SUITS)
        self.assertTrue(all(row == "-" for _, row in rows))

    def test_a_row_runs_from_lowest_to_highest_card(self):
        game = SevensGame(["a", "b", "c"], rng=random.Random(7))
        game.table[1] = (SEVEN - 2, SEVEN + 1)
        row = dict(game.table_rows())[SUITS[1]]
        self.assertEqual(row, " ".join(RANKS[SEVEN - 2:SEVEN + 2]))


class BotChoiceTest(unittest.TestCase):
    def test_bot_picks_a_playable_card(self):
        game = SevensGame(["a", "b", "c", "d"], rng=random.Random(8))
        game.hands[game.turn] = [(0, SEVEN), (2, SEVEN), (3, 0)]
        self.assertIn(bot_choice(game), game.playable_cards(game.turn))

    def test_card_name_shows_rank_and_suit(self):
        self.assertEqual(card_name((1, SEVEN)), "7" + SUITS[1])


if __name__ == "__main__":
    unittest.main()
