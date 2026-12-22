"""Rock paper scissors: picks are made on a private panel, so the other player can't see which button was clicked.
Run from the project folder:
    python -m unittest tests.test_rps_private
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cogs import pvp  # noqa: E402


class _Member:
    def __init__(self, uid, name):
        self.id, self.display_name, self.mention = uid, name, f"<@{uid}>"


class _Response:
    def __init__(self):
        self.sent, self.edited, self._done = [], [], False

    def is_done(self):
        return self._done

    async def send_message(self, content=None, **kwargs):
        self._done = True
        self.sent.append((content, kwargs))

    async def edit_message(self, **kwargs):
        self._done = True
        self.edited.append(kwargs)


class _Interaction:
    def __init__(self, user):
        self.user, self.response = user, _Response()


class _DB:
    def __init__(self):
        self.paid = []

    async def add(self, guild_id, user_id, amount):
        self.paid.append((user_id, amount))


class RPSPrivatePickTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.p1, self.p2, self.db = _Member(1, "Ann"), _Member(2, "Bob"), _DB()
        self.play = pvp.RPSPlayView(self.db, 9, self.p1, self.p2, 100)
        self.results = []

        async def fake_result(interaction, message, title, embed, *args, **kwargs):
            self.results.append((interaction, embed))

        patches = [mock.patch.object(pvp, "play_result", fake_result),
                   mock.patch.object(pvp.bounty_market, "on_result", mock.AsyncMock())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_shared_message_has_no_move_buttons(self):
        labels = [item.label for item in self.play.children]
        self.assertEqual(labels, ["Choose your move"])

    async def open_panel(self, member):
        click = _Interaction(member)
        await self.play.choose.callback(click)
        content, kwargs = click.response.sent[0]
        self.assertTrue(kwargs.get("ephemeral"), "the move panel must be private")
        panel = kwargs["view"]
        self.assertEqual([b.label for b in panel.children], ["Rock", "Paper", "Scissors"])
        return panel

    async def test_picks_stay_private_until_both_have_chosen(self):
        panel1 = await self.open_panel(self.p1)
        click1 = _Interaction(self.p1)
        await panel1.rock.callback(click1)
        self.assertIn("rock", click1.response.edited[0]["content"])     # answered on the private panel
        self.assertEqual(self.results, [])                               # nothing on the shared message yet

        panel2 = await self.open_panel(self.p2)
        click2 = _Interaction(self.p2)
        await panel2.scissors.callback(click2)
        self.assertEqual(len(self.results), 1)
        interaction, embed = self.results[0]
        self.assertIsNone(interaction)                  # the result edits the match message, not the private panel
        self.assertIn("Ann", embed.description or "")  # rock beats scissors
        self.assertEqual(self.db.paid, [(1, 200)])

    async def test_a_second_pick_is_refused(self):
        panel = await self.open_panel(self.p1)
        await panel.rock.callback(_Interaction(self.p1))
        again = _Interaction(self.p1)
        await panel.paper.callback(again)
        self.assertIn("already locked in", again.response.edited[0]["content"])
        self.assertEqual(self.play.choices[1], "rock")

        reopen = _Interaction(self.p1)
        await self.play.choose.callback(reopen)
        self.assertIn("already locked in", reopen.response.sent[0][0])


if __name__ == "__main__":
    unittest.main()
