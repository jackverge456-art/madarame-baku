"""Web dashboard, step 1: Discord login and an admin check. Runs inside the bot's process.

Sessions are kept in memory, so a redeploy logs everyone out (they just log in again).
"""
import logging
import os
import secrets
import time
from urllib.parse import urlencode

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
                              '<p><a href="/logout">Log out</a></p>')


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
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    logging.info("Dashboard listening on port %s", port)
    return runner
