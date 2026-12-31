"""Sevens rules with no Discord or terminal code, so the bot and sevens.py share one copy and tests can run it alone."""
import random

SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]  # Ace is low
SEVEN = RANKS.index("7")


def card_name(card):
    suit, rank = card
    return RANKS[rank] + SUITS[suit]


def seats_for(humans: int) -> int:
    """Total seats for a table with this many real people: 4 when the table is full, otherwise 3 (bots fill the rest)."""
    return 4 if humans >= 4 else 3


class SevensGame:
    def __init__(self, names, rng=random):
        if len(names) not in (3, 4):
            raise ValueError("Sevens needs 3 or 4 players.")
        self.names = list(names)
        self.turn = rng.randrange(len(names))  # random starter
        self.hands = [[] for _ in names]
        self.table = {}  # suit -> (lowest rank, highest rank)
        self.winner = None

        deck = [(s, r) for s in range(4) for r in range(13)]
        rng.shuffle(deck)
        # Deal from the starter, so with 3 players the starter gets the 18th card
        for i, card in enumerate(deck):
            self.hands[(self.turn + i) % len(names)].append(card)
        for hand in self.hands:
            hand.sort()

    def is_playable(self, card):
        suit, rank = card
        if suit not in self.table:
            return rank == SEVEN
        low, high = self.table[suit]
        return rank == low - 1 or rank == high + 1

    def playable_cards(self, player):
        return [c for c in self.hands[player] if self.is_playable(c)]

    def play(self, card):
        """Current player plays a card."""
        if self.winner is not None:
            raise ValueError("The game is over.")
        if card not in self.hands[self.turn] or not self.is_playable(card):
            raise ValueError("That card cannot be played.")
        suit, rank = card
        low, high = self.table.get(suit, (rank, rank))
        self.table[suit] = (min(low, rank), max(high, rank))
        self.hands[self.turn].remove(card)
        if not self.hands[self.turn]:
            self.winner = self.turn
        else:
            self._next_turn()

    def pass_turn(self):
        if self.playable_cards(self.turn):
            raise ValueError("You have a playable card, you cannot pass.")
        self._next_turn()

    def _next_turn(self):
        self.turn = (self.turn + 1) % len(self.names)

    def ranking(self):
        """List of (place, name, cards left). Ties share the same place."""
        counts = [len(h) for h in self.hands]
        order = sorted(range(len(counts)), key=lambda i: counts[i])
        return [(1 + sum(c < counts[i] for c in counts), self.names[i], counts[i])
                for i in order]

    def table_rows(self):
        """(symbol, row text) for each suit, lowest card first. A suit not on the table shows '-'."""
        rows = []
        for suit, symbol in enumerate(SUITS):
            if suit in self.table:
                low, high = self.table[suit]
                rows.append((symbol, " ".join(RANKS[low:high + 1])))
            else:
                rows.append((symbol, "-"))
        return rows


# What each bot adds to the pot, as a share of the bet. Set from simulated games, so that a good player gets back a bit
# less than they bet on average at every level: against two bots one good player wins about 76% / 32% / 18% of games.
BOT_STAKE = {"easy": 0.10, "normal": 0.90, "hard": 1.75}
DIFFICULTIES = {"easy": "Bots play any card they can",
                "normal": "Bots play to empty their hand",
                "hard": "Bots see every card and work to stop you"}


def pot_size(bet: int, people: int, difficulty: str) -> int:
    """Everything the winner gets: each person's bet plus what the bots add."""
    bots = seats_for(people) - people
    return bet * people + bots * int(bet * BOT_STAKE[difficulty] + 1e-9)


def choose(game, difficulty="normal", people=()):
    """The card a bot plays at this difficulty. people = the seats held by real players."""
    if difficulty == "easy":
        return random.choice(game.playable_cards(game.turn))
    if difficulty == "hard":
        return blocking_choice(game, people)
    return bot_choice(game)


def _best_first(hand):
    """A hand in the order bot_choice would play it."""
    def value(card):
        suit, rank = card
        behind = sum(1 for s, r in hand if s == suit and r != rank
                     and ((rank <= SEVEN and r < rank) or (rank >= SEVEN and r > rank)))
        return behind, abs(rank - SEVEN)
    return sorted(hand, key=value, reverse=True)


def _open(low, high, card):
    """Put a card on the table, where low and high hold the next rank each suit needs."""
    suit, rank = card
    if rank == SEVEN:
        low[suit], high[suit] = SEVEN - 1, SEVEN + 1
    elif rank < SEVEN:
        low[suit] = rank - 1
    else:
        high[suit] = rank + 1


def _play_out(hands, low, high, turn):
    """Finish the game with everyone playing like bot_choice. Returns the winning seat. Uses up the lists it is given."""
    while True:
        hand = hands[turn]
        for i, (suit, rank) in enumerate(hand):
            if rank == low[suit] or rank == high[suit]:
                _open(low, high, (suit, rank))
                del hand[i]
                if not hand:
                    return turn
                break
        turn = (turn + 1) % len(hands)


def blocking_choice(game, people):
    """The hard bot: plays every option out to the end and picks one where no real player wins, or, failing that, one
    that leaves them with the most cards."""
    me = game.turn
    options = game.playable_cards(me)
    if len(options) == 1:
        return options[0]
    hands = [_best_first(h) for h in game.hands]

    def score(card):
        low = [game.table[s][0] - 1 if s in game.table else SEVEN for s in range(4)]
        high = [game.table[s][1] + 1 if s in game.table else SEVEN for s in range(4)]
        _open(low, high, card)
        after = [list(h) for h in hands]
        after[me].remove(card)
        winner = _play_out(after, low, high, (me + 1) % len(after)) if after[me] else me
        return (winner not in people, winner == me, min((len(after[p]) for p in people), default=0),
                -hands[me].index(card))

    return max(options, key=score)


def bot_choice(game):
    """Prefer the card that helps the bot's own remaining cards the most."""
    hand = game.hands[game.turn]

    def value(card):
        suit, rank = card
        behind = [r for s, r in hand if s == suit and r != rank
                  and ((rank <= SEVEN and r < rank) or (rank >= SEVEN and r > rank))]
        return (len(behind), abs(rank - SEVEN))

    return max(game.playable_cards(game.turn), key=value)
