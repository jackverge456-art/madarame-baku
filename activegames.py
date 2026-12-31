"""Tracks every member's unfinished game so the idle timers and the quit/forcequit commands can end it."""
import asyncio
import contextvars
import logging

import discord

SOLO_SECONDS = 60    # a solo player has this long to make a move, then the game is aborted and the bet is lost
MULTI_SECONDS = 30   # in a multiplayer round a random move is played for whoever is too slow

MULTI = contextvars.ContextVar("multi_game", default=False)   # the lobby sets this while a multiplayer round runs
ACTIVE: dict[tuple[int, int], list] = {}                      # (guild id, user id) -> their unfinished games


def cancel_task(task: asyncio.Task | None):
    """Cancel a game's timer, unless that timer is what is running right now. A timer that cancels itself is stopped at
    its next database call or message, which used to lose the payout or refund it was about to make."""
    if task is not None and task is not asyncio.current_task():
        task.cancel()


def track(guild_id: int, user_id: int, view):
    views = ACTIVE.setdefault((guild_id, user_id), [])
    if view not in views:
        views.append(view)


def in_lobby(guild_id: int, user_id: int) -> bool:
    """True while this member is sitting in an open game lobby (waiting to start)."""
    return any(getattr(v, "is_lobby", False) for v in ACTIVE.get((guild_id, user_id), []))


def untrack(guild_id: int, user_id: int, view):
    views = ACTIVE.get((guild_id, user_id))
    if views and view in views:
        views.remove(view)
    if not views:
        ACTIVE.pop((guild_id, user_id), None)


async def quit_member(guild_id: int, user_id: int, reason: str) -> int:
    """Abort every unfinished game this member is in. Returns how many were aborted."""
    count = 0
    for view in list(ACTIVE.get((guild_id, user_id), [])):
        try:
            if await view.abort(reason, user_id):
                count += 1
        except Exception:
            logging.exception("Could not abort %s for %s", view, user_id)
    return count


async def resend_for(bot, guild_id: int, user_id: int) -> int:
    """Post each unfinished game of this member again, as a new message with the same buttons. The old message is
    removed. Returns how many were re-posted."""
    count = 0
    for view in list(ACTIVE.get((guild_id, user_id), [])):
        if hasattr(view, "resend"):         # a game that isn't one single view posts itself again
            try:
                count += bool(await view.resend())
            except discord.HTTPException:
                logging.exception("Couldn't resend a game message for %s", user_id)
            continue
        old =getattr(view, "message", None)
        if old is None or getattr(view, "done", False):
            continue
        try:
            # sending a view also makes its buttons work on the new message
            if isinstance(view, discord.ui.LayoutView):     # a lobby is all view: Discord refuses text or embeds beside it
                new = await old.channel.send(view=view)
            else:
                new = await old.channel.send(content=old.content, embeds=old.embeds, view=view)
            view.message = new
            count += 1
            try:
                await old.delete()
            except discord.HTTPException:
                pass
        except discord.HTTPException:
            logging.exception("Couldn't resend a game message for %s", user_id)
    return count


class AutoInteraction:
    """Stands in for a button press when a player runs out of time, so the game plays the move itself."""

    def __init__(self, view):
        self.view = view
        self.user = view.user
        self.message = view.message
        self.response = self
        self.rejected = False       # True if the game refused the move (e.g. can't afford a double down)

    async def edit_message(self, **kwargs):
        await self.view.message.edit(**kwargs)

    async def send_message(self, *args, **kwargs):
        self.rejected = True

    async def defer(self, **kwargs):
        pass

    def is_done(self) -> bool:
        return False
