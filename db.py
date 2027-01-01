import asyncio
import datetime
import hashlib
import json
import glob
import logging
import os
import random
import shutil
import sqlite3
import time

import aiosqlite

import activity
import config

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        balance    INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
        bank       INTEGER NOT NULL DEFAULT 0,          -- may go negative (debt from !remove)
        debt       INTEGER NOT NULL DEFAULT 0 CHECK (debt >= 0),
        last_daily REAL    NOT NULL DEFAULT 0,
        last_work  REAL    NOT NULL DEFAULT 0,
        last_rob   REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shop (
        guild_id INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        price    INTEGER NOT NULL CHECK (price > 0),
        PRIMARY KEY (guild_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS aliases (
        guild_id INTEGER NOT NULL,
        alias    TEXT    NOT NULL,
        target   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, alias)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS command_cooldowns (
        guild_id INTEGER NOT NULL,
        command  TEXT    NOT NULL,
        seconds  INTEGER NOT NULL CHECK (seconds >= 0),
        PRIMARY KEY (guild_id, command)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shop_prices (
        guild_id INTEGER NOT NULL,
        item_id  TEXT    NOT NULL,
        price    INTEGER NOT NULL CHECK (price > 0),
        PRIMARY KEY (guild_id, item_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS custom_pets (
        guild_id INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        name     TEXT    NOT NULL,
        emoji    TEXT    NOT NULL,
        rarity   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, pet_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pets (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        count    INTEGER NOT NULL DEFAULT 1,
        level    INTEGER NOT NULL DEFAULT 1,
        xp       INTEGER NOT NULL DEFAULT 0,
        last_xp  REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, pet_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pet_xp_settings (
        guild_id INTEGER NOT NULL,
        key      TEXT    NOT NULL,
        value    REAL    NOT NULL,
        PRIMARY KEY (guild_id, key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS item_wear (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        item_id  TEXT    NOT NULL,
        uses     INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, item_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS items (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        item_id  TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, item_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS guild_settings (
        guild_id      INTEGER PRIMARY KEY,
        currency      TEXT,
        start_balance INTEGER,
        max_cash      INTEGER,
        max_bank      INTEGER,
        audit_channel INTEGER,
        base_rate     INTEGER,
        prefix        TEXT,
        max_bet       INTEGER,
        chat_amount   INTEGER,
        chat_cooldown INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS game_bet_limits (
        guild_id INTEGER NOT NULL,
        command  TEXT    NOT NULL,
        amount   INTEGER NOT NULL CHECK (amount > 0),
        PRIMARY KEY (guild_id, command)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS role_income (
        guild_id INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        amount   INTEGER NOT NULL CHECK (amount > 0),
        cooldown INTEGER NOT NULL CHECK (cooldown >= 0),
        PRIMARY KEY (guild_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS role_income_claims (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        last     REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, role_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS role_house_edge (
        guild_id INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        percent  REAL    NOT NULL CHECK (percent >= 0 AND percent < 100),
        PRIMARY KEY (guild_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS role_pet_boost (
        guild_id INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        percent  REAL    NOT NULL CHECK (percent >= 0 AND percent <= 10),
        PRIMARY KEY (guild_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doall_roles (
        guild_id INTEGER NOT NULL,
        role_id  INTEGER NOT NULL,
        PRIMARY KEY (guild_id, role_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS log_channels (
        guild_id   INTEGER NOT NULL,
        kind       TEXT    NOT NULL,
        channel_id INTEGER NOT NULL,
        PRIMARY KEY (guild_id, kind)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS reminders (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id   INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        command    TEXT    NOT NULL,
        due        REAL    NOT NULL
    )
    """,    """
    CREATE TABLE IF NOT EXISTS pet_favourites (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, pet_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS command_grants (
        guild_id INTEGER NOT NULL,
        command  TEXT    NOT NULL,
        role_id  INTEGER NOT NULL,
        PRIMARY KEY (guild_id, command, role_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS pet_prices (
        guild_id INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        price    INTEGER NOT NULL,
        PRIMARY KEY (guild_id, pet_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS item_repairs (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        item_id  TEXT    NOT NULL,
        repairs  INTEGER NOT NULL DEFAULT 0,
        restored INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, item_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS pay_rules (
        guild_id INTEGER PRIMARY KEY,
        enabled  INTEGER NOT NULL DEFAULT 0,
        base     INTEGER NOT NULL DEFAULT 300000,
        percent  INTEGER NOT NULL DEFAULT 125,
        penalty  INTEGER NOT NULL DEFAULT 0,
        warnings INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pay_warnings (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        source   TEXT    NOT NULL,
        account  TEXT    NOT NULL,
        delta    INTEGER NOT NULL,
        ts       REAL    NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ledger_guild_ts ON ledger (guild_id, ts)
    """,
    """
    CREATE TABLE IF NOT EXISTS ban_matches (
        guild_id    INTEGER PRIMARY KEY,
        active      INTEGER NOT NULL DEFAULT 0,
        start_ts    REAL,
        end_ts      REAL,
        item        TEXT,
        channel_id  INTEGER,
        prize       INTEGER NOT NULL DEFAULT 0,
        team_start  INTEGER NOT NULL DEFAULT 10000000,
        winner      TEXT,
        data        TEXT    NOT NULL DEFAULT '{}'
    )
    """,
    # players' own money, put aside while they play the BAN match
    """
    CREATE TABLE IF NOT EXISTS ban_wallets (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        balance  INTEGER NOT NULL,
        bank     INTEGER NOT NULL,
        debt     INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    # every BAN match gamble. An open one holds its players' stakes
    """
    CREATE TABLE IF NOT EXISTS ban_games (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        kind     TEXT    NOT NULL,
        stakes   TEXT    NOT NULL,
        life     INTEGER NOT NULL DEFAULT 0,
        status   TEXT    NOT NULL DEFAULT 'open',
        payouts  TEXT    NOT NULL DEFAULT '{}',
        died     TEXT    NOT NULL DEFAULT '[]',
        at       REAL    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ban_members (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        team     TEXT    NOT NULL,
        role     TEXT    NOT NULL DEFAULT '',
        robber   INTEGER NOT NULL DEFAULT 0,
        dead     INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ban_daily (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        kind     TEXT    NOT NULL,
        day      TEXT    NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, kind, day)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS random_bounty_state (
        guild_id INTEGER PRIMARY KEY,
        last_at  REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bank_tax_state (
        guild_id INTEGER PRIMARY KEY,
        last_at  REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS update_state (
        guild_id INTEGER PRIMARY KEY,
        build    INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pet_unlocks (
        guild_id INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, pet_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS exclusive_state (
        guild_id INTEGER PRIMARY KEY,
        data     TEXT    NOT NULL
    )
    """,    """
    CREATE TABLE IF NOT EXISTS pet_wishes (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, pet_id)
    )
    """,    """
    CREATE TABLE IF NOT EXISTS pet_market (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id  INTEGER NOT NULL,
        seller_id INTEGER NOT NULL,
        pet_id    TEXT    NOT NULL,
        level     INTEGER NOT NULL,
        price     INTEGER NOT NULL,
        listed_at REAL    NOT NULL
    )
    """,    """
    CREATE TABLE IF NOT EXISTS locked_channels (
        guild_id   INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        PRIMARY KEY (guild_id, channel_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blocked_commands (
        guild_id   INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        command    TEXT    NOT NULL,
        PRIMARY KEY (guild_id, channel_id, command)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS eternal_merchant (
        guild_id   INTEGER PRIMARY KEY,
        channel_id INTEGER NOT NULL,
        message_id INTEGER,
        stock      TEXT    NOT NULL DEFAULT '',
        sold       TEXT    NOT NULL DEFAULT '',
        day        TEXT    NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS income_notice (
        guild_id INTEGER PRIMARY KEY,
        text     TEXT    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS income_restricted (
        guild_id   INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        PRIMARY KEY (guild_id, channel_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS invite_rewards (
        guild_id INTEGER PRIMARY KEY,
        amount   INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS staff_log (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        at       REAL NOT NULL,
        text     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS command_usage (
        guild_id INTEGER NOT NULL,
        command  TEXT NOT NULL,
        uses     INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, command)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS announcements (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id      INTEGER NOT NULL,
        channel_id    INTEGER NOT NULL,
        text          TEXT NOT NULL,
        every_minutes INTEGER NOT NULL,
        next_at       REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dash_sessions (
        sid         TEXT PRIMARY KEY,
        user_id     INTEGER NOT NULL,
        name        TEXT NOT NULL,
        csrf        TEXT NOT NULL,
        expires     REAL NOT NULL,
        fresh_until REAL NOT NULL,
        last_seen   REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS money_actions (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        actor_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        cash     INTEGER NOT NULL DEFAULT 0,
        bank     INTEGER NOT NULL DEFAULT 0,
        at       REAL NOT NULL,
        undone   INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_streaks (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        streak   INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS quest_progress (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        day      INTEGER NOT NULL,
        quest    TEXT NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        done     INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, day, quest)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bounty_bonus (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        day      INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, day)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bounty_state (
        guild_id INTEGER PRIMARY KEY,
        last_day INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS gifts (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id  INTEGER NOT NULL,
        sender_id INTEGER NOT NULL,
        user_id   INTEGER NOT NULL,
        amount    INTEGER NOT NULL,
        message   TEXT NOT NULL DEFAULT '',
        opened    INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS season_results (
        guild_id INTEGER NOT NULL,
        season   TEXT NOT NULL,
        rank     INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        net      INTEGER NOT NULL,
        PRIMARY KEY (guild_id, season, rank)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS season_state (
        guild_id    INTEGER PRIMARY KEY,
        last_season TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS server_goal (
        guild_id INTEGER PRIMARY KEY,
        target   INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goal_progress (
        guild_id INTEGER NOT NULL,
        week     INTEGER NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        reached  INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, week)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goal_members (
        guild_id INTEGER NOT NULL,
        week     INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        PRIMARY KEY (guild_id, week, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS server_events (
        guild_id INTEGER PRIMARY KEY,
        kind     TEXT NOT NULL,
        until    REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS game_history (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        game     TEXT NOT NULL,
        bet      INTEGER NOT NULL,
        net      INTEGER NOT NULL,
        at       REAL NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS game_history_by_player ON game_history (guild_id, user_id, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS invite_joins (
        guild_id   INTEGER NOT NULL,
        member_id  INTEGER NOT NULL,
        inviter_id INTEGER NOT NULL,
        joined_at  REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, member_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS player_bounties (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id    INTEGER NOT NULL,
        placer_id   INTEGER NOT NULL,
        target_id   INTEGER NOT NULL,
        amount      INTEGER NOT NULL,
        game        TEXT,
        status      TEXT NOT NULL DEFAULT 'open',
        claimed_by  INTEGER,
        created_at  REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pet_nicknames (
        guild_id  INTEGER NOT NULL,
        user_id   INTEGER NOT NULL,
        pet_id    TEXT    NOT NULL,
        nickname  TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, pet_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pet_sales (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        pet_id   TEXT    NOT NULL,
        level    INTEGER NOT NULL,
        price    INTEGER NOT NULL,
        at       REAL    NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS pet_sales_by_pet ON pet_sales (guild_id, pet_id, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS bet_presets (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        name     TEXT    NOT NULL,
        amount   TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS lobby_ping (
        guild_id INTEGER PRIMARY KEY,
        role_id  INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS digest_state (
        guild_id INTEGER PRIMARY KEY,
        day      TEXT    NOT NULL
    )
    """,
]

COOLDOWN_COLUMNS = ("last_daily", "last_work", "last_rob", "last_crime", "last_slut", "last_adventure", "last_merchant",
                    "last_exploration", "last_chat", "last_fish", "last_dig", "last_hunt", "last_train")
SETTING_KEYS = ("currency", "start_balance", "max_cash", "max_bank", "audit_channel", "base_rate", "prefix", "max_bet",
                "chat_amount", "chat_cooldown", "rob_immune_role")
NO_CAP = 2**62
# Tables holding what admins set up with commands. Saved every hour by the autosave cog.
LEDGER_DAYS = 30        # how long money changes are kept for the chart command

SNAPSHOT_TABLES = ("guild_settings", "pay_rules", "pay_warnings", "aliases", "command_cooldowns", "shop_prices", "shop", "game_bet_limits",
                   "role_income", "log_channels", "command_grants", "pet_prices", "pet_xp_settings", "custom_pets",
                   "locked_channels", "blocked_commands", "income_restricted",
                   "income_notice", "doall_roles", "role_house_edge", "role_pet_boost", "invite_rewards")
RESTORE_KEEP_EXTRA = ("custom_pets",)
# Tables holding what players own and earn: everyone's cash, bank, debt and cooldowns, pets (with levels and xp),
# items and their wear, favourites, role income claims, pending reminders and the Eternal Merchant's stock.
# Saved by the autosave cog together with the settings above.
DATA_TABLES = ("users", "pets", "items", "item_wear", "pet_favourites", "role_income_claims", "reminders",
               "eternal_merchant", "pet_unlocks",
               # a running BAN match, with the players' own money that was put aside for it
               "ban_matches", "ban_members", "ban_daily", "ban_wallets", "ban_games")


def data_dir() -> str | None:
    """The folder that survives restarts and updates. Set DATA_DIR, or on Railway it's the attached Volume
    (RAILWAY_VOLUME_MOUNT_PATH). None means data is kept inside the bot's own folder, which hosts can wipe."""
    return os.getenv("DATA_DIR") or os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or None


FEATURED_DISCOUNT = 0.25     # the weekly featured items cost this much less


def week_key(now: float | None = None) -> int:
    """Year and ISO week as one number, e.g. 202651. Changes every Monday (UTC)."""
    moment = datetime.datetime.fromtimestamp(now or time.time(), datetime.timezone.utc)
    year, week, _ = moment.isocalendar()
    return year * 100 + week


_featured_cache: dict[tuple[int, int], frozenset] = {}


def featured_items(guild_id: int, now: float | None = None) -> frozenset:
    """Three shop items featured this week. The same for everyone on the server; changes every Monday."""
    week = week_key(now)
    key = (guild_id, week)
    if key not in _featured_cache:
        pool = sorted(config.SHOP_ITEMS)
        pool = [i for i in pool if i not in config.EXOTIC_ITEMS]
        picks = random.Random(f"featured-{guild_id}-{week}").sample(pool, min(3, len(pool)))
        _featured_cache.clear()          # only the current week is ever needed
        _featured_cache[key] = frozenset(picks)
    return _featured_cache[key]


class Database:
    """Per-server balances (cash + bank). Every write goes through one lock so money can't be duplicated."""

    def __init__(self, path: str):
        # Relative paths are kept next to the bot's files, not wherever the bot happens to be started from.
        # Starting it from another folder used to open (or create) a different, empty database.
        self.path = path if os.path.isabs(path) else os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
        self.conn: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()
        self._settings: dict[int, dict] = {}
        self._aliases: dict[int, dict[str, str]] = {}
        self._cooldowns: dict[int, dict[str, int]] = {}
        self._bet_limits: dict[int, dict[str, int]] = {}
        self._item_prices: dict[int, dict[str, int]] = {}
        self._income_channels: dict[int, set[int]] = {}           # guild -> channels where income commands are blocked
        self._income_notice: dict[int, str] = {}                  # guild -> custom message for a blocked income command
        self._pet_xp: dict[int, dict[str, float]] = {}
        self._log_channels: dict[int, dict[str, int]] = {}
        self._locked: dict[int, set[int]] = {}                       # guild -> channels where no command works
        self._blocked: dict[tuple[int, int], set[str]] = {}          # (guild, channel) -> commands not allowed there
        self._pet_prices: dict[int, dict[str, int]] = {}

    # ----- setup -----

    def _backup(self):
        """Copy the database before it's opened, so an update that goes wrong can be undone. Keeps the newest 20."""
        if not os.path.exists(self.path):
            return
        folder = os.path.join(os.path.dirname(self.path), "backups")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = os.path.join(folder, f"economy-{stamp}.db")
        shutil.copy2(self.path, target)
        # Changes not yet folded into the main file live in the -wal file (left there after a crash)
        for extra in ("-wal", "-shm"):
            if os.path.exists(self.path + extra):
                shutil.copy2(self.path + extra, target + extra)
        old = sorted(glob.glob(os.path.join(folder, "economy-*.db")))[:-20]
        for path in old:
            os.remove(path)

    async def connect(self):
        self._backup()
        logging.info("Using database %s", self.path)
        self.conn = await aiosqlite.connect(self.path)
        # WAL mode needs lock files that some hosts' volumes don't support. If it fails, use the simple journal mode.
        try:
            # Each PRAGMA returns a row: read it so the statement finishes. An unfinished one made the checkpoint
            # fail with "database table is locked", which dropped every start back to DELETE mode.
            async with self.conn.execute("PRAGMA journal_mode=WAL") as cur:
                await cur.fetchall()
            # Fold any changes left in the -wal file into the main database file, so it always holds everything
            async with self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)") as cur:
                await cur.fetchall()
            logging.info("Database journal mode: WAL")
        except sqlite3.OperationalError as e:
            logging.warning("WAL mode failed (%s); using DELETE journal mode instead", e)
            await self.conn.execute("PRAGMA journal_mode=DELETE")
        for statement in SCHEMA:
            await self.conn.execute(statement)
        # Upgrade databases created by earlier versions of the bot
        cur = await self.conn.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in await cur.fetchall()}
        for name in ("last_rob", "last_crime", "last_slut", "last_adventure", "last_merchant", "last_exploration", "last_chat",
                      "last_fish", "last_dig", "last_hunt", "last_train", "bank", "debt"):
            if name not in columns:
                kind = "INTEGER" if name in ("bank", "debt") else "REAL"
                await self.conn.execute(f"ALTER TABLE users ADD COLUMN {name} {kind} NOT NULL DEFAULT 0")
        cur = await self.conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'")
        if "CHECK (bank >= 0)" in (await cur.fetchone())[0]:
            await self._rebuild_users()
        cur = await self.conn.execute("PRAGMA table_info(dash_sessions)")
        if "last_seen" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE dash_sessions ADD COLUMN last_seen REAL NOT NULL DEFAULT 0")
        cur = await self.conn.execute("PRAGMA table_info(invite_joins)")
        if "joined_at" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE invite_joins ADD COLUMN joined_at REAL NOT NULL DEFAULT 0")
        cur = await self.conn.execute("PRAGMA table_info(invite_joins)")
        if "reward" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE invite_joins ADD COLUMN reward INTEGER NOT NULL DEFAULT 0")
        cur = await self.conn.execute("PRAGMA table_info(invite_joins)")
        if "left_at" not in {row[1] for row in await cur.fetchall()}:
            # 0 = still in the server. A row is never deleted, so a rejoin can't pay the same member again.
            await self.conn.execute("ALTER TABLE invite_joins ADD COLUMN left_at REAL NOT NULL DEFAULT 0")
        cur = await self.conn.execute("PRAGMA table_info(pay_rules)")
        if "warnings" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE pay_rules ADD COLUMN warnings INTEGER NOT NULL DEFAULT 1")
        cur = await self.conn.execute("PRAGMA table_info(pets)")
        pet_columns = {row[1] for row in await cur.fetchall()}
        for name, ddl in (("level", "INTEGER NOT NULL DEFAULT 1"), ("xp", "INTEGER NOT NULL DEFAULT 0"),
                          ("last_xp", "REAL NOT NULL DEFAULT 0")):
            if name not in pet_columns:
                await self.conn.execute(f"ALTER TABLE pets ADD COLUMN {name} {ddl}")
        cur = await self.conn.execute("PRAGMA table_info(ban_matches)")
        if "data" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE ban_matches ADD COLUMN data TEXT NOT NULL DEFAULT '{}'")
        cur = await self.conn.execute("PRAGMA table_info(ban_members)")
        if "ref" not in {row[1] for row in await cur.fetchall()}:       # a referee who may also be on a side
            await self.conn.execute("ALTER TABLE ban_members ADD COLUMN ref INTEGER NOT NULL DEFAULT 0")
        cur = await self.conn.execute("PRAGMA table_info(guild_settings)")
        if "base_rate" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE guild_settings ADD COLUMN base_rate INTEGER")
        cur = await self.conn.execute("PRAGMA table_info(guild_settings)")
        if "prefix" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE guild_settings ADD COLUMN prefix TEXT")
        cur = await self.conn.execute("PRAGMA table_info(guild_settings)")
        if "max_bet" not in {row[1] for row in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE guild_settings ADD COLUMN max_bet INTEGER")
        cur = await self.conn.execute("PRAGMA table_info(guild_settings)")
        existing = {row[1] for row in await cur.fetchall()}
        for col in ("chat_amount", "chat_cooldown", "rob_immune_role"):
            if col not in existing:
                await self.conn.execute(f"ALTER TABLE guild_settings ADD COLUMN {col} INTEGER")
        await self.conn.commit()

        await self._load_caches()

    async def _rebuild_users(self):
        """Older databases limit bank to 0 or more. Rebuild the table without that limit, keeping every column."""
        cur = await self.conn.execute("PRAGMA table_info(users)")
        cols = [row[1] for row in await cur.fetchall()]
        declared = {"guild_id", "user_id", "balance", "bank", "debt", "last_daily", "last_work", "last_rob"}
        extra = "".join(f"        {c} REAL NOT NULL DEFAULT 0,\n" for c in cols if c not in declared)
        ddl = SCHEMA[0].replace("CREATE TABLE IF NOT EXISTS users", "CREATE TABLE users_new")
        ddl = ddl.replace("        PRIMARY KEY", extra + "        PRIMARY KEY", 1)
        names = ", ".join(cols)
        await self.conn.execute("DROP TABLE IF EXISTS users_new")
        await self.conn.execute(ddl)
        await self.conn.execute(f"INSERT INTO users_new ({names}) SELECT {names} FROM users")
        await self.conn.execute("DROP TABLE users")
        await self.conn.execute("ALTER TABLE users_new RENAME TO users")
        await self.conn.commit()
        logging.info("Rebuilt the users table so bank balances can go negative")

    async def _load_caches(self):
        """(Re)build the in-memory copies of every per-server setting from the database."""
        for cache in (self._settings, self._aliases, self._cooldowns, self._bet_limits, self._item_prices,
                      self._pet_xp, self._log_channels, self._pet_prices, config.COMMAND_GRANTS,
                      self._locked, self._blocked):
            cache.clear()
        cur = await self.conn.execute(
            "SELECT guild_id, currency, start_balance, max_cash, max_bank, audit_channel, base_rate, prefix, max_bet, chat_amount, chat_cooldown, rob_immune_role FROM guild_settings"
        )
        for guild_id, *values in await cur.fetchall():
            self._settings[guild_id] = {k: v for k, v in zip(SETTING_KEYS, values) if v is not None}
            if self._settings[guild_id].get("currency"):
                config.set_symbol(guild_id, self._settings[guild_id]["currency"])

        cur = await self.conn.execute("SELECT guild_id, alias, target FROM aliases")
        for guild_id, alias, target in await cur.fetchall():
            self._aliases.setdefault(guild_id, {})[alias] = target

        cur = await self.conn.execute("SELECT guild_id, pet_id, price FROM pet_prices")
        for guild_id, pet_id, price in await cur.fetchall():
            self._pet_prices.setdefault(guild_id, {})[pet_id] = price

        cur = await self.conn.execute("SELECT guild_id, command, role_id FROM command_grants")
        for guild_id, command, role_id in await cur.fetchall():
            config.COMMAND_GRANTS.setdefault((guild_id, command), set()).add(role_id)

        cur = await self.conn.execute("SELECT guild_id, kind, channel_id FROM log_channels")
        for guild_id, kind, channel_id in await cur.fetchall():
            self._log_channels.setdefault(guild_id, {})[kind] = channel_id

        cur = await self.conn.execute("SELECT guild_id, channel_id FROM locked_channels")
        for guild_id, channel_id in await cur.fetchall():
            self._locked.setdefault(guild_id, set()).add(channel_id)

        cur = await self.conn.execute("SELECT guild_id, channel_id, command FROM blocked_commands")
        for guild_id, channel_id, command in await cur.fetchall():
            self._blocked.setdefault((guild_id, channel_id), set()).add(command)

        self._income_channels.clear()
        cur = await self.conn.execute("SELECT guild_id, channel_id FROM income_restricted")
        for guild_id, channel_id in await cur.fetchall():
            self._income_channels.setdefault(guild_id, set()).add(channel_id)

        self._income_notice.clear()
        cur = await self.conn.execute("SELECT guild_id, text FROM income_notice")
        for guild_id, text in await cur.fetchall():
            self._income_notice[guild_id] = text

        cur = await self.conn.execute("SELECT guild_id, key, value FROM pet_xp_settings")
        for guild_id, key, value in await cur.fetchall():
            self._pet_xp.setdefault(guild_id, {})[key] = value

        self._house_edges = {}
        self._pet_boosts = {}
        cur = await self.conn.execute("SELECT guild_id, role_id, percent FROM role_pet_boost")
        for guild_id, role_id, percent in await cur.fetchall():
            self._pet_boosts.setdefault(guild_id, {})[role_id] = percent
        cur = await self.conn.execute("SELECT guild_id, role_id, percent FROM role_house_edge")
        for guild_id, role_id, percent in await cur.fetchall():
            self._house_edges.setdefault(guild_id, {})[role_id] = percent

        cur = await self.conn.execute("SELECT guild_id, command, seconds FROM command_cooldowns")
        for guild_id, command, seconds in await cur.fetchall():
            self._cooldowns.setdefault(guild_id, {})[command] = seconds

        cur = await self.conn.execute("SELECT guild_id, command, amount FROM game_bet_limits")
        for guild_id, command, amount in await cur.fetchall():
            self._bet_limits.setdefault(guild_id, {})[command] = amount

        cur = await self.conn.execute("SELECT guild_id, item_id, price FROM shop_prices")
        for guild_id, item_id, price in await cur.fetchall():
            self._item_prices.setdefault(guild_id, {})[item_id] = price

        cur = await self.conn.execute("SELECT pet_id, name, emoji, rarity FROM custom_pets")
        for pet_id, name, emoji, rarity in await cur.fetchall():
            config.PETS[pet_id] = (name, emoji, rarity)

    async def close(self):
        if self.conn:
            # Write everything from the -wal file into the main database before closing
            try:
                await self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.OperationalError:
                logging.warning("Couldn't checkpoint the database on close")
            await self.conn.close()
            self.conn = None

    # ----- autosave: snapshot and restore of settings and player data -----

    async def settings_snapshot(self) -> dict[int, dict[str, list[dict]]]:
        """Everything worth saving, per server: guild id -> table -> rows. Covers the admin-set configuration
        (SNAPSHOT_TABLES) and all player data (DATA_TABLES: cash, bank, pets, items and so on)."""
        out: dict[int, dict[str, list[dict]]] = {}
        async with self.lock:   # one lock hold, so the saved balances and pets all belong to the same moment
            for table in SNAPSHOT_TABLES + DATA_TABLES:
                cur = await self.conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2")
                names = [d[0] for d in cur.description]
                for row in await cur.fetchall():
                    record = dict(zip(names, row))
                    out.setdefault(record["guild_id"], {}).setdefault(table, []).append(record)
        return out

    async def settings_restore(self, guild_id: int, tables: dict[str, list[dict]],
                               settings: bool = True, data: bool = True) -> int:
        """Put one server back to a snapshot. settings covers the admin-set configuration, data covers balances,
        pets, items and the rest of the player data. Returns how many rows were written."""
        groups = (SNAPSHOT_TABLES if settings else ()) + (DATA_TABLES if data else ())
        written = 0
        async with self.lock:
            try:
                for table in groups:
                    cur = await self.conn.execute(f"PRAGMA table_info({table})")
                    valid = {row[1] for row in await cur.fetchall()}
                    if table not in RESTORE_KEEP_EXTRA:   # custom pets are only added back, never deleted
                        await self.conn.execute(f"DELETE FROM {table} WHERE guild_id=?", (guild_id,))
                    for record in tables.get(table, []):
                        cols = [c for c in record if c in valid and c != "guild_id"]
                        names = ", ".join(["guild_id"] + cols)
                        marks = ", ".join("?" * (len(cols) + 1))
                        await self.conn.execute(f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})",
                                                [guild_id] + [record[c] for c in cols])
                        written += 1
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise
            await self._load_caches()
        return written

    # ----- per-server settings -----

    def settings(self, guild_id: int) -> dict:
        s = {"currency": config.CURRENCY, "start_balance": config.STARTING_BALANCE,
             "max_cash": None, "max_bank": None, "audit_channel": None, "base_rate": config.BASE_RATE,
             "prefix": config.PREFIX, "max_bet": config.MAX_BET,
             "chat_amount": config.CHAT_MONEY_AMOUNT, "chat_cooldown": config.CHAT_MONEY_COOLDOWN}
        s.update(self._settings.get(guild_id, {}))
        return s

    def prefix(self, guild_id: int) -> str:
        return self._settings.get(guild_id, {}).get("prefix") or config.PREFIX

    async def set_setting(self, guild_id: int, key: str, value):
        assert key in SETTING_KEYS
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)", (guild_id,))
            await self.conn.execute(f"UPDATE guild_settings SET {key}=? WHERE guild_id=?", (value, guild_id))
            await self.conn.commit()
        cache = self._settings.setdefault(guild_id, {})
        if value is None:
            cache.pop(key, None)
        else:
            cache[key] = value
        if key == "currency" and value:
            config.set_symbol(guild_id, value)

    # ----- 'remind me' reminders for cooldowns -----

    async def reminder_add(self, guild_id: int, channel_id: int, user_id: int, command: str, due: float) -> int:
        async with self.lock:
            cur = await self.conn.execute(
                "INSERT INTO reminders (guild_id, channel_id, user_id, command, due) VALUES (?, ?, ?, ?, ?)",
                (guild_id, channel_id, user_id, command, due))
            await self.conn.commit()
            return cur.lastrowid

    async def reminder_exists(self, guild_id: int, user_id: int, command: str) -> bool:
        async with self.lock:
            cur = await self.conn.execute("SELECT 1 FROM reminders WHERE guild_id=? AND user_id=? AND command=?",
                                          (guild_id, user_id, command))
            return await cur.fetchone() is not None

    async def reminder_delete(self, rid: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
            await self.conn.commit()
            return cur.rowcount == 1

    async def reminders_all(self) -> list[tuple]:
        async with self.lock:
            cur = await self.conn.execute("SELECT id, guild_id, channel_id, user_id, command, due FROM reminders")
            return await cur.fetchall()

    # ----- activity log channels (set with ,log transactions / staff / other) -----

    def log_channel(self, guild_id: int, kind: str) -> int | None:
        return self._log_channels.get(guild_id, {}).get(kind)

    async def log_channel_set(self, guild_id: int, kind: str, channel_id: int | None):
        async with self.lock:
            if channel_id is None:
                await self.conn.execute("DELETE FROM log_channels WHERE guild_id=? AND kind=?", (guild_id, kind))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO log_channels (guild_id, kind, channel_id) VALUES (?, ?, ?)",
                                        (guild_id, kind, channel_id))
            await self.conn.commit()
        if channel_id is None:
            self._log_channels.get(guild_id, {}).pop(kind, None)
        else:
            self._log_channels.setdefault(guild_id, {})[kind] = channel_id

    # ----- income commands blocked in chosen channels -----

    def income_restricted(self, guild_id: int) -> set[int]:
        return self._income_channels.get(guild_id, set())

    async def income_restrict(self, guild_id: int, channel_id: int, restricted: bool):
        async with self.lock:
            if restricted:
                await self.conn.execute(
                    "INSERT OR IGNORE INTO income_restricted (guild_id, channel_id) VALUES (?, ?)", (guild_id, channel_id))
            else:
                await self.conn.execute(
                    "DELETE FROM income_restricted WHERE guild_id=? AND channel_id=?", (guild_id, channel_id))
            await self.conn.commit()
        channels = self._income_channels.setdefault(guild_id, set())
        if restricted:
            channels.add(channel_id)
        else:
            channels.discard(channel_id)

    def income_notice(self, guild_id: int) -> str | None:
        return self._income_notice.get(guild_id)

    # --- staff audit trail
    async def staff_log_add(self, guild_id: int, text: str):
        async with self.lock:
            await self.conn.execute("INSERT INTO staff_log (guild_id, at, text) VALUES (?, ?, ?)",
                                    (guild_id, time.time(), text[:1000]))
            await self.conn.commit()

    async def staff_log_recent(self, guild_id: int, limit: int) -> list[tuple[float, str]]:
        async with self.lock:
            cur = await self.conn.execute("SELECT at, text FROM staff_log WHERE guild_id=? ORDER BY id DESC LIMIT ?",
                                          (guild_id, limit))
            return [(row[0], row[1]) for row in await cur.fetchall()]

    # --- command usage
    async def usage_bump(self, guild_id: int, command: str):
        async with self.lock:
            await self.conn.execute("INSERT INTO command_usage (guild_id, command, uses) VALUES (?, ?, 1) "
                                    "ON CONFLICT(guild_id, command) DO UPDATE SET uses = uses + 1", (guild_id, command))
            await self.conn.commit()

    async def usage_top(self, guild_id: int, limit: int) -> list[tuple[str, int]]:
        async with self.lock:
            cur = await self.conn.execute("SELECT command, uses FROM command_usage WHERE guild_id=? "
                                          "ORDER BY uses DESC, command LIMIT ?", (guild_id, limit))
            return [(row[0], row[1]) for row in await cur.fetchall()]

    # --- announcements
    async def announce_add(self, guild_id: int, channel_id: int, text: str, every_minutes: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("INSERT INTO announcements (guild_id, channel_id, text, every_minutes, next_at) "
                                          "VALUES (?, ?, ?, ?, ?)",
                                          (guild_id, channel_id, text, every_minutes, time.time() + every_minutes * 60))
            await self.conn.commit()
            return cur.lastrowid

    async def announce_list(self, guild_id: int) -> list[tuple]:
        async with self.lock:
            cur = await self.conn.execute("SELECT id, channel_id, text, every_minutes, next_at FROM announcements "
                                          "WHERE guild_id=? ORDER BY id", (guild_id,))
            return await cur.fetchall()

    async def announce_remove(self, guild_id: int, announcement_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM announcements WHERE guild_id=? AND id=?",
                                          (guild_id, announcement_id))
            await self.conn.commit()
            return cur.rowcount == 1

    async def announce_due(self, now: float) -> list[tuple]:
        async with self.lock:
            cur = await self.conn.execute("SELECT id, guild_id, channel_id, text, every_minutes FROM announcements "
                                          "WHERE next_at <= ?", (now,))
            return await cur.fetchall()

    async def announce_sent(self, announcement_id: int, next_at: float):
        async with self.lock:
            await self.conn.execute("UPDATE announcements SET next_at=? WHERE id=?", (next_at, announcement_id))
            await self.conn.commit()

    # --- admin money undo
    async def money_action_add(self, guild_id: int, actor_id: int, user_id: int, cash: int, bank: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("INSERT INTO money_actions (guild_id, actor_id, user_id, cash, bank, at) "
                                          "VALUES (?, ?, ?, ?, ?, ?)",
                                          (guild_id, actor_id, user_id, cash, bank, time.time()))
            await self.conn.commit()
            return cur.lastrowid

    async def money_action_last(self, guild_id: int, actor_id: int) -> tuple | None:
        """The newest money change this admin made that hasn't been undone: (id, user, cash, bank)."""
        async with self.lock:
            cur = await self.conn.execute("SELECT id, user_id, cash, bank FROM money_actions "
                                          "WHERE guild_id=? AND actor_id=? AND undone=0 ORDER BY id DESC LIMIT 1",
                                          (guild_id, actor_id))
            return await cur.fetchone()

    async def money_action_mark_undone(self, action_id: int):
        async with self.lock:
            await self.conn.execute("UPDATE money_actions SET undone=1 WHERE id=?", (action_id,))
            await self.conn.commit()

    # --- dashboard sessions (kept in the database so a restart doesn't log admins out).
    # Only a SHA-256 hash of the session id is stored, so a copy of the database can't be used to log in.
    @staticmethod
    def _sid_key(sid: str) -> str:
        return hashlib.sha256(sid.encode("utf-8")).hexdigest()

    async def session_put(self, sid: str, user_id: int, name: str, csrf: str, expires: float, fresh_until: float):
        async with self.lock:
            await self.conn.execute("INSERT OR REPLACE INTO dash_sessions (sid, user_id, name, csrf, expires, fresh_until, last_seen) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (self._sid_key(sid), user_id, name, csrf, expires, fresh_until, time.time()))
            await self.conn.commit()

    async def session_get(self, sid: str) -> dict | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id, name, csrf, expires, fresh_until, last_seen FROM dash_sessions "
                                          "WHERE sid=?", (self._sid_key(sid),))
            row = await cur.fetchone()
        if row is None:
            return None
        return {"user_id": row[0], "name": row[1], "csrf": row[2], "expires": row[3], "fresh_until": row[4],
                "last_seen": row[5]}

    async def session_touch(self, sid: str, now: float):
        async with self.lock:
            await self.conn.execute("UPDATE dash_sessions SET last_seen=? WHERE sid=?", (now, self._sid_key(sid)))
            await self.conn.commit()

    async def session_delete_user(self, user_id: int) -> int:
        """Log a user out everywhere. Returns how many sessions were ended."""
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM dash_sessions WHERE user_id=?", (user_id,))
            await self.conn.commit()
            return cur.rowcount

    async def session_delete(self, sid: str):
        async with self.lock:
            await self.conn.execute("DELETE FROM dash_sessions WHERE sid=?", (self._sid_key(sid),))
            await self.conn.commit()

    async def session_purge(self, now: float):
        async with self.lock:
            await self.conn.execute("DELETE FROM dash_sessions WHERE expires < ?", (now,))
            await self.conn.commit()

    # --- daily streak
    async def streak_update(self, guild_id: int, user_id: int, previous_claim: float, now: float) -> int:
        """Called after a daily claim. Claimed within two days of the last one keeps the streak going."""
        async with self.lock:
            cur = await self.conn.execute("SELECT streak FROM daily_streaks WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            row = await cur.fetchone()
            current = row[0] if row else 0
            streak = current + 1 if previous_claim and now - previous_claim <= 2 * 24 * 60 * 60 else 1
            await self.conn.execute("INSERT INTO daily_streaks (guild_id, user_id, streak) VALUES (?, ?, ?) "
                                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET streak=excluded.streak",
                                    (guild_id, user_id, streak))
            await self.conn.commit()
            return streak

    # --- bounty board
    async def quest_bump(self, guild_id: int, user_id: int, day: int, quest: str, target: int) -> bool:
        """Count one step toward a quest. True only on the step that completes it."""
        async with self.lock:
            await self.conn.execute("INSERT INTO quest_progress (guild_id, user_id, day, quest, count) VALUES (?, ?, ?, ?, 1) "
                                    "ON CONFLICT(guild_id, user_id, day, quest) DO UPDATE SET count = count + 1",
                                    (guild_id, user_id, day, quest))
            cur = await self.conn.execute("SELECT count, done FROM quest_progress WHERE guild_id=? AND user_id=? AND day=? AND quest=?",
                                          (guild_id, user_id, day, quest))
            count, done = await cur.fetchone()
            completed = count >= target and not done
            if completed:
                await self.conn.execute("UPDATE quest_progress SET done=1 WHERE guild_id=? AND user_id=? AND day=? AND quest=?",
                                        (guild_id, user_id, day, quest))
            await self.conn.commit()
            return completed

    async def quest_progress_for(self, guild_id: int, user_id: int, day: int) -> dict[str, tuple[int, bool]]:
        async with self.lock:
            cur = await self.conn.execute("SELECT quest, count, done FROM quest_progress WHERE guild_id=? AND user_id=? AND day=?",
                                          (guild_id, user_id, day))
            return {row[0]: (row[1], bool(row[2])) for row in await cur.fetchall()}

    async def bounty_bonus_claim(self, guild_id: int, user_id: int, day: int) -> bool:
        """True the first time it's called for this member and day (the all-quests bonus is paid once)."""
        async with self.lock:
            cur = await self.conn.execute("INSERT OR IGNORE INTO bounty_bonus (guild_id, user_id, day) VALUES (?, ?, ?)",
                                          (guild_id, user_id, day))
            await self.conn.commit()
            return cur.rowcount == 1

    async def bounty_bonus_done(self, guild_id: int, user_id: int, day: int) -> bool:
        """Read only: has the all-quests bonus already been paid today?"""
        async with self.lock:
            cur = await self.conn.execute("SELECT 1 FROM bounty_bonus WHERE guild_id=? AND user_id=? AND day=?",
                                          (guild_id, user_id, day))
            return await cur.fetchone() is not None

    async def bounty_last_day(self, guild_id: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("SELECT last_day FROM bounty_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return row[0] if row else 0

    async def bounty_last_day_set(self, guild_id: int, day: int):
        async with self.lock:
            await self.conn.execute("INSERT INTO bounty_state (guild_id, last_day) VALUES (?, ?) "
                                    "ON CONFLICT(guild_id) DO UPDATE SET last_day=excluded.last_day", (guild_id, day))
            await self.conn.commit()

    # --- mini-events (one at a time per server)
    async def event_set(self, guild_id: int, kind: str, until: float):
        async with self.lock:
            await self.conn.execute("INSERT INTO server_events (guild_id, kind, until) VALUES (?, ?, ?) "
                                    "ON CONFLICT(guild_id) DO UPDATE SET kind=excluded.kind, until=excluded.until",
                                    (guild_id, kind, until))
            await self.conn.commit()

    async def event_clear(self, guild_id: int):
        async with self.lock:
            await self.conn.execute("DELETE FROM server_events WHERE guild_id=?", (guild_id,))
            await self.conn.commit()

    async def event_active(self, guild_id: int, now: float | None = None) -> tuple[str, float] | None:
        """(kind, ends at) if an event is running on this server, else None."""
        async with self.lock:
            cur = await self.conn.execute("SELECT kind, until FROM server_events WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
        if row is None or row[1] <= (now or time.time()):
            return None
        return row[0], row[1]

    async def event_multiplier(self, guild_id: int, command: str) -> int:
        """Pay multiplier from a running event for this command: double pay doubles work and daily."""
        active = await self.event_active(guild_id)
        if active and active[0] == "doublepay" and command in ("work", "daily"):
            return 2
        return 1

    # --- game history
    async def game_history_add(self, guild_id: int, user_id: int, game: str, bet: int, net: int):
        async with self.lock:
            await self.conn.execute("INSERT INTO game_history (guild_id, user_id, game, bet, net, at) VALUES (?, ?, ?, ?, ?, ?)",
                                    (guild_id, user_id, game, bet, net, time.time()))
            # keep the newest 25 per player: that's all the history shows
            await self.conn.execute(
                "DELETE FROM game_history WHERE guild_id=? AND user_id=? AND id NOT IN ("
                "SELECT id FROM game_history WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 25)",
                (guild_id, user_id, guild_id, user_id))
            await self.conn.commit()

    async def game_history_page(self, guild_id: int, user_id: int, page: int, per_page: int = 5) -> list[tuple]:
        """(game, bet, net, at), newest first. Page 1 is the newest."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT game, bet, net, at FROM game_history WHERE guild_id=? AND user_id=? "
                "ORDER BY id DESC LIMIT ? OFFSET ?", (guild_id, user_id, per_page, (page - 1) * per_page))
            return [(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]

    async def game_history_count(self, guild_id: int, user_id: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("SELECT COUNT(*) FROM game_history WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            return (await cur.fetchone())[0]

    # --- gifts
    async def gift_add(self, guild_id: int, sender_id: int, user_id: int, amount: int, message: str) -> int:
        async with self.lock:
            cur = await self.conn.execute("INSERT INTO gifts (guild_id, sender_id, user_id, amount, message) "
                                          "VALUES (?, ?, ?, ?, ?)", (guild_id, sender_id, user_id, amount, message))
            await self.conn.commit()
            return cur.lastrowid

    async def gifts_unopened(self, guild_id: int, user_id: int) -> list[tuple]:
        async with self.lock:
            cur = await self.conn.execute("SELECT id, sender_id, amount, message FROM gifts "
                                          "WHERE guild_id=? AND user_id=? AND opened=0 ORDER BY id", (guild_id, user_id))
            return await cur.fetchall()

    async def gifts_open(self, guild_id: int, user_id: int, gift_id: int | None) -> int:
        """Open one gift (or all unopened ones). Pays the coins into cash. Returns the total paid."""
        async with self.lock:
            if gift_id is None:
                cur = await self.conn.execute("SELECT id, amount FROM gifts WHERE guild_id=? AND user_id=? AND opened=0",
                                              (guild_id, user_id))
            else:
                cur = await self.conn.execute("SELECT id, amount FROM gifts WHERE guild_id=? AND user_id=? AND id=? AND opened=0",
                                              (guild_id, user_id, gift_id))
            rows = await cur.fetchall()
            total = sum(amount for _, amount in rows)
            for gid, _amount in rows:
                await self.conn.execute("UPDATE gifts SET opened=1 WHERE id=?", (gid,))
            await self.conn.commit()
        if total:
            await self.adjust(guild_id, user_id, total, "cash")
        return total

    # --- seasons
    async def season_last(self, guild_id: int) -> str | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT last_season FROM season_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return row[0] if row else None

    async def season_record(self, guild_id: int, season: str, rows: list[tuple[int, int]], new_season: str):
        """Store the finished season's top members (rank, user, net) and move the server on to the new season."""
        async with self.lock:
            await self.conn.execute("DELETE FROM season_results WHERE guild_id=? AND season=?", (guild_id, season))
            for rank, (user_id, net) in enumerate(rows, 1):
                await self.conn.execute("INSERT INTO season_results (guild_id, season, rank, user_id, net) VALUES (?, ?, ?, ?, ?)",
                                        (guild_id, season, rank, user_id, net))
            await self.conn.execute("INSERT INTO season_state (guild_id, last_season) VALUES (?, ?) "
                                    "ON CONFLICT(guild_id) DO UPDATE SET last_season=excluded.last_season", (guild_id, new_season))
            await self.conn.commit()

    async def season_history(self, guild_id: int, seasons: int) -> list[tuple[str, int, int, int]]:
        """(season, rank, user id, net) for the most recent seasons, best first within each season."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT season, rank, user_id, net FROM season_results WHERE guild_id=? AND season IN ("
                "SELECT DISTINCT season FROM season_results WHERE guild_id=? ORDER BY season DESC LIMIT ?) "
                "ORDER BY season DESC, rank", (guild_id, guild_id, seasons))
            return [(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]

    # --- server goal
    async def goal_target(self, guild_id: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("SELECT target FROM server_goal WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return row[0] if row else 0

    async def goal_target_set(self, guild_id: int, target: int):
        async with self.lock:
            await self.conn.execute("INSERT INTO server_goal (guild_id, target) VALUES (?, ?) "
                                    "ON CONFLICT(guild_id) DO UPDATE SET target=excluded.target", (guild_id, target))
            await self.conn.commit()

    async def goal_progress_get(self, guild_id: int, week: int) -> tuple[int, bool]:
        async with self.lock:
            cur = await self.conn.execute("SELECT count, reached FROM goal_progress WHERE guild_id=? AND week=?",
                                          (guild_id, week))
            row = await cur.fetchone()
            return (row[0], bool(row[1])) if row else (0, False)

    async def goal_bump(self, guild_id: int, week: int, target: int) -> bool:
        """Add one income command to the server's weekly count. True only on the step that reaches the goal."""
        async with self.lock:
            await self.conn.execute("INSERT INTO goal_progress (guild_id, week, count) VALUES (?, ?, 1) "
                                    "ON CONFLICT(guild_id, week) DO UPDATE SET count = count + 1", (guild_id, week))
            cur = await self.conn.execute("SELECT count, reached FROM goal_progress WHERE guild_id=? AND week=?",
                                          (guild_id, week))
            count, reached = await cur.fetchone()
            hit = count >= target and not reached
            if hit:
                await self.conn.execute("UPDATE goal_progress SET reached=1 WHERE guild_id=? AND week=?", (guild_id, week))
            await self.conn.commit()
            return hit

    async def goal_member(self, guild_id: int, week: int, user_id: int):
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO goal_members (guild_id, week, user_id) VALUES (?, ?, ?)",
                                    (guild_id, week, user_id))
            await self.conn.commit()

    async def goal_members(self, guild_id: int, week: int) -> list[int]:
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id FROM goal_members WHERE guild_id=? AND week=?", (guild_id, week))
            return [row[0] for row in await cur.fetchall()]

    async def invite_reward(self, guild_id: int) -> int:
        """Coins paid to a member for each person who joins with their invite (0 = off)."""
        async with self.lock:
            cur = await self.conn.execute("SELECT amount FROM invite_rewards WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
        return row[0] if row else 0

    async def invite_reward_set(self, guild_id: int, amount: int):
        async with self.lock:
            await self.conn.execute("INSERT INTO invite_rewards (guild_id, amount) VALUES (?, ?) "
                                    "ON CONFLICT(guild_id) DO UPDATE SET amount=excluded.amount", (guild_id, amount))
            await self.conn.commit()

    async def invite_join_new(self, guild_id: int, member_id: int, inviter_id: int, reward: int = 0) -> bool:
        """Record that a member joined through an invite and what it paid. False if they were already counted (a rejoin)."""
        async with self.lock:
            cur = await self.conn.execute("INSERT OR IGNORE INTO invite_joins (guild_id, member_id, inviter_id, joined_at, reward) "
                                          "VALUES (?, ?, ?, ?, ?)", (guild_id, member_id, inviter_id, time.time(), reward))
            await self.conn.commit()
            return cur.rowcount == 1

    async def invite_rejoin(self, guild_id: int, member_id: int) -> tuple[int, int] | None:
        """A member who left (and had their reward taken back) is back. Marks them counted again and returns
        (the inviter who was first paid for them, the reward), or None if nothing was taken."""
        async with self.lock:
            cur = await self.conn.execute("SELECT inviter_id, reward FROM invite_joins "
                                          "WHERE guild_id=? AND member_id=? AND left_at>0", (guild_id, member_id))
            row = await cur.fetchone()
            if row is None:
                return None
            await self.conn.execute("UPDATE invite_joins SET left_at=0 WHERE guild_id=? AND member_id=?",
                                    (guild_id, member_id))
            await self.conn.commit()
            return int(row[0]), int(row[1])

    async def invite_set_paid(self, guild_id: int, member_id: int, paid: int):
        """Record what a join actually paid into the inviter's bank (the bank cap can make it less than the reward)."""
        async with self.lock:
            await self.conn.execute("UPDATE invite_joins SET reward=? WHERE guild_id=? AND member_id=?",
                                    (paid, guild_id, member_id))
            await self.conn.commit()

    async def invite_leave(self, guild_id: int, member_id: int) -> tuple[int, int] | None:
        """A counted member left the server. Marks them gone and returns (inviter id, reward paid), or None if
        they weren't counted. The row stays, so if they rejoin through someone else nobody is paid again."""
        async with self.lock:
            cur = await self.conn.execute("SELECT inviter_id, reward FROM invite_joins "
                                          "WHERE guild_id=? AND member_id=? AND left_at=0", (guild_id, member_id))
            row = await cur.fetchone()
            if row is None:
                return None
            await self.conn.execute("UPDATE invite_joins SET left_at=? WHERE guild_id=? AND member_id=?",
                                    (time.time(), guild_id, member_id))
            await self.conn.commit()
            return int(row[0]), int(row[1])

    async def invite_leaderboard(self, guild_id: int, limit: int) -> list[tuple[int, int]]:
        """(inviter id, people they brought in and who are still here), most first."""
        async with self.lock:
            cur = await self.conn.execute("SELECT inviter_id, COUNT(*) AS n FROM invite_joins "
                                          "WHERE guild_id=? AND left_at=0 "
                                          "GROUP BY inviter_id ORDER BY n DESC, inviter_id LIMIT ?", (guild_id, limit))
            return [(row[0], row[1]) for row in await cur.fetchall()]

    async def bounty_place(self, guild_id: int, placer_id: int, target_id: int, amount: int, game: str | None) -> int:
        """Open a bounty on a member. The placer's coins must already be taken. Returns the bounty number."""
        async with self.lock:
            cur = await self.conn.execute(
                "INSERT INTO player_bounties (guild_id, placer_id, target_id, amount, game, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'open', ?)", (guild_id, placer_id, target_id, amount, game, time.time()))
            await self.conn.commit()
            return cur.lastrowid

    async def bounty_open_list(self, guild_id: int, limit: int) -> list[tuple[int, int, int, int, str | None]]:
        """(id, placer id, target id, amount, game or None for any), oldest first."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT id, placer_id, target_id, amount, game FROM player_bounties "
                "WHERE guild_id=? AND status='open' ORDER BY id LIMIT ?", (guild_id, limit))
            return [(r[0], r[1], r[2], r[3], r[4]) for r in await cur.fetchall()]

    async def bounty_cancel(self, guild_id: int, placer_id: int, bounty_id: int) -> int | None:
        """Cancel an open bounty the placer put up. Returns its amount to refund, or None if it isn't theirs and open."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT amount FROM player_bounties WHERE id=? AND guild_id=? AND placer_id=? AND status='open'",
                (bounty_id, guild_id, placer_id))
            row = await cur.fetchone()
            if row is None:
                return None
            await self.conn.execute("UPDATE player_bounties SET status='cancelled' WHERE id=?", (bounty_id,))
            await self.conn.commit()
            return row[0]

    async def bounty_claim(self, guild_id: int, target_id: int, winner_id: int, game: str) -> list[tuple[int, int, int]]:
        """Mark every open bounty on the target that this win counts for as claimed by the winner.

        Returns (bounty id, amount, placer id). A bounty for any game counts; one for a specific game counts only for
        that game. A placer can't claim their own bounty.
        """
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT id, amount, placer_id FROM player_bounties WHERE guild_id=? AND target_id=? AND status='open' "
                "AND (game IS NULL OR game=?) AND placer_id != ?", (guild_id, target_id, game, winner_id))
            rows = await cur.fetchall()
            for bounty_id, _amount, _placer in rows:
                await self.conn.execute("UPDATE player_bounties SET status='claimed', claimed_by=? WHERE id=?",
                                        (winner_id, bounty_id))
            await self.conn.commit()
            return [(r[0], r[1], r[2]) for r in rows]

    async def invite_stats(self, guild_id: int, inviter_id: int) -> tuple[int, int]:
        """(people this member has brought in and who are still here, coins they've kept from invites)."""
        async with self.lock:
            cur = await self.conn.execute("SELECT COUNT(*), COALESCE(SUM(reward), 0) FROM invite_joins "
                                          "WHERE guild_id=? AND inviter_id=? AND left_at=0", (guild_id, inviter_id))
            row = await cur.fetchone()
        return int(row[0]), int(row[1])

    async def invite_recent(self, guild_id: int, limit: int) -> list[tuple[int, int, float]]:
        """(member id, inviter id, joined at unix time), newest first."""
        async with self.lock:
            cur = await self.conn.execute("SELECT member_id, inviter_id, joined_at FROM invite_joins WHERE guild_id=? "
                                          "ORDER BY joined_at DESC LIMIT ?", (guild_id, limit))
            return [(row[0], row[1], row[2]) for row in await cur.fetchall()]

    async def income_notice_set(self, guild_id: int, text: str | None):
        async with self.lock:
            if text is None:
                await self.conn.execute("DELETE FROM income_notice WHERE guild_id=?", (guild_id,))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO income_notice (guild_id, text) VALUES (?, ?)",
                                        (guild_id, text))
            await self.conn.commit()
        if text is None:
            self._income_notice.pop(guild_id, None)
        else:
            self._income_notice[guild_id] = text

    # ----- channel locks and per-channel command blocks -----

    def locked_channels(self, guild_id: int) -> set[int]:
        return self._locked.get(guild_id, set())

    def is_locked(self, guild_id: int, channel_id: int) -> bool:
        return channel_id in self._locked.get(guild_id, ())

    async def channel_lock(self, guild_id: int, channel_id: int, locked: bool):
        async with self.lock:
            if locked:
                await self.conn.execute("INSERT OR IGNORE INTO locked_channels (guild_id, channel_id) VALUES (?, ?)",
                                        (guild_id, channel_id))
            else:
                await self.conn.execute("DELETE FROM locked_channels WHERE guild_id=? AND channel_id=?",
                                        (guild_id, channel_id))
            await self.conn.commit()
        if locked:
            self._locked.setdefault(guild_id, set()).add(channel_id)
        else:
            self._locked.get(guild_id, set()).discard(channel_id)

    def blocked_commands(self, guild_id: int, channel_id: int) -> set[str]:
        return self._blocked.get((guild_id, channel_id), set())

    def blocked_everywhere(self, guild_id: int) -> dict[int, set[str]]:
        return {c: v for (g, c), v in self._blocked.items() if g == guild_id and v}

    async def command_block(self, guild_id: int, channel_id: int, command: str, blocked: bool):
        async with self.lock:
            if blocked:
                await self.conn.execute(
                    "INSERT OR IGNORE INTO blocked_commands (guild_id, channel_id, command) VALUES (?, ?, ?)",
                    (guild_id, channel_id, command))
            else:
                await self.conn.execute(
                    "DELETE FROM blocked_commands WHERE guild_id=? AND channel_id=? AND command=?",
                    (guild_id, channel_id, command))
            await self.conn.commit()
        if blocked:
            self._blocked.setdefault((guild_id, channel_id), set()).add(command)
        else:
            self._blocked.get((guild_id, channel_id), set()).discard(command)

    # ----- pay limit (the rule for giving money to other members) -----

    async def pay_rule(self, guild_id: int) -> dict:
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT enabled, base, percent, penalty, warnings FROM pay_rules WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
        if row is None:
            return {"enabled": False, "base": 300000, "percent": 125, "penalty": False, "warnings": 1}
        return {"enabled": bool(row[0]), "base": row[1], "percent": row[2], "penalty": bool(row[3]),
                "warnings": row[4]}

    async def set_pay_rule(self, guild_id: int, **fields):
        current = await self.pay_rule(guild_id)
        current.update(fields)
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO pay_rules (guild_id, enabled, base, percent, penalty, warnings) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, int(current["enabled"]), current["base"], current["percent"], int(current["penalty"]),
                 current["warnings"]))
            await self.conn.commit()

    async def add_pay_warning(self, guild_id: int, user_id: int) -> int:
        """Counts one more over-limit attempt by this sender and returns the new total."""
        async with self.lock:
            await self.conn.execute(
                "INSERT INTO pay_warnings (guild_id, user_id, count) VALUES (?, ?, 1) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET count = count + 1", (guild_id, user_id))
            cur = await self.conn.execute("SELECT count FROM pay_warnings WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            total = (await cur.fetchone())[0]
            await self.conn.commit()
            return total

    async def zero_accounts(self, guild_id: int, user_id: int):
        """Penalty: cash and bank both go to 0."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute("SELECT balance, bank FROM users WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            cash, bank = await cur.fetchone()
            await self.conn.execute("UPDATE users SET balance=0, bank=0 WHERE guild_id=? AND user_id=?",
                                    (guild_id, user_id))
            for account, amount in (("cash", cash), ("bank", bank)):
                if amount:
                    await self._ledger_locked(guild_id, user_id, "pay penalty", account, -amount)
            await self.conn.commit()

    async def _ledger_locked(self, guild_id: int, user_id: int, source: str, account: str, delta: int):
        await self.conn.execute(
            "INSERT INTO ledger (guild_id, user_id, source, account, delta, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, source, account, delta, time.time()))

    async def ledger_add(self, guild_id: int, user_id: int, source: str, account: str, delta: int):
        async with self.lock:
            await self._ledger_locked(guild_id, user_id, source, account, delta)
            if random.random() < 0.01:      # now and then, drop entries older than the retention window
                await self.conn.execute("DELETE FROM ledger WHERE ts < ?", (time.time() - LEDGER_DAYS * 86400,))
            await self.conn.commit()

    # ----- ban match -----

    BAN_COLUMNS = {"active": "active", "start": "start_ts", "end": "end_ts", "item": "item", "channel_id": "channel_id",
                   "prize": "prize", "team_start": "team_start", "winner": "winner"}

    async def _ban_get_locked(self, guild_id: int) -> dict | None:
        cur = await self.conn.execute(f"SELECT {', '.join(self.BAN_COLUMNS.values())}, data FROM ban_matches WHERE guild_id=?",
                                      (guild_id,))
        row = await cur.fetchone()
        return None if row is None else {**json.loads(row[-1] or "{}"), **dict(zip(self.BAN_COLUMNS, row))}

    async def ban_get(self, guild_id: int) -> dict | None:
        """The match's settings and progress. The main fields have columns; everything else is kept as JSON."""
        async with self.lock:
            return await self._ban_get_locked(guild_id)

    async def _ban_set_locked(self, guild_id: int, fields: dict):
        await self.conn.execute("INSERT OR IGNORE INTO ban_matches (guild_id) VALUES (?)", (guild_id,))
        cur = await self.conn.execute("SELECT data FROM ban_matches WHERE guild_id=?", (guild_id,))
        data = json.loads((await cur.fetchone())[0] or "{}")
        for key, value in fields.items():
            if key in self.BAN_COLUMNS:
                await self.conn.execute(f"UPDATE ban_matches SET {self.BAN_COLUMNS[key]}=? WHERE guild_id=?", (value, guild_id))
            else:
                data[key] = value
        await self.conn.execute("UPDATE ban_matches SET data=? WHERE guild_id=?", (json.dumps(data), guild_id))

    async def ban_set(self, guild_id: int, **fields):
        async with self.lock:
            await self._ban_set_locked(guild_id, fields)
            await self.conn.commit()

    async def ban_reset(self, guild_id: int):
        """Forget the last match before a new one. Referees are kept."""
        async with self.lock:
            await self.conn.execute("DELETE FROM ban_matches WHERE guild_id=?", (guild_id,))
            await self.conn.execute("DELETE FROM ban_members WHERE guild_id=? AND team<>'R' AND ref=0", (guild_id,))
            await self.conn.execute("UPDATE ban_members SET team='R', role='', robber=0, dead=0 WHERE guild_id=?", (guild_id,))
            await self.conn.execute("DELETE FROM ban_daily WHERE guild_id=?", (guild_id,))
            await self.conn.execute("DELETE FROM ban_games WHERE guild_id=?", (guild_id,))
            await self.conn.commit()

    async def _ban_enter_locked(self, guild_id: int, user_id: int, fund: int):
        """Put a player's own money aside and give them their starting money instead."""
        await self._ensure(guild_id, user_id)
        await self.conn.execute(
            "INSERT INTO ban_wallets (guild_id, user_id, balance, bank, debt) "
            "SELECT guild_id, user_id, balance, bank, debt FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        await self.conn.execute("UPDATE users SET balance=?, bank=0, debt=0 WHERE guild_id=? AND user_id=?",
                                (fund, guild_id, user_id))

    async def _ban_leave_locked(self, guild_id: int, user_id: int):
        """Swap the match money for the player's own money again."""
        cur = await self.conn.execute("SELECT balance, bank, debt FROM ban_wallets WHERE guild_id=? AND user_id=?",
                                      (guild_id, user_id))
        row = await cur.fetchone()
        if row is not None:
            await self._ensure(guild_id, user_id)
            await self.conn.execute("UPDATE users SET balance=?, bank=?, debt=? WHERE guild_id=? AND user_id=?",
                                    (*row, guild_id, user_id))
            await self.conn.execute("DELETE FROM ban_wallets WHERE guild_id=? AND user_id=?", (guild_id, user_id))

    async def _ban_commit(self, work):
        """Run work() as one step: either all of it is saved or none of it."""
        async with self.lock:
            try:
                result = await work()
                await self.conn.commit()
                return result
            except BaseException:
                await self.conn.rollback()
                raise

    async def ban_begin(self, guild_id: int, funds: dict[int, int], **fields):
        """Start the match itself: everyone's own money is put aside and the starting money handed out."""
        async def work():
            for uid, fund in funds.items():
                await self._ban_enter_locked(guild_id, uid, fund)
            await self._ban_set_locked(guild_id, fields)
        await self._ban_commit(work)

    async def ban_join(self, guild_id: int, user_id: int, team: str, fund: int = 0):
        """Add one player to a running match."""
        async def work():
            await self._ban_enter_locked(guild_id, user_id, fund)
            await self.conn.execute("INSERT INTO ban_members (guild_id, user_id, team) VALUES (?, ?, ?) "
                                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET ref=MAX(ref, team='R'), team=excluded.team, "
                                    "role='', robber=0, dead=0", (guild_id, user_id, team))
        await self._ban_commit(work)

    async def ban_remove(self, guild_id: int, user_id: int):
        """Take one player out of the match and give them their own money back."""
        async def work():
            await self._ban_leave_locked(guild_id, user_id)
            await self.conn.execute("DELETE FROM ban_members WHERE guild_id=? AND user_id=? AND ref=0", (guild_id, user_id))
            await self.conn.execute("UPDATE ban_members SET team='R', role='', robber=0, dead=0 WHERE guild_id=? AND user_id=?",
                                    (guild_id, user_id))            # a referee stays one
        await self._ban_commit(work)

    async def adjust_own_bank(self, guild_id: int, user_id: int, delta: int) -> int:
        """Change someone's own bank, which is put aside while they play in a BAN match. Returns the change applied."""
        async with self.lock:
            cur = await self.conn.execute("SELECT bank FROM ban_wallets WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            row = await cur.fetchone()
            if row is None:
                applied = await self._adjust_locked(guild_id, user_id, delta, "bank")
            else:
                cap = self.settings(guild_id)["max_bank"]
                new = max(min(row[0], 0), row[0] + delta)
                if cap is not None and delta > 0:
                    new = max(row[0], min(new, cap))
                applied = new - row[0]
                await self.conn.execute("UPDATE ban_wallets SET bank=? WHERE guild_id=? AND user_id=?", (new, guild_id, user_id))
            await self.conn.commit()
            return applied

    async def ban_wallet_cash_lost(self, guild_id: int, user_id: int):
        """A player left the server: the cash they had put aside goes to 0, and the bank stays."""
        async with self.lock:
            await self.conn.execute("UPDATE ban_wallets SET balance=0 WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            await self.conn.commit()

    async def ban_member_drop(self, guild_id: int, user_id: int):
        """Forget someone who has no side and isn't a referee any more."""
        async with self.lock:
            await self.conn.execute("DELETE FROM ban_members WHERE guild_id=? AND user_id=? AND ref=0", (guild_id, user_id))
            await self.conn.commit()

    async def ban_close(self, guild_id: int, winner: str, rewards: dict[int, int]) -> bool:
        """End the match: everyone gets their own money back, then the winners their reward. False if it had ended."""
        async def work():
            st = await self._ban_get_locked(guild_id)
            if not st or not st["active"]:
                return False
            cur = await self.conn.execute("SELECT user_id FROM ban_wallets WHERE guild_id=?", (guild_id,))
            for (uid,) in await cur.fetchall():
                await self._ban_leave_locked(guild_id, uid)
            await self.conn.execute("UPDATE ban_games SET status='void' WHERE guild_id=? AND status='open'", (guild_id,))
            for uid, amount in rewards.items():
                await self._ensure(guild_id, uid)
                await self.conn.execute("UPDATE users SET balance=balance+? WHERE guild_id=? AND user_id=?",
                                        (amount, guild_id, uid))
                activity.record(guild_id, uid, amount, "cash")
            await self._ban_set_locked(guild_id, {"active": 0, "winner": winner})
            return True
        return await self._ban_commit(work)

    async def _ban_total_locked(self, guild_id: int, user_id: int) -> int:
        await self._ensure(guild_id, user_id)
        cur = await self.conn.execute("SELECT balance + MAX(bank, 0) FROM users WHERE guild_id=? AND user_id=?",
                                      (guild_id, user_id))
        return (await cur.fetchone())[0]

    async def _ban_take_locked(self, guild_id: int, user_id: int, amount: int):
        """Take money from cash first, then the bank. The caller has checked that there is enough."""
        cash = min(await self._cash_locked(guild_id, user_id), amount)
        await self.conn.execute("UPDATE users SET balance=balance-?, bank=bank-? WHERE guild_id=? AND user_id=?",
                                (cash, amount - cash, guild_id, user_id))
        activity.record(guild_id, user_id, -amount, "cash")

    async def _ban_pay_locked(self, guild_id: int, user_id: int, amount: int):
        """Match winnings ignore the server's cash limit, so a pot is never cut short."""
        await self._ensure(guild_id, user_id)
        await self.conn.execute("UPDATE users SET balance=balance+? WHERE guild_id=? AND user_id=?",
                                (amount, guild_id, user_id))
        activity.record(guild_id, user_id, amount, "cash")

    async def ban_move_all(self, guild_id: int, sender: int, receiver: int, limit: int | None = None) -> int:
        """Pass on everything a player still has, or at most limit."""
        async def work():
            amount = await self._ban_total_locked(guild_id, sender)
            amount = amount if limit is None else min(amount, limit)
            if amount > 0:
                await self._ban_take_locked(guild_id, sender, amount)
                await self._ban_pay_locked(guild_id, receiver, amount)
            return amount
        return await self._ban_commit(work)

    async def ban_fine(self, guild_id: int, user_ids: list[int], percent: int) -> dict[int, int]:
        """Take this share of everything each of these players has. Returns what each one lost."""
        async def work():
            lost = {}
            for uid in user_ids:
                amount = await self._ban_total_locked(guild_id, uid) * percent // 100
                if amount > 0:
                    await self._ban_take_locked(guild_id, uid, amount)
                    lost[uid] = amount
            return lost
        return await self._ban_commit(work)

    async def ban_refund(self, guild_id: int, amounts: dict[int, int]):
        async def work():
            for uid, amount in amounts.items():
                await self._ban_pay_locked(guild_id, uid, amount)
        await self._ban_commit(work)

    async def ban_game_open(self, guild_id: int, kind: str, stakes: dict[int, int], life: bool) -> int | None:
        """Take every stake and record the game in one step. None (and nobody is charged) if someone is short."""
        async def work():
            for uid, amount in stakes.items():
                if amount <= 0 or await self._ban_total_locked(guild_id, uid) < amount:
                    return None
            for uid, amount in stakes.items():
                await self._ban_take_locked(guild_id, uid, amount)
            cur = await self.conn.execute("INSERT INTO ban_games (guild_id, kind, stakes, life, at) VALUES (?, ?, ?, ?, ?)",
                                          (guild_id, kind, json.dumps(stakes), int(life), time.time()))
            return cur.lastrowid
        return await self._ban_commit(work)

    async def _ban_game_locked(self, guild_id: int, game_id: int) -> dict | None:
        cur = await self.conn.execute("SELECT id, kind, stakes, life, status, payouts, died FROM ban_games "
                                      "WHERE guild_id=? AND id=?", (guild_id, game_id))
        row = await cur.fetchone()
        if row is None:
            return None
        ids = lambda text: {int(k): v for k, v in json.loads(text or "{}").items()}     # noqa: E731
        return {"id": row[0], "kind": row[1], "stakes": ids(row[2]), "life": bool(row[3]), "status": row[4],
                "payouts": ids(row[5]), "died": json.loads(row[6] or "[]")}

    async def ban_game(self, guild_id: int, game_id: int) -> dict | None:
        async with self.lock:
            return await self._ban_game_locked(guild_id, game_id)

    async def ban_games_open(self, guild_id: int) -> list[dict]:
        async with self.lock:
            cur = await self.conn.execute("SELECT id FROM ban_games WHERE guild_id=? AND status='open' ORDER BY id", (guild_id,))
            return [await self._ban_game_locked(guild_id, gid) for (gid,) in await cur.fetchall()]

    async def ban_games_since(self, guild_id: int, since: float) -> list[dict]:
        """Every game of this match that started after this time, oldest first."""
        async with self.lock:
            cur = await self.conn.execute("SELECT id FROM ban_games WHERE guild_id=? AND at>=? ORDER BY id", (guild_id, since))
            return [await self._ban_game_locked(guild_id, gid) for (gid,) in await cur.fetchall()]

    async def ban_game_close(self, guild_id: int, game_id: int, payouts: dict[int, int] | None) -> bool:
        """Pay out a game, or return every stake if payouts is None. False if it was already settled."""
        async def work():
            game = await self._ban_game_locked(guild_id, game_id)
            if game is None or game["status"] != "open":
                return False
            for uid, amount in (game["stakes"] if payouts is None else payouts).items():
                await self._ban_pay_locked(guild_id, uid, amount)
            await self.conn.execute("UPDATE ban_games SET status=?, payouts=? WHERE id=?",
                                    ("void" if payouts is None else "settled", json.dumps(payouts or {}), game_id))
            return True
        return await self._ban_commit(work)

    async def ban_game_died(self, game_id: int, user_ids: list[int]):
        async with self.lock:
            await self.conn.execute("UPDATE ban_games SET died=? WHERE id=?", (json.dumps(user_ids), game_id))
            await self.conn.commit()

    async def ban_game_nullify(self, guild_id: int, game_id: int) -> tuple[int, int] | None:
        """Undo a settled game: the winners' gains go back to the losers. Returns (given back, lost by the losers). Only
        what the winners still have can be taken back. None if there is no settled game with this number."""
        async def work():
            game = await self._ban_game_locked(guild_id, game_id)
            if game is None or game["status"] != "settled":
                return None
            net = {uid: game["payouts"].get(uid, 0) - stake for uid, stake in game["stakes"].items()}
            pool = 0
            for uid, gain in net.items():
                if gain > 0:
                    take = min(gain, await self._ban_total_locked(guild_id, uid))
                    await self._ban_take_locked(guild_id, uid, take)
                    pool += take
            losses = {uid: -n for uid, n in net.items() if n < 0}
            owed, left = sum(losses.values()), pool
            for i, (uid, loss) in enumerate(losses.items()):
                back = left if i == len(losses) - 1 else pool * loss // owed
                await self._ban_pay_locked(guild_id, uid, back)
                left -= back
            await self.conn.execute("UPDATE ban_games SET status='void' WHERE id=?", (game_id,))
            return pool, owed
        return await self._ban_commit(work)

    async def ban_members(self, guild_id: int) -> dict[int, dict]:
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id, team, role, robber, dead, ref FROM ban_members WHERE guild_id=?",
                                          (guild_id,))
            rows = await cur.fetchall()
        return {uid: {"team": t, "role": r, "robber": bool(rb), "dead": bool(d), "ref": bool(ref) or t == "R"}
                for uid, t, r, rb, d, ref in rows}

    async def ban_member_set(self, guild_id: int, user_id: int, **fields):
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO ban_members (guild_id, user_id, team) VALUES (?, ?, '')",
                                    (guild_id, user_id))
            if "team" in fields:        # putting a referee on a side doesn't take the job away
                await self.conn.execute("UPDATE ban_members SET ref=1 WHERE guild_id=? AND user_id=? AND team='R'",
                                        (guild_id, user_id))
            for key, value in fields.items():
                await self.conn.execute(f"UPDATE ban_members SET {key}=? WHERE guild_id=? AND user_id=?",
                                        (value, guild_id, user_id))
            await self.conn.commit()

    async def ban_daily_add(self, guild_id: int, user_id: int, kind: str, day: str) -> int:
        """Adds one to a daily count and returns the new total (for a count of one a day, check it before adding)."""
        async with self.lock:
            await self.conn.execute(
                "INSERT INTO ban_daily (guild_id, user_id, kind, day, count) VALUES (?, ?, ?, ?, 1) "
                "ON CONFLICT(guild_id, user_id, kind, day) DO UPDATE SET count = count + 1",
                (guild_id, user_id, kind, day))
            cur = await self.conn.execute("SELECT count FROM ban_daily WHERE guild_id=? AND user_id=? AND kind=? AND day=?",
                                          (guild_id, user_id, kind, day))
            total = (await cur.fetchone())[0]
            await self.conn.commit()
            return total

    async def ban_daily_get(self, guild_id: int, user_id: int, kind: str, day: str) -> int:
        async with self.lock:
            cur = await self.conn.execute("SELECT count FROM ban_daily WHERE guild_id=? AND user_id=? AND kind=? AND day=?",
                                          (guild_id, user_id, kind, day))
            row = await cur.fetchone()
        return row[0] if row else 0

    async def ban_rank(self, guild_id: int) -> list[int]:
        """Member ids by bank balance, richest first."""
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id FROM users WHERE guild_id=? ORDER BY bank DESC, user_id",
                                          (guild_id,))
            return [row[0] for row in await cur.fetchall()]

    async def ledger_rows(self, guild_id: int, since: float) -> list[tuple[int, str, int]]:
        """(user id, command, change) for every cash and bank change since the given time."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT user_id, source, delta FROM ledger WHERE guild_id=? AND ts>=?", (guild_id, since))
            return await cur.fetchall()

    # ----- updates channel: the last build each server was told about -----

    async def last_build_seen(self, guild_id: int) -> int | None:
        cur = await self.conn.execute("SELECT build FROM update_state WHERE guild_id=?", (guild_id,))
        row = await cur.fetchone()
        return row[0] if row else None

    async def random_bounty_last(self, guild_id: int) -> float:
        """When the daily random bounty last went up in this server (0 = never)."""
        async with self.lock:
            cur = await self.conn.execute("SELECT last_at FROM random_bounty_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return float(row[0]) if row else 0.0

    async def random_bounty_set(self, guild_id: int, when: float):
        async with self.lock:
            await self.conn.execute("INSERT OR REPLACE INTO random_bounty_state (guild_id, last_at) VALUES (?, ?)",
                                    (guild_id, when))
            await self.conn.commit()

    async def bank_tax_run(self, guild_id: int, now: float, period: float = 24 * 60 * 60) -> int:
        """Tax bank balances once per period. Every 10,000,000 in the bank adds 2% to the rate, capped at 10%
        (so 10M-19.99M pays 2%, 20M pays 4%, ... 50M and up pays 10%). Returns the total taken, or 0 when the
        period hasn't passed yet. The first run only starts the clock, so nobody is taxed the moment this ships."""
        async with self.lock:
            cur = await self.conn.execute("SELECT last_at FROM bank_tax_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            if row is None:
                await self.conn.execute("INSERT INTO bank_tax_state (guild_id, last_at) VALUES (?, ?)", (guild_id, now))
                await self.conn.commit()
                return 0
            if now - float(row[0]) < period:
                return 0
            cur = await self.conn.execute(
                "SELECT user_id, bank FROM users WHERE guild_id=? AND bank >= 10000000 AND user_id NOT IN "
                "(SELECT user_id FROM ban_wallets WHERE guild_id=?)", (guild_id, guild_id))     # not during a BAN match
            total = 0
            for uid, bank in await cur.fetchall():
                rate = min(10, 2 * (bank // 10_000_000))          # percent
                tax = bank * rate // 100
                if tax > 0:
                    await self.conn.execute("UPDATE users SET bank = bank - ? WHERE guild_id=? AND user_id=?",
                                            (tax, guild_id, uid))
                    total += tax
            await self.conn.execute("UPDATE bank_tax_state SET last_at=? WHERE guild_id=?", (now, guild_id))
            await self.conn.commit()
            return total

    async def set_build_seen(self, guild_id: int, build: int):
        async with self.lock:
            await self.conn.execute("INSERT OR REPLACE INTO update_state (guild_id, build) VALUES (?, ?)",
                                    (guild_id, build))
            await self.conn.commit()

    # ----- custom command aliases -----

    def aliases(self, guild_id: int) -> dict[str, str]:
        return self._aliases.get(guild_id, {})

    async def alias_set(self, guild_id: int, alias: str, target: str):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO aliases (guild_id, alias, target) VALUES (?, ?, ?)",
                (guild_id, alias, target),
            )
            await self.conn.commit()
        self._aliases.setdefault(guild_id, {})[alias] = target

    async def alias_remove(self, guild_id: int, alias: str) -> bool:
        async with self.lock:
            await self.conn.execute("DELETE FROM aliases WHERE guild_id=? AND alias=?", (guild_id, alias))
            await self.conn.commit()
        return self._aliases.get(guild_id, {}).pop(alias, None) is not None

    # ----- bet limits (set with /maximum bet and /maximum game) -----

    def bet_limit(self, guild_id: int, command: str | None = None) -> int:
        """The most one bet may be for this game: its own limit if an admin set one, else the server's, else the default."""
        if command and command in self._bet_limits.get(guild_id, {}):
            return self._bet_limits[guild_id][command]
        return self._settings.get(guild_id, {}).get("max_bet") or config.MAX_BET

    def game_bet_limit(self, guild_id: int, command: str) -> int | None:
        """Only the limit an admin set for this game (None if it uses the server limit)."""
        return self._bet_limits.get(guild_id, {}).get(command)

    async def game_bet_set(self, guild_id: int, command: str, amount: int | None):
        async with self.lock:
            if amount is None:
                await self.conn.execute("DELETE FROM game_bet_limits WHERE guild_id=? AND command=?", (guild_id, command))
            else:
                await self.conn.execute(
                    "INSERT OR REPLACE INTO game_bet_limits (guild_id, command, amount) VALUES (?, ?, ?)",
                    (guild_id, command, amount))
            await self.conn.commit()
        if amount is None:
            self._bet_limits.get(guild_id, {}).pop(command, None)
        else:
            self._bet_limits.setdefault(guild_id, {})[command] = amount

    # ----- per-command cooldown overrides (set with /cooldown set) -----

    def cooldown_overrides(self, guild_id: int) -> dict[str, int]:
        return self._cooldowns.get(guild_id, {})

    async def cooldown_set(self, guild_id: int, command: str, seconds: int):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO command_cooldowns (guild_id, command, seconds) VALUES (?, ?, ?)",
                (guild_id, command, seconds),
            )
            await self.conn.commit()
        self._cooldowns.setdefault(guild_id, {})[command] = seconds

    async def cooldown_set_many(self, guild_id: int, values: dict[str, int]):
        async with self.lock:
            await self.conn.executemany(
                "INSERT OR REPLACE INTO command_cooldowns (guild_id, command, seconds) VALUES (?, ?, ?)",
                [(guild_id, c, s) for c, s in values.items()])
            await self.conn.commit()
        self._cooldowns.setdefault(guild_id, {}).update(values)

    async def cooldown_clear(self, guild_id: int):
        async with self.lock:
            await self.conn.execute("DELETE FROM command_cooldowns WHERE guild_id=?", (guild_id,))
            await self.conn.commit()
        self._cooldowns.pop(guild_id, None)

    async def cooldown_remove(self, guild_id: int, command: str) -> bool:
        async with self.lock:
            await self.conn.execute(
                "DELETE FROM command_cooldowns WHERE guild_id=? AND command=?", (guild_id, command))
            await self.conn.commit()
        return self._cooldowns.get(guild_id, {}).pop(command, None) is not None

    # ----- shop price overrides (set with /shop price) -----

    def item_shop_price(self, guild_id: int, item_id: str) -> int:
        """What a shop item costs on this server: the admin's /shop price if set, else the default from the base rate,
        less the weekly featured discount. Everything that charges for or quotes a shop item (shop, market, repairs)
        goes through here."""
        override = self._item_prices.get(guild_id, {}).get(item_id)
        price = override if override else config.item_price(item_id, self.settings(guild_id)["base_rate"])
        if item_id in featured_items(guild_id):
            price = max(1, round(price * (1 - FEATURED_DISCOUNT)))
        return price

    def item_price_overrides(self, guild_id: int) -> dict[str, int]:
        return self._item_prices.get(guild_id, {})

    async def item_price_set(self, guild_id: int, item_id: str, price: int):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO shop_prices (guild_id, item_id, price) VALUES (?, ?, ?)",
                (guild_id, item_id, price))
            await self.conn.commit()
        self._item_prices.setdefault(guild_id, {})[item_id] = price

    async def item_price_reset(self, guild_id: int, item_id: str):
        async with self.lock:
            await self.conn.execute("DELETE FROM shop_prices WHERE guild_id=? AND item_id=?", (guild_id, item_id))
            await self.conn.commit()
        self._item_prices.get(guild_id, {}).pop(item_id, None)

    # ----- accounts -----

    async def _ensure(self, guild_id: int, user_id: int):
        await self.conn.execute(
            "INSERT OR IGNORE INTO users (guild_id, user_id, balance) VALUES (?, ?, ?)",
            (guild_id, user_id, self.settings(guild_id)["start_balance"]),
        )

    async def balance(self, guild_id: int, user_id: int) -> int:
        """Cash on hand."""
        return (await self.accounts(guild_id, user_id))[0]

    async def accounts(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(cash, bank)"""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "SELECT balance, bank FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            row = await cur.fetchone()
            await self.conn.commit()
            return row[0], row[1]

    async def _cash_locked(self, guild_id: int, user_id: int) -> int:
        cur = await self.conn.execute("SELECT balance FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        return (await cur.fetchone())[0]

    async def _adjust_locked(self, guild_id: int, user_id: int, delta: int, account: str) -> int:
        """Add/remove money, respecting the max limit and never going below 0. Returns the change applied."""
        col = "balance" if account == "cash" else "bank"
        await self._ensure(guild_id, user_id)
        if account == "cash" and delta > 0:
            # Debt is repaid automatically from any cash the member earns
            cur = await self.conn.execute("SELECT debt FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            debt = (await cur.fetchone())[0]
            if debt > 0:
                pay = min(debt, delta)
                await self.conn.execute("UPDATE users SET debt = debt - ? WHERE guild_id=? AND user_id=?",
                                        (pay, guild_id, user_id))
                activity.record(guild_id, user_id, -pay, "debt")
                delta -= pay
        cur = await self.conn.execute(
            f"SELECT {col} FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
        )
        current = (await cur.fetchone())[0]
        cap = self.settings(guild_id)["max_cash" if account == "cash" else "max_bank"]
        new = current + delta
        if delta >= 0:
            if cap is not None:
                new = min(new, max(cap, current))
        else:
            new = max(new, min(current, 0))   # bank debt is only made by debit()
        await self.conn.execute(f"UPDATE users SET {col}=? WHERE guild_id=? AND user_id=?", (new, guild_id, user_id))
        activity.record(guild_id, user_id, new - current, account)
        return new - current

    async def adjust(self, guild_id: int, user_id: int, delta: int, account: str = "cash") -> int:
        async with self.lock:
            applied = await self._adjust_locked(guild_id, user_id, delta, account)
            await self.conn.commit()
            return applied

    async def bulk_adjust(self, guild_id: int, user_ids: list[int], delta: int, account: str = "cash"):
        """Returns (members_changed, total_change_applied)."""
        async with self.lock:
            total, changed = 0, 0
            for uid in user_ids:
                applied = await self._adjust_locked(guild_id, uid, delta, account)
                total += applied
                changed += 1 if applied else 0
            await self.conn.commit()
            return changed, total

    async def add(self, guild_id: int, user_id: int, amount: int) -> int:
        """Pay out cash (capped by the server's max cash)."""
        return await self.adjust(guild_id, user_id, amount, "cash")

    async def remove(self, guild_id: int, user_id: int, amount: int) -> bool:
        """Take cash if they have enough. Returns False if they can't afford it."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = balance - ? WHERE guild_id=? AND user_id=? AND balance >= ?",
                (amount, guild_id, user_id, amount),
            )
            if cur.rowcount == 1:
                activity.record(guild_id, user_id, -amount, "cash")
            await self.conn.commit()
            return cur.rowcount == 1

    async def transfer(self, guild_id: int, sender: int, receiver: int, amount: int) -> bool:
        """Cash to cash. Fails if the sender is short or the receiver would go over the max cash."""
        async with self.lock:
            await self._ensure(guild_id, sender)
            await self._ensure(guild_id, receiver)
            cap = self.settings(guild_id)["max_cash"]
            if cap is not None:
                cur = await self.conn.execute(
                    "SELECT balance FROM users WHERE guild_id=? AND user_id=?", (guild_id, receiver)
                )
                if (await cur.fetchone())[0] + amount > cap:
                    await self.conn.rollback()
                    return False
            cur = await self.conn.execute(
                "UPDATE users SET balance = balance - ? WHERE guild_id=? AND user_id=? AND balance >= ?",
                (amount, guild_id, sender, amount),
            )
            if cur.rowcount != 1:
                await self.conn.rollback()
                return False
            await self._adjust_locked(guild_id, receiver, amount, "cash")   # repays the receiver's debt first
            activity.record(guild_id, sender, -amount, "cash")
            await self.conn.commit()
            return True

    async def move(self, guild_id: int, user_id: int, amount: int | None, to_bank: bool):
        """Deposit (to_bank=True) or withdraw. amount=None means 'all that fits'.
        Returns (status, value): ok -> amount moved, insufficient -> what they have,
        full -> room left in the destination, empty -> 0."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "SELECT balance, bank FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            cash, bank = await cur.fetchone()
            s = self.settings(guild_id)
            if to_bank:
                avail, held, cap = cash, bank, s["max_bank"]
            else:
                avail, held, cap = bank, cash, s["max_cash"]
            room = None if cap is None else max(cap - max(held, 0), 0)

            if avail <= 0:
                await self.conn.commit()
                return "empty", 0
            amt = (avail if room is None else min(avail, room)) if amount is None else amount
            if amt > avail:
                await self.conn.commit()
                return "insufficient", avail
            if amt <= 0 or (room is not None and amt > room):
                await self.conn.commit()
                return "full", room or 0
            sign = 1 if to_bank else -1
            await self.conn.execute(
                "UPDATE users SET balance = balance - ?, bank = bank + ? WHERE guild_id=? AND user_id=?",
                (sign * amt, sign * amt, guild_id, user_id),
            )
            activity.record(guild_id, user_id, -sign * amt, "cash")
            activity.record(guild_id, user_id, sign * amt, "bank")
            await self.conn.commit()
            return "ok", amt

    async def claim(self, guild_id: int, user_id: int, column: str, cooldown: int, amount: int = 0) -> float:
        """Start a cooldown (optionally paying out `amount` of cash). Returns 0 on success, else seconds remaining."""
        assert column in COOLDOWN_COLUMNS
        async with self.lock:
            await self._ensure(guild_id, user_id)
            now = time.time()
            cur = await self.conn.execute(
                f"UPDATE users SET {column} = ? WHERE guild_id=? AND user_id=? AND {column} <= ?",
                (now, guild_id, user_id, now - cooldown),
            )
            if cur.rowcount == 1:
                if amount:
                    await self._adjust_locked(guild_id, user_id, amount, "cash")   # cash cap and debt repayment apply
                await self.conn.commit()
                return 0
            cur = await self.conn.execute(
                f"SELECT {column} FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            last = (await cur.fetchone())[0]
            await self.conn.commit()
            return max(cooldown - (now - last), 1)

    # ----- debt, fines and withdrawals -----

    async def debt(self, guild_id: int, user_id: int) -> int:
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute("SELECT debt FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            row = await cur.fetchone()
            await self.conn.commit()
            return row[0]

    async def max_withdraw(self, guild_id: int, user_id: int) -> int:
        """The most they can move from bank to cash right now: their bank, limited by the max cash room."""
        cash, bank = await self.accounts(guild_id, user_id)
        cap = self.settings(guild_id)["max_cash"]
        bank = max(bank, 0)
        return bank if cap is None else min(bank, max(cap - cash, 0))

    async def _balances_locked(self, guild_id: int, user_id: int) -> tuple[int, int]:
        cur = await self.conn.execute("SELECT balance, bank FROM users WHERE guild_id=? AND user_id=?",
                                      (guild_id, user_id))
        return await cur.fetchone()

    async def _take_locked(self, guild_id: int, user_id: int, amount: int) -> int:
        """Take `amount` from the member's cash first, then their bank. Returns how much was taken."""
        cash, bank = await self._balances_locked(guild_id, user_id)
        from_cash = min(cash, amount)
        from_bank = min(max(bank, 0), amount - from_cash)
        if from_cash:
            await self._adjust_locked(guild_id, user_id, -from_cash, "cash")
        if from_bank:
            await self._adjust_locked(guild_id, user_id, -from_bank, "bank")
        return from_cash + from_bank

    async def debit(self, guild_id: int, user_id: int, amount: int) -> tuple[int, int]:
        """Admin removal: take from cash first, then bank. Whatever cash can't cover is taken from the bank even
        if that takes it below 0 (the negative bank is the member's debt). Returns (from cash, from bank)."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cash, _ = await self._balances_locked(guild_id, user_id)
            from_cash = min(cash, amount)
            from_bank = amount - from_cash
            if from_cash:
                await self._adjust_locked(guild_id, user_id, -from_cash, "cash")
            if from_bank:
                await self.conn.execute("UPDATE users SET bank = bank - ? WHERE guild_id=? AND user_id=?",
                                        (from_bank, guild_id, user_id))
                activity.record(guild_id, user_id, -from_bank, "bank")
            await self.conn.commit()
            return from_cash, from_bank

    async def fine(self, guild_id: int, user_id: int, amount: int, debt_mult: float,
                   victim: int | None = None) -> tuple[int, int]:
        """Take a fine from the member's total (cash first, then bank). Whatever their total can't cover goes on their
        debt at debt_mult times the shortfall, repaid automatically from future earnings. A rob victim receives the
        amount taken. Returns (amount taken, debt added)."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cash, bank = await self._balances_locked(guild_id, user_id)
            take = min(amount, cash + max(bank, 0))
            taken = await self._take_locked(guild_id, user_id, take)
            if victim is not None and taken:
                await self._adjust_locked(guild_id, victim, taken, "cash")
            owed = 0
            shortfall = amount - take
            if shortfall > 0:
                owed = max(1, round(shortfall * debt_mult))
                await self.conn.execute("UPDATE users SET debt = debt + ? WHERE guild_id=? AND user_id=?",
                                        (owed, guild_id, user_id))
                activity.record(guild_id, user_id, owed, "debt")
            await self.conn.commit()
            return taken, owed

    async def cooldown_claims(self, guild_id: int, user_id: int) -> dict[str, float]:
        """column -> when it was last used, for every database cooldown the member has."""
        async with self.lock:
            cols = ", ".join(COOLDOWN_COLUMNS)
            cur = await self.conn.execute(f"SELECT {cols} FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            row = await cur.fetchone()
            return dict(zip(COOLDOWN_COLUMNS, row)) if row else {}

    async def role_claims(self, guild_id: int, user_id: int) -> dict[int, float]:
        """role id -> when role income was last collected from it."""
        async with self.lock:
            cur = await self.conn.execute("SELECT role_id, last FROM role_income_claims WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            return {rid: last for rid, last in await cur.fetchall()}

    async def command_grant_add(self, guild_id: int, command: str, role_id: int):
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO command_grants (guild_id, command, role_id) VALUES (?, ?, ?)",
                                    (guild_id, command, role_id))
            await self.conn.commit()
        config.COMMAND_GRANTS.setdefault((guild_id, command), set()).add(role_id)

    async def command_grant_remove(self, guild_id: int, command: str, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM command_grants WHERE guild_id=? AND command=? AND role_id=?",
                                          (guild_id, command, role_id))
            await self.conn.commit()
        roles = config.COMMAND_GRANTS.get((guild_id, command), set())
        roles.discard(role_id)
        return cur.rowcount == 1



    async def role_income(self, guild_id: int) -> dict[int, tuple[int, int]]:
        """role id -> (amount, cooldown in seconds) for every role that pays income."""
        async with self.lock:
            cur = await self.conn.execute("SELECT role_id, amount, cooldown FROM role_income WHERE guild_id=?",
                                          (guild_id,))
            return {rid: (amt, cd) for rid, amt, cd in await cur.fetchall()}

    async def role_income_set(self, guild_id: int, role_id: int, amount: int, cooldown: int):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO role_income (guild_id, role_id, amount, cooldown) VALUES (?, ?, ?, ?)",
                (guild_id, role_id, amount, cooldown))
            await self.conn.commit()

    async def role_income_remove(self, guild_id: int, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM role_income WHERE guild_id=? AND role_id=?", (guild_id, role_id))
            await self.conn.commit()
            return cur.rowcount == 1

    def best_house_edge(self, guild_id: int, role_ids) -> float | None:
        """Multiplier (like HOUSE_EDGE) from the lowest house edge among these roles, or None if none has one set."""
        table = getattr(self, "_house_edges", {}).get(guild_id, {})
        pcts = [table[r] for r in role_ids if r in table]
        return 1 - min(pcts) / 100 if pcts else None

    async def role_house_edges(self, guild_id: int) -> dict[int, float]:
        """role id -> house edge in percent."""
        return dict(getattr(self, "_house_edges", {}).get(guild_id, {}))

    async def role_house_edge_set(self, guild_id: int, role_id: int, percent: float):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO role_house_edge (guild_id, role_id, percent) VALUES (?, ?, ?)",
                (guild_id, role_id, percent))
            await self.conn.commit()
        self._house_edges.setdefault(guild_id, {})[role_id] = percent

    async def role_house_edge_remove(self, guild_id: int, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM role_house_edge WHERE guild_id=? AND role_id=?", (guild_id, role_id))
            await self.conn.commit()
        removed = self._house_edges.get(guild_id, {}).pop(role_id, None) is not None
        return removed and cur.rowcount == 1

    def best_pet_boost(self, guild_id: int, role_ids) -> float:
        """Extra odds for Epic and Legendary pets as a fraction (0.05 = 5%), from the best boosted role."""
        table = getattr(self, "_pet_boosts", {}).get(guild_id, {})
        pcts = [table[r] for r in role_ids if r in table]
        return max(pcts) / 100 if pcts else 0.0

    async def role_pet_boosts(self, guild_id: int) -> dict[int, float]:
        return dict(getattr(self, "_pet_boosts", {}).get(guild_id, {}))

    async def role_pet_boost_set(self, guild_id: int, role_id: int, percent: float):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO role_pet_boost (guild_id, role_id, percent) VALUES (?, ?, ?)",
                (guild_id, role_id, percent))
            await self.conn.commit()
        self._pet_boosts.setdefault(guild_id, {})[role_id] = percent

    async def role_pet_boost_remove(self, guild_id: int, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM role_pet_boost WHERE guild_id=? AND role_id=?", (guild_id, role_id))
            await self.conn.commit()
        removed = self._pet_boosts.get(guild_id, {}).pop(role_id, None) is not None
        return removed and cur.rowcount == 1

    async def doall_roles(self, guild_id: int) -> set[int]:
        """Role ids that may use the doall command."""
        async with self.lock:
            cur = await self.conn.execute("SELECT role_id FROM doall_roles WHERE guild_id=?", (guild_id,))
            return {rid for (rid,) in await cur.fetchall()}

    async def doall_role_add(self, guild_id: int, role_id: int):
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO doall_roles (guild_id, role_id) VALUES (?, ?)", (guild_id, role_id))
            await self.conn.commit()

    async def doall_role_remove(self, guild_id: int, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM doall_roles WHERE guild_id=? AND role_id=?", (guild_id, role_id))
            await self.conn.commit()
            return cur.rowcount == 1

    async def role_collect(self, guild_id: int, user_id: int, roles: dict[int, tuple[int, int]]):
        """Pay the income of each of these roles that is off cooldown. roles: role id -> (amount, cooldown).
        Returns (cash actually added, [(role id, amount)] paid, [(role id, seconds left)] still cooling down)."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            now = time.time()
            paid, waiting = [], []
            for role_id, (amount, cooldown) in roles.items():
                cur = await self.conn.execute(
                    "SELECT last FROM role_income_claims WHERE guild_id=? AND user_id=? AND role_id=?",
                    (guild_id, user_id, role_id))
                row = await cur.fetchone()
                if row and now - row[0] < cooldown:
                    waiting.append((role_id, cooldown - (now - row[0])))
                    continue
                paid.append((role_id, amount))
                await self.conn.execute(
                    "INSERT OR REPLACE INTO role_income_claims (guild_id, user_id, role_id, last) VALUES (?, ?, ?, ?)",
                    (guild_id, user_id, role_id, now))
            total = sum(a for _, a in paid)
            applied = await self._adjust_locked(guild_id, user_id, total, "cash") if total else 0
            await self.conn.commit()
            return applied, paid, waiting

    # ----- leaderboard / stats -----

    async def ranked(self, guild_id: int, by: str = "net") -> list[tuple[int, int]]:
        """Every account, highest first: by "net" (cash + bank) or by "cash"."""
        expr = "balance + bank" if by == "net" else "balance"
        async with self.lock:
            cur = await self.conn.execute(
                f"SELECT user_id, {expr} AS total FROM users WHERE guild_id=? ORDER BY total DESC, user_id", (guild_id,))
            return await cur.fetchall()

    async def top(self, guild_id: int, limit: int = 10):
        """Ranked by net worth (cash + bank)."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT user_id, balance + bank AS total FROM users WHERE guild_id=? "
                "ORDER BY total DESC LIMIT ?",
                (guild_id, limit),
            )
            return await cur.fetchall()

    async def rank(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(position on the leaderboard, number of accounts)"""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "SELECT balance + bank FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            total = (await cur.fetchone())[0]
            cur = await self.conn.execute(
                "SELECT COUNT(*) FROM users WHERE guild_id=? AND balance + bank > ?", (guild_id, total)
            )
            ahead = (await cur.fetchone())[0]
            cur = await self.conn.execute("SELECT COUNT(*) FROM users WHERE guild_id=?", (guild_id,))
            count = (await cur.fetchone())[0]
            await self.conn.commit()
            return ahead + 1, count

    async def stats(self, guild_id: int) -> dict:
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(balance), 0), COALESCE(SUM(bank), 0), "
                "COALESCE(MAX(balance + bank), 0) FROM users WHERE guild_id=?", (guild_id,)
            )
            accounts, cash, bank, richest_total = await cur.fetchone()
            cur = await self.conn.execute(
                "SELECT user_id FROM users WHERE guild_id=? ORDER BY balance + bank DESC LIMIT 1", (guild_id,)
            )
            row = await cur.fetchone()
            return {"accounts": accounts, "cash": cash, "bank": bank,
                    "richest_id": row[0] if row else None, "richest_total": richest_total}

    # ----- admin tools -----

    async def reset_user(self, guild_id: int, user_id: int):
        async with self.lock:
            await self._ensure(guild_id, user_id)
            await self.conn.execute(
                "UPDATE users SET balance=?, bank=0, debt=0 WHERE guild_id=? AND user_id=?",
                (self.settings(guild_id)["start_balance"], guild_id, user_id),
            )
            await self.conn.commit()

    async def reset_all(self, guild_id: int) -> int:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM users WHERE guild_id=?", (guild_id,))
            await self.conn.commit()
            return cur.rowcount

    async def all_user_ids(self, guild_id: int) -> list[int]:
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id FROM users WHERE guild_id=?", (guild_id,))
            return [r[0] for r in await cur.fetchall()]

    async def delete_users(self, guild_id: int, user_ids: list[int]) -> int:
        async with self.lock:
            for uid in user_ids:
                await self.conn.execute("DELETE FROM users WHERE guild_id=? AND user_id=?", (guild_id, uid))
                await self.conn.execute("DELETE FROM pets WHERE guild_id=? AND user_id=?", (guild_id, uid))
                await self.conn.execute("DELETE FROM items WHERE guild_id=? AND user_id=?", (guild_id, uid))
                await self.conn.execute("DELETE FROM item_wear WHERE guild_id=? AND user_id=?", (guild_id, uid))
                await self.conn.execute("DELETE FROM role_income_claims WHERE guild_id=? AND user_id=?", (guild_id, uid))
            await self.conn.commit()
            return len(user_ids)

    # ----- custom pets (made with /pet add) -----

    async def custom_pet_save(self, guild_id: int, pet_id: str, name: str, emoji: str, rarity: str):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO custom_pets (guild_id, pet_id, name, emoji, rarity) VALUES (?, ?, ?, ?, ?)",
                (guild_id, pet_id, name, emoji, rarity))
            await self.conn.commit()

    async def custom_pet_delete(self, guild_id: int, pet_id: str):
        async with self.lock:
            await self.conn.execute("DELETE FROM custom_pets WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            await self.conn.execute("DELETE FROM pets WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            await self.conn.execute("DELETE FROM pet_favourites WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            await self.conn.execute("DELETE FROM pet_prices WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            for table in ("pet_market", "pet_wishes", "pet_nicknames"):
                await self.conn.execute(f"DELETE FROM {table} WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            await self.conn.commit()

    # ----- pets -----

    async def pet_add(self, guild_id: int, user_id: int, pet_id: str, level: int = 1) -> int:
        """Give someone a pet. Returns how many of that pet they own now. A pet they already have keeps its level
        unless the new one is higher."""
        async with self.lock:
            await self.conn.execute(
                "INSERT INTO pets (guild_id, user_id, pet_id, count, level) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(guild_id, user_id, pet_id) DO UPDATE SET count = count + 1, "
                "xp = CASE WHEN excluded.level > level THEN 0 ELSE xp END, level = MAX(level, excluded.level)",
                (guild_id, user_id, pet_id, level),
            )
            cur = await self.conn.execute(
                "SELECT count FROM pets WHERE guild_id=? AND user_id=? AND pet_id=?", (guild_id, user_id, pet_id)
            )
            n = (await cur.fetchone())[0]
            await self.conn.commit()
            return n

    def merchant_price(self, guild_id: int, pet_id: str) -> int:
        """What the pet merchant charges for a pet: the admin's price if one is set, else the default."""
        override = self._pet_prices.get(guild_id, {}).get(pet_id)
        return override if override is not None else config.merchant_base_price(self.settings(guild_id)["base_rate"], pet_id)

    async def pet_price_set(self, guild_id: int, pet_id: str, price: int | None):
        async with self.lock:
            if price is None:
                await self.conn.execute("DELETE FROM pet_prices WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO pet_prices (guild_id, pet_id, price) VALUES (?, ?, ?)",
                                        (guild_id, pet_id, price))
            await self.conn.commit()
        if price is None:
            self._pet_prices.get(guild_id, {}).pop(pet_id, None)
        else:
            self._pet_prices.setdefault(guild_id, {})[pet_id] = price

    # ----- eternal merchant -----

    async def eternal_get(self, guild_id: int) -> tuple | None:
        """(channel id, message id, stock, sold, day) for the server's eternal merchant, or None."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT channel_id, message_id, stock, sold, day FROM eternal_merchant WHERE guild_id=?", (guild_id,))
            return await cur.fetchone()

    async def eternal_rows(self) -> list[tuple]:
        """(guild id, channel id, message id, stock, sold, day) for every server with an eternal merchant."""
        async with self.lock:
            cur = await self.conn.execute("SELECT guild_id, channel_id, message_id, stock, sold, day FROM eternal_merchant")
            return await cur.fetchall()

    async def eternal_save(self, guild_id: int, channel_id: int, message_id: int, stock: list[str], day: str):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO eternal_merchant (guild_id, channel_id, message_id, stock, sold, day) "
                "VALUES (?, ?, ?, ?, '', ?)", (guild_id, channel_id, message_id, ",".join(stock), day))
            await self.conn.commit()

    async def eternal_clear(self, guild_id: int):
        async with self.lock:
            await self.conn.execute("DELETE FROM eternal_merchant WHERE guild_id=?", (guild_id,))
            await self.conn.commit()

    async def eternal_mark_sold(self, guild_id: int, pet_id: str):
        async with self.lock:
            cur = await self.conn.execute("SELECT sold FROM eternal_merchant WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            if row is None:
                return
            sold = [p for p in row[0].split(",") if p] + [pet_id]
            await self.conn.execute("UPDATE eternal_merchant SET sold=? WHERE guild_id=?", (",".join(sold), guild_id))
            await self.conn.commit()

    async def pet_list(self, guild_id: int, user_id: int) -> list[tuple[str, int, int]]:
        """(pet id, copies owned, level) for every pet the member has."""
        async with self.lock:
            cur = await self.conn.execute("SELECT pet_id, count, level FROM pets WHERE guild_id=? AND user_id=? AND count > 0",
                                          (guild_id, user_id))
            return await cur.fetchall()

    async def pet_remove_one(self, guild_id: int, user_id: int, pet_id: str):
        async with self.lock:
            await self.conn.execute("UPDATE pets SET count = count - 1 WHERE guild_id=? AND user_id=? AND pet_id=?",
                                    (guild_id, user_id, pet_id))
            await self.conn.execute("DELETE FROM pets WHERE guild_id=? AND user_id=? AND pet_id=? AND count <= 0",
                                    (guild_id, user_id, pet_id))
            await self.conn.commit()

    # ----- pet nicknames -----

    async def nickname_map(self, guild_id: int, user_id: int) -> dict[str, str]:
        """pet id -> the member's nickname for it."""
        async with self.lock:
            cur = await self.conn.execute("SELECT pet_id, nickname FROM pet_nicknames WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            return {pid: nick for pid, nick in await cur.fetchall()}

    async def nickname_set(self, guild_id: int, user_id: int, pet_id: str, nickname: str | None):
        """Set a nickname, or remove it when nickname is None."""
        async with self.lock:
            if nickname is None:
                await self.conn.execute("DELETE FROM pet_nicknames WHERE guild_id=? AND user_id=? AND pet_id=?",
                                        (guild_id, user_id, pet_id))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO pet_nicknames (guild_id, user_id, pet_id, nickname) "
                                        "VALUES (?, ?, ?, ?)", (guild_id, user_id, pet_id, nickname))
            await self.conn.commit()

    # ----- pet sales (market) -----

    async def sale_record(self, guild_id: int, pet_id: str, level: int, price: int):
        async with self.lock:
            await self.conn.execute("INSERT INTO pet_sales (guild_id, pet_id, level, price, at) VALUES (?, ?, ?, ?, ?)",
                                    (guild_id, pet_id, level, price, time.time()))
            await self.conn.commit()

    async def sales_recent(self, guild_id: int, pet_id: str, limit: int = 5) -> list[tuple[int, int, float]]:
        """The latest market sales of one pet: (level, price, time), newest first."""
        async with self.lock:
            cur = await self.conn.execute("SELECT level, price, at FROM pet_sales WHERE guild_id=? AND pet_id=? "
                                          "ORDER BY id DESC LIMIT ?", (guild_id, pet_id, limit))
            return await cur.fetchall()

    # ----- bet presets -----

    async def preset_get(self, guild_id: int, user_id: int, name: str) -> str | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT amount FROM bet_presets WHERE guild_id=? AND user_id=? AND name=?",
                                          (guild_id, user_id, name))
            row = await cur.fetchone()
            return row[0] if row else None

    async def preset_set(self, guild_id: int, user_id: int, name: str, amount: str):
        async with self.lock:
            await self.conn.execute("INSERT OR REPLACE INTO bet_presets (guild_id, user_id, name, amount) VALUES (?, ?, ?, ?)",
                                    (guild_id, user_id, name, amount))
            await self.conn.commit()

    async def preset_delete(self, guild_id: int, user_id: int, name: str) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM bet_presets WHERE guild_id=? AND user_id=? AND name=?",
                                          (guild_id, user_id, name))
            await self.conn.commit()
            return cur.rowcount > 0

    async def preset_list(self, guild_id: int, user_id: int) -> list[tuple[str, str]]:
        async with self.lock:
            cur = await self.conn.execute("SELECT name, amount FROM bet_presets WHERE guild_id=? AND user_id=? ORDER BY name",
                                          (guild_id, user_id))
            return await cur.fetchall()

    # ----- lobby ping role -----

    async def lobby_ping_get(self, guild_id: int) -> int | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT role_id FROM lobby_ping WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return row[0] if row else None

    async def lobby_ping_set(self, guild_id: int, role_id: int | None):
        async with self.lock:
            if role_id is None:
                await self.conn.execute("DELETE FROM lobby_ping WHERE guild_id=?", (guild_id,))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO lobby_ping (guild_id, role_id) VALUES (?, ?)", (guild_id, role_id))
            await self.conn.commit()

    # ----- daily digest -----

    async def digest_last(self, guild_id: int) -> str | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT day FROM digest_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            return row[0] if row else None

    async def digest_mark(self, guild_id: int, day: str):
        async with self.lock:
            await self.conn.execute("INSERT OR REPLACE INTO digest_state (guild_id, day) VALUES (?, ?)", (guild_id, day))
            await self.conn.commit()

    async def digest_stats(self, guild_id: int, since: float) -> tuple[int, int, int, int, int]:
        """(games played, total bet, net to the house-side players, players who played, money earned) since a time."""
        async with self.lock:
            cur = await self.conn.execute("SELECT COUNT(*), COALESCE(SUM(bet), 0), COALESCE(SUM(net), 0), "
                                          "COUNT(DISTINCT user_id) FROM game_history WHERE guild_id=? AND at>=?",
                                          (guild_id, since))
            games, wagered, net, players = await cur.fetchone()
            cur = await self.conn.execute("SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE guild_id=? AND ts>=? AND delta>0",
                                          (guild_id, since))
            earned = (await cur.fetchone())[0]
            return games, wagered, net, players, earned

    async def pet_favourite_toggle(self, guild_id: int, user_id: int, pet_id: str) -> bool:
        """Favourite or unfavourite a pet. Returns True if it's now a favourite."""
        async with self.lock:
            cur = await self.conn.execute("SELECT 1 FROM pet_favourites WHERE guild_id=? AND user_id=? AND pet_id=?",
                                          (guild_id, user_id, pet_id))
            on = await cur.fetchone() is None
            if on:
                await self.conn.execute("INSERT INTO pet_favourites (guild_id, user_id, pet_id) VALUES (?, ?, ?)",
                                        (guild_id, user_id, pet_id))
            else:
                await self.conn.execute("DELETE FROM pet_favourites WHERE guild_id=? AND user_id=? AND pet_id=?",
                                        (guild_id, user_id, pet_id))
            await self.conn.commit()
            return on

    # ----- pet trading and the market -----
    # Each pet stack has one level. Moving one copy moves it at that level.

    async def _pet_take_locked(self, guild_id: int, user_id: int, pet_id: str) -> int | None:
        """Take one copy of a pet off a member. Returns its level, or None if they don't own it or it's a favourite."""
        cur = await self.conn.execute("SELECT count, level FROM pets WHERE guild_id=? AND user_id=? AND pet_id=?",
                                      (guild_id, user_id, pet_id))
        row = await cur.fetchone()
        cur = await self.conn.execute("SELECT 1 FROM pet_favourites WHERE guild_id=? AND user_id=? AND pet_id=?",
                                      (guild_id, user_id, pet_id))
        if row is None or row[0] <= 0 or await cur.fetchone():
            return None
        await self.conn.execute("UPDATE pets SET count = count - 1 WHERE guild_id=? AND user_id=? AND pet_id=?",
                                (guild_id, user_id, pet_id))
        await self.conn.execute("DELETE FROM pets WHERE guild_id=? AND user_id=? AND pet_id=? AND count <= 0",
                                (guild_id, user_id, pet_id))
        return row[1]

    async def _pet_give_locked(self, guild_id: int, user_id: int, pet_id: str, level: int):
        await self.conn.execute(
            "INSERT INTO pets (guild_id, user_id, pet_id, count, level) VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(guild_id, user_id, pet_id) DO UPDATE SET count = count + 1, "
            "xp = CASE WHEN excluded.level > level THEN 0 ELSE xp END, level = MAX(level, excluded.level)",
            (guild_id, user_id, pet_id, level))

    async def pet_take(self, guild_id: int, user_id: int, pet_id: str) -> int | None:
        async with self.lock:
            level = await self._pet_take_locked(guild_id, user_id, pet_id)
            await self.conn.commit()
            return level

    async def pet_is_favourite(self, guild_id: int, user_id: int, pet_id: str) -> bool:
        async with self.lock:
            cur = await self.conn.execute("SELECT 1 FROM pet_favourites WHERE guild_id=? AND user_id=? AND pet_id=?",
                                          (guild_id, user_id, pet_id))
            return await cur.fetchone() is not None

    async def pet_give(self, guild_id: int, user_id: int, pet_id: str, level: int):
        async with self.lock:
            await self._pet_give_locked(guild_id, user_id, pet_id, level)
            await self.conn.commit()

    async def pet_swap(self, guild_id: int, a: int, pet_a: str, b: int, pet_b: str, expected: tuple[int, int] | None = None) -> bool:
        """a gives pet_a and b gives pet_b, both or neither. Each keeps the level of the pet they gave. With expected
        set to (level of pet_a, level of pet_b), nothing moves if either level is no longer the one that was offered."""
        async with self.lock:
            level_a = await self._pet_take_locked(guild_id, a, pet_a)
            level_b = await self._pet_take_locked(guild_id, b, pet_b) if level_a is not None else None
            if level_a is None or level_b is None or (expected is not None and (level_a, level_b) != tuple(expected)):
                await self.conn.rollback()
                return False
            await self._pet_give_locked(guild_id, a, pet_b, level_b)
            await self._pet_give_locked(guild_id, b, pet_a, level_a)
            await self.conn.commit()
            return True

    async def market_list(self, guild_id: int, seller: int, pet_id: str, price: int) -> int | None:
        """Put one of the seller's pets up for sale. Returns the listing number, or None if they can't."""
        async with self.lock:
            level = await self._pet_take_locked(guild_id, seller, pet_id)
            if level is None:
                await self.conn.rollback()
                return None
            cur = await self.conn.execute(
                "INSERT INTO pet_market (guild_id, seller_id, pet_id, level, price, listed_at) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, seller, pet_id, level, price, time.time()))
            await self.conn.commit()
            return cur.lastrowid

    async def market_page(self, guild_id: int, page: int) -> tuple[list[tuple], int]:
        """(listings on this page, total listings). Cheapest first."""
        rows = await self.market_all(guild_id)
        start = page * config.PET_MARKET_PAGE
        return rows[start:start + config.PET_MARKET_PAGE], len(rows)

    async def market_all(self, guild_id: int) -> list[tuple]:
        """Every listing in the server, cheapest first: (id, seller, pet, level, price). Listings of a custom pet that
        has since been deleted are left out."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT id, seller_id, pet_id, level, price FROM pet_market WHERE guild_id=? ORDER BY price, id", (guild_id,))
            return [row for row in await cur.fetchall() if row[2] in config.PETS]

    async def market_take(self, guild_id: int, listing_id: int, seller: int | None = None) -> tuple | None:
        """Remove a listing and return (seller, pet, level, price). Only one caller can get a given listing.
        With seller set, only that seller's listing is taken."""
        async with self.lock:
            sql = "SELECT seller_id, pet_id, level, price FROM pet_market WHERE guild_id=? AND id=?"
            args = [guild_id, listing_id]
            if seller is not None:
                sql += " AND seller_id=?"
                args.append(seller)
            cur = await self.conn.execute(sql, args)
            row = await cur.fetchone()
            if row is None or row[1] not in config.PETS:
                return None
            await self.conn.execute("DELETE FROM pet_market WHERE guild_id=? AND id=?", (guild_id, listing_id))
            await self.conn.commit()
            return row

    async def market_restore(self, guild_id: int, listing_id: int, seller: int, pet_id: str, level: int, price: int):
        """Put a listing back exactly as it was (used when a buyer can't pay)."""
        async with self.lock:
            await self.conn.execute(
                "INSERT INTO pet_market (id, guild_id, seller_id, pet_id, level, price, listed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (listing_id, guild_id, seller, pet_id, level, price, time.time()))
            await self.conn.commit()

    # ----- exotic pets unlocked for a server, and the exclusive market item -----
    async def unlock_pet(self, guild_id: int, pet_id: str):
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO pet_unlocks (guild_id, pet_id) VALUES (?, ?)", (guild_id, pet_id))
            await self.conn.commit()

    async def unlocked_pets(self, guild_id: int) -> set[str]:
        async with self.lock:
            cur = await self.conn.execute("SELECT pet_id FROM pet_unlocks WHERE guild_id=?", (guild_id,))
            return {row[0] for row in await cur.fetchall()}

    async def exclusive_state_get(self, guild_id: int) -> dict | None:
        async with self.lock:
            cur = await self.conn.execute("SELECT data FROM exclusive_state WHERE guild_id=?", (guild_id,))
            row = await cur.fetchone()
            state = json.loads(row[0]) if row else None
            if state and state.get("kind") == "pet" and state.get("id") not in config.PETS:
                state["kind"] = None        # a custom pet that has since been deleted: nothing is on sale
            return state

    async def exclusive_state_set(self, guild_id: int, data: dict):
        async with self.lock:
            await self.conn.execute(
                "INSERT INTO exclusive_state (guild_id, data) VALUES (?, ?) "
                "ON CONFLICT(guild_id) DO UPDATE SET data = excluded.data", (guild_id, json.dumps(data)))
            await self.conn.commit()

    async def exclusive_states(self) -> list[tuple[int, dict]]:
        async with self.lock:
            cur = await self.conn.execute("SELECT guild_id, data FROM exclusive_state")
            return [(row[0], json.loads(row[1])) for row in await cur.fetchall()]

    # ----- wishlists -----
    async def wish_add(self, guild_id: int, user_id: int, pet_id: str) -> bool:
        """Add a pet to a member's wishlist. False if it was already there."""
        async with self.lock:
            cur = await self.conn.execute("INSERT OR IGNORE INTO pet_wishes (guild_id, user_id, pet_id) VALUES (?, ?, ?)",
                                          (guild_id, user_id, pet_id))
            await self.conn.commit()
            return cur.rowcount == 1

    async def wish_remove(self, guild_id: int, user_id: int, pet_id: str) -> bool:
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM pet_wishes WHERE guild_id=? AND user_id=? AND pet_id=?",
                                          (guild_id, user_id, pet_id))
            await self.conn.commit()
            return cur.rowcount == 1

    async def wishes(self, guild_id: int, user_id: int) -> list[str]:
        async with self.lock:
            cur = await self.conn.execute("SELECT pet_id FROM pet_wishes WHERE guild_id=? AND user_id=? ORDER BY pet_id",
                                          (guild_id, user_id))
            return [row[0] for row in await cur.fetchall() if row[0] in config.PETS]

    async def wishers(self, guild_id: int, pet_id: str) -> list[int]:
        """Everyone in the guild who wishlisted this pet."""
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id FROM pet_wishes WHERE guild_id=? AND pet_id=?", (guild_id, pet_id))
            return [row[0] for row in await cur.fetchall()]

    async def user_favourites(self, guild_id: int, user_id: int) -> set[str]:
        async with self.lock:
            cur = await self.conn.execute("SELECT pet_id FROM pet_favourites WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            return {r[0] for r in await cur.fetchall()}

    async def favourited_by(self, guild_id: int, pet_id: str) -> list[int]:
        async with self.lock:
            cur = await self.conn.execute("SELECT user_id FROM pet_favourites WHERE guild_id=? AND pet_id=?",
                                          (guild_id, pet_id))
            return [r[0] for r in await cur.fetchall()]

    async def pet_slots(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(pets held, pet limit). Held counts every copy. The limit is PET_LIMIT plus any pet_slot items owned."""
        async with self.lock:
            cur = await self.conn.execute("SELECT COALESCE(SUM(count), 0) FROM pets WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            held = (await cur.fetchone())[0]
        bonus = sum(config.SHOP_ITEMS[i][3] for i in await self.items_owned(guild_id, user_id)
                    if i in config.SHOP_ITEMS and config.SHOP_ITEMS[i][2] == "pet_slot")
        return held, config.PET_LIMIT + bonus

    async def pet_collection(self, guild_id: int, user_id: int) -> dict[str, int]:
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT pet_id, count FROM pets WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            return {pid: n for pid, n in await cur.fetchall()}

    async def pet_levels(self, guild_id: int, user_id: int) -> dict[str, tuple[int, int, float]]:
        """pet id -> (level, xp, time of the last XP gain)."""
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT pet_id, level, xp, last_xp FROM pets WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            return {pid: (lvl, xp, last) for pid, lvl, xp, last in await cur.fetchall()}

    def pet_xp_settings(self, guild_id: int) -> dict[str, float]:
        s = dict(config.PET_XP_DEFAULTS)
        s.update(self._pet_xp.get(guild_id, {}))
        return s

    async def set_pet_xp_setting(self, guild_id: int, key: str, value: float):
        assert key in config.PET_XP_DEFAULTS
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO pet_xp_settings (guild_id, key, value) VALUES (?, ?, ?)", (guild_id, key, value))
            await self.conn.commit()
        self._pet_xp.setdefault(guild_id, {})[key] = value

    async def pet_gain_xp(self, guild_id: int, user_id: int, pet_id: str, won: bool) -> dict | None:
        """Give a pet XP for taking part in a pet duel or race (double for a win). Returns None if it gets none:
        it's still on its XP cooldown, already at its max level, or not owned."""
        s = self.pet_xp_settings(guild_id)
        max_level = config.pet_max_level(config.PETS[pet_id][2])
        now = time.time()
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT level, xp, last_xp FROM pets WHERE guild_id=? AND user_id=? AND pet_id=?",
                (guild_id, user_id, pet_id))
            row = await cur.fetchone()
            if row is None:
                return None
            level, xp, last = row
            level = min(level, max_level)
            if level >= max_level or now - last < s["cooldown"] * 60:
                return None
            gained = max(1, round(s["gain"] * (s["win_multiplier"] if won else 1)))
            xp += gained
            start = level
            while level < max_level and xp >= max(1, round(s["level_base"] * level)):
                xp -= max(1, round(s["level_base"] * level))
                level += 1
            if level >= max_level:
                xp = 0
            await self.conn.execute(
                "UPDATE pets SET level=?, xp=?, last_xp=? WHERE guild_id=? AND user_id=? AND pet_id=?",
                (level, xp, now, guild_id, user_id, pet_id))
            await self.conn.commit()
        need = max(1, round(s["level_base"] * level))
        return {"gained": gained, "level": level, "xp": xp, "need": need, "leveled": level > start,
                "max": level >= max_level}

    # ----- items (duel gear, lures) -----

    async def items_owned(self, guild_id: int, user_id: int) -> set[str]:
        async with self.lock:
            cur = await self.conn.execute("SELECT item_id FROM items WHERE guild_id=? AND user_id=?",
                                          (guild_id, user_id))
            return {row[0] for row in await cur.fetchall()}

    async def item_add(self, guild_id: int, user_id: int, item_id: str) -> bool:
        """Give someone an item. False if they already had it."""
        async with self.lock:
            cur = await self.conn.execute("INSERT OR IGNORE INTO items (guild_id, user_id, item_id) VALUES (?, ?, ?)",
                                          (guild_id, user_id, item_id))
            if cur.rowcount == 1:   # a new item starts with no wear
                await self.conn.execute("DELETE FROM item_wear WHERE guild_id=? AND user_id=? AND item_id=?",
                                        (guild_id, user_id, item_id))
            await self.conn.commit()
            return cur.rowcount == 1

    async def item_wear_uses(self, guild_id: int, user_id: int, item_id: str) -> int:
        async with self.lock:
            cur = await self.conn.execute("SELECT uses FROM item_wear WHERE guild_id=? AND user_id=? AND item_id=?",
                                          (guild_id, user_id, item_id))
            row = await cur.fetchone()
            return row[0] if row else 0

    async def item_repair_record(self, guild_id: int, user_id: int, item_id: str) -> tuple[int, int]:
        """(repairs so far, durability repaired so far) for this item."""
        async with self.lock:
            cur = await self.conn.execute("SELECT repairs, restored FROM item_repairs WHERE guild_id=? AND user_id=? AND item_id=?",
                                          (guild_id, user_id, item_id))
            row = await cur.fetchone()
            return (row[0], row[1]) if row else (0, 0)

    async def item_repair(self, guild_id: int, user_id: int, item_id: str, uses_restored: int):
        """A successful repair: back to full durability, and the repair is counted."""
        async with self.lock:
            await self.conn.execute("DELETE FROM item_wear WHERE guild_id=? AND user_id=? AND item_id=?",
                                    (guild_id, user_id, item_id))
            await self.conn.execute(
                "INSERT INTO item_repairs (guild_id, user_id, item_id, repairs, restored) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET repairs = repairs + 1, restored = restored + excluded.restored",
                (guild_id, user_id, item_id, uses_restored))
            await self.conn.commit()

    async def item_break(self, guild_id: int, user_id: int, item_id: str):
        """The item is gone: removed, with its wear and repair history."""
        async with self.lock:
            for table in ("items", "item_wear", "item_repairs"):
                await self.conn.execute(f"DELETE FROM {table} WHERE guild_id=? AND user_id=? AND item_id=?",
                                        (guild_id, user_id, item_id))
            await self.conn.commit()

    async def item_use(self, guild_id: int, user_id: int, item_id: str) -> str | None:
        """Count one use of an item. Once it has had its guaranteed uses it has a growing chance to break each time, and
        it always breaks at its last use. Returns "broke" (it is removed and has to be bought again), "worn" (it has just
        reached its guaranteed uses, so it can break from now on: tell the player once), or None."""
        if item_id not in config.DURABILITY:
            return None
        lo, hi = config.DURABILITY[item_id]
        async with self.lock:
            cur = await self.conn.execute("SELECT uses FROM item_wear WHERE guild_id=? AND user_id=? AND item_id=?",
                                          (guild_id, user_id, item_id))
            row = await cur.fetchone()
            uses = (row[0] if row else 0) + 1
            broke = uses >= lo and random.random() < (uses - lo + 1) / (hi - lo + 1)
            if broke:
                await self.conn.execute("DELETE FROM items WHERE guild_id=? AND user_id=? AND item_id=?",
                                        (guild_id, user_id, item_id))
                await self.conn.execute("DELETE FROM item_wear WHERE guild_id=? AND user_id=? AND item_id=?",
                                        (guild_id, user_id, item_id))
            else:
                await self.conn.execute("INSERT OR REPLACE INTO item_wear (guild_id, user_id, item_id, uses) VALUES (?, ?, ?, ?)",
                                        (guild_id, user_id, item_id, uses))
            await self.conn.commit()
        if broke:
            return "broke"
        if uses == lo:
            return "worn"
        # three uses from the last guaranteed use: tell the player once, so a few uses left isn't a surprise
        return "low" if uses == hi - 3 else None

    # ----- shop -----

    async def shop_items(self, guild_id: int):
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT role_id, price FROM shop WHERE guild_id=? ORDER BY price", (guild_id,)
            )
            return await cur.fetchall()

    async def shop_price(self, guild_id: int, role_id: int) -> int | None:
        async with self.lock:
            cur = await self.conn.execute(
                "SELECT price FROM shop WHERE guild_id=? AND role_id=?", (guild_id, role_id)
            )
            row = await cur.fetchone()
            return row[0] if row else None

    async def shop_set(self, guild_id: int, role_id: int, price: int):
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO shop (guild_id, role_id, price) VALUES (?, ?, ?)",
                (guild_id, role_id, price),
            )
            await self.conn.commit()

    async def shop_remove(self, guild_id: int, role_id: int) -> bool:
        async with self.lock:
            cur = await self.conn.execute(
                "DELETE FROM shop WHERE guild_id=? AND role_id=?", (guild_id, role_id)
            )
            await self.conn.commit()
            return cur.rowcount == 1
