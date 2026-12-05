import random
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import HOUSE_EDGE, fmt
from utils import NO_FUNDS, Bet


def card_label(rank: int) -> str:
    return {1: "A", 11: "J", 12: "Q", 13: "K"}.get(rank, str(rank))


class OwnedView(discord.ui.View):
    """A view only one person can press."""

    def __init__(self, user: discord.abc.User, timeout: float = 60):
        super().__init__(timeout=timeout)
        self.user = user
        self.message: discord.Message | None = None
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This isn't your game.", ephemeral=True)
            return False
        return True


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
    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user)
        self.db, self.guild_id, self.bet = db, guild_id, bet
        self.deck = [r for r in range(1, 14) for _ in range(4)]
        random.shuffle(self.deck)
        self.player = [self.deck.pop(), self.deck.pop()]
        self.dealer = [self.deck.pop(), self.deck.pop()]

    def embed(self, result: str | None = None) -> discord.Embed:
        e = discord.Embed(title=f"Blackjack | bet {fmt(self.bet, self.guild_id)}")
        e.add_field(name=f"You ({hand_value(self.player)})", value=show(self.player), inline=False)
        if result:
            e.add_field(name=f"Dealer ({hand_value(self.dealer)})", value=show(self.dealer), inline=False)
            e.set_footer(text=result)
        else:
            e.add_field(name="Dealer", value=f"`{card_label(self.dealer[0])}` `?`", inline=False)
        return e

    async def settle(self) -> discord.Embed:
        self.done = True
        self.stop()
        p = hand_value(self.player)
        if p <= 21:
            while hand_value(self.dealer) < 17:
                self.dealer.append(self.deck.pop())
        d = hand_value(self.dealer)
        natural = len(self.player) == 2 and p == 21
        dealer_natural = len(self.dealer) == 2 and d == 21

        if p > 21:
            payout, result = 0, f"Bust! You lost {fmt(self.bet, self.guild_id)}."
        elif natural and not dealer_natural:
            payout, result = int(self.bet * 2.5), "Blackjack! Pays 3:2."
        elif d > 21 or p > d:
            payout, result = self.bet * 2, f"You win {fmt(self.bet, self.guild_id)}!"
        elif p == d:
            payout, result = self.bet, "Push. Your bet is returned."
        else:
            payout, result = 0, f"Dealer wins. You lost {fmt(self.bet, self.guild_id)}."
        if payout:
            await self.db.add(self.guild_id, self.user.id, payout)
        return self.embed(result)

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.player.append(self.deck.pop())
        if hand_value(self.player) >= 21:
            await interaction.response.edit_message(embed=await self.settle(), view=None)
        else:
            await interaction.response.edit_message(embed=self.embed())

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=await self.settle(), view=None)

    async def on_timeout(self):
        if not self.done and self.message:
            await self.message.edit(embed=await self.settle(), view=None)


# ---------- Higher or lower ----------

class HigherLowerView(OwnedView):
    """Guess if the next card is higher or lower. Odds-based payouts; cash out any time."""

    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user)
        self.db, self.guild_id, self.bet = db, guild_id, bet
        self.pot = bet
        self.streak = 0
        self.card = random.randint(1, 13)
        self.refresh()

    def refresh(self):
        hi, lo = (13 - self.card) / 13, (self.card - 1) / 13
        self.higher.disabled = hi == 0
        self.higher.label = f"Higher ({HOUSE_EDGE / hi:.2f}x)" if hi else "Higher"
        self.lower.disabled = lo == 0
        self.lower.label = f"Lower ({HOUSE_EDGE / lo:.2f}x)" if lo else "Lower"
        self.cashout.disabled = self.streak == 0

    def embed(self, note: str | None = None) -> discord.Embed:
        e = discord.Embed(title=f"Higher or Lower | bet {fmt(self.bet, self.guild_id)}")
        e.description = f"Current card: **`{card_label(self.card)}`** (Ace is low, King is high)"
        e.add_field(name="Streak", value=str(self.streak))
        e.add_field(name="Cash out value", value=fmt(self.pot, self.guild_id))
        e.set_footer(text=note or "Ties lose. Is the next card higher or lower?")
        return e

    async def guess(self, interaction: discord.Interaction, higher: bool):
        nxt = random.randint(1, 13)
        wins = (13 - self.card) if higher else (self.card - 1)
        if (nxt > self.card) if higher else (nxt < self.card):
            self.pot = int(self.pot * HOUSE_EDGE / (wins / 13))
            self.streak += 1
            self.card = nxt
            self.refresh()
            await interaction.response.edit_message(
                embed=self.embed(f"Correct! The card was {card_label(nxt)}."), view=self
            )
        else:
            self.done = True
            self.stop()
            e = self.embed(f"The card was {card_label(nxt)}. You lost {fmt(self.bet, self.guild_id)}.")
            e.color = discord.Color.red()
            await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Higher", style=discord.ButtonStyle.primary)
    async def higher(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, True)

    @discord.ui.button(label="Lower", style=discord.ButtonStyle.primary)
    async def lower(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, False)

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success)
    async def cashout(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.done = True
        self.stop()
        await self.db.add(self.guild_id, self.user.id, self.pot)
        e = self.embed(f"You cashed out {fmt(self.pot, self.guild_id)} (profit {fmt(self.pot - self.bet, self.guild_id)}).")
        e.color = discord.Color.green()
        await interaction.response.edit_message(embed=e, view=None)

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        # Idle: bank the winnings if there are any, otherwise refund the bet
        await self.db.add(self.guild_id, self.user.id, self.pot)
        if self.message:
            await self.message.edit(embed=self.embed("Timed out. Your pot was paid out."), view=None)


# ---------- Russian roulette ----------

CHAMBERS = 6


class RussianRouletteView(OwnedView):
    """One bullet in six chambers. Every survived pull raises the payout. Cash out any time."""

    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user)
        self.db, self.guild_id, self.bet = db, guild_id, bet
        self.bullet = random.randint(1, CHAMBERS)
        self.pulls = 0
        self.cashout.disabled = True

    @property
    def pot(self) -> int:
        if not self.pulls:
            return 0
        return int(self.bet * HOUSE_EDGE * CHAMBERS / (CHAMBERS - self.pulls))

    def embed(self, note: str | None = None) -> discord.Embed:
        e = discord.Embed(title=f"Russian Roulette | bet {fmt(self.bet, self.guild_id)}")
        e.description = "🔫 " + "🟢" * self.pulls + "⚪" * (CHAMBERS - 1 - self.pulls)
        e.add_field(name="Cash out value", value=fmt(self.pot, self.guild_id))
        e.add_field(name="Next pull", value=f"{1}/{CHAMBERS - self.pulls} chance of the bullet")
        e.set_footer(text=note or "One bullet, six chambers. Pull the trigger or cash out.")
        return e

    async def pay_and_finish(self, interaction: discord.Interaction, note: str):
        self.done = True
        self.stop()
        await self.db.add(self.guild_id, self.user.id, self.pot)
        e = self.embed(note)
        e.color = discord.Color.green()
        await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Pull the trigger", style=discord.ButtonStyle.danger)
    async def pull(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.pulls += 1
        if self.pulls == self.bullet:
            self.done = True
            self.stop()
            e = discord.Embed(title="Russian Roulette", description=f"💥 **BANG!** You lost {fmt(self.bet, self.guild_id)}.")
            e.color = discord.Color.red()
            return await interaction.response.edit_message(embed=e, view=None)
        if self.pulls == CHAMBERS - 1:  # only one chamber left, and it must hold the bullet
            return await self.pay_and_finish(
                interaction, f"*click* You survived all five! Cashed out {fmt(self.pot, self.guild_id)}."
            )
        self.cashout.disabled = False
        await interaction.response.edit_message(embed=self.embed("*click* You survived."), view=self)

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success)
    async def cashout(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.pay_and_finish(interaction, f"You walked away with {fmt(self.pot, self.guild_id)}.")

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        await self.db.add(self.guild_id, self.user.id, self.pot if self.pulls else self.bet)
        if self.message:
            await self.message.edit(embed=self.embed("Timed out. Your bet was settled."), view=None)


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
}

DICE_RE = re.compile(r"^\s*(\d*)d(\d+)\s*([+-]\s*\d+)?\s*$", re.I)


# ---------- Cog ----------

SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(description="Bet on a coin flip (2x payout)")
    @app_commands.guild_only()
    @app_commands.choices(side=[app_commands.Choice(name="Heads", value="heads"),
                                app_commands.Choice(name="Tails", value="tails")])
    async def coinflip(self, interaction: discord.Interaction, bet: Bet, side: app_commands.Choice[str]):
        db, g, u = self.bot.db, interaction.guild_id, interaction.user.id
        if not await db.remove(g, u, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        result = random.choice(["heads", "tails"])
        if result == side.value:
            await db.add(g, u, bet * 2)
            msg = f"🪙 It's **{result}**! You won {fmt(bet, interaction.guild_id)}!"
        else:
            msg = f"🪙 It's **{result}**. You lost {fmt(bet, interaction.guild_id)}."
        await interaction.response.send_message(msg)

    @app_commands.command(name="slot-machine", description="Bet on the slot machine")
    @app_commands.guild_only()
    async def slot_machine(self, interaction: discord.Interaction, bet: Bet):
        db, g, u = self.bot.db, interaction.guild_id, interaction.user.id
        if not await db.remove(g, u, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
        if len(set(reels)) == 1:
            mult = 20 if reels[0] == "7️⃣" else 8
            text = "JACKPOT!" if mult == 20 else "Three of a kind!"
        elif len(set(reels)) == 2:
            mult, text = 1.5, "Two of a kind!"
        else:
            mult, text = 0, "No luck."
        payout = int(bet * mult)
        if payout:
            await db.add(g, u, payout)
        net = payout - bet
        outcome = f"You won {fmt(net, interaction.guild_id)}" if net > 0 else f"You lost {fmt(-net, interaction.guild_id)}"
        await interaction.response.send_message(f"🎰 | {' '.join(reels)} | 🎰\n**{text}** {outcome}.")

    @app_commands.command(description="Play a game of blackjack")
    @app_commands.guild_only()
    async def blackjack(self, interaction: discord.Interaction, bet: Bet):
        db, g = self.bot.db, interaction.guild_id
        if not await db.remove(g, interaction.user.id, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        view = BlackjackView(db, interaction.user, g, bet)
        if hand_value(view.player) == 21:  # natural blackjack, settle immediately
            return await interaction.response.send_message(embed=await view.settle())
        await interaction.response.send_message(embed=view.embed(), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="higher-lower", description="Play a game of higher or lower")
    @app_commands.guild_only()
    async def higher_lower(self, interaction: discord.Interaction, bet: Bet):
        db, g = self.bot.db, interaction.guild_id
        if not await db.remove(g, interaction.user.id, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        view = HigherLowerView(db, interaction.user, g, bet)
        await interaction.response.send_message(embed=view.embed(), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="russian-roulette", description="Play a game of russian roulette")
    @app_commands.guild_only()
    async def russian_roulette(self, interaction: discord.Interaction, bet: Bet):
        db, g = self.bot.db, interaction.guild_id
        if not await db.remove(g, interaction.user.id, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)
        view = RussianRouletteView(db, interaction.user, g, bet)
        await interaction.response.send_message(embed=view.embed(), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(description="Play a game of roulette")
    @app_commands.guild_only()
    @app_commands.describe(bet_on="What to bet on", number="Only needed when betting on a Number (0-36)")
    @app_commands.choices(bet_on=[
        app_commands.Choice(name="Red (2x)", value="red"),
        app_commands.Choice(name="Black (2x)", value="black"),
        app_commands.Choice(name="Even (2x)", value="even"),
        app_commands.Choice(name="Odd (2x)", value="odd"),
        app_commands.Choice(name="Low 1-18 (2x)", value="low"),
        app_commands.Choice(name="High 19-36 (2x)", value="high"),
        app_commands.Choice(name="Green 0 (36x)", value="green"),
        app_commands.Choice(name="A specific number (36x)", value="number"),
    ])
    async def roulette(self, interaction: discord.Interaction, bet: Bet,
                       bet_on: app_commands.Choice[str],
                       number: Optional[app_commands.Range[int, 0, 36]] = None):
        kind = bet_on.value
        if kind == "number" and number is None:
            return await interaction.response.send_message(
                "Fill in the `number` option (0-36) when betting on a number.", ephemeral=True
            )
        db, g, u = self.bot.db, interaction.guild_id, interaction.user.id
        if not await db.remove(g, u, bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=True)

        spin = random.randint(0, 36)
        wins, mult = ROULETTE_BETS[kind]
        label = f"number {number}" if kind == "number" else bet_on.name.split(" (")[0].lower()
        head = f"🎡 The ball lands on {COLOR_EMOJI[wheel_color(spin)]} **{spin}**."
        if wins(spin, number):
            await db.add(g, u, bet * mult)
            await interaction.response.send_message(f"{head}\nYour bet on {label} wins {fmt(bet * (mult - 1), interaction.guild_id)}!")
        else:
            await interaction.response.send_message(f"{head}\nYour bet on {label} loses {fmt(bet, interaction.guild_id)}.")

    @app_commands.command(description="Roll a dice or select a random option")
    @app_commands.describe(
        dice="Dice like d20, 2d6 or 3d8+2 (default d6)",
        options="Comma-separated options to pick from instead, e.g. pizza, sushi, tacos",
    )
    async def roll(self, interaction: discord.Interaction, dice: str = "d6", options: Optional[str] = None):
        if options:
            choices = [o.strip() for o in options.split(",") if o.strip()]
            if len(choices) < 2:
                return await interaction.response.send_message(
                    "Give me at least two options separated by commas.", ephemeral=True
                )
            pick = discord.utils.escape_markdown(random.choice(choices))
            return await interaction.response.send_message(
                f"🎲 I pick: **{pick}**", allowed_mentions=discord.AllowedMentions.none()
            )

        m = DICE_RE.match(dice)
        if not m:
            return await interaction.response.send_message(
                "Use dice notation like `d20`, `2d6` or `3d8+2`.", ephemeral=True
            )
        count, sides = int(m.group(1) or 1), int(m.group(2))
        mod = int((m.group(3) or "0").replace(" ", ""))
        if not (1 <= count <= 20 and 2 <= sides <= 1000):
            return await interaction.response.send_message(
                "Roll 1-20 dice with 2-1000 sides each.", ephemeral=True
            )
        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls) + mod
        mod_text = f"{mod:+d}" if mod else ""
        detail = f" ({', '.join(map(str, rolls))}{mod_text and ' ' + mod_text})" if count > 1 or mod else ""
        await interaction.response.send_message(f"🎲 {count}d{sides}{mod_text}: **{total}**{detail}")


async def setup(bot):
    await bot.add_cog(Games(bot))
