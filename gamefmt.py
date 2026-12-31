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


_CUSTOM_EMOJI = re.compile(r"<(a?):(\w{2,32}):(\d{15,25})>")
# The older symbols that are emoji (most symbols, such as → ✓ ■, are not), then the pictograph blocks
_EMOJI_CHAR = ("[\u00a9\u00ae\u203c\u2049\u2122\u2139\u2194-\u2199\u21a9\u21aa\u231a\u231b\u2328\u23cf\u23e9-\u23f3"
               "\u23f8-\u23fa\u24c2\u25aa\u25ab\u25b6\u25c0\u25fb-\u25fe\u2600-\u2604\u260e\u2611\u2614\u2615\u2618\u261d"
               "\u2620\u2622\u2623\u2626\u262a\u262e\u262f\u2638-\u263a\u2640\u2642\u2648-\u2653\u265f\u2660\u2663\u2665"
               "\u2666\u2668\u267b\u267e\u267f\u2692-\u2697\u2699\u269b\u269c\u26a0\u26a1\u26a7\u26aa\u26ab\u26b0\u26b1"
               "\u26bd\u26be\u26c4\u26c5\u26c8\u26ce\u26cf\u26d1\u26d3\u26d4\u26e9\u26ea\u26f0-\u26f5\u26f7-\u26fa\u26fd"
               "\u2702\u2705\u2708-\u270d\u270f\u2712\u2714\u2716\u271d\u2721\u2728\u2733\u2734\u2744\u2747\u274c\u274e"
               "\u2753-\u2755\u2757\u2763\u2764\u2795-\u2797\u27a1\u27b0\u27bf\u2934\u2935\u2b05-\u2b07\u2b1b\u2b1c\u2b50"
               "\u2b55\u3030\u303d\u3297\u3299\U0001f004\U0001f0cf\U0001f170\U0001f171\U0001f17e\U0001f17f\U0001f18e"
               "\U0001f191-\U0001f19a\U0001f300-\U0001f64f\U0001f680-\U0001f6ff\U0001f7e0-\U0001f7eb\U0001f90c-\U0001f9ff"
               "\U0001fa70-\U0001faff]")
_EMOJI_PART = f"{_EMOJI_CHAR}\ufe0f?[\U0001f3fb-\U0001f3ff]?"
# Exactly one emoji: a flag, a keycap like 1️⃣, or a pictograph with its skin tone and anything joined to it
_EMOJI_ONLY = re.compile(f"[\U0001f1e6-\U0001f1ff]{{2}}|[0-9#*]\ufe0f?\u20e3|"
                         f"{_EMOJI_PART}(?:\u200d{_EMOJI_PART})*[\U000e0020-\U000e007f]*")


def safe_emoji(text: str | None):
    """An emoji for a button or dropdown option, or None if the text isn't one. Discord refuses the whole message when
    a button or option has something else there, such as `$` or a word."""
    text = (text or "").strip()
    custom = _CUSTOM_EMOJI.fullmatch(text)
    if custom:
        return discord.PartialEmoji(name=custom.group(2), id=int(custom.group(3)), animated=bool(custom.group(1)))
    return text if _EMOJI_ONLY.fullmatch(text) else None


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
