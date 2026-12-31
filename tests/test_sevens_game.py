"""Plays Sevens through its real buttons and menus against a fake Discord that refuses what the real one refuses."""
import asyncio
import re
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import activegames
from cogs import sevens as sevens_cog

RESPONSE = SimpleNamespace(status=400, reason="Bad Request")
# playing-card symbols that look like emoji but aren't (the joker U+1F0CF is a real one)
NOT_EMOJI = re.compile("[\U0001F0A0-\U0001F0CE\U0001F0D0-\U0001F0FF]")


def check_payload(embed, view):
    """Raise the error Discord would for a message it refuses."""
    if embed is not None:
        assert len(embed) <= 6000 and all(f.value and len(f.value) <= 1024 for f in embed.fields)
    for row in view.to_components() if view is not None else []:
        for item in row["components"]:
            assert len(item.get("options", [])) <= 25
            if NOT_EMOJI.search((item.get("emoji") or {}).get("name") or ""):
                raise discord.HTTPException(RESPONSE, {"code": 50035, "message": "Invalid emoji"})


class FakeMessage:
    id = 99

    def __init__(self, channel):
        self.channel, self.embed, self.view, self.fail = channel, None, None, None

    async def edit(self, *, embed=None, view=None):
        if self.fail:
            raise self.fail
        check_payload(embed, view)
        self.embed, self.view = embed, view


class FakeChannel:
    id = 5

    def __init__(self):
        self.message = FakeMessage(self)
        self.sent = []

    def get_partial_message(self, message_id):
        assert message_id == self.message.id
        return self.message

    async def send(self, *, embed=None, view=None):
        check_payload(embed, view)
        self.message = FakeMessage(self)
        self.message.embed, self.message.view = embed, view
        self.sent.append(embed)
        return self.message


def member(uid):
    return SimpleNamespace(id=uid, display_name=f"Player{uid}")


def click(user):
    return SimpleNamespace(user=user, response=mock.AsyncMock(), followup=mock.AsyncMock(),
                           edit_original_response=mock.AsyncMock())


async def press(view, label, user):
    """Press a button the way discord.py does: the view's check first, then the button."""
    interaction = click(user)
    button = next(b for b in view.children if getattr(b, "label", None) == label)
    if await view.interaction_check(interaction):
        await button.callback(interaction)
    return interaction


async def until(condition):
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("the game never got there")


class SevensGameTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        activegames.ACTIVE.clear()
        self.addCleanup(activegames.ACTIVE.clear)
        patcher = mock.patch.dict("lobby._denied_at", clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def open_table(self, people):
        self.people = [member(i + 1) for i in range(people)]
        self.channel = FakeChannel()
        self.lobby_message = self.channel.message

        async def ctx_send(*, embed, view):
            await self.lobby_message.edit(embed=embed, view=view)
            return self.lobby_message

        ctx = SimpleNamespace(author=self.people[0], guild=SimpleNamespace(id=1), channel=self.channel, send=ctx_send)
        self.task = asyncio.create_task(sevens_cog.Sevens(None).run(ctx))
        await until(lambda: self.lobby_message.view is not None)
        for user in self.people[1:]:
            await press(self.lobby_message.view, "Join", user)
        if people < 4:       # a full table starts by itself
            await press(self.lobby_message.view, "Start now", self.people[0])

    async def table_shown(self):
        await until(lambda: isinstance(self.lobby_message.view, sevens_cog.BoardView))

    async def test_start_opens_the_table_and_every_table_size_plays_to_the_end(self):
        for people in (1, 2, 3, 4):
            with self.subTest(people=people):
                await self.open_table(people)
                await self.table_shown()
                self.assertFalse(activegames.in_lobby(1, 1))
                while (view := self.channel.message.view) is not None:
                    game = view.table.game
                    user = self.people[game.turn]
                    if not game.playable_cards(game.turn):
                        await press(view, "Pass", user)
                        continue
                    shown = (await press(view, "Play a card", user)).response.send_message.call_args.kwargs
                    self.assertTrue(shown["ephemeral"])
                    check_payload(shown["embed"], shown["view"])
                    select = shown["view"].children[0]
                    picked = click(user)
                    with mock.patch.object(type(select), "values", [select.options[0].value]):
                        await select.callback(picked)
                    self.assertIn("You played", picked.edit_original_response.call_args.kwargs["embed"].description)
                await asyncio.wait_for(self.task, 5)
                self.assertIn("wins!", self.channel.message.embed.title)

    async def test_slow_player_is_played_for(self):
        await self.open_table(1)
        await self.table_shown()
        while (view := self.channel.message.view) is not None:
            await view.on_timeout()
        await asyncio.wait_for(self.task, 5)

    async def test_outsiders_and_wrong_turns_are_refused(self):
        await self.open_table(2)
        await self.table_shown()
        view = self.lobby_message.view
        waiting = self.people[1 - view.table.game.turn]
        for user, text in ((member(50), "not playing"), (waiting, "not your turn")):
            reply = await press(view, "Play a card", user)
            self.assertIn(text, reply.response.send_message.call_args.kwargs["content"])
        self.task.cancel()

    async def test_deleted_table_is_posted_again(self):
        await self.open_table(1)
        await self.table_shown()
        self.lobby_message.fail = discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "gone")
        await self.lobby_message.view.on_timeout()
        self.assertEqual(len(self.channel.sent), 1)
        self.assertIsNot(self.channel.message, self.lobby_message)
        self.task.cancel()

    async def test_refused_table_ends_the_game_and_says_so(self):
        await self.open_table(1)
        self.lobby_message.fail = discord.HTTPException(RESPONSE, "refused")
        await asyncio.wait_for(self.task, 5)      # doesn't hang, so the channel is free for a new game
        self.assertIn("couldn't be shown", self.channel.sent[-1].description)


if __name__ == "__main__":
    unittest.main()
