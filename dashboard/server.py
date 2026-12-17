"""Web dashboard, step 1: Discord login and an admin check. Runs inside the bot's process.

Sessions are kept in memory, so a redeploy logs everyone out (they just log in again).
"""
import html
import logging
import os
import re
import secrets
import time
from urllib.parse import quote, urlencode

import aiohttp
from aiohttp import web

DISCORD_API = "https://discord.com/api"
SESSION_COOKIE = "dash_session"
STATE_COOKIE = "dash_state"
SESSION_SECONDS = 12 * 60 * 60

_sessions: dict[str, dict] = {}


def _base_url() -> str:
    return os.environ["DASHBOARD_URL"].rstrip("/")


def _cookie_kwargs(max_age: int) -> dict:
    return dict(max_age=max_age, httponly=True, secure=True, samesite="Lax", path="/")


_EMOJI_RE = re.compile(r"<(a?):(\w+):(\d+)>")


def currency_html(raw: str) -> str:
    """Show the server's currency symbol. Custom Discord emoji (<:name:id>) become the emoji image; other text is escaped."""
    out, pos = [], 0
    for m in _EMOJI_RE.finditer(raw):
        out.append(html.escape(raw[pos:m.start()]))
        animated, name, emoji_id = m.groups()
        ext = "gif" if animated else "png"
        out.append(f"<img src='https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=32' alt='{html.escape(name)}' "
                   "style='height:1.1em;vertical-align:middle'>")
        pos = m.end()
    out.append(html.escape(raw[pos:]))
    return "".join(out)


def _current_session(request: web.Request) -> dict | None:
    sid = request.cookies.get(SESSION_COOKIE)
    session = _sessions.get(sid) if sid else None
    if session is None or session["expires"] < time.time():
        _sessions.pop(sid, None)
        return None
    return session


def _is_admin(bot, user_id: int) -> bool:
    guild = bot.get_guild(int(os.environ["GUILD_ID"]))
    if guild is None:
        return False
    member = guild.get_member(user_id)
    return member is not None and member.guild_permissions.administrator


def _admin_session(request: web.Request) -> dict | None:
    """The session if its user is an Administrator on this server right now, otherwise None."""
    session = _current_session(request)
    if session is None or not _is_admin(request.app["bot"], session["user_id"]):
        return None
    return session


def _page(title: str, body: str) -> web.Response:
    html = (f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title>"
            "<style>body{font-family:sans-serif;background:#1e1f22;color:#dbdee1;max-width:640px;margin:40px auto;padding:0 16px}"
            "a{color:#5865f2}</style></head><body>"
            f"<h1>{title}</h1>{body}</body></html>")
    return web.Response(text=html, content_type="text/html")


async def home(request: web.Request) -> web.Response:
    session = _current_session(request)
    if session is None:
        return _page("Currency bot dashboard", '<p><a href="/login">Log in with Discord</a></p>')
    bot = request.app["bot"]
    if not _is_admin(bot, session["user_id"]):
        return _page("Not allowed", f"<p>Logged in as {session['name']}, but you are not an Administrator on this server.</p>"
                                    '<p><a href="/logout">Log out</a></p>')
    return _page("Logged in", f"<p>Welcome, {session['name']}. You are an Administrator, so you can use the dashboard.</p>"
                              '<p><a href="/overview">Server overview</a> · <a href="/logout">Log out</a></p>')

SHELL_CSS = """
*{box-sizing:border-box}
body{margin:0;font-family:Inter,Segoe UI,Arial,sans-serif;background:#000000;color:#e6e6e6;display:flex;min-height:100vh}
a{color:inherit;text-decoration:none}
.search{width:100%;max-width:420px;background:#0c0c0c;border:1px solid #262626;border-radius:8px;color:#e6e6e6;padding:10px 12px;font-size:14px;margin-bottom:20px}
.side{width:230px;background:#070707;border-right:1px solid #262626;padding:18px 12px;position:fixed;top:0;bottom:0;overflow-y:auto}
.brand{font-weight:700;font-size:17px;padding:8px 10px 18px;color:#fff;border-bottom:1px solid #262626;margin-bottom:6px}
.side h4{font-size:11px;font-weight:700;letter-spacing:.12em;color:#d9a441;margin:20px 10px 8px;padding-top:12px;border-top:1px solid #1c1c1c}
.side h4:first-of-type{border-top:none;padding-top:0;margin-top:8px}
.side a{display:block;padding:7px 10px 7px 16px;margin:2px 0;border-left:2px solid transparent;border-radius:0 6px 6px 0;color:#b5b5b5;font-size:14px}
.side a:hover{background:#141414;color:#fff}
.side a.on{background:#161616;color:#fff;border-left-color:#d9a441}
.main{margin-left:230px;padding:28px 32px;width:calc(100% - 230px)}
.head{background:#0c0c0c;border:1px solid #262626;border-radius:10px;padding:20px 24px;margin-bottom:20px}
.head h1{margin:0 0 4px;font-size:22px;color:#fff}
.head p{margin:0;color:#8f8f8f;font-size:14px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px}
.stat{background:#0c0c0c;border:1px solid #262626;border-radius:10px;padding:14px 16px}
.stat small{color:#8f8f8f;font-size:12px;text-transform:uppercase;letter-spacing:.05em}
.stat div{font-size:20px;font-weight:600;color:#fff;margin-top:4px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-bottom:20px}
.card{background:#0c0c0c;border:1px solid #262626;border-radius:10px;padding:16px 18px}
.card h3{margin:0 0 4px;font-size:15px;color:#fff}
.card p{margin:0 0 10px;font-size:13px;color:#8f8f8f}
.tag{display:inline-block;background:#d9a441;color:#000000;border-radius:5px;padding:4px 9px;margin:0 6px 6px 0;font-size:12px;font-weight:600}
.tag.dim{background:#1c1c1c;color:#e6e6e6;font-weight:400}
.panel{background:#0c0c0c;border:1px solid #262626;border-radius:10px;padding:18px 20px;margin-bottom:20px;scroll-margin-top:20px}
.panel h2{margin:0 0 12px;font-size:16px;color:#fff}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:#8f8f8f;font-weight:500;padding:8px;border-bottom:1px solid #262626}
td{padding:8px;border-bottom:1px solid #161616}
.empty{color:#7a7a7a;font-size:14px}
.field{display:flex;align-items:stretch;margin-right:12px}
.field input{width:90px;background:#0c0c0c;border:1px solid #262626;border-right:none;border-radius:6px 0 0 6px;color:#e6e6e6;padding:10px 12px;font-size:14px}
.field span{display:flex;align-items:center;padding:0 12px;background:#161616;border:1px solid #262626;border-radius:0 6px 6px 0;color:#7a7a7a;font-size:13px}
.row{display:flex;align-items:center;flex-wrap:wrap;margin:6px 0 12px}
.btn{background:#d9a441;color:#000;border:none;border-radius:6px;padding:10px 16px;font-weight:600;font-size:14px;cursor:pointer}
.btn.ghost{background:transparent;color:#b5b5b5;border:1px solid #262626}
.hint{color:#7a7a7a;font-size:13px;margin:0 0 10px}
.flash{background:#161616;border:1px solid #d9a441;border-radius:8px;padding:10px 14px;margin-bottom:16px;color:#e6e6e6;font-size:14px}
"""


def _table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th align='left'>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return (f"<table cellpadding='6' style='border-collapse:collapse;width:100%'>"
            f"<tr style='border-bottom:1px solid #444'>{head}</tr>{body}</table>")


def help_sections(bot) -> dict[str, list[tuple[str, object]]]:
    """Commands that appear in !help, grouped the same way help groups them."""
    from cogs.help import HIDDEN_FROM_HELP, section_for
    from config import required_permission
    from discord.ext import commands
    sections: dict[str, list[tuple[str, object]]] = {}
    for name, cog in bot.cogs.items():
        for c in cog.walk_commands():
            if c.hidden or required_permission(c.qualified_name) is not None:
                continue
            if c.qualified_name.startswith("referee") or c.qualified_name in HIDDEN_FROM_HELP:
                continue
            if isinstance(c, commands.Group) and not getattr(c, "fallback", None):
                continue
            sections.setdefault(section_for(name, c.qualified_name), []).append((c.qualified_name, c))
    return sections


def anchor(name: str) -> str:
    return "cmd-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


SEARCH_JS = """
const q=document.getElementById('q');
if(q){q.addEventListener('input',()=>{const t=q.value.trim().toLowerCase();
 document.querySelectorAll('.searchable').forEach(el=>{el.style.display=(!t||el.textContent.toLowerCase().includes(t))?'':'none';});
 document.querySelectorAll('.side a[data-search]').forEach(a=>{a.style.display=(!t||a.textContent.toLowerCase().includes(t))?'':'none';});
});}
"""


def _shell(title: str, body: str, bot, active: str = "") -> web.Response:
    core = [
        ("GENERAL", [("Overview", "/overview")]),
        ("ECONOMY", [("Economy", "/overview#economy"), ("Top members", "/overview#top"), ("Settings", "/overview#settings")]),
        ("INCOME", [("Role income", "/overview#income"), ("Roles, edges & boosts", "/overview#roles")]),
        ("COOLDOWNS", [("Cooldowns", "/overview#cooldowns")]),
    ]
    parts = []
    for section, items in core:
        parts.append(f"<h4>{section}</h4>")
        parts += [f"<a href='{href}' data-search>{label}</a>" for label, href in items]
    parts.append("<h4>COMMANDS</h4><a href='/commands' data-search>All commands</a>")
    for section, cmds in help_sections(bot).items():
        parts.append(f"<h4>{html.escape(section.upper())}</h4>")
        for name, _cmd in sorted(cmds, key=lambda c: c[0]):
            parts.append(f"<a href='/command/{quote(name)}' data-search>{html.escape(name)}</a>")
    parts.append("<h4>ACCOUNT</h4><a href='/logout' data-search>Log out</a>")
    html_doc = (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>{html.escape(title)}</title><style>{SHELL_CSS}</style></head><body>"
                f"<aside class='side'><div class='brand'>Currency bot</div>{''.join(parts)}</aside>"
                f"<main class='main'><input id='q' class='search' type='search' placeholder='Search commands, settings, members...'>"
                f"{body}</main><script>{SEARCH_JS}</script></body></html>")
    return web.Response(text=html_doc, content_type="text/html")


async def commands_page(request: web.Request) -> web.Response:
    """Every command that appears in !help, with its usage and description."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
    bot = request.app["bot"]
    from cogs.help import SECTION_ORDER
    from game_info import GAMES
    sections = help_sections(bot)
    order = [s for s in SECTION_ORDER if s in sections] + [s for s in sections if s not in SECTION_ORDER]
    blocks = []
    for section in order:
        items = []
        for name, cmd in sorted(sections[section], key=lambda c: c[0]):
            info = GAMES.get(name, {})
            usage = info.get("usage") or f"{name} {cmd.signature}".strip()
            about = info.get("about") or (cmd.description or "")
            items.append(f"<div class='card searchable' id='{anchor(name)}' style='margin-bottom:10px'>"
                         f"<h3><a href='/command/{quote(name)}'>{html.escape(name)}</a></h3>"
                         f"<p><code>{html.escape(usage)}</code></p><p>{html.escape(about)}</p></div>")
        blocks.append(f"<section class='panel searchable'><h2>{html.escape(section)}</h2>{''.join(items)}</section>")
    body = (f"<div class='head'><h1>Commands</h1><p>Every command shown in help. Use the search box to filter.</p></div>"
            + "".join(blocks))
    return _shell("Commands", body, bot)


async def overview(request: web.Request) -> web.Response:
    """Read-only server overview, styled like the reference dashboard."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
    bot = request.app["bot"]
    db = bot.db
    guild = bot.get_guild(int(os.environ["GUILD_ID"]))
    g = guild.id

    def name_of(user_id: int) -> str:
        member = guild.get_member(user_id)
        return html.escape(member.display_name if member else f"User {user_id}")

    def role_name(rid: int) -> str:
        role = guild.get_role(rid)
        return html.escape(role.name if role else f"Deleted role {rid}")

    stats = await db.stats(g)
    cfg = db.settings(g)
    symbol = currency_html(str(cfg.get("currency", "")))
    top = await db.top(g, 10)
    income = await db.role_income(g)
    edges = await db.role_house_edges(g)
    boosts = await db.role_pet_boosts(g)
    overrides = db.cooldown_overrides(g)

    top_rows = [[str(i), name_of(uid), f"{total:,}"] for i, (uid, total) in enumerate(top, 1)]
    income_rows = [[role_name(rid), f"{amt:,}", f"{cd // 60} min"] for rid, (amt, cd) in income.items()]
    role_ids = list(dict.fromkeys(list(edges) + list(boosts)))
    role_rows = [[role_name(rid), f"{edges[rid]:g}%" if rid in edges else "server default",
                  f"+{boosts[rid]:g}%" if rid in boosts else "none"] for rid in role_ids]
    cooldown_rows = [[html.escape(cmd), f"{secs} s"] for cmd, secs in sorted(overrides.items())]

    def tags(items: list[tuple[str, str, bool]]) -> str:
        return "".join(f"<span class='tag{' dim' if dim else ''}'>{label}: {value}</span>"
                       for label, value, dim in items)

    richest = name_of(stats["richest_id"]) if stats["richest_id"] else "nobody"
    body = (
        f"<div class='head'><h1>{html.escape(guild.name)}</h1>"
        "<p>Read-only overview. Changes are made with bot commands for now.</p></div>"
        "<div class='stats'>"
        f"<div class='stat searchable'><small>Accounts</small><div>{stats['accounts']:,}</div></div>"
        f"<div class='stat searchable'><small>Cash in circulation</small><div>{symbol} {stats['cash']:,}</div></div>"
        f"<div class='stat searchable'><small>Bank total</small><div>{symbol} {stats['bank']:,}</div></div>"
        f"<div class='stat searchable'><small>Richest member</small><div>{richest}</div></div>"
        "</div>"
        "<div class='grid'>"
        "<div class='card searchable'><h3>Economy &amp; Store</h3><p>Currency and payout settings.</p>"
        + tags([("Currency", symbol or "none", False), ("Base rate", str(cfg.get("base_rate", "-")), False),
                ("Prefix", html.escape(str(cfg.get("prefix", ","))), False),
                ("Max bet", str(cfg.get("max_bet", "none")), False)]) + "</div>"
        "<div class='card searchable'><h3>Income &amp; Rewards</h3><p>Role income and chat earnings.</p>"
        + tags([("Roles paying income", str(len(income)), False),
                ("Chat income", str(cfg.get("chat_amount", "off")), False)]) + "</div>"
        "<div class='card searchable'><h3>Roles &amp; Boosts</h3><p>House edges and pet boosts by role.</p>"
        + tags([("House edge set", str(len(edges)), False), ("Pet boosts set", str(len(boosts)), False)]) + "</div>"
        "<div class='card searchable'><h3>Cooldowns</h3><p>Commands with a custom cooldown.</p>"
        + tags([("Custom cooldowns", str(len(overrides)), False)]) + "</div>"
        "</div>"
        "<section class='panel searchable' id='settings'><h2>Settings</h2>"
        f"<p>Currency {symbol or 'none'} · Base rate {cfg.get('base_rate', '-')} · Prefix {html.escape(str(cfg.get('prefix', ',')))} "
        f"· Max bet {cfg.get('max_bet', 'none')} · Chat income {cfg.get('chat_amount', 'off')}</p></section>"
        "<section class='panel searchable' id='economy'><h2>Economy</h2><p class='empty'>Totals are shown at the top of this page.</p></section>"
        "<section class='panel searchable' id='top'><h2>Top members by net worth</h2>"
        + (_table(["#", "Member", "Net worth"], top_rows) if top_rows else "<p class='empty'>No accounts yet.</p>") + "</section>"
        "<section class='panel searchable' id='income'><h2>Role income</h2>"
        + (_table(["Role", "Amount", "Cooldown"], income_rows) if income_rows else "<p class='empty'>No role pays income.</p>") + "</section>"
        "<section class='panel searchable' id='roles'><h2>Roles, house edges &amp; pet boosts</h2>"
        + (_table(["Role", "House edge", "Pet boost"], role_rows) if role_rows else "<p class='empty'>None set.</p>") + "</section>"
        "<section class='panel searchable' id='cooldowns'><h2>Cooldown overrides</h2>"
        + (_table(["Command", "Cooldown"], cooldown_rows) if cooldown_rows else "<p class='empty'>None set.</p>") + "</section>"
    )
    return _shell("Server overview", body, bot)


def _csrf(session: dict) -> str:
    return session.setdefault("csrf", secrets.token_urlsafe(16))


def _split_seconds(total: int) -> tuple[int, int, int, int]:
    d, rest = divmod(total, 86400)
    h, rest = divmod(rest, 3600)
    m, sec = divmod(rest, 60)
    return d, h, m, sec


async def command_page(request: web.Request) -> web.Response:
    """One command's settings, laid out like the reference: cooldown and (for games) bet limit."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
    bot = request.app["bot"]
    name = request.match_info["name"]
    cmd = bot.get_command(name)
    if cmd is None:
        raise web.HTTPNotFound()
    g = int(os.environ["GUILD_ID"])
    token = _csrf(session)
    flash = request.query.get("saved")
    d, h, m, sec = _split_seconds(bot.cooldowns.seconds(g, cmd))
    qname = html.escape(cmd.qualified_name)
    qurl = quote(cmd.qualified_name)

    def cell(label: str, value: int, unit: str) -> str:
        return f"<label class='field'><input name='{label}' type='number' min='0' value='{value}'><span>{unit}</span></label>"

    cooldown_section = (
        "<section class='panel'><h2>Cooldown</h2>"
        f"<p class='hint'>Restrict how often the /{qname} command can be used.</p>"
        f"<form method='post' action='/command/{qurl}/cooldown'>"
        f"<input type='hidden' name='csrf' value='{token}'>"
        "<div class='row'>" + cell("d", d, "d") + cell("h", h, "h") + cell("m", m, "m") + cell("s", sec, "s") + "</div>"
        "<button class='btn' type='submit'>Save cooldown</button></form>"
        f"<form method='post' action='/command/{qurl}/cooldown' style='margin-top:10px'>"
        f"<input type='hidden' name='csrf' value='{token}'><input type='hidden' name='reset' value='1'>"
        "<button class='btn ghost' type='submit'>Reset to default</button></form></section>"
    )

    bet_section = ""
    if getattr(cmd.callback, "is_game", False):
        current = bot.db.game_bet_limit(g, cmd.qualified_name)
        bet_section = (
            "<section class='panel'><h2>Bet limit</h2>"
            f"<p class='hint'>Largest bet allowed for /{qname}. Leave empty to use the server limit.</p>"
            f"<form method='post' action='/command/{qurl}/bet'>"
            f"<input type='hidden' name='csrf' value='{token}'>"
            "<div class='row'><label class='field'><input name='amount' type='number' min='0' "
            f"value='{current if current is not None else ''}' placeholder='server limit'><span>max</span></label></div>"
            "<button class='btn' type='submit'>Save bet limit</button></form></section>"
        )

    # built-in aliases from the command itself, plus any custom aliases admins made that point at it
    custom = [a for a, target in bot.db.aliases(g).items() if target == cmd.qualified_name]
    aliases = sorted(set(list(cmd.aliases) + custom))
    alias_section = (
        "<section class='panel'><h2>Aliases</h2>"
        "<p class='hint'>Other names this command answers to.</p>"
        "<label class='field' style='width:100%'><input type='text' readonly "
        f"value='{html.escape(', '.join(aliases))}' style='width:100%;border-radius:6px'></label></section>"
    )

    body = (
        f"<div class='head'><h1>{qname}</h1><p>{html.escape(cmd.description or '')}</p></div>"
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + cooldown_section + alias_section + bet_section
        + "<p><a href='/commands'>Back to all commands</a></p>"
    )
    return _shell(cmd.qualified_name, body, bot)


def _checked_session(request: web.Request, form) -> dict | None:
    session = _admin_session(request)
    if session is None or form.get("csrf") != session.get("csrf"):
        return None
    return session


async def command_cooldown(request: web.Request) -> web.Response:
    form = await request.post()
    session = _checked_session(request, form)
    if session is None:
        raise web.HTTPForbidden(text="Your session expired or the form is invalid. Reload the page and try again.")
    bot = request.app["bot"]
    cmd = bot.get_command(request.match_info["name"])
    if cmd is None:
        raise web.HTTPNotFound()
    g = int(os.environ["GUILD_ID"])
    if form.get("reset"):
        await bot.db.cooldown_remove(g, cmd.qualified_name)
        msg = f"{cmd.qualified_name} cooldown reset to default."
    else:
        try:
            parts = [int(form.get(k) or 0) for k in ("d", "h", "m", "s")]
        except ValueError:
            raise web.HTTPBadRequest(text="Use whole numbers for the cooldown.")
        if any(v < 0 for v in parts):
            raise web.HTTPBadRequest(text="Cooldown values can't be negative.")
        seconds = parts[0] * 86400 + parts[1] * 3600 + parts[2] * 60 + parts[3]
        if seconds > MAX_COOLDOWN:
            raise web.HTTPBadRequest(text="Cooldown can be at most 30 days.")
        await bot.db.cooldown_set(g, cmd.qualified_name, seconds)
        msg = f"{cmd.qualified_name} cooldown saved."
    await bot.audit(g, f"Dashboard: {session['name']} changed the {cmd.qualified_name} cooldown")
    raise web.HTTPFound(f"/command/{quote(cmd.qualified_name)}?saved={quote(msg)}")


async def command_bet(request: web.Request) -> web.Response:
    form = await request.post()
    session = _checked_session(request, form)
    if session is None:
        raise web.HTTPForbidden(text="Your session expired or the form is invalid. Reload the page and try again.")
    bot = request.app["bot"]
    cmd = bot.get_command(request.match_info["name"])
    if cmd is None or not getattr(cmd.callback, "is_game", False):
        raise web.HTTPNotFound()
    g = int(os.environ["GUILD_ID"])
    raw = (form.get("amount") or "").strip()
    if raw == "":
        amount = None
        msg = f"{cmd.qualified_name} bet limit removed (server limit applies)."
    else:
        try:
            amount = int(raw)
        except ValueError:
            raise web.HTTPBadRequest(text="Use a whole number for the bet limit.")
        if amount <= 0:
            raise web.HTTPBadRequest(text="The bet limit must be more than 0.")
        msg = f"{cmd.qualified_name} bet limit saved."
    await bot.db.game_bet_set(g, cmd.qualified_name, amount)
    await bot.audit(g, f"Dashboard: {session['name']} changed the {cmd.qualified_name} bet limit")
    raise web.HTTPFound(f"/command/{quote(cmd.qualified_name)}?saved={quote(msg)}")


async def login(request: web.Request) -> web.Response:
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": os.environ["DISCORD_CLIENT_ID"],
        "redirect_uri": f"{_base_url()}/callback",
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }
    response = web.HTTPFound(f"https://discord.com/oauth2/authorize?{urlencode(params)}")
    response.set_cookie(STATE_COOKIE, state, **_cookie_kwargs(600))
    raise response


async def callback(request: web.Request) -> web.Response:
    state = request.query.get("state")
    code = request.query.get("code")
    if not code or not state or state != request.cookies.get(STATE_COOKIE):
        return _page("Login failed", "<p>The login link expired or was tampered with. <a href='/login'>Try again</a>.</p>")

    async with aiohttp.ClientSession() as http:
        token_resp = await http.post(f"{DISCORD_API}/oauth2/token", data={
            "client_id": os.environ["DISCORD_CLIENT_ID"],
            "client_secret": os.environ["DISCORD_CLIENT_SECRET"],
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": f"{_base_url()}/callback",
        })
        if token_resp.status != 200:
            logging.warning("Dashboard login: token exchange failed (%s)", token_resp.status)
            return _page("Login failed", "<p>Discord didn't accept the login. Try again.</p>")
        access = (await token_resp.json())["access_token"]

        me_resp = await http.get(f"{DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {access}"})
        me = await me_resp.json()

    sid = secrets.token_urlsafe(32)
    _sessions[sid] = {
        "user_id": int(me["id"]),
        "name": me.get("global_name") or me["username"],
        "expires": time.time() + SESSION_SECONDS,
    }
    response = web.HTTPFound("/")
    response.set_cookie(SESSION_COOKIE, sid, **_cookie_kwargs(SESSION_SECONDS))
    response.del_cookie(STATE_COOKIE, path="/")
    raise response


async def logout(request: web.Request) -> web.Response:
    sid = request.cookies.get(SESSION_COOKIE)
    _sessions.pop(sid, None)
    response = web.HTTPFound("/")
    response.del_cookie(SESSION_COOKIE, path="/")
    raise response


async def start(bot) -> web.AppRunner:
    """Start the dashboard web server on the bot's event loop. Called from bot.setup_hook."""
    app = web.Application()
    app["bot"] = bot
    app.router.add_get("/", home)
    app.router.add_get("/login", login)
    app.router.add_get("/callback", callback)
    app.router.add_get("/logout", logout)
    app.router.add_get("/overview", overview)
    app.router.add_get("/commands", commands_page)
    app.router.add_get("/command/{name:.+}", command_page)
    app.router.add_post("/command/{name:.+}/cooldown", command_cooldown)
    app.router.add_post("/command/{name:.+}/bet", command_bet)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logging.info("Dashboard listening on port %s", port)
    return runner
