"""The bounty board channel is wiped and re-posted whenever the board changes. An announcement posted before that
wipe was deleted straight away (placebounty did announce-then-refresh). These tests pin the order down."""
import unittest

from cogs.bounties import Bounties

BOARD_CHANNEL = 42


class FakeChannel:
    def __init__(self):
        self.events: list = []

    async def purge(self, limit=None):
        self.events.append("purge")
        return []

    async def send(self, content=None, **kwargs):
        if "embeds" in kwargs:
            self.events.append(("board", kwargs["embeds"]))
        else:
            self.events.append(("text", content))


class FakeDB:
    def __init__(self, open_bounties):
        self.open_bounties = open_bounties

    def log_channel(self, guild_id, kind):
        return BOARD_CHANNEL if kind == "bounties" else None

    async def bounty_open_list(self, guild_id, limit):
        return self.open_bounties[:limit]


class FakeBot:
    def __init__(self, db, channel):
        self.db, self._channel = db, channel

    def get_channel(self, channel_id):
        return self._channel if channel_id == BOARD_CHANNEL else None


def make_cog(open_bounties):
    channel = FakeChannel()
    cog = Bounties.__new__(Bounties)          # skip __init__: it starts the background loops
    cog.bot = FakeBot(FakeDB(open_bounties), channel)
    return cog, channel


class BountyBoardTests(unittest.IsolatedAsyncioTestCase):
    async def test_announcement_comes_after_the_wipe_so_it_survives(self):
        cog, channel = make_cog([])
        await cog._publish(1, "new bounty")
        kinds = [e if isinstance(e, str) else e[0] for e in channel.events]
        self.assertEqual(kinds, ["purge", "board", "text"])
        self.assertEqual(channel.events[-1], ("text", "new bounty"))

    async def test_board_lists_member_bounties_under_the_server_board(self):
        cog, channel = make_cog([(7, 111, 222, 500, None), (8, 111, 333, 900, "duel")])
        await cog.refresh_board(1)
        (_, embeds), = [e for e in channel.events if isinstance(e, tuple)]
        self.assertEqual(len(embeds), 2)
        members = embeds[1].description
        self.assertIn("#7", members)
        self.assertIn("<@222>", members)
        self.assertIn("any game", members)
        self.assertIn("duel", members)

    async def test_board_with_no_member_bounties_says_so(self):
        cog, channel = make_cog([])
        await cog.refresh_board(1)
        (_, embeds), = [e for e in channel.events if isinstance(e, tuple)]
        self.assertIn("No open bounties", embeds[1].description)

    async def test_no_board_channel_posts_nothing(self):
        cog, channel = make_cog([])
        cog.bot.db.log_channel = lambda g, kind: None
        await cog._publish(1, "ignored")
        self.assertEqual(channel.events, [])


if __name__ == "__main__":
    unittest.main()
