"""Web dashboard, step 1: Discord login and an admin check. Runs inside the bot's process.

Sessions are kept in memory, so a redeploy logs everyone out (they just log in again).
"""
import datetime
import hmac
import json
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
SESSION_COOKIE = "__Host-dash_session"
STATE_COOKIE = "__Host-dash_state"
SESSION_SECONDS = 12 * 60 * 60
MAX_COOLDOWN = 30 * 24 * 60 * 60     # 30 days, the most a dashboard cooldown can be
FRESH_SECONDS = 15 * 60              # changes need a login this recent (confirm it's really you)
IDLE_SECONDS = 30 * 60               # a session that isn't used for 30 minutes is logged out
LOGIN_LIMIT, LOGIN_WINDOW = 10, 600  # login attempts per address per 10 minutes
FORM_LIMIT, FORM_WINDOW = 60, 60     # changes per admin per minute
PAGE_LIMIT, PAGE_WINDOW = 240, 60    # page requests per address per minute (the overview's refresh is well under this)


class _Limiter:
    """Counts recent hits per key in memory. Resets on restart, which is fine for slowing down guessing."""

    def __init__(self):
        self.hits: dict[str, list[float]] = {}

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        recent = [t for t in self.hits.get(key, []) if now - t < window]
        if len(recent) >= limit:
            self.hits[key] = recent
            return False
        recent.append(now)
        self.hits[key] = recent
        if len(self.hits) > 5000:          # keep memory bounded
            self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < window}
        return True


LIMITER = _Limiter()


def _client_ip(request: web.Request) -> str:
    """Railway's proxy appends the real client address to X-Forwarded-For, so the last entry is the one to trust."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.remote or "unknown"


async def _alert(request: web.Request, text: str):
    """Put a security note in the audit trail and the audit channel."""
    bot = request.app["bot"]
    guild_id = os.environ.get("GUILD_ID")
    if bot is not None and guild_id:
        try:
            await bot.audit(int(guild_id), f"🔐 {text}")
        except Exception:
            logging.exception("Couldn't write a dashboard security alert")


def _too_many(text: str = "Too many requests. Wait a few minutes and try again.") -> web.Response:
    return web.Response(status=429, text=text, content_type="text/plain")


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


async def _current_session(request: web.Request) -> dict | None:
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid:
        return None
    db = request.app["bot"].db
    now = time.time()
    session = await db.session_get(sid)
    if session is None or session["expires"] < now or now - session["last_seen"] > IDLE_SECONDS:
        await db.session_delete(sid)
        return None
    if not request.query.get("poll"):      # background refreshes don't count as activity
        await db.session_touch(sid, now)
    return session


def _is_admin(bot, user_id: int) -> bool:
    guild = bot.get_guild(int(os.environ["GUILD_ID"]))
    if guild is None:
        return False
    member = guild.get_member(user_id)
    return member is not None and member.guild_permissions.administrator


async def _admin_session(request: web.Request) -> dict | None:
    """The session if its user is an Administrator on this server right now, otherwise None."""
    session = await _current_session(request)
    if session is None:
        return None
    if not _is_admin(request.app["bot"], session["user_id"]):
        await request.app["bot"].db.session_delete_user(session["user_id"])
        return None
    return session


def _page(title: str, body: str) -> web.Response:
    """Plain centred page (login and messages), styled like the rest of the dashboard."""
    html_doc = (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>{html.escape(title)}</title><style>{SHELL_CSS}</style></head><body>"
                "<main class='main' style='margin:0 auto;max-width:560px;padding-top:12vh;width:100%'>"
                f"<div class='head' style='text-align:center'><div class='brand' style='border:none;padding:0;margin-bottom:8px'>Currency bot</div>"
                f"<h1>{html.escape(title)}</h1>{body}</div></main></body></html>")
    return web.Response(text=html_doc, content_type="text/html")


async def static_js(request: web.Request) -> web.Response:
    return web.Response(text=APP_JS, content_type="application/javascript")


@web.middleware
async def security_headers(request: web.Request, handler):
    if not LIMITER.allow(f"page:{_client_ip(request)}", PAGE_LIMIT, PAGE_WINDOW):
        response = _too_many()
        _secure_headers(response)
        return response
    try:
        response = await handler(request)
    except web.HTTPException as exc:          # redirects and errors are responses too; keep their headers
        _secure_headers(exc)
        raise exc
    _secure_headers(response)
    return response


def _secure_headers(response):
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' https://cdn.discordapp.com data:; "
                                "style-src 'self' 'unsafe-inline'; script-src 'self'; form-action 'self'; "
                                "frame-ancestors 'none'; base-uri 'self'")


async def home(request: web.Request) -> web.Response:
    session = await _current_session(request)
    if session is None:
        return _page("Currency bot dashboard",
                     "<p class='hint'>Log in with the Discord account of a server administrator.</p>"
                     "<a class='btn' href='/login' style='display:inline-block;text-decoration:none;margin-top:12px'>Log in with Discord</a>")
    bot = request.app["bot"]
    name = html.escape(session["name"])
    if not _is_admin(bot, session["user_id"]):
        return _page("Not allowed",
                     f"<p class='hint'>Logged in as {name}, but you are not an Administrator on this server.</p>"
                     "<a class='btn ghost' href='/logout' style='display:inline-block;text-decoration:none;margin-top:12px'>Log out</a>")
    links = [("Server overview", "/overview"), ("Store", "/store"), ("Pets", "/pets"),
             ("All commands", "/commands"), ("Admin commands", "/admin")]
    buttons = "".join(f"<a class='btn ghost' href='{href}' style='text-decoration:none;margin:0 8px 8px 0;display:inline-block'>{label}</a>"
                      for label, href in links)
    body = (
        f"<div class='head'><h1>Welcome, {name}</h1><p>You are an Administrator, so you can manage the bot here.</p></div>"
        "<section class='panel'><h2>Quick links</h2>" + buttons + "</section>"
        "<a class='btn ghost' href='/logout' style='display:inline-block;text-decoration:none'>Log out</a>"
        f"<form method='post' action='/logout-everywhere' style='display:inline'><input type='hidden' name='csrf' value='{_csrf(session)}'>"
        "<button class='btn ghost' type='submit' style='margin-left:8px'>Log out everywhere</button></form>"
    )
    return _shell("Dashboard", body, bot)

SHELL_CSS = """
:root{--mono:ui-monospace,SFMono-Regular,Consolas,'Courier New',monospace;--bg:#0b0d14;--card:#141826;--side:#0f121c;--code:#1b2030;--line:#262c40;--text:#eef0ff;--muted:#9aa3c2;--accent:#7c8cff;--on-accent:#0b0d14;--highlight:#1d2236;--dark:#1b2030;--ghost:#eef0ff;--copy:#1d2236;--slash:#1b2030;--slash-line:#262c40;--rule:#262c40;--ok:#3fb27f;--warn:#d9a441;--danger:#e5645c}
*{box-sizing:border-box}
body{margin:0;font-family:Inter,system-ui,-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;font-size:14px;line-height:1.5;background:var(--bg);color:var(--text);display:flex;min-height:100vh;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
.search{width:100%;max-width:420px;background:var(--card);border:1px solid var(--line);border-radius:8px;color:var(--text);padding:10px 12px;font-size:14px;margin-bottom:20px}
.side{width:230px;background:var(--side);border-right:1px solid var(--line);padding:18px 12px;position:fixed;top:0;bottom:0;overflow-y:auto}
.brand{font-weight:700;font-size:15px;letter-spacing:.02em;padding:8px 10px 16px;color:var(--text);border-bottom:1px solid var(--line);margin-bottom:6px}
.brand::before{content:'';display:inline-block;width:8px;height:8px;border-radius:2px;background:var(--accent);margin-right:10px;vertical-align:1px}
.side h4{font-size:12px;font-weight:700;letter-spacing:.12em;color:var(--muted);margin:20px 10px 8px;padding-top:12px;border-top:1px solid var(--dark)}
.nav-list > .nav-sec:first-child h4{border-top:none;padding-top:0;margin-top:8px}
.side .nav-bar{padding:0 10px 12px;display:flex;gap:6px;flex-wrap:wrap}
.side .nav-bar .btn{padding:4px 10px;font-size:12px}
.nav-tools{display:none;gap:6px;padding:0 10px 8px}
@media (pointer:coarse){.nav-tools{display:flex}}
.side .nav-sec > h4{cursor:grab}
.nav-sec.dragging{opacity:.45}
.nav-sec.drop-before{box-shadow:inset 0 2px 0 var(--accent)}
.nav-sec.drop-after{box-shadow:inset 0 -2px 0 var(--accent)}
.nav-edit .nav-tools{display:flex}
.nav-tools .btn{padding:2px 8px;font-size:11px}
.side a{display:block;padding:8px 12px;margin:2px 0;border-radius:10px;color:var(--muted);font-size:14px;transition:background .15s,color .15s}
.side a:hover{background:var(--highlight);color:var(--text)}
.side a.cmd{font-family:Consolas,'Courier New',monospace;font-size:13px;color:var(--text);letter-spacing:.02em;padding-left:14px}
.side a.cmd::before{content:'\\203A';color:var(--muted);font-weight:700;margin-right:8px}
.side a.cmd:hover{color:var(--text)}
.cmdname{font-family:Consolas,'Courier New',monospace;font-size:16px;letter-spacing:.02em;border-left:3px solid var(--muted);padding-left:10px;margin:0 0 6px}
.cmdname a{color:var(--text)}
.side a.on{background:var(--highlight);color:var(--text);box-shadow:inset 3px 0 0 var(--accent)}
.main{margin-left:230px;padding:28px 32px;width:calc(100% - 230px)}
.head{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 24px;margin-bottom:20px}
.head h1{margin:0 0 4px;font-size:22px;font-weight:650;letter-spacing:-.005em;color:var(--text)}
.head p{margin:0;color:var(--muted);font-size:14px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:24px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.stat small{font-family:Inter,system-ui,sans-serif;color:var(--muted);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.1em}
.stat div{font-size:26px;font-weight:700;color:var(--text);margin-top:6px;font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;transition:border-color .15s}
.card:hover{border-color:var(--accent)}
.card h3{margin:0 0 4px;font-size:15px;font-weight:600;color:var(--text)}
.card p{margin:0 0 10px;font-size:13px;color:var(--muted)}
.tag{display:inline-block;background:var(--highlight);color:var(--text);border-radius:5px;padding:4px 9px;margin:0 6px 6px 0;font-size:12px;font-weight:600}
.tag.dim{background:var(--dark);color:var(--muted);font-weight:400}
.panel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:20px;scroll-margin-top:20px}
.panel h2{margin:0 0 12px;font-size:12px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:var(--muted);font-weight:500;padding:8px;border-bottom:1px solid var(--line)}
td{padding:8px;border-bottom:1px solid var(--highlight)}
.empty{color:var(--muted);font-size:14px}
.field{display:flex;align-items:stretch;margin-right:12px}
.field input{width:90px;background:var(--card);border:1px solid var(--line);border-right:none;border-radius:6px 0 0 6px;color:var(--text);padding:10px 12px;font-size:14px}
.field span{display:flex;align-items:center;padding:0 12px;background:var(--highlight);border:1px solid var(--line);border-radius:0 6px 6px 0;color:var(--muted);font-size:13px}
.row{display:flex;align-items:center;flex-wrap:wrap;margin:6px 0 12px}
.btn{background:var(--accent);color:var(--on-accent);border:1px solid transparent;border-radius:6px;padding:8px 16px;font-weight:600;font-size:14px;cursor:pointer;transition:filter .15s,transform .05s}
.btn:hover{filter:brightness(1.1)}
.btn:active{transform:translateY(1px)}
.btn.ghost{background:transparent;color:var(--ghost);border:1px solid var(--line)}
.btn.ghost:hover{border-color:var(--accent);filter:none}
.hint{color:var(--muted);font-size:13px;margin:0 0 10px}
.badge{display:inline-block;font-size:11px;font-weight:600;border-radius:4px;padding:3px 7px;margin-right:6px;vertical-align:middle}
.badge.slash{background:var(--slash);color:var(--muted);border:1px solid var(--slash-line)}
.badge.prefix{background:var(--highlight);color:var(--ghost);border:1px solid var(--line)}
.label{font-size:12px;letter-spacing:.08em;color:var(--muted);text-transform:uppercase;margin:14px 0 6px}
.codebox{display:flex;justify-content:space-between;align-items:center;background:var(--code);border:1px solid var(--line);border-radius:8px;padding:12px 14px;font-family:Consolas,monospace;font-size:14px;color:var(--text)}
.copy{background:var(--copy);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:8px 14px;font-size:13px;font-weight:600;cursor:pointer;margin-left:12px}
.sec-tools{display:none;gap:6px;justify-content:flex-end;margin:0 0 6px}
.sec-tools .btn{padding:4px 10px;font-size:12px}
.side .nav-sec > h4{cursor:pointer}
.side .nav-sec > h4::after{content:'\\25BE';float:right;margin-right:4px;color:var(--muted)}
.side .nav-sec.collapsed > h4::after{content:'\\25B8'}
.side .nav-sec.collapsed > :not(h4){display:none}
.nav-searching .side .nav-sec.collapsed > a{display:block}
.pick{background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:6px 0 0 6px;padding:10px}
.flash{background:var(--highlight);border:1px solid var(--accent);border-left-width:4px;border-radius:6px;padding:10px 14px;margin-bottom:16px;color:var(--text);font-size:14px}
.flash.error{border-color:var(--danger)}
.flash.ok{border-color:var(--ok)}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.btn[aria-busy='true']{opacity:.7;cursor:progress}
.panel{overflow-x:auto}
.nav-edit .sec-tools{display:flex}
.edit-only{display:none}
.nav-edit .edit-only{display:inline-flex}
.menu-btn{display:none;position:sticky;top:0;z-index:5;width:100%;text-align:left;background:var(--side);color:var(--text);border:none;border-bottom:1px solid var(--line);padding:12px 16px;font:inherit;font-size:14px;font-weight:600;cursor:pointer}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.theme-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
.theme-card{background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:12px;padding:12px;font:inherit;text-align:left;cursor:pointer}
.theme-card b{display:block;margin-top:10px;font-size:14px}
.theme-card[aria-pressed='true']{box-shadow:0 0 0 2px var(--accent)}
.swatch{display:block;height:64px;border-radius:8px;border:1px solid var(--line);position:relative;overflow:hidden}
.swatch i{position:absolute;bottom:8px;width:26px;height:26px;border-radius:50%;border:1px solid rgba(0,0,0,.2)}
.swatch i:first-child{left:8px}.swatch i:last-child{left:40px}
@media (max-width:760px){body{flex-direction:column}.menu-btn{display:block}.side{position:static;width:auto;max-height:0;overflow:hidden;padding:0 14px;border-right:none;border-bottom:1px solid var(--line)}body.menu-open .side{max-height:75vh;overflow-y:auto;padding:18px 14px}.theme-grid{grid-template-columns:repeat(2,1fr)}.main{margin-left:0;width:100%;padding:18px 16px}.stats{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}.head h1{font-size:20px}}
/* Status pills: a dot plus a word, so the meaning never rests on colour alone */
.status{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;line-height:1;padding:4px 9px;border-radius:999px;border:1px solid var(--line);background:var(--dark);color:var(--text);white-space:nowrap}
.status::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--muted)}
.status.ok::before,.status[data-state='live']::before{background:var(--ok)}
.status.warn::before,.status[data-state='paused']::before{background:var(--warn)}
.status.danger::before,.status[data-state='error']::before{background:var(--danger)}
/* Table tools: filter, time range, kind, density, row count */
.tbl-tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:0 0 12px}
.tbl-q{flex:1 1 220px;max-width:320px;background:var(--bg);border:1px solid var(--line);border-radius:6px;color:var(--text);padding:7px 10px;font:inherit}
.chips{display:inline-flex;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.chip{background:transparent;color:var(--muted);border:none;border-right:1px solid var(--line);padding:6px 10px;font:inherit;font-size:12px;cursor:pointer}
.chip:last-child{border-right:none}
.chip:hover{color:var(--text)}
.chip[aria-pressed='true']{background:var(--highlight);color:var(--text);box-shadow:inset 0 -2px 0 var(--accent)}
.tbl-count{margin-left:auto;color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
table.data thead th{position:sticky;top:0;background:var(--card);font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;white-space:nowrap}
.th-sort{all:unset;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.th-sort:focus-visible{outline:3px solid var(--accent);outline-offset:2px;border-radius:3px}
th[aria-sort] .th-sort::after{content:'\\2195';opacity:.45;font-size:11px}
th[aria-sort='ascending'] .th-sort::after{content:'\\25B2';opacity:1}
th[aria-sort='descending'] .th-sort::after{content:'\\25BC';opacity:1}
table.data tbody tr.openable{cursor:pointer}
table.data tbody tr.openable:hover td{background:var(--highlight)}
table.data tbody tr:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.tbl-empty td{color:var(--muted);text-align:center;padding:18px}
body.dense td{padding:4px 8px}
body.dense th{padding:5px 8px}
.btn.sm{padding:4px 10px;font-size:12px}
/* Row detail drawer */
.drawer-shade{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:20}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(440px,100%);background:var(--card);border-left:1px solid var(--line);z-index:21;padding:20px 22px;overflow-y:auto;box-shadow:-12px 0 32px rgba(0,0,0,.35)}
.drawer-head{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:14px}
.drawer-head h2{margin:0;font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.kv{display:grid;grid-template-columns:minmax(90px,auto) 1fr;gap:10px 16px;margin:0}
.kv dt{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em;padding-top:2px}
.kv dd{margin:0;word-break:break-word}
/* Loading bar while a page loads */
.busy-bar{position:fixed;top:0;left:0;height:2px;width:0;background:var(--accent);z-index:30;opacity:0;transition:opacity .2s}
html.is-busy .busy-bar{opacity:1;animation:busy 1.2s ease-in-out infinite}
@keyframes busy{0%{left:0;width:0}50%{left:20%;width:50%}100%{left:100%;width:0}}
.head-row{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.live{display:inline-flex;align-items:center;gap:8px}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}html.is-busy .busy-bar{width:100%}}
"""


def _table(headers: list[str], rows: list[list[str]], times: list[float] | None = None,
           kinds: list[str] | None = None) -> str:
    """A data table. The browser script (APP_JS) adds filtering, sorting and a detail drawer to every one.
    times: a Unix time for each row, which turns on the time-range filter. kinds: a label for each row, which turns
    on the kind filter. Cells are HTML that the caller has already escaped."""
    numeric_re = re.compile(r"^\W*[+\-\u2212]?[\d,.]+\s*(s|%|x)?\W*$")
    numeric = [bool(rows) and all(numeric_re.match(r[i].strip()) for r in rows if i < len(r) and r[i].strip())
               for i in range(len(headers))]
    head = "".join(f"<th scope='col' class='{'num' if numeric[i] else ''}'>{h}</th>" for i, h in enumerate(headers))
    body = []
    for r, row in enumerate(rows):
        attrs = ""
        if times is not None and r < len(times) and times[r]:
            attrs += f" data-ts='{int(times[r])}'"
        if kinds is not None and r < len(kinds) and kinds[r]:
            attrs += f" data-kind='{html.escape(kinds[r], quote=True)}'"
        cells = "".join(f"<td class='{'num' if numeric[i] else ''}'>{c}</td>" for i, c in enumerate(row))
        body.append(f"<tr{attrs}>{cells}</tr>")
    return f"<table class='data'><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def _status(label: str, tone: str = "") -> str:
    """A status pill: a coloured dot and a word (tone: ok, warn, danger or blank for neutral)."""
    return f"<span class='status {html.escape(tone, quote=True)}'>{html.escape(label)}</span>"


def _audit_kind(text: str) -> tuple[str, str]:
    """Sort an audit line into a kind for the filter, with a tone for its status pill."""
    t = text.lower()
    if any(w in t for w in ("refused", "denied", "failed", "too many", "blocked")):
        return "Alert", "danger"
    if any(w in t for w in ("log in", "logged in", "login", "log out", "logged out", "logout", "session")):
        return "Access", ""
    if any(w in t for w in ("removed", "reset", "undo", "deleted", "wiped", "cleared")):
        return "Removal", "warn"
    if any(w in t for w in ("money", "coins", "bank", "cash", "price", "reward", "rate", "bet")):
        return "Money", "ok"
    if "announcement" in t:
        return "Announcement", ""
    return "Setting", ""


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


def admin_sections(bot) -> dict[str, list[tuple[str, object]]]:
    """Every command in referee help (staff commands), grouped the same way referee help groups them."""
    from cogs.help import REFEREE_SECTION
    from config import required_permission
    from discord.ext import commands
    by_section: dict[str, list[tuple[str, object]]] = {}
    for c in sorted(bot.walk_commands(), key=lambda c: c.qualified_name):
        if not required_permission(c.qualified_name):
            continue
        if isinstance(c, commands.Group) and not getattr(c, "fallback", None):
            continue
        section = REFEREE_SECTION.get(c.qualified_name.split()[0], "Other")
        by_section.setdefault(section, []).append((c.qualified_name, c))
    return by_section


def section_slug(section: str) -> str:
    return "sec-" + re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")


def section_index(sections: list[str]) -> str:
    """Jump links to each section of a list page."""
    links = "".join(f"<a class='btn ghost' href='#{section_slug(sec)}' style='text-decoration:none;margin:0 8px 8px 0;display:inline-block'>"
                    f"{html.escape(sec)}</a>" for sec in sections)
    return f"<section class='panel'><h2>Sections</h2>{links}</section>"


def anchor(name: str) -> str:
    return "cmd-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


# Four looks for the whole dashboard. Each one sets the same sixteen colours.
THEMES = {
    "ink": {"label": "Nocturne", "vars": {"bg": "#0b0d14", "card": "#141826", "side": "#0f121c", "code": "#1b2030",
            "line": "#262c40", "text": "#eef0ff", "muted": "#9aa3c2", "accent": "#7c8cff", "on_accent": "#0b0d14",
            "highlight": "#1d2236", "dark": "#1b2030", "ghost": "#eef0ff", "copy": "#1d2236", "slash": "#1b2030",
            "slash_line": "#262c40", "rule": "#262c40"}},
    "slate": {"label": "Slate", "vars": {"bg": "#0f1724", "card": "#172131", "side": "#0b121c", "code": "#1d2a3d",
            "line": "#2c3b52", "text": "#e8eef7", "muted": "#a4b3c9", "accent": "#7cc4ff", "on_accent": "#0b1220",
            "highlight": "#223249", "dark": "#1d2a3d", "ghost": "#e8eef7", "copy": "#223249", "slash": "#1d2a3d",
            "slash_line": "#2c3b52", "rule": "#2c3b52"}},
    "paper": {"label": "Paper", "vars": {"bg": "#f3f0e8", "card": "#ffffff", "side": "#e7e2d6", "code": "#ebe6da",
            "line": "#cfc7b5", "text": "#1d1b17", "muted": "#55504a", "accent": "#8a5a00", "on_accent": "#ffffff",
            "highlight": "#ddd6c6", "dark": "#ebe6da", "ghost": "#1d1b17", "copy": "#ddd6c6", "slash": "#ebe6da",
            "slash_line": "#cfc7b5", "rule": "#cfc7b5"}},
    "violet": {"label": "Violet", "vars": {"bg": "#1b1530", "card": "#241d3d", "side": "#15102a", "code": "#2c2449",
            "line": "#3b3260", "text": "#f2eefc", "muted": "#c2b8dd", "accent": "#c9a7ff", "on_accent": "#1b1530",
            "highlight": "#332a55", "dark": "#2c2449", "ghost": "#f2eefc", "copy": "#332a55", "slash": "#2c2449",
            "slash_line": "#3b3260", "rule": "#3b3260"}},
    "forest": {"label": "Forest", "vars": {"bg": "#0f1a14", "card": "#17251c", "side": "#0a130d", "code": "#1e2f24",
            "line": "#2f4537", "text": "#e9f3ec", "muted": "#a6bfae", "accent": "#8fd19e", "on_accent": "#0f1a14",
            "highlight": "#243a2b", "dark": "#1e2f24", "ghost": "#e9f3ec", "copy": "#243a2b", "slash": "#1e2f24",
            "slash_line": "#2f4537", "rule": "#2f4537"}},
    "rose": {"label": "Rose", "vars": {"bg": "#1f1216", "card": "#2a191f", "side": "#170d11", "code": "#341f27",
            "line": "#4a2d37", "text": "#f9edf1", "muted": "#d0aab8", "accent": "#f48fb1", "on_accent": "#1f1216",
            "highlight": "#3a232c", "dark": "#341f27", "ghost": "#f9edf1", "copy": "#3a232c", "slash": "#341f27",
            "slash_line": "#4a2d37", "rule": "#4a2d37"}},
    "sand": {"label": "Sand", "vars": {"bg": "#f6efe0", "card": "#fffaf0", "side": "#ebe1cc", "code": "#f1e8d4",
            "line": "#d5c7a9", "text": "#2a2117", "muted": "#5e5040", "accent": "#9a4d1f", "on_accent": "#ffffff",
            "highlight": "#e6dbc3", "dark": "#f1e8d4", "ghost": "#2a2117", "copy": "#e6dbc3", "slash": "#f1e8d4",
            "slash_line": "#d5c7a9", "rule": "#d5c7a9"}},
    "mint": {"label": "Mint", "vars": {"bg": "#eef6f1", "card": "#ffffff", "side": "#dcebe2", "code": "#e6f1ea",
            "line": "#bfd6c8", "text": "#14241b", "muted": "#4b6356", "accent": "#17704a", "on_accent": "#ffffff",
            "highlight": "#d3e6da", "dark": "#e6f1ea", "ghost": "#14241b", "copy": "#d3e6da", "slash": "#e6f1ea",
            "slash_line": "#bfd6c8", "rule": "#bfd6c8"}},
}

APP_JS_RAW = """
history.scrollRestoration = 'manual';
const SKIP_PATHS = ['/logout', '/login', '/callback'];
const THEME_KEY = 'dash-theme';
const THEMES = __THEMES__;
const DEFAULT_THEME = 'ink';
function savedTheme() {
  try { const t = localStorage.getItem(THEME_KEY); return THEMES[t] ? t : DEFAULT_THEME; } catch (e) { return DEFAULT_THEME; }
}
function applyTheme(name) {
  const t = THEMES[name] || THEMES[DEFAULT_THEME];
  const style = document.documentElement.style;
  Object.keys(t).forEach(key => style.setProperty('--' + key.replace(/_/g, '-'), t[key]));
  document.querySelectorAll('[data-theme-pick]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.themePick === name)));
}
applyTheme(savedTheme());


function applyFilter() {
  const q = document.getElementById('q');
  if (!q) return;
  const t = q.value.trim().toLowerCase();
  document.body.classList.toggle('nav-searching', !!t);
  document.querySelectorAll('.searchable').forEach(el => {
    el.style.display = (!t || el.textContent.toLowerCase().includes(t)) ? '' : 'none';
  });
  document.querySelectorAll('.side a[data-search]').forEach(a => {
    a.style.display = (!t || a.textContent.toLowerCase().includes(t)) ? '' : 'none';
  });
}

function markActive() {
  document.querySelectorAll('.side a[href]').forEach(a => {
    const u = new URL(a.href, location.href);
    a.classList.toggle('on', u.pathname === location.pathname && (!u.hash || u.hash === location.hash));
  });
}

function showMessage(text, tone) {
  const main = document.querySelector('.main');
  if (!main) return;
  const box = document.createElement('div');
  box.className = 'flash' + (tone ? ' ' + tone : '');
  if (tone === 'error') box.setAttribute('role', 'alert');
  box.textContent = text;
  main.prepend(box);
}

function setBusy(on) {
  let bar = document.querySelector('.busy-bar');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'busy-bar';
    bar.setAttribute('aria-hidden', 'true');
    document.body.prepend(bar);
  }
  document.documentElement.classList.toggle('is-busy', on);
  const main = document.querySelector('.main');
  if (main) { if (on) main.setAttribute('aria-busy', 'true'); else main.removeAttribute('aria-busy'); }
}

function swapMain(html, finalUrl, hash, push, keepScroll) {
  const y = window.scrollY;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const fresh = doc.querySelector('.main');
  if (!fresh) { location.href = finalUrl; return; }
  document.querySelector('.main').replaceWith(fresh);
  document.title = doc.title;
  if (push) history.pushState({}, '', finalUrl + (hash || ''));
  applyTheme(savedTheme());
  applyLayout();
  closeDrawer(false);
  applyDensity();
  enhanceTables();
  applyLive();
  const target = hash ? document.querySelector(hash) : null;
  if (keepScroll) window.scrollTo(0, y);
  else if (target) target.scrollIntoView(); else window.scrollTo(0, 0);
  applyFilter();
  markActive();
}

// Returns true when the page was swapped in. keepScroll marks a background refresh: no loading bar, no messages.
async function loadPage(url, method, body, push, keepScroll) {
  const u = new URL(url, location.href);
  if (!keepScroll) setBusy(true);
  try {
    const res = await fetch(u.pathname + u.search, { method, body, credentials: 'same-origin' });
    if (!res.ok) {
      if (!keepScroll) showMessage((await res.text()) || ('The dashboard answered with an error (' + res.status + ').'), 'error');
      return false;
    }
    const html = await res.text();
    const finalUrl = new URL(res.url, location.href);
    swapMain(html, finalUrl.pathname + finalUrl.search, u.hash, push, keepScroll);
    return true;
  } catch (err) {
    if (!keepScroll) showMessage("Couldn't reach the dashboard. Check that the bot is running, then try again.", 'error');
    return false;
  } finally {
    if (!keepScroll) setBusy(false);
  }
}

// The overview's 30-second refresh lives with the live-status controls at the end of this file.

document.addEventListener('input', e => {
  if (e.target.id === 'q') applyFilter();
});

document.addEventListener('click', e => {
  const copy = e.target.closest('.copy');
  if (copy && navigator.clipboard) { navigator.clipboard.writeText(copy.dataset.copy); return; }
  const pick = e.target.closest('[data-theme-pick]');
  if (pick) {
    try { localStorage.setItem(THEME_KEY, pick.dataset.themePick); } catch (err) { /* storage blocked: keep it for this visit */ }
    applyTheme(pick.dataset.themePick);
    return;
  }
  if (e.target.closest('#menu-toggle')) { document.body.classList.toggle('menu-open'); return; }
  if (e.target.closest('.side a') && window.innerWidth <= 760) document.body.classList.remove('menu-open');
  const a = e.target.closest('a[href]');
  if (!a || e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const raw = a.getAttribute('href');
  if (raw.startsWith('#')) return;                       // same-page jumps (section index) stay native
  const u = new URL(a.href, location.href);
  if (u.origin !== location.origin || SKIP_PATHS.includes(u.pathname)) return;
  e.preventDefault();
  loadPage(u.pathname + u.search + u.hash, 'GET', undefined, true);
});

document.addEventListener('submit', e => {
  const form = e.target;
  if (!form.closest('.main')) return;
  e.preventDefault();
  const btn = e.submitter;
  if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
  const u = new URL(form.action, location.href);
  loadPage(u.pathname, 'POST', new FormData(form), true).finally(() => {
    if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  });
});

window.addEventListener('popstate', () => {
  loadPage(location.pathname + location.search + location.hash, 'GET', undefined, false);
});

applyFilter();
markActive();
const LAYOUT_KEY = 'dash-layout-overview';

function savedLayout() {
  try { return JSON.parse(localStorage.getItem(LAYOUT_KEY) || 'null'); } catch (e) { return null; }
}
function setOrder(box, keys) {
  const els = {};
  [...box.children].forEach(el => { els[el.dataset.sec] = el; });
  const order = keys.filter(k => els[k]);
  Object.keys(els).forEach(k => { if (!order.includes(k)) order.push(k); });
  order.forEach(k => box.appendChild(els[k]));
}
function currentOrder(box) {
  return [...box.children].map(el => el.dataset.sec);
}
function applyLayout() {
  const box = document.getElementById('dash-sections');
  if (!box) return;
  const saved = savedLayout();
  setOrder(box, Array.isArray(saved) ? saved : []);
  [...box.children].forEach(el => {
    if (el.querySelector('.sec-tools')) return;
    const bar = document.createElement('div');
    bar.className = 'sec-tools';
    bar.innerHTML = "<button class='btn ghost' type='button' data-move='-1'>Up</button>" +
                    "<button class='btn ghost' type='button' data-move='1'>Down</button>";
    el.prepend(bar);
  });
}
document.addEventListener('click', e => {
  const box = document.getElementById('dash-sections');
  if (!box) return;
  const move = e.target.closest('[data-move]');
  if (move) {
    const el = move.closest('.dash-sec');
    const dir = Number(move.dataset.move);
    if (dir < 0 && el.previousElementSibling) box.insertBefore(el, el.previousElementSibling);
    if (dir > 0 && el.nextElementSibling) box.insertBefore(el.nextElementSibling, el);
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(currentOrder(box))); } catch (err) { /* storage blocked: keep it for this visit */ }
    return;
  }
  if (e.target.id === 'layout-reset') {
    try { localStorage.removeItem(LAYOUT_KEY); } catch (err) { /* ignore */ }
    setOrder(box, box.dataset.default.split(','));
  }
});
applyLayout();

const NAV_KEY = 'dash-nav-order';
function orderGroups(list, keys) {
  const els = {};
  [...list.children].forEach(el => { els[el.dataset.nav] = el; });
  const order = keys.filter(k => els[k]);
  Object.keys(els).forEach(k => { if (!order.includes(k)) order.push(k); });
  order.forEach(k => list.appendChild(els[k]));
}
function applyNavOrder() {
  const list = document.querySelector('.nav-list');
  if (!list) return;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(NAV_KEY) || 'null'); } catch (e) { saved = null; }
  orderGroups(list, Array.isArray(saved) ? saved : []);
}
function saveNavOrder(list) {
  try { localStorage.setItem(NAV_KEY, JSON.stringify([...list.children].map(el => el.dataset.nav))); } catch (e) { /* storage blocked: keep it for this visit */ }
}
document.addEventListener('click', e => {
  const list = document.querySelector('.nav-list');
  if (!list) return;
  const move = e.target.closest('[data-nav-move]');
  if (move) {
    const el = move.closest('.nav-sec');
    const dir = Number(move.dataset.navMove);
    if (dir < 0 && el.previousElementSibling) list.insertBefore(el, el.previousElementSibling);
    if (dir > 0 && el.nextElementSibling) list.insertBefore(el.nextElementSibling, el);
    saveNavOrder(list);
    return;
  }
  const heading = e.target.closest('.nav-sec > h4');
  if (heading) { toggleCollapsed(heading.parentElement); return; }
  if (e.target.closest('#nav-reset')) {
    try { localStorage.removeItem(NAV_KEY); } catch (err) { /* ignore */ }
    orderGroups(list, JSON.parse(list.dataset.default));
  }
});
applyNavOrder();
let dragKey = null;
function clearDropMarks() {
  document.querySelectorAll('.nav-sec').forEach(el => el.classList.remove('dragging', 'drop-before', 'drop-after'));
}
document.addEventListener('dragstart', e => {
  const sec = e.target.closest && e.target.closest('.nav-list > .nav-sec');
  if (!sec) return;
  dragKey = sec.dataset.nav;
  sec.classList.add('dragging');
  e.dataTransfer.effectAllowed = 'move';
  try { e.dataTransfer.setData('text/plain', dragKey); } catch (err) { /* some browsers need data set; ignore */ }
});
document.addEventListener('dragover', e => {
  const over = e.target.closest && e.target.closest('.nav-list > .nav-sec');
  if (!over || dragKey === null || over.dataset.nav === dragKey) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = 'move';
  const r = over.getBoundingClientRect();
  const before = e.clientY < r.top + r.height / 2;
  document.querySelectorAll('.nav-sec').forEach(el => el.classList.remove('drop-before', 'drop-after'));
  over.classList.add(before ? 'drop-before' : 'drop-after');
});
document.addEventListener('drop', e => {
  const over = e.target.closest && e.target.closest('.nav-list > .nav-sec');
  const list = document.querySelector('.nav-list');
  if (!over || !list || dragKey === null) return;
  e.preventDefault();
  const src = list.querySelector('.nav-sec[data-nav="' + CSS.escape(dragKey) + '"]');
  if (src && src !== over) {
    const before = over.classList.contains('drop-before');
    list.insertBefore(src, before ? over : over.nextElementSibling);
    saveNavOrder(list);
  }
  clearDropMarks();
  dragKey = null;
});
document.addEventListener('dragend', () => { clearDropMarks(); dragKey = null; });
const COLLAPSE_KEY = 'dash-nav-collapsed';
function collapsedGroups() {
  try { return JSON.parse(localStorage.getItem(COLLAPSE_KEY) || '[]'); } catch (e) { return []; }
}
function toggleCollapsed(sec) {
  const key = sec.dataset.nav;
  const list = collapsedGroups().filter(k => k !== key);
  const nowCollapsed = !sec.classList.contains('collapsed');
  if (nowCollapsed) list.push(key);
  try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify(list)); } catch (e) { /* storage blocked: keep it for this visit */ }
  sec.classList.toggle('collapsed', nowCollapsed);
}
function applyCollapsed() {
  const saved = collapsedGroups();
  document.querySelectorAll('.nav-sec').forEach(sec => sec.classList.toggle('collapsed', saved.includes(sec.dataset.nav)));
}
applyCollapsed();

// ---- Data tables: filter, sort, time range, kind, density, and a detail drawer for each row.
// Filter and sort choices are kept per page and table, so the overview's refresh doesn't reset them.
const tableState = {};
const RANGES = [['all', 'All time', 0], ['24h', '24 h', 86400], ['7d', '7 days', 604800], ['30d', '30 days', 2592000]];
const DENSITY_KEY = 'dash-density';
const MINUS = String.fromCharCode(8722);
let drawerReturn = null;

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}
function numberOf(text) {
  const n = parseFloat(text.split(MINUS).join('-').replace(/[^0-9.-]/g, ''));
  return isNaN(n) ? null : n;
}
function tableTitle(table) {
  const panel = table.closest('.panel');
  const h = panel && panel.querySelector('h2');
  return h ? h.textContent.trim() : 'Details';
}
function dataRows(table) {
  return [...table.tBodies[0].rows].filter(r => !r.classList.contains('tbl-empty'));
}

function enhanceTables() {
  document.querySelectorAll('.main table.data').forEach((table, idx) => {
    if (table.dataset.enhanced || !table.tHead || !table.tBodies.length) return;
    table.dataset.enhanced = '1';
    const key = location.pathname + '#' + idx;
    table.dataset.key = key;
    if (!tableState[key]) tableState[key] = { q: '', col: -1, dir: 1, range: 'all', kind: '' };
    const rows = dataRows(table);
    const heads = [...table.tHead.rows[0].cells];
    const title = tableTitle(table);
    const kinds = [...new Set(rows.map(r => r.dataset.kind).filter(Boolean))].sort();
    let tools = "<input type='search' class='tbl-q' placeholder='Filter " + esc(title.toLowerCase()) +
                "' aria-label='Filter " + esc(title) + "'>";
    if (rows.some(r => r.dataset.ts)) {
      tools += "<div class='chips' role='group' aria-label='Time range'>" +
               RANGES.map(([k, l]) => "<button type='button' class='chip' data-range='" + k + "'>" + l + "</button>").join('') +
               "</div>";
    }
    if (kinds.length > 1) {
      tools += "<div class='chips' role='group' aria-label='Kind'><button type='button' class='chip' data-kind=''>All kinds</button>" +
               kinds.map(k => "<button type='button' class='chip' data-kind='" + esc(k) + "'>" + esc(k) + "</button>").join('') +
               "</div>";
    }
    tools += "<div class='chips'><button type='button' class='chip' data-density>Compact</button></div>" +
             "<span class='tbl-count' aria-live='polite'></span>";
    const bar = document.createElement('div');
    bar.className = 'tbl-tools';
    bar.innerHTML = tools;
    table.before(bar);
    heads.forEach((th, i) => {
      if (!th.textContent.trim()) return;
      th.setAttribute('aria-sort', 'none');
      th.innerHTML = "<button type='button' class='th-sort' data-col='" + i + "'>" + th.innerHTML + "</button>";
    });
    rows.forEach(r => {
      if (r.querySelector('a, button, input, select, textarea, form')) return;   // rows with their own controls stay as they are
      r.classList.add('openable');
      r.tabIndex = 0;
      r.setAttribute('aria-label', 'Show details: ' + r.textContent.trim().replace(/\\s+/g, ' ').slice(0, 80));
    });
    const empty = document.createElement('tr');
    empty.className = 'tbl-empty';
    empty.hidden = true;
    empty.innerHTML = "<td colspan='" + heads.length + "'>No rows match these filters. " +
                      "<button type='button' class='btn ghost sm' data-clear>Clear filters</button></td>";
    table.tBodies[0].appendChild(empty);
    applyTable(table);
  });
}

function applyTable(table) {
  const st = tableState[table.dataset.key];
  const bar = table.previousElementSibling;
  const body = table.tBodies[0];
  const empty = body.querySelector('.tbl-empty');
  const rows = dataRows(table);
  if (st.col >= 0) {
    const numeric = table.tHead.rows[0].cells[st.col].classList.contains('num');
    const byTime = st.col === 0 && rows.some(r => r.dataset.ts);
    const value = r => {
      if (byTime) return Number(r.dataset.ts || 0);
      const text = (r.cells[st.col] ? r.cells[st.col].textContent : '').trim();
      if (numeric) { const n = numberOf(text); return n === null ? -Infinity : n; }
      return text.toLowerCase();
    };
    rows.sort((a, b) => { const x = value(a), y = value(b); return (x < y ? -1 : x > y ? 1 : 0) * st.dir; });
    rows.forEach(r => body.insertBefore(r, empty));
  }
  const q = st.q.trim().toLowerCase();
  const span = (RANGES.find(r => r[0] === st.range) || RANGES[0])[2];
  const now = Date.now() / 1000;
  let shown = 0;
  rows.forEach(r => {
    const ok = (!q || r.textContent.toLowerCase().includes(q)) &&
               (!span || (r.dataset.ts && now - Number(r.dataset.ts) <= span)) &&
               (!st.kind || r.dataset.kind === st.kind);
    r.hidden = !ok;
    if (ok) shown++;
  });
  empty.hidden = shown > 0 || rows.length === 0;
  [...table.tHead.rows[0].cells].forEach((th, i) => {
    if (th.hasAttribute('aria-sort')) th.setAttribute('aria-sort', i === st.col ? (st.dir > 0 ? 'ascending' : 'descending') : 'none');
  });
  if (bar && bar.classList.contains('tbl-tools')) {
    const input = bar.querySelector('.tbl-q');
    if (input && input.value !== st.q) input.value = st.q;
    bar.querySelectorAll('.chip[data-range]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.range === st.range)));
    bar.querySelectorAll('.chip[data-kind]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.kind === st.kind)));
    bar.querySelectorAll('.chip[data-density]').forEach(b => b.setAttribute('aria-pressed', String(document.body.classList.contains('dense'))));
    const count = bar.querySelector('.tbl-count');
    if (count) count.textContent = shown === rows.length ? rows.length + (rows.length === 1 ? ' row' : ' rows')
                                                        : 'Showing ' + shown + ' of ' + rows.length;
  }
}

function applyDensity(dense) {
  if (dense === undefined) {
    try { dense = localStorage.getItem(DENSITY_KEY) === '1'; } catch (e) { dense = document.body.classList.contains('dense'); }
  }
  document.body.classList.toggle('dense', dense);
  document.querySelectorAll('.chip[data-density]').forEach(b => b.setAttribute('aria-pressed', String(dense)));
}

function openDrawer(row) {
  const table = row.closest('table');
  closeDrawer(false);
  const heads = [...table.tHead.rows[0].cells].map(th => th.textContent.trim());
  let items = [...row.cells].map((td, i) => '<dt>' + esc(heads[i] || 'Detail') + '</dt><dd>' + td.innerHTML + '</dd>').join('');
  if (row.dataset.ts) items += '<dt>Your time</dt><dd>' + esc(new Date(Number(row.dataset.ts) * 1000).toLocaleString()) + '</dd>';
  const shade = document.createElement('div');
  shade.className = 'drawer-shade';
  shade.dataset.closeDrawer = '1';
  const box = document.createElement('aside');
  box.className = 'drawer';
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-labelledby', 'drawer-title');
  box.innerHTML = "<div class='drawer-head'><h2 id='drawer-title'>" + esc(tableTitle(table)) + "</h2>" +
                  "<button type='button' class='btn ghost sm' data-close-drawer='1'>Close</button></div>" +
                  "<dl class='kv'>" + items + "</dl>";
  document.body.append(shade, box);
  drawerReturn = row;
  box.querySelector('[data-close-drawer]').focus();
}
function closeDrawer(restore) {
  const wasOpen = !!document.querySelector('.drawer');
  document.querySelectorAll('.drawer, .drawer-shade').forEach(el => el.remove());
  if (restore === false) return;
  if (wasOpen && drawerReturn && document.contains(drawerReturn)) drawerReturn.focus();
  drawerReturn = null;
}

document.addEventListener('input', e => {
  if (!e.target.classList || !e.target.classList.contains('tbl-q')) return;
  const table = e.target.closest('.tbl-tools').nextElementSibling;
  tableState[table.dataset.key].q = e.target.value;
  applyTable(table);
});

document.addEventListener('click', e => {
  if (e.target.closest('[data-close-drawer]')) { closeDrawer(); return; }
  if (e.target.closest('#live-toggle')) { setLivePaused(!livePaused()); return; }
  const bar = e.target.closest('.tbl-tools');
  if (bar) {
    const table = bar.nextElementSibling;
    const st = tableState[table.dataset.key];
    const range = e.target.closest('.chip[data-range]');
    const kind = e.target.closest('.chip[data-kind]');
    if (range) st.range = range.dataset.range;
    else if (kind) st.kind = kind.dataset.kind;
    else if (e.target.closest('.chip[data-density]')) {
      const dense = !document.body.classList.contains('dense');
      try { localStorage.setItem(DENSITY_KEY, dense ? '1' : '0'); } catch (err) { /* storage blocked: keep it for this visit */ }
      applyDensity(dense);
    } else return;
    applyTable(table);
    return;
  }
  const sort = e.target.closest('.th-sort');
  if (sort) {
    const table = sort.closest('table');
    const st = tableState[table.dataset.key];
    const col = Number(sort.dataset.col);
    if (st.col === col) st.dir = -st.dir;
    else { st.col = col; st.dir = sort.closest('th').classList.contains('num') ? -1 : 1; }   // numbers: biggest first
    applyTable(table);
    return;
  }
  const clear = e.target.closest('[data-clear]');
  if (clear) {
    const table = clear.closest('table');
    Object.assign(tableState[table.dataset.key], { q: '', range: 'all', kind: '' });
    applyTable(table);
    return;
  }
  const row = e.target.closest('table.data tbody tr.openable');
  if (row && !e.target.closest('a, button, input, select, textarea, label')) openDrawer(row);
});

document.addEventListener('keydown', e => {
  const drawer = document.querySelector('.drawer');
  if (drawer) {
    if (e.key === 'Escape') { e.preventDefault(); closeDrawer(); return; }
    if (e.key === 'Tab') {                                   // keep focus inside the open drawer
      const items = [...drawer.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])')];
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
    return;
  }
  const row = e.target.closest && e.target.closest('table.data tbody tr.openable');
  if (row && e.target === row && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openDrawer(row); }
});

// ---- Overview live status: refresh every 30 seconds unless paused, someone is typing, the tab is hidden
// or a detail drawer is open. Works however the overview was reached.
const LIVE_KEY = 'dash-live-paused';
let pausedForVisit = null;
let liveNote = '';
function livePaused() {
  if (pausedForVisit !== null) return pausedForVisit;
  try { return localStorage.getItem(LIVE_KEY) === '1'; } catch (e) { return false; }
}
function setLivePaused(paused) {
  pausedForVisit = paused;
  try { localStorage.setItem(LIVE_KEY, paused ? '1' : '0'); } catch (e) { /* storage blocked: keep it for this visit */ }
  liveNote = '';
  applyLive();
}
function applyLive() {
  const status = document.getElementById('live-status');
  const button = document.getElementById('live-toggle');
  if (!status || !button) return;
  const paused = livePaused();
  button.setAttribute('aria-pressed', String(paused));
  button.textContent = paused ? 'Resume' : 'Pause';
  status.dataset.state = paused ? 'paused' : (liveNote.startsWith('Refresh failed') ? 'error' : 'live');
  status.textContent = paused ? 'Auto-refresh paused' : (liveNote || 'Auto-refresh every 30 s');
}
setInterval(async () => {
  if (location.pathname !== '/overview' || livePaused() || document.hidden || document.querySelector('.drawer')) return;
  const typing = document.activeElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName);
  if (typing) return;
  const ok = await loadPage(location.pathname + (location.search ? location.search + '&' : '?') + 'poll=1', 'GET', undefined, false, true);
  liveNote = ok ? 'Updated ' + new Date().toLocaleTimeString() : 'Refresh failed, retrying in 30 s';
  applyLive();
}, 30000);

applyDensity();
enhanceTables();
applyLive();
"""
APP_JS = APP_JS_RAW.replace("__THEMES__", json.dumps({k: v["vars"] for k, v in THEMES.items()}))


def _nav_group(key: str, label: str, links: str) -> str:
    """One sidebar group: its heading, Up/Down buttons (shown in reorder mode), then its links."""
    return (f"<div class='nav-sec' draggable='true' data-nav='{html.escape(key, quote=True)}'><h4>{label}</h4>"
            "<div class='nav-tools'><button class='btn ghost' type='button' data-nav-move='-1'>Up</button>"
            "<button class='btn ghost' type='button' data-nav-move='1'>Down</button></div>"
            f"{links}</div>")


def _shell(title: str, body: str, bot, active: str = "") -> web.Response:
    core = [
        ("GENERAL", [("Overview", "/overview")]),
        ("ECONOMY", [("Economy", "/overview#economy"), ("Top members", "/overview#top"), ("Settings", "/overview#settings")]),
        ("INCOME", [("Role income", "/overview#income"), ("Roles, edges & boosts", "/overview#roles")]),
        ("COOLDOWNS", [("Cooldowns", "/overview#cooldowns")]),
        ("STORE", [("Store", "/store"), ("Pets", "/pets")]),
        ("INVITES", [("Invites", "/invites")]),
        ("ACTIVITY", [("Audit log", "/audit"), ("Command usage", "/usage"), ("Announcements", "/announcements")]),
    ]
    # (key, heading, links). Keys are stable names so a saved sidebar order still matches after a redeploy.
    groups: list[tuple[str, str, str]] = []
    for section, items in core:
        links = "".join(f"<a href='{href}' data-search>{label}</a>" for label, href in items)
        groups.append((f"core:{section}", section, links))
    groups.append(("core:COMMANDS", "COMMANDS", "<a href='/commands' data-search>All commands</a>"))
    for section, cmds in help_sections(bot).items():
        links = "".join(f"<a class='cmd' href='/command/{quote(name)}' data-search>{html.escape(name)}</a>"
                        for name, _cmd in sorted(cmds, key=lambda c: (len(c[0]), c[0])))
        groups.append((f"help:{section}", html.escape(section.upper()), links))
    groups.append(("core:ADMIN", "ADMIN", "<a href='/admin' data-search>All admin commands</a>"))
    for section, cmds in admin_sections(bot).items():
        links = "".join(f"<a class='cmd' href='/command/{quote(name)}' data-search>{html.escape(name)}</a>"
                        for name, _cmd in sorted(cmds, key=lambda c: (len(c[0]), c[0])))
        groups.append((f"admin:{section}", html.escape(section.upper()), links))
    groups.append(("core:ACCOUNT", "ACCOUNT",
                   "<a href='/appearance' data-search>Appearance</a><a href='/logout' data-search>Log out</a>"))

    groups.sort(key=lambda g: g[2].count("<a "))          # smallest categories first; stable for ties
    nav = "".join(_nav_group(key, label, links) for key, label, links in groups)
    default_order = html.escape(json.dumps([key for key, _label, _links in groups]), quote=True)
    bar = ("<div class='nav-bar'><span class='hint' style='margin:0'>Drag a section to move it.</span>"
           "<button class='btn ghost' id='nav-reset' type='button'>Reset order</button></div>")
    html_doc = (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>{html.escape(title)}</title><style>{SHELL_CSS}</style></head><body>"
                f"<button class='menu-btn' id='menu-toggle' type='button'>Menu</button><aside class='side'><div class='brand'>Currency bot</div>{bar}"
                f"<div class='nav-list' data-default='{default_order}'>{nav}</div></aside>"
                f"<main class='main'><input id='q' class='search' type='search' placeholder='Search commands, settings, members...'>"
                f"{body}</main><script src='/static/app.js'></script></body></html>")
    return web.Response(text=html_doc, content_type="text/html")


async def commands_page(request: web.Request) -> web.Response:
    """Every command that appears in !help, with its usage and description."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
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
                         f"<h3 class='cmdname'><a href='/command/{quote(name)}'>{html.escape(name)}</a></h3>"
                         f"<p><code>{html.escape(usage)}</code></p><p>{html.escape(about)}</p></div>")
        blocks.append(f"<section class='panel searchable' id='{section_slug(section)}'><h2>{html.escape(section)}</h2>{''.join(items)}</section>")
    body = (section_index(order) + f"<div class='head'><h1>Commands</h1><p>Every command shown in help. Use the search box to filter.</p></div>"
            + "".join(blocks))
    return _shell("Commands", body, bot)


async def overview(request: web.Request) -> web.Response:
    """Read-only server overview. Its sections can be reordered in the browser (see the layout script in APP_JS)."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    db = bot.db
    guild = bot.get_guild(int(os.environ["GUILD_ID"]))
    if guild is None:
        return _page("Not connected", "<p class='hint'>The bot isn't connected to the server yet. Try again in a moment.</p>")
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
    sections = {
        "stats": (
            "<div class='stats'>"
            f"<div class='stat searchable'><small>Accounts</small><div>{stats['accounts']:,}</div></div>"
            f"<div class='stat searchable'><small>Cash in circulation</small><div>{symbol} {stats['cash']:,}</div></div>"
            f"<div class='stat searchable'><small>Bank total</small><div>{symbol} {stats['bank']:,}</div></div>"
            f"<div class='stat searchable'><small>Richest member</small><div>{richest}</div></div>"
            "</div>"
        ),
        "summary": (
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
        ),
        "settings": (
            "<section class='panel searchable' id='settings'><h2>Settings</h2>"
            f"<p>Currency {symbol or 'none'} · Base rate {cfg.get('base_rate', '-')} (scales payouts and prices) · Prefix {html.escape(str(cfg.get('prefix', ',')))} "
            f"· Max bet {cfg.get('max_bet', 'none')} · Chat income {cfg.get('chat_amount', 'off')}</p></section>"
        ),
        "economy": (
            "<section class='panel searchable' id='economy'><h2>Economy</h2><p class='empty'>Totals are shown at the top of this page.</p></section>"
        ),
        "top": (
            "<section class='panel searchable' id='top'><h2>Top members by net worth</h2>"
            + (_table(["#", "Member", "Net worth"], top_rows) if top_rows else "<p class='empty'>No accounts yet. Members appear here once they earn currency.</p>") + "</section>"
        ),
        "income": (
            "<section class='panel searchable' id='income'><h2>Role income</h2>"
            + (_table(["Role", "Amount", "Cooldown"], income_rows) if income_rows else f"<p class='empty'>No role pays income yet. Set one with <code>{html.escape(str(cfg.get('prefix', ',')))}income set</code>.</p>") + "</section>"
        ),
        "roles": (
            "<section class='panel searchable' id='roles'><h2>Roles, house edges &amp; pet boosts</h2>"
            + (_table(["Role", "House edge", "Pet boost"], role_rows) if role_rows else "<p class='empty'>No house edges set. Admins set them with the role commands in Discord.</p>") + "</section>"
        ),
        "cooldowns": (
            "<section class='panel searchable' id='cooldowns'><h2>Cooldown overrides</h2>"
            + (_table(["Command", "Cooldown"], cooldown_rows) if cooldown_rows else "<p class='empty'>No cooldown overrides. Admins set them with the cooldown command in Discord.</p>") + "</section>"
        ),
    }
    default_order = ",".join(sections)
    blocks = "".join(f"<div class='dash-sec' data-sec='{key}'>{content}</div>" for key, content in sections.items())
    body = (
        f"<div class='head'><div class='head-row'><div><h1>{html.escape(guild.name)}</h1>"
        "<p>Read-only overview. Changes are made with bot commands for now.</p></div>"
        "<div class='live'><span class='status' id='live-status' data-state='live' role='status' aria-live='polite'>"
        "Auto-refresh every 30 s</span>"
        "<button class='btn ghost sm' id='live-toggle' type='button' aria-pressed='false'>Pause</button></div></div></div>"
        "<div class='row'><button class='btn ghost edit-only' id='layout-reset' type='button'>Reset layout</button>"
        "<span class='hint edit-only' style='margin:0'>Use Up and Down on a section to move it. Saved in this browser.</span></div>"
        f"<div id='dash-sections' data-default='{default_order}'>{blocks}</div>"
    )
    return _shell("Server overview", body, bot)


async def admin_page(request: web.Request) -> web.Response:
    """Every admin command from referee help, with its usage and description. Each links to its own page."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    blocks = []
    for section, cmds in admin_sections(bot).items():
        items = []
        for name, cmd in cmds:
            text = (cmd.description or cmd.short_doc or "").strip()
            items.append(f"<div class='card searchable' id='{anchor(name)}' style='margin-bottom:10px'>"
                         f"<h3 class='cmdname'><a href='/command/{quote(name)}'>{html.escape(name)}</a></h3>"
                         f"<p><code>{html.escape(name + ' ' + cmd.signature).strip()}</code></p>"
                         f"<p>{html.escape(text)}</p></div>")
        blocks.append(f"<section class='panel searchable' id='{section_slug(section)}'><h2>{html.escape(section)}</h2>{''.join(items)}</section>")
    body = (section_index(list(admin_sections(bot).keys())) + "<div class='head'><h1>Admin commands</h1><p>Every command from referee help. "
            "Open one to see its details and change its cooldown.</p></div>" + "".join(blocks))
    return _shell("Admin commands", body, bot)


async def appearance_page(request: web.Request) -> web.Response:
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    cards = "".join(
        f"<button class='theme-card' type='button' data-theme-pick='{key}' aria-pressed='false'>"
        f"<span class='swatch' style='background:{t['vars']['bg']}'>"
        f"<i style='background:{t['vars']['card']}'></i><i style='background:{t['vars']['accent']}'></i></span>"
        f"<b>{html.escape(t['label'])}</b></button>"
        for key, t in THEMES.items()
    )
    body = (
        "<div class='head'><h1>Appearance</h1><p>Choose one of four looks. Your choice is saved in this browser.</p></div>"
        f"<section class='panel'><h2>Theme</h2><div class='theme-grid'>{cards}</div></section>"
    )
    return _shell("Appearance", body, bot)


def _csrf(session: dict) -> str:
    return session["csrf"]


def _split_seconds(total: int) -> tuple[int, int, int, int]:
    d, rest = divmod(total, 86400)
    h, rest = divmod(rest, 3600)
    m, sec = divmod(rest, 60)
    return d, h, m, sec


async def command_page(request: web.Request) -> web.Response:
    """One command's settings, laid out like the reference: cooldown and (for games) bet limit."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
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

    info = info_section(bot, g, cmd)
    body = (
        info
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + cooldown_section + alias_section + bet_section
        + "<p><a href='/commands'>Back to all commands</a></p>"
    )
    return _shell(cmd.qualified_name, body, bot)


def _copy_box(text: str) -> str:
    return (f"<div class='codebox'><code>{html.escape(text)}</code>"
            f"<button class='copy' type='button' data-copy=\"{html.escape(text, quote=True)}\">Copy</button></div>")


def _examples(usage: str) -> list[str]:
    """Example lines built from the usage text. Only when every placeholder has a known example value."""
    values = {"<bet>": "100", "<amount>": "500", "<member>": "@member", "<pet>": "mouse", "<number>": "1"}
    out = usage
    for key, val in values.items():
        out = out.replace(key, val)
    if "<" in out or ">" in out or "|" in out or "[" in out:
        return []
    return [out]


def info_section(bot, g: int, cmd) -> str:
    """The info shown at the top of a command page, laid out like the help screen: name, badges, usage, description."""
    from discord.ext import commands
    from game_info import GAMES
    prefix = bot.db.prefix(g)
    info = GAMES.get(cmd.qualified_name, {})
    usage = info.get("usage") or f"{cmd.qualified_name} {cmd.signature}".strip()
    about = info.get("about") or cmd.description or ""
    slash = isinstance(cmd, commands.HybridCommand) and getattr(cmd, "app_command", None) is not None
    badges = ("<span class='badge slash'>Slash</span>" if slash else "") + "<span class='badge prefix'>Prefix</span>"
    prefix_usage = f"{prefix}{usage}"
    parts = [
        "<div class='head'><h1>" + html.escape(info.get("title", cmd.qualified_name)) + "</h1>"
        + f"<p>{badges}{html.escape(about)}</p></div>",
        "<section class='panel'><div class='label'>Usage</div>" + _copy_box(prefix_usage),
    ]
    if info.get("payouts"):
        parts.append("<div class='label'>Payouts</div><p class='hint' style='margin:0'>"
                     + html.escape(info["payouts"]) + "</p>")
    examples = _examples(usage)
    if examples:
        parts.append("<div class='label'>Examples</div>" + "".join(_copy_box(f"{prefix}{e}") for e in examples))
    parts.append("</section>")
    return "".join(parts)


async def _checked_session(request: web.Request, form) -> dict | None:
    session = await _admin_session(request)
    expected = session.get("csrf") if session else None
    sent = form.get("csrf")
    if not expected or not isinstance(sent, str) or not hmac.compare_digest(expected, sent):
        return None
    if not LIMITER.allow(f"form:{session['user_id']}", FORM_LIMIT, FORM_WINDOW):
        raise web.HTTPTooManyRequests(text="Too many changes in a short time. Wait a minute and try again.")
    if session["fresh_until"] < time.time():
        raise web.HTTPForbidden(text="Changes need a recent login. Log in with Discord again, then repeat the change.")
    return session


async def command_cooldown(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _checked_session(request, form)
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
    session = await _checked_session(request, form)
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


CUSTOM_EMOJI = re.compile(r"<a?:\w+:(\d+)>")


async def _form_or_403(request, form):
    session = await _checked_session(request, form)
    if session is None:
        raise web.HTTPForbidden(text="Your session expired or the form is invalid. Reload the page and try again.")
    return session


def _money_field(name: str, value, placeholder: str = "") -> str:
    v = "" if value is None else value
    return (f"<label class='field'><input name='{name}' type='number' min='1' value='{v}' placeholder='{placeholder}'>"
            "<span>coins</span></label>")


async def store_page(request: web.Request) -> web.Response:
    """Shop tab: gear item prices and the role shop. Creating new general items isn't supported by the bot yet."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    guild = bot.get_guild(g)
    token = _csrf(session)
    from config import SHOP_ITEMS
    shop_cog = bot.get_cog("Shop")
    flash = request.query.get("saved")
    overrides = bot.db.item_price_overrides(g)

    gear_cards = []
    for item_id, (name, emoji, category, *_rest) in SHOP_ITEMS.items():
        price = shop_cog.price_of(g, item_id) if shop_cog else "-"
        custom = " (custom)" if item_id in overrides else ""
        gear_cards.append(
            "<div class='card searchable' style='margin-bottom:10px'>"
            f"<h3>{emoji} {html.escape(name)}</h3><p>{html.escape(category)} · price {_coins(price)}{custom}</p>"
            f"<p>{html.escape(_rest[-1] if _rest else '')}</p>"
            f"<form method='post' action='/store/item/{quote(item_id)}/price' class='row'>"
            f"<input type='hidden' name='csrf' value='{token}'>{_money_field('price', None, str(price))}"
            "<button class='btn' type='submit'>Save price</button></form>"
            f"<form method='post' action='/store/item/{quote(item_id)}/price'>"
            f"<input type='hidden' name='csrf' value='{token}'><input type='hidden' name='reset' value='1'>"
            "<button class='btn ghost' type='submit'>Reset price</button></form></div>")

    role_rows = []
    for role_id, price in await bot.db.shop_items(g):
        role = guild.get_role(role_id) if guild else None
        role_rows.append(
            "<div class='card searchable' style='margin-bottom:10px'>"
            f"<h3>{html.escape(role.name if role else f'Deleted role {role_id}')}</h3><p>price {price:,}</p>"
            f"<form method='post' action='/store/role/{role_id}/remove'>"
            f"<input type='hidden' name='csrf' value='{token}'><button class='btn ghost' type='submit'>Remove from shop</button></form></div>")
    options = "".join(f"<option value='{r.id}'>{html.escape(r.name)}</option>"
                      for r in (guild.roles if guild else []) if not r.is_default())
    role_form = (
        "<section class='panel'><h2>Role shop</h2><p class='hint'>Roles members can buy with coins.</p>"
        + ("".join(role_rows) or "<p class='empty'>No roles in the shop.</p>") +
        f"<form method='post' action='/store/role/add' class='row' style='margin-top:12px'>"
        f"<input type='hidden' name='csrf' value='{token}'>"
        f"<label class='field'><select name='role' class='pick' style='width:220px'>{options}</select><span>role</span></label>"
        f"{_money_field('price', None, 'price')}<button class='btn' type='submit'>Add role</button></form></section>")

    bulk_form = (
        "<section class='panel'><h2>Bulk prices</h2>"
        "<p class='hint'>One item per line: the item name or id, then the new price. You'll see a review before anything saves.</p>"
        f"<form method='post' action='/store/bulk'><input type='hidden' name='csrf' value='{token}'>"
        "<textarea name='prices' rows='5' placeholder='Fishing rod 500' style='width:100%;background:var(--bg);color:var(--text);"
        "border:1px solid var(--line);border-radius:8px;padding:10px;font:inherit'></textarea>"
        "<div class='row' style='margin-top:12px'><button class='btn' type='submit'>Review changes</button></div></form></section>")
    body = (
        "<div class='head'><h1>Store</h1><p>Prices for the built-in items and the role shop. Items you create yourself need a bot update first.</p></div>"
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + bulk_form
        + "<section class='panel'><h2>Gear</h2>" + "".join(gear_cards) + "</section>"
        + role_form
    )
    return _shell("Store", body, bot)


async def store_item_price(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    from config import SHOP_ITEMS
    item_id = request.match_info["item_id"]
    if item_id not in SHOP_ITEMS:
        raise web.HTTPNotFound()
    g = int(os.environ["GUILD_ID"])
    name = SHOP_ITEMS[item_id][0]
    if form.get("reset"):
        await bot.db.item_price_reset(g, item_id)
        msg = f"{name} price reset to default."
    else:
        try:
            price = int(form.get("price") or 0)
        except ValueError:
            raise web.HTTPBadRequest(text="Use a whole number for the price.")
        if price < 1:
            raise web.HTTPBadRequest(text="Price must be at least 1.")
        await bot.db.item_price_set(g, item_id, price)
        msg = f"{name} price saved."
    await bot.audit(g, f"Dashboard: {session['name']} changed the price of {name}")
    raise web.HTTPFound(f"/store?saved={quote(msg)}")


async def store_role_add(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    try:
        role_id, price = int(form.get("role") or 0), int(form.get("price") or 0)
    except ValueError:
        raise web.HTTPBadRequest(text="Pick a role and use whole numbers for the price.")
    guild = bot.get_guild(g)
    role = guild.get_role(role_id) if guild else None
    if role is None or role.is_default():
        raise web.HTTPBadRequest(text="Pick a role from this server.")
    if price < 1:
        raise web.HTTPBadRequest(text="Price must be at least 1.")
    await bot.db.shop_set(g, role_id, price)
    await bot.audit(g, f"Dashboard: {session['name']} added {role.name} to the role shop")
    raise web.HTTPFound(f"/store?saved={quote(role.name + ' added to the shop.')}")


async def store_role_remove(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    role_id = int(request.match_info["role_id"])
    if not await bot.db.shop_remove(g, role_id):
        raise web.HTTPNotFound()
    await bot.audit(g, f"Dashboard: {session['name']} removed a role from the role shop")
    raise web.HTTPFound(f"/store?saved={quote('Role removed from the shop.')}")


async def pets_page(request: web.Request) -> web.Response:
    """Pets tab: custom server pets, their prices, and a form to create new ones."""
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from cogs.pets import custom_pets_of
    from config import MAX_CUSTOM_PETS, RARITIES, PETS, merchant_base_price
    token = _csrf(session)
    flash = request.query.get("saved")
    base_rate = bot.db.settings(g)["base_rate"]

    cards = []
    for pid, (name, emoji, rarity) in custom_pets_of(g).items():
        price = bot.db.merchant_price(g, pid) if hasattr(bot.db, "merchant_price") else merchant_base_price(base_rate, pid)
        qpid = quote(pid, safe="")
        cards.append(
            "<div class='card searchable' style='margin-bottom:10px'>"
            f"<h3>{currency_html(emoji)} {html.escape(name)}</h3><p>{html.escape(rarity)} · price {price:,}</p>"
            f"<form method='post' action='/pets/{qpid}/price' class='row'>"
            f"<input type='hidden' name='csrf' value='{token}'>{_money_field('price', None, str(price))}"
            "<button class='btn' type='submit'>Save price</button></form>"
            f"<form method='post' action='/pets/{qpid}/delete'>"
            f"<input type='hidden' name='csrf' value='{token}'><button class='btn ghost' type='submit'>Delete pet</button></form></div>")

    rarity_options = "".join(f"<option value='{r}'>{r}</option>" for r in RARITIES if r != "Exotic")
    create = (
        "<section class='panel'><h2>Create a pet</h2>"
        "<p class='hint'>Custom pets can be found while exploring. Emoji must be a normal emoji or one from this server.</p>"
        f"<form method='post' action='/pets/add'><input type='hidden' name='csrf' value='{token}'>"
        "<div class='row'>"
        "<label class='field'><input name='name' type='text' maxlength='32' placeholder='name' style='width:200px'><span>name</span></label>"
        "<label class='field'><input name='emoji' type='text' maxlength='40' placeholder='🐉' style='width:90px'><span>emoji</span></label>"
        f"<label class='field'><select name='rarity' class='pick'>{rarity_options}</select><span>rarity</span></label>"
        "</div><button class='btn' type='submit'>Create pet</button></form></section>")

    body = (
        f"<div class='head'><h1>Pets</h1><p>{len(custom_pets_of(g))} of {MAX_CUSTOM_PETS} custom pets. Built-in pets can't be edited here yet.</p></div>"
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + "<section class='panel'><h2>Custom pets</h2>" + ("".join(cards) or "<p class='empty'>No custom pets yet. Create one with the form above.</p>") + "</section>"
        + create
    )
    return _shell("Pets", body, bot)


async def pets_add(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from cogs.pets import custom_pets_of, find_pet, new_pet_id
    from config import MAX_CUSTOM_PETS, PETS, RARITIES
    from gamefmt import safe_emoji
    name, emoji, rarity = (form.get("name") or "").strip(), (form.get("emoji") or "").strip(), form.get("rarity")
    guild = bot.get_guild(g)
    custom = CUSTOM_EMOJI.fullmatch(emoji)
    if custom:
        if guild is None or guild.get_emoji(int(custom.group(1))) is None:
            raise web.HTTPBadRequest(text="That server emoji isn't on this server. Use one from this server or a normal emoji.")
    elif safe_emoji(emoji) is None or len(emoji) > 16:
        raise web.HTTPBadRequest(text="The emoji must be a normal emoji or a server emoji.")
    if not 1 <= len(name) <= 32:
        raise web.HTTPBadRequest(text="The name must be 1-32 characters.")
    if rarity not in RARITIES or rarity == "Exotic":
        raise web.HTTPBadRequest(text="Pick a rarity from the list.")
    if find_pet(g, name) or len(custom_pets_of(g)) >= MAX_CUSTOM_PETS:
        raise web.HTTPBadRequest(text=f"That name is taken, or the server already has {MAX_CUSTOM_PETS} custom pets.")
    pid = new_pet_id(g, name)
    PETS[pid] = (name, emoji, rarity)
    await bot.db.custom_pet_save(g, pid, name, emoji, rarity)
    await bot.audit(g, f"Dashboard: {session['name']} created the custom pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(name + ' added.')}")


async def pets_price(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from cogs.pets import custom_pets_of
    pid = request.match_info["pid"]
    if pid not in custom_pets_of(g):
        raise web.HTTPNotFound()
    name = custom_pets_of(g)[pid][0]
    if form.get("reset"):
        await bot.db.pet_price_set(g, pid, None)
        msg = f"{name} price reset to default."
    else:
        try:
            price = int(form.get("price") or 0)
        except ValueError:
            raise web.HTTPBadRequest(text="Use a whole number for the price.")
        if price < 1:
            raise web.HTTPBadRequest(text="Price must be at least 1.")
        await bot.db.pet_price_set(g, pid, price)
        msg = f"{name} price saved."
    await bot.audit(g, f"Dashboard: {session['name']} changed the price of the pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(msg)}")


async def pets_delete(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from cogs.pets import custom_pets_of
    from config import PETS
    pid = request.match_info["pid"]
    if pid not in custom_pets_of(g):
        raise web.HTTPNotFound()
    name = custom_pets_of(g)[pid][0]
    await bot.db.custom_pet_delete(g, pid)
    PETS.pop(pid, None)
    await bot.audit(g, f"Dashboard: {session['name']} deleted the custom pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(name + ' deleted. Anyone who owned it lost it.')}")


# ---------- invites, audit trail, command usage, announcements, bulk prices ----------

def _guild_or_503(bot):
    guild = bot.get_guild(int(os.environ["GUILD_ID"]))
    if guild is None:
        raise web.HTTPServiceUnavailable(text="The bot isn't connected to the server yet. Try again in a moment.")
    return guild


def _coins(value) -> str:
    return f"{value:,}" if isinstance(value, int) else "-"


def _when(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


_MENTION_RE = re.compile(r"<@!?(\d+)>")


def _pretty_mentions(text: str, guild) -> str:
    """Escape a logged line and turn <@id> mentions into member names, so the page reads like Discord."""
    def name(match):
        member = guild.get_member(int(match.group(1)))
        return "@" + (member.display_name if member else match.group(1))
    return html.escape(_MENTION_RE.sub(name, text))


def _bar(value: int, top: int) -> str:
    pct = 0 if top <= 0 else max(2, round(value * 100 / top))
    return (f"<div style='height:6px;background:var(--line);border-radius:3px;min-width:120px'>"
            f"<div style='width:{pct}%;height:100%;background:var(--accent);border-radius:3px'></div></div>")


async def invites_page(request: web.Request) -> web.Response:
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    from cogs.invites import MAX_REWARD
    bot = request.app["bot"]
    guild = _guild_or_503(bot)
    g = guild.id
    db = bot.db
    token = _csrf(session)
    flash = request.query.get("saved")
    reward = await db.invite_reward(g)
    board = await db.invite_leaderboard(g, 20)
    recent = await db.invite_recent(g, 25)

    def name_of(user_id: int) -> str:
        member = guild.get_member(user_id)
        return html.escape(member.display_name if member else f"User {user_id}")

    board_rows = [[str(i), name_of(uid), f"{n:,}"] for i, (uid, n) in enumerate(board, 1)]
    log_rows = [[_when(at) if at else "earlier", name_of(mid), name_of(iid)] for mid, iid, at in recent]
    body = (
        "<div class='head'><h1>Invites</h1><p>Who brought people in, and the reward paid for each join.</p></div>"
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + "<section class='panel'><h2>Reward</h2>"
        f"<p class='hint'>Coins paid to the inviter for each new member. Currently <b>{reward:,}</b>. 0 turns it off.</p>"
        f"<form method='post' action='/invites/reward'><input type='hidden' name='csrf' value='{token}'>"
        f"<div class='row'><label class='field'><input name='amount' type='number' min='0' max='{MAX_REWARD}' value='{reward}'>"
        "<span>coins</span></label><button class='btn' type='submit'>Save reward</button></div></form></section>"
        "<section class='panel'><h2>Leaderboard</h2>"
        + (_table(["#", "Member", "Invites"], board_rows) if board_rows else "<p class='empty'>Nobody has invited anyone yet. Invites count once someone joins with a link.</p>")
        + "</section>"
        "<section class='panel'><h2>Recent joins</h2>"
        + (_table(["When", "Joined", "Invited by"], log_rows, times=[at for _m, _i, at in recent])
           if log_rows else "<p class='empty'>No joins logged yet.</p>")
        + "</section>"
    )
    return _shell("Invites", body, bot)


async def invites_reward(request: web.Request) -> web.Response:
    from cogs.invites import MAX_REWARD
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    try:
        amount = int(form.get("amount") or 0)
    except ValueError:
        raise web.HTTPBadRequest(text="Use a whole number for the reward.")
    if not 0 <= amount <= MAX_REWARD:
        raise web.HTTPBadRequest(text=f"The reward must be from 0 to {MAX_REWARD:,}.")
    await bot.db.invite_reward_set(g, amount)
    await bot.audit(g, f"Dashboard: {session['name']} set the invite reward to {amount:,}.")
    raise web.HTTPFound(f"/invites?saved={quote('Invite reward saved.')}")


async def audit_page(request: web.Request) -> web.Response:
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    guild = _guild_or_503(bot)
    rows = await bot.db.staff_log_recent(guild.id, 150)
    kinds = [_audit_kind(text) for _at, text in rows]
    table_rows = [[_when(at), _status(label, tone), _pretty_mentions(text, guild)]
                  for (at, text), (label, tone) in zip(rows, kinds)]
    body = ("<div class='head'><h1>Audit log</h1><p>Every staff and dashboard change, newest first. "
            "Includes admin money changes, cooldowns, prices, invite rewards and announcements. "
            "Filter by time or kind, and select a row to see it in full.</p></div>"
            "<section class='panel'><h2>Changes</h2>"
            + (_table(["When", "Kind", "Change"], table_rows, times=[at for at, _t in rows],
                      kinds=[label for label, _tone in kinds])
               if table_rows else "<p class='empty'>Nothing logged yet. Staff and dashboard changes appear here.</p>")
            + "</section>")
    return _shell("Audit log", body, bot)


async def usage_page(request: web.Request) -> web.Response:
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    bot = request.app["bot"]
    guild = _guild_or_503(bot)
    top = await bot.db.usage_top(guild.id, 30)
    total = sum(n for _, n in top)
    biggest = top[0][1] if top else 0
    rows = [[f"<code>{html.escape(cmd)}</code>", f"{n:,}", _bar(n, biggest)] for cmd, n in top]
    body = ("<div class='head'><h1>Command usage</h1><p>How often each command has run on this server, "
            f"most used first. {total:,} runs counted across the top {len(top)}.</p></div>"
            "<section class='panel'><h2>Top commands</h2>"
            + (_table(["Command", "Runs", ""], rows) if rows else "<p class='empty'>No commands have run yet.</p>")
            + "</section>")
    return _shell("Command usage", body, bot)


async def announcements_page(request: web.Request) -> web.Response:
    session = await _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if await _current_session(request) is None else "/")
    from cogs.insights import MAX_ANNOUNCEMENTS, MIN_MINUTES, MAX_MINUTES
    bot = request.app["bot"]
    guild = _guild_or_503(bot)
    token = _csrf(session)
    flash = request.query.get("saved")
    rows = await bot.db.announce_list(guild.id)
    cards = []
    for aid, channel_id, text, minutes, next_at in rows:
        cards.append(
            "<div class='card' style='margin-bottom:10px'>"
            f"<h3>#{aid} · every {minutes} min · <span class='hint' style='margin:0'>in <code>#{html.escape(str(channel_id))}</code></span></h3>"
            f"<p style='white-space:pre-wrap;color:var(--text)'>{html.escape(text)}</p>"
            f"<p class='hint'>Next: {_when(next_at)}</p>"
            f"<form method='post' action='/announcements/{aid}/delete'><input type='hidden' name='csrf' value='{token}'>"
            "<button class='btn ghost' type='submit'>Remove</button></form></div>")
    channels = "".join(f"<option value='{c.id}'>#{html.escape(c.name)}</option>" for c in guild.text_channels)
    full = len(rows) >= MAX_ANNOUNCEMENTS
    form = (
        "<section class='panel'><h2>New announcement</h2>"
        + ("<p class='empty'>The server has the maximum of " + str(MAX_ANNOUNCEMENTS) + " announcements. Remove one first.</p>" if full else
           f"<form method='post' action='/announcements/add'><input type='hidden' name='csrf' value='{token}'>"
           f"<div class='row'><label class='field'><select name='channel' style='width:220px;background:var(--bg);color:var(--text);"
           f"border:1px solid var(--line);border-radius:8px 0 0 8px;padding:10px'>{channels}</select><span>channel</span></label>"
           f"<label class='field'><input name='minutes' type='number' min='{MIN_MINUTES}' max='{MAX_MINUTES}' value='60'>"
           "<span>minutes</span></label></div>"
           "<label class='label'>Message</label>"
           "<textarea name='text' maxlength='1500' rows='4' required style='width:100%;background:var(--bg);color:var(--text);"
           "border:1px solid var(--line);border-radius:8px;padding:10px;font:inherit'></textarea>"
           "<div class='row' style='margin-top:12px'><button class='btn' type='submit'>Schedule</button></div></form>")
        + "</section>")
    body = ("<div class='head'><h1>Announcements</h1><p>Messages the bot posts on a timer. The first one goes out after one interval.</p></div>"
            + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
            + "<section class='panel'><h2>Scheduled</h2>" + ("".join(cards) or "<p class='empty'>Nothing is scheduled yet.</p>") + "</section>"
            + form)
    return _shell("Announcements", body, bot)


async def announcements_add(request: web.Request) -> web.Response:
    from cogs.insights import MAX_ANNOUNCEMENTS, MIN_MINUTES, MAX_MINUTES
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    guild = _guild_or_503(bot)
    g = guild.id
    try:
        channel_id = int(form.get("channel") or 0)
        minutes = int(form.get("minutes") or 0)
    except ValueError:
        raise web.HTTPBadRequest(text="Pick a channel and a number of minutes.")
    channel = guild.get_channel(channel_id)
    if not hasattr(channel, "send"):
        raise web.HTTPBadRequest(text="Pick a text channel from this server.")
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise web.HTTPBadRequest(text=f"Minutes must be from {MIN_MINUTES} to {MAX_MINUTES}.")
    text = (form.get("text") or "").strip()
    if not 1 <= len(text) <= 1500:
        raise web.HTTPBadRequest(text="The message must be 1 to 1500 characters.")
    if len(await bot.db.announce_list(g)) >= MAX_ANNOUNCEMENTS:
        raise web.HTTPBadRequest(text=f"A server can have up to {MAX_ANNOUNCEMENTS} announcements.")
    new_id = await bot.db.announce_add(g, channel.id, text, minutes)
    await bot.audit(g, f"Dashboard: {session['name']} added announcement #{new_id} to #{channel.name} every {minutes} min.")
    raise web.HTTPFound(f"/announcements?saved={quote(f'Announcement #{new_id} scheduled.')}")


async def announcements_delete(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    aid = int(request.match_info["aid"])
    if not await bot.db.announce_remove(g, aid):
        raise web.HTTPNotFound()
    await bot.audit(g, f"Dashboard: {session['name']} removed announcement #{aid}.")
    raise web.HTTPFound(f"/announcements?saved={quote(f'Announcement #{aid} removed.')}")


def _parse_price_lines(raw: str, items: dict) -> tuple[list[tuple[str, str, int]], list[str]]:
    """'item price' per line; item is an id or a name. Returns ([(item id, name, price)], [errors])."""
    by_name = {name.lower(): item_id for item_id, (name, *_rest) in items.items()}
    changes, errors = [], []
    for number, line in enumerate((raw or "").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            label, price_text = line.rsplit(None, 1)
            price = int(price_text)
        except ValueError:
            errors.append(f"Line {number}: write the item then the price, like `Fishing rod 500`.")
            continue
        item_id = label if label in items else by_name.get(label.lower())
        if item_id is None:
            errors.append(f"Line {number}: no item called “{label}”.")
            continue
        if not 1 <= price <= 10**9:
            errors.append(f"Line {number}: the price must be from 1 to 1,000,000,000.")
            continue
        changes.append((item_id, items[item_id][0], price))
    return changes, errors


async def store_bulk(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from config import SHOP_ITEMS
    token = _csrf(session)
    stage = form.get("stage")
    if stage == "apply":
        changes, errors = _parse_price_lines(form.get("payload") or "", SHOP_ITEMS)
        if errors or not changes:
            raise web.HTTPBadRequest(text="Nothing to apply. Reload the store and try again.")
        for item_id, _name, price in changes:
            await bot.db.item_price_set(g, item_id, price)
        names = ", ".join(name for _, name, _ in changes)
        await bot.audit(g, f"Dashboard: {session['name']} changed the prices of {len(changes)} items ({names}).")
        raise web.HTTPFound(f"/store?saved={quote(f'Updated {len(changes)} prices.')}")

    changes, errors = _parse_price_lines(form.get("prices") or "", SHOP_ITEMS)
    shop_cog = bot.get_cog("Shop")
    rows = []
    percents = []
    for item_id, name, price in changes:
        old = shop_cog.price_of(g, item_id) if shop_cog else "-"
        if isinstance(old, int) and old > 0:
            change = (price - old) * 100 / old
            percents.append(change)
            shown_change = f"{change:+.0f}%"
        else:
            shown_change = "-"
        rows.append([html.escape(name), _coins(old), f"<b>{price:,}</b>", shown_change])
    summary = ""
    if percents:
        average = sum(percents) / len(percents)
        summary = (f"<p class='hint'>Across {len(percents)} item{'s' if len(percents) != 1 else ''}, "
                   f"the average price change is <b>{average:+.0f}%</b>. Nothing is saved yet.</p>")
    error_html = "".join(f"<p class='hint' style='color:var(--text)'>⚠ {html.escape(e)}</p>" for e in errors)
    if not changes:
        body = (f"<div class='head'><h1>Bulk prices</h1><p>Nothing valid to change.</p></div>{error_html}"
                "<p><a class='btn ghost' href='/store'>Back to the store</a></p>")
        return _shell("Bulk prices", body, bot)
    payload = "\n".join(f"{item_id} {price}" for item_id, _name, price in changes)
    body = (
        "<div class='head'><h1>Review price changes</h1><p>Nothing is saved until you confirm.</p></div>"
        + error_html
        + "<section class='panel'><h2>Changes</h2>" + summary + _table(["Item", "Now", "New", "Change"], rows) + "</section>"
        + f"<form method='post' action='/store/bulk'><input type='hidden' name='csrf' value='{token}'>"
          f"<input type='hidden' name='stage' value='apply'>"
          f"<textarea name='payload' hidden>{html.escape(payload)}</textarea>"
          "<button class='btn' type='submit'>Confirm and save</button> "
          "<a class='btn ghost' href='/store' style='text-decoration:none'>Cancel</a></form>"
    )
    return _shell("Review price changes", body, bot)


async def login(request: web.Request) -> web.Response:
    ip = _client_ip(request)
    if not LIMITER.allow(f"login:{ip}", LOGIN_LIMIT, LOGIN_WINDOW):
        if LIMITER.allow(f"alerted:{ip}", 1, LOGIN_WINDOW):
            await _alert(request, f"Dashboard login rate limit hit from {ip}. Further attempts are being refused.")
        return _too_many()
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": os.environ["DISCORD_CLIENT_ID"],
        "redirect_uri": f"{_base_url()}/callback",
        "response_type": "code",
        "scope": "identify",
        "state": state,
    }
    response = web.HTTPFound(f"https://discord.com/oauth2/authorize?{urlencode(params)}")
    response.set_cookie(STATE_COOKIE, state, **_cookie_kwargs(600))
    raise response


async def callback(request: web.Request) -> web.Response:
    ip = _client_ip(request)
    if not LIMITER.allow(f"login:{ip}", LOGIN_LIMIT, LOGIN_WINDOW):
        return _too_many()
    state = request.query.get("state")
    code = request.query.get("code")
    if not code or not state or state != request.cookies.get(STATE_COOKIE):
        await _alert(request, f"Dashboard login failed from {ip}: the login link was invalid or expired.")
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
            await _alert(request, f"Dashboard login failed from {ip}: Discord refused the login code.")
            return _page("Login failed", "<p>Discord didn't accept the login. Try again.</p>")
        access = (await token_resp.json())["access_token"]

        me_resp = await http.get(f"{DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {access}"})
        me = await me_resp.json() if me_resp.status == 200 else {}
    if "id" not in me:
        logging.warning("Dashboard login: could not read the Discord user (%s)", me_resp.status)
        await _alert(request, f"Dashboard login failed from {ip}: Discord didn't return the account.")
        return _page("Login failed", "<p>Discord didn't return your account. <a href='/login'>Try again</a>.</p>")

    now = time.time()
    db = request.app["bot"].db
    if not _is_admin(request.app["bot"], int(me["id"])):
        await _alert(request, f"Dashboard login refused from {ip}: {me.get('global_name') or me['username']} "
                              "isn't an Administrator on this server.")
        return _page("Not allowed", "<p class='hint'>That Discord account isn't an Administrator on this server.</p>")
    await _alert(request, f"Dashboard login: {me.get('global_name') or me['username']} from {ip}.")
    await db.session_purge(now)
    sid = secrets.token_urlsafe(32)
    await db.session_put(sid, int(me["id"]), me.get("global_name") or me["username"], secrets.token_urlsafe(16),
                         now + SESSION_SECONDS, now + FRESH_SECONDS)
    response = web.HTTPFound("/")
    response.set_cookie(SESSION_COOKIE, sid, **_cookie_kwargs(SESSION_SECONDS))
    response.del_cookie(STATE_COOKIE, path="/")
    raise response


async def logout_everywhere(request: web.Request) -> web.Response:
    form = await request.post()
    session = await _form_or_403(request, form)
    bot = request.app["bot"]
    ended = await bot.db.session_delete_user(session["user_id"])
    await _alert(request, f"{session['name']} logged out every dashboard session ({ended} ended).")
    response = web.HTTPFound("/")
    response.del_cookie(SESSION_COOKIE, path="/")
    raise response


async def logout(request: web.Request) -> web.Response:
    sid = request.cookies.get(SESSION_COOKIE)
    if sid:
        await request.app["bot"].db.session_delete(sid)
    response = web.HTTPFound("/")
    response.del_cookie(SESSION_COOKIE, path="/")
    raise response


async def start(bot) -> web.AppRunner:
    """Start the dashboard web server on the bot's event loop. Called from bot.setup_hook."""
    app = web.Application(middlewares=[security_headers], client_max_size=64 * 1024)
    app["bot"] = bot
    app.router.add_get("/", home)
    app.router.add_get("/static/app.js", static_js)
    app.router.add_get("/login", login)
    app.router.add_get("/callback", callback)
    app.router.add_get("/logout", logout)
    app.router.add_post("/logout-everywhere", logout_everywhere)
    app.router.add_get("/overview", overview)
    app.router.add_get("/commands", commands_page)
    app.router.add_get("/admin", admin_page)
    app.router.add_get("/appearance", appearance_page)
    app.router.add_get("/store", store_page)
    app.router.add_post("/store/bulk", store_bulk)
    app.router.add_get("/invites", invites_page)
    app.router.add_post("/invites/reward", invites_reward)
    app.router.add_get("/audit", audit_page)
    app.router.add_get("/usage", usage_page)
    app.router.add_get("/announcements", announcements_page)
    app.router.add_post("/announcements/add", announcements_add)
    app.router.add_post("/announcements/{aid:\\d+}/delete", announcements_delete)
    app.router.add_post("/store/item/{item_id}/price", store_item_price)
    app.router.add_post("/store/role/add", store_role_add)
    app.router.add_post("/store/role/{role_id:\\d+}/remove", store_role_remove)
    app.router.add_get("/pets", pets_page)
    app.router.add_post("/pets/add", pets_add)
    app.router.add_post("/pets/{pid:.+}/price", pets_price)
    app.router.add_post("/pets/{pid:.+}/delete", pets_delete)
    app.router.add_get("/command/{name:.+}", command_page)
    app.router.add_post("/command/{name:.+}/cooldown", command_cooldown)
    app.router.add_post("/command/{name:.+}/bet", command_bet)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logging.info("Dashboard listening on port %s", port)
    return runner
