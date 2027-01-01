import asyncio
import random
import re
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import EXTRA_HOUSE_EDGE, house_edge, fmt
from banviews import takeover
from casino_logic import payout, roulette_pick
from utils import NO_FUNDS, Bet, game_cooldown, group_help
from animation import intro, reveal, swap
from casino_utils import OwnedView, outcome
from gamefmt import LIVE, LOSS, WIN, card, shade, verdict
from lobby import lobby
from activegames import MULTI_SECONDS
from replay import offer


def card_label(rank: int) -> str:
    return {1: "A", 11: "J", 12: "Q", 13: "K"}.get(rank, str(rank))


# ---------- Blackjack ----------

def hand_value(hand: list[int]) -> int:
    total = sum(11 if r == 1 else min(r, 10) for r in hand)
    aces = hand.count(1)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def show(hand: list[int]) -> str:
    return " ".join(f"`{card_label(r)}`" for r in hand)


class BlackjackView(OwnedView):
    """Hit, stand, double down, split a pair, or surrender on your first move."""
    game = "🃏 Blackjack"
    one_at_a_time = True        # a double click must not take a double or split bet twice

    def draw_dealer(self) -> int:
        card = self.dealer_deck[self.dealer_next]
        self.dealer_next += 1
        return card

    def staked(self) -> int:
        return sum(h["bet"] for h in self.hands)

    def __init__(self, db, user, guild_id: int, bet: int, dealer_deck: list[int] | None = None):
        super().__init__(user)
        self.db, self.guild_id, self.bet = db, guild_id, bet
        self.deck = [r for r in range(1, 14) for _ in range(4)]
        random.shuffle(self.deck)
        # The dealer draws from dealer_deck in order. Everyone in a lobby shares it, so the dealer's cards match.
        self.dealer_deck = dealer_deck if dealer_deck is not None else [r for r in range(1, 14) for _ in range(4)]
        if dealer_deck is None:
            random.shuffle(self.dealer_deck)
        self.dealer_next = 0
        self.hands = [{"cards": [self.deck.pop(), self.deck.pop()], "bet": bet, "state": "play"}]
        self.dealer = [self.draw_dealer(), self.draw_dealer()]
        self.active = 0
        self.first_move = True
        self.lines: list[str] = []
        self.refresh()

    @property
    def player(self) -> list[int]:
        return self.hands[0]["cards"]

    @property
    def hand(self) -> dict:
        return self.hands[self.active]

    def refresh(self):
        cards = self.hand["cards"]
        two = len(cards) == 2
        self.double.disabled = not two
        self.split.disabled = not (two and len(self.hands) == 1 and min(cards[0], 10) == min(cards[1], 10))
        self.surrender.disabled = not (self.first_move and len(self.hands) == 1)

    def embed(self, result: str | None = None, color=None) -> discord.Embed:
        many = len(self.hands) > 1
        total = sum(h["bet"] for h in self.hands)
        fields = []
        for i, h in enumerate(self.hands):
            label = (("▶ " if i == self.active and not result else "") + f"Hand {i + 1}") if many else "You"
            tags = {"bust": " BUST", "stand": " (stood)", "surrender": " (surrendered)"}.get(h["state"], "")
            tags += " (doubled)" if h.get("doubled") else ""
            fields.append((f"{label} ({hand_value(h['cards'])}){tags}", show(h["cards"])))
        if result:
            fields.append((f"Dealer ({hand_value(self.dealer)})", show(self.dealer)))
        else:
            fields.append(("Dealer", f"`{card_label(self.dealer[0])}` `?`"))
        footer = f"Bet {fmt(total, self.guild_id)}" + (" • " + " | ".join(self.lines) if result and self.lines else "")
        return card(self.user, "🃏 Blackjack", result, fields, footer, color or LIVE)

    async def advance(self, interaction: discord.Interaction):
        """Move on to the next hand that still needs playing, or finish the round."""
        self.first_move = False
        while self.active < len(self.hands) and self.hands[self.active]["state"] != "play":
            self.active += 1
        if self.active >= len(self.hands):
            self.active = len(self.hands) - 1
            return await interaction.response.edit_message(embed=await self.settle(), view=None)
        self.refresh()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    async def settle(self) -> discord.Embed:
        self.done = True
        self.stop()
        for h in self.hands:
            if h["state"] == "play":        # ran out of time: stand
                h["state"] = "stand"
        if any(h["state"] == "stand" for h in self.hands):
            while hand_value(self.dealer) < 17:
                self.dealer.append(self.draw_dealer())
        d = hand_value(self.dealer)
        dealer_natural = len(self.dealer) == 2 and d == 21
        many = len(self.hands) > 1
        staked = returned = 0
        self.lines = []
        for i, h in enumerate(self.hands):
            p, bet = hand_value(h["cards"]), h["bet"]
            natural = not many and len(h["cards"]) == 2 and p == 21
            if h["state"] == "surrender":
                ret, text = bet // 2, "Surrendered"
            elif p > 21:
                ret, text = 0, "Bust"
            elif natural and not dealer_natural:
                ret, text = payout(bet, 2.5), "Blackjack"
            elif dealer_natural and not natural:
                ret, text = 0, "Dealer has blackjack"
            elif d > 21:
                ret, text = payout(bet, 2), "Dealer busts"
            elif p > d:
                ret, text = payout(bet, 2), "You win"
            elif p == d:
                ret, text = bet, "Push"
            else:
                ret, text = 0, "Dealer wins"
            staked += bet
            returned += ret
            self.lines.append(f"Hand {i + 1}: {text}" if many else text)
        if returned:
            await self.db.add(self.guild_id, self.user.id, returned)
        return self.embed(outcome(self.guild_id, staked, returned), shade(returned - staked))

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        h = self.hand
        h["cards"].append(self.deck.pop())
        value = hand_value(h["cards"])
        if value > 21:
            h["state"] = "bust"
        elif value == 21:
            h["state"] = "stand"
        await self.advance(interaction)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.hand["state"] = "stand"
        await self.advance(interaction)

    @discord.ui.button(label="Double down", style=discord.ButtonStyle.success)
    async def double(self, interaction: discord.Interaction, button: discord.ui.Button):
        h = self.hand
        if not await self.db.remove(self.guild_id, self.user.id, h["bet"]):
            return await interaction.response.send_message("You can't afford to double down.", ephemeral=False)
        if self.done:       # quit or timed out while the bet was being taken
            return await self.db.add(self.guild_id, self.user.id, h["bet"])
        h["bet"] *= 2
        h["doubled"] = True
        h["cards"].append(self.deck.pop())
        h["state"] = "bust" if hand_value(h["cards"]) > 21 else "stand"
        await self.advance(interaction)

    @discord.ui.button(label="Split", style=discord.ButtonStyle.success)
    async def split(self, interaction: discord.Interaction, button: discord.ui.Button):
        h = self.hand
        if not await self.db.remove(self.guild_id, self.user.id, h["bet"]):
            return await interaction.response.send_message("You can't afford to split.", ephemeral=False)
        if self.done:       # quit or timed out while the bet was being taken
            return await self.db.add(self.guild_id, self.user.id, h["bet"])
        a, b = h["cards"]
        self.hands = [{"cards": [a, self.deck.pop()], "bet": h["bet"], "state": "play"},
                      {"cards": [b, self.deck.pop()], "bet": h["bet"], "state": "play"}]
        for hand in self.hands:
            if a == 1 or hand_value(hand["cards"]) == 21:   # split aces get one card each; 21 stands
                hand["state"] = "stand"
        self.active = 0
        await self.advance(interaction)

    @discord.ui.button(label="Surrender", style=discord.ButtonStyle.danger)
    async def surrender(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.hand["state"] = "surrender"
        await self.advance(interaction)


# ---------- Higher or lower ----------

SAME_MULTIPLIER = 13   # the next card has the same rank: 1 in 13, so 13x is fair odds


class HigherLowerView(OwnedView):
    """Guess if the next card is higher or lower. Odds-based payouts; cash out any time."""
    game = "⬆️ Higher or lower"

    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user)
        self.db, self.guild_id, self.bet = db, guild_id, bet
        self.pot = bet
        self.streak = 0
        self.card = random.randint(1, 13)
        self._lock = asyncio.Lock()     # one click at a time: a double click can't act on a card that already changed
        self.refresh()

    def refresh(self):
        hi, lo = (13 - self.card) / 13, (self.card - 1) / 13
        self.higher.disabled = hi == 0
        self.higher.label = "Higher"
        self.lower.disabled = lo == 0
        self.lower.label = "Lower"
        self.cashout.disabled = self.streak == 0

    def embed(self, line: str | None = None, shown: int | None = None, nxt: int | None = None, color=None) -> discord.Embed:
        shown = self.card if shown is None else shown
        fields = [("Your card", f"`{card_label(shown)}`"), ("Next card", f"`{card_label(nxt)}`" if nxt else "`?`")]
        footer = f"Bet {fmt(self.bet, self.guild_id)} • Pot {fmt(self.pot, self.guild_id)} • Streak {self.streak}"
        return card(self.user, "⬆️ Higher or lower", line, fields, footer, color or LIVE)

    async def guess(self, interaction: discord.Interaction, higher: bool | None):
        """higher=True/False for higher/lower, None for 'same' (a tie on the same card pays the most)."""
        async with self._lock:
            if self.done:
                return await interaction.response.send_message("That round is already over.", ephemeral=True)
            if higher is not None and (13 - self.card if higher else self.card - 1) == 0:
                return await interaction.response.send_message("No card can be that way from this one.", ephemeral=True)
            await self._resolve(interaction, higher)

    async def _resolve(self, interaction: discord.Interaction, higher: bool | None):
        nxt = random.randint(1, 13)
        if higher is None:
            won, mult = nxt == self.card, SAME_MULTIPLIER
        else:
            wins = (13 - self.card) if higher else (self.card - 1)
            won, mult = ((nxt > self.card) if higher else (nxt < self.card)), house_edge() / (wins / 13)
        guess = "same" if higher is None else "higher" if higher else "lower"
        old = self.card
        if won:
            self.pot = payout(self.pot, mult)
            self.streak += 1
            self.card = nxt
            self.refresh()
            e = self.embed(f"✅ You guessed **{guess}**. Pot **{fmt(self.pot, self.guild_id)}**!", old, nxt, WIN)
            await interaction.response.edit_message(embed=e, view=self)
        else:
            self.done = True
            self.stop()
            e = self.embed(f"❌ You guessed **{guess}** and lost **{fmt(self.bet, self.guild_id)}**.", old, nxt, LOSS)
            await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Higher", style=discord.ButtonStyle.primary)
    async def higher(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, True)

    @discord.ui.button(label="Lower", style=discord.ButtonStyle.primary)
    async def lower(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, False)

    @discord.ui.button(label=f"Same ({SAME_MULTIPLIER}x)", style=discord.ButtonStyle.primary)
    async def same(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, None)

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success)
    async def cashout(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with self._lock:
            if self.done:      # a second cash out must not pay out again
                return await interaction.response.send_message("That round is already over.", ephemeral=True)
            self.done = True
            self.stop()
            e = self.embed(f"✅ Cashed out **{fmt(self.pot, self.guild_id)}** (+{fmt(self.pot - self.bet, self.guild_id)}).",
                           color=WIN)
            try:
                await interaction.response.edit_message(embed=e, view=None)
            finally:
                await self.db.add(self.guild_id, self.user.id, self.pot)


# ---------- Russian roulette ----------

CHAMBERS = 6


class RussianRouletteView(OwnedView):
    """1 to 5 bullets hide in six chambers. Every survived pull raises the payout. Cash out any time."""
    game = "🔫 Russian roulette"

    def __init__(self, db, user, guild_id: int, bet: int, bullets: int = 1):
        super().__init__(user)
        self.db, self.guild_id, self.bet, self.bullets = db, guild_id, bet, bullets
        self.loaded = set(random.sample(range(1, CHAMBERS + 1), bullets))
        self.pulls = 0
        self.cashout.disabled = True

    def chance_to_survive(self, pulls: int) -> float:
        chance = 1.0
        for i in range(pulls):
            chance *= (CHAMBERS - self.bullets - i) / (CHAMBERS - i)
        return chance

    @property
    def pot(self) -> int:
        if not self.pulls:
            return 0
        return payout(self.bet, house_edge() / self.chance_to_survive(self.pulls))

    def embed(self, line: str | None = None, color=None, final: bool = False) -> discord.Embed:
        chambers = "🔫 " + "🟢" * self.pulls + "⚪" * (CHAMBERS - self.pulls)
        fields = [] if final else [("Pot", fmt(self.pot, self.guild_id)),
                                   ("Next pull", f"{self.bullets}/{CHAMBERS - self.pulls}")]
        footer = f"Bet {fmt(self.bet, self.guild_id)} • {self.bullets} bullet{'s' if self.bullets > 1 else ''}"
        return card(self.user, "🔫 Russian roulette", f"{line}\n{chambers}" if line else chambers, fields, footer,
                    color or LIVE)

    async def pay_and_finish(self, interaction: discord.Interaction, note: str):
        self.done = True
        self.stop()
        try:
            await interaction.response.edit_message(embed=self.embed(note, WIN, True), view=None)
        finally:
            await self.db.add(self.guild_id, self.user.id, self.pot)

    @discord.ui.button(label="Pull the trigger", style=discord.ButtonStyle.danger)
    async def pull(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.pulls += 1
        if self.pulls in self.loaded:
            self.done = True
            self.stop()
            e = self.embed(f"❌ 💥 **BANG!** You lost **{fmt(self.bet, self.guild_id)}**.", LOSS, True)
            return await interaction.response.edit_message(embed=e, view=None)
        if self.pulls == CHAMBERS - self.bullets:   # every safe chamber is used up
            return await self.pay_and_finish(
                interaction, f"✅ Survived all {self.pulls}! Cashed out **{fmt(self.pot, self.guild_id)}**.")
        self.cashout.disabled = False
        await interaction.response.edit_message(embed=self.embed("🟢 *click*"), view=self)

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success)
    async def cashout(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.pay_and_finish(interaction, f"✅ Cashed out **{fmt(self.pot, self.guild_id)}**.")


class SharedRouletteView(discord.ui.View):
    """One revolver for the whole lobby. Players take turns pulling. Whoever is hit is out, and the last player standing
    takes the pot. If every bullet has been fired, the players left split the pot."""

    def __init__(self, bot, ctx, players: list[discord.Member], bet: int, bullets: int):
        super().__init__(timeout=None)
        self.bot, self.ctx, self.bet, self.bullets = bot, ctx, bet, bullets
        self.guild_id = ctx.guild.id
        self.host = ctx.author
        self.alive = list(players)
        self.loaded = set(random.sample(range(1, CHAMBERS + 1), bullets))
        self.pot = bet * len(players)
        self.pulls = 0
        self.turn = 0
        self.log: list[str] = []
        self.done = False
        self.token = 0
        self.lock = asyncio.Lock()
        self.message: discord.Message | None = None

    def current(self) -> discord.Member:
        return self.alive[self.turn % len(self.alive)]

    def embed(self, final: bool = False) -> discord.Embed:
        chambers = "🔫 " + "🟢" * self.pulls + "⚪" * (CHAMBERS - self.pulls)
        alive = ", ".join(p.display_name for p in self.alive)
        fields = [("Pot", fmt(self.pot, self.guild_id)), ("Still in", alive)]
        if not final:
            fields.append(("Turn", self.current().display_name))
        footer = f"Bet {fmt(self.bet, self.guild_id)} each • {self.bullets} bullet{'s' if self.bullets > 1 else ''}"
        line = "\n".join(self.log[-4:]) + "\n" if self.log else ""
        return card(self.host, "🔫 Russian roulette (shared)", f"{line}{chambers}", fields, footer, LIVE)

    async def _show(self, view=True):
        try:
            await self.message.edit(embed=self.embed(final=not view), view=self if view else None)
        except discord.HTTPException:
            pass

    def schedule_idle(self):
        self.token += 1
        asyncio.get_running_loop().create_task(self._idle(self.token))

    async def _idle(self, token: int):
        await asyncio.sleep(MULTI_SECONDS)
        if token == self.token and not self.done:
            await self.take_pull(self.current(), slow=True)

    async def take_pull(self, player: discord.Member, slow: bool = False):
        """Pull for this player. Does nothing if it's no longer their turn, so a double click can't pull for the next one."""
        async with self.lock:
            shooter = self.current()
            if self.done or shooter.id != player.id:
                return
            if slow:
                self.log.append(f"⏱️ {shooter.display_name} was too slow.")
            self.pulls += 1
            index = self.turn % len(self.alive)
            if self.pulls in self.loaded:
                self.alive.pop(index)
                self.log.append(f"💥 **{shooter.display_name}** was hit and is out.")
                self.turn = index % len(self.alive) if self.alive else 0
            else:
                self.turn = (index + 1) % len(self.alive)
                self.log.append(f"🟢 {shooter.display_name} survived.")
            if len(self.alive) == 1:
                return await self._finish(f"🏆 **{self.alive[0].display_name}** is the last one standing.", self.alive)
            if not any(chamber > self.pulls for chamber in self.loaded):
                return await self._finish("✅ All bullets fired. The players still in split the pot.", self.alive)
        await self._show()
        self.schedule_idle()

    async def _finish(self, note: str, winners: list[discord.Member]):
        self.done = True
        self.token += 1
        share, extra = divmod(int(self.pot * house_edge() * (1 - EXTRA_HOUSE_EDGE)), len(winners))
        for i, w in enumerate(winners):
            await self.bot.db.add(self.guild_id, w.id, share + (extra if i == 0 else 0))
        names = ", ".join(w.display_name for w in winners)
        self.log.append(f"{note} {names} share **{fmt(int(self.pot * house_edge() * (1 - EXTRA_HOUSE_EDGE)), self.guild_id)}**.")
        self.stop()
        await self._show(view=False)
        offer(self.guild_id, self.host.id)

    @discord.ui.button(label="Pull the trigger", style=discord.ButtonStyle.danger)
    async def pull_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.defer()
        current = self.current()
        if interaction.user.id != current.id:
            return await interaction.response.send_message(f"It's {current.display_name}'s turn.", ephemeral=True)
        await interaction.response.defer()
        await self.take_pull(current)


async def start_shared_roulette(bot, ctx, players: list[discord.Member], bet: int, bullets: int):
    taken = []
    for p in players:
        if not await bot.db.remove(ctx.guild.id, p.id, bet):
            for q in taken:                      # someone can't cover the bet: give everyone's money back
                await bot.db.add(ctx.guild.id, q.id, bet)
            return await ctx.send(f"{p.display_name} can't cover the {fmt(bet, ctx.guild.id)} bet, so nobody was charged.",
                                  ephemeral=False)
        taken.append(p)
    view = SharedRouletteView(bot, ctx, players, bet, bullets)
    view.message = await ctx.send(embed=view.embed(), view=view, ephemeral=False)
    view.schedule_idle()


# ---------- Roulette ----------

REDS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
COLOR_EMOJI = {"red": "🔴", "black": "⚫", "green": "🟢"}


def wheel_color(n: int) -> str:
    return "green" if n == 0 else ("red" if n in REDS else "black")


# bet type -> (win test, total payout multiplier)
ROULETTE_BETS = {
    "red": (lambda n, _: wheel_color(n) == "red", 2),
    "black": (lambda n, _: wheel_color(n) == "black", 2),
    "even": (lambda n, _: n != 0 and n % 2 == 0, 2),
    "odd": (lambda n, _: n % 2 == 1, 2),
    "low": (lambda n, _: 1 <= n <= 18, 2),
    "high": (lambda n, _: 19 <= n <= 36, 2),
    "green": (lambda n, _: n == 0, 36),
    "number": (lambda n, pick: n == pick, 36),
    # Ranges overlap at 12 and 24, so each one covers its own numbers. Multiplier = 36 / how many numbers it covers,
    # so every range keeps the same 2.7% house edge: 1-12 covers 12 numbers (3x), 12-24 and 24-36 cover 13 (2.77x).
    "1-12": (lambda n, _: 1 <= n <= 12, 3),
    "12-24": (lambda n, _: 12 <= n <= 24, 36 / 13),
    "24-36": (lambda n, _: 24 <= n <= 36, 36 / 13),
    "column1": (lambda n, _: n != 0 and n % 3 == 1, 3),
    "column2": (lambda n, _: n != 0 and n % 3 == 2, 3),
    "column3": (lambda n, _: n != 0 and n % 3 == 0, 3),
}
ROULETTE_WORDS = ["red", "black", "even", "odd", "low", "high", "1-12", "12-24", "24-36",
                  "column1", "column2", "column3", "green", "number"]

DICE_RE = re.compile(r"^\s*(\d*)d(\d+)\s*([+-]\s*\d+)?\s*$", re.I)


# ---------- Cog ----------

SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def take_bet(self, ctx: commands.Context, bet: int) -> bool:
        if await self.bot.db.remove(ctx.guild.id, ctx.author.id, bet):
            return True
        ctx.bot.cooldowns.reset(ctx)
        await ctx.send(NO_FUNDS, ephemeral=False)
        return False

    @commands.hybrid_command(description="Bet on a coin flip (2x payout)", aliases=["cf"])
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def coinflip(self, ctx: commands.Context, bet: Bet, side: Literal["heads", "tails"], solo: bool = False):
        db, g, u = self.bot.db, ctx.guild.id, ctx.author.id
        if not await self.take_bet(ctx, bet):
            return
        result = random.choice(["heads", "tails"])
        net = bet if result == side else -bet
        if net > 0:
            await db.add(g, u, payout(bet, 2))
        await reveal(ctx, "🪙 Coin flip", ["🪙 Flipping…"], verdict(g, net), net,
                     fields=[("Pick", side.title()), ("Landed", result.title())])

    @commands.hybrid_group(name="slot", description="Slot games")
    @commands.guild_only()
    async def slot(self, ctx: commands.Context):
        await group_help(ctx)

    @slot.command(name="machine", description="Bet on the slot machine")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def slot_machine(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        db, g, u = self.bot.db, ctx.guild.id, ctx.author.id
        if not await self.take_bet(ctx, bet):
            return
        reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
        if len(set(reels)) == 1:
            mult = 20 if reels[0] == "7️⃣" else 8
            text = "JACKPOT!" if mult == 20 else "Three of a kind!"
        elif len(set(reels)) == 2:
            mult, text = 1.5, "Two of a kind!"
        else:
            mult, text = 0, "No luck."
        win_back = payout(bet, mult)
        if win_back:
            await db.add(g, u, win_back)
        net = win_back - bet
        await reveal(ctx, "🎰 Slots", ["🎰 🔄 🔄 🔄", f"🎰 {reels[0]} 🔄 🔄"], verdict(g, net), net,
                     fields=[("Reels", " ".join(reels)), ("Result", text)])

    @commands.hybrid_command(description="Play a game of blackjack", aliases=["bj"])
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def blackjack(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await self.take_bet(ctx, bet):
            return
        view = BlackjackView(self.bot.db, ctx.author, ctx.guild.id, bet, getattr(ctx, "lobby_dealer_deck", None))
        msg = await intro(ctx, "🃏 Blackjack", ["🃏 Dealing…"])
        if hand_value(view.player) == 21 or hand_value(view.dealer) == 21:  # a natural on either side: settle now
            return await swap(ctx, msg, embed=await view.settle())
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_group(name="higher", description="Card guessing games")
    @commands.guild_only()
    async def higher(self, ctx: commands.Context):
        await group_help(ctx)

    @higher.command(name="lower", description="Play a game of higher or lower")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def higher_lower(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await self.take_bet(ctx, bet):
            return
        view = HigherLowerView(self.bot.db, ctx.author, ctx.guild.id, bet)
        msg = await intro(ctx, "⬆️ Higher or lower", ["🃏 Dealing…"])
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_group(name="russian", description="Russian games")
    @commands.guild_only()
    async def russian(self, ctx: commands.Context):
        await group_help(ctx)

    @russian.command(name="roulette", description="Play a game of russian roulette")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(bullets="1 to 5 bullets in the six chambers. More bullets pay more per pull")
    @takeover       # BAN match players get a table with the match's rules instead
    @lobby(shared=True)
    async def russian_roulette(self, ctx: commands.Context, bet: Bet, bullets: str = "1"):
        # "solo" is taken out by the lobby before this runs, so here `bullets` is only the number
        if not bullets.isdecimal() or not 1 <= int(bullets) <= 5:
            return await ctx.send("Bullets must be a number from 1 to 5, e.g. `russian roulette 100 3`.", ephemeral=False)
        bullets = int(bullets)
        lobby_players = getattr(ctx, "lobby_players", None)
        if lobby_players and len(lobby_players) > 1:
            return await start_shared_roulette(self.bot, ctx, lobby_players, bet, bullets)
        if not await self.take_bet(ctx, bet):
            return
        view = RussianRouletteView(self.bot.db, ctx.author, ctx.guild.id, bet, bullets)
        msg = await intro(ctx, "🔫 Russian roulette", ["🔫 Loading…"])
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_command(description="Play a game of roulette")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(
        bet_on="red, black, even, odd, low, high, a range, a column, green (0) or a number",
        number="Only needed when betting on a number (0-36)",
    )
    @app_commands.choices(bet_on=[app_commands.Choice(name=w, value=w) for w in ROULETTE_WORDS])
    @lobby()
    async def roulette(self, ctx: commands.Context, bet: Bet, bet_on: str,
                       number: Optional[commands.Range[int, 0, 36]] = None, solo: bool = False):
        # bet_on is a plain string so a bare number ("roulette 100 17") can reach roulette_pick
        bet_on, number = roulette_pick(bet_on, number)
        if bet_on not in ROULETTE_BETS:
            return await ctx.send(f"Pick a bet: {', '.join(ROULETTE_WORDS)}, or a number 0-36, "
                                  f"e.g. `roulette 100 number 17`.", ephemeral=False)
        if bet_on == "number" and (number is None or not 0 <= number <= 36):
            return await ctx.send("Add the number (0-36) you're betting on, e.g. `roulette 100 number 17`.",
                                  ephemeral=False)
        db, g, u = self.bot.db, ctx.guild.id, ctx.author.id
        if not await self.take_bet(ctx, bet):
            return

        spin = random.randint(0, 36)
        wins, mult = ROULETTE_BETS[bet_on]
        label = f"number {number}" if bet_on == "number" else bet_on
        ball = f"{COLOR_EMOJI[wheel_color(spin)]} **{spin}**"
        spinning = [f"🎡 {COLOR_EMOJI[wheel_color(n)]} {n}" for n in random.sample(range(37), 2)]
        won = wins(spin, number)
        credit = payout(bet, mult) if won else 0   # whole coins; 2.77x ranges pay a little less than 2.8x
        if credit:
            await db.add(g, u, credit)
        net = credit - bet
        await reveal(ctx, "🎡 Roulette", spinning, verdict(g, net), net,
                     fields=[("Ball", ball), ("Your bet", label)], footer="Roulette")

    @commands.hybrid_command(description="Roll a dice or select a random option")
    @app_commands.describe(
        dice="Dice like d20, 2d6 or 3d8+2 (default d6)",
        options="Comma-separated options to pick from instead, e.g. pizza, sushi, tacos",
    )
    async def roll(self, ctx: commands.Context, dice: str = "d6", *, options: Optional[str] = None):
        # ",roll pizza, sushi, tacos": the first word lands in `dice`, so glue it back on
        if not DICE_RE.match(dice) and "," in (dice + (options or "")):
            options = f"{dice} {options or ''}".strip()
        if options:
            choices = [o.strip() for o in options.split(",") if o.strip()]
            if len(choices) < 2:
                return await ctx.send("Give me at least two options separated by commas.", ephemeral=False)
            pick = discord.utils.escape_markdown(random.choice(choices))
            return await ctx.send(embed=card(ctx.author, "🎲 Pick", f"**{pick}**", color=discord.Color.blurple()),
                                  allowed_mentions=discord.AllowedMentions.none())

        m = DICE_RE.match(dice)
        if not m:
            return await ctx.send("Use dice notation like `d20`, `2d6` or `3d8+2`, "
                                  "or give options separated by commas.", ephemeral=False)
        count, sides = int(m.group(1) or 1), int(m.group(2))
        mod = int((m.group(3) or "0").replace(" ", ""))
        if not (1 <= count <= 20 and 2 <= sides <= 1000):
            return await ctx.send("Roll 1-20 dice with 2-1000 sides each.", ephemeral=False)
        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls) + mod
        mod_text = f"{mod:+d}" if mod else ""
        detail = f" ({', '.join(map(str, rolls))}{mod_text and ' ' + mod_text})" if count > 1 or mod else ""
        fields = [("Dice", f"{count}d{sides}{mod_text}")] + ([("Rolls", detail.strip(" ()"))] if detail else [])
        await ctx.send(embed=card(ctx.author, "🎲 Roll", f"**{total}**", fields, color=discord.Color.blurple()))


async def setup(bot):
    await bot.add_cog(Games(bot))
