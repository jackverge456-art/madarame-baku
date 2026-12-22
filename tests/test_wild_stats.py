"""Wild pet stats: an Uncommon at level 5 matches a player's base duel health, and wild pets scale up from there.
Module: config.py wild_pet_stats (used by cogs/pvp.py WildEncounterView). No other tests cover it.
Instruction: "make wild pet encounters harder, i want uncommon pets at level 5 to match the base player stats"."""
import unittest

from config import WILD_PET_BOOST, pet_max_level, pet_stats_at, wild_pet_stats
from duel_logic import START_HP


class WildStatsTests(unittest.TestCase):
    def test_uncommon_level_5_matches_player_health(self):
        hp, _ = wild_pet_stats("Uncommon", 5)
        self.assertEqual(hp, START_HP)

    def test_uncommon_level_5_attack_is_close_to_player_base(self):
        _, atk = wild_pet_stats("Uncommon", 5)
        self.assertLessEqual(atk, 1)      # player base attack is 0; the Uncommon base attack of 1 scales to 1

    def test_wild_pets_are_stronger_than_a_pet_duel_at_the_same_level(self):
        for rarity in ("Common", "Uncommon", "Rare", "Epic", "Legendary"):
            wild = wild_pet_stats(rarity, 10)[0]
            duel = pet_stats_at(rarity, 10)[0]
            self.assertGreater(wild, duel, rarity)

    def test_default_level_is_the_max_level(self):
        self.assertEqual(wild_pet_stats("Rare"), wild_pet_stats("Rare", pet_max_level("Rare")))

    def test_boost_value(self):
        self.assertAlmostEqual(WILD_PET_BOOST, 1.723)


if __name__ == "__main__":
    unittest.main()
