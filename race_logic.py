"""Pet race rules. No Discord code in here."""
import random

from config import house_edge, PETS, RACE_POWER, custom_guild, pet_level_mult, pet_max_level

LANES = 6
TRACK = 12     # cells from start to the finish line


def power(pet_id: str, level: int) -> float:
    """RACE_POWER is a level 20 pet's power. Lower levels are slower (same 2.5% per level as the duel stats)."""
    rarity = PETS[pet_id][2]
    return RACE_POWER[rarity] * pet_level_mult(max(1, min(level, pet_max_level(rarity))))


def fill_lineup(entries: list[tuple[str, int | None, int]], guild_id: int | None = None) -> list[tuple[str, int | None, int]]:
    """entries are (pet_id, owner_id, level). Empty lanes are filled with wild pets: no owner, at their max level.
    Custom pets only appear on the server that made them."""
    lineup = list(entries)[:LANES]
    # Exotic pets are never wild (they only come from the exclusive market), so they stay out of empty lanes
    pool = [p for p in PETS if p not in {e[0] for e in lineup} and PETS[p][2] != "Exotic"
            and custom_guild(p) in (None, guild_id)]
    random.shuffle(pool)
    while len(lineup) < LANES:
        wild = pool.pop()
        lineup.append((wild, None, pet_max_level(PETS[wild][2])))
    random.shuffle(lineup)
    return lineup


def win_chances(lineup) -> list[float]:
    total = sum(power(p, lv) for p, _, lv in lineup)
    return [power(p, lv) / total for p, _, lv in lineup]


def multipliers(lineup) -> list[float]:
    """What a bet on each lane pays (total return per coin): fair odds with the house edge taken off."""
    return [house_edge() / c for c in win_chances(lineup)]


def finishing_order(lineup) -> list[int]:
    """Lane indexes from first to last. Drawn one place at a time by power, so lane i wins with exactly win_chances[i]."""
    left = list(range(len(lineup)))
    order = []
    while left:
        pick = random.choices(left, weights=[power(lineup[i][0], lineup[i][2]) for i in left])[0]
        order.append(pick)
        left.remove(pick)
    return order


def race_frames(order: list[int], frames: int = 5) -> list[list[int]]:
    """Positions of every lane in each frame. The last frame is the finish: 1st reaches TRACK, the rest fall short."""
    final = {lane: TRACK - rank for rank, lane in enumerate(order)}
    out, prev = [], [0] * LANES
    for f in range(1, frames):
        pos = []
        for lane in range(LANES):
            target = final[lane] * f / frames + random.uniform(-1.5, 1.5)
            pos.append(int(min(TRACK - 1, max(prev[lane], target, 0))))
        out.append(pos)
        prev = pos
    out.append([final[lane] for lane in range(LANES)])
    return out
