"""Tracks every member's unfinished game so the idle timers and the quit/forcequit commands can end it."""
import contextvars
import logging

SOLO_SECONDS = 60    # a solo player has this long to make a move, then the game is aborted and the bet is lost
MULTI_SECONDS = 30   # in a multiplayer round a random move is played for whoever is too slow

MULTI = contextvars.ContextVar("multi_game", default=False)   # the lobby sets this while a multiplayer round runs
ACTIVE: dict[tuple[int, int], list] = {}                      # (guild id, user id) -> their unfinished games


def track(guild_id: int, user_id: int, view):
    views = ACTIVE.setdefault((guild_id, user_id), [])
    if view not in views:
        views.append(view)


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
