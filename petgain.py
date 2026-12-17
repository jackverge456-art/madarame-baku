"""Counts the coins pets add while one command runs, so `all` can show a single total for pets."""
import contextvars

_TALLY: contextvars.ContextVar = contextvars.ContextVar("pet_tally", default=None)


def start() -> list:
    """Start counting for the command about to run. Returns the holder, whose [0] is the running total."""
    holder = [0]
    _TALLY.set(holder)
    return holder


def add(amount: int):
    holder = _TALLY.get()
    if holder is not None and amount > 0:
        holder[0] += amount
