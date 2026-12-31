"""Four more head to head games. Each one is a challenge: the opponent accepts, both stakes are held, and the pot goes
to the winner (a tie gives the bets back). Dice and cards are instant. Odd or even and quick draw play out in a few
seconds, and quit / forcequit can end them early (the other player takes the pot)."""
import asyncio
import random

import discord
from discord.ext import commands

from activegames import MULTI_SECONDS, cancel_task, track, untrack
from casino_logic import card_text, dice_text, make_deck
from config import fmt
from cogs.pvp import ChallengeView, start_challenge
import bounty_market
from animation import play_result
from gamefmt import LIVE, LOSS, PUSH, WIN, card
from gauntlet import run_gauntlet
from lobby import NO_MENTIONS, GameLobby, closing_view
from utils import NO_FUNDS, Bet, game_cooldown

QUICK_DRAW_MIN, QUICK_DRAW_MAX = 3, 8    # seconds of waiting before DRAW appears
QUICK_DRAW_WINDOW = 10                    # seconds to press DRAW once it appears


def roll2d6() -> tuple[list[int], int]:
    dice = [random.randint(1, 6), random.randint(1, 6)]
    return dice, sum(dice)


async def pay_pot(db, guild_id: int, winner: discord.Member, bet: int, loser=None, game: str | None = None):
    await db.add(guild_id, winner.id, bet * 2)
    if loser is not None and game:
        await bounty_market.on_result(db, guild_id, winner.id, loser.id, game)


async def refund(db, guild_id: int, a: discord.Member, b: discord.Member, bet: int):
    await db.add(guild_id, a.id, bet)
    await db.add(guild_id, b.id, bet)


def result_embed(title: str, line: str, fields, pot: str, winner: bool) -> discord.Embed:
    return card(None, title, line, fields, f"Pot {pot}", WIN if winner else PUSH)


# ---------------------------------------------------------------- dice duel

class DiceDuelView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        g = self.guild_id
        d1, t1 = roll2d6()
        d2, t2 = roll2d6()
        fields = [(self.challenger.display_name, f"{dice_text(d1)} = **{t1}**"),
                  (self.opponent.display_name, f"{dice_text(d2)} = **{t2}**")]
        pot = fmt(self.bet * 2, g)
        if t1 == t2:
            await refund(self.db, g, self.challenger, self.opponent, self.bet)
            e = result_embed("🎲 Dice duel", "🤝 Tie! Bets returned.", fields, pot, False)
        else:
            winner = self.challenger if t1 > t2 else self.opponent
            await pay_pot(self.db, g, winner, self.bet, loser=self.opponent if winner is self.challenger else self.challenger, game="diceduel")
            e = result_embed("🎲 Dice duel", f"🏆 **{winner.display_name}** wins **{pot}**!", fields, pot, True)
        await play_result(interaction, interaction.message, e.title or "Result", e)


# ---------------------------------------------------------------- card duel

class CardDuelView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        g = self.guild_id
        deck = make_deck()
        c1, c2 = deck[0], deck[1]
        fields = [(self.challenger.display_name, card_text(c1)), (self.opponent.display_name, card_text(c2))]
        pot = fmt(self.bet * 2, g)
        if c1[0] == c2[0]:
            await refund(self.db, g, self.challenger, self.opponent, self.bet)
            e = result_embed("🃏 Card duel", "🤝 Same rank! Bets returned.", fields, pot, False)
        else:
            winner = self.challenger if c1[0] > c2[0] else self.opponent
            await pay_pot(self.db, g, winner, self.bet, loser=self.opponent if winner is self.challenger else self.challenger, game="carduel")
            e = result_embed("🃏 Card duel", f"🏆 **{winner.display_name}** wins **{pot}**!", fields, pot, True)
        await play_result(interaction, interaction.message, e.title or "Result", e)


# ---------------------------------------------------------------- odd or even

class PrivatePickView(discord.ui.View):
    """A player's private pick panel, sent as a message only they can see. Pick buttons on the shared game message
    would light up for the other player (Discord shows the clicked button), giving the pick away.
    options: (label, emoji or None, value) for each button. The value goes to play.pick(interaction, value)."""

    def __init__(self, play, options):
        super().__init__(timeout=MULTI_SECONDS)
        self.play = play
        for label, emoji, value in options:
            button = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary)
            button.callback = self._picker(value)
            self.add_item(button)

    def _picker(self, value):
        async def callback(interaction: discord.Interaction):
            await self.play.pick(interaction, value)
        return callback


async def open_pick_panel(play, interaction: discord.Interaction, options):
    """The shared message's one button: open the player's private panel, unless they already picked."""
    if interaction.user.id in play.choices:
        return await interaction.response.send_message("You already locked in your pick.", ephemeral=True)
    await interaction.response.send_message("Make your pick. Only you can see this.",
                                            view=PrivatePickView(play, options), ephemeral=True)


async def lock_in(play, interaction: discord.Interaction, choice, shown: str):
    """Record a pick made on a private panel, answer it there, and settle once both players have picked.
    The result then goes on the shared game message, not the private panel."""
    uid = interaction.user.id
    if play.done:
        return await interaction.response.edit_message(content="That round is already over.", view=None)
    if uid in play.choices:
        return await interaction.response.edit_message(content="You already locked in your pick.", view=None)
    play.choices[uid] = choice
    waiting = " Waiting for your opponent..." if len(play.choices) < 2 else ""
    await interaction.response.edit_message(content=f"You locked in **{shown}**.{waiting}", view=None)
    if len(play.choices) == 2:
        await play.settle()


ODD_EVEN_OPTIONS = [("Odd", "1️⃣", "odd"), ("Even", "2️⃣", "even")]
CLOSEST_OPTIONS = [(str(n), None, n) for n in range(1, 6)]


class OddEvenPlayView(discord.ui.View):
    """Both players secretly pick odd or even. Then 2d6 is rolled: the player whose pick matches the total wins."""

    game = "🔢 Odd or even"

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=MULTI_SECONDS)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.choices: dict[int, str] = {}
        self.message: discord.Message | None = None
        self.done = False
        for p in (p1, p2):
            track(guild_id, p.id, self)

    def stop(self):
        self.done = True
        for p in (self.p1, self.p2):
            untrack(self.guild_id, p.id, self)
        super().stop()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        return True

    async def pick(self, interaction: discord.Interaction, choice: str):
        await lock_in(self, interaction, choice, choice)

    async def settle(self, interaction: discord.Interaction | None = None, quitter: int | None = None):
        if self.done:
            return
        self.stop()
        pot = fmt(self.bet * 2, self.guild_id)
        winner = None          # None at the end means a draw: both bets go back
        if quitter is not None:
            winner = self.p2 if quitter == self.p1.id else self.p1
            loser = self.p1 if winner is self.p2 else self.p2
            e = result_embed(self.game, f"🚪 {loser.display_name} quit. 🏆 **{winner.display_name}** wins **{pot}**!",
                             [], pot, True)
        else:
            dice, total = roll2d6()
            parity = "odd" if total % 2 else "even"
            c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
            fields = [("Roll", f"{dice_text(dice)} = **{total}**"),
                      (self.p1.display_name, c1), (self.p2.display_name, c2)]
            if c1 == c2:
                e = result_embed(self.game, f"🤝 Both picked **{c1}**. Bets returned.", fields, pot, False)
            else:
                winner = self.p1 if c1 == parity else self.p2
                e = result_embed(self.game, f"🏆 It's **{parity}**! **{winner.display_name}** wins **{pot}**!",
                                 fields, pot, True)
        try:
            await self.show(interaction, e)
        finally:
            if winner is None:
                await refund(self.db, self.guild_id, self.p1, self.p2, self.bet)
            else:
                await pay_pot(self.db, self.guild_id, winner, self.bet, loser=self.p2 if winner is self.p1 else self.p1, game="oddeven")

    async def show(self, interaction, e):
        await play_result(interaction, self.message, e.title or "Result", e)

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        if self.done or quitter not in (self.p1.id, self.p2.id):
            return False
        await self.settle(quitter=quitter)
        return True

    @discord.ui.button(label="Choose your pick", emoji="🔢", style=discord.ButtonStyle.primary)
    async def choose(self, interaction: discord.Interaction, button: discord.ui.Button):
        await open_pick_panel(self, interaction, ODD_EVEN_OPTIONS)

    async def on_timeout(self):
        """Too slow: a random pick is made for whoever hasn't locked one in."""
        for p in (self.p1, self.p2):
            self.choices.setdefault(p.id, random.choice(["odd", "even"]))
        await self.settle()


class OddEvenChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        play = OddEvenPlayView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        e = card(None, "🔢 Odd or even", f"{self.challenger.mention} vs {self.opponent.mention}. Pick odd or even!",
                 [("Pot", fmt(self.bet * 2, self.guild_id))], color=LIVE)
        await interaction.response.edit_message(content=None, embed=e, view=play)
        play.message = interaction.message


# ---------------------------------------------------------------- quick draw

class QuickDrawView(discord.ui.View):
    """Wait for DRAW to appear, then press first. Pressing before it appears loses."""

    game = "🔫 Quick draw"

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=None)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.live = False
        self.done = False
        self.message: discord.Message | None = None
        self.tasks: list[asyncio.Task] = []
        for p in (p1, p2):
            track(guild_id, p.id, self)

    def stop(self):
        self.done = True
        for t in self.tasks:
            cancel_task(t)
        for p in (self.p1, self.p2):
            untrack(self.guild_id, p.id, self)
        super().stop()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        return True

    def other(self, uid: int) -> discord.Member:
        return self.p2 if uid == self.p1.id else self.p1

    def start_draw_timer(self):
        self.tasks.append(asyncio.create_task(self._wait_for_draw()))

    async def _wait_for_draw(self):
        try:
            await asyncio.sleep(random.uniform(QUICK_DRAW_MIN, QUICK_DRAW_MAX))
            if self.done:
                return
            self.live = True
            self.draw_button.label, self.draw_button.emoji = "DRAW!", "🔫"
            self.draw_button.style = discord.ButtonStyle.success
            if self.message:
                await self.message.edit(embed=self.embed("🔫 **DRAW!** Press it first!"), view=self)
            await asyncio.sleep(QUICK_DRAW_WINDOW)
            if not self.done:
                await self.finish_with(None, None, "⏱️ Nobody drew. Bets returned.", tie=True)
        except asyncio.CancelledError:
            pass

    def embed(self, line: str) -> discord.Embed:
        return card(None, self.game, line, [], f"Pot {fmt(self.bet * 2, self.guild_id)}", LIVE)

    async def finish_with(self, interaction, winner: discord.Member | None, line: str, tie: bool = False):
        if self.done:
            return
        self.stop()
        if tie:
            await refund(self.db, self.guild_id, self.p1, self.p2, self.bet)
            e = result_embed(self.game, line, [], fmt(self.bet * 2, self.guild_id), False)
        else:
            await pay_pot(self.db, self.guild_id, winner, self.bet, loser=self.other(winner.id), game="quickdraw")
            e = result_embed(self.game, line, [], fmt(self.bet * 2, self.guild_id), True)
        await play_result(interaction, self.message, e.title or "Result", e)

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        if self.done or quitter not in (self.p1.id, self.p2.id):
            return False
        loser = self.p1 if quitter == self.p1.id else self.p2
        winner = self.other(quitter)
        await self.finish_with(None, winner, f"🚪 {loser.display_name} quit. 🏆 **{winner.display_name}** wins!")
        return True

    @discord.ui.button(label="Wait…", emoji="⏳", style=discord.ButtonStyle.secondary)
    async def draw_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return await interaction.response.send_message("Too late.", ephemeral=True)
        uid = interaction.user.id
        if not self.live:
            loser = interaction.user
            await self.finish_with(interaction, self.other(uid),
                                   f"💥 **{loser.display_name}** drew too early and loses!")
            return
        await self.finish_with(interaction, interaction.user, f"🏆 **{interaction.user.display_name}** drew first and wins!")


class QuickDrawChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        view = QuickDrawView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        await interaction.response.edit_message(content=None, embed=view.embed("🔫 Get ready… wait for DRAW."),
                                                view=view)
        view.message = interaction.message
        view.start_draw_timer()


# ---------------------------------------------------------------- nim

class NimView(discord.ui.View):
    """15 sticks, take 1 to 3 on your turn. Whoever takes the last stick loses. Quit or a timeout does the same."""

    game = "🪵 Nim"

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=MULTI_SECONDS)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.turn = p1
        self.sticks = 15
        self.done = False
        self.message: discord.Message | None = None
        for p in (p1, p2):
            track(guild_id, p.id, self)
        self.refresh()

    def stop(self):
        self.done = True
        for p in (self.p1, self.p2):
            untrack(self.guild_id, p.id, self)
        super().stop()

    def other(self, member: discord.Member) -> discord.Member:
        return self.p2 if member.id == self.p1.id else self.p1

    def refresh(self):
        self.take1.disabled = self.sticks < 1
        self.take2.disabled = self.sticks < 2
        self.take3.disabled = self.sticks < 3

    def embed(self, line: str) -> discord.Embed:

        return card(None, self.game, line, [("Sticks left", str(self.sticks)), ("Turn", self.turn.display_name)],
                    f"Pot {fmt(self.bet * 2, self.guild_id)} • last stick loses", LIVE)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        if interaction.user.id != self.turn.id:
            await interaction.response.send_message("Not your turn.", ephemeral=True)
            return False
        return True

    async def take(self, interaction, n: int):
        if self.done:
            if interaction:
                await interaction.response.send_message("This game is over.", ephemeral=True)
            return
        mover = self.turn
        self.sticks -= n
        if self.sticks == 0:
            winner = self.other(mover)
            await self.settle(interaction, winner, f"💀 **{mover.display_name}** took the last stick and loses.")
            return
        self.turn = self.other(mover)
        self.refresh()
        line = f"**{mover.display_name}** took {n}. **{self.turn.display_name}**'s turn."
        if interaction:
            await interaction.response.edit_message(embed=self.embed(line), view=self)
        elif self.message:
            await self.message.edit(embed=self.embed(line), view=self)

    async def settle(self, interaction, winner: discord.Member, line: str):
        if self.done:
            return
        self.stop()
        pot = fmt(self.bet * 2, self.guild_id)
        e = result_embed(self.game, f"{line}\n🏆 **{winner.display_name}** wins **{pot}**!", [], pot, True)
        try:
            # Show the result first so Discord gets its answer in time; the payout follows
            await play_result(interaction, self.message, e.title or "Result", e)
        finally:
            await pay_pot(self.db, self.guild_id, winner, self.bet, loser=self.p2 if winner is self.p1 else self.p1, game="nim")

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        if self.done or quitter not in (self.p1.id, self.p2.id):
            return False
        loser = self.p1 if quitter == self.p1.id else self.p2
        await self.settle(None, self.other(loser), f"🚪 **{loser.display_name}** quit.")
        return True

    @discord.ui.button(label="Take 1", style=discord.ButtonStyle.secondary)
    async def take1(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.take(interaction, 1)

    @discord.ui.button(label="Take 2", style=discord.ButtonStyle.secondary)
    async def take2(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.take(interaction, 2)

    @discord.ui.button(label="Take 3", style=discord.ButtonStyle.secondary)
    async def take3(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.take(interaction, 3)

    async def on_timeout(self):
        """Too slow: a random legal take is made for them. Discord never listens to a view again once it has timed out,
        so the rest of the game carries on in a fresh one."""
        if self.done:
            return
        self.stop()
        fresh = NimView(self.db, self.guild_id, self.p1, self.p2, self.bet)
        fresh.turn, fresh.sticks, fresh.message = self.turn, self.sticks, self.message
        try:
            await fresh.take(None, random.randint(1, min(3, fresh.sticks)))
        except discord.HTTPException:       # the game message is gone, so nobody can play on
            if not fresh.done:
                fresh.stop()
                await refund(self.db, self.guild_id, self.p1, self.p2, self.bet)


class NimChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        view = NimView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        await interaction.response.edit_message(content=None, embed=view.embed(
            f"**{self.challenger.display_name}** starts. Take 1 to 3 sticks."), view=view)
        view.message = interaction.message


# ---------------------------------------------------------------- closest to the target

class ClosestPlayView(discord.ui.View):
    """Both secretly pick a number from 1 to 5. Then a target from 1 to 5 is rolled: the closer pick wins.
    A draw (same pick, or the same distance) returns the bets."""

    game = "🎯 Closest"

    def __init__(self, db, guild_id: int, p1: discord.Member, p2: discord.Member, bet: int):
        super().__init__(timeout=MULTI_SECONDS)
        self.db, self.guild_id, self.p1, self.p2, self.bet = db, guild_id, p1, p2, bet
        self.choices: dict[int, int] = {}
        self.message: discord.Message | None = None
        self.done = False
        for p in (p1, p2):
            track(guild_id, p.id, self)

    def stop(self):
        self.done = True
        for p in (self.p1, self.p2):
            untrack(self.guild_id, p.id, self)
        super().stop()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("You're not in this match.", ephemeral=True)
            return False
        return True

    async def pick(self, interaction, n: int):
        await lock_in(self, interaction, n, str(n))

    async def settle(self, interaction=None, quitter: int | None = None):
        if self.done:
            return
        self.stop()
        pot = fmt(self.bet * 2, self.guild_id)
        winner = None          # None at the end means a draw: both bets go back
        if quitter is not None:
            loser = self.p1 if quitter == self.p1.id else self.p2
            winner = self.p2 if loser is self.p1 else self.p1
            e = result_embed(self.game, f"🚪 {loser.display_name} quit. 🏆 **{winner.display_name}** wins **{pot}**!",
                             [], pot, True)
        else:
            target = random.randint(1, 5)
            c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
            d1, d2 = abs(c1 - target), abs(c2 - target)
            fields = [("Target", str(target)), (self.p1.display_name, str(c1)), (self.p2.display_name, str(c2))]
            if d1 == d2:
                e = result_embed(self.game, "🤝 Equally close! Bets returned.", fields, pot, False)
            else:
                winner = self.p1 if d1 < d2 else self.p2
                e = result_embed(self.game, f"🏆 **{winner.display_name}** was closest and wins **{pot}**!",
                                 fields, pot, True)
        try:
            await play_result(interaction, self.message, e.title or "Result", e)
        finally:
            if winner is None:
                await refund(self.db, self.guild_id, self.p1, self.p2, self.bet)
            else:
                await pay_pot(self.db, self.guild_id, winner, self.bet, loser=self.p2 if winner is self.p1 else self.p1, game="closest")

    async def abort(self, reason: str = "Game aborted.", quitter: int | None = None) -> bool:
        if self.done or quitter not in (self.p1.id, self.p2.id):
            return False
        await self.settle(quitter=quitter)
        return True

    @discord.ui.button(label="Choose your pick", emoji="🎯", style=discord.ButtonStyle.primary)
    async def choose(self, interaction: discord.Interaction, button: discord.ui.Button):
        await open_pick_panel(self, interaction, CLOSEST_OPTIONS)

    async def on_timeout(self):
        for p in (self.p1, self.p2):
            self.choices.setdefault(p.id, random.randint(1, 5))
        await self.settle()


class ClosestChallengeView(ChallengeView):
    async def start(self, interaction: discord.Interaction):
        play = ClosestPlayView(self.db, self.guild_id, self.challenger, self.opponent, self.bet)
        e = card(None, "🎯 Closest", f"{self.challenger.mention} vs {self.opponent.mention}. Pick 1 to 5, closest to the target wins!",
                 [("Pot", fmt(self.bet * 2, self.guild_id))], color=LIVE)
        await interaction.response.edit_message(content=None, embed=e, view=play)
        play.message = interaction.message


# ---------------------------------------------------------------- cog

class PvPGames(commands.Cog):
    @commands.command(name="resend")       # prefix only: Discord caps slash commands at 100, and that cap is full
    @commands.guild_only()
    async def resend(self, ctx: commands.Context):
        from activegames import resend_for
        count = await resend_for(self.bot, ctx.guild.id, ctx.author.id)
        if count:
            await ctx.send(f"Re-posted {count} game message(s).", ephemeral=True)
        else:
            await ctx.send("You don't have an unfinished game.", ephemeral=True)

    def __init__(self, bot):
        self.bot = bot

    async def challenge(self, ctx: commands.Context, user: discord.Member, bet: int, view_cls, text: str):
        await start_challenge(self.bot, ctx, user, bet, view_cls, text)

    @commands.hybrid_command(name="diceduel", description="Each rolls 2d6, the higher total wins the pot")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_dice(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, DiceDuelView, "🎲 **Dice duel!**")

    @commands.hybrid_command(name="carduel", description="Each draws a card, the higher rank wins the pot")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_cards(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, CardDuelView, "🃏 **Card duel!**")

    @commands.hybrid_command(name="oddeven", description="Pick odd or even, then 2d6 decides")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_oddeven(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, OddEvenChallengeView, "🔢 **Odd or even!**")

    @commands.hybrid_command(name="nim", description="Take 1 to 3 sticks each turn. Whoever takes the last stick loses")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_nim(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, NimChallengeView, "🪵 **Nim!**")

    @commands.hybrid_command(name="closest", description="Both pick 1 to 5, the pick closest to a hidden target wins")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_closest(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, ClosestChallengeView, "🎯 **Closest!**")

    @commands.hybrid_command(name="gauntlet", description="One player is the boss with double stats. Everyone else fights them at once, then the survivors fight")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_gauntlet(self, ctx: commands.Context, bet: Bet):
        if await self.bot.db.balance(ctx.guild.id, ctx.author.id) < bet:
            ctx.bot.cooldowns.reset(ctx)
            return await ctx.send(NO_FUNDS, ephemeral=True)
        view = GameLobby(ctx, "PvP gauntlet", bet, min_players=3, solo_ok=False)
        view.message = await ctx.send(view=view, allowed_mentions=NO_MENTIONS)
        await view.wait()
        view.release()
        if view.mode == "cancel":
            for p in view.players:
                self.bot.cooldowns.give_back(ctx.guild.id, p.id, ctx.command)
            try:
                await view.message.edit(view=closing_view("## 👑 PvP gauntlet\n❌ Cancelled.", LOSS))
            except discord.HTTPException:
                pass
            return
        players = view.players
        try:
            await view.message.edit(view=closing_view(f"## 👑 PvP gauntlet\n▶️ Starting with {len(players)} players.", LIVE),
                                    allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            pass
        await run_gauntlet(self.bot, ctx, bet, players)

    @commands.hybrid_command(name="quickdraw", description="Wait for DRAW, then press first. Early presses lose")
    @commands.guild_only()
    @game_cooldown()
    async def pvp_quickdraw(self, ctx: commands.Context, user: discord.Member, bet: Bet):
        await self.challenge(ctx, user, bet, QuickDrawChallengeView, "🔫 **Quick draw!**")


async def setup(bot):
    await bot.add_cog(PvPGames(bot))
