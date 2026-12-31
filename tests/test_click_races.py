"""Two quick clicks, slow players and games that end mid-move must never lose, double or lock up anyone's coins or pets.
Clicks go through the bot's own click handling (interactions.py), against a real temporary database."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import config
import db as D
import interactions  # noqa: F401  (patches how clicks are handled)
from cogs import arcade, casino, games, pvp, pvp_games, trading
from cogs import pets as pets_cog
from cogs import race as race_cog
from cogs import shop as shop_cog
from config import PETS

G = 1
RARES = [p for p, v in PETS.items() if v[2] == "Rare"]
COMMON = next(p for p, v in PETS.items() if v[2] == "Common")


def make_user(uid, name):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>", bot=False, roles=[],
                           guild=SimpleNamespace(id=G), display_avatar=SimpleNamespace(url="https://example.invalid/a.png"))


def make_message():
    message = mock.MagicMock()
    message.edit, message.delete = mock.AsyncMock(), mock.AsyncMock()
    message.channel.send = mock.AsyncMock(side_effect=lambda *a, **k: make_message())
    return message


class FakeResponse:
    def __init__(self, inter):
        self.inter, self.answered = inter, False

    def is_done(self):
        return self.answered

    async def defer(self, **kwargs):
        await asyncio.sleep(0)
        self.answered = True

    async def send_message(self, *args, **kwargs):
        await asyncio.sleep(0)
        self.answered = True
        self.inter.said.append(args[0] if args else kwargs.get("content"))

    async def edit_message(self, **kwargs):
        await asyncio.sleep(0)
        self.answered = True
        self.inter.edits.append(kwargs)


class FakeInteraction:
    def __init__(self, user):
        self.user, self.guild_id, self.data = user, G, {}
        self.said, self.edits = [], []
        self.response = FakeResponse(self)
        self.message = make_message()
        self.channel = self.message.channel
        self.followup = SimpleNamespace(send=mock.AsyncMock())

    async def edit_original_response(self, **kwargs):
        self.edits.append(kwargs)


async def click(view, item, user):
    inter = FakeInteraction(user)
    await view._scheduled_task(item, inter)
    return inter


async def double_click(view, item, user):
    return await asyncio.gather(click(view, item, user), click(view, item, user))


def button(view, text):
    return next(c for c in view.walk_children() if isinstance(c, discord.ui.Button) and text in (c.label or ""))


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)     # debug mode makes opening the database take seconds
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = D.Database(os.path.join(self.tmp.name, "bot.db"))
        await self.db.connect()
        self.ann, self.bob = make_user(10, "Ann"), make_user(20, "Bob")
        for user in (self.ann, self.bob):
            await self.db.adjust(G, user.id, 10_000 - await self.db.balance(G, user.id))
        for module in (pvp, pvp_games):         # skip the few seconds of "Shuffling…" before a result
            patch = mock.patch.object(module, "play_result", mock.AsyncMock())
            patch.start()
            self.addCleanup(patch.stop)

    async def asyncTearDown(self):
        await self.db.conn.close()
        self.tmp.cleanup()

    async def cash(self, user):
        return await self.db.balance(G, user.id)

    async def pets(self, user):
        return await self.db.pet_collection(G, user.id)


class DoubleClickTests(Base):
    async def test_selling_a_pet_pays_once(self):
        await self.db.pet_add(G, self.ann.id, COMMON)
        view = pets_cog.SellView(self.db, G, self.ann, COMMON, 1, 500)
        await double_click(view, button(view, "Sell for"), self.ann)
        self.assertEqual(await self.cash(self.ann), 10_500)
        self.assertEqual(await self.pets(self.ann), {})

    async def test_two_sale_prompts_for_one_pet_pay_once(self):
        await self.db.pet_add(G, self.ann.id, COMMON)
        a, b = (pets_cog.SellView(self.db, G, self.ann, COMMON, 1, 500) for _ in range(2))
        await asyncio.gather(click(a, button(a, "Sell for"), self.ann), click(b, button(b, "Sell for"), self.ann))
        self.assertEqual(await self.cash(self.ann), 10_500)

    async def test_make_room_adds_one_pet_and_pays_once(self):
        from favourites import MakeRoomView, sell_value
        await self.db.pet_add(G, self.ann.id, COMMON)
        value = await sell_value(self.db, G, COMMON, 1)
        view = MakeRoomView(self.db, G, self.ann, RARES[0], 1, 1, 1, (COMMON, 1, 1), value)
        await double_click(view, view.sell_btn, self.ann)
        self.assertEqual(await self.pets(self.ann), {RARES[0]: 1})
        self.assertEqual(await self.cash(self.ann), 10_000 + value)

    async def test_a_coin_trade_runs_once(self):
        for _ in range(2):
            await self.db.pet_add(G, self.ann.id, COMMON)
        view = trading.TradeView(SimpleNamespace(db=self.db), G, self.ann, self.bob, COMMON, 1, coins=1_000)
        await double_click(view, view.accept, self.bob)
        self.assertEqual(await self.cash(self.bob), 9_000)
        self.assertEqual(await self.pets(self.bob), {COMMON: 1})

    async def test_accepting_a_challenge_takes_one_stake_each(self):
        started = []

        class Challenge(pvp.ChallengeView):
            async def start(self, interaction):
                started.append(1)

        view = Challenge(self.db, G, self.ann, self.bob, 1_000)
        await double_click(view, view.accept, self.bob)
        self.assertEqual((await self.cash(self.ann), await self.cash(self.bob), len(started)), (9_000, 9_000, 1))

    async def test_blackjack_double_down_takes_one_bet(self):
        view = games.BlackjackView(self.db, self.ann, G, 1_000)
        view.hands[0]["cards"] = [2, 3]
        view.refresh()

        async def settle():
            view.stop()
            return discord.Embed()

        with mock.patch.object(view, "settle", settle):
            await double_click(view, view.double, self.ann)
        self.assertEqual(await self.cash(self.ann), 9_000)

    async def test_three_card_poker_play_takes_one_bet(self):
        # a hand that loses to the dealer's pair, so nothing comes back
        view = casino.ThreeCardView(self.db, self.ann, G, 1_000, [(2, 0), (4, 1), (7, 2)], [(14, 0), (14, 1), (5, 2)])
        await double_click(view, view.play, self.ann)
        self.assertEqual(await self.cash(self.ann), 9_000)

    async def test_war_takes_one_extra_bet(self):
        # cards come off the end: three burnt, then a losing 2 against a king
        view = arcade.WarView(self.db, self.ann, G, 1_000, [(3, 0)] * 9 + [(13, 0), (2, 0)] + [(5, 0)] * 3, (9, 0), (9, 1))
        await double_click(view, view.war, self.ann)
        self.assertEqual(await self.cash(self.ann), 9_000)

    async def test_a_shop_item_is_only_paid_for_once(self):
        item = next(i for i in config.SHOP_ITEMS if i not in config.EXOTIC_ITEMS)
        cog = shop_cog.Shop(SimpleNamespace(db=self.db))
        price = cog.price_of(G, item)
        await self.db.add(G, self.ann.id, price * 3)
        before = await self.cash(self.ann)
        await asyncio.gather(*(cog.purchase(SimpleNamespace(id=G), self.ann, f"item:{item}") for _ in range(2)))
        self.assertEqual(before - await self.cash(self.ann), price)

    async def test_a_double_pull_never_pulls_for_the_next_player(self):
        ctx = SimpleNamespace(guild=SimpleNamespace(id=G), author=self.ann)
        view = games.SharedRouletteView(SimpleNamespace(db=self.db), ctx, [self.ann, self.bob], 100, 1)
        view.loaded, view.message = {6}, make_message()
        view.schedule_idle = lambda: None
        await double_click(view, view.pull_button, self.ann)
        self.assertEqual((view.pulls, view.current().id), (1, self.bob.id))

    async def test_two_race_bets_at_once_keep_and_charge_one(self):
        race = race_cog.BetView(self.db, G, [(p, None, 1) for p in list(PETS)[:6]], {})

        async def bet(lane):
            modal = SimpleNamespace(race=race, lane=lane, amount=SimpleNamespace(value="1000"))
            await race_cog.AmountModal.on_submit(modal, FakeInteraction(self.ann))

        await asyncio.gather(bet(0), bet(1))
        self.assertEqual((len(race.bets), await self.cash(self.ann)), (1, 9_000))

    async def test_a_refused_click_leaves_the_prompt_open(self):
        view = pvp.ChallengeView(self.db, G, self.ann, self.bob, 50_000)       # Bob can't afford it yet
        inter = await click(view, view.accept, self.bob)
        self.assertEqual(len(inter.said), 1)
        self.assertFalse(view.is_finished())


class StuckGameTests(Base):
    def fight(self, weapon=None, bet=1_000):
        gear = {"weapon": weapon, "armour": None}
        stats = {u.id: {"name": u.display_name, "max_hp": 100, "owned": {weapon} if weapon else set(), "pet": False,
                        "gear": dict(gear), "base_bonus": 0, "prefix": "", "kit": ""} for u in (self.ann, self.bob)}
        fight = pvp.DuelFightView(self.db, G, self.ann, self.bob, bet, stats)
        fight.message = make_message()
        return fight

    async def test_a_duel_carries_on_when_nobody_moves_in_time(self):
        weapon = next(i for i, v in config.SHOP_ITEMS.items() if v[2] == "weapon")
        for u in (self.ann, self.bob):
            await self.db.item_add(G, u.id, weapon)
        fight = self.fight(weapon)
        fight.round_seconds = 0.05
        fight.legal_moves = lambda uid: ["strike"]      # a strike uses the weapon up, which is a database call
        fight.start_timer()             # the real timer, so it is the timer itself that resolves the round
        for _ in range(60):
            await asyncio.sleep(0.05)
            if fight.done:
                break
        await asyncio.sleep(0.3)
        self.assertTrue(fight.done)         # both players missed two rounds: called off, bets returned
        self.assertEqual((await self.cash(self.ann), await self.cash(self.bob)), (11_000, 11_000))

    async def test_a_duel_pays_once_when_someone_quits_mid_round(self):
        fight = self.fight()
        fight.hp[self.ann.id] = 1
        fight.choices = {self.ann.id: "strike", self.bob.id: "strike"}
        quits = []

        async def wear(m1, m2):         # Ann quits while the gear is being worked out
            fight.low_gear = []
            quits.append(await fight.abort(quitter=self.ann.id))
            return [], []

        fight.wear = wear
        await fight.resolve_round(None)
        self.assertEqual(quits, [True])
        self.assertEqual(await self.cash(self.bob), 12_000)

    async def test_quick_draw_returns_the_bets_when_nobody_draws(self):
        view = pvp_games.QuickDrawView(self.db, G, self.ann, self.bob, 1_000)
        view.message = make_message()
        with mock.patch.multiple(pvp_games, QUICK_DRAW_MIN=0, QUICK_DRAW_MAX=0, QUICK_DRAW_WINDOW=0):
            view.start_draw_timer()
            await asyncio.wait(view.tasks, timeout=5)
        self.assertEqual((await self.cash(self.ann), await self.cash(self.bob)), (11_000, 11_000))

    async def test_nim_can_be_played_on_after_a_timeout(self):
        view = pvp_games.NimView(self.db, G, self.ann, self.bob, 1_000)
        view.message = make_message()
        await view.on_timeout()
        shown = view.message.edit.call_args.kwargs["view"]
        self.assertIsNot(shown, view)           # a view that timed out never hears another click
        self.assertFalse(shown.is_finished())
        self.assertLess(shown.sticks, 15)
        self.assertEqual(shown.turn, self.bob)

    async def test_nim_returns_the_bets_if_its_message_is_gone(self):
        view = pvp_games.NimView(self.db, G, self.ann, self.bob, 1_000)
        view.message = make_message()
        view.message.edit.side_effect = discord.NotFound(SimpleNamespace(status=404, reason="x"), "gone")
        await view.on_timeout()
        self.assertEqual((await self.cash(self.ann), await self.cash(self.bob)), (11_000, 11_000))

    async def test_a_pet_duel_without_a_pet_returns_both_bets(self):
        await self.db.pet_add(G, self.ann.id, COMMON)       # Bob has none
        view = pvp.PetDuelView(self.db, G, self.ann, self.bob, 1_000)
        view.on_error = mock.AsyncMock()
        await click(view, view.accept, self.bob)
        self.assertEqual((await self.cash(self.ann), await self.cash(self.bob)), (10_000, 10_000))

    async def test_quitting_a_gauntlet_mid_round_doesnt_break_it(self):
        import gauntlet
        users = [self.ann, self.bob, make_user(30, "Cat")]
        fight = gauntlet.GauntletFight(self.db, G, [await gauntlet.make_fighter(self.db, G, u, 1) for u in users], self.ann.id)
        fight.picks = {u.id: "strike" for u in users}
        fight.flash = mock.AsyncMock()
        self.addCleanup(lambda: fight.timer and fight.timer.cancel())
        quits = []

        async def wear(a, b, m1, m2):
            if not quits:
                quits.append(await fight.abort("quit", self.bob.id))
            return []

        fight.wear = wear
        await fight.resolve_round()
        self.assertEqual((fight.round, [f.id for f in fight.knocked_out]), (2, [self.bob.id]))
        # the next one to leave decides it, and the last one standing can't quit
        await fight.abort("quit", 30)
        self.assertFalse(await fight.abort("quit", self.ann.id))
        self.assertEqual([f.id for f in await fight.result], [self.ann.id, 30, self.bob.id])


class OtherFixTests(Base):
    async def test_a_pet_for_pet_trade_can_be_offered(self):
        await self.db.pet_add(G, self.ann.id, RARES[0])
        await self.db.pet_add(G, self.bob.id, RARES[1])
        ctx = SimpleNamespace(guild=SimpleNamespace(id=G), author=self.ann, send=mock.AsyncMock(return_value=make_message()))
        cog = trading.Trading(SimpleNamespace(db=self.db))
        await cog.trade.callback(cog, ctx, self.bob, text=f"{PETS[RARES[0]][0]} for {PETS[RARES[1]][0]}")
        view = ctx.send.call_args.kwargs["view"]
        await click(view, view.accept, self.bob)
        self.assertEqual((await self.pets(self.ann), await self.pets(self.bob)), ({RARES[1]: 1}, {RARES[0]: 1}))

    async def test_a_swap_fails_if_the_offered_level_changed(self):
        await self.db.pet_add(G, self.ann.id, RARES[0], level=1)        # offered at 20, but it's a level 1 copy now
        await self.db.pet_add(G, self.bob.id, RARES[1], level=3)
        view = trading.TradeView(SimpleNamespace(db=self.db), G, self.ann, self.bob, RARES[0], 20,
                                 want_pet=RARES[1], want_level=3)
        inter = await click(view, view.accept, self.bob)
        self.assertIn("failed", inter.edits[0]["content"])
        self.assertEqual((await self.pets(self.ann), await self.pets(self.bob)), ({RARES[0]: 1}, {RARES[1]: 1}))

    async def test_a_sale_fails_if_the_level_changed(self):
        await self.db.pet_add(G, self.ann.id, COMMON, level=1)
        view = pets_cog.SellView(self.db, G, self.ann, COMMON, 20, 500)
        await click(view, button(view, "Sell for"), self.ann)
        self.assertEqual((await self.cash(self.ann), await self.pets(self.ann)), (10_000, {COMMON: 1}))

    async def test_the_bot_loads_its_message_patches_in_order(self):
        """interactions.py must wrap gamefmt's patches, not the other way round. A fresh Python shows the real order."""
        code = "import bot, discord; r = discord.InteractionResponse; print(r.edit_message.__module__, r.send_message.__module__)"
        out = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", code], capture_output=True, text=True,
                                      cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), timeout=60)
        self.assertEqual(out.stdout.split(), ["interactions", "interactions"], out.stderr[-500:])

    async def test_a_three_card_poker_tie_gives_everything_back(self):
        view = casino.ThreeCardView(self.db, self.ann, G, 1_000, [(13, 0), (9, 1), (4, 2)], [(13, 3), (9, 2), (4, 1)])
        await click(view, view.play, self.ann)
        self.assertEqual(await self.cash(self.ann), 11_000)      # the ante was taken before the view was made

    async def test_double_pay_doubles_work_and_daily(self):
        from cogs import economy
        cog = economy.Economy.__new__(economy.Economy)
        cog.bot = SimpleNamespace(db=self.db, cooldowns=SimpleNamespace(seconds=lambda g, name: 60))
        cog.pet_bonus_text = mock.AsyncMock(return_value="")
        ctx = SimpleNamespace(guild=SimpleNamespace(id=G), author=self.ann, send=mock.AsyncMock())
        await self.db.event_set(G, "doublepay", time.time() + 3600)
        with mock.patch.object(economy.random, "randint", return_value=100):
            await cog.work.callback(cog, ctx)
        self.assertEqual(await self.cash(self.ann), 10_200)
        await cog.daily.callback(cog, ctx)
        self.assertEqual(await self.cash(self.ann), 10_200 + 2 * config.daily_amount(self.db.settings(G)["base_rate"]))

    async def test_deleting_a_custom_pet_clears_every_trace_of_it(self):
        pid = f"c{G}:ghost"
        PETS[pid] = ("Ghost", "👻", "Rare")
        self.addCleanup(PETS.pop, pid, None)
        await self.db.custom_pet_save(G, pid, "Ghost", "👻", "Rare")
        await self.db.pet_add(G, 10, pid)
        listing = await self.db.market_list(G, 10, pid, 5)
        await self.db.wish_add(G, 10, pid)
        PETS.pop(pid)       # rows an older build left behind are hidden, so they can't crash the market
        self.assertEqual((await self.db.market_page(G, 0), await self.db.wishes(G, 10)), (([], 0), []))
        self.assertIsNone(await self.db.market_take(G, listing))
        await self.db.custom_pet_delete(G, pid)
        for table in ("pet_market", "pet_wishes", "custom_pets"):
            cur = await self.db.conn.execute(f"SELECT COUNT(*) FROM {table}")
            self.assertEqual((await cur.fetchone())[0], 0, table)

    async def test_the_eternal_merchant_skips_a_deleted_pet(self):
        from cogs.eternal import EternalMerchantView
        view = EternalMerchantView(self.db, G, [RARES[0], f"c{G}:gone"], [], "2026-01-01")
        self.assertEqual(view.offers, [RARES[0]])

    async def test_races_only_use_this_servers_custom_pets(self):
        from race_logic import fill_lineup
        ours, theirs = f"c{G}:ours", "c999:theirs"
        for pid in (ours, theirs):
            PETS[pid] = ("X", "👻", "Rare")
            self.addCleanup(PETS.pop, pid, None)
        custom_last = lambda pool: pool.sort(key=lambda p: ":" in str(p))       # noqa: E731  (lanes fill from the end)
        with mock.patch("race_logic.random.shuffle", custom_last):
            picked = {entry[0] for entry in fill_lineup([], G)}
        self.assertIn(ours, picked)
        self.assertNotIn(theirs, picked)

    async def test_players_can_give_pets_and_only_admins_can_grant_them(self):
        self.assertIsNone(config.required_permission("pet give"))
        self.assertEqual(config.required_permission("pet grant"), "Administrator")

    async def test_inventory_fields_use_real_line_breaks_and_fit(self):
        self.assertEqual(shop_cog.fit_lines(["a", "b"]), "a\nb")
        long = shop_cog.fit_lines([f"pet number {i} " * 3 for i in range(100)])
        self.assertLessEqual(len(long), 1024)
        self.assertIn("more", long.splitlines()[-1])

    async def test_only_real_emoji_are_used_on_buttons_and_options(self):
        from gamefmt import safe_emoji
        for text in ("$", "coins", "1", "🂠", "", None, "<b>", "🐶🐱", "→", "✓", "■"):
            self.assertIsNone(safe_emoji(text), text)
        for text in ("🪙", "1️⃣", "👨‍👩‍👧", "❤️", "🇬🇧", "⚔️", "👍🏽", "🏳️‍🌈", "✅"):
            self.assertEqual(safe_emoji(text), text)
        self.assertEqual(safe_emoji("<:coin:123456789012345678>").id, 123456789012345678)
        self.assertEqual([p for p, v in PETS.items() if safe_emoji(v[1]) is None], [])

    async def test_refused_commands_dont_count_towards_bounties(self):
        from cogs.bounties import Bounties
        cog = SimpleNamespace(bot=SimpleNamespace(db=mock.MagicMock(quest_bump=mock.AsyncMock(return_value=False))),
                              _base=lambda g: 100)
        ctx = SimpleNamespace(guild=SimpleNamespace(id=G), author=self.ann, command=SimpleNamespace(qualified_name="work"))
        with mock.patch("cogs.bounties.todays_quests", return_value=[("q", "Work", 3, {"work"})]):
            await Bounties.on_command_completion(cog, ctx)
            ctx.refused = True
            await Bounties.on_command_completion(cog, ctx)
        self.assertEqual(cog.bot.db.quest_bump.await_count, 1)

    async def test_resend_posts_a_game_again(self):
        import activegames
        view = pvp_games.NimView(self.db, G, self.ann, self.bob, 100)
        self.addCleanup(view.stop)
        view.message = old = make_message()
        bot = mock.MagicMock()
        bot.add_view.side_effect = ValueError("View is not persistent")     # what discord.py does for a game view
        self.assertEqual(await activegames.resend_for(bot, G, self.ann.id), 1)
        self.assertIsNot(view.message, old)
        old.delete.assert_awaited()


if __name__ == "__main__":
    unittest.main()
