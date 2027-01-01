"""Tweak the economy here."""

# Text commands work as ,work ,money ,blackjack 500 ... (only staff commands also have / versions)
PREFIX = ","

CURRENCY = "🪙"   # default; each server can change it with /set currency
STARTING_BALANCE = 1000   # default; each server can change it with /set start balance
MAX_BET = 100_000

# Economy base rate: work, daily and pet bonuses all scale from this one number.
# Each server can change it with /rate change. Defaults below give the same rewards as before.
BASE_RATE = 15000
DAILY_MULTIPLIER = 5                                  # daily = base x 5 (500 at base 100)
WORK_MIN_MULTIPLIER, WORK_MAX_MULTIPLIER = 1.75, 2.0   # work = base x 1.75 to 2 (175-200 at base 100)
DAILY_COOLDOWN = 24 * 60 * 60
WORK_COOLDOWN = 60 * 60
# fish, dig and hunt: earn like work, each with its own cooldown and pay range (multiples of the base rate)
FISH_COOLDOWN = 45 * 60
DIG_COOLDOWN = 75 * 60
HUNT_COOLDOWN = 90 * 60
FISH_MULT = (1.225, 1.4)
DIG_MULT = (1.75, 2.0)
HUNT_MULT = (0.3, 2.5)
# train (pets cog): work pay times this, by the pet's rarity. A common pet trains for 60%, a legendary for 100%.
TRAIN_COOLDOWN = 60 * 60
TRAIN_FACTOR = {"Common": 0.6, "Uncommon": 0.7, "Rare": 0.8, "Epic": 0.9, "Legendary": 1.0, "Exotic": 1.2}

# /crime: like /work but riskier and better paid (rewards and fines are multiples of the base rate)
CRIME_COOLDOWN = 60 * 60
CRIME_SUCCESS_CHANCE = 0.50
CRIME_REWARD_MULT = (2.0, 5.0)
CRIME_FINE_MULT = (1.5, 2.5)

# Fines are taken from a member's cash and bank. Whatever they can't cover goes on their debt at this multiple of the
# shortfall, and is repaid automatically from their future earnings.
DEBT_MULT = 1.5
# Failing a crime puts this much less debt on you (70% less) than the full DEBT_MULT would.
CRIME_DEBT_REDUCTION = 0.70

# /slut: a quick hustle, like /crime but safer and paid less on average (rewards and fines are multiples of the base rate)
SLUT_COOLDOWN = 45 * 60
SLUT_SUCCESS_CHANCE = 0.60
SLUT_REWARD_MULT = (1.0, 3.0)
SLUT_FINE_MULT = (0.5, 1.5)

# /adventure: no pet needed. Pays 1.8x what /work pays, and waits twice as long between trips
ADVENTURE_COOLDOWN = 2 * WORK_COOLDOWN
ADVENTURE_PAY_MULT = 1.8

# Shop items. Price = base rate x ITEM_BASE_MULTIPLE x the item's price multiple, so prices follow /rate change.
# id -> (name, emoji, kind, value, price multiple, description). Duel gear: you use your best weapon and best armour.
ITEM_BASE_MULTIPLE = 100
SHOP_ITEMS = {
    # duel gear for you
    "iron_sword":     ("Iron Sword", "🗡️", "weapon", 2, 0.10, "+2 damage on every duel attack"),
    "spear":          ("Spear", "🔱", "weapon", 3, 0.15, "+3 damage on every duel attack"),
    "steel_axe":      ("Steel Axe", "🪓", "weapon", 4, 0.25, "+4 damage on every duel attack"),
    "war_hammer":     ("War Hammer", "🔨", "weapon", 5, 0.35, "+5 damage on every duel attack"),
    "dragon_blade":   ("Dragon Blade", "⚔️", "weapon", 7, 0.50, "+7 damage on every duel attack"),
    "leather_armour": ("Leather Armour", "🥋", "armour", 2, 0.10, "-2 damage from every duel attack"),
    "scale_mail":     ("Scale Mail", "🦺", "armour", 3, 0.15, "-3 damage from every duel attack"),
    "chainmail":      ("Chainmail", "⛓️", "armour", 4, 0.25, "-4 damage from every duel attack"),
    "mithril_armour": ("Mithril Armour", "💠", "armour", 5, 0.35, "-5 damage from every duel attack"),
    "plate_armour":   ("Plate Armour", "🛡️", "armour", 6, 0.50, "-6 damage from every duel attack"),
    # pet gear: used by your highest rarity pet in /pet duel
    "sharp_claws":    ("Sharpened Claws", "🦷", "pet_weapon", 2, 0.10, "+2 damage for your pet in pet duels"),
    "steel_fangs":    ("Steel Fangs", "🦴", "pet_weapon", 4, 0.25, "+4 damage for your pet in pet duels"),
    "dragon_talons":  ("Dragon Talons", "🔥", "pet_weapon", 7, 0.50, "+7 damage for your pet in pet duels"),
    "padded_collar":  ("Padded Collar", "📿", "pet_armour", 2, 0.10, "-2 damage to your pet in pet duels"),
    "excalibur":      ("Excalibur", "🗡️", "weapon", 8, 0.75, "+8 damage on every duel attack"),
    "titanium_armour": ("Titanium Armour", "🛡️", "armour", 7, 0.75, "-7 damage from every duel attack"),
    "aegis_barding":  ("Aegis Barding", "🪽", "pet_armour", 7, 0.75, "-7 damage to your pet in pet duels"),
    "celestial_talons": ("Celestial Talons", "✨", "pet_weapon", 8, 0.75, "+8 damage for your pet in pet duels"),
    "anvil":          ("Anvil", "⚒️", "tool", 0, 0.20, "Repair an item with ,repair <item>. Costs more the more worn it is"),
    "chain_barding":  ("Chain Barding", "🔗", "pet_armour", 4, 0.25, "-4 damage to your pet in pet duels"),
    "plate_barding":  ("Plate Barding", "🪖", "pet_armour", 6, 0.50, "-6 damage to your pet in pet duels"),
    # pet slots: adds to the pet limit (PET_LIMIT)
    "pet_pouch":     ("Pet Pouch", "🎒", "pet_slot", 2, 0.50, "Hold 2 more pets (5 in total)"),
    # pet finding
    "mythic_lure":    ("Mythic Lure", "🎣", "lure", 3, 1.20,
                       "Epic and Legendary pets are 3x more likely when you explore and find a wild pet"),
}
LURE_RARITIES = ("Epic", "Legendary")

# Durability (hidden from players): (guaranteed uses, most uses). A weapon is used each time its owner does a strike or heavy
# strike, armour each time its owner takes one, and the lure each time you explore. Once an item has had its guaranteed uses the
# player is told (once) that it is worn, and every further use has a growing random chance to break it. It always breaks by
# the last use. A broken item is gone and has to be bought again.
# Tiers go by item value (the number in SHOP_ITEMS): the lowest tier (2) gets 10 free uses, the second highest (6) gets 35,
# and the tiers in between step up evenly. The highest tier (7) continues the same step. Each item's max is twice its
# minimum. "lo" is the first use that can break it, so an item with F free uses has lo = F + 1.
DURABILITY = {
    "iron_sword": (11, 22), "spear": (17, 34), "steel_axe": (23, 46), "war_hammer": (30, 60), "dragon_blade": (42, 84),
    "leather_armour": (11, 22), "scale_mail": (17, 34), "chainmail": (23, 46), "mithril_armour": (30, 60), "plate_armour": (36, 72),
    "sharp_claws": (11, 22), "steel_fangs": (23, 46), "dragon_talons": (42, 84),
    "padded_collar": (11, 22), "chain_barding": (23, 46), "plate_barding": (36, 72),
    # exotic: minimum uses 30% more than before (36 -> 47); the max is unchanged
    "excalibur": (47, 72), "titanium_armour": (47, 72), "aegis_barding": (47, 72), "celestial_talons": (47, 72),
    "mythic_lure": (17, 34),
}



def item_price(item_id: str, base: int) -> int:
    return max(1, round(base * ITEM_BASE_MULTIPLE * SHOP_ITEMS[item_id][4]))


HELP_EXAMPLE = "work"

# Income commands. In a channel an admin reserves for income (/incomechannel) these only work in the income channel.
INCOME_COMMANDS = frozenset({"dig", "rob", "fish", "hunt", "slut", "work", "crime", "daily", "collect", "adventure",
                             "exploration"})
# Income commands that ignore chat activity: they work while people are typing in the channel or general chat.
TYPING_EXEMPT_COMMANDS = frozenset({"rob"})
# What a member is told when an income command is blocked in a channel. {command} and {channel} are filled in.
INCOME_NOTICE_DEFAULT = "💰 `{command}` can't be used in {channel}."
# A blocked income channel opens for income commands once this many seconds pass with no chat in it. Commands,
# bots and the names below don't count as chat.
INCOME_QUIET_SECONDS = 30
INCOME_QUIET_IGNORE_NAMES = {"bakus"}

# Commands that need a special permission. They are left out of help and listed by referee help instead.
# Matches the command and everything under it (so "add" covers "add money role"). Longest match wins.
RESTRICTED_COMMANDS = {
    "banmatch": "Administrator", "payrule": "Administrator", "pet grant": "Administrator", "tutorial": "Administrator",
    "chatmoney": "Administrator", "chatmoney set": "Administrator", "permit": "Administrator", "pet price": "Administrator", "eternalmerchant": "Administrator", "set": "Administrator", "maximum": "Administrator", "add": "Administrator", "remove": "Administrator",
    "economy": "Administrator", "autosave": "Administrator", "clean": "Administrator", "reset": "Administrator",
    "reset economy": "Administrator", "alias": "Administrator", "cooldown": "Administrator", "cooldowns": "Administrator",
    "prefix": "Administrator", "exclusive": "Administrator", "robimmunity": "Administrator", "allroles": "Administrator", "houseedge": "Administrator", "houseedge set": "Administrator", "houseedge remove": "Administrator", "petboost": "Administrator", "petboost set": "Administrator", "petboost remove": "Administrator", "stall": "Administrator", "prefix set": "Administrator", "rate change": "Administrator", "income": "Administrator", "log": "Administrator",
    "money audit": "Administrator", "forcequit": "Administrator", "shop add": "Administrator", "shop remove": "Administrator", "shop price": "Administrator", "pet add": "Administrator", "pet remove": "Administrator", "pet move": "Administrator", "pet xpset": "Administrator", "pet spawn": "Administrator",
    "incomechannel": "Administrator", "incomemessage": "Administrator", "lock": "Administrator", "unlock": "Administrator", "block": "Administrator", "unblock": "Administrator", "blocked": "Administrator",
    "invitereward": "Administrator", "invitelog": "Administrator", "bountyboard": "Administrator",
    "servergoal": "Administrator", "event": "Administrator", "undo": "Administrator", "announce": "Administrator",
}


# Extra roles allowed to use a command that normally needs Administrator: (guild id, command) -> role ids.
# Filled from the database; set with ,permit add.
COMMAND_GRANTS: dict[tuple[int, str], set[int]] = {}
GRANTABLE_COMMANDS = ("forcequit",)


# Admin commands that are prefix only: no / version. Their permission checks don't change, and they stay on referee help.
PREFIX_ONLY_ADMIN = {
    "alias", "banmatch", "clean leaderboard", "cooldown", "cooldowns", "eternalmerchant", "exclusive", "income",
    "maximum", "money audit", "rate", "pet xpset", "set currency", "announce",
}


# Free commands that still get a / version (everything else free is text-only, see bot.prune_free_slash_commands)
FREE_SLASH = {"download"}

# Commands that also work in a direct message with the bot, typed with the prefix. Everything else is server-only.
DM_COMMANDS = {"download"}

# Servers where every command works, besides the home server (GUILD_ID). Each server has its own economy and settings.
EXTRA_SERVERS = {1588674824560058512}

# Commands that work in any server the bot is in, not only the home server (GUILD_ID)
ANY_SERVER_COMMANDS = {"download"}


def dm_command_allowed(content: str) -> bool:
    """True when a direct message is a command that works in DMs (typed with PREFIX)."""
    if not content.startswith(PREFIX):
        return False
    words = content[len(PREFIX):].split()
    return bool(words) and words[0].lower() in DM_COMMANDS


def slash_allowed(command_name: str) -> bool:
    """False for commands (or groups) that are prefix only."""
    return not any(command_name == x or command_name.startswith(x + " ") for x in PREFIX_ONLY_ADMIN)


def required_permission(command_name: str) -> str | None:
    best = None
    for key, perm in RESTRICTED_COMMANDS.items():
        if (command_name == key or command_name.startswith(key + " ")) and (best is None or len(key) > len(best[0])):
            best = (key, perm)
    return best[1] if best else None


# Pet races: how strong each rarity is. A runner's chance to win = its power / total power of the 6 runners,
# and bets pay HOUSE_EDGE / that chance, so the odds always match the real chances.
RACE_POWER = {"Common": 10, "Uncommon": 14, "Rare": 20, "Epic": 30, "Legendary": 45, "Exotic": 54}   # Exotic is 20% above Legendary
RACE_LOBBY_SECONDS = 30
RACE_BET_SECONDS = 25
RACE_WIN_PURSE_MULT = 5      # the owner of the winning pet earns base rate x this (0 = off)

# /pet duel: your highest rarity pet fights with these base stats (health, attack bonus) plus any pet gear
PET_DUEL_STATS = {"Common": (60, 0), "Uncommon": (65, 1), "Rare": (70, 2), "Epic": (80, 3),
                  "Legendary": (90, 5), "Exotic": (108, 6)}   # Exotic is 20% above Legendary

# /pet merchant: 3 random Rare+ pets for sale. Price = base rate x multiple. Tier odds match the exploration find rates.
MERCHANT_COOLDOWN = 36 * 60 * 60
MERCHANT_OFFERS = 3
# The merchant that roams into channels (like wild pets) has a bigger stock, and its odds for higher tiers are a
# little better than the ,pet merchant's. MERCHANT_SPAWN_SHARE is how often a spawn is the merchant instead of a pet.
NATURAL_MERCHANT_OFFERS = 6
NATURAL_MERCHANT_SECONDS = 15 * 60     # the roaming merchant stays this long
NATURAL_MERCHANT_TIER_BOOST = {"Rare": 1.1, "Epic": 1.25, "Legendary": 1.25}
MERCHANT_SPAWN_SHARE = 0.25
# The eternal merchant: one designated channel, a fresh stock of this many pets every day (UTC) at twice the price.
ETERNAL_MERCHANT_OFFERS = 3
ETERNAL_MERCHANT_PRICE_MULT = 2
ETERNAL_CHECK_SECONDS = 600
MERCHANT_PRICE_MULT = {"Rare": 15, "Epic": 50, "Legendary": 75}
# Every pet's default price is scaled from the Legendary price by its rarity (see merchant_base_price).
LEGENDARY_PET_PRICE = 35_000_000
# Wild pets sometimes come with pet armour. This is the chance per encounter, and which armour (weights).
WILD_ARMOUR_CHANCE = 0.03
WILD_ARMOUR_WEIGHTS = {"padded_collar": 6, "chain_barding": 3, "plate_barding": 1}

# Default per-user cooldowns in seconds. Admins can change any command's cooldown per server with /cooldown set.
GAME_COOLDOWN = 30      # every game command (blackjack, crash, duel...)
DEFAULT_COOLDOWN = 3    # every other command (balance, help, shop...)

# Game lobbies: every bet game lets other players join before it starts
GAME_LOBBY_SECONDS = 30
GAME_LOBBY_MAX = 8


def daily_amount(base: int) -> int:
    return max(1, round(base * DAILY_MULTIPLIER))


def work_range(base: int) -> tuple[int, int]:
    low = max(1, round(base * WORK_MIN_MULTIPLIER))
    return low, max(low, round(base * WORK_MAX_MULTIPLIER))

# Exploration (/exploration): same pay and cooldown as work. Each one has this chance to run into a wild pet.
# You must duel the wild pet and win to catch it. Set to 1 while testing, then back down.
# Pets a member can hold at once (duplicates count). Shop items of kind "pet_slot" add to this.
PET_LIMIT = 3
# Chat money: members earn this much for a message, once per cooldown (set with ,chatmoney set; 0 turns it off).
CHAT_MONEY_AMOUNT = 5
CHAT_MONEY_COOLDOWN = 60
EXPLORE_PET_CHANCE = 0.20
# Role pet boosts (set with `petboost`): a member's best boosted role adds up to this many percent to the odds
# of Epic and Legendary pets when exploring and at the pet merchant.
PET_BOOST_MAX_PERCENT = 10
# Wild pets are this much stronger (health and attack) than the same rarity in a pet duel.
# 1.723 makes an Uncommon at level 5 have START_HP (70), the same health as a player's base duel stats.
WILD_PET_BOOST = 1.723


# Pet levels. The stats in PET_DUEL_STATS and RACE_POWER are those of a pet at PET_REFERENCE_LEVEL, the max level of
# every rarity except Legendary. Every level below it takes PET_LEVEL_STAT_STEP off, so a level 1 pet has 52.5% of them.
PET_MAX_LEVEL = 20
PET_REFERENCE_LEVEL = 20
PET_LEGENDARY_EXTRA_LEVELS = 5        # Legendary pets can reach level 25, with 12.5% more than the base stats
PET_LEVEL_STAT_STEP = 0.025           # 2.5% of the base stats per level
# Wild pet spawns: every message sent in a channel has SPAWN_CHANCE to bring a wild pet into it. A channel can't get
# another natural spawn until SPAWN_COOLDOWN_SECONDS after the last one. SPAWN_RARE_BOOST multiplies the odds of
# every rarity above Common, so rarer pets come up more often than they do when exploring.
SPAWN_CHANCE = 1 / 500                # chance per message sent in the channel
SPAWN_COOLDOWN_SECONDS = 2 * 60 * 60  # a channel gets at most one natural spawn per this long
SPAWN_GRACE_SECONDS = 10              # the member whose message caused a spawn gets first go at it for this long
SPAWN_LIFETIME_SECONDS = 15 * 60      # how long a spawn waits to be fought
SPAWN_RARE_BOOST = 2

WILD_PET_SPAWN_MIN_LEVEL = 5          # a wild pet you fight starts at a random level from here...
WILD_PET_SPAWN_MAX_LEVEL = 15         # ...to here
PET_HELPER_SHARE = 0.5               # a random pet you own adds this share of its attack to your fight
WILD_PET_MAX_LEVEL = 5                # a wild pet you tame starts at a random level from 1 to this.
                                      # Wild pets themselves fight and race at their max level stats.

# Pet XP. A pet earns XP when it takes part in a pet duel or a race (double for a win), at most once per cooldown.
# Admins change these per server with /pet xpset. XP to go from level L to L+1 = level_base x L.
PET_XP_DEFAULTS = {"gain": 10, "win_multiplier": 2, "cooldown": 15, "level_base": 30}     # cooldown is in minutes
PET_XP_LIMITS = {"gain": (1, 1000), "win_multiplier": (1, 10), "cooldown": (0, 1440), "level_base": (1, 10000)}


PET_EXOTIC_EXTRA_LEVELS = 10          # Exotic pets can reach level 30


def pet_max_level(rarity: str) -> int:
    if rarity == "Exotic":
        return PET_MAX_LEVEL + PET_EXOTIC_EXTRA_LEVELS
    return PET_MAX_LEVEL + (PET_LEGENDARY_EXTRA_LEVELS if rarity == "Legendary" else 0)


def is_unsellable_pet(pet_id: str) -> bool:
    """Exotic pets can't be sold to the merchant, traded or listed on the market."""
    return PETS[pet_id][2] == "Exotic"


def pet_level_mult(level: int) -> float:
    """Share of the base stats a pet of this level has (1.0 at level 20, 0.525 at level 1, 1.125 at level 25)."""
    return 1 + PET_LEVEL_STAT_STEP * (level - PET_REFERENCE_LEVEL)


def _scaled_stats(rarity: str, level: int, boost: float = 1.0) -> tuple[int, int]:
    level = max(1, min(level, pet_max_level(rarity)))
    m = pet_level_mult(level) * boost
    hp, atk = PET_DUEL_STATS[rarity]
    return max(1, int(hp * m + 0.5)), int(atk * m + 0.5)


def pet_stats_at(rarity: str, level: int) -> tuple[int, int]:
    """(health, attack bonus) of a pet of this rarity and level in a pet duel."""
    return _scaled_stats(rarity, level)


def wild_pet_stats(rarity: str, level: int | None = None) -> tuple[int, int]:
    """Stats of a wild pet: its max level stats (or those of a given level), plus WILD_PET_BOOST."""
    return _scaled_stats(rarity, pet_max_level(rarity) if level is None else level, WILD_PET_BOOST)

# Rarity tiers: name -> (weight, emoji). A find picks a tier by weight, then a random pet from that tier.
RARITIES = {
    "Common":    (60, "⚪"),
    "Uncommon":  (25, "🟢"),
    "Rare":      (10, "🔵"),
    "Epic":      (4,  "🟣"),
    "Legendary": (1,  "🟡"),
    # Exotic is never rolled by spawns, exploring or the merchants (weight 0). Only the exclusive market item gives it.
    "Exotic":    (0,  "🔴"),
}
# id -> (name, emoji, rarity). Add as many as you like (don't change an id once people own it).
PETS = {
    "mouse":    ("Mouse",    "🐭", "Common"),
    "goldfish": ("Goldfish", "🐟", "Common"),
    "hamster":  ("Hamster",  "🐹", "Common"),
    "frog":     ("Frog",     "🐸", "Common"),
    "turtle":   ("Turtle",   "🐢", "Common"),
    "duck":     ("Duck",     "🦆", "Common"),
    "snail":    ("Snail",    "🐌", "Common"),
    "chick":    ("Chick",    "🐥", "Common"),
    "cat":      ("Cat",      "🐱", "Uncommon"),
    "dog":      ("Dog",      "🐶", "Uncommon"),
    "rabbit":   ("Rabbit",   "🐰", "Uncommon"),
    "parrot":   ("Parrot",   "🦜", "Uncommon"),
    "hedgehog": ("Hedgehog", "🦔", "Uncommon"),
    "pig":      ("Pig",      "🐷", "Uncommon"),
    "fox":      ("Fox",      "🦊", "Rare"),
    "owl":      ("Owl",      "🦉", "Rare"),
    "raccoon":  ("Raccoon",  "🦝", "Rare"),
    "penguin":  ("Penguin",  "🐧", "Rare"),
    "otter":    ("Otter",    "🦦", "Rare"),
    "koala":    ("Koala",    "🐨", "Rare"),
    "panda":    ("Panda",    "🐼", "Epic"),
    "tiger":    ("Tiger",    "🐯", "Epic"),
    "wolf":     ("Wolf",     "🐺", "Epic"),
    "lion":     ("Lion",     "🦁", "Epic"),
    "unicorn":  ("Unicorn",  "🦄", "Legendary"),
    "dragon":   ("Dragon",   "🐉", "Legendary"),
    "phoenix":  ("Phoenix",  "🦅", "Legendary"),
    # Exotic pets: only from the exclusive market item. They can't be sold, traded or listed.
    "kraken":    ("Kraken",    "🐙", "Exotic"),
    "pegasus":   ("Pegasus",   "🐎", "Exotic"),
    "leviathan": ("Leviathan", "🐋", "Exotic"),
}

# Custom pets are made by admins with /pet add. Their ids look like c<server id>:<name>, so they only belong to that server.
MAX_CUSTOM_PETS = 100


def custom_guild(pet_id: str) -> int | None:
    """The server a custom pet belongs to, or None for a built-in pet."""
    if pet_id.startswith("c") and ":" in pet_id:
        return int(pet_id[1:].split(":", 1)[0])
    return None


# Selling a pet (pet sell): PET_SELL_RATE of its merchant price, plus PET_SELL_LEVEL_BONUS for every level above 1.
# The merchant only sells Rare, Epic and Legendary, so Common and Uncommon use these multiples of the base rate instead.
PET_SELL_RATE = 0.80
PET_SELL_LEVEL_BONUS = 0.0   # selling is a flat share of the merchant price
PET_SELL_LOW_MULT = {"Common": 1, "Uncommon": 3}


# Exotic gear is exclusive: it can't be bought from the shop or sold.
EXOTIC_ITEMS = {"excalibur", "titanium_armour", "aegis_barding", "celestial_talons"}

# Repairing with an Anvil: the full price is this share of the item's price, paid in proportion to how worn it is.
# 0.6 means a full repair costs 60% of the shop price, 40% cheaper than buying the item again.
REPAIR_COST_SHARE = 0.6

# Repair failure: a failed repair breaks the item (the cost is still paid). The chance grows with each repair
# the item has had: a fresh repair has REPAIR_FAIL_BASE, and it adds REPAIR_FAIL_STEP for every earlier repair.
REPAIR_FAIL_BASE = 0.05
REPAIR_FAIL_STEP = 0.05
REPAIR_FAIL_CAP = 0.75
# Exotic items can't fail a repair until they have had 300% of their durability repaired in total. This isn't shown.
EXOTIC_REPAIR_SAFE_SHARE = 3.0


def repair_failure_chance(item_id: str, repairs: int, restored: int) -> float:
    """Chance a repair breaks the item. repairs = earlier repairs of this item, restored = durability repaired so far."""
    if item_id in EXOTIC_ITEMS and restored < EXOTIC_REPAIR_SAFE_SHARE * DURABILITY[item_id][1]:
        return 0.0
    return min(REPAIR_FAIL_CAP, REPAIR_FAIL_BASE + REPAIR_FAIL_STEP * repairs)


def merchant_base_price(base_rate: int, pet_id: str) -> int:
    """The default merchant price for a pet (admins can change it with ,pet price)."""
    rarity = PETS[pet_id][2]
    mult = MERCHANT_PRICE_MULT.get(rarity, PET_SELL_LOW_MULT.get(rarity, 1))
    if rarity == "Exotic":
        mult = MERCHANT_PRICE_MULT["Legendary"] * 1.5          # exotic costs 150% of the top tier
    # base_rate no longer sets pet prices: a Legendary pet is always LEGENDARY_PET_PRICE
    return max(1, round(LEGENDARY_PET_PRICE * mult / MERCHANT_PRICE_MULT["Legendary"]))


def pet_sell_value(base_rate: int, pet_id: str, level: int, merchant_price: int | None = None) -> int:
    """What a pet sells for: 80% of what the pet merchant charges for it."""
    if merchant_price is None:
        merchant_price = merchant_base_price(base_rate, pet_id)
    bonus = 1 + PET_SELL_LEVEL_BONUS * (max(level, 1) - 1)
    return max(1, round(merchant_price * PET_SELL_RATE * bonus))


# Hidden pet bonuses: each pet quietly adds a share of one income command's pay while you own it. The share depends
# on rarity. The command is picked by a fixed hash of the pet's id, unless listed in the overrides. Players learn the
# mechanic from the tutorial, not the exact pairings.
HIDDEN_PET_BONUS_PCT = {"Common": 0.01, "Uncommon": 0.02, "Rare": 0.03, "Epic": 0.04, "Legendary": 0.05, "Exotic": 0.06}
HIDDEN_PET_BONUS_COMMANDS = ["work", "daily", "exploration", "adventure", "fish", "dig", "hunt", "crime", "slut", "collect"]
HIDDEN_PET_BONUS_OVERRIDES = {"unicorn": "work", "frog": "collect"}


def pet_hidden_bonus(pet_id: str) -> tuple[str, float]:
    """(income command, share of its pay) for a pet. Same answer every time."""
    import zlib
    rarity = PETS[pet_id][2]
    command = HIDDEN_PET_BONUS_OVERRIDES.get(pet_id) or HIDDEN_PET_BONUS_COMMANDS[
        zlib.crc32(pet_id.encode()) % len(HIDDEN_PET_BONUS_COMMANDS)]
    return command, HIDDEN_PET_BONUS_PCT[rarity]


# Transmute: turn a pet into another pet of the same rarity for this share of its price. Levels don't carry over.
TRANSMUTE_COST_SHARE = 0.10


def pets_for(guild_id: int) -> dict:
    """The pets a server can find: the built-in ones plus that server's custom pets."""
    return {p: v for p, v in PETS.items() if custom_guild(p) in (None, guild_id)}


# Pets pay bonuses: each pet you own gets a roll on every /work and /daily.
# rarity -> (chance per pet, max bonus as a multiple of the base rate). The bonus is 50-100% of that maximum.
PET_BONUS = {
    "Common":    (0.05, 0.10),
    "Uncommon":  (0.08, 0.20),
    "Rare":      (0.12, 0.40),
    "Epic":      (0.18, 0.75),
    "Legendary": (0.25, 1.50),
    "Exotic":    (0.30, 1.80),   # 20% above Legendary
}
# Exploration and adventure pay more if you own a pet: the best pet you own (by rarity) adds this share to the pay.
PET_PAY_BOOST = {"Common": 0.15, "Uncommon": 0.19, "Rare": 0.22, "Epic": 0.26, "Legendary": 0.30, "Exotic": 0.30}

# Typed shortcuts for multi word commands (prefix only), e.g. ",hl 100" runs ",higher lower 100"
SHORTCUTS = {
    "slots": "slot machine", "hl": "higher lower", "rr": "russian roulette", "rps": "rock paper scissors",
    "ou": "dice over under", "hld": "high low dice", "pd": "poker dice", "sb": "sic bo",
    "tcp": "three card poker", "wof": "wheel of fortune",
    "rd": "red dog", "gn": "guess number",
}

# Higher-lower and russian roulette pay out at fair odds times this (0.97 = 3% house edge)
HOUSE_EDGE = 0.97
# The house edge for whoever is acting right now (a multiplier like HOUSE_EDGE). Set from their roles
# before each command and button click; None means the server-wide HOUSE_EDGE. Admins set role edges with `houseedge`.
from contextvars import ContextVar
ACTIVE_HOUSE_EDGE: ContextVar = ContextVar("active_house_edge", default=None)
_edge_lookup = None


def set_edge_lookup(fn):
    global _edge_lookup
    _edge_lookup = fn


def apply_house_edge(guild_id, role_ids):
    ACTIVE_HOUSE_EDGE.set(_edge_lookup(guild_id, role_ids) if (_edge_lookup and guild_id) else None)


def house_edge() -> float:
    return ACTIVE_HOUSE_EDGE.get() or HOUSE_EDGE
EXTRA_HOUSE_EDGE = 0.02        # taken off every house-game win on top of HOUSE_EDGE

# /rob
ROB_COOLDOWN = 36 * 60 * 60
ROB_SUCCESS_CHANCE = 0.40
ROB_STEAL_MIN, ROB_STEAL_MAX = 0.40, 0.90   # share of the victim's cash
ROB_MIN_VICTIM = 100                         # can't rob people with less than this
# Members with the rob immunity role (set with robimmunity) can't be robbed.

# Commands whose cooldown is stored in the database (so it survives restarts and pays out safely). Command name -> default seconds.
NO_COOLDOWN = {"quit", "forcequit", "download"}      # leaving a game and downloading are never rate limited (admins can still set one)

COMMAND_COOLDOWNS = {
    "daily": DAILY_COOLDOWN, "work": WORK_COOLDOWN, "crime": CRIME_COOLDOWN, "slut": SLUT_COOLDOWN, "rob": ROB_COOLDOWN,
    "adventure": ADVENTURE_COOLDOWN, "pet merchant": MERCHANT_COOLDOWN, "exploration": WORK_COOLDOWN,
    "fish": FISH_COOLDOWN, "dig": DIG_COOLDOWN, "hunt": HUNT_COOLDOWN, "train": TRAIN_COOLDOWN,
}


# Per-server currency symbols (filled from the database at startup, changed by /set currency)
_symbols: dict[int, str] = {}


def set_symbol(guild_id: int, symbol: str):
    _symbols[guild_id] = symbol


def symbol(guild_id: int | None = None) -> str:
    return _symbols.get(guild_id, CURRENCY)


def fmt(n: int, guild_id: int | None = None) -> str:
    return f"{_symbols.get(guild_id, CURRENCY)} {n:,}"


# Pet trading and the pet market.
PET_TRADE_MIN_SHARE = 0.10     # a level 1 pet is worth this share of its merchant price; a max level pet is worth all of it
PET_TRADE_SECONDS = 120        # how long a trade offer waits for an answer
PET_MARKET_PAGE = 8            # listings per page
PET_MARKET_MAX_PRICE = 1_000_000_000_000
WISHLIST_MAX = 20              # pets a member can wishlist
# The exclusive market item: rotates every 4 hours, 20% off. 1% of rotations give an exotic item.
EXCLUSIVE_ROTATION_SECONDS = 4 * 60 * 60
EXCLUSIVE_DISCOUNT = 0.20
EXCLUSIVE_EXOTIC_CHANCE = 0.01
EXCLUSIVE_FLIP_COST = 1_000_000   # the Flip button: re-rolls the item now and restarts the 4 hour timer
EXCLUSIVE_PET_SHARE = 0.5      # the rest is a shop item, half the time a pet


def pet_trade_value(price: int, pet_id: str, level: int) -> int:
    """What a pet is worth in coins in a trade: scales with its level, from PET_TRADE_MIN_SHARE at level 1
    up to its full merchant price at its max level."""
    top = pet_max_level(PETS[pet_id][2])
    level = min(max(level, 1), top)
    share = PET_TRADE_MIN_SHARE + (1 - PET_TRADE_MIN_SHARE) * (level - 1) / max(1, top - 1)
    return max(1, round(price * share))



def apply_pet_boost(tiers, probs, pet_boost: float):
    """Multiply the Epic and Legendary chances by (1 + pet_boost), exactly. A 10% boost turns a 1% Legendary chance into
    1.1%. The other tiers give up the extra between them, so the chances still add up to 100%."""
    if not pet_boost:
        return list(probs)
    epic_legendary = [t in LURE_RARITIES for t in tiers]
    el_old = sum(p for p, e in zip(probs, epic_legendary) if e)
    rest_old = 1 - el_old
    if el_old <= 0 or rest_old <= 0:
        return list(probs)
    el_new = min(el_old * (1 + pet_boost), 1.0)
    rest_factor = (1 - el_new) / rest_old
    return [p * (1 + pet_boost) if e else p * rest_factor for p, e in zip(probs, epic_legendary)]
