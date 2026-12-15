"""A ledger of every cash and bank change, for the chart command. Each change is tagged with the command that caused it.
Button and menu actions inherit the command that created their message, so a game's bet and its payout share a tag.
Only changes from this build onwards are recorded."""
import asyncio
import contextvars
import logging

import discord

SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("ledger_source", default="")
_db = None


def setup(db):
    global _db
    _db = db


def note(guild_id: int, user_id: int, delta: int, account: str):
    """Called from activity.record for every balance change. Writes in the background."""
    if _db is None or not delta or account not in ("cash", "bank"):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_write(guild_id, user_id, SOURCE.get() or "other", account, delta))


async def _write(guild_id: int, user_id: int, source: str, account: str, delta: int):
    try:
        await _db.ledger_add(guild_id, user_id, source, account, delta)
    except Exception:
        logging.exception("Couldn't record a ledger entry")


def install():
    """Tag views with the command that made them, and keep that tag when their buttons are pressed."""
    view = discord.ui.View
    orig_init = view.__init__

    def init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self._ledger_source = SOURCE.get() or type(self).__name__.removesuffix("View") or "menu"

    view.__init__ = init

    orig_dispatch = view._dispatch_item

    def dispatch(self, item, interaction):
        token = SOURCE.set(getattr(self, "_ledger_source", "menu"))
        try:
            return orig_dispatch(self, item, interaction)   # the task it starts copies this context
        finally:
            SOURCE.reset(token)

    view._dispatch_item = dispatch
