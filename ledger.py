"""A ledger of every cash and bank change, for the chart command. Each change is tagged with the command that caused it.
Button and menu actions inherit the command that created their message, so a game's bet and its payout share a tag.
Only changes from this build onwards are recorded."""
import asyncio
import contextvars
import logging

import discord

SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("ledger_source", default="")
ROUND: contextvars.ContextVar[str | None] = contextvars.ContextVar("ledger_round", default=None)
_db = None

# Game rounds for the bet history. A round starts when a game command runs, and its buttons join it. It's written
# to the history once the command and every view it made have finished. Only cash moves are counted.
_rounds: dict[str, dict] = {}
_game_names: set[str] | None = None
MAX_OPEN_ROUNDS = 5000
GAME_SECTIONS = ("Casino", "Cards", "Dice", "Risk", "Against others")


def setup(db):
    global _db
    _db = db


def _games() -> set[str]:
    global _game_names
    if _game_names is None:
        from game_info import CATEGORIES
        # only games, gambles and pvp matches go in the history; income, shop, bank and pets don't
        _game_names = {name for section in GAME_SECTIONS for name in CATEGORIES[section]}
    return _game_names


def round_begin(round_id: str, guild_id: int, command: str):
    if command not in _games():
        return
    if len(_rounds) >= MAX_OPEN_ROUNDS:
        _rounds.pop(next(iter(_rounds)))          # never let a stuck round grow memory forever
    _rounds[round_id] = {"guild": guild_id, "game": command, "open": 0, "ended": False, "users": {}}


def round_view_open(round_id: str):
    r = _rounds.get(round_id)
    if r is not None:
        r["open"] += 1


def round_view_close(round_id: str):
    r = _rounds.get(round_id)
    if r is not None:
        r["open"] -= 1
        _maybe_finish(round_id)


def round_end(round_id: str):
    r = _rounds.get(round_id)
    if r is not None:
        r["ended"] = True
        _maybe_finish(round_id)


def _maybe_finish(round_id: str):
    r = _rounds.get(round_id)
    if r is None or not r["ended"] or r["open"] > 0:
        return
    _rounds.pop(round_id, None)
    if _db is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for user_id, totals in r["users"].items():
        if totals["bet"] > 0:
            loop.create_task(_save_history(r["guild"], user_id, r["game"], totals["bet"], totals["net"]))


async def _save_history(guild_id: int, user_id: int, game: str, bet: int, net: int):
    try:
        await _db.game_history_add(guild_id, user_id, game, bet, net)
    except Exception:
        logging.exception("Couldn't save a game history entry")


def _tally(user_id: int, delta: int):
    round_id = ROUND.get()
    r = _rounds.get(round_id) if round_id else None
    if r is None:
        return
    totals = r["users"].setdefault(user_id, {"bet": 0, "net": 0})
    if delta < 0:
        totals["bet"] += -delta
    totals["net"] += delta


def note(guild_id: int, user_id: int, delta: int, account: str):
    """Called from activity.record for every balance change. Writes in the background."""
    if delta and account == "cash":
        _tally(user_id, delta)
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
        self._round = ROUND.get()
        self._round_open = False
        if self._round is not None and self._round in _rounds:
            round_view_open(self._round)
            self._round_open = True

    view.__init__ = init

    orig_stop = view.stop

    def stop(self):
        orig_stop(self)
        if getattr(self, "_round_open", False):
            self._round_open = False
            round_view_close(self._round)

    view.stop = stop

    orig_dispatch = view._dispatch_item

    def dispatch(self, item, interaction):
        token = SOURCE.set(getattr(self, "_ledger_source", "menu"))
        round_token = ROUND.set(getattr(self, "_round", None))
        try:
            return orig_dispatch(self, item, interaction)   # the task it starts copies this context
        finally:
            SOURCE.reset(token)
            ROUND.reset(round_token)

    view._dispatch_item = dispatch
