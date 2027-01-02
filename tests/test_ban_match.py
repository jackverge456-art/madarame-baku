"""The BAN match from picking teams to the Protoporos nightmare, against a real temporary database."""
import asyncio
import os
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import activegames
import banlog
import banmatch as BM
import banviews
import db as D
from cogs import banmatch as cog_module
from config import SHOP_ITEMS

G = 1
ITEM = next(iter(SHOP_ITEMS))
HOST, REF = 900, 901


def person(uid, admin=False):
    return SimpleNamespace(id=uid, display_name=f"P{uid}", mention=f"<@{uid}>", bot=False, roles=[],
                           guild_permissions=SimpleNamespace(administrator=admin), display_avatar=SimpleNamespace(url="x"),
                           add_roles=mock.AsyncMock(), remove_roles=mock.AsyncMock())


def make_message():
    return mock.MagicMock(edit=mock.AsyncMock(), id=5, jump_url="https://discord.com/x")


class Interaction:
    def __init__(self, user, guild):
        self.user, self.guild, self.response = user, guild, mock.AsyncMock()
        self.edit_original_response = mock.AsyncMock()
        self.followup = mock.AsyncMock()


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)     # debug mode makes opening the database take seconds
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = D.Database(os.path.join(self.tmp.name, "bot.db"))
        await self.db.connect()
        # 1 is the richest. 1-4 pick teams when TEAM_SIZE is 2, and 5-7 become Outlaws
        self.people = {uid: person(uid) for uid in range(1, 8)}
        self.people[HOST], self.people[REF] = person(HOST, admin=True), person(REF)
        for uid in range(1, 8):
            await self.db.adjust(G, uid, 100_000 - uid * 1_000, "bank")
        self.own = {uid: await self.db.accounts(G, uid) for uid in self.people}
        self.channel = mock.MagicMock(id=77, mention="<#77>")
        self.posts = []

        async def send(content=None, *, embed=None, **kwargs):
            self.posts.append(embed.description if embed is not None else content)
            return make_message()

        self.channel.send = send
        self.channel.get_partial_message.return_value = make_message()
        self.guild = mock.MagicMock(id=G)
        self.guild.get_member.side_effect = self.people.get
        self.guild.get_channel.side_effect = lambda cid: self.channel if cid == 77 else None
        self.guild.get_role.return_value = None
        self.bot = mock.MagicMock(db=self.db, guilds=[self.guild], solo_ids=set(), audit=mock.AsyncMock())
        self.bot.walk_commands.return_value = []
        for store in (BM.BUSY, BM.PAID_AT, BM.LOCKS, activegames.ACTIVE):
            store.clear()
        for patcher in (mock.patch("banmatch.TEAM_SIZE", 2), mock.patch("banmatch.SETTLE_SECONDS", 0),
                        mock.patch.dict("lobby._denied_at", clear=True),
                        mock.patch("banviews.random.shuffle", lambda order: None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        await self.db.conn.close()
        self.tmp.cleanup()

    async def open(self, **options):
        """Sign-ups are over: everyone who can play signed up, and the richest are about to pick."""
        defaults = dict(days=7, item=ITEM, channel_id=77, prize=0, team_start=10_000, min_bet=100, daily_matches=1)
        self.assertIsNone(await BM.start(self.bot, self.guild, HOST, **{**defaults, **options}))
        referees = [uid for uid, m in (await self.members()).items() if m["ref"]]
        for uid in reversed([uid for uid in self.people if uid not in referees]):
            await BM.sign_up(self.db, G, uid, True)
        self.assertIsNone(await BM.close_signups(self.bot, self.guild))

    async def begin(self, **extra):
        """1 and 3 on Tipa (1 leads), 2 and 4 on Azura (2 leads), 5 6 7 Outlaws."""
        await self.db.ban_member_set(G, REF, team=BM.REFEREE)
        options = dict(days=7, item=ITEM, channel_id=77, prize=4_000, team_start=10_000, min_bet=100, daily_matches=1)
        await self.open(**{**options, **extra})
        for uid, team in ((1, "A"), (2, "B"), (3, "A"), (4, "B")):
            self.assertIsNone(await BM.pick(self.bot, self.guild, uid, team))

    async def money(self, uid):
        return sum(await self.db.accounts(G, uid))

    async def members(self):
        return await self.db.ban_members(G)

    async def set_money(self, **amounts):
        for name, amount in amounts.items():
            await self.db.conn.execute("UPDATE users SET balance=?, bank=0 WHERE user_id=?", (amount, int(name[1:])))
        await self.db.conn.commit()

    async def go_to_day(self, day):
        st = await self.db.ban_get(G)
        shift = time.time() - (day - 1) * BM.DAY - 60 - st["start"]
        await self.db.ban_set(G, start=st["start"] + shift, end=st["end"] + shift)

    def ctx(self, uid, name="work", channel=5):
        command = SimpleNamespace(qualified_name=name)
        return SimpleNamespace(guild=self.guild, author=self.people[uid], command=command,
                               channel=SimpleNamespace(id=channel), bot=self.bot)

    async def press(self, button, uid):
        inter = Interaction(self.people[uid], self.guild)
        await button.callback(inter)
        return inter

    async def table(self, players, bet=1_000, life=False, bullets=None):
        """A table where everyone pressed Ready and the referee started the game."""
        ps = [self.people[p] for p in players]
        table = banviews.Table(self.bot, self.guild, ps[0], bet, bullets, ps, life)
        self.assertIsNone(await table.work_out())
        for p in players:
            await self.press(table.agree, p)
        await self.press(table.begin, REF)
        table.release()
        return table


class TeamTests(Base):
    async def test_the_richest_pick_in_order_and_the_rest_are_outlaws(self):
        await self.db.ban_member_set(G, REF, team=BM.REFEREE)
        await self.open()
        self.assertIn("not your turn", await BM.pick(self.bot, self.guild, 2, "A"))
        self.assertIn("not one of", await BM.pick(self.bot, self.guild, 5, "A"))
        self.assertIsNone(await BM.pick(self.bot, self.guild, 1, "B"))
        self.assertIsNone(await BM.pick(self.bot, self.guild, 2, "B"))
        self.assertIn("full", await BM.pick(self.bot, self.guild, 3, "B"))
        self.assertEqual(await self.db.accounts(G, 1), self.own[1])         # nothing is put aside while teams are picked
        await self.db.ban_set(G, deadline=0)
        await BM.check_guild(self.bot, self.guild)                          # 3 is too slow: the smaller team
        await BM.pick(self.bot, self.guild, 4, "A")
        teams = {uid: m["team"] for uid, m in (await self.members()).items()}
        self.assertEqual(teams, {1: "B", 2: "B", 3: "A", 4: "A", 5: "O", 6: "O", 7: "O", REF: "R"})     # not the host

    async def test_everyone_starts_from_the_match_money_and_gets_their_own_back(self):
        await self.begin()
        self.assertEqual([await self.money(u) for u in range(1, 8)], [5_000] * 4 + [0] * 3)
        self.assertEqual(await self.db.accounts(G, HOST), self.own[HOST])
        await self.db.adjust(G, 5, 700)
        self.assertTrue(await BM.stop(self.bot, self.guild))
        for uid in range(1, 8):
            self.assertEqual(await self.db.accounts(G, uid), self.own[uid])
        self.assertFalse(await BM.stop(self.bot, self.guild))               # a second stop can't restore twice
        self.assertIsNone(await BM.running(self.db, G))

    async def test_the_start_waits_for_open_games_so_their_stakes_stay_real_money(self):
        mines = object()
        activegames.track(G, 4, mines)
        with mock.patch("banmatch.SETTLE_SECONDS", 240):
            await self.begin()
            self.assertIsNone(await BM.running(self.db, G))
            for command in ("mines", "duel", "trade", "placebounty"):
                self.assertEqual(await BM.gate(self.bot, self.ctx(4, command)), BM.CLOSING)
            self.assertIsNone(await BM.gate(self.bot, self.ctx(4, "work")))
            self.assertIsNone(await BM.gate(self.bot, self.ctx(HOST, "mines")))
            self.assertEqual(await BM.join_reason(self.db, G, 5), BM.CLOSING)
            await self.db.ban_set(G, quiet=time.time() - 300)
            await BM.check_guild(self.bot, self.guild)          # still in a game
            self.assertIsNone(await BM.running(self.db, G))
            activegames.untrack(G, 4, mines)
            await BM.check_guild(self.bot, self.guild)          # just finished
            self.assertIsNone(await BM.running(self.db, G))
            await self.db.ban_set(G, quiet=time.time() - 300)
            await BM.check_guild(self.bot, self.guild)
        self.assertIsNotNone(await BM.running(self.db, G))

    async def test_one_endless_game_cant_hold_the_match_up_for_good(self):
        activegames.track(G, 4, object())
        with mock.patch("banmatch.SETTLE_SECONDS", 240):
            await self.begin()
            await self.db.ban_set(G, closing=time.time() - BM.SETTLE_LIMIT)
            await BM.check_guild(self.bot, self.guild)
        self.assertIsNotNone(await BM.running(self.db, G))

    async def test_the_item_has_to_be_won_during_the_match(self):
        await self.db.item_add(G, 1, ITEM)          # the richest owns it already, so someone else leads
        await self.db.item_add(G, 2, ITEM)
        await self.db.item_add(G, 4, ITEM)          # the whole of Azura owns it
        await self.begin()
        members = await self.members()
        self.assertEqual(BM.acting_leader(members, "A"), 3)
        self.assertEqual(BM.acting_leader(members, "B"), 2)
        await BM.check_guild(self.bot, self.guild)
        self.assertIsNotNone(await BM.running(self.db, G))

    async def test_the_names(self):
        self.assertEqual((BM.NAMES["A"], BM.NAMES["B"]), ("Team Tipa", "Team Azura"))

    async def test_a_leader_who_owns_the_item_already_is_refused(self):
        await self.begin()
        await self.db.item_add(G, 3, ITEM)
        self.assertIn("already owns", await BM.set_leader(self.bot, self.guild, 3, "leader"))

    async def test_a_database_from_an_older_build_still_works(self):
        path = os.path.join(self.tmp.name, "old.db")
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE ban_matches (guild_id INTEGER PRIMARY KEY, active INTEGER NOT NULL DEFAULT 0, start_ts REAL, "
                    "end_ts REAL, item TEXT, channel_id INTEGER, prize INTEGER NOT NULL DEFAULT 0, "
                    "team_start INTEGER NOT NULL DEFAULT 10000000, winner TEXT)")
        old.execute("INSERT INTO ban_matches (guild_id, winner) VALUES (1, 'A')")
        old.commit()
        old.close()
        database = D.Database(path)
        await database.connect()
        try:
            await database.ban_set(G, min_bet=5)
            st = await database.ban_get(G)
            self.assertEqual((st["min_bet"], st["winner"]), (5, "A"))
        finally:
            await database.conn.close()


    async def test_a_small_server_still_gets_two_teams(self):
        with mock.patch("banmatch.TEAM_SIZE", 7):
            await self.open()
            order = (await self.db.ban_get(G))["order"]
            self.assertEqual(len(order), 8)          # fewer than 14, so four each
            for uid in order[:4]:
                self.assertIsNone(await BM.pick(self.bot, self.guild, uid, "A"))
            self.assertIn("full", await BM.pick(self.bot, self.guild, order[4], "A"))
            for uid in order[4:]:
                self.assertIsNone(await BM.pick(self.bot, self.guild, uid, "B"))
            await BM.check_guild(self.bot, self.guild)
        self.assertIsNotNone(await BM.running(self.db, G))

    async def test_leaving_while_teams_are_picked(self):
        await self.open()
        await self.db.ban_set(G, deadline=0)
        await BM.member_left(self.bot, self.guild, 1)
        st = await self.db.ban_get(G)
        self.assertEqual(st["order"], [2, 3, 4])
        with mock.patch("banviews.refresh_draft", mock.AsyncMock()) as refresh:
            await BM.member_left(self.bot, self.guild, 7)       # only a future Outlaw, so nobody is pinged again
            refresh.assert_not_awaited()
        self.assertGreater(st["deadline"], time.time())         # the next one gets the full time
        await BM.pick(self.bot, self.guild, 2, "A")
        await BM.member_left(self.bot, self.guild, 2)           # the only one on Tipa
        await BM.pick(self.bot, self.guild, 3, "B")
        with mock.patch("banmatch.team_cap", return_value=2):
            await BM.pick(self.bot, self.guild, 4, "B")
        teams = {uid: m["team"] for uid, m in (await self.members()).items()}
        self.assertEqual((teams[3], teams[4]), ("B", "A"))

    async def test_too_few_pickers_left_calls_it_off(self):
        await self.open()
        await banviews.post_draft(self.bot, self.guild, self.channel)
        for uid in (1, 2, 3):
            self.posts.clear()
            await BM.member_left(self.bot, self.guild, uid)
        self.assertFalse((await self.db.ban_get(G))["active"])
        self.assertFalse(any("your turn" in (x or "") for x in self.posts))
        self.assertIsNone(self.channel.get_partial_message.return_value.edit.call_args.kwargs["view"])


class RuleTests(Base):
    async def test_what_players_can_and_cant_use(self):
        await self.begin()
        for command in ("blackjack", "sevens", "duel", "race", "gift", "trade", "market sell", "pet sell", "rob"):
            self.assertIsNotNone(await BM.gate(self.bot, self.ctx(1, command)), command)
            self.assertIsNone(await BM.gate(self.bot, self.ctx(HOST, command)), command)
        for command in ("work", "collect", "give", "buy", "market list", "russian roulette", "protoporpos"):
            self.assertIsNone(await BM.gate(self.bot, self.ctx(1, command)), command)
        self.assertIn("announcements", await BM.gate(self.bot, self.ctx(1, "russian roulette", channel=77)))
        self.assertIsNone(await BM.gate(self.bot, self.ctx(1, "russian roulette", channel=6)))
        self.assertIsNone(await BM.gate(self.bot, self.ctx(1, "protoporpos", channel=77)))      # only games are kept out
        cog, ref = cog_module.BanMatch(self.bot), self.ctx(REF, channel=77)
        ref.send = mock.AsyncMock()
        with mock.patch("banviews.play_referee_game", mock.AsyncMock()) as opened:
            await cog.ref_match.callback(cog, ref, self.people[1], self.people[2], "1000")
            self.assertIn("announcements", ref.send.call_args.args[0])
            opened.assert_not_awaited()
            ref.channel = SimpleNamespace(id=6)
            await cog.ref_match.callback(cog, ref, self.people[1], self.people[2], "1000")
            opened.assert_awaited_once()
        self.assertIsNotNone(await BM.join_reason(self.db, G, 1))
        self.assertIsNone(await BM.join_reason(self.db, G, HOST))

    async def test_an_outlaw_with_no_money_yet_is_alive(self):
        await self.begin()
        self.assertIsNone(await BM.gate(self.bot, self.ctx(5, "work")))
        self.assertFalse((await self.members())[5]["dead"])

    async def test_sending_money(self):
        await self.begin()
        for a, b in ((1, 2), (1, 5), (1, HOST), (HOST, 1), (5, 1)):
            self.assertIsNotNone((await BM.transfer_allowed(self.db, G, a, b))[0], (a, b))
        self.assertEqual(await BM.transfer_allowed(self.db, G, 1, 3), (None, True))
        self.assertEqual(await BM.transfer_allowed(self.db, G, 1, 3), (None, True))     # asking doesn't use it up
        await BM.transfer_done(self.db, G, 1)
        self.assertIn("once a day", (await BM.transfer_allowed(self.db, G, 1, 3))[0])
        await self.go_to_day(2)
        self.assertIsNone((await BM.transfer_allowed(self.db, G, 1, 3))[0])

    async def test_match_roulette_ignores_the_server_bet_limit(self):
        from discord.ext import commands
        from utils import BetConverter
        await self.begin()
        ctx = self.ctx(1, "russian roulette")
        self.assertEqual(await BetConverter().convert(ctx, "1500000"), 1_500_000)
        for uid, command in ((HOST, "russian roulette"), (1, "blackjack")):
            with self.assertRaises(commands.BadArgument):
                await BetConverter().convert(self.ctx(uid, command), "1500000")

    async def test_pets_cant_move_money_into_or_out_of_the_match(self):
        from cogs.exclusive import ExclusiveMarket
        from cogs.trading import TradeView
        await self.begin()
        shop = SimpleNamespace(bot=self.bot)
        self.assertIn("BAN match", await ExclusiveMarket.buy_listing(shop, self.guild, self.people[1], 1))
        for a, b in ((HOST, 1), (1, HOST)):
            trade = SimpleNamespace(g=G, db=self.db, offerer=self.people[a], target=self.people[b])
            self.assertIn("BAN match", await TradeView._execute(trade))

    async def test_money_cant_leave_the_match_through_a_game(self):
        await self.begin()
        await self.db.ban_set(G, pvp=True)
        for joining, host in ((HOST, 1), (1, HOST)):
            self.assertIn("outside", await BM.join_reason(self.db, G, joining, pvp=True, host=host))
        self.assertIn("other sides", await BM.join_reason(self.db, G, 3, pvp=True, host=1))
        self.assertIsNone(await BM.join_reason(self.db, G, 2, pvp=True, host=1))
        self.assertIsNone(await BM.join_reason(self.db, G, REF, pvp=True, host=HOST))
        self.assertIsNotNone(await BM.gate(self.bot, self.ctx(1, "pet sellspares")))

    async def test_a_duel_challenge_to_an_outsider_cant_be_accepted(self):
        from cogs.pvp import ChallengeView
        await self.begin()
        await self.db.ban_set(G, pvp=True)
        view = SimpleNamespace(db=self.db, guild_id=G, opponent=self.people[HOST], challenger=self.people[1], bet=100)
        inter = Interaction(self.people[HOST], self.guild)
        await ChallengeView.accept(view, inter, None)
        self.assertIn("outside", inter.response.send_message.call_args.args[0])
        self.assertEqual(await self.money(1), 5_000)

    async def test_invite_rewards_stay_out_of_the_match(self):
        await self.begin()
        self.assertEqual(await self.db.adjust_own_bank(G, 1, 500), 500)
        self.assertEqual(await self.money(1), 5_000)
        self.assertEqual(await self.db.adjust_own_bank(G, 1, -10**9), -(self.own[1][1] + 500))      # never below 0
        self.assertEqual(await self.db.adjust_own_bank(G, 1, 70), 70)
        self.assertEqual(await self.db.adjust_own_bank(G, HOST, 50), 50)
        self.assertEqual(await self.db.accounts(G, HOST), (self.own[HOST][0], 50))
        await BM.stop(self.bot, self.guild)
        self.assertEqual(await self.db.accounts(G, 1), (self.own[1][0], 70))

    async def test_match_players_pay_no_bank_tax(self):
        await self.db.adjust(G, HOST, 20_000_000, "bank")
        await self.begin()
        await self.db.adjust(G, 1, 50_000_000, "bank")
        await self.db.bank_tax_run(G, 0)                        # the first run only starts the clock
        self.assertEqual(await self.db.bank_tax_run(G, BM.DAY), 800_000)        # only the host's 4%
        self.assertEqual(await self.money(1), 50_005_000)
        await BM.stop(self.bot, self.guild)
        await self.db.adjust(G, 1, 50_000_000, "bank")
        self.assertGreater(await self.db.bank_tax_run(G, 2 * BM.DAY), 5_000_000)        # taxed again afterwards

    async def test_a_bounty_cant_become_match_money(self):
        import bounty_market
        await self.begin()
        with mock.patch.object(self.db, "bounty_claim", mock.AsyncMock(return_value=[(1, 900, HOST)])) as claim:
            self.assertEqual(await bounty_market.on_result(self.db, G, 1, 2, "duel"), 0)
            claim.assert_not_awaited()
            self.assertEqual(await bounty_market.on_result(self.db, G, HOST, 2, "duel"), 900)

    async def test_a_leader_who_leaves_the_server(self):
        from cogs.economy import Economy
        await self.begin()
        await self.db.adjust(G, 1, 2_000, "bank")
        gone = SimpleNamespace(id=1, bot=False, guild=self.guild)
        await Economy.on_member_remove(SimpleNamespace(bot=self.bot), gone)
        members = await self.members()
        self.assertEqual((members[1]["team"], BM.acting_leader(members, "A")), ("X", 3))
        self.assertEqual(await self.money(3), 7_000)            # the cash is lost, the bank goes to the new leader
        self.assertTrue(any("left the server" in (x or "") for x in self.posts))
        await BM.stop(self.bot, self.guild)
        self.assertEqual(await self.db.accounts(G, 1), (0, self.own[1][1]))

    async def test_robbing(self):
        await self.begin()
        self.assertIn("leader", await BM.toggle_robber(self.db, self.guild, 1, by_leader=3))
        self.assertIn("own side", await BM.toggle_robber(self.db, self.guild, 2, by_leader=1))
        await BM.toggle_robber(self.db, self.guild, 3, by_leader=1)
        self.assertIsNone(await BM.gate(self.bot, self.ctx(3, "rob")))
        self.assertIsNone(await BM.rob_reason(self.db, G, 3, 2))
        self.assertIn("own team", await BM.rob_reason(self.db, G, 3, 1))
        self.assertIn("outside", await BM.rob_reason(self.db, G, 3, HOST))
        table = await self.table([1, 2])
        self.assertIn("in a BAN match game", await BM.rob_reason(self.db, G, 3, 2))
        await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2)
        self.assertIn("minutes", await BM.rob_reason(self.db, G, 3, 2))
        BM.PAID_AT[(G, 2)] -= BM.ROB_SAFE_SECONDS
        self.assertIsNone(await BM.rob_reason(self.db, G, 3, 2))


class GameTests(Base):
    async def test_a_referee_game_pays_the_winner_once(self):
        await self.begin()
        table = await self.table([1, 2])
        self.assertEqual((await self.money(1), await self.money(2)), (4_000, 4_000))
        self.assertIn("takes", await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 1))
        self.assertIn("already", await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2))
        self.assertEqual((await self.money(1), await self.money(2)), (6_000, 4_000))
        self.assertEqual(BM.BUSY, set())
        self.assertEqual(await self.db.ban_daily_get(G, 0, "match_A", "1"), 1)

    async def test_nothing_starts_without_a_referee_and_everyones_agreement(self):
        await self.begin()
        ps = [self.people[1], self.people[2]]
        table = banviews.Table(self.bot, self.guild, ps[0], 1_000, None, ps)
        await table.work_out()
        await self.press(table.agree, 1)
        for uid in (1, 3, REF):         # a player, a teammate, and a referee while 2 hasn't agreed
            await self.press(table.begin, uid)
            self.assertIsNone(table.game_id)
        await self.press(table.agree, 2)
        await self.press(table.lives, 1)         # staking lives needs everyone's agreement again
        self.assertEqual(table.ready, set())
        await self.press(table.begin, REF)
        self.assertIsNone(table.game_id)
        self.assertEqual(await self.money(1), 5_000)
        table.stop()

    async def test_teammates_cant_play_each_other(self):
        await self.begin()
        ps = [self.people[1], self.people[3]]
        table = banviews.Table(self.bot, self.guild, ps[0], 1_000, None, ps)
        await table.work_out()
        for uid in (1, 3):
            await self.press(table.agree, uid)
        await self.press(table.begin, REF)
        self.assertIsNone(table.game_id)
        table.stop()

    async def test_an_outlaw_stakes_everything_and_dies_when_it_is_lost(self):
        await self.begin()
        await self.db.adjust(G, 5, 1_500)
        await self.db.adjust(G, 5, 500, "bank")
        table = await self.table([1, 5], bet=100)
        self.assertEqual(table.stakes, {1: 2_000, 5: 2_000})
        await self.db.adjust(G, 5, 300)             # earning during the game doesn't save them
        text = await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 1)
        self.assertIn("eliminated", text)
        self.assertTrue((await self.members())[5]["dead"])
        self.assertIsNotNone(await BM.gate(self.bot, self.ctx(5, "work")))

    async def test_joining_raises_the_stakes_and_needs_new_agreement(self):
        await self.begin()
        await self.db.adjust(G, 5, 3_000)
        table = banviews.Table(self.bot, self.guild, self.people[1], 500, 1)
        await table.work_out()
        await self.press(table.agree, 1)
        await self.press(table.join, 5)
        self.assertEqual((table.stakes, table.ready), ({1: 3_000, 5: 3_000}, set()))
        await self.press(table.leave, 5)
        self.assertEqual(table.stakes, {1: 500})
        table.stop()

    async def test_a_staked_life_eliminates_and_the_team_goes_on(self):
        await self.begin()
        table = await self.table([1, 2], life=True)
        text = await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2)
        members = await self.members()
        self.assertTrue(members[1]["dead"])
        self.assertEqual(BM.acting_leader(members, "A"), 3)
        self.assertIn("now leads", text)
        self.assertEqual((await self.money(1), await self.money(3)), (0, 7_200))    # the other 4,000 goes to the new leader, then 20% is lost
        self.assertIn("loses 20%", text)

    async def lose_the_leader(self):
        """Tipa has 1, 3, 8 and 9. Its leader, 1, is eliminated with 4,000 left, and 3 stands in."""
        await self.begin()
        for uid in (8, 9):
            self.people[uid] = person(uid)
            await self.db.ban_join(G, uid, "A")
        table = await self.table([1, 2], life=True)
        text = await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2)
        self.assertIn("vote for your new leader", text)
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 3)
        await BM.check_guild(self.bot, self.guild)
        self.assertIsNotNone(await BM.running(self.db, G))          # the team isn't eliminated
        return table

    async def test_only_a_leader_costs_the_team_money(self):
        await self.begin()
        table = await self.table([3, 2], life=True)
        self.assertNotIn("20%", await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2))
        self.assertEqual(await self.money(1), 9_000)            # 3's leftover 4,000, and no fine

    async def test_a_team_votes_for_its_new_leader(self):
        await self.lose_the_leader()
        self.assertIn("living players", await BM.vote(self.db, self.guild, 1, 3))
        self.assertIn("isn't voting", await BM.vote(self.db, self.guild, 2, 4))
        for choice in (1, 2):
            self.assertIn("own team", await BM.vote(self.db, self.guild, 3, choice))
        self.assertIn("1 of 3", await BM.vote(self.db, self.guild, 3, 3))
        await BM.vote(self.db, self.guild, 8, 8)
        self.assertIn("**P8** is the new leader", await BM.vote(self.db, self.guild, 9, 8))
        members = await self.members()
        self.assertEqual(BM.acting_leader(members, "A"), 8)
        self.assertEqual(members[3]["role"], "")
        self.assertEqual((await self.money(3), await self.money(8)), (4_000, 3_200))    # the old leader's money moves on, 20% less
        self.assertIn("isn't voting", await BM.vote(self.db, self.guild, 9, 3))

    async def test_the_vote_ends_by_itself(self):
        await self.lose_the_leader()
        await BM.vote(self.db, self.guild, 9, 9)
        with mock.patch("time.time", return_value=time.time() + BM.VOTE_SECONDS + 1):
            await BM.check_guild(self.bot, self.guild)
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 9)

    async def test_without_votes_the_stand_in_stays(self):
        await self.lose_the_leader()
        with mock.patch("time.time", return_value=time.time() + BM.VOTE_SECONDS + 1):
            await BM.check_guild(self.bot, self.guild)
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 3)
        self.assertEqual((await self.db.ban_get(G))["elections"], {})

    async def test_the_vote_stops_if_the_leader_comes_back_or_an_admin_decides(self):
        table = await self.lose_the_leader()
        self.assertEqual(await self.money(3), 7_200)
        self.assertIn("is returned", await banviews.call_off(self.bot, self.guild, table.game_id))
        self.assertEqual(await self.money(3), 9_000)            # the fine is undone too
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 1)
        self.assertEqual((await self.db.ban_get(G))["elections"], {})
        await BM.disqualify(self.bot, self.guild, 1)
        self.assertIn("A", (await self.db.ban_get(G))["elections"])
        await BM.set_leader(self.bot, self.guild, 9, "leader")
        self.assertEqual((await self.db.ban_get(G))["elections"], {})
        leaders = [uid for uid, m in (await self.members()).items() if m["team"] == "A" and m["role"] == "leader"]
        self.assertEqual(leaders, [9])

    async def test_losing_without_staking_a_life_eliminates_nobody(self):
        await self.begin()
        table = await self.table([1, 2], bet=5_000)
        await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2)
        self.assertFalse((await self.members())[1]["dead"])

    async def test_russian_roulette_pays_the_whole_pot(self):
        await self.begin()
        table = await self.table([1, 2], life=True, bullets=1)
        view = banviews.roulette_view(self.bot, table)
        view.loaded, view.message, view.schedule_idle = {1}, make_message(), lambda: None
        await view.take_pull(self.people[1])
        self.assertTrue(view.done)
        self.assertTrue((await self.members())[1]["dead"])
        self.assertEqual(await self.money(2), 6_000)
        self.assertEqual(BM.BUSY, set())

    async def test_a_whole_roulette_game_from_the_command(self):
        await self.begin()
        ctx = self.ctx(1, "russian roulette")
        ctx.channel, ctx.send = self.channel, mock.AsyncMock()
        opened = []
        original = banviews.Table.run

        async def run(table, channel):
            opened.append(table)
            return await original(table, channel)

        st, member = await self.db.ban_get(G), (await self.members())[1]
        with mock.patch.object(banviews.Table, "run", run), \
                mock.patch("cogs.games.SharedRouletteView.schedule_idle", lambda self: None):
            task = asyncio.create_task(banviews.play_roulette(ctx, st, member, 1_000, "1"))
            while not opened or opened[0].message is None:
                await asyncio.sleep(0.01)
            table = opened[0]
            await self.press(table.join, 2)
            for uid in (1, 2):
                await self.press(table.agree, uid)
            await self.press(table.begin, REF)
            await asyncio.wait_for(task, 5)
        self.assertEqual((await self.money(1), await self.money(2)), (4_000, 4_000))
        self.assertEqual(activegames.ACTIVE, {})

    async def test_roulette_opens_a_match_table_only_for_match_players(self):
        await self.begin()
        normal = mock.AsyncMock()

        async def command(self, ctx, bet, bullets="1"):
            await normal()

        wrapped = banviews.takeover(command)
        with mock.patch("banviews.play_roulette", mock.AsyncMock()) as match_table:
            for uid in (HOST, REF, 1):
                ctx = self.ctx(uid, "russian roulette")
                ctx.message = SimpleNamespace(id=1)
                await wrapped(None, ctx, 500, "2")
        self.assertEqual((normal.await_count, match_table.await_count), (2, 1))
        self.assertEqual(match_table.await_args.args[3:], (500, "2"))

    async def test_a_restart_returns_roulette_stakes_and_keeps_referee_games(self):
        await self.begin()
        await self.table([1, 2], bullets=1)
        other = await self.table([3, 4])
        BM.BUSY.clear()
        await BM.recover(self.bot, self.guild)
        self.assertEqual([await self.money(u) for u in (1, 2, 3, 4)], [5_000, 5_000, 4_000, 4_000])
        self.assertEqual(BM.BUSY, {(G, 3), (G, 4)})
        await banviews.finish_referee_game(self.bot, self.guild, other.game_id, 3)
        self.assertEqual(await self.money(3), 6_000)

    async def test_cheating_is_undone(self):
        await self.begin()
        table = await self.table([1, 2], life=True)
        await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 2)
        self.assertIn("nullified", await banviews.call_off(self.bot, self.guild, table.game_id))
        self.assertEqual(await self.money(2), 5_000)
        self.assertEqual(await self.money(1), 1_000)        # the stake; the rest was passed on when they were eliminated
        members = await self.members()
        self.assertFalse(members[1]["dead"])
        self.assertEqual([uid for uid, m in members.items() if m["role"] == "leader"], [1, 2])      # 3 steps down again
        self.assertIn("no finished", await banviews.call_off(self.bot, self.guild, table.game_id))

    async def test_undoing_an_old_game_doesnt_free_players_in_a_new_one(self):
        await self.begin()
        old = await self.table([1, 2])
        await banviews.finish_referee_game(self.bot, self.guild, old.game_id, 1)
        await self.table([1, 4])
        await banviews.call_off(self.bot, self.guild, old.game_id)
        self.assertEqual(BM.BUSY, {(G, 1), (G, 4)})

    async def test_a_game_cant_be_opened_by_someone_short_of_money(self):
        await self.begin()
        self.assertIsNone(await self.db.ban_game_open(G, "referee", {1: 1_000, 2: 9_000}, False))
        self.assertEqual(await self.money(1), 5_000)


class OwnMatchTests(Base):
    """Matches two players run without a referee."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.begin()
        self.log = mock.MagicMock(id=88)
        self.log.sent = []

        async def send(content=None, **kwargs):
            self.log.sent.append((content, kwargs))
            return make_message()

        self.log.send = send
        self.room = mock.MagicMock(id=5)
        self.room.sent = []

        async def say(content=None, **kwargs):
            self.room.sent.append(content)
            return make_message()

        self.room.send = say
        self.log.get_partial_message.return_value = make_message()
        self.guild.get_channel.side_effect = {77: self.channel, 88: self.log, 5: self.room}.get
        await self.db.ban_set(G, ref_log=88)

    async def match(self, one=1, two=2, bet=1_000):
        """Opens a match, both press Ready and one of them starts it. Returns the game's number."""
        ctx = self.ctx(one, "protoporpos match")
        ctx.channel = mock.MagicMock(id=5, send=mock.AsyncMock(return_value=make_message()))
        opened = []
        original = banviews.Table.run

        async def run(table, channel, **kwargs):
            opened.append(table)
            return await original(table, channel, **kwargs)

        with mock.patch.object(banviews.Table, "run", run):
            task = asyncio.create_task(banlog.open_match(ctx, self.people[two], bet))
            while not task.done() and (not opened or opened[0].message is None):
                await asyncio.sleep(0.01)
            if task.done():
                return task.result()
            table = opened[0]
            self.assertNotIn(table.lives, table.children)
            await self.press(table.begin, one)
            self.assertIsNone(table.game_id)            # not before both agree
            for uid in (one, two):
                await self.press(table.agree, uid)
            await self.press(table.begin, next(uid for uid in (3, 1) if uid not in (one, two)))
            self.assertIsNone(table.game_id)            # someone who isn't at the table
            await self.press(table.begin, two)
            self.assertIsNone(await asyncio.wait_for(task, 5))
        return table.game_id

    async def say(self, game, uid, winner):
        return await banlog.report(self.bot, self.guild, game, uid, winner)

    async def later(self, seconds):
        with mock.patch("time.time", return_value=time.time() + seconds):
            await banlog.tick(self.bot, self.guild)

    async def status(self, game):
        return (await self.db.ban_game(G, game))["status"]

    async def test_it_pays_ten_minutes_after_the_loser_confirms(self):
        game = await self.match()
        self.assertEqual(await self.money(1), 4_000)
        self.assertIn("Only the two players", await self.say(game, 3, 1))
        self.assertIn("has to confirm", await self.say(game, 1, 1))
        await self.later(60)
        self.assertEqual(await self.status(game), "open")       # a player can't pay themselves
        self.assertIn("pays out in 10", await self.say(game, 2, 1))
        self.assertIn("already confirmed", await self.say(game, 2, 2))
        await self.later(300)
        self.assertEqual(await self.status(game), "open")
        await self.later(601)
        self.assertEqual((await self.money(1), await self.money(2)), (6_000, 4_000))
        self.assertEqual(BM.BUSY, set())
        self.assertEqual(await self.db.ban_daily_get(G, 0, "match_A", "1"), 1)
        self.assertEqual(len(self.log.sent), 1)                 # one card, kept up to date, and no ping

    async def test_a_disagreement_waits_for_a_referee(self):
        game = await self.match()
        await self.say(game, 1, 1)
        self.assertIn("don't agree", await self.say(game, 2, 2))
        self.assertIn(f"<@{REF}>", self.log.sent[-1][0])
        await self.later(3_000)
        self.assertEqual(await self.status(game), "open")
        _embed, view = await banlog.card(self.bot, self.guild, await self.db.ban_game(G, game))
        for uid in (3, REF):                                    # a player, then the referee
            inter = Interaction(self.people[uid], self.guild)
            inter.client = self.bot
            await view.children[1].callback(inter)
            self.assertEqual(await self.status(game), "open" if uid == 3 else "settled")
        self.assertIn("A referee decided: 🏆 **P2** won", self.room.sent[-1])
        self.assertEqual(await self.money(2), 6_000)

    async def test_silence(self):
        game = await self.match()
        await self.say(game, 1, 1)
        await self.later(601)
        self.assertEqual(await self.status(game), "open")
        self.assertIn("needs a referee", self.log.sent[-1][0])
        await banviews.call_off(self.bot, self.guild, game)
        game = await self.match(3, 4)
        await self.later(3_601)
        self.assertEqual(await self.status(game), "void")       # nobody said anything, so the stakes go back
        self.assertEqual(await self.money(3), 5_000)

    async def test_results_that_look_fixed_wait_for_a_referee(self):
        game = await self.match(bet=3_000)                      # 60% of what they have
        self.assertIn("referee has to approve", await self.say(game, 2, 1))
        await self.later(3_000)
        self.assertEqual(await self.status(game), "open")
        await banviews.finish_referee_game(self.bot, self.guild, game, 1)
        game = await self.match(bet=100)
        self.assertIn("referee has to approve", await self.say(game, 2, 1))     # the same winner again
        await banviews.finish_referee_game(self.bot, self.guild, game, 1)
        game = await self.match(bet=100)
        self.assertIn("pays out in 10", await self.say(game, 1, 2))             # the other way round is fine
        await self.later(601)
        self.assertIn("already run 3", await self.match(bet=100))

    async def test_an_outlaw_cant_hand_everything_over(self):
        await self.db.adjust(G, 5, 2_000)
        game = await self.match(5, 1, 0)
        await self.db.adjust(G, 5, 50_000)          # earned meanwhile, so the stake alone looks small
        self.assertEqual((await self.db.ban_game(G, game))["stakes"], {5: 2_000, 1: 2_000})
        self.assertIn("referee has to approve", await self.say(game, 5, 1))

    async def test_nobody_is_stuck_when_no_referee_comes(self):
        game = await self.match()
        await self.say(game, 1, 1)
        self.assertIn("<@2>", self.room.sent[-1])                   # the other player is told to answer
        await self.say(game, 2, 2)
        self.assertEqual({uid for _g, uid in BM.BUSY}, {1, 2})
        await self.later(3_601)
        self.assertEqual(await self.status(game), "void")
        self.assertEqual((await self.money(1), await self.money(2), BM.BUSY), (5_000, 5_000, set()))
        self.assertIn("No referee decided it in time", self.room.sent[-1])

    async def test_a_dispute_without_a_log_channel(self):
        await self.db.ban_set(G, ref_log=None)
        game = await self.match()
        await self.say(game, 1, 1)
        await self.say(game, 2, 2)
        self.assertIn(f"<@{REF}>", self.room.sent[-1])
        self.assertIn("needs a referee", self.room.sent[-1])

    async def test_only_referees_who_can_decide_are_pinged(self):
        game = await self.match()
        await self.db.ban_member_set(G, 3, ref=1)                   # plays for Tipa, which is in this game
        await self.say(game, 1, 1)
        await self.say(game, 2, 2)
        ping = self.log.sent[-1][0]
        self.assertNotIn("<@3>", ping)
        self.assertIn(f"<@{REF}>", ping)
        self.assertIn(f"<@{HOST}>", ping)

    async def test_money_cant_be_handed_over_in_pieces(self):
        game = await self.match(1, 2, 1_500)                        # 30%
        self.assertIn("pays out in 10", await self.say(game, 2, 1))
        await self.later(601)
        game = await self.match(3, 2, 1_500)                        # to someone else, 60% together
        self.assertIn("referee has to approve", await self.say(game, 2, 3))

    async def test_a_restart_keeps_player_matches(self):
        game = await self.match()
        BM.BUSY.clear()
        await BM.recover(self.bot, self.guild)
        self.assertEqual(await self.status(game), "open")
        self.assertEqual({uid for _g, uid in BM.BUSY}, {1, 2})

    async def test_who_can_open_one(self):
        self.assertIn("other sides", await self.match(1, 3))
        self.assertIn("living players", await self.match(1, HOST))
        self.assertIn("smallest stake", await self.match(1, 2, 5))

    async def test_referees_see_every_game(self):
        game = await self.match()
        table = await self.table([3, 4], bullets=1)
        await banlog.update(self.bot, self.guild, table.game_id, url="https://discord.com/y")
        text = await banlog.recent(self.bot, self.guild)
        self.assertIn(f"#{game}** Player match: P1 vs P2", text)
        self.assertIn("Russian roulette: P3 vs P4", text)
        self.assertIn("https://discord.com/y", text)
        embed, view = await banlog.card(self.bot, self.guild, await self.db.ban_game(G, table.game_id))
        self.assertEqual([b.item.label for b in view.children], ["Call it off"])        # nobody but the bot decides roulette
        self.assertIn("no game to decide", await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 3))

    async def test_the_buttons_survive_a_restart(self):
        item = banlog.GameButton("report", 12, 34, "P34 won")
        match = banlog.GameButton.__discord_ui_compiled_template__.fullmatch(item.item.custom_id)
        again = await banlog.GameButton.from_custom_id(None, item.item, match)
        self.assertEqual((again.act, again.game_id, again.uid), ("report", 12, 34))

    async def test_a_game_works_without_a_log_channel(self):
        await self.db.ban_set(G, ref_log=None)
        game = await self.match()
        await self.say(game, 2, 1)
        await self.later(601)
        self.assertEqual(await self.status(game), "settled")


class EndingTests(Base):
    async def test_the_match_doesnt_end_while_a_stake_is_out(self):
        await self.begin()
        await self.db.item_add(G, 2, ITEM)
        duel = object()
        activegames.track(G, 1, duel)
        self.assertIsNone(await self.winner())
        activegames.untrack(G, 1, duel)
        activegames.track(G, 1, SimpleNamespace(no_stake=True))     # a wild pet fight
        self.assertEqual(await self.winner(), "B")

    async def winner(self):
        await BM.check_guild(self.bot, self.guild)
        st = await self.db.ban_get(G)
        return None if st["active"] else st["winner"]

    async def test_the_leader_buying_the_item_wins_and_the_team_shares_the_prize(self):
        await self.begin()
        await self.db.item_add(G, 4, ITEM)              # not the leader
        self.assertIsNone(await self.winner())
        await self.db.item_add(G, 2, ITEM)
        self.assertEqual(await self.winner(), "B")
        for uid in (2, 4):
            self.assertEqual(await self.money(uid), sum(self.own[uid]) + 2_000)
        self.assertEqual(await self.money(1), sum(self.own[1]))

    async def test_a_leader_who_buys_the_kaiser_role_wins(self):
        kaiser = SimpleNamespace(id=555, name="Kaiser")
        self.people[1].roles.append(kaiser)                 # had it before the match, so it doesn't count
        await self.begin(item="role:555", item_label="👑 Kaiser")
        await BM.set_leader(self.bot, self.guild, 1, "leader")
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 3)
        self.assertIsNone(await self.winner())
        self.people[4].roles.append(kaiser)                 # not the leader
        self.assertIsNone(await self.winner())
        self.people[2].roles.append(kaiser)
        self.assertEqual(await self.winner(), "B")
        self.assertIn("got 👑 Kaiser", self.posts[-1])

    async def test_kaiser_has_a_shop_page_of_its_own(self):
        from cogs.shop import Shop, StoreView
        roles = {1: SimpleNamespace(id=1, name="rob immunity"), 2: SimpleNamespace(id=2, name="Kaiser")}
        self.guild.get_role.side_effect = roles.get
        shop = Shop(self.bot)

        async def page(tab, **prices):
            with mock.patch.object(self.db, "shop_items", mock.AsyncMock(return_value=list(prices.items()) and
                                                                         [(int(k[1:]), v) for k, v in prices.items()])):
                view = StoreView(shop, self.guild, await shop.entries(self.guild), balance=5)
            view.tab = tab
            view.build()
            return str(view.to_components())

        own = await page("protoporpos", r1=50, r2=70)
        self.assertIn("👑 **Kaiser**\\n-# Win Protoporpos", own)
        self.assertNotIn("rob immunity", own)
        self.assertNotIn("Kaiser", await page("other", r1=50, r2=70))
        self.assertNotIn("Protoporpos", await page("other", r1=50))

    async def test_the_most_leader_money_wins_at_the_deadline(self):
        await self.begin()
        await self.set_money(u1=1_000, u3=99_000, u2=2_000)
        await self.go_to_day(8)
        self.assertEqual(await self.winner(), "B")

    async def test_a_stake_in_an_open_game_still_counts_for_the_leader(self):
        await self.begin()
        await self.set_money(u1=6_000)
        await self.table([1, 4], bet=4_000)
        await self.go_to_day(8)
        self.assertEqual(await self.winner(), "A")
        self.assertEqual(BM.BUSY, set())

    async def test_the_outlaws_cant_win(self):
        await self.begin()
        await BM.set_leader(self.bot, self.guild, 5, "leader")
        await self.db.item_add(G, 5, ITEM)
        await self.set_money(u5=900_000, u1=6_000)
        self.assertIsNone(await self.winner())              # has the item
        await self.go_to_day(8)
        self.assertEqual(await self.winner(), "A")          # has by far the most money

    async def test_nobody_wins_when_both_teams_are_gone(self):
        await self.begin()
        for uid in (1, 2, 3, 4):
            await self.db.ban_member_set(G, uid, dead=1)
        self.assertEqual(await self.winner(), "draw")

    async def test_a_tie_is_a_draw(self):
        await self.begin()
        await self.go_to_day(8)
        self.assertEqual(await self.winner(), "draw")
        self.assertEqual(await self.db.accounts(G, 1), self.own[1])

    async def test_an_eliminated_team_loses(self):
        await self.begin()
        for uid in (1, 3):
            await self.db.ban_member_set(G, uid, dead=1)
        self.assertEqual(await self.winner(), "B")

    async def test_the_outlaws_vote_on_day_two(self):
        await self.begin()
        self.assertIn("second day", await BM.vote(self.db, self.guild, 5, 6))
        await self.go_to_day(2)
        await BM.check_guild(self.bot, self.guild)
        self.assertTrue(any("choose your leaders" in (x or "") for x in self.posts))
        self.assertTrue(any("Team Tipa played 0 of 1" in (x or "") for x in self.posts))
        self.assertIn("isn't voting", await BM.vote(self.db, self.guild, 1, 6))
        for voter, choice in ((5, 6), (6, 6), (7, 5)):
            self.assertIn("You voted", await BM.vote(self.db, self.guild, voter, choice))
        await self.go_to_day(3)
        await BM.check_guild(self.bot, self.guild)
        members = await self.members()
        self.assertEqual((members[6]["role"], members[5]["role"]), ("leader", "coleader"))

    async def test_the_outlaw_leader_plays_every_two_days(self):
        await self.begin()
        await BM.set_leader(self.bot, self.guild, 5, "leader")

        async def report(day):
            self.posts.clear()
            await self.go_to_day(day)
            await BM.check_guild(self.bot, self.guild)
            return any("every 2 days" in (x or "") for x in self.posts)

        await self.db.ban_daily_add(G, 5, "gamble", "3")
        self.assertFalse(await report(4))           # day 3 is over, and they have until the end of day 4
        self.assertFalse(await report(5))           # played on day 3
        self.assertFalse(await report(6))
        self.assertTrue(await report(7))            # nothing on days 5 and 6
        self.assertTrue(any("Team Tipa played 0 of 1" in (x or "") for x in self.posts))

    async def test_a_disqualified_player_gets_nothing_from_the_prize(self):
        await self.begin()
        self.assertIn("now leads", await BM.disqualify(self.bot, self.guild, 2))
        await self.db.item_add(G, 4, ITEM)
        self.assertEqual(await self.winner(), "B")
        self.assertEqual(await self.money(2), sum(self.own[2]))
        self.assertEqual(await self.money(4), sum(self.own[4]) + 4_000)


class NightmareTests(Base):
    async def nightmare(self, second=8_000):
        await self.begin()
        await self.set_money(u1=10_000, u2=second)
        await self.db.ban_member_set(G, 5, role="leader")
        await self.db.ban_member_set(G, 6, role="coleader")
        await self.db.ban_set(G, elected=True)
        await BM.check_guild(self.bot, self.guild)
        self.assertNotIn("proto", await self.db.ban_get(G))         # the Outlaws' leaders are alive
        for uid in (5, 6):
            await self.db.ban_member_set(G, uid, dead=1)
        await BM.check_guild(self.bot, self.guild)
        return (await self.db.ban_get(G)).get("proto")

    async def test_it_needs_the_second_team_within_reach(self):
        self.assertIsNone(await self.nightmare(second=7_999))
        self.assertTrue(any("defeated" in (x or "") for x in self.posts))

    async def test_best_of_three(self):
        proto = await self.nightmare()
        self.assertEqual(proto["first"], "A")
        self.bot.walk_commands.return_value = [SimpleNamespace(qualified_name="nim", cog=SimpleNamespace(qualified_name="PvP"))]
        self.assertIsNone(await BM.gate(self.bot, self.ctx(1, "nim")))          # the bot's duels are open for it
        self.assertIsNone(await BM.join_reason(self.db, G, 2, pvp=True))
        self.assertIsNotNone(await BM.gate(self.bot, self.ctx(1, "blackjack")))
        self.assertIn("Only the leader of Team Tipa", await BM.nightmare_games(self.db, self.guild, 2, ["a", "b", "c"]))
        self.assertIn("exactly 3", await BM.nightmare_games(self.db, self.guild, 1, ["a", "b"]))
        await BM.nightmare_games(self.db, self.guild, 1, ["duel", "nim", "poker"])
        self.assertIn("aren't picked", await BM.nightmare_result(self.bot, self.guild, 1))
        self.assertIn("own team", await BM.nightmare_players(self.db, self.guild, 1, [1, 2, 3]))
        await BM.nightmare_players(self.db, self.guild, 1, [1, 3, 1])
        self.assertIn("Game 2: nim", await BM.nightmare_players(self.db, self.guild, 2, [2, 4, 4]))
        await self.db.item_add(G, 1, ITEM)                  # from here only the best of three counts
        await BM.check_guild(self.bot, self.guild)
        self.assertIn("isn't in game 1", await BM.nightmare_result(self.bot, self.guild, 4))
        self.assertIn("Team Tipa", await BM.nightmare_result(self.bot, self.guild, 1))
        self.assertIn("can't change", await BM.nightmare_games(self.db, self.guild, 1, ["x", "y", "z"]))
        await self.table([1, 2])                            # match games still work
        await BM.disqualify(self.bot, self.guild, 2)        # one of Azura's players is out, so it picks again
        self.assertIn("aren't picked", await BM.nightmare_result(self.bot, self.guild, 4))
        self.assertIn("can't change", await BM.nightmare_players(self.db, self.guild, 1, [1, 3, 1]))
        self.assertIn("plays with", await BM.nightmare_players(self.db, self.guild, 4, [4, 4, 4]))
        await BM.nightmare_result(self.bot, self.guild, 4)
        self.assertIn("wins Protoporos", await BM.nightmare_result(self.bot, self.guild, 4))
        st = await self.db.ban_get(G)
        self.assertEqual((st["active"], st["winner"]), (0, "B"))


class SignupTests(Base):
    async def start(self):
        await self.db.ban_member_set(G, REF, team=BM.REFEREE)
        self.assertIsNone(await BM.start(self.bot, self.guild, HOST, 7, ITEM, 77, 0, 10_000, 100, 1))
        await banviews.post_signup(self.bot, self.guild, self.channel)
        return banviews.SignupView(self.bot)

    async def test_only_people_who_sign_up_play(self):
        view = await self.start()
        for uid in (HOST,):
            inter = await self.press(view.join, uid)
            self.assertIn("can't play", inter.response.send_message.call_args.args[0])
        for uid in (7, 5, 4, 2, 1, 6):
            await self.press(view.join, uid)
        await self.press(view.leave, 2)
        inter = await self.press(view.join, 4)
        self.assertIn("already signed up", inter.response.send_message.call_args.args[0])
        await BM.check_guild(self.bot, self.guild)              # nothing happens by itself during sign-ups
        self.assertIsNone(await BM.running(self.db, G))
        self.assertIsNone(await BM.gate(self.bot, self.ctx(1, "blackjack")))
        await BM.member_left(self.bot, self.guild, 6)
        await self.press(view.close, 1)                         # not an admin
        self.assertEqual((await self.db.ban_get(G))["phase"], "signup")
        await self.press(view.close, HOST)
        st = await self.db.ban_get(G)
        self.assertEqual((st["phase"], st["order"], st["rest"]), ("draft", [1, 4, 5, 7], []))
        for uid, team in ((1, "A"), (4, "B"), (5, "A"), (7, "B")):
            self.assertIsNone(await BM.pick(self.bot, self.guild, uid, team))
        self.assertIsNotNone(await BM.running(self.db, G))
        self.assertEqual(await self.db.accounts(G, 2), self.own[2])     # didn't sign up, so nothing changed for them
        self.assertIsNone(await BM.gate(self.bot, self.ctx(2, "blackjack")))

    async def test_admins_can_place_people_themselves(self):
        view = await self.start()
        cog, ctx = cog_module.BanMatch(self.bot), self.ctx(HOST)
        ctx.send = mock.AsyncMock()
        for uid, side in ((6, "tipa"), (1, "outlaws"), (5, "azura"), (5, "tipa")):
            await cog.add.callback(cog, ctx, self.people[uid], side)
        await cog.add.callback(cog, ctx, self.people[4], "tipa")
        self.assertIn("full", ctx.send.call_args.args[0])
        await cog.add.callback(cog, ctx, self.people[HOST], "tipa")
        self.assertIn("can't play", ctx.send.call_args.args[0])
        for uid in (2, 3, 4):
            await self.press(view.join, uid)
        await cog.remove.callback(cog, ctx, self.people[4])
        await cog.status(ctx)
        await cog.teams.callback(cog, ctx)
        st = await self.db.ban_get(G)
        self.assertEqual((st["order"], st["rest"]), ([5, 6, 2, 3], [1]))
        self.assertIn("full", await BM.pick(self.bot, self.guild, 2, "A"))
        await BM.pick(self.bot, self.guild, 2, "B")
        await BM.pick(self.bot, self.guild, 3, "B")
        teams = {uid: m["team"] for uid, m in (await self.members()).items()}
        self.assertEqual(teams, {5: "A", 6: "A", 2: "B", 3: "B", 1: "O", REF: "R"})
        self.assertIsNotNone(await BM.running(self.db, G))

    async def test_referees_can_play(self):
        view = await self.start()
        cog, ctx = cog_module.BanMatch(self.bot), self.ctx(HOST)
        ctx.send = mock.AsyncMock()
        await cog.referee.callback(cog, ctx, self.people[2])
        for uid in (REF, 1, 2, 3, 5):
            await self.press(view.join, uid)
        await cog.referee.callback(cog, ctx, self.people[3])            # made a referee after signing up
        await self.press(view.close, HOST)
        st = await self.db.ban_get(G)
        self.assertEqual((st["order"], st["rest"]), ([1, 2, 3, 5], [REF]))
        for uid, team in ((1, "A"), (2, "B"), (3, "A"), (5, "B")):
            self.assertIsNone(await BM.pick(self.bot, self.guild, uid, team))
        members = await self.members()
        self.assertEqual({uid: m["team"] for uid, m in members.items()}, {1: "A", 2: "B", 3: "A", 5: "B", REF: "O"})
        self.assertEqual({uid for uid, m in members.items() if m["ref"]}, {2, 3, REF})
        self.assertEqual(await self.money(2), 5_000)                    # plays with match money like anyone else

        async def open_table(bullets):
            ps = [self.people[1], self.people[2]]
            table = banviews.Table(self.bot, self.guild, ps[0], 1_000, bullets, ps)
            await table.work_out()
            for uid in (1, 2):
                await self.press(table.agree, uid)
            return table

        table = await open_table(None)
        for uid in (2, 3):                                              # at the table, and on a player's side
            await self.press(table.begin, uid)
            self.assertIsNone(table.game_id)
        await self.press(table.begin, REF)                              # an Outlaw is neutral here
        self.assertIsNotNone(table.game_id)
        table.release()
        buttons = banviews.RefereeView(self.bot, self.guild, table.game_id, table.players)
        await self.press(buttons.children[0], 3)
        ctx3 = self.ctx(3)
        ctx3.send = mock.AsyncMock()
        await cog.ref_result.callback(cog, ctx3, table.game_id, self.people[1])
        await cog.ref_void.callback(cog, ctx3, table.game_id)
        await cog.ref_dq.callback(cog, ctx3, self.people[5])
        self.assertEqual((await self.db.ban_game(G, table.game_id))["status"], "open")
        self.assertEqual((await self.members())[5]["team"], "B")
        await banviews.finish_referee_game(self.bot, self.guild, table.game_id, 1)
        table = await open_table(1)
        await self.press(table.begin, 1)                                # the bot decides roulette, so a player can start it
        self.assertIsNotNone(table.game_id)
        table.release()
        await BM.stop(self.bot, self.guild)
        await self.start()                                              # a new match: still referees, on no side yet
        self.assertEqual({uid: m["team"] for uid, m in (await self.members()).items()}, {2: "R", 3: "R", REF: "R"})
        await cog.referee.callback(cog, ctx, self.people[2])
        self.assertNotIn(2, await self.members())

    async def test_signups_close_after_a_day(self):
        view = await self.start()
        later = time.time() + 24 * 3600 + 5
        await BM.check_guild(self.bot, self.guild)
        self.assertEqual((await self.db.ban_get(G))["phase"], "signup")
        embed = await banviews.signup_embed(self.bot, self.guild)
        self.assertIn("Sign-ups close <t:", embed.description)
        self.assertIn("at least 1 game a day", embed.description)
        self.assertIn("1 every 2 days", embed.description)
        await self.press(view.join, 1)
        with mock.patch("time.time", return_value=later):
            await BM.check_guild(self.bot, self.guild)          # only one person, so they stay open
        st = await self.db.ban_get(G)
        self.assertEqual((st["phase"], st["signup_until"]), ("signup", later + 24 * 3600))
        self.assertIn("At least 2", self.posts[-1])
        await self.press(view.join, 2)
        with mock.patch("time.time", return_value=later + 24 * 3600):
            await BM.check_guild(self.bot, self.guild)
        st = await self.db.ban_get(G)
        self.assertEqual((st["phase"], st["order"]), ("draft", [1, 2]))

    async def test_joining_the_outlaws_during_the_match(self):
        await self.begin()
        for uid in (20, 21, 22):
            self.people[uid] = person(uid)
            await self.db.adjust(G, uid, 9_000)
        join = lambda uid: BM.join_outlaws(self.db, G, uid)     # noqa: E731
        self.assertIn("already playing", await join(1))
        self.assertIn("running this match", await join(HOST))
        await self.db.ban_member_set(G, 5, dead=1)
        self.assertIn("can't join again", await join(5))
        with mock.patch("banmatch.SETTLE_SECONDS", 240):
            inter = await self.press(banviews.OutlawView(self.bot).join, 20)
            self.assertIn("4 minutes", inter.response.send_message.call_args.args[0])
            self.assertEqual(await join(20), BM.JOINING)
            await join(21)
            await join(22)
            self.assertEqual(await BM.gate(self.bot, self.ctx(20, "race")), BM.JOINING)     # no bet with their own money now
            self.assertEqual(await BM.join_reason(self.db, G, 20), BM.JOINING)
            self.assertIsNone(await BM.gate(self.bot, self.ctx(20, "work")))
            activegames.track(G, 21, object())                  # still in a game from before
            self.people.pop(22)                                 # left the server
            with mock.patch("time.time", return_value=time.time() + 250):
                await BM.check_guild(self.bot, self.guild)
        members = await self.members()
        self.assertEqual(members[20]["team"], "O")
        self.assertNotIn(21, members)
        self.assertNotIn(22, members)
        self.assertEqual(list((await self.db.ban_get(G))["joining"]), ["21"])
        self.assertEqual(await self.money(20), 0)
        self.assertTrue(any("P20** joined The Outlaws" in (x or "") for x in self.posts))
        await BM.stop(self.bot, self.guild)
        self.assertEqual(await self.money(20), 10_000)         # with the 1,000 everyone starts with

    async def test_joining_the_outlaws_before_the_start_and_after_their_defeat(self):
        await self.open()
        self.people[20] = person(20)
        self.assertIn("already signed up", await BM.join_outlaws(self.db, G, 1))
        self.assertIn("You're in", await BM.join_outlaws(self.db, G, 20))
        for uid, team in ((1, "A"), (2, "B"), (3, "A"), (4, "B")):
            await BM.pick(self.bot, self.guild, uid, team)
        self.assertEqual((await self.members())[20]["team"], "O")
        await self.db.ban_set(G, outlaws_out=True)
        self.assertIn("defeated", await BM.join_outlaws(self.db, G, 99))

    async def test_open_signups_get_the_longer_time_once(self):
        view = await self.start()
        for uid in (1, 2):
            await self.press(view.join, uid)
        opened = time.time() - 2 * 3600
        old = await self.db.ban_get(G)
        # as build 198 saved it: 4 hours, and no length
        await self.db.ban_set(G, signup_until=opened + 4 * 3600, signup_length=4 * 3600)
        with mock.patch("banviews.refresh_signup", mock.AsyncMock()) as refreshed:
            for _ in range(3):
                await BM.check_guild(self.bot, self.guild)
            refreshed.assert_awaited_once()             # the post is edited, and the time isn't added again
        st = await self.db.ban_get(G)
        self.assertAlmostEqual(st["signup_until"], opened + 24 * 3600, delta=1)
        self.assertEqual((st["phase"], st["signed"], st["signup_message"]), ("signup", [1, 2], old["signup_message"]))

    async def test_it_needs_two_people(self):
        view = await self.start()
        await self.press(view.join, 1)
        self.assertIn("At least 2", await BM.close_signups(self.bot, self.guild))
        self.assertTrue(await BM.stop(self.bot, self.guild))
        inter = await self.press(view.join, 2)
        self.assertIn("closed", inter.response.send_message.call_args.args[0])


class CommandTests(Base):
    def command_ctx(self, uid):
        ctx = self.ctx(uid)
        ctx.channel = self.channel
        ctx.sent = []

        async def send(content=None, *, embed=None, **kwargs):
            ctx.sent.append(embed if embed is not None else content)
            return make_message()

        ctx.send = send
        return ctx

    async def test_the_guide_fits_and_its_menu_answers_every_topic(self):
        await self.begin()
        cog = cog_module.BanMatch(self.bot)
        await cog.guide.callback(cog, self.command_ctx(HOST), None)
        self.assertLessEqual(len(cog_module.guide_embed(",", await self.db.ban_get(G), G)), 6000)
        select = cog_module.GuideView(self.bot).children[0]
        for option in select.options:
            inter = Interaction(self.people[1], self.guild)
            with mock.patch.object(type(select), "values", [option.value]):
                await select.callback(inter)
            shown = inter.response.send_message.call_args.kwargs
            self.assertTrue(shown["ephemeral"])
            self.assertLessEqual(len(shown["embed"]), 4096)

    async def test_player_help_shows_no_staff_commands(self):
        cog = cog_module.BanMatch(self.bot)
        ctx = self.command_ctx(1)
        await cog.protoporpos.callback(cog, ctx)
        text = str(ctx.sent[0].to_dict())
        self.assertIn("protoporpos vote", text)
        self.assertNotIn("banmatch", text)
        self.assertNotIn("banref", text)
        self.assertTrue(all(len(f.value) <= 1024 for f in ctx.sent[0].fields))

    async def test_status_in_every_phase(self):
        cog = cog_module.BanMatch(self.bot)
        ctx = self.command_ctx(1)
        await cog.status(ctx)
        await self.open()
        await cog.status(ctx)
        await BM.stop(self.bot, self.guild)
        await self.begin()
        await cog.status(ctx)
        self.assertEqual([f.name for f in ctx.sent[-1].fields], ["Team Tipa", "Team Azura", "The Outlaws"])

    async def test_players_cant_use_referee_or_admin_commands(self):
        await self.begin()
        cog = cog_module.BanMatch(self.bot)
        ctx = self.command_ctx(1)
        await cog.ref_dq.callback(cog, ctx, self.people[2])
        await cog.stop.callback(cog, ctx)
        await cog.add.callback(cog, ctx, self.people[HOST], "tipa")
        self.assertTrue((await self.db.ban_get(G))["active"])
        self.assertEqual((await self.members())[2]["team"], "B")

    async def test_removing_a_player_gives_their_own_money_back(self):
        await self.begin()
        cog = cog_module.BanMatch(self.bot)
        await cog.remove.callback(cog, self.command_ctx(HOST), self.people[1])
        self.assertEqual(await self.db.accounts(G, 1), self.own[1])
        self.assertEqual(BM.acting_leader(await self.members(), "A"), 3)
        self.assertEqual(await self.money(3), 10_000)           # the team keeps the match money
        self.assertNotIn(1, await self.members())
        await cog.add.callback(cog, self.command_ctx(HOST), self.people[1], "tipa")
        self.assertEqual(await self.money(1), 0)
        await BM.stop(self.bot, self.guild)
        self.assertEqual(await self.db.accounts(G, 1), self.own[1])


if __name__ == "__main__":
    unittest.main()
