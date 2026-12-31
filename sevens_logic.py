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


def bot_choice(game):
    """Prefer the card that helps the bot's own remaining cards the most."""
    hand = game.hands[game.turn]

    def value(card):
        suit, rank = card
        behind = [r for s, r in hand if s == suit and r != rank
                  and ((rank <= SEVEN and r < rank) or (rank >= SEVEN and r > rank))]
        return (len(behind), abs(rank - SEVEN))

    return max(game.playable_cards(game.turn), key=value)
