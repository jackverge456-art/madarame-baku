"""Activity logs. Each server can designate three logging channels (set with ,log transactions / staff / other):

- transactions: every money change, grouped per command (e.g. a blackjack win, a work payout, a rob)
- staff: every staff (restricted) command that is run
- other: everything else worth knowing, such as pet XP, pet finds, taming and broken gear

Money changes are reported from the database layer. Anything that happens inside a command is collected while the
command runs and posted once when it finishes, so one blackjack hand is one line rather than many."""
import asyncio
import logging
from contextvars import ContextVar

import discord

import ledger


KINDS = ("transactions", "staff", "other", "invites")
COLOURS = {"transactions": discord.Color.green(), "staff": discord.Color.orange(), "other": discord.Color.blurple(),
           "invites": discord.Color.teal()}
TITLES = {"transactions": "💱 Transactions", "staff": "🛠️ Staff command", "other": "🎲 Activity",
          "invites": "🔗 Invite joined"}

_bot = None
_current: ContextVar = ContextVar("activity_current", default=None)


class _Run:
    """What one command did, collected until the command finishes."""

    def __init__(self, guild_id: int, command: str):
        self.guild_id = guild_id
        self.command = command
        self.balances: dict[int, dict[str, int]] = {}   # user id -> account -> total change
        self.other: list[str] = []
        self.done = False


def setup(bot):
    global _bot
    _bot = bot


def begin(ctx):
    """Start collecting for a command. Called before the command runs (in the same task as the command)."""
    if _bot is None or ctx.guild is None or ctx.command is None:
        return
    _current.set(_Run(ctx.guild.id, ctx.command.qualified_name))


async def end(ctx):
    """Post what the command did. Called after the command, whatever happened."""
    run = _current.get()
    _current.set(None)
    if run is None:
        return
    run.done = True
    lines = []
    for uid, accounts in run.balances.items():
        parts = [f"{acct} {delta:+,}" for acct, delta in accounts.items() if delta and acct != "cash"]
        if parts:
            lines.append(f"<@{uid}> " + ", ".join(parts))
    if lines:
        await _post(run.guild_id, "transactions", f"`{run.command}`\n" + "\n".join(lines))
    if run.other:
        await _post(run.guild_id, "other", "\n".join(run.other))


def _active(guild_id: int) -> _Run | None:
    run = _current.get()
    return run if run is not None and run.guild_id == guild_id and not run.done else None


def record(guild_id: int, user_id: int, delta: int, account: str):
    """A balance changed by delta (cash, bank or debt). Called from the database layer."""
    ledger.note(guild_id, user_id, delta, account)
    if _bot is None or not delta:
        return
    run = _active(guild_id)
    if run is not None:
        accounts = run.balances.setdefault(user_id, {})
        accounts[account] = accounts.get(account, 0) + delta
        return
    if account == "cash":
        return                       # cash moves are not logged
    _send_soon(guild_id, "transactions", f"<@{user_id}> {account} {delta:+,}")


def other(guild_id: int, text: str):
    """Something worth logging that isn't money or staff: pet XP, pet finds, taming, broken gear."""
    if _bot is None:
        return
    run = _active(guild_id)
    if run is not None:
        run.other.append(text)
    else:
        _send_soon(guild_id, "other", text)


def invite(guild_id: int, text: str):
    """A member joined through an invite link: who joined, who invited them, and any reward paid."""
    _send_soon(guild_id, "invites", text)


def staff(guild_id: int, text: str):
    _send_soon(guild_id, "staff", text)


def staff_text(ctx) -> str:
    """'@user ran `,ban @x`' for typed commands, '/name option=value' for slash commands."""
    if ctx.interaction is None and ctx.message is not None:
        what = ctx.message.content
    else:
        args = " ".join(f"{k}={getattr(v, 'mention', v)}" for k, v in ctx.kwargs.items())
        what = f"/{ctx.command.qualified_name} {args}".rstrip()
    return f"{ctx.author.mention} ran `{what}` in <#{ctx.channel.id}>"


def _send_soon(guild_id: int, kind: str, text: str):
    try:
        asyncio.get_running_loop().create_task(_post(guild_id, kind, text))
    except RuntimeError:
        pass   # no running loop (only happens outside the bot)


async def _post(guild_id: int, kind: str, text: str):
    if _bot is None:
        return
    channel_id = _bot.db.log_channel(guild_id, kind)
    if not channel_id:
        return
    channel = _bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await _bot.fetch_channel(channel_id)
        except discord.HTTPException:
            return
    embed = discord.Embed(description=text[:4000], colour=COLOURS[kind], timestamp=discord.utils.utcnow())
    embed.set_author(name=TITLES[kind])
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logging.warning("Couldn't write to the %s log channel in guild %s", kind, guild_id)
