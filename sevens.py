"""Sevens in the terminal. The rules live in sevens_logic.py, shared with the Discord cog."""
import os

from sevens_logic import SevensGame, bot_choice, card_name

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
    for symbol, row in game.table_rows():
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
