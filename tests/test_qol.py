"""The quality-of-life rules: nicknames, presets, spare-copy selling, help search, quantities, repair cost, digest text."""
import unittest

from cogs.qol import digest_text
from qol_rules import (help_matches, parse_quantity, repair_cost, spare_plan, valid_nickname, valid_preset_name)


class NicknameTests(unittest.TestCase):
    def test_short_plain_names_are_fine(self):
        self.assertTrue(valid_nickname("Sly"))
        self.assertTrue(valid_nickname("  Sir Fluffington  "))

    def test_empty_long_or_pinging_names_are_refused(self):
        self.assertFalse(valid_nickname("   "))
        self.assertFalse(valid_nickname("x" * 17))
        self.assertFalse(valid_nickname("@everyone"))
        self.assertFalse(valid_nickname("<@123>"))


class PresetNameTests(unittest.TestCase):
    def test_letters_and_digits_starting_with_a_letter(self):
        self.assertTrue(valid_preset_name("big"))
        self.assertTrue(valid_preset_name("big2"))

    def test_numbers_and_reserved_words_are_refused(self):
        self.assertFalse(valid_preset_name("250k"))     # would be read as a bet
        self.assertFalse(valid_preset_name("all"))
        self.assertFalse(valid_preset_name("half"))
        self.assertFalse(valid_preset_name("big bet"))
        self.assertFalse(valid_preset_name("x" * 13))


class SparePlanTests(unittest.TestCase):
    KNOWN = {"mouse": 1, "fox": 1, "kraken": 1}

    def test_keeps_one_copy_and_sells_the_rest(self):
        plan = spare_plan([("mouse", 3, 4), ("fox", 1, 2)], set(), self.KNOWN, lambda p: p == "kraken")
        self.assertEqual(plan, [("mouse", 2, 4)])

    def test_favourites_and_exotics_are_never_sold(self):
        plan = spare_plan([("mouse", 3, 4), ("kraken", 5, 60)], {"mouse"}, self.KNOWN, lambda p: p == "kraken")
        self.assertEqual(plan, [])

    def test_unknown_pets_are_left_alone(self):
        plan = spare_plan([("ghost", 4, 1)], set(), self.KNOWN, lambda p: False)
        self.assertEqual(plan, [])


class HelpSearchTests(unittest.TestCase):
    def test_every_word_must_match(self):
        self.assertTrue(help_matches("pet info", "pet info", "Look at one of your pets"))
        self.assertFalse(help_matches("pet poker", "pet info", "Look at one of your pets"))

    def test_matches_the_description_too(self):
        self.assertTrue(help_matches("poker", "three card", "Three card poker"))

    def test_empty_query_matches_nothing(self):
        self.assertFalse(help_matches("   ", "pet info", "x"))


class QuantityTests(unittest.TestCase):
    def test_plain_name_is_one(self):
        self.assertEqual(parse_quantity("Pet Pouch"), ("Pet Pouch", 1))

    def test_x_quantity_is_taken_off_the_name(self):
        self.assertEqual(parse_quantity("Pet Pouch x5"), ("Pet Pouch", 5))
        self.assertEqual(parse_quantity("pet pouch X 3"), ("pet pouch", 3))

    def test_quantity_is_capped(self):
        self.assertEqual(parse_quantity("Pet Pouch x99"), ("Pet Pouch", 10))

    def test_name_without_a_space_before_x_is_kept_whole(self):
        self.assertEqual(parse_quantity("Max"), ("Max", 1))


class RepairCostTests(unittest.TestCase):
    def test_full_repair_is_sixty_percent_of_the_shop_price(self):
        self.assertEqual(repair_cost(1000, 0.6, 20, 20), 600)

    def test_partial_repair_scales_with_wear(self):
        self.assertEqual(repair_cost(1000, 0.6, 10, 20), 300)

    def test_never_below_one(self):
        self.assertEqual(repair_cost(1, 0.6, 1, 72), 1)


class DigestTextTests(unittest.TestCase):
    def test_quiet_day(self):
        self.assertIn("quiet day", digest_text(1, 0, 0, 0, 0, 0))

    def test_busy_day_names_the_numbers(self):
        text = digest_text(1, 5, 1000, -200, 3, 4000)
        self.assertIn("**5** games", text)
        self.assertIn("**3** players", text)
        self.assertIn("the players are down", text)

    def test_single_game_uses_singular(self):
        self.assertIn("**1** game played", digest_text(1, 1, 10, 5, 1, 5))


if __name__ == "__main__":
    unittest.main()
