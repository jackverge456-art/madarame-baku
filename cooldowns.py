"""Per-server command cooldowns. Every command has one; admins change them with /cooldown set."""
import math
import re
import time

from discord.ext import commands

import config

MAX_COOLDOWN = 30 * 24 * 60 * 60   # 30 days
_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_duration(text: str) -> int | None:
    """'30', '30s', '5m', '1h30m', '2d' -> seconds. '0'/'off'/'none' -> 0. Anything else -> None."""
    t = text.strip().lower().replace(" ", "")
    if t in ("off", "none", "no", "disable", "disabled"):
        return 0
    if t.isdecimal():       # not isdigit: that also accepts characters like ², which int() refuses
        return int(t)
    if not re.fullmatch(r"(?:\d+[dhms])+", t):
        return None
    return sum(int(n) * _UNITS[u] for n, u in re.findall(r"(\d+)([dhms])", t))


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds <= 0:
        return "none"
    parts = []
    for unit, size in _UNITS.items():
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n}{unit}")
    return " ".join(parts)


def trackable(cmd: commands.Command) -> bool:
    """Real commands only: leaves and groups that work on their own. The cooldown command itself is exempt
    so an admin can never lock themselves out of changing it."""
    if cmd.qualified_name == "cooldown" or cmd.qualified_name.startswith("cooldown "):
        return False
    return not isinstance(cmd, commands.Group) or bool(getattr(cmd, "fallback", None))


class Cooldowns:
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last: dict[tuple[int, int, str], float] = {}   # (guild, user, command) -> when it was last used

    # ----- lookup -----

    def default(self, cmd: commands.Command) -> int:
        name = cmd.qualified_name
        if name in config.NO_COOLDOWN:
            return 0
        if name in config.COMMAND_COOLDOWNS:
            return config.COMMAND_COOLDOWNS[name]
        if getattr(getattr(cmd, "callback", None), "is_game", False):
            return config.GAME_COOLDOWN
        return config.DEFAULT_COOLDOWN

    def seconds(self, guild_id: int, cmd: commands.Command | str) -> int:
        """The cooldown in effect for a command in this server (an admin's setting, else the default)."""
        if isinstance(cmd, str):
            cmd = self.bot.get_command(cmd)
        custom = self.bot.db.cooldown_overrides(guild_id).get(cmd.qualified_name)
        return self.default(cmd) if custom is None else custom

    # ----- enforcement -----

    @staticmethod
    def _runs_subcommand(ctx: commands.Context) -> bool:
        """Typed groups run their own hook before the subcommand's. Skip it so ',shop add' only counts as 'shop add'."""
        cmd = ctx.command
        if not isinstance(cmd, commands.Group) or ctx.interaction is not None:
            return False
        words = ctx.message.content[len(ctx.prefix or ""):].split()
        i = len(ctx.invoked_parents) + 1
        return i < len(words) and (cmd.get_command(words[i]) or cmd.get_command(words[i].lower())) is not None

    async def before_invoke(self, ctx: commands.Context):
        """Bot-wide hook: runs before every command (slash and prefix) and raises CommandOnCooldown if it's too soon."""
        cmd = ctx.command
        if ctx.guild is None or cmd is None or not trackable(cmd):
            return
        name = cmd.qualified_name
        if name in config.COMMAND_COOLDOWNS:
            return   # these keep their cooldown in the database; the command itself checks it
        if getattr(ctx, "_cooldown_checked", None) == name or self._runs_subcommand(ctx):
            return
        wait = self.take(ctx.guild.id, ctx.author.id, cmd)
        if wait:
            raise commands.CommandOnCooldown(commands.Cooldown(1, self.seconds(ctx.guild.id, cmd)), wait,
                                             commands.BucketType.member)
        ctx._cooldown_checked = name

    def take(self, guild_id: int, user_id: int, cmd: commands.Command) -> float:
        """Use the cooldown. Returns 0 if it was free, else the seconds left (and nothing is used)."""
        secs = self.seconds(guild_id, cmd)
        if secs <= 0:
            return 0.0
        key, now = (guild_id, user_id, cmd.qualified_name), time.monotonic()
        last = self._last.get(key)
        if last is not None and now - last < secs:
            return secs - (now - last)
        self._last[key] = now
        if len(self._last) > 5000:
            self._prune(now)
        return 0.0

    def give_back(self, guild_id: int, user_id: int, cmd: commands.Command):
        self._last.pop((guild_id, user_id, cmd.qualified_name), None)

    text = staticmethod(lambda seconds: retry_text(seconds))

    def reset(self, ctx: commands.Context):
        """Give the cooldown back (rejected bet, typo...). Safe to call on any command."""
        ctx.refused = True      # nothing was done, so it doesn't count towards a daily bounty (cogs/bounties.py)
        if ctx.guild and ctx.command:
            self._last.pop((ctx.guild.id, ctx.author.id, ctx.command.qualified_name), None)

    def _prune(self, now: float):
        for (guild_id, user_id, name), last in list(self._last.items()):
            cmd = self.bot.get_command(name)
            if cmd is None or now - last >= self.seconds(guild_id, cmd):
                del self._last[(guild_id, user_id, name)]


def retry_text(retry_after: float) -> str:
    return fmt_duration(math.ceil(retry_after))
