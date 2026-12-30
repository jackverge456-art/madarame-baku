"""A solo casino game that times out gives the bet back. Quit and forcequit still lose it (casino_utils.OwnedView)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from casino_utils import OwnedView


class FakeDB:
    def __init__(self):
        self.added = []

    async def add(self, guild_id, user_id, amount):
        self.added.append((guild_id, user_id, amount))


class StubGame(OwnedView):
    game = "Test game"

    def __init__(self, db, user, bet):
        super().__init__(user, timeout=60)
        self.db, self.bet = db, bet

    def staked(self) -> int:
        return self.bet


def make_user():
    return SimpleNamespace(id=2, display_name="Ann", guild=SimpleNamespace(id=1),
                           display_avatar=SimpleNamespace(url="https://example.invalid/a.png"))


class TimeoutRefundTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_refunds_the_bet(self):
        db = FakeDB()
        view = StubGame(db, make_user(), 500)
        view._message = mock.AsyncMock()
        self.assertTrue(await view.abort("Timed out.", refund=True))
        self.assertEqual(db.added, [(1, 2, 500)])
        text = view._message.edit.call_args.kwargs["embed"].description
        self.assertIn("refunded", text)
        self.assertNotIn("You lost", text)

    async def test_quit_still_loses_the_bet(self):
        db = FakeDB()
        view = StubGame(db, make_user(), 500)
        view._message = mock.AsyncMock()
        await view.abort("Quit.", 2)
        self.assertEqual(db.added, [])
        self.assertIn("You lost", view._message.edit.call_args.kwargs["embed"].description)

    async def test_no_message_still_refunds(self):
        db = FakeDB()
        view = StubGame(db, make_user(), 250)
        self.assertTrue(await view.abort("Timed out.", refund=True))
        self.assertEqual(db.added, [(1, 2, 250)])

    async def test_a_finished_game_is_not_refunded_twice(self):
        db = FakeDB()
        view = StubGame(db, make_user(), 500)
        await view.abort("Timed out.", refund=True)
        self.assertFalse(await view.abort("Timed out.", refund=True))
        self.assertEqual(db.added, [(1, 2, 500)])


if __name__ == "__main__":
    unittest.main()
