"""Round rules for the duel. No Discord code in here."""
import random

START_HP = 70
START_ENERGY = 1
MAX_ENERGY = 3
HEAVY_COST = 2
START_HEALS = 2
MAX_ROUNDS = 8

MOVES = {
    "strike": "⚔️ Strike",
    "guard": "🛡️ Guard",
    "heavy": "💥 Heavy",
    "dodge": "💨 Dodge",
    "heal": "💚 Heal",
}
HELP = (
    "⚔️ **Strike** 14-22 damage. Guard blocks it and bounces 8 back. Dodge only halves it.\n"
    "💥 **Heavy** 28-38 damage, costs 2 energy. Guard halves it. Dodge makes it miss and the attacker stumbles (10 damage).\n"
    "🛡️ **Guard** blocks Strike and punishes it, but only halves Heavy.\n"
    "💨 **Dodge** is the only way to fully avoid Heavy. Weak against Strike.\n"
    "💚 **Heal** restores 14-20 HP (2 per fight), but is cancelled by Heavy and halved by Strike.\n"
    "⚡ You gain 1 energy per round (max 3). First to 0 HP loses. After 8 rounds the higher HP wins."
)


def strike_dmg() -> int:
    return random.randint(14, 22)


def heavy_dmg() -> int:
    return random.randint(28, 38)


def heal_amt() -> int:
    return random.randint(14, 20)


def adjust(dmg: int, bonus: int, armour: int) -> int:
    """Attack damage after the attacker's weapon bonus and the defender's armour (never below 1)."""
    return max(1, dmg + bonus - armour)


def resolve(a: str, b: str, bonus=(0, 0), armour=(0, 0)) -> tuple[int, int, int, int, str]:
    """Play one round. bonus/armour are (A, B) weapon and armour values.
    Returns (damage to A, damage to B, heal for A, heal for B, text with {A} and {B})."""
    dmg_a = dmg_b = heal_a = heal_b = 0
    attacks = {"strike", "heavy"}
    roll = {"strike": strike_dmg, "heavy": heavy_dmg}

    if a in attacks and b in attacks:
        dmg_b = adjust(roll[a](), bonus[0], armour[1])
        dmg_a = adjust(roll[b](), bonus[1], armour[0])
        text = "{A} and {B} trade blows!"
    elif a in attacks or b in attacks:
        # exactly one attacker: call it "atk" and the other "def", then map the result back to A and B
        atk_is_a = a in attacks
        atk, dfn = (a, b) if atk_is_a else (b, a)
        ai, di = (0, 1) if atk_is_a else (1, 0)

        def hit(kind: str) -> int:
            return adjust(roll[kind](), bonus[ai], armour[di])

        to_def = to_atk = heal_def = 0
        if dfn == "guard":
            if atk == "strike":
                to_atk = 8
                text = "{D} blocks the strike and bounces 8 damage back at {T}!"
            else:
                to_def = max(1, hit("heavy") // 2)
                text = "{D} guards, but {T}'s heavy blow breaks through for half damage."
        elif dfn == "dodge":
            if atk == "strike":
                to_def = max(1, hit("strike") // 2)
                text = "{D} dodges, but {T}'s strike still clips them for half damage."
            else:
                to_atk = 10
                text = "{D} slips the heavy blow and {T} stumbles for 10 damage!"
        else:  # heal
            if atk == "strike":
                to_def = hit("strike")
                heal_def = heal_amt() // 2
                text = "{T} strikes {D} mid-heal. They only recover half."
            else:
                to_def = hit("heavy")
                text = "{T} crushes {D} with a heavy blow and the heal fizzles!"
        if atk_is_a:
            dmg_a, dmg_b, heal_b = to_atk, to_def, heal_def
            text = text.replace("{T}", "{A}").replace("{D}", "{B}")
        else:
            dmg_b, dmg_a, heal_a = to_atk, to_def, heal_def
            text = text.replace("{T}", "{B}").replace("{D}", "{A}")
    else:
        if a == "heal":
            heal_a = heal_amt()
        if b == "heal":
            heal_b = heal_amt()
        if a == "heal" and b == "heal":
            text = "Both fighters patch themselves up."
        elif a == "heal":
            text = "{A} recovers while {B} waits."
        elif b == "heal":
            text = "{B} recovers while {A} waits."
        else:
            text = "Both fighters circle each other. Nothing lands."
    return dmg_a, dmg_b, heal_a, heal_b, text
