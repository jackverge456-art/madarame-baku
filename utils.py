import activity
import math
import random
import re
import time


import discord
from discord.ext import commands

import config
import petgain


async def clear_channel(channel) -> None:
    """Delete every message in a channel (used for the market and bounty board on a reset or wipe).
    Needs Manage Messages. A failure is logged and never stops the reset."""
    if channel is None:
        return
    try:
        await channel.purge(limit=None)
    except (discord.HTTPException, AttributeError):
        import logging
        logging.warning("Couldn't clear messages in %s", getattr(channel, "id", channel))
from config import RACE_POWER, pet_level_mult, pet_max_level
from config import (apply_pet_boost, LURE_RARITIES, MAX_BET, PET_BONUS, PET_PAY_BOOST, pet_hidden_bonus, EXPLORE_PET_CHANCE, PETS,
                    RARITIES, SHOP_ITEMS, pets_for)

Amount = commands.Range[int, 1, 10**12]
NO_FUNDS = "You don't have enough coins for that bet."

_AMOUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:e(\d{1,2})|([km]?))$")


def parse_amount(text: str) -> tuple[bool, int | None]:
    """'all' -> (True, None); '500', '1,500', '2k', '1.5m', '5e6' -> (True, n); anything else -> (False, None)."""
    text = text.strip().lower().replace(",", "").replace("_", "")
    if text == "all":
        return True, None
    m = _AMOUNT_RE.match(text)
    if not m:
        return False, None
    if m.group(2) is not None:                       # scientific notation: 5e6 is 5 million
        n = int(float(m.group(1)) * 10 ** int(m.group(2)))
    else:
        n = int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(3)])
    return (True, n) if 0 < n <= 10**12 else (False, None)


async def resolve_amount(db, guild_id: int, user_id: int, text: str, source: str = "cash") -> tuple[bool, int | None]:
    """parse_amount, plus 'half': half of the member's cash (or of their bank, when source is "bank").
    '15%': that share of the member's cash (or bank). 'all' still returns None, which callers take to mean everything."""
    word = text.strip().lower().replace(" ", "")
    share = None
    if word == "half":
        share = 50.0
    elif word.endswith("%"):
        try:
            share = float(word[:-1])
        except ValueError:
            return False, None
        if not 0 < share <= 100:
            return False, None
    if share is not None:
        cash, bank = await db.accounts(guild_id, user_id)
        n = int((cash if source == "cash" else bank) * share / 100)
        return (True, n) if n >= 1 else (False, None)
    return parse_amount(text)


def roll_pet(guild_id: int, lure: bool = False, pet_boost: float = 0.0) -> str | None:
    """Roll for a pet this server can find. Returns a pet id, or None if nothing was found.
    A lure makes the Epic and Legendary tiers more likely, and pet_boost (a fraction) adds to them too."""
    if random.random() >= EXPLORE_PET_CHANCE:
        return None
    pool = pets_for(guild_id)
    tiers = [r for r in RARITIES if any(p[2] == r for p in pool.values())]
    if not tiers:
        return None
    lure_mult = SHOP_ITEMS["mythic_lure"][3] if lure else 1
    weights = [RARITIES[r][0] * (lure_mult if r in LURE_RARITIES else 1) for r in tiers]
    total = sum(weights)
    probs = apply_pet_boost(tiers, [w / total for w in weights], pet_boost)
    tier = random.choices(tiers, weights=probs)[0]
    return random.choice([pid for pid, p in pool.items() if p[2] == tier])


async def hidden_pet_bonus(db, guild_id: int, user_id: int, command: str, amount: int) -> int:
    """Extra cash from the hidden bonuses of the pets you own for this income command. Each different pet counts once."""
    if amount <= 0:
        return 0
    owned = await db.pet_collection(guild_id, user_id)
    share = 0.0
    for pid in owned:
        if pid in PETS:
            cmd, pct = pet_hidden_bonus(pid)
            if cmd == command:
                share += pct
    bonus = round(amount * share)
    petgain.add(bonus)
    return bonus


def pet_pay_boost(owned: dict[str, int]) -> tuple[float, str | None]:
    """(share added to exploration and adventure pay, rarity of the pet it comes from). Uses your best pet.
    (0.0, None) if you own no pets."""
    order = list(RARITIES)
    best = None
    for pid, n in owned.items():
        if n and pid in PETS:
            r = PETS[pid][2]
            if best is None or order.index(r) > order.index(best):
                best = r
    if best is None:
        return 0.0, None
    return PET_PAY_BOOST[best], best


def roll_pet_bonuses(owned: dict[str, int], base: int) -> list[tuple[str, int]]:
    """Every different pet you own rolls once for a cash bonus (duplicates don't roll again). Bonuses from
    different pets all stack. Returns (pet_id, amount) for each one that paid out."""
    wins = []
    for pet_id in owned:
        if pet_id not in PETS:
            continue
        chance, multiple = PET_BONUS[PETS[pet_id][2]]
        if random.random() < chance:
            wins.append((pet_id, max(1, round(base * multiple * random.uniform(0.5, 1.0)))))
    return wins


def game_cooldown():
    """Decorator: marks a command as a game, so it defaults to GAME_COOLDOWN seconds instead of DEFAULT_COOLDOWN.
    Admins can change it per server with /cooldown set (see cooldowns.py)."""
    def mark(func):
        func.is_game = True
        return func
    return mark


async def group_help(ctx: commands.Context):
    """Callback for command groups that are only containers, e.g. ',dice' on its own."""
    names = sorted({c.qualified_name for c in ctx.command.walk_commands() if not isinstance(c, commands.Group)
                    or getattr(c, "fallback", None)})
    names = [n for n in names if not lacks_permission(ctx.author, n)]   # don't list staff commands to members
    p = ctx.bot.db.prefix(ctx.guild.id)
    text = ", ".join(f"`{p}{n}`" for n in names)
    await ctx.send(f"Try one of: {text}", ephemeral=False)


class BetConverter(commands.Converter):
    """A bet like 500, 250k, 15% (of your cash), 'half' or 'all' (your whole cash balance)."""

    async def convert(self, ctx: commands.Context, argument: str) -> int:
        # a saved preset name (made with ,preset save) stands in for its amount
        saved = await ctx.bot.db.preset_get(ctx.guild.id, ctx.author.id, argument.strip().lower())
        if saved is not None:
            argument = saved
        ok, value = await resolve_amount(ctx.bot.db, ctx.guild.id, ctx.author.id, argument)
        if not ok:
            raise commands.BadArgument("Enter a bet like `500`, `250k`, `1.5m`, `15%` (of your cash), `half` or `all`.")
        if value is None:
            value = await ctx.bot.db.balance(ctx.guild.id, ctx.author.id)
            if value < 1:
                raise commands.BadArgument("You don't have any cash to bet.")
        else:
            limit = ctx.bot.db.bet_limit(ctx.guild.id, ctx.command.qualified_name if ctx.command else None)
            if value > limit and not await self.in_ban_match(ctx):
                raise commands.BadArgument(f"The maximum bet is {limit:,}. Use `all` to bet everything.")
        return value

    @staticmethod
    async def in_ban_match(ctx) -> bool:
        """The BAN match has its own stakes, so the server's bet limit doesn't apply to its Russian roulette."""
        if ctx.command is None or ctx.command.qualified_name != "russian roulette":
            return False
        import banmatch
        member = (await ctx.bot.db.ban_members(ctx.guild.id)).get(ctx.author.id)
        return (member is not None and member["team"] in banmatch.SIDES
                and await banmatch.running(ctx.bot.db, ctx.guild.id) is not None)


Bet = BetConverter


PERMISSION_ATTRS = {"Manage Server": "manage_guild", "Manage Roles": "manage_roles", "Administrator": "administrator"}


def has_perm(member, perm: str | None) -> bool:
    """True if the member has this restricted command's permission (None means no permission is needed)."""
    if perm is None:
        return True
    perms = member.guild_permissions
    return bool(perms.administrator or getattr(perms, PERMISSION_ATTRS.get(perm, "administrator"), False))


def lacks_permission(member, command_name: str) -> bool:
    """True if this command is restricted and the member doesn't have the permission it needs (Administrator, or a
    role an admin has been granted this command with ,permit add)."""
    if has_perm(member, config.required_permission(command_name)):
        return False
    key = next((c for c in config.GRANTABLE_COMMANDS if command_name == c or command_name.startswith(c + " ")), None)
    if key is not None:
        granted = config.COMMAND_GRANTS.get((member.guild.id, key), set())
        if any(role.id in granted for role in member.roles):
            return False
    return True


def best_gear_ids(owned: set[str], pet: bool = False) -> dict[str, str | None]:
    """The item id of the strongest owned weapon and armour (or None). pet=True looks at pet gear instead."""
    ids = {}
    for slot in ("weapon", "armour"):
        kind = f"pet_{slot}" if pet else slot
        found = [(v[3], k) for k, v in SHOP_ITEMS.items() if v[2] == kind and k in owned]
        ids[slot] = max(found)[1] if found else None
    return ids


def best_gear(owned: set[str], pet: bool = False) -> dict[str, tuple | None]:
    """Strongest owned weapon and armour as (name, emoji, value), or None. pet=True looks at pet gear instead."""
    gear = {}
    for slot in ("weapon", "armour"):
        kind = f"pet_{slot}" if pet else slot
        found = [(v[3], v[0], v[1]) for k, v in SHOP_ITEMS.items() if v[2] == kind and k in owned]
        best = max(found, default=None)
        gear[slot] = (best[1], best[2], best[0]) if best else None
    return gear


async def best_pet_level(db, guild_id: int, user_id: int, below_max: bool = False) -> tuple[str, int] | None:
    """The pet you use in train, pet duels and races, as (pet id, level). If you've favourited any pets you own, only
    those count; otherwise all your pets do. The strongest wins: rarity and level together (a random one on a tie).
    below_max=True leaves out pets already at their max level."""
    owned = {p: v for p, v in (await db.pet_levels(guild_id, user_id)).items() if p in PETS}
    favs = await db.user_favourites(guild_id, user_id)
    favourites = {p: v for p, v in owned.items() if p in favs}
    if favourites:
        owned = favourites
    if below_max:
        owned = {p: v for p, v in owned.items() if v[0] < pet_max_level(PETS[p][2])}
    if not owned:
        return None

    def level_of(p: str) -> int:
        return max(1, min(owned[p][0], pet_max_level(PETS[p][2])))

    def strength(p: str) -> float:
        return RACE_POWER[PETS[p][2]] * pet_level_mult(level_of(p))

    top = max(strength(p) for p in owned)
    pet_id = random.choice([p for p in owned if strength(p) == top])
    return pet_id, level_of(pet_id)


async def best_pet(db, guild_id: int, user_id: int, below_max: bool = False) -> str | None:
    """Your strongest pet (rarity and level), or None if you have none. below_max=True skips maxed pets."""
    best = await best_pet_level(db, guild_id, user_id, below_max)
    return best[0] if best else None


async def award_pet_xp(db, guild_id: int, user_id: int, pet_id: str, won: bool, owner: str | None = None) -> str | None:
    """Give a pet its XP for a pet duel or race. Returns a line to show, or None if it got none (on cooldown or maxed)."""
    r = await db.pet_gain_xp(guild_id, user_id, pet_id, won)
    if r is None:
        return None
    name, emoji, _ = PETS[pet_id]
    text = f"{emoji} " + (f"{owner}'s " if owner else "") + f"**{name}** +{r['gained']} XP" + (" (win)" if won else "")
    if r["max"]:
        text += f", it reached the max level **{r['level']}**! ⭐"
    elif r["leveled"]:
        text += f", it reached **level {r['level']}**! ⬆️"
    else:
        text += f" ({r['xp']}/{r['need']} to level {r['level'] + 1})"
    activity.other(guild_id, text)
    return text



# Merchants: after a member tries to buy a pet, they must wait this long before trying that same pet again.
BUY_RETRY_SECONDS = 60
_last_buy_try: dict[tuple[int, int, str], float] = {}


def buy_retry_wait(guild_id: int, user_id: int, pet_id: str) -> int:
    """Seconds this member must still wait before trying to buy this pet again (0 means they can)."""
    last = _last_buy_try.get((guild_id, user_id, pet_id))
    if last is None:
        return 0
    return max(0, math.ceil(BUY_RETRY_SECONDS - (time.monotonic() - last)))


def mark_buy_try(guild_id: int, user_id: int, pet_id: str) -> None:
    _last_buy_try[(guild_id, user_id, pet_id)] = time.monotonic()
