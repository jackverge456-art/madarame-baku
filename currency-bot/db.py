import asyncio
import time

import aiosqlite

import config

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        balance    INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
        bank       INTEGER NOT NULL DEFAULT 0 CHECK (bank >= 0),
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
    CREATE TABLE IF NOT EXISTS guild_settings (
        guild_id      INTEGER PRIMARY KEY,
        currency      TEXT,
        start_balance INTEGER,
        max_cash      INTEGER,
        max_bank      INTEGER,
        audit_channel INTEGER
    )
    """,
]

COOLDOWN_COLUMNS = ("last_daily", "last_work", "last_rob")
SETTING_KEYS = ("currency", "start_balance", "max_cash", "max_bank", "audit_channel")
NO_CAP = 2**62


class Database:
    """Per-server balances (cash + bank). Every write goes through one lock so money can't be duplicated."""

    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()
        self._settings: dict[int, dict] = {}

    # ----- setup -----

    async def connect(self):
        self.conn = await aiosqlite.connect(self.path)
        await self.conn.execute("PRAGMA journal_mode=WAL")
        for statement in SCHEMA:
            await self.conn.execute(statement)
        # Upgrade databases created by earlier versions of the bot
        cur = await self.conn.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in await cur.fetchall()}
        for name in ("last_rob", "bank"):
            if name not in columns:
                kind = "REAL" if name == "last_rob" else "INTEGER"
                await self.conn.execute(f"ALTER TABLE users ADD COLUMN {name} {kind} NOT NULL DEFAULT 0")
        await self.conn.commit()

        cur = await self.conn.execute(
            "SELECT guild_id, currency, start_balance, max_cash, max_bank, audit_channel FROM guild_settings"
        )
        for guild_id, *values in await cur.fetchall():
            self._settings[guild_id] = {k: v for k, v in zip(SETTING_KEYS, values) if v is not None}
            if self._settings[guild_id].get("currency"):
                config.set_symbol(guild_id, self._settings[guild_id]["currency"])

    async def close(self):
        if self.conn:
            await self.conn.close()

    # ----- per-server settings -----

    def settings(self, guild_id: int) -> dict:
        s = {"currency": config.CURRENCY, "start_balance": config.STARTING_BALANCE,
             "max_cash": None, "max_bank": None, "audit_channel": None}
        s.update(self._settings.get(guild_id, {}))
        return s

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

    async def _adjust_locked(self, guild_id: int, user_id: int, delta: int, account: str) -> int:
        """Add/remove money, respecting the max limit and never going below 0. Returns the change applied."""
        col = "balance" if account == "cash" else "bank"
        await self._ensure(guild_id, user_id)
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
            new = max(new, 0)
        await self.conn.execute(f"UPDATE users SET {col}=? WHERE guild_id=? AND user_id=?", (new, guild_id, user_id))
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
            await self.conn.execute(
                "UPDATE users SET balance = balance + ? WHERE guild_id=? AND user_id=?",
                (amount, guild_id, receiver),
            )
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
            room = None if cap is None else max(cap - held, 0)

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
            await self.conn.commit()
            return "ok", amt

    async def claim(self, guild_id: int, user_id: int, column: str, cooldown: int, amount: int = 0) -> float:
        """Start a cooldown (optionally paying out `amount` of cash). Returns 0 on success, else seconds remaining."""
        assert column in COOLDOWN_COLUMNS
        async with self.lock:
            await self._ensure(guild_id, user_id)
            now = time.time()
            cap = self.settings(guild_id)["max_cash"]
            cur = await self.conn.execute(
                f"UPDATE users SET balance = MAX(balance, MIN(balance + ?, ?)), {column} = ? "
                f"WHERE guild_id=? AND user_id=? AND {column} <= ?",
                (amount, NO_CAP if cap is None else cap, now, guild_id, user_id, now - cooldown),
            )
            if cur.rowcount == 1:
                await self.conn.commit()
                return 0
            cur = await self.conn.execute(
                f"SELECT {column} FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            last = (await cur.fetchone())[0]
            await self.conn.commit()
            return max(cooldown - (now - last), 1)

    # ----- leaderboard / stats -----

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
                "UPDATE users SET balance=?, bank=0 WHERE guild_id=? AND user_id=?",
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
            await self.conn.commit()
            return len(user_ids)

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
