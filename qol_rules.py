"""Pure rules for the quality-of-life commands. No Discord code here, so these can be tested on their own."""
import re

NICKNAME_MAX = 16
PRESET_MAX = 12
MAX_QUANTITY = 10
RESERVED_AMOUNTS = {"all", "half", "solo"}
BAD_NICKNAME_CHARS = set("@<>")


def valid_nickname(nick: str) -> bool:
    """Up to 16 characters, and no @, < or > (so nobody can ping through a nickname)."""
    nick = nick.strip()
    return 0 < len(nick) <= NICKNAME_MAX and not (set(nick) & BAD_NICKNAME_CHARS)


def valid_preset_name(name: str) -> bool:
    """Letters and digits, starting with a letter, so it can't be confused with a bet like 250k."""
    name = name.strip().lower()
    return (0 < len(name) <= PRESET_MAX and name.isalnum() and name.isascii()
            and name[0].isalpha() and name not in RESERVED_AMOUNTS)


def spare_plan(rows, favourites, known, unsellable) -> list[tuple[str, int, int]]:
    """(pet id, copies to sell, level) for every spare copy. One copy of each pet is always kept, and favourites,
    exotics and pets this server doesn't know are never touched. rows are (pet id, count, level), one per pet."""
    plan = []
    for pid, count, level in rows:
        if count <= 1 or pid not in known or pid in favourites or unsellable(pid):
            continue
        plan.append((pid, count - 1, level))
    return plan


def help_matches(query: str, name: str, description: str) -> bool:
    """Every word in the query has to appear in the command's name or description."""
    words = query.lower().split()
    haystack = f"{name} {description}".lower()
    return bool(words) and all(word in haystack for word in words)


def parse_quantity(text: str) -> tuple[str, int]:
    """'Pet Pouch x5' -> ('Pet Pouch', 5). With no quantity the count is 1, and it is capped at MAX_QUANTITY."""
    text = text.strip()
    match = re.fullmatch(r"(.*\S)\s+[xX×]\s*(\d{1,2})", text)
    if not match:
        return text, 1
    return match.group(1), max(1, min(int(match.group(2)), MAX_QUANTITY))


def repair_cost(full: int, share: float, uses: int, hi: int) -> int:
    """What a repair costs: the share of the shop price, scaled by how much of the durability has been used."""
    return max(1, round(full * share * uses / hi))
