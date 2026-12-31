import os
import random

SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]  # Ace is low
SEVEN = RANKS.index("7")

RULES = """
===================== SEVENS: RULES =====================
Goal:    be the first to get rid of all your cards.
Players: 3 or 4. All 52 cards are dealt.
         4 players get 13 cards each.
         3 players: one gets 18 and the other two get 17.
Start:   a random player starts (with 3 players, that
         player is the one who gets 18 cards).
Table:   one row per suit. Each row starts with its 7 and
         builds down to the Ace and up to the King.
Turn:    play ONE card: any 7, or the next card up or down
         in a suit that is already on the table.
Pass:    only if you cannot play. If you can, you must.
Order:   turns follow the player list, like going clockwise.
End:     the game stops when someone runs out of cards.
         The others are ranked by how few cards they hold.
=========================================================
"""


# ---------------------------------------------------------------- game logic

def card_name(card):
    suit, rank = card
    return RANKS[rank] + SUITS[suit]


class SevensGame:
    def __init__(self, names):
        if len(names) not in (3, 4):
            raise ValueError("Sevens needs 3 or 4 players.")
        self.names = list(names)
        self.turn = random.randrange(len(names))  # random starter
        self.hands = [[] for _ in names]
        self.table = {}  # suit -> (lowest rank, highest rank)
        self.winner = None

        deck = [(s, r) for s in range(4) for r in range(13)]
        random.shuffle(deck)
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


def bot_choice(game):
    """Prefer the card that helps the bot's own remaining cards the most."""
    hand = game.hands[game.turn]

    def value(card):
        suit, rank = card
        behind = [r for s, r in hand if s == suit and r != rank
                  and ((rank <= SEVEN and r < rank) or (rank >= SEVEN and r > rank))]
        return (len(behind), abs(rank - SEVEN))

    return max(game.playable_cards(game.turn), key=value)


# ---------------------------------------------------------------- terminal UI

def clear():
    os.system("cls" if os.name == "nt" else "clear")


def ask_number(prompt, low, high):
    while True:
        answer = input(prompt).strip()
        if answer.isdecimal() and low <= int(answer) <= high:
            return int(answer)
        print(f"Please type a number from {low} to {high}.")


def show_table(game):
    print("\nTABLE")
    for suit, symbol in enumerate(SUITS):
        if suit in game.table:
            low, high = game.table[suit]
            row = " ".join(RANKS[low:high + 1])
        else:
            row = "-"
        print(f"  {symbol}  {row}")
    print("Cards left: " + " | ".join(
        f"{n}: {len(h)}" for n, h in zip(game.names, game.hands)))


def human_turn(game):
    player = game.turn
    hand = game.hands[player]
    options = game.playable_cards(player)
    print(f"\n{game.names[player]}, your hand:")
    for suit in range(4):
        cards = [card_name(c) for c in hand if c[0] == suit]
        if cards:
            print("  " + "  ".join(cards))

    if not options:
        input("\nYou have no playable card. Press Enter to pass...")
        game.pass_turn()
        return f"{game.names[player]} passed."

    print("\nYou can play:")
    for number, card in enumerate(options, 1):
        print(f"  {number}) {card_name(card)}")
    card = options[ask_number("Choose a number: ", 1, len(options)) - 1]
    game.play(card)
    return f"{game.names[player]} played {card_name(card)}."


def bot_turn(game):
    name = game.names[game.turn]
    if not game.playable_cards(game.turn):
        game.pass_turn()
        return f"{name} passed."
    card = bot_choice(game)
    game.play(card)
    return f"{name} played {card_name(card)}."


def play_match():
    clear()
    print(RULES)
    total = ask_number("How many players? (3 or 4): ", 3, 4)
    humans = ask_number(f"How many are real people? (1-{total}): ", 1, total)

    names = []
    for i in range(humans):
        name = input(f"Name of player {i + 1}: ").strip() or f"Player {i + 1}"
        while name in names or name.startswith("Bot "):
            name = input("That name is taken, type another: ").strip() or f"Player {i + 1}"
        names.append(name)
    names += [f"Bot {i + 1}" for i in range(total - humans)]

    game = SevensGame(names)
    log = [f"{names[game.turn]} was picked to start."]

    while game.winner is None:
        is_human = game.turn < humans
        if is_human:
            clear()
            if humans > 1:  # hide hands while passing the keyboard
                input(f"Pass the keyboard to {names[game.turn]} and press Enter...")
                clear()
            print("Recent moves:")
            for line in log[-4:]:
                print("  " + line)
            show_table(game)
            log.append(human_turn(game))
        else:
            log.append(bot_turn(game))

    clear()
    print(log[-1])
    show_table(game)
    print(f"\n*** {names[game.winner]} WINS! ***\n\nFINAL RANKING")
    for place, name, left in game.ranking():
        print(f"  {place}. {name} ({left} card{'' if left == 1 else 's'} left)")


def main():
    try:
        while True:
            play_match()
            if input("\nPlay again? (y/n): ").strip().lower() != "y":
                break
    except (KeyboardInterrupt, EOFError):
        print()
    print("Thanks for playing!")


if __name__ == "__main__":
    main()
