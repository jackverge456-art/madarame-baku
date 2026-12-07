import datetime
import glob
import json
import logging
import os

import discord
from discord.ext import commands, tasks

from cogs.admin import ConfirmView

SAVE_EVERY_HOURS = 1


class Autosave(commands.Cog):
    """Every hour, saves the settings admins set with commands (prefix, currency, cooldowns, limits, aliases, shop
    prices, log channels, permits and so on) to one file per server. Admins can look at it and restore from it."""

    def __init__(self, bot):
        self.bot = bot
        # Next to the database by default; set AUTOSAVE_DIR to keep the saves somewhere an update won't touch
        self.folder = os.getenv("AUTOSAVE_DIR") or os.path.join(os.path.dirname(self.bot.db.path), "autosaves")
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
        try:
            with open(self.path_for(guild_id), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def write_file(self, guild_id: int, tables: dict, now: datetime.datetime):
        os.makedirs(self.folder, exist_ok=True)
        path = self.path_for(guild_id)
        data = {"version": 1, "guild_id": guild_id, "saved_at": now.isoformat(), "tables": tables}
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            os.replace(path, path + ".bak")   # keep the save before this one too
        os.replace(temp, path)

    async def restore_missing(self) -> int:
        """Restore every server that has a save file but no settings at all in the database (a new or replaced
        database after an update). Servers that already have settings are left alone."""
        in_db = await self.bot.db.settings_snapshot()
        restored = 0
        for path in glob.glob(os.path.join(self.folder, "*.json")):
            try:
                guild_id = int(os.path.basename(path)[:-5])
            except ValueError:
                continue
            if guild_id in in_db:
                continue
            saved = self.read_file(guild_id)
            if not saved or saved.get("version", 1) > 1:
                logging.warning("Autosave: skipping %s (unreadable or from a newer version)", path)
                continue
            try:
                await self.bot.db.settings_restore(guild_id, saved["tables"])
                restored += 1
            except Exception:
                logging.exception("Autosave couldn't restore guild %s", guild_id)
        return restored

    async def save_all(self, force: bool = False) -> int:
        """Save every server's settings. A server whose settings haven't changed since its last save is skipped
        unless force is set. Returns how many servers were written."""
        now = datetime.datetime.now(datetime.timezone.utc)
        snapshot = await self.bot.db.settings_snapshot()
        saved = 0
        for guild_id, tables in snapshot.items():
            old = self.read_file(guild_id)
            if not force and old and old.get("tables") == json.loads(json.dumps(tables)):
                continue
            try:
                self.write_file(guild_id, tables, now)
                saved += 1
            except OSError:
                logging.exception("Autosave couldn't write settings for guild %s", guild_id)
        # A server whose settings were all removed shouldn't have them come back from an old save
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
            text = "Nothing has been saved for this server yet. Use `autosave now` to save its settings right away."
        else:
            when = datetime.datetime.fromisoformat(saved["saved_at"])
            rows = sum(len(r) for r in saved["tables"].values())
            text = (f"This server's settings are saved automatically every {SAVE_EVERY_HOURS} hour. "
                    f"Last save: {discord.utils.format_dt(when, 'R')} ({rows} settings). "
                    f"`autosave now` saves immediately, `autosave restore` puts the saved settings back.")
        await ctx.send(text, ephemeral=False)

    @autosave.command(name="now", description="Admin: save this server's settings right now")
    @commands.guild_only()
    async def autosave_now(self, ctx: commands.Context):
        snapshot = await self.bot.db.settings_snapshot()
        tables = snapshot.get(ctx.guild.id)
        if not tables:
            return await ctx.send("This server has no custom settings to save yet.", ephemeral=False)
        try:
            self.write_file(ctx.guild.id, tables, datetime.datetime.now(datetime.timezone.utc))
        except OSError:
            logging.exception("Manual autosave failed for guild %s", ctx.guild.id)
            return await ctx.send("Couldn't write the save file. Check the bot's console.", ephemeral=False)
        rows = sum(len(r) for r in tables.values())
        await ctx.send(f"Saved {rows} settings for this server.", ephemeral=False)

    @autosave.command(name="restore", description="Admin: put this server's settings back to the last save")
    @commands.guild_only()
    async def autosave_restore(self, ctx: commands.Context):
        saved = self.read_file(ctx.guild.id)
        if saved is None:
            return await ctx.send("There's no save for this server to restore.", ephemeral=False)
        when = datetime.datetime.fromisoformat(saved["saved_at"])
        view = ConfirmView(ctx.author)
        msg = await ctx.send(
            f"Restore this server's settings to the save from {discord.utils.format_dt(when, 'f')}? "
            f"Settings changed since then are lost. Balances, pets and items aren't touched.",
            view=view, ephemeral=False)
        await view.wait()
        if not view.confirmed:
            return await msg.edit(content="Restore cancelled.", view=None)
        try:
            rows = await self.bot.db.settings_restore(ctx.guild.id, saved["tables"])
        except Exception:
            logging.exception("Restore failed for guild %s", ctx.guild.id)
            return await msg.edit(content="The restore failed and nothing was changed.", view=None)
        await msg.edit(content=f"Restored {rows} settings from the save.", view=None)


async def setup(bot):
    await bot.add_cog(Autosave(bot))
