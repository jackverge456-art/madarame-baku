import asyncio
import datetime
import io
import glob
import json
import logging
import os

import discord
from discord.ext import commands, tasks

from cogs.admin import ConfirmView
from db import DATA_TABLES, SNAPSHOT_TABLES, data_dir

SAVE_EVERY_HOURS = 1
SAVE_VERSION = 2   # 1 = settings only (still readable), 2 = settings plus all player data
# Saves are encrypted when BACKUP_KEY is set (a Fernet key: python -c "from cryptography.fernet import Fernet;
# print(Fernet.generate_key().decode())"). Keep that key safe: without it the saves can't be read.
ENCRYPTED_MARK = b"ENC1:"


def _cipher():
    key = (os.getenv("BACKUP_KEY") or "").strip()
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise RuntimeError("BACKUP_KEY is set but the cryptography package isn't installed") from exc
    return Fernet(key.encode())


def main_guild_id() -> int | None:
    """The server set in GUILD_ID (your main server). Its save is written every hour even if nothing changed."""
    value = (os.getenv("GUILD_ID") or "").strip()
    return int(value) if value.isdigit() else None


def count_rows(tables: dict, names: tuple) -> int:
    return sum(len(tables.get(name, [])) for name in names)


class Autosave(commands.Cog):
    """Every hour, saves everything about each server to one file: the settings admins set with commands (prefix,
    currency, cooldowns, limits, aliases, shop prices, log channels, permits and so on) and all player data (cash,
    bank, debt, pets and their levels, items, favourites, role income claims, reminders, merchant stock).
    Admins can look at it and restore from it."""

    def __init__(self, bot):
        self.bot = bot
        # Next to the database by default; set AUTOSAVE_DIR to keep the saves somewhere an update won't touch
        if os.getenv("AUTOSAVE_DIR"):
            self.folder = os.getenv("AUTOSAVE_DIR")
        elif data_dir():
            self.folder = os.path.join(data_dir(), "autosaves")
        else:
            self.folder = os.path.join(os.path.dirname(self.bot.db.path), "autosaves")
        self.last_run: datetime.datetime | None = None
        self.last_count = 0
        self.autosave_loop.change_interval(hours=SAVE_EVERY_HOURS)

    async def cog_load(self):
        # Runs on every start, which is what happens after a code update. Settings come back before the first save,
        # so an empty database can never overwrite good saves.
        try:
            restored = await self.restore_missing()
            if restored:
                logging.info("Autosave: restored settings for %d server(s) missing from the database", restored)
            main = main_guild_id()
            if main is not None:
                if self.read_file(main) is None:
                    logging.warning("Autosave: no save file for GUILD_ID %s yet (%s)", main, self.path_for(main))
                else:
                    logging.info("Autosave: GUILD_ID %s is saved hourly to %s", main, self.path_for(main))
            await self.save_all(force=True)
        except Exception:
            logging.exception("Autosave couldn't check saved settings at startup")
        self.autosave_loop.start()

    def cog_unload(self):
        self.autosave_loop.cancel()

    # ----- saving -----

    def path_for(self, guild_id: int) -> str:
        return os.path.join(self.folder, f"{guild_id}.json")

    def read_file(self, guild_id: int) -> dict | None:
        """The newest readable save for a server. Falls back to the previous save (.bak) if the newest is damaged."""
        for path in (self.path_for(guild_id), self.path_for(guild_id) + ".bak"):
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                if raw.startswith(ENCRYPTED_MARK):
                    cipher = _cipher()
                    if cipher is None:
                        logging.error("Autosave: %s is encrypted but BACKUP_KEY isn't set", path)
                        continue
                    raw = cipher.decrypt(raw[len(ENCRYPTED_MARK):])
                return json.loads(raw.decode("utf-8"))
            except FileNotFoundError:
                continue
            except Exception:
                logging.exception("Autosave couldn't read %s", path)
        return None

    def write_file(self, guild_id: int, tables: dict, now: datetime.datetime):
        os.makedirs(self.folder, exist_ok=True)
        path = self.path_for(guild_id)
        data = {"version": SAVE_VERSION, "guild_id": guild_id, "saved_at": now.isoformat(), "tables": tables}
        cipher = _cipher()
        body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")   # compact: player data can be large
        if cipher is not None:
            body = ENCRYPTED_MARK + cipher.encrypt(body)
        temp = path + ".tmp"
        try:
            with open(temp, "wb") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            if os.path.exists(temp):
                os.remove(temp)     # never leave a half-written file behind
            raise
        if os.path.exists(path):
            # keep the save before this one too, encrypted the same way (so an older plain copy doesn't linger)
            with open(path, "rb") as f:
                previous = f.read()
            if cipher is not None and not previous.startswith(ENCRYPTED_MARK):
                previous = ENCRYPTED_MARK + cipher.encrypt(previous)
            with open(path + ".bak", "wb") as f:
                f.write(previous)
        os.replace(temp, path)

    async def restore_missing(self) -> int:
        """Bring back whatever a server is missing in the database (a new or replaced database after an update):
        its settings if it has none at all, and its player data (cash, pets, items...) if it has none at all.
        Anything the database already has is left alone. Returns how many servers got something back."""
        in_db = await self.bot.db.settings_snapshot()
        restored = 0
        for path in glob.glob(os.path.join(self.folder, "*.json")):
            try:
                guild_id = int(os.path.basename(path)[:-5])
            except ValueError:
                continue
            saved = self.read_file(guild_id)
            if not saved or saved.get("version", 1) > SAVE_VERSION:
                logging.warning("Autosave: skipping %s (unreadable or from a newer version)", path)
                continue
            current = in_db.get(guild_id, {})
            saved_tables = saved["tables"]
            want_settings = count_rows(current, SNAPSHOT_TABLES) == 0 and count_rows(saved_tables, SNAPSHOT_TABLES) > 0
            # Version 1 saves have no player data, so there is nothing to put back from them
            want_data = (saved.get("version", 1) >= 2 and count_rows(current, DATA_TABLES) == 0
                         and count_rows(saved_tables, DATA_TABLES) > 0)
            if not (want_settings or want_data):
                continue
            try:
                await self.bot.db.settings_restore(guild_id, saved_tables, settings=want_settings, data=want_data)
                restored += 1
                logging.info("Autosave: restored %s for guild %s",
                             " and ".join(n for n, w in (("settings", want_settings), ("player data", want_data)) if w),
                             guild_id)
            except Exception:
                logging.exception("Autosave couldn't restore guild %s", guild_id)
        return restored

    async def save_all(self, force: bool = False) -> int:
        """Save every server's settings and player data. A server that hasn't changed since its last save is
        skipped unless force is set. Returns how many servers were written."""
        now = datetime.datetime.now(datetime.timezone.utc)
        snapshot = await self.bot.db.settings_snapshot()
        saved = 0
        for guild_id, tables in snapshot.items():
            old = self.read_file(guild_id)
            if not force and guild_id != main_guild_id() and old and old.get("tables") == json.loads(json.dumps(tables)):
                continue   # unchanged servers are skipped; the GUILD_ID server is always written
            try:
                await asyncio.to_thread(self.write_file, guild_id, tables, now)   # big servers: don't block the bot
                saved += 1
            except Exception:   # one bad server must not stop every other server from being saved
                logging.exception("Autosave couldn't write settings for guild %s", guild_id)
        # A server that has nothing left shouldn't have it come back from an old save. An entirely empty database
        # is more likely a mistake than a real wipe, so then every save is left exactly as it is.
        if snapshot:
            for path in glob.glob(os.path.join(self.folder, "*.json")):
                name = os.path.basename(path)[:-5]
                if name.isdigit() and int(name) not in snapshot:
                    os.replace(path, path + ".bak")
        self.last_run, self.last_count = now, saved
        logging.info("Autosave: %d of %d server(s) written to %s", saved, len(snapshot), self.folder)
        return saved

    @tasks.loop(hours=SAVE_EVERY_HOURS)
    async def autosave_loop(self):
        try:
            await self.save_all()
        except Exception:
            logging.exception("Autosave failed; it will try again next hour")

    @autosave_loop.before_loop
    async def before_autosave(self):
        await self.bot.wait_until_ready()

    # ----- commands (admins only: see RESTRICTED_COMMANDS in config.py) -----

    @commands.hybrid_group(name="autosave", description="Admin: settings are saved automatically every hour",
                           fallback="status")
    @commands.guild_only()
    async def autosave(self, ctx: commands.Context):
        saved = self.read_file(ctx.guild.id)
        if saved is None:
            text = (f"Nothing has been saved for this server yet. Use `autosave now` to save everything right away. "
                    f"Saves are kept in `{self.folder}`.")
        else:
            when = datetime.datetime.fromisoformat(saved["saved_at"])
            tables = saved["tables"]
            text = (f"Everything on this server (settings, cash, pets, items) is saved automatically every "
                    f"{SAVE_EVERY_HOURS} hour. Last save: {discord.utils.format_dt(when, 'R')} "
                    f"({count_rows(tables, SNAPSHOT_TABLES)} settings, {len(tables.get('users', []))} players, "
                    f"{count_rows(tables, ('pets',))} pet entries). "
                    f"`autosave now` saves immediately, `autosave restore` puts the saved data back.")
        await ctx.send(text, ephemeral=False)

    @autosave.command(name="now", description="Admin: save this server's settings and player data right now")
    @commands.guild_only()
    async def autosave_now(self, ctx: commands.Context):
        snapshot = await self.bot.db.settings_snapshot()
        tables = snapshot.get(ctx.guild.id)
        if not tables:
            return await ctx.send("This server has nothing to save yet.", ephemeral=False)
        try:
            await asyncio.to_thread(self.write_file, ctx.guild.id, tables, datetime.datetime.now(datetime.timezone.utc))
        except OSError:
            logging.exception("Manual autosave failed for guild %s", ctx.guild.id)
            return await ctx.send("Couldn't write the save file. Check the bot's console.", ephemeral=False)
        await ctx.send(f"Saved {count_rows(tables, SNAPSHOT_TABLES)} settings and the data of "
                       f"{len(tables.get('users', []))} players (cash, pets, items) for this server. "
                       f"File: `{self.path_for(ctx.guild.id)}`", ephemeral=False)

    @autosave.command(name="restore", description="Admin: put this server's settings and player data back to the last save")
    @commands.guild_only()
    async def autosave_restore(self, ctx: commands.Context):
        saved = self.read_file(ctx.guild.id)
        if saved is None:
            return await ctx.send(f"There's no save for this server to restore. The bot looked in `{self.folder}`.",
                                  ephemeral=False)
        when = datetime.datetime.fromisoformat(saved["saved_at"])
        has_data = saved.get("version", 1) >= 2
        view = ConfirmView(ctx.author)
        if has_data:
            warning = ("Settings, cash, bank, pets, items and everything else players earned since then are lost "
                       "and put back as they were at that time.")
        else:
            warning = "This is an older save with settings only, so balances, pets and items aren't touched."
        msg = await ctx.send(
            f"Restore this server to the save from {discord.utils.format_dt(when, 'f')}? {warning}",
            view=view, ephemeral=False)
        await view.wait()
        if not view.confirmed:
            return await msg.edit(content="Restore cancelled.", view=None)
        try:
            rows = await self.bot.db.settings_restore(ctx.guild.id, saved["tables"], settings=True, data=has_data)
        except Exception:
            logging.exception("Restore failed for guild %s", ctx.guild.id)
            return await msg.edit(content="The restore failed and nothing was changed.", view=None)
        await msg.edit(content=f"Restored {rows} rows from the save.", view=None)

    @autosave.command(name="export", description="Admin: download a copy of this server's settings and player data")
    @commands.guild_only()
    async def autosave_export(self, ctx: commands.Context):
        snapshot = await self.bot.db.settings_snapshot()
        tables = snapshot.get(ctx.guild.id)
        if not tables:
            return await ctx.send("This server has nothing to export yet.", ephemeral=False)
        now = datetime.datetime.now(datetime.timezone.utc)
        data = {"version": SAVE_VERSION, "guild_id": ctx.guild.id, "saved_at": now.isoformat(), "tables": tables}
        body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(body) > 24 * 1024 * 1024:
            return await ctx.send("This server's data is too big to send through Discord. Ask the bot's host for a copy "
                                  "of the autosaves folder instead.", ephemeral=False)
        file = discord.File(io.BytesIO(body), filename=f"{ctx.guild.id}-{now:%Y%m%d-%H%M}.json")
        await ctx.send("Here is a copy of this server's settings, cash, bank, pets and items. Keep this file safe. "
                       f"To restore it later, send `{self.bot.db.prefix(ctx.guild.id)}autosave import` with this file attached.",
                       file=file, ephemeral=False)

    @autosave.command(name="import", description="Admin: restore this server from a file made by autosave export")
    @commands.guild_only()
    async def autosave_import(self, ctx: commands.Context):
        # Attachments only come through typed messages, so attach the file to a message that says autosave import
        attachments = ctx.message.attachments if ctx.message is not None else []
        if not attachments or not attachments[0].filename.endswith(".json"):
            return await ctx.send("Attach the `.json` file from `autosave export` to your message, then send "
                                  f"`{self.bot.db.prefix(ctx.guild.id)}autosave import`.", ephemeral=False)
        attachment = attachments[0]
        if attachment.size > 25 * 1024 * 1024:
            return await ctx.send("That file is too big to be a save.", ephemeral=False)
        try:
            saved = json.loads((await attachment.read()).decode("utf-8"))
            tables, saved_at = saved["tables"], saved["saved_at"]
            when = datetime.datetime.fromisoformat(saved_at)
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return await ctx.send("That file isn't a valid save from `autosave export`.", ephemeral=False)
        if saved.get("version", 1) > SAVE_VERSION:
            return await ctx.send("That save was made by a newer version of the bot and can't be read here.",
                                  ephemeral=False)
        if saved.get("guild_id") != ctx.guild.id:
            return await ctx.send(f"That save is from another server (id {saved.get('guild_id')}). Run the import on "
                                  "that server instead.", ephemeral=False)
        has_data = saved.get("version", 1) >= 2
        view = ConfirmView(ctx.author)
        msg = await ctx.send(
            f"Restore this server to the copy from {discord.utils.format_dt(when, 'f')}? Everything on this server "
            "since then (balances, pets, items, settings) is replaced by the copy.", view=view, ephemeral=False)
        await view.wait()
        if not view.confirmed:
            return await msg.edit(content="Import cancelled.", view=None)
        try:
            rows = await self.bot.db.settings_restore(ctx.guild.id, tables, settings=True, data=has_data)
        except Exception:
            logging.exception("Import failed for guild %s", ctx.guild.id)
            return await msg.edit(content="The import failed and nothing was changed.", view=None)
        await msg.edit(content=f"Restored {rows} rows from the copy.", view=None)


async def setup(bot):
    await bot.add_cog(Autosave(bot))
