import unittest

from casino_logic import roulette_pick


class RoulettePickTests(unittest.TestCase):
    def test_bare_number_is_a_number_bet(self):
        # "roulette 10% 3" used to be rejected; it should mean "roulette 10% number 3"
        self.assertEqual(roulette_pick("3", None), ("number", 3))
        self.assertEqual(roulette_pick("36", None), ("number", 36))

    def test_word_bets_pass_through_lowercased(self):
        self.assertEqual(roulette_pick("Red", None), ("red", None))
        self.assertEqual(roulette_pick("column1", None), ("column1", None))

    def test_number_keyword_keeps_the_number(self):
        self.assertEqual(roulette_pick("number", 17), ("number", 17))
        self.assertEqual(roulette_pick("number", None), ("number", None))

    def test_out_of_range_bare_number_is_left_for_the_command_to_reject(self):
        # games.py checks 0-36; the helper only turns the digits into a number bet
        self.assertEqual(roulette_pick("99", None), ("number", 99))


if __name__ == "__main__":
    unittest.main()
