"""Web dashboard, step 1: Discord login and an admin check. Runs inside the bot's process.

Sessions are kept in memory, so a redeploy logs everyone out (they just log in again).
"""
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
    try:
        response = await handler(request)
    except web.HTTPException as exc:          # redirects and errors are responses too; keep their headers
        response = exc
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' https://cdn.discordapp.com data:; "
                                "style-src 'self' 'unsafe-inline'; script-src 'self'; form-action 'self'; "
                                "frame-ancestors 'none'; base-uri 'self'")
    return response


async def home(request: web.Request) -> web.Response:
    session = _current_session(request)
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
    )
    return _shell("Dashboard", body, bot)

SHELL_CSS = """
:root{--bg:#15171d;--card:#1e222b;--side:#101217;--code:#262b36;--line:#353c4a;--text:#f4f1ea;--muted:#c3cad6;--accent:#e0b04f;--on-accent:#15171d;--highlight:#2a303c;--dark:#262b36;--ghost:#f4f1ea;--copy:#2a303c;--slash:#262b36;--slash-line:#353c4a;--rule:#353c4a}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;background:var(--bg);color:var(--text);display:flex;min-height:100vh}
a{color:inherit;text-decoration:none}
.search{width:100%;max-width:420px;background:var(--card);border:1px solid var(--line);border-radius:8px;color:var(--text);padding:10px 12px;font-size:14px;margin-bottom:20px}
.side{width:230px;background:var(--side);border-right:1px solid var(--line);padding:18px 12px;position:fixed;top:0;bottom:0;overflow-y:auto}
.brand{font-weight:700;font-size:17px;padding:8px 10px 18px;color:var(--text);border-bottom:1px solid var(--line);margin-bottom:6px}
.side h4{font-size:12px;font-weight:700;letter-spacing:.12em;color:var(--accent);margin:20px 10px 8px;padding-top:12px;border-top:1px solid var(--dark)}
.nav-list > .nav-sec:first-child h4{border-top:none;padding-top:0;margin-top:8px}
.side .nav-bar{padding:0 10px 12px;display:flex;gap:6px;flex-wrap:wrap}
.side .nav-bar .btn{padding:4px 10px;font-size:12px}
.nav-tools{display:none;gap:6px;padding:0 10px 8px}
.nav-edit .nav-tools{display:flex}
.nav-tools .btn{padding:2px 8px;font-size:11px}
.side a{display:block;padding:7px 10px 7px 16px;margin:2px 0;border-left:2px solid transparent;border-radius:0 6px 6px 0;color:var(--text);font-size:14px}
.side a:hover{background:var(--highlight);color:var(--text)}
.side a.cmd{font-family:Consolas,'Courier New',monospace;font-size:13px;color:var(--text);letter-spacing:.02em;padding-left:14px}
.side a.cmd::before{content:'\\203A';color:var(--accent);font-weight:700;margin-right:8px}
.side a.cmd:hover{color:var(--accent)}
.cmdname{font-family:Consolas,'Courier New',monospace;font-size:16px;letter-spacing:.02em;border-left:3px solid var(--accent);padding-left:10px;margin:0 0 6px}
.cmdname a{color:var(--text)}
.side a.on{background:var(--highlight);color:var(--text);border-left-color:var(--accent)}
.main{margin-left:230px;padding:28px 32px;width:calc(100% - 230px)}
.head{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 24px;margin-bottom:20px}
.head h1{margin:0 0 4px;font-size:22px;color:var(--text)}
.head p{margin:0;color:var(--muted);font-size:14px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.stat small{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.05em}
.stat div{font-size:20px;font-weight:600;color:var(--text);margin-top:4px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.card h3{margin:0 0 4px;font-size:15px;color:var(--text)}
.card p{margin:0 0 10px;font-size:13px;color:var(--muted)}
.tag{display:inline-block;background:var(--accent);color:var(--on-accent);border-radius:5px;padding:4px 9px;margin:0 6px 6px 0;font-size:12px;font-weight:600}
.tag.dim{background:var(--dark);color:var(--on-accent);font-weight:400}
.panel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:20px;scroll-margin-top:20px}
.panel h2{margin:0 0 12px;font-size:16px;color:var(--text)}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:var(--muted);font-weight:500;padding:8px;border-bottom:1px solid var(--line)}
td{padding:8px;border-bottom:1px solid var(--highlight)}
.empty{color:var(--muted);font-size:14px}
.field{display:flex;align-items:stretch;margin-right:12px}
.field input{width:90px;background:var(--card);border:1px solid var(--line);border-right:none;border-radius:6px 0 0 6px;color:var(--text);padding:10px 12px;font-size:14px}
.field span{display:flex;align-items:center;padding:0 12px;background:var(--highlight);border:1px solid var(--line);border-radius:0 6px 6px 0;color:var(--muted);font-size:13px}
.row{display:flex;align-items:center;flex-wrap:wrap;margin:6px 0 12px}
.btn{background:var(--accent);color:var(--on-accent);border:none;border-radius:6px;padding:10px 16px;font-weight:600;font-size:14px;cursor:pointer}
.btn.ghost{background:transparent;color:var(--ghost);border:1px solid var(--line)}
.hint{color:var(--muted);font-size:13px;margin:0 0 10px}
.badge{display:inline-block;font-size:11px;font-weight:600;border-radius:4px;padding:3px 7px;margin-right:6px;vertical-align:middle}
.badge.slash{background:var(--slash);color:var(--muted);border:1px solid var(--slash-line)}
.badge.prefix{background:var(--highlight);color:var(--ghost);border:1px solid var(--line)}
.label{font-size:12px;letter-spacing:.08em;color:var(--muted);text-transform:uppercase;margin:14px 0 6px}
.codebox{display:flex;justify-content:space-between;align-items:center;background:var(--code);border:1px solid var(--line);border-radius:8px;padding:12px 14px;font-family:Consolas,monospace;font-size:14px;color:var(--text)}
.copy{background:var(--copy);color:var(--on-accent);border:none;border-radius:6px;padding:8px 14px;font-size:13px;font-weight:600;cursor:pointer;margin-left:12px}
.sec-tools{display:flex;gap:6px;justify-content:flex-end;margin:0 0 6px}
.sec-tools .btn{padding:4px 10px;font-size:12px}
.side .nav-sec > h4{cursor:pointer}
.side .nav-sec > h4::after{content:'\\25BE';float:right;margin-right:4px;color:var(--accent)}
.side .nav-sec.collapsed > h4::after{content:'\\25B8'}
.side .nav-sec.collapsed > :not(h4){display:none}
.nav-searching .side .nav-sec.collapsed > a{display:block}
.pick{background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:6px 0 0 6px;padding:10px}
.flash{background:var(--highlight);border:1px solid var(--accent);border-radius:8px;padding:10px 14px;margin-bottom:16px;color:var(--on-accent);font-size:14px}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.btn[aria-busy='true']{opacity:.7;cursor:progress}
.panel{overflow-x:auto}
@media (max-width:760px){body{flex-direction:column}.side{position:static;width:auto;max-height:40vh;border-right:none;border-bottom:1px solid var(--line)}.main{margin-left:0;width:100%;padding:18px 16px}.stats{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}.head h1{font-size:20px}}
"""


def _table(headers: list[str], rows: list[list[str]]) -> str:
    head = "".join(f"<th align='left'>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return (f"<table cellpadding='6' style='border-collapse:collapse;width:100%'>"
            f"<tr style='border-bottom:1px solid var(--rule)'>{head}</tr>{body}</table>")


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


APP_JS = """
history.scrollRestoration = 'manual';
const SKIP_PATHS = ['/logout', '/login', '/callback'];
const APPEARANCE_KEY = 'dash-appearance';
const DEFAULT_BG = '#15171d';

function rgbOf(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function hexOf(rgb) {
  return '#' + rgb.map(v => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('');
}
const COLOUR_KEY = 'dash-colours';
const COLOUR_KEYS = ['bg', 'card', 'side', 'code', 'line', 'text', 'muted', 'accent', 'on_accent',
                     'highlight', 'dark', 'ghost', 'copy', 'slash', 'slash_line', 'rule'];

function savedColours() {
  try {
    const raw = localStorage.getItem(COLOUR_KEY);
    if (raw) return JSON.parse(raw) || {};
    const legacy = localStorage.getItem(APPEARANCE_KEY);   // background saved before the other colours were customizable
    return legacy ? { bg: legacy } : {};
  } catch (e) { return {}; }
}
function storeColours(o) {
  try { localStorage.setItem(COLOUR_KEY, JSON.stringify(o)); } catch (e) { /* storage blocked: keep it for this visit */ }
}
function relLum(rgb) {
  const c = rgb.map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function shadeRgb(rgb, amt) {
  return rgb.map(v => amt >= 0 ? v + (255 - v) * amt : v * (1 + amt));
}
function applyColours() {
  const o = savedColours();
  const style = document.documentElement.style;
  const rgb = rgbOf(o.bg || DEFAULT_BG);
  const dark = relLum(rgb) < 0.18;
  const sh = amt => shadeRgb(rgb, amt);
  // colours that follow the background unless the user picked their own
  const derived = dark ? {
    card: hexOf(sh(0.07)), side: hexOf(sh(-0.3)), code: hexOf(sh(0.12)), line: hexOf(sh(0.2)),
    highlight: hexOf(sh(0.14)), dark: hexOf(sh(0.12)), copy: hexOf(sh(0.14)),
    slash: hexOf(sh(0.12)), slash_line: hexOf(sh(0.2)), rule: hexOf(sh(0.2)),
    text: '#f4f1ea', muted: '#c3cad6', ghost: '#f4f1ea', accent: '#e0b04f', on_accent: '#15171d'
  } : {
    card: hexOf(rgb.map(v => v * 0.9)), side: hexOf(rgb.map(v => v * 0.8)), code: hexOf(rgb.map(v => v * 0.94)),
    line: hexOf(rgb.map(v => v * 0.74)), highlight: hexOf(rgb.map(v => v * 0.86)), dark: hexOf(rgb.map(v => v * 0.8)),
    copy: hexOf(rgb.map(v => v * 0.86)), slash: hexOf(rgb.map(v => v * 0.9)), slash_line: hexOf(rgb.map(v => v * 0.74)),
    rule: hexOf(rgb.map(v => v * 0.74)), text: '#15171d', muted: '#2b2440', ghost: '#15171d',
    accent: '#2e2000', on_accent: '#ffffff'
  };
  COLOUR_KEYS.forEach(key => {
    const name = '--' + key.replace(/_/g, '-');
    if (o[key]) style.setProperty(name, o[key]);
    else if (derived[key]) style.setProperty(name, derived[key]);
    else style.removeProperty(name);                       // back to the default in the stylesheet
  });
  const computed = getComputedStyle(document.documentElement);
  document.querySelectorAll('[data-colour]').forEach(input => {
    input.value = computed.getPropertyValue('--' + input.dataset.colour.replace(/_/g, '-')).trim();
  });
}
applyColours();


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

function showMessage(text) {
  const main = document.querySelector('.main');
  if (!main) return;
  const box = document.createElement('div');
  box.className = 'flash';
  box.textContent = text;
  main.prepend(box);
}

function swapMain(html, finalUrl, hash, push) {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const fresh = doc.querySelector('.main');
  if (!fresh) { location.href = finalUrl; return; }
  document.querySelector('.main').replaceWith(fresh);
  document.title = doc.title;
  if (push) history.pushState({}, '', finalUrl + (hash || ''));
  applyColours();
  applyLayout();
  const target = hash ? document.querySelector(hash) : null;
  if (target) target.scrollIntoView(); else window.scrollTo(0, 0);
  applyFilter();
  markActive();
}

async function loadPage(url, method, body, push) {
  const u = new URL(url, location.href);
  const res = await fetch(u.pathname + u.search, { method, body, credentials: 'same-origin' });
  if (!res.ok) { showMessage(await res.text()); return; }
  const html = await res.text();
  const finalUrl = new URL(res.url, location.href);
  swapMain(html, finalUrl.pathname + finalUrl.search, u.hash, push);
}

document.addEventListener('input', e => {
  if (e.target.id === 'q') applyFilter();
  if (e.target.dataset && e.target.dataset.colour) {
    const o = savedColours();
    o[e.target.dataset.colour] = e.target.value;
    storeColours(o);
    applyColours();
  }
});

document.addEventListener('click', e => {
  const copy = e.target.closest('.copy');
  if (copy && navigator.clipboard) { navigator.clipboard.writeText(copy.dataset.copy); return; }
  const colourReset = e.target.closest('[data-colour-reset]');
  if (colourReset) {
    const o = savedColours();
    delete o[colourReset.dataset.colourReset];
    storeColours(o);
    applyColours();
    return;
  }
  if (e.target.id === 'colour-reset-all') {
    storeColours({});
    applyColours();
    return;
  }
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
  if (e.target.closest('#nav-edit')) { document.body.classList.toggle('nav-edit'); return; }
  if (e.target.closest('#nav-reset')) {
    try { localStorage.removeItem(NAV_KEY); } catch (err) { /* ignore */ }
    orderGroups(list, JSON.parse(list.dataset.default));
  }
});
applyNavOrder();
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
"""


def _nav_group(key: str, label: str, links: str) -> str:
    """One sidebar group: its heading, Up/Down buttons (shown in reorder mode), then its links."""
    return (f"<div class='nav-sec' data-nav='{html.escape(key, quote=True)}'><h4>{label}</h4>"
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
    ]
    # (key, heading, links). Keys are stable names so a saved sidebar order still matches after a redeploy.
    groups: list[tuple[str, str, str]] = []
    for section, items in core:
        links = "".join(f"<a href='{href}' data-search>{label}</a>" for label, href in items)
        groups.append((f"core:{section}", section, links))
    groups.append(("core:COMMANDS", "COMMANDS", "<a href='/commands' data-search>All commands</a>"))
    for section, cmds in help_sections(bot).items():
        links = "".join(f"<a class='cmd' href='/command/{quote(name)}' data-search>{html.escape(name)}</a>"
                        for name, _cmd in sorted(cmds, key=lambda c: c[0]))
        groups.append((f"help:{section}", html.escape(section.upper()), links))
    groups.append(("core:ADMIN", "ADMIN", "<a href='/admin' data-search>All admin commands</a>"))
    for section, cmds in admin_sections(bot).items():
        links = "".join(f"<a class='cmd' href='/command/{quote(name)}' data-search>{html.escape(name)}</a>"
                        for name, _cmd in cmds)
        groups.append((f"admin:{section}", html.escape(section.upper()), links))
    groups.append(("core:ACCOUNT", "ACCOUNT",
                   "<a href='/appearance' data-search>Appearance</a><a href='/logout' data-search>Log out</a>"))

    nav = "".join(_nav_group(key, label, links) for key, label, links in groups)
    default_order = html.escape(json.dumps([key for key, _label, _links in groups]), quote=True)
    bar = ("<div class='nav-bar'><button class='btn ghost' id='nav-edit' type='button'>Reorder sidebar</button>"
           "<button class='btn ghost nav-tools' id='nav-reset' type='button'>Reset order</button></div>")
    html_doc = (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>{html.escape(title)}</title><style>{SHELL_CSS}</style></head><body>"
                f"<aside class='side'><div class='brand'>Currency bot</div>{bar}"
                f"<div class='nav-list' data-default='{default_order}'>{nav}</div></aside>"
                f"<main class='main'><input id='q' class='search' type='search' placeholder='Search commands, settings, members...'>"
                f"{body}</main><script src='/static/app.js'></script></body></html>")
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
                         f"<h3 class='cmdname'><a href='/command/{quote(name)}'>{html.escape(name)}</a></h3>"
                         f"<p><code>{html.escape(usage)}</code></p><p>{html.escape(about)}</p></div>")
        blocks.append(f"<section class='panel searchable' id='{section_slug(section)}'><h2>{html.escape(section)}</h2>{''.join(items)}</section>")
    body = (section_index(order) + f"<div class='head'><h1>Commands</h1><p>Every command shown in help. Use the search box to filter.</p></div>"
            + "".join(blocks))
    return _shell("Commands", body, bot)


async def overview(request: web.Request) -> web.Response:
    """Read-only server overview. Its sections can be reordered in the browser (see the layout script in APP_JS)."""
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
            + (_table(["#", "Member", "Net worth"], top_rows) if top_rows else "<p class='empty'>No accounts yet.</p>") + "</section>"
        ),
        "income": (
            "<section class='panel searchable' id='income'><h2>Role income</h2>"
            + (_table(["Role", "Amount", "Cooldown"], income_rows) if income_rows else "<p class='empty'>No role pays income.</p>") + "</section>"
        ),
        "roles": (
            "<section class='panel searchable' id='roles'><h2>Roles, house edges &amp; pet boosts</h2>"
            + (_table(["Role", "House edge", "Pet boost"], role_rows) if role_rows else "<p class='empty'>None set.</p>") + "</section>"
        ),
        "cooldowns": (
            "<section class='panel searchable' id='cooldowns'><h2>Cooldown overrides</h2>"
            + (_table(["Command", "Cooldown"], cooldown_rows) if cooldown_rows else "<p class='empty'>None set.</p>") + "</section>"
        ),
    }
    default_order = ",".join(sections)
    blocks = "".join(f"<div class='dash-sec' data-sec='{key}'>{content}</div>" for key, content in sections.items())
    body = (
        f"<div class='head'><h1>{html.escape(guild.name)}</h1>"
        "<p>Read-only overview. Changes are made with bot commands for now.</p></div>"
        "<div class='row'><button class='btn ghost' id='layout-reset' type='button'>Reset layout</button>"
        "<span class='hint' style='margin:0'>Use Up and Down on a section to move it. Saved in this browser.</span></div>"
        f"<div id='dash-sections' data-default='{default_order}'>{blocks}</div>"
    )
    return _shell("Server overview", body, bot)


async def admin_page(request: web.Request) -> web.Response:
    """Every admin command from referee help, with its usage and description. Each links to its own page."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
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


# Every colour the dashboard uses, in the order the Appearance page lists them.
COLOUR_FIELDS = [
    ("bg", "Page background"),
    ("card", "Boxes"),
    ("side", "Sidebar"),
    ("code", "Code boxes"),
    ("line", "Borders"),
    ("text", "Main text"),
    ("muted", "Secondary text"),
    ("accent", "Headings and accents"),
    ("on_accent", "Text on buttons and tags"),
    ("highlight", "Highlights and hover"),
    ("dark", "Dividers and dim tags"),
    ("ghost", "Outline button and prefix text"),
    ("copy", "Copy button"),
    ("slash", "Slash badge"),
    ("slash_line", "Slash badge border"),
    ("rule", "Table lines"),
]


async def appearance_page(request: web.Request) -> web.Response:
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
    bot = request.app["bot"]
    rows = "".join(
        "<div class='row' style='margin:8px 0'>"
        f"<label class='field'><input type='color' data-colour='{key}' "
        "style='width:72px;height:42px;padding:4px;cursor:pointer'>"
        f"<span>{html.escape(label)}</span></label>"
        f"<button class='btn ghost' type='button' data-colour-reset='{key}'>Reset</button></div>"
        for key, label in COLOUR_FIELDS
    )
    body = (
        "<div class='head'><h1>Appearance</h1><p>Pick any colour on the dashboard. Your choices are saved in this browser.</p></div>"
        "<section class='panel'><h2>Colours</h2>" + rows +
        "<div class='row' style='margin-top:12px'><button class='btn' id='colour-reset-all' type='button'>Reset all colours</button></div>"
        "<p class='hint'>Boxes, sidebar, code boxes, borders and text follow the page background unless you pick them yourself. "
        "Reset returns a colour to its default.</p>"
        "</section>"
    )
    return _shell("Appearance", body, bot)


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


def _checked_session(request: web.Request, form) -> dict | None:
    session = _admin_session(request)
    expected = session.get("csrf") if session else None
    sent = form.get("csrf")
    if not expected or not isinstance(sent, str) or not hmac.compare_digest(expected, sent):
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} changed the {cmd.qualified_name} cooldown")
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} changed the {cmd.qualified_name} bet limit")
    raise web.HTTPFound(f"/command/{quote(cmd.qualified_name)}?saved={quote(msg)}")


CUSTOM_EMOJI = re.compile(r"<a?:\w+:(\d+)>")


def _form_or_403(request, form):
    session = _checked_session(request, form)
    if session is None:
        raise web.HTTPForbidden(text="Your session expired or the form is invalid. Reload the page and try again.")
    return session


def _money_field(name: str, value, placeholder: str = "") -> str:
    v = "" if value is None else value
    return (f"<label class='field'><input name='{name}' type='number' min='1' value='{v}' placeholder='{placeholder}'>"
            "<span>coins</span></label>")


async def store_page(request: web.Request) -> web.Response:
    """Shop tab: gear item prices and the role shop. Creating new general items isn't supported by the bot yet."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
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
            f"<h3>{emoji} {html.escape(name)}</h3><p>{html.escape(category)} · price {price:,}{custom}</p>"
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

    body = (
        "<div class='head'><h1>Store</h1><p>Prices for the built-in items and the role shop. Items you create yourself need a bot update first.</p></div>"
        + (f"<div class='flash'>{html.escape(flash)}</div>" if flash else "")
        + "<section class='panel'><h2>Gear</h2>" + "".join(gear_cards) + "</section>"
        + role_form
    )
    return _shell("Store", body, bot)


async def store_item_price(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} changed the price of {name}")
    raise web.HTTPFound(f"/store?saved={quote(msg)}")


async def store_role_add(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} added {role.name} to the role shop")
    raise web.HTTPFound(f"/store?saved={quote(role.name + ' added to the shop.')}")


async def store_role_remove(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    role_id = int(request.match_info["role_id"])
    if not await bot.db.shop_remove(g, role_id):
        raise web.HTTPNotFound()
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} removed a role from the role shop")
    raise web.HTTPFound(f"/store?saved={quote('Role removed from the shop.')}")


async def pets_page(request: web.Request) -> web.Response:
    """Pets tab: custom server pets, their prices, and a form to create new ones."""
    session = _admin_session(request)
    if session is None:
        raise web.HTTPFound("/login" if _current_session(request) is None else "/")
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
            f"<h3>{emoji} {html.escape(name)}</h3><p>{html.escape(rarity)} · price {price:,}</p>"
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
        + "<section class='panel'><h2>Custom pets</h2>" + ("".join(cards) or "<p class='empty'>No custom pets yet.</p>") + "</section>"
        + create
    )
    return _shell("Pets", body, bot)


async def pets_add(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
    bot = request.app["bot"]
    g = int(os.environ["GUILD_ID"])
    from cogs.pets import custom_pets_of, find_pet, new_pet_id
    from config import MAX_CUSTOM_PETS, PETS, RARITIES
    name, emoji, rarity = (form.get("name") or "").strip(), (form.get("emoji") or "").strip(), form.get("rarity")
    guild = bot.get_guild(g)
    custom = CUSTOM_EMOJI.match(emoji)
    if custom:
        if guild is None or guild.get_emoji(int(custom.group(1))) is None:
            raise web.HTTPBadRequest(text="That server emoji isn't on this server. Use one from this server or a normal emoji.")
    elif not 1 <= len(emoji) <= 16 or " " in emoji or "<" in emoji:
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} created the custom pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(name + ' added.')}")


async def pets_price(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} changed the price of the pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(msg)}")


async def pets_delete(request: web.Request) -> web.Response:
    form = await request.post()
    session = _form_or_403(request, form)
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
    await bot.audit(g, f"Dashboard: {html.escape(session['name'])} deleted the custom pet {name}")
    raise web.HTTPFound(f"/pets?saved={quote(name + ' deleted. Anyone who owned it lost it.')}")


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
    app = web.Application(middlewares=[security_headers], client_max_size=64 * 1024)
    app["bot"] = bot
    app.router.add_get("/", home)
    app.router.add_get("/static/app.js", static_js)
    app.router.add_get("/login", login)
    app.router.add_get("/callback", callback)
    app.router.add_get("/logout", logout)
    app.router.add_get("/overview", overview)
    app.router.add_get("/commands", commands_page)
    app.router.add_get("/admin", admin_page)
    app.router.add_get("/appearance", appearance_page)
    app.router.add_get("/store", store_page)
    app.router.add_post("/store/item/{item_id}/price", store_item_price)
    app.router.add_post("/store/role/add", store_role_add)
    app.router.add_post("/store/role/{role_id}/remove", store_role_remove)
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
