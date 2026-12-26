"""Players sitting in an open game lobby can't be robbed. Only lobbies count, not other unfinished games."""
import unittest

import activegames


class _Lobby:
    is_lobby = True


class _Game:
    """Stands in for a solo game (blackjack and the like), which has no is_lobby flag."""


class InLobbyTests(unittest.TestCase):
    def setUp(self):
        activegames.ACTIVE.clear()

    def tearDown(self):
        activegames.ACTIVE.clear()

    def test_member_in_a_lobby_is_protected(self):
        view = _Lobby()
        activegames.track(1, 10, view)
        self.assertTrue(activegames.in_lobby(1, 10))

    def test_leaving_the_lobby_removes_protection(self):
        view = _Lobby()
        activegames.track(1, 10, view)
        activegames.untrack(1, 10, view)
        self.assertFalse(activegames.in_lobby(1, 10))

    def test_a_solo_game_does_not_count_as_a_lobby(self):
        game = _Game()
        activegames.track(1, 10, game)
        self.assertFalse(activegames.in_lobby(1, 10))

    def test_other_guilds_and_members_are_not_affected(self):
        activegames.track(1, 10, _Lobby())
        self.assertFalse(activegames.in_lobby(2, 10))
        self.assertFalse(activegames.in_lobby(1, 11))


if __name__ == "__main__":
    unittest.main()
