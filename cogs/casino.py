import random
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from casino_logic import (KENO_DRAWN, KENO_POOL, KENO_TABLES, MIN_MULTIPLIER, PAIR_PLUS_RETURN, PLINKO_ROWS,
                          PLINKO_TABLES, TCP_DEALER_RETURN, TCP_NAMES, WHEEL,
                          baccarat_return, baccarat_round, bac_total, cards_text, classify_dice, dice_text,
                          guess_multiplier, make_deck, over_under_multiplier, parse_guess, parse_keno_picks,
                          payout, plinko_drop, poker_dice_multiplier, rise_point, sic_bo_return, tcp_rank,
                          wheel_label)
from casino_utils import OwnedView, outcome, pay, take_bet
from config import fmt
from gamefmt import LIVE, card, shade
from utils import Bet, game_cooldown, group_help
from animation import dice_frames, intro, reveal, swap
from lobby import lobby
from lobby_pot import play_shared_pot


ANTE_BONUS = {3: 1, 4: 4, 5: 5}   # straight 1:1, three of a kind 4:1, straight flush 5:1 (paid whenever you play)
# Poker dice hands, weakest first. A lobby of players ranks their rolls by this.
POKER_HAND_ORDER = ["nothing", "pair", "two-pair", "three-kind", "straight", "full-house", "four-kind", "five-kind"]


class ThreeCardView(OwnedView):
    """Ante and play: see your hand, then match your ante to play or fold. The dealer needs Queen high to qualify."""
    game = "🃏 Three card poker"
    one_at_a_time = True        # a double click must not take the play bet twice

    def __init__(self, db, user, guild_id: int, bet: int, player, dealer):
        super().__init__(user)
        self.db, self.g, self.bet, self.player, self.dealer = db, guild_id, bet, player, dealer
        self.p_rank = tcp_rank(player)

    def embed(self, line: str | None = None, color=None, show_dealer: bool = False, note: str | None = None) -> discord.Embed:
        fields = [("You", f"{cards_text(self.player)}\n**{TCP_NAMES[self.p_rank[0]]}**"),
                  ("Dealer", f"{cards_text(self.dealer)}\n**{TCP_NAMES[tcp_rank(self.dealer)[0]]}**"
                   if show_dealer else "`🂠` `🂠` `🂠`")]
        footer = f"Ante {fmt(self.bet, self.g)}" + (f" • {note}" if note else "")
        return card(self.user, "🃏 Three card poker", line, fields, footer, color or LIVE)

    async def finish(self, interaction: discord.Interaction | None, staked: int, ret: int, note: str, show_dealer: bool):
        self.done = True
        self.stop()
        await pay(self.db, self.g, self.user.id, ret)
        e = self.embed(outcome(self.g, staked, ret), shade(ret - staked), show_dealer, note)
        if interaction:
            await interaction.response.edit_message(embed=e, view=None)
        elif self.message:
            await self.message.edit(embed=e, view=None)

    @discord.ui.button(label="Play", style=discord.ButtonStyle.success)
    async def play(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.db.remove(self.g, self.user.id, self.bet):
            return await interaction.response.send_message("You can't afford to play on. Fold instead.", ephemeral=False)
        if self.done:       # quit or timed out while the bet was being taken
            return await self.db.add(self.g, self.user.id, self.bet)
        d_rank = tcp_rank(self.dealer)
        qualifies = d_rank[0] > 0 or d_rank[1][0] >= 12
        bonus = ANTE_BONUS.get(self.p_rank[0], 0) * self.bet     # paid even if the dealer wins
        if not qualifies:
            ret, note = payout(self.bet, 3) + bonus, "Dealer doesn't qualify"
        elif self.p_rank > d_rank:
            ret, note = payout(self.bet, 4) + bonus, "You beat the dealer"
        elif self.p_rank == d_rank:
            ret, note = self.bet * 2 + bonus, "Tie"      # both bets go back, with no house edge on a tie
        else:
            ret, note = bonus, "Dealer wins"
        if bonus:
            note += f", ante bonus {fmt(bonus, self.g)}"
        await self.finish(interaction, self.bet * 2, ret, note, True)

    @discord.ui.button(label="Fold", style=discord.ButtonStyle.danger)
    async def fold(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.finish(interaction, self.bet, 0, "Folded", False)


class Casino(commands.Cog):
    """Dice, card and number games that resolve instantly."""

    def __init__(self, bot):
        self.bot = bot

    async def settle(self, ctx, bet: int, ret: int, fields, title: str = "🎲 Casino", frames=(), footer: str | None = None):
        """Pay out, play the animation frames, then show the result: one outcome line and a few small fields."""
        await pay(self.bot.db, ctx.guild.id, ctx.author.id, ret)
        await reveal(ctx, title, list(frames), outcome(ctx.guild.id, bet, ret), ret - bet, fields, footer)

    # ---------- Dice over/under ----------

    @commands.hybrid_group(name="dice", description="Dice games")
    @commands.guild_only()
    async def dice(self, ctx: commands.Context):
        await group_help(ctx)

    @dice.group(name="over", description="Over or under")
    @commands.guild_only()
    async def dice_over(self, ctx: commands.Context):
        await group_help(ctx)

    @dice_over.command(name="under", description="Roll two dice and bet the total lands over or under a number")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(choice="Over or under the target", target="Number to beat (2-12). Landing on it loses")
    @lobby()
    async def dice_over_under(self, ctx: commands.Context, bet: Bet, choice: Literal["over", "under"],
                              target: commands.Range[int, 2, 12], solo: bool = False):
        mult = over_under_multiplier(choice, target)
        if mult == 0:
            return await ctx.send(f"Two dice can't land {choice} {target}.", ephemeral=False)
        if mult < MIN_MULTIPLIER:
            return await ctx.send(f"{choice.title()} {target} is too easy. Pick a tighter target.", ephemeral=False)
        if not await take_bet(self.bot, ctx, bet):
            return
        d = [random.randint(1, 6), random.randint(1, 6)]
        total = sum(d)
        win = total > target if choice == "over" else total < target
        await self.settle(ctx, bet, payout(bet, mult) if win else 0,
                          [("Dice", dice_text(d)), ("Total", str(total))],
                          title="🎲 Dice over/under", frames=dice_frames(2), footer=f"{choice.title()} {target}")

    # ---------- Poker dice ----------

    @commands.hybrid_group(name="poker", description="Poker games")
    @commands.guild_only()
    async def poker(self, ctx: commands.Context):
        await group_help(ctx)

    @poker.command(name="dice", description="Roll five dice and bet on the exact poker hand you get")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(hand="The exact hand to bet on. Rarer hands pay more. In a lobby the best roll wins instead")
    @lobby(shared=True)
    async def poker_dice(self, ctx: commands.Context, bet: Bet,
                         hand: Literal["pair", "two-pair", "three-kind", "straight", "full-house", "four-kind",
                                       "five-kind"], solo: bool = False):
        players = getattr(ctx, "lobby_players", None)
        if players and len(players) > 1:       # a lobby: everyone rolls, and the best hand takes the pot
            rolls = {p: [random.randint(1, 6) for _ in range(5)] for p in players}
            return await play_shared_pot(
                ctx, self.bot, players, bet, "🎲 Poker dice (shared pot)", rolls,
                {p: POKER_HAND_ORDER.index(classify_dice(d)) for p, d in rolls.items()},
                lambda d: f"{dice_text(d)}\n**{classify_dice(d).replace('-', ' ')}**", dice_frames(5))
        mult = poker_dice_multiplier(hand)
        if not await take_bet(self.bot, ctx, bet):
            return
        dice = [random.randint(1, 6) for _ in range(5)]
        got = classify_dice(dice)
        await self.settle(ctx, bet, payout(bet, mult) if got == hand else 0,
                          [("Dice", dice_text(dice)), ("Hand", got.replace("-", " "))],
                          title="🎲 Poker dice", frames=dice_frames(5),
                          footer=f"Bet on {hand.replace('-', ' ')}")

    # ---------- Sic Bo ----------

    @commands.hybrid_group(name="sic", description="Sic games")
    @commands.guild_only()
    async def sic(self, ctx: commands.Context):
        await group_help(ctx)

    @sic.command(name="bo", description="Bet on the result of three dice")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(
        bet_on="big or small, a total (4-17), single, double or triple (single/double/triple need a die number), or any triple",
        number="Total 4-17 for total, or die number 1-6 for single/double/triple",
    )
    @lobby()
    async def sic_bo(self, ctx: commands.Context, bet: Bet,
                     bet_on: Literal["big", "small", "total", "single", "double", "triple", "any-triple"],
                     number: Optional[int] = None, solo: bool = False):
        if bet_on == "total" and (number is None or not 4 <= number <= 17):
            return await ctx.send("Pick a total from 4 to 17, e.g. `sic-bo 100 total 10`.", ephemeral=False)
        if bet_on in ("single", "double", "triple") and (number is None or not 1 <= number <= 6):
            return await ctx.send(f"Pick a die number from 1 to 6, e.g. `sic-bo 100 {bet_on} 4`.", ephemeral=False)
        if not await take_bet(self.bot, ctx, bet):
            return
        dice = [random.randint(1, 6) for _ in range(3)]
        mult = sic_bo_return(bet_on, number, dice)
        label = bet_on if number is None or bet_on in ("big", "small", "any-triple") else f"{bet_on} {number}"
        await self.settle(ctx, bet, payout(bet, mult), [("Dice", dice_text(dice)), ("Total", str(sum(dice)))],
                          title="🎲 Sic bo", frames=dice_frames(3), footer=f"Bet: {label}")

    # ---------- Three card poker ----------

    @commands.hybrid_group(name="three", description="Three card games")
    @commands.guild_only()
    async def three(self, ctx: commands.Context):
        await group_help(ctx)

    @three.group(name="card", description="Card games")
    @commands.guild_only()
    async def three_card(self, ctx: commands.Context):
        await group_help(ctx)

    @three_card.command(name="poker", description="Three card poker: beat the dealer or bet on your hand")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(mode="dealer: ante and play against the dealer. pair-plus: paid on your hand alone. "
                                "In a lobby everyone plays one pot and the best hand takes it")
    @lobby(shared=True)
    async def three_card_poker(self, ctx: commands.Context, bet: Bet, mode: Literal["dealer", "pair-plus"], solo: bool = False):
        players = getattr(ctx, "lobby_players", None)
        if players and len(players) > 1:       # a lobby: one deck, everyone gets three cards, the best hand takes the pot
            deck = make_deck()
            hands = {p: sorted(deck[3 * i:3 * i + 3], key=lambda c: -c[0]) for i, p in enumerate(players)}
            return await play_shared_pot(
                ctx, self.bot, players, bet, "🃏 Three card poker (shared pot)", hands,
                {p: tcp_rank(h) for p, h in hands.items()},
                lambda h: f"{cards_text(h)}\n**{TCP_NAMES[tcp_rank(h)[0]]}**", ["🃏 Dealing…"])
        if not await take_bet(self.bot, ctx, bet):
            return
        deck = make_deck()
        player = sorted(deck[:3], key=lambda c: -c[0])
        dealer = sorted(deck[3:6], key=lambda c: -c[0])
        frames = ["🃏 Dealing…"]
        if mode == "dealer":    # ante and play: see your hand, then play or fold
            view = ThreeCardView(self.bot.db, ctx.author, ctx.guild.id, bet, player, dealer)
            msg = await intro(ctx, "🃏 Three card poker", frames)
            view.message = await swap(ctx, msg, embed=view.embed(), view=view)
            return
        rank = tcp_rank(player)[0]
        await self.settle(ctx, bet, payout(bet, PAIR_PLUS_RETURN.get(rank, 0)),
                          [("Your hand", cards_text(player)), ("Rank", TCP_NAMES[rank])], title="🃏 Three card poker",
                          frames=frames, footer="Pair plus")

    # ---------- Baccarat ----------

    @commands.hybrid_command(description="Bet on the player, banker or a tie in baccarat", aliases=["bac"])
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(side="player, banker or tie (player and banker bets push on a tie)")
    @lobby()
    async def baccarat(self, ctx: commands.Context, bet: Bet, side: Literal["player", "banker", "tie"], solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        player, banker, winner = baccarat_round()
        fields = [("Player", f"{cards_text(player)} = **{bac_total(player)}**"),
                  ("Banker", f"{cards_text(banker)} = **{bac_total(banker)}**")]
        await self.settle(ctx, bet, baccarat_return(bet, side, winner), fields, title="🃏 Baccarat",
                          frames=["🃏 Dealing…"], footer=f"{str(winner).title()} wins • you bet {side}")

    # ---------- Keno ----------

    @commands.hybrid_command(description="Pick 1-10 numbers from 1-80 and match the draw", aliases=["kn"])
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(picks="Your numbers like '5 12 33', or 'random 6' for a quick pick")
    @lobby()
    async def keno(self, ctx: commands.Context, bet: Bet, *, picks: str, solo: bool = False):
        chosen, error = parse_keno_picks(picks)
        if error:
            return await ctx.send(error, ephemeral=False)
        if not await take_bet(self.bot, ctx, bet):
            return
        order = random.sample(range(1, KENO_POOL + 1), KENO_DRAWN)
        drawn = set(order)
        hits = sum(1 for n in chosen if n in drawn)
        table = KENO_TABLES[len(chosen)]
        mult = table.get(hits, 0)
        frames = ["🔢 " + " ".join(f"**{n}**" if n in chosen else str(n) for n in order[:k]) for k in (7,)]
        shown = " ".join(f"**{n}**" if n in drawn else str(n) for n in chosen)
        await self.settle(ctx, bet, payout(bet, mult),
                          [("Your picks", shown), ("Hits", f"{hits}/{len(chosen)}"),
                           ("Drawn", " ".join(map(str, sorted(drawn))), False)], title="🔢 Keno", frames=frames)

    # ---------- Limbo ----------

    @commands.hybrid_command(description="Pick a target multiplier. Win if the random result reaches it")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(target="Target multiplier (1.01-1000). Higher targets pay more but hit less")
    @lobby()
    async def limbo(self, ctx: commands.Context, bet: Bet, target: commands.Range[float, 1.01, 1000.0], solo: bool = False):
        target = round(target, 2)
        if not await take_bet(self.bot, ctx, bet):
            return
        result = rise_point()
        win = result >= target
        frames = [f"🚀 {1 + (result - 1) * 0.6:,.2f}x"]
        await self.settle(ctx, bet, payout(bet, target) if win else 0,
                          [("Result", f"{result:,.2f}x"), ("Target", f"{target:,.2f}x")], title="🚀 Limbo", frames=frames)

    # ---------- Wheel of fortune ----------

    @commands.hybrid_group(name="wheel", description="Wheel games")
    @commands.guild_only()
    async def wheel(self, ctx: commands.Context):
        await group_help(ctx)

    @wheel.group(name="of", description="Wheel of...")
    @commands.guild_only()
    async def wheel_of(self, ctx: commands.Context):
        await group_help(ctx)

    @wheel_of.command(name="fortune", description="Spin the wheel and win the multiplier it lands on")
    @commands.guild_only()
    @game_cooldown()
    @lobby()
    async def wheel_of_fortune(self, ctx: commands.Context, bet: Bet, solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        i = random.randrange(len(WHEEL))
        def strip_at(j: int) -> str:
            a = [wheel_label(WHEEL[(j + o) % len(WHEEL)]) for o in (-2, -1, 0, 1, 2)]
            return f"{a[0]} | {a[1]} | **[ {a[2]} ]** | {a[3]} | {a[4]}"

        frames = [f"🎡 {strip_at(i - k)}" for k in (6, 2)]
        await self.settle(ctx, bet, payout(bet, WHEEL[i]), [("Landed", wheel_label(WHEEL[i])), ("Wheel", strip_at(i), False)],
                          title="🎡 Wheel of fortune", frames=frames)

    # ---------- Plinko ----------

    @commands.hybrid_command(description="Drop a ball through the pegs into a multiplier slot")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(risk="low = steady, high = big swings")
    @lobby()
    async def plinko(self, ctx: commands.Context, bet: Bet, risk: Literal["low", "medium", "high"] = "medium", solo: bool = False):
        if not await take_bet(self.bot, ctx, bet):
            return
        path, slot, mult = plinko_drop(risk)
        arrows = "".join("↘" if step else "↙" for step in path)
        slots = " ".join(f"**[{n + 1}]**" if n == slot else str(n + 1) for n in range(len(PLINKO_TABLES[risk])))
        await self.settle(ctx, bet, payout(bet, mult), [("Path", arrows), ("Landed", f"Slot {slot + 1}"), ("Slots", slots, False)],
                          title="⚪ Plinko", frames=[f"⚪ {arrows[:k]}" for k in (3, 6)], footer=f"{risk.title()} risk")

    # ---------- Guess the number ----------

    @commands.hybrid_group(name="guess", description="Guessing games")
    @commands.guild_only()
    async def guess(self, ctx: commands.Context):
        await group_help(ctx)

    @guess.command(name="number", description="Guess the secret number 1-100, or a range of up to 50 numbers")
    @commands.guild_only()
    @game_cooldown()
    @app_commands.describe(guess="An exact number like 42, or a range like 40-60 (a smaller range pays more)")
    @lobby()
    async def guess_number(self, ctx: commands.Context, bet: Bet, guess: str, solo: bool = False):
        parsed, error = parse_guess(guess)
        if error:
            return await ctx.send(error, ephemeral=False)
        lo, hi = parsed
        mult = guess_multiplier(lo, hi)
        if not await take_bet(self.bot, ctx, bet):
            return
        secret = random.randint(1, 100)
        pick = str(lo) if lo == hi else f"{lo}-{hi}"
        await self.settle(ctx, bet, payout(bet, mult) if lo <= secret <= hi else 0,
                          [("Secret", str(secret)), ("Your guess", pick)], title="🔮 Guess the number",
                          frames=[f"🔮 {random.randint(1, 100)}"], footer="Guess")


async def setup(bot):
    await bot.add_cog(Casino(bot))
