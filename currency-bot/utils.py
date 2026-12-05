import re

from discord import app_commands

from config import MAX_BET

Bet = app_commands.Range[int, 1, MAX_BET]
Amount = app_commands.Range[int, 1, 10**12]
NO_FUNDS = "You don't have enough coins for that bet."

_AMOUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)([km]?)$")


def parse_amount(text: str) -> tuple[bool, int | None]:
    """'all' -> (True, None); '500', '1,500', '2k', '1.5m' -> (True, n); anything else -> (False, None)."""
    text = text.strip().lower().replace(",", "").replace("_", "")
    if text == "all":
        return True, None
    m = _AMOUNT_RE.match(text)
    if not m:
        return False, None
    n = int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2)])
    return (True, n) if 0 < n <= 10**12 else (False, None)
