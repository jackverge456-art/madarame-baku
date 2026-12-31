import asyncio
import logging
import random
from typing import Optional

import discord
from discord.ext import commands

from casino_logic import (CRASH_CAP, MINES_TILES, card_text, make_deck, mines_multiplier, payout,
                          red_dog_odds, rise_point, scratch_card, SCRATCH_PRIZES)
from casino_utils import OwnedView, outcome, pay, take_bet
from config import house_edge, fmt
from utils import NO_FUNDS, Bet, game_cooldown, group_help
from animation import dice_frames, intro, swap
from gamefmt import LIVE, LOSS, WIN, card, shade
from lobby import lobby
from lobby_pot import play_shared_pot

DIE =["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]


# ---------- High-low dice ----------

class HighLowDiceView(OwnedView):
    game = "🎲 High-low dice"

    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user)
        self.db, self.g, self.bet = db, guild_id, bet
        self.first = random.randint(1, 6)
        self.hi_chance, self.lo_chance = (6 - self.first) / 6, (self.first - 1) / 6
        self.hi_mult = house_edge() / self.hi_chance if self.hi_chance else 0
        self.lo_mult = house_edge() / self.lo_chance if self.lo_chance else 0
        self.higher.disabled, self.lower.disabled = not self.hi_chance, not self.lo_chance
        self.higher.label = "Higher"
        self.lower.label = "Lower"

    def embed(self, line: str | None = None, second: int | None = None, color=None) -> discord.Embed:
        fields = [("First roll", DIE[self.first - 1]), ("Second roll", DIE[second - 1] if second else "❔")]
        return card(self.user, "🎲 High-low dice", line, fields, f"Bet {fmt(self.bet, self.g)}", color or LIVE)

    async def guess(self, interaction: discord.Interaction, higher: bool):
        self.done = True
        self.stop()
        second = random.randint(1, 6)
        win = second > self.first if higher else second < self.first
        ret = payout(self.bet, self.hi_mult if higher else self.lo_mult) if win else 0
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, self.bet, ret), second, shade(ret - self.bet))
        await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Higher", style=discord.ButtonStyle.primary)
    async def higher(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, True)

    @discord.ui.button(label="Lower", style=discord.ButtonStyle.primary)
    async def lower(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.guess(interaction, False)


# ---------- Mines ----------

HIDDEN_TILE = "⬛"   # an unopened tile

class MinesView(OwnedView):
    """4 rows of 5 tiles. Safe tiles raise the multiplier, a mine ends the round."""
    game = "💣 Mines"

    def __init__(self, db, user, guild_id: int, bet: int, mines: int):
        super().__init__(user, timeout=120)
        self.db, self.g, self.bet, self.mines = db, guild_id, bet, mines
        self.mine_tiles = set(random.sample(range(MINES_TILES), mines))
        self.safe: set[int] = set()
        self.tiles: list[discord.ui.Button] = []
        for i in range(MINES_TILES):
            # Every tile shows one emoji and no text, so all 20 are the same size on mobile. A blank label next to
            # emoji tiles made Discord's mobile app draw the rows at different widths.
            btn = discord.ui.Button(emoji=HIDDEN_TILE, style=discord.ButtonStyle.secondary, row=i // 5)
            btn.callback = self.tile_callback(i)
            self.tiles.append(btn)
            self.add_item(btn)
        self.cash = discord.ui.Button(label="Cash out", style=discord.ButtonStyle.success, row=4, disabled=True)
        self.cash.callback = self.cash_callback
        self.add_item(self.cash)

    @property
    def mult(self) -> float:
        return mines_multiplier(self.mines, len(self.safe))

    @property
    def pot(self) -> int:
        return payout(self.bet, self.mult) if self.safe else self.bet

    def embed(self, line: str | None = None, color=None) -> discord.Embed:
        fields = [("Mines", str(self.mines)), ("Cash out", fmt(self.pot, self.g))]
        return card(self.user, "💣 Mines", line, fields, f"Bet {fmt(self.bet, self.g)}", color or LIVE)

    def reveal_board(self):
        for i, btn in enumerate(self.tiles):
            btn.disabled = True
            if i in self.mine_tiles:
                btn.label, btn.emoji = None, "💣"
        self.cash.disabled = True

    async def finish(self, interaction: discord.Interaction | None, ret: int, footer: str, color):
        self.done = True
        self.stop()
        await pay(self.db, self.g, self.user.id, ret)
        self.reveal_board()
        e = self.embed(footer, color)
        if interaction:
            await interaction.response.edit_message(embed=e, view=self)
        elif self.message:
            await self.message.edit(embed=e, view=self)

    def tile_callback(self, i: int):
        async def callback(interaction: discord.Interaction):
            if self.done:
                return
            btn = self.tiles[i]
            if i in self.mine_tiles:
                btn.style = discord.ButtonStyle.danger
                await self.finish(interaction, 0, f"❌ 💣 **Boom!** You lost **{fmt(self.bet, self.g)}**.", LOSS)
                return
            self.safe.add(i)
            btn.label, btn.emoji, btn.disabled, btn.style = None, "💎", True, discord.ButtonStyle.success
            self.cash.disabled = False
            self.cash.label = "Cash out"
            if len(self.safe) == MINES_TILES - self.mines:
                await self.finish(interaction, self.pot, f"✅ Cleared the board! Won **{fmt(self.pot - self.bet, self.g)}**!", WIN)
            else:
                await interaction.response.edit_message(embed=self.embed(), view=self)
        return callback

    async def cash_callback(self, interaction: discord.Interaction):
        if self.done:
            return
        await self.finish(interaction, self.pot, outcome(self.g, self.bet, self.pot), shade(self.pot - self.bet))


# ---------- Crash ----------

TICK_SECONDS = 1.5
GROWTH_PER_TICK = 1.15


class CrashView(OwnedView):
    game = "📈 Crash"

    def __init__(self, db, user, guild_id: int, bet: int, auto: float | None):
        super().__init__(user, timeout=None)
        self.db, self.g, self.bet, self.auto = db, guild_id, bet, auto
        self.mult = 1.0
        self.cashout.disabled = True    # can't cash out at 1.00x
        self._push_task: asyncio.Task | None = None    # the edit in flight, if any

    def embed(self, line: str | None = None, color=None) -> discord.Embed:
        fields = [("Cash out", fmt(payout(self.bet, self.mult), self.g))] + (
            [("Auto", f"{self.auto:.2f}x")] if self.auto else [])
        return card(self.user, "📈 Crash", line or f"🚀 **{self.mult:.2f}x**", fields, f"Bet {fmt(self.bet, self.g)}",
                    color or LIVE)

    async def _edit(self, **kwargs):
        """Edit the game message. A failed edit (message deleted, Discord hiccup) must not stop the game."""
        if self.message is None:
            return
        try:
            await self.message.edit(**kwargs)
        except discord.HTTPException:
            logging.warning("Crash: could not update the game message", exc_info=True)

    def _push(self):
        """Refresh the screen in the background. Only one refresh runs at a time, and a tick skips the refresh if the
        previous one is still going, so slow edits never hold up the multiplier."""
        if self._push_task is None or self._push_task.done():
            self._push_task = asyncio.create_task(self._edit(embed=self.embed(), view=self))

    async def _settle(self):
        """Wait for a refresh still in flight, so a final message can't be overwritten by a stale one."""
        if self._push_task is not None and not self._push_task.done():
            try:
                await self._push_task
            except Exception:
                pass

    async def run(self, point: float):
        # The multiplier follows the clock, not the number of edits, so a slow message edit can't stretch the round.
        loop = asyncio.get_running_loop()
        start = loop.time()
        while True:
            await asyncio.sleep(TICK_SECONDS)
            if self.done:
                return
            tick = int((loop.time() - start) / TICK_SECONDS)
            m = round(GROWTH_PER_TICK ** tick, 2)
            # The multiplier moves in steps (4.65x -> 5.35x), so one step can pass both the auto target and the crash
            # point. A target below the crash point was reached first, so it pays out at the target.
            # A round that reaches the cap hasn't crashed before it, so a target set at the cap pays too.
            reached = self.auto and (self.auto < point or self.auto == point == CRASH_CAP)
            if reached and m >= self.auto:
                self.mult = self.auto
                return await self.cash(None)
            if m >= point:
                self.done = True
                self.stop()
                self.mult = point
                self.cashout.disabled = True
                e = self.embed(f"❌ 📉 Crashed at **{point:.2f}x**. You lost **{fmt(self.bet, self.g)}**.", LOSS)
                await self._settle()
                return await self._edit(embed=e, view=None)
            self.mult = m
            self.cashout.disabled = False
            self._push()

    async def cash(self, interaction: discord.Interaction | None):
        if self.done:
            # the game already ended (e.g. it crashed a moment ago): still answer, so Discord doesn't report a failure
            if interaction is not None:
                await interaction.response.send_message("That round is already over.", ephemeral=True)
            return
        self.done = True
        self.stop()
        if interaction is not None:
            # acknowledge the click first: Discord allows about 3 seconds, and the payment below can take longer
            await interaction.response.defer()
        ret = payout(self.bet, self.mult)
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, self.bet, ret).replace("You won", "Cashed out and won"), WIN)
        await self._settle()
        if interaction is not None:
            try:
                await interaction.edit_original_response(embed=e, view=None)
            except discord.HTTPException:
                logging.warning("Crash: could not show the cash out", exc_info=True)
        else:
            await self._edit(embed=e, view=None)

    @discord.ui.button(label="Cash out", style=discord.ButtonStyle.success)
    async def cashout(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cash(interaction)


# ---------- Scratch card ----------

class ScratchView(OwnedView):
    """Nine hidden cells. Three of the same symbol wins that symbol's prize."""
    game = "🎟️ Scratch card"

    def __init__(self, db, user, guild_id: int, bet: int):
        super().__init__(user, timeout=90)
        self.db, self.g, self.bet = db, guild_id, bet
        self.cells, self.win_symbol, self.win_mult = scratch_card()
        self.shown: set[int] = set()
        self.buttons: list[discord.ui.Button] = []
        for i in range(9):
            btn = discord.ui.Button(label="?", style=discord.ButtonStyle.primary, row=i // 3)
            btn.callback = self.cell_callback(i)
            self.buttons.append(btn)
            self.add_item(btn)
        self.reveal_all = discord.ui.Button(label="Reveal all", style=discord.ButtonStyle.secondary, row=3)
        self.reveal_all.callback = self.reveal_all_callback
        self.add_item(self.reveal_all)

    def embed(self, line: str | None = None, color=None) -> discord.Embed:
        fields = [("Scratched", f"{len(self.shown)}/9")]
        return card(self.user, "🎟️ Scratch card", line, fields, f"Bet {fmt(self.bet, self.g)}", color or LIVE)

    def show(self, i: int):
        btn = self.buttons[i]
        btn.label, btn.emoji, btn.disabled = None, self.cells[i], True
        btn.style = discord.ButtonStyle.secondary
        self.shown.add(i)

    async def finish(self, interaction: discord.Interaction | None):
        self.done = True
        self.stop()
        for i in range(9):
            self.show(i)
            if self.win_symbol and self.cells[i] == self.win_symbol:
                self.buttons[i].style = discord.ButtonStyle.success
        self.reveal_all.disabled = True
        ret = payout(self.bet, self.win_mult)
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, self.bet, ret), shade(ret - self.bet))
        e.add_field(name="Match", value=f"{self.win_symbol}{self.win_symbol}{self.win_symbol}" if self.win_symbol else "None")
        if interaction:
            await interaction.response.edit_message(embed=e, view=self)
        elif self.message:
            await self.message.edit(embed=e, view=self)

    def cell_callback(self, i: int):
        async def callback(interaction: discord.Interaction):
            if self.done:
                return
            self.show(i)
            if len(self.shown) == 9:
                await self.finish(interaction)
            else:
                await interaction.response.edit_message(embed=self.embed(), view=self)
        return callback

    async def reveal_all_callback(self, interaction: discord.Interaction):
        if not self.done:
            await self.finish(interaction)


# ---------- War ----------

class WarView(OwnedView):
    """Tie: go to war (match your bet, win = +1x bet, lose = -2x bet) or surrender (lose half)."""
    game = "⚔️ War"
    one_at_a_time = True        # a double click must not take the second bet twice

    def __init__(self, db, user, guild_id: int, bet: int, deck, p_card, d_card):
        super().__init__(user)
        self.db, self.g, self.bet, self.deck = db, guild_id, bet, deck
        self.p_card, self.d_card = p_card, d_card

    def embed(self, line: str | None = None, color=None, war=None) -> discord.Embed:
        fields = [("You", card_text(self.p_card)), ("Dealer", card_text(self.d_card))]
        if war:
            fields += [("Your war card", card_text(war[0])), ("Dealer war card", card_text(war[1]))]
        return card(self.user, "⚔️ War", line, fields, f"Bet {fmt(self.bet, self.g)}", color or LIVE)

    @discord.ui.button(label="Go to war", style=discord.ButtonStyle.danger)
    async def war(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.db.remove(self.g, self.user.id, self.bet):
            return await interaction.response.send_message(NO_FUNDS, ephemeral=False)
        if self.done:       # quit or timed out while the bet was being taken
            return await self.db.add(self.g, self.user.id, self.bet)
        self.done = True
        self.stop()
        for _ in range(3):
            self.deck.pop()      # burn three cards
        p2, d2 = self.deck.pop(), self.deck.pop()
        win = p2[0] >= d2[0]     # a tie in the war also wins
        ret = payout(self.bet, 3) if win else 0     # ante pushes and the raise pays 1:1, or both are lost
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, self.bet * 2, ret), shade(ret - self.bet * 2), (p2, d2))
        await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Surrender", style=discord.ButtonStyle.secondary)
    async def surrender(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.resolve_surrender(interaction)

    async def resolve_surrender(self, interaction: discord.Interaction | None):
        self.done = True
        self.stop()
        ret = self.bet // 2
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, self.bet, ret), LOSS)
        if interaction:
            await interaction.response.edit_message(embed=e, view=None)
        elif self.message:
            await self.message.edit(embed=e, view=None)


# ---------- Red dog ----------

class RedDogView(OwnedView):
    game = "🐶 Red dog"
    one_at_a_time = True        # a double click must not take the raise twice

    def __init__(self, db, user, guild_id: int, bet: int, deck, lo, hi):
        super().__init__(user)
        self.db, self.g, self.bet, self.deck = db, guild_id, bet, deck
        self.lo, self.hi = lo, hi
        self.spread = hi[0] - lo[0] - 1
        self.odds = red_dog_odds(self.spread)

    def embed(self, line: str | None = None, color=None, third=None) -> discord.Embed:
        fields = [("Cards", f"{card_text(self.lo)} {card_text(self.hi)}"), ("Spread", f"{self.spread} ({self.odds}:1)")]
        if third:
            fields.append(("Third card", card_text(third)))
        return card(self.user, "🐶 Red dog", line, fields, f"Bet {fmt(self.bet, self.g)}", color or LIVE)

    async def play(self, interaction: discord.Interaction, raised: bool):
        stake = self.bet
        if raised:
            if not await self.db.remove(self.g, self.user.id, self.bet):
                return await interaction.response.send_message(NO_FUNDS, ephemeral=False)
            if self.done:       # quit or timed out while the raise was being taken
                return await self.db.add(self.g, self.user.id, self.bet)
            stake = self.bet * 2
        await self.resolve(interaction, stake)

    async def resolve(self, interaction: discord.Interaction | None, stake: int):
        self.done = True
        self.stop()
        third = self.deck.pop()
        win = self.lo[0] < third[0] < self.hi[0]
        ret = payout(stake, self.odds + 1) if win else 0
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, stake, ret), shade(ret - stake), third)
        if interaction:
            await interaction.response.edit_message(embed=e, view=None)
        elif self.message:
            await self.message.edit(embed=e, view=None)

    @discord.ui.button(label="Draw", style=discord.ButtonStyle.primary)
    async def draw(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play(interaction, False)

    @discord.ui.button(label="Raise (double bet) & draw", style=discord.ButtonStyle.danger)
    async def raise_bet(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.play(interaction, True)


# ---------- Cog ----------

class Arcade(commands.Cog):
    """Games you play with buttons."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="high", description="High games")
    @commands.guild_only()
    async def high(self, ctx: commands.Context):
        await group_help(ctx)

    @high.group(name="low", description="High low")
    @commands.guild_only()
    async def high_low(self, ctx: commands.Context):
        await group_help(ctx)

    @high_low.command(name="dice", description="See one die, then guess if the next roll is higher or lower")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def high_low_dice(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        view = HighLowDiceView(self.bot.db, ctx.author, ctx.guild.id, bet)
        msg = await intro(ctx, "🎲 High-low dice", dice_frames(1))
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_command(description="Reveal safe tiles to raise your multiplier. Hit a mine and lose")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def mines(self, ctx: commands.Context, bet: Bet, mines: commands.Range[int, 1, 10] = 3, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        view = MinesView(self.bot.db, ctx.author, ctx.guild.id, bet, mines)
        msg = await intro(ctx, "💣 Mines", ["💣 Laying mines…"])
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_command(description="Watch the multiplier climb and cash out before it crashes")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def crash(self, ctx: commands.Context, bet: Bet,
                    auto_cashout: Optional[commands.Range[float, 1.01, CRASH_CAP]] = None, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        view = CrashView(self.bot.db, ctx.author, ctx.guild.id, bet, round(auto_cashout, 2) if auto_cashout else None)
        view.message = await ctx.send(embed=view.embed(), view=view)
        await view.run(rise_point(CRASH_CAP))

    @commands.hybrid_command(description="Scratch a card and match three symbols to win")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def scratch(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        view = ScratchView(self.bot.db, ctx.author, ctx.guild.id, bet)
        msg = await intro(ctx, "🎟️ Scratch card", ["🎟️ Printing…"])
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)

    @commands.hybrid_command(description="Draw a card against the dealer. Ties go to war")
    @commands.guild_only()
    @game_cooldown()
    @lobby(shared=True)
    async def war(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        players = getattr(ctx, "lobby_players", None)
        if players and len(players) > 1:       # a lobby: everyone draws one card, the highest takes the pot (ties split)
            deck = make_deck()
            drawn = {p: deck.pop() for p in players}
            return await play_shared_pot(ctx, self.bot, players, bet, "⚔️ War (shared pot)", drawn,
                                         {p: c[0] for p, c in drawn.items()}, card_text, ["⚔️ Drawing…"])
        if not await take_bet(self.bot, ctx, bet):
            return
        g, u = ctx.guild.id, ctx.author.id
        deck = make_deck()
        p, d = deck.pop(), deck.pop()
        view = WarView(self.bot.db, ctx.author, g, bet, deck, p, d)
        msg = await intro(ctx, "⚔️ War", ["⚔️ Drawing…"])
        if p[0] == d[0]:
            view.message = await swap(ctx, msg, embed=view.embed("🤝 Tie!"), view=view)
            return
        ret = payout(bet, 2) if p[0] > d[0] else 0
        await pay(self.bot.db, g, u, ret)
        await swap(ctx, msg, embed=view.embed(outcome(g, bet, ret), shade(ret - bet)))

    @commands.hybrid_group(name="red", description="Red games")
    @commands.guild_only()
    async def red(self, ctx: commands.Context):
        await group_help(ctx)

    @red.command(name="dog", description="Bet that a third card lands between two cards. Wider spread, lower payout")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def red_dog(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        g, u = ctx.guild.id, ctx.author.id
        deck = make_deck()
        lo, hi = sorted((deck.pop(), deck.pop()), key=lambda c: c[0])
        view = RedDogView(self.bot.db, ctx.author, g, bet, deck, lo, hi)
        msg = await intro(ctx, "🐕 Red dog", ["🐕 Dealing…"])
        if lo[0] == hi[0]:       # a pair: third card decides, matching it pays 11:1, anything else pushes
            third = deck.pop()
            ret = payout(bet, 12) if third[0] == lo[0] else bet
            view.spread, view.odds = -1, 11
            await pay(self.bot.db, g, u, ret)
            e = view.embed(outcome(g, bet, ret), shade(ret - bet), third)
            e.set_field_at(1, name="Spread", value="Pair (11:1)", inline=True)
            return await swap(ctx, msg, embed=e)
        if view.spread == 0:     # consecutive cards: nothing can land between them
            await pay(self.bot.db, g, u, bet)
            return await swap(ctx, msg, embed=view.embed(outcome(g, bet, bet), shade(0)))
        view.message = await swap(ctx, msg, embed=view.embed(), view=view)


async def setup(bot):
    await bot.add_cog(Arcade(bot))
