"""The game lobby card: text, and its buttons in two rows of two (not one wide row of four).
Module: lobby.py GameLobby / closing_view. No other tests cover the lobby layout.
Instruction: "update the mobile lobby ui the buttons are to big and have alot of empty space on the side"."""
import types
import unittest

import discord

from lobby import GameLobby, closing_view


def _member(uid, name):
    return types.SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>")


def _ctx():
    host = _member(1, "Ann")
    return types.SimpleNamespace(guild=types.SimpleNamespace(id=9), author=host,
                                 bot=types.SimpleNamespace(), command=None)


class LobbyLayoutTests(unittest.IsolatedAsyncioTestCase):
    def rows(self, lobby):
        """The ActionRows inside the lobby's card, each as its list of buttons."""
        card = lobby.children[0]
        return [[b for b in row.children] for row in card.children if isinstance(row, discord.ui.ActionRow)]

    async def test_buttons_are_two_rows_of_two(self):
        lobby = GameLobby(_ctx(), "Blackjack", None)
        rows = self.rows(lobby)
        self.assertEqual([len(r) for r in rows], [2, 2])
        self.assertEqual([b.label for b in rows[0]], ["Join", "Leave"])
        self.assertEqual([b.label for b in rows[1]], ["Start", "Start solo"])

    async def test_text_lists_players_and_bet(self):
        lobby = GameLobby(_ctx(), "Blackjack", None)
        self.assertIn("## 🎮 Blackjack", lobby.text())
        self.assertIn("(1/", lobby.text())
        self.assertIn("Ann", lobby.text())
        self.assertNotIn("Bet:", lobby.text())

    async def test_start_needs_enough_players(self):
        lobby = GameLobby(_ctx(), "PvP gauntlet", None, min_players=3, solo_ok=False)
        self.assertTrue(lobby.start_button.disabled)
        self.assertTrue(lobby.solo_button.disabled)
        lobby.players += [_member(2, "Bo"), _member(3, "Cy")]
        lobby.build()
        self.assertFalse(lobby.start_button.disabled)

    async def test_closing_view_has_no_buttons(self):
        view = closing_view("## 🎮 Blackjack\n❌ Cancelled.", discord.Color.red())
        buttons = [i for i in view.walk_children() if isinstance(i, discord.ui.Button)]
        self.assertEqual(buttons, [])
        self.assertIn("Cancelled", view.children[0].children[0].content)


if __name__ == "__main__":
    unittest.main()
