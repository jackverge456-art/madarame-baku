"""Tweak the economy here."""

CURRENCY = "🪙"   # default; each server can change it with /set-currency
STARTING_BALANCE = 1000   # default; each server can change it with /set-start-balance
DAILY_AMOUNT = 500
DAILY_COOLDOWN = 24 * 60 * 60
WORK_MIN, WORK_MAX = 50, 200
WORK_COOLDOWN = 60 * 60
MAX_BET = 100_000

# Higher-lower and russian roulette pay out at fair odds times this (0.95 = 5% house edge)
HOUSE_EDGE = 0.95

# /rob
ROB_COOLDOWN = 60 * 60
ROB_SUCCESS_CHANCE = 0.40
ROB_STEAL_MIN, ROB_STEAL_MAX = 0.10, 0.30   # share of the victim's balance
ROB_FINE = 0.15                              # share of YOUR balance paid to the victim if caught
ROB_MIN_VICTIM = 100                         # can't rob people with less than this
ROB_MIN_ROBBER = 200                         # need this much to cover a possible fine


# Per-server currency symbols (filled from the database at startup, changed by /set-currency)
_symbols: dict[int, str] = {}


def set_symbol(guild_id: int, symbol: str):
    _symbols[guild_id] = symbol


def fmt(n: int, guild_id: int | None = None) -> str:
    return f"{_symbols.get(guild_id, CURRENCY)} {n:,}"
