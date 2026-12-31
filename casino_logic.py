"""Game rules and odds for the casino games. No Discord code in here.

Every "return" below is the TOTAL paid back for the stake (bet x multiplier), so 2.0 = double your bet
and 0 = a lost bet.
"""
import math
import random
from collections import Counter
from itertools import product
from typing import Optional

from config import EXTRA_HOUSE_EDGE, house_edge

def payout(bet: int, mult: float) -> int:
    """Whole coins back for a bet at a multiplier, with the extra house edge taken off the winnings.
    A push (mult 1) still returns the bet. The 1e-9 guards against float rounding like 194.999..."""
    if bet <= 0 or mult <= 0:
        return 0
    keep = 1 - EXTRA_HOUSE_EDGE
    back = bet + (mult - 1) * bet * keep if mult >= 1 else mult * bet * keep
    return int(back + 1e-9)

def roulette_pick(bet_on: str, number: Optional[int]) -> tuple[str, Optional[int]]:
    """`roulette 100 17` means `roulette 100 number 17`: a bare number in the bet slot is a number bet.
    Anything else is returned lower-cased with the number as given."""
    bet_on = str(bet_on).lower()
    if bet_on.isdecimal():
        return "number", int(bet_on)
    return bet_on, number


# ---------------------------------------------------------------- cards

SUITS = "♠♥♦♣"
FACE = {11: "J", 12: "Q", 13: "K", 14: "A"}


def make_deck() -> list[tuple[int, int]]:
    """A shuffled 52 card deck of (rank 2-14, suit 0-3). Ace is 14."""
    deck = [(r, s) for r in range(2, 15) for s in range(4)]
    random.shuffle(deck)
    return deck


def card_text(card: tuple[int, int]) -> str:
    return f"`{FACE.get(card[0], card[0])}{SUITS[card[1]]}`"


def cards_text(cards) -> str:
    return " ".join(card_text(c) for c in cards)


def rank_text(rank: int) -> str:
    return str(FACE.get(rank, rank))


# ---------------------------------------------------------------- dice

DICE_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]


def dice_text(dice) -> str:
    return " ".join(DICE_EMOJI[d - 1] for d in dice)


TWO_D6 = Counter(a + b for a in range(1, 7) for b in range(1, 7))   # totals out of 36
MIN_MULTIPLIER = 1.05   # refuse bets that would pay almost nothing


def over_under_chance(side: str, target: int) -> float:
    n = sum(c for total, c in TWO_D6.items() if (total > target if side == "over" else total < target))
    return n / 36


def over_under_multiplier(side: str, target: int) -> float:
    p = over_under_chance(side, target)
    return house_edge() / p if p else 0.0


# Poker dice: bet on the EXACT hand rolled with five dice
POKER_HANDS = ["pair", "two-pair", "three-kind", "straight", "full-house", "four-kind", "five-kind"]


def classify_dice(dice) -> str:
    counts = sorted(Counter(dice).values(), reverse=True)
    if counts == [5]:
        return "five-kind"
    if counts == [4, 1]:
        return "four-kind"
    if counts == [3, 2]:
        return "full-house"
    if sorted(dice) in ([1, 2, 3, 4, 5], [2, 3, 4, 5, 6]):
        return "straight"
    if counts == [3, 1, 1]:
        return "three-kind"
    if counts == [2, 2, 1]:
        return "two-pair"
    if counts == [2, 1, 1, 1]:
        return "pair"
    return "nothing"


def _poker_dice_odds() -> dict[str, float]:
    c = Counter(classify_dice(r) for r in product(range(1, 7), repeat=5))
    return {hand: n / 6 ** 5 for hand, n in c.items()}


POKER_DICE_ODDS = _poker_dice_odds()


def poker_dice_multiplier(hand: str) -> float:
    return house_edge() / POKER_DICE_ODDS[hand]


# Sic Bo: three dice. Payouts are "x:1", so the total return is x + 1.
SICBO_TOTALS = {4: 60, 17: 60, 5: 30, 16: 30, 6: 17, 15: 17, 7: 12, 14: 12, 8: 8, 13: 8, 9: 6, 10: 6, 11: 6, 12: 6}
SICBO_BETS = ["big", "small", "total", "single", "double", "triple", "any-triple"]


def sic_bo_return(bet_on: str, number: int | None, dice) -> int:
    total = sum(dice)
    triple = len(set(dice)) == 1
    if bet_on == "big":
        return 2 if 11 <= total <= 17 and not triple else 0
    if bet_on == "small":
        return 2 if 4 <= total <= 10 and not triple else 0
    if bet_on == "total":
        return SICBO_TOTALS[number] + 1 if total == number else 0
    if bet_on == "single":
        n = dice.count(number)
        return n + 1 if n else 0
    if bet_on == "double":
        return 11 if dice.count(number) >= 2 else 0
    if bet_on == "triple":
        return 181 if dice.count(number) == 3 else 0
    if bet_on == "any-triple":
        return 31 if triple else 0
    return 0


# ---------------------------------------------------------------- three card poker

TCP_NAMES = ["High card", "Pair", "Flush", "Straight", "Three of a kind", "Straight flush"]
# Pair Plus: total return by hand category (pair 1:1, flush 3:1, straight 6:1, trips 30:1, straight flush 40:1)
PAIR_PLUS_RETURN = {1: 2, 2: 4, 3: 7, 4: 31, 5: 41}
TCP_DEALER_RETURN = 1.9   # beating the dealer pays 0.9:1 (5% house edge); ties go to the dealer


def tcp_rank(cards) -> tuple[int, list[int]]:
    """Comparable (category, tiebreakers). Higher is better."""
    ranks = sorted((r for r, _ in cards), reverse=True)
    flush = len({s for _, s in cards}) == 1
    straight = ranks[0] - ranks[1] == 1 and ranks[1] - ranks[2] == 1
    if ranks == [14, 3, 2]:          # A-2-3 is the lowest straight
        straight, ranks = True, [3, 2, 1]
    counts = Counter(ranks)
    if straight and flush:
        return 5, ranks
    if len(counts) == 1:
        return 4, ranks
    if straight:
        return 3, ranks
    if flush:
        return 2, ranks
    if len(counts) == 2:
        pair = next(r for r, n in counts.items() if n == 2)
        kicker = next(r for r, n in counts.items() if n == 1)
        return 1, [pair, kicker]
    return 0, ranks


# ---------------------------------------------------------------- baccarat

def bac_card_value(rank: int) -> int:
    return 1 if rank == 14 else (0 if rank >= 10 else rank)


def bac_total(cards) -> int:
    return sum(bac_card_value(r) for r, _ in cards) % 10


def baccarat_round():
    """Standard punto banco rules. Returns (player_cards, banker_cards, winner)."""
    def draw():
        return random.randint(2, 14), random.randrange(4)

    player, banker = [draw(), draw()], [draw(), draw()]
    pv, bv = bac_total(player), bac_total(banker)
    if pv < 8 and bv < 8:
        third = None
        if pv <= 5:
            third = draw()
            player.append(third)
        if third is None:
            banker_draws = bv <= 5
        else:
            v = bac_card_value(third[0])
            banker_draws = (bv <= 2 or (bv == 3 and v != 8) or (bv == 4 and 2 <= v <= 7)
                            or (bv == 5 and 4 <= v <= 7) or (bv == 6 and 6 <= v <= 7))
        if banker_draws:
            banker.append(draw())
    pv, bv = bac_total(player), bac_total(banker)
    winner = "player" if pv > bv else ("banker" if bv > pv else "tie")
    return player, banker, winner


def baccarat_return(bet: int, side: str, winner: str) -> int:
    if side == "tie":
        return payout(bet, 9) if winner == "tie" else 0       # tie pays 8:1
    if winner == "tie":
        return bet                                      # player/banker bets push on a tie
    if side != winner:
        return 0
    return payout(bet, 2) if side == "player" else payout(bet, 1.95)   # banker pays 1:1 less 5% commission


# ---------------------------------------------------------------- keno (pick 1-10 of 80, 20 are drawn)

KENO_POOL, KENO_DRAWN, KENO_MAX_PICKS = 80, 20, 10
# picks -> {matches: total return multiplier}
KENO_TABLES = {
    1: {1: 3.8},
    2: {2: 12.5, 1: 0.5},
    3: {3: 40, 2: 2.7},
    4: {4: 110, 3: 8, 2: 1.2},
    5: {5: 350, 4: 22, 3: 3, 2: 0.7},
    6: {6: 1300, 5: 70, 4: 9, 3: 2.2},
    7: {7: 2500, 6: 210, 5: 26, 4: 5, 3: 1.3},
    8: {8: 5300, 7: 530, 6: 74, 5: 11.6, 4: 3, 3: 0.95},
    9: {9: 8500, 8: 1130, 7: 170, 6: 34, 5: 8.5, 4: 2.8},
    10: {10: 12600, 9: 1900, 8: 380, 7: 100, 6: 25, 5: 8.2},
}


def parse_keno_picks(text: str) -> tuple[list[int] | None, str | None]:
    """'5 12 33' or '5,12,33' or 'random 6' -> (picks, None); problems -> (None, message)."""
    parts = text.lower().replace(",", " ").split()
    if not parts:
        return None, "Pick 1-10 numbers between 1 and 80, e.g. `keno 100 5 12 33`, or `keno 100 random 5`."
    if parts[0] in ("random", "r", "quick"):
        n = int(parts[1]) if len(parts) > 1 and parts[1].isdecimal() else 5
        if not 1 <= n <= KENO_MAX_PICKS:
            return None, "You can pick between 1 and 10 numbers."
        return sorted(random.sample(range(1, KENO_POOL + 1), n)), None
    if not all(p.isdecimal() for p in parts):
        return None, "Picks must be numbers, e.g. `keno 100 5 12 33`."
    nums = [int(p) for p in parts]
    if not 1 <= len(nums) <= KENO_MAX_PICKS:
        return None, "You can pick between 1 and 10 numbers."
    if len(set(nums)) != len(nums):
        return None, "Each number can only be picked once."
    if not all(1 <= n <= KENO_POOL for n in nums):
        return None, "Numbers must be between 1 and 80."
    return sorted(nums), None


# ---------------------------------------------------------------- mines

MINES_TILES = 20


def mines_multiplier(mines: int, safe: int) -> float:
    if safe == 0:
        return 1.0
    m = house_edge()
    for i in range(safe):
        m *= (MINES_TILES - i) / (MINES_TILES - mines - i)
    return m


# ---------------------------------------------------------------- crash / limbo

CRASH_CAP = 100.0


def rise_point(cap: float | None = None) -> float:
    """Random multiplier where P(point >= x) = house_edge() / x, so any target has the same house edge."""
    u = random.random()
    point = math.floor(house_edge() / (1 - u) * 100) / 100
    point = max(point, 1.0)
    return min(point, cap) if cap else point


# ---------------------------------------------------------------- wheel of fortune

WHEEL = [0] * 8 + [0.5] * 5 + [1] * 4 + [1.5] * 3 + [2] * 2 + [3] + [5]
random.Random(7).shuffle(WHEEL)          # fixed layout so the neighbours you see make sense
WHEEL_STYLE = {0: "🟥", 0.5: "🟧", 1: "🟨", 1.5: "🟩", 2: "🟦", 3: "🟪", 5: "🌟"}


def wheel_label(mult: float) -> str:
    return f"{WHEEL_STYLE[mult]} {mult:g}x"


# ---------------------------------------------------------------- plinko

PLINKO_ROWS = 8
PLINKO_TABLES = {
    "low":    [5.5, 2, 1.1, 0.9, 0.5, 0.9, 1.1, 2, 5.5],
    "medium": [12, 3, 1.3, 0.6, 0.4, 0.6, 1.3, 3, 12],
    "high":   [26, 4, 1.4, 0.3, 0.2, 0.3, 1.4, 4, 26],
}


def plinko_drop(risk: str):
    path = [random.randint(0, 1) for _ in range(PLINKO_ROWS)]   # 0 = bounced left, 1 = right
    slot = sum(path)
    return path, slot, PLINKO_TABLES[risk][slot]


# ---------------------------------------------------------------- scratch card

# (symbol, multiplier, chance that this symbol is the winning match). Total return is about 92.5%.
SCRATCH_PRIZES = [("🍒", 2, 0.12), ("🍋", 3, 0.07), ("🍀", 5, 0.035),
                  ("🔔", 10, 0.012), ("💎", 25, 0.004), ("👑", 100, 0.0008)]


def scratch_card() -> tuple[list[str], str | None, int]:
    """9 hidden cells. Three of the same symbol wins. Returns (cells, winning symbol or None, multiplier)."""
    roll, acc, win = random.random(), 0.0, None
    for sym, mult, p in SCRATCH_PRIZES:
        acc += p
        if roll < acc:
            win = (sym, mult)
            break
    symbols = [s for s, _, _ in SCRATCH_PRIZES]
    cells = [win[0]] * 3 if win else []
    pool = [s for s in symbols if not win or s != win[0]]
    bag = [s for s in pool for _ in range(2)]      # every other symbol appears at most twice
    random.shuffle(bag)
    cells += bag[:9 - len(cells)]
    random.shuffle(cells)
    return cells, (win[0] if win else None), (win[1] if win else 0)


# ---------------------------------------------------------------- red dog

def red_dog_odds(spread: int) -> int:
    """x:1 payout for a spread (cards between the two). Spread 1 pays 5:1, 2 pays 4:1, 3 pays 2:1, 4+ pays 1:1."""
    return {1: 5, 2: 4, 3: 2}.get(spread, 1)


# ---------------------------------------------------------------- guess the number

GUESS_MAX = 100
GUESS_MAX_WIDTH = 50


def parse_guess(text: str) -> tuple[tuple[int, int] | None, str | None]:
    """'42' or '40-60' -> ((low, high), None); problems -> (None, message)."""
    text = text.strip().replace(" ", "")
    try:
        if "-" in text:
            lo, hi = (int(x) for x in text.split("-", 1))
        else:
            lo = hi = int(text)
    except ValueError:
        return None, "Guess a number like `42` or a range like `40-60`."
    if not (1 <= lo <= hi <= GUESS_MAX):
        return None, f"Numbers must be between 1 and {GUESS_MAX}, and a range goes low-high."
    if hi - lo + 1 > GUESS_MAX_WIDTH:
        return None, f"Ranges can cover at most {GUESS_MAX_WIDTH} numbers."
    return (lo, hi), None


def guess_multiplier(lo: int, hi: int) -> float:
    return math.floor(house_edge() * GUESS_MAX / (hi - lo + 1) * 100) / 100
