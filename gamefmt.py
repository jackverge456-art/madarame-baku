"""One look for game and command messages: a coloured embed with the player on top, one result line,
a few small side-by-side fields and a tiny footer. Also colours plain command replies."""
import re

import discord
from discord.ext import commands

from config import fmt

LIVE = discord.Color.gold()
WIN = discord.Color.green()
LOSS = discord.Color.red()
PUSH = discord.Color.light_grey()
INFO = discord.Color.blurple()
WARN = discord.Color.orange()


def shade(net: int) -> discord.Color:
    """Green for a win, red for a loss, grey for a push."""
    return WIN if net > 0 else LOSS if net < 0 else PUSH


def verdict(guild_id: int, net: int, win: str = "You won", lose: str = "You lost", push: str = "Push, bet returned") -> str:
    """The one-line result: ✅ won / ❌ lost / 🤝 push."""
    if net > 0:
        return f"✅ {win} **{fmt(net, guild_id)}**!"
    if net < 0:
        return f"❌ {lose} **{fmt(-net, guild_id)}**."
    return f"🤝 {push}."


CUSTOM_EMOJI = re.compile(r"<a?:\w+:\d+>")


def card(user, game: str, line: str | None = None, fields=(), footer: str | None = None, color=None) -> discord.Embed:
    """fields are (name, value) or (name, value, inline). Fields sit side by side unless inline is False."""
    e = discord.Embed(description=line, color=color or LIVE)
    if user is not None:
        e.set_author(name=f"{user.display_name} • {game}", icon_url=user.display_avatar.url)
    else:
        e.set_author(name=game)
    for f in fields:
        e.add_field(name=f[0], value=f[1], inline=f[2] if len(f) > 2 else True)
    if footer and CUSTOM_EMOJI.search(footer):
        # Discord doesn't render custom emoji in footers, so show that text as a field, where it renders
        e.add_field(name="\u200b", value=footer, inline=False)
    elif footer:
        e.set_footer(text=footer)
    return e


# ---------- colour for plain replies ----------

_GREEN = ("✅", "🎉", "🏆", "💰", "💵", "🏦", "🛍", "🦹", "🕵", "🤑", "📈", "🎁", "💚", "🪙", "🔓", "▶️")
_RED = ("❌", "💸", "🚔", "🚓", "🚨", "⛔", "💥", "📉", "😵", "🚫", "🔒")
_ORANGE = ("⚠", "⏳", "😴", "🕒")
_GOLD = ("🐾", "🧭", "🎣", "🏕", "🗺", "⭐", "🌟")
_BAD_WORDS = re.compile(r"\b(can't|cannot|don't|doesn't|isn't|not enough|no longer|need|only have|failed|too broke|tired|"
                        r"come back|try again|already)\b", re.I)
_MENTION = re.compile(r"<@[!&]?\d+>")
# success wording: a reply with this is green even when it starts with a red emoji (e.g. 💸 on a good payout)
_WIN_PHRASE = re.compile(r"\b(nice work|you won|you made|you bought|you sold|you collected|repaired|cashed out|"
                         r"paid out|you got away)\b", re.I)


def tone(text: str, ephemeral: bool = False) -> discord.Color:
    t = text.lstrip()
    if not ephemeral and _WIN_PHRASE.search(t) and not _BAD_WORDS.search(t):
        return WIN
    if t.startswith(_GREEN):
        return WIN
    if t.startswith(_RED):
        return LOSS
    if t.startswith(_ORANGE):
        return WARN
    if t.startswith(_GOLD):
        return LIVE
    if ephemeral or _BAD_WORDS.search(t):
        return LOSS
    return INFO


class ColorContext(commands.Context):
    """Plain text replies go out as a coloured embed, and embeds without a colour get one."""

    async def send(self, content=None, **kwargs):
        plain = isinstance(content, str) and content.strip() and not any(
            kwargs.get(k) for k in ("embed", "embeds", "file", "files", "poll"))
        if plain and not isinstance(kwargs.get("view"), discord.ui.LayoutView):
            pings = list(dict.fromkeys(_MENTION.findall(content)))
            kwargs["embed"] = discord.Embed(description=content, color=tone(content, bool(kwargs.get("ephemeral"))))
            content = " ".join(pings) if pings and kwargs.get("allowed_mentions") is None else None
        elif kwargs.get("embed") is not None and kwargs["embed"].color is None:
            kwargs["embed"].color = INFO
        return await super().send(content, **kwargs)


# ---------- plain text replies become embeds ----------

def plain_embed(text: str, ephemeral: bool = False) -> discord.Embed:
    return discord.Embed(description=text, color=tone(text, ephemeral))


def _split_pings(content: str, kwargs: dict):
    """Returns (content to keep, embed) for a plain text message. Mentions stay as content so they still ping."""
    pings = list(dict.fromkeys(_MENTION.findall(content)))
    text = _MENTION.sub("", content).strip()
    keep = " ".join(pings) if pings and kwargs.get("allowed_mentions") is None else None
    return keep, (plain_embed(text, bool(kwargs.get("ephemeral"))) if text else None)


def _is_plain(content, kwargs) -> bool:
    return (isinstance(content, str) and content.strip() != ""
            and not any(kwargs.get(k) for k in ("embed", "embeds", "file", "files", "poll"))
            and not isinstance(kwargs.get("view"), discord.ui.LayoutView))


def install():
    """Patches discord's reply helpers so any text-only interaction reply or message edit goes out as an embed.
    Commands replies are already converted by ColorContext, this covers buttons, selects and message edits."""
    orig_send = discord.InteractionResponse.send_message
    orig_edit_resp = discord.InteractionResponse.edit_message
    orig_msg_edit = discord.Message.edit

    async def send_message(self, content=None, **kwargs):
        if _is_plain(content, kwargs):
            keep, embed = _split_pings(content, kwargs)
            kwargs["embed"] = embed
            content = keep
        return await orig_send(self, content, **kwargs)

    async def edit_message(self, content=None, **kwargs):
        if _is_plain(content, kwargs):
            keep, embed = _split_pings(content, kwargs)
            kwargs["embed"] = embed
            content = keep
        return await orig_edit_resp(self, content=content, **kwargs)

    async def message_edit(self, content=discord.utils.MISSING, **kwargs):
        if _is_plain(content, kwargs):
            keep, embed = _split_pings(content, kwargs)
            kwargs["embed"] = embed
            content = keep
        return await orig_msg_edit(self, content=content, **kwargs)

    discord.InteractionResponse.send_message = send_message
    discord.InteractionResponse.edit_message = edit_message
    discord.Message.edit = message_edit
