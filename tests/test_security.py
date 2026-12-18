"""Security checks for the dashboard and the encrypted autosaves. Run from the project folder:

    python -m unittest tests.test_security -v

Each test starts the real dashboard against a temporary database, with a stand-in for the Discord server.
"""
import asyncio
import os
import socket
import sqlite3
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import aiohttp  # noqa: E402
import db as D  # noqa: E402
from dashboard import server as S  # noqa: E402

ADMIN, MEMBER, GUILD_ID = 42, 7, 5


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeMember:
    def __init__(self, uid, name, admin=False):
        self.id, self.display_name = uid, name
        self.guild_permissions = types.SimpleNamespace(administrator=admin)


class FakeGuild:
    id, name = GUILD_ID, "Test Server"

    def __init__(self):
        self.members = {ADMIN: FakeMember(ADMIN, "Admin", True), MEMBER: FakeMember(MEMBER, "Alice")}
        self.text_channels, self.roles = [], []

    def get_member(self, uid):
        return self.members.get(uid)

    def get_channel(self, cid):
        return None


class FakeBot:
    def __init__(self, db):
        self.db = db
        self.guild = FakeGuild()
        self.cogs = {}

    def get_guild(self, gid):
        return self.guild if gid == GUILD_ID else None

    def get_cog(self, name):
        return None

    def walk_commands(self):
        return []

    def get_command(self, name):
        return None

    async def audit(self, gid, text):
        await self.db.staff_log_add(gid, text)


class DashboardCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ.update(GUILD_ID=str(GUILD_ID), DASHBOARD_URL="https://dash.test", DISCORD_CLIENT_ID="1",
                          DISCORD_CLIENT_SECRET="secret", PORT=str(free_port()))
        S.LIMITER.hits.clear()

    def run_async(self, coro):
        return asyncio.run(coro)

    async def start(self):
        self.db = D.Database(os.path.join(self.tmp, "dash.db"))
        await self.db.connect()
        self.bot = FakeBot(self.db)
        self.runner = await S.start(self.bot)
        self.base = f"http://127.0.0.1:{os.environ['PORT']}"
        self.http = aiohttp.ClientSession()

    async def stop(self):
        await self.http.close()
        await self.runner.cleanup()
        await self.db.close()

    async def login_as(self, sid="sid-admin", csrf="csrf-ok", fresh_for=900, user=ADMIN, name="Admin"):
        now = time.time()
        await self.db.session_put(sid, user, name, csrf, now + 3600, now + fresh_for)
        return {S.SESSION_COOKIE: sid}


class TestAccess(DashboardCase):
    def test_pages_need_a_login(self):
        async def go():
            await self.start()
            try:
                r = await self.http.get(self.base + "/overview", allow_redirects=False)
                self.assertEqual(r.status, 302)
                self.assertTrue(r.headers["Location"].startswith("/login"))
            finally:
                await self.stop()
        self.run_async(go())

    def test_session_ids_are_stored_hashed(self):
        async def go():
            await self.start()
            try:
                await self.login_as("raw-session-id")
            finally:
                await self.stop()
            conn = sqlite3.connect(os.path.join(self.tmp, "dash.db"))
            stored = [row[0] for row in conn.execute("SELECT sid FROM dash_sessions")]
            conn.close()
            self.assertNotIn("raw-session-id", stored)
            self.assertTrue(all(len(sid) == 64 for sid in stored))
        self.run_async(go())

    def test_login_uses_identify_only(self):
        async def go():
            await self.start()
            try:
                r = await self.http.get(self.base + "/login", allow_redirects=False)
                location = r.headers["Location"]
                self.assertIn("scope=identify", location)
                self.assertNotIn("guilds", location)
            finally:
                await self.stop()
        self.run_async(go())


class TestChanges(DashboardCase):
    def test_wrong_csrf_is_refused(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as()
                r = await self.http.post(self.base + "/invites/reward", data={"csrf": "nope", "amount": "5"},
                                         cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 403)
                self.assertEqual(await self.db.invite_reward(GUILD_ID), 0)
            finally:
                await self.stop()
        self.run_async(go())

    def test_change_needs_a_recent_login(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as(fresh_for=-5)
                r = await self.http.post(self.base + "/invites/reward", data={"csrf": "csrf-ok", "amount": "5"},
                                         cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 403)
                self.assertIn("recent login", await r.text())
                self.assertEqual(await self.db.invite_reward(GUILD_ID), 0)
            finally:
                await self.stop()
        self.run_async(go())

    def test_change_with_recent_login_works(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as()
                r = await self.http.post(self.base + "/invites/reward", data={"csrf": "csrf-ok", "amount": "5"},
                                         cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 302)
                self.assertEqual(await self.db.invite_reward(GUILD_ID), 5)
            finally:
                await self.stop()
        self.run_async(go())

    def test_changes_are_rate_limited(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as()
                S.FORM_LIMIT = 3
                codes = []
                for _ in range(4):
                    r = await self.http.post(self.base + "/invites/reward", data={"csrf": "csrf-ok", "amount": "1"},
                                             cookies=ck, allow_redirects=False)
                    codes.append(r.status)
                self.assertEqual(codes, [302, 302, 302, 429])
            finally:
                S.FORM_LIMIT = 60
                await self.stop()
        self.run_async(go())


class TestSessions(DashboardCase):
    def test_idle_session_is_logged_out(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as()
                await self.db.session_touch("sid-admin", time.time() - S.IDLE_SECONDS - 60)
                r = await self.http.get(self.base + "/overview", cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 302)
                self.assertIsNone(await self.db.session_get("sid-admin"))
            finally:
                await self.stop()
        self.run_async(go())

    def test_background_refresh_does_not_keep_session_alive(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as()
                old = time.time() - 600
                await self.db.session_touch("sid-admin", old)
                await self.http.get(self.base + "/overview?poll=1", cookies=ck, allow_redirects=False)
                self.assertAlmostEqual((await self.db.session_get("sid-admin"))["last_seen"], old, delta=1)
                await self.http.get(self.base + "/overview", cookies=ck, allow_redirects=False)
                self.assertGreater((await self.db.session_get("sid-admin"))["last_seen"], old + 500)
            finally:
                await self.stop()
        self.run_async(go())

    def test_log_out_everywhere(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as("sid-one")
                await self.login_as("sid-two")
                r = await self.http.post(self.base + "/logout-everywhere", data={"csrf": "csrf-ok"},
                                         cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 302)
                self.assertIsNone(await self.db.session_get("sid-one"))
                self.assertIsNone(await self.db.session_get("sid-two"))
            finally:
                await self.stop()
        self.run_async(go())

    def test_losing_admin_ends_sessions(self):
        async def go():
            await self.start()
            try:
                ck = await self.login_as("sid-member", user=MEMBER, name="Alice")
                r = await self.http.get(self.base + "/overview", cookies=ck, allow_redirects=False)
                self.assertEqual(r.status, 302)
                self.assertIsNone(await self.db.session_get("sid-member"))
            finally:
                await self.stop()
        self.run_async(go())


class TestRateLimits(DashboardCase):
    def test_login_attempts_are_limited(self):
        async def go():
            await self.start()
            try:
                statuses = []
                for _ in range(S.LOGIN_LIMIT + 1):
                    r = await self.http.get(self.base + "/login", allow_redirects=False)
                    statuses.append(r.status)
                self.assertEqual(statuses[:S.LOGIN_LIMIT], [302] * S.LOGIN_LIMIT)
                self.assertEqual(statuses[-1], 429)
            finally:
                await self.stop()
        self.run_async(go())

    def test_limiter_counts_per_key(self):
        limiter = S._Limiter()
        self.assertTrue(limiter.allow("a", 2, 60))
        self.assertTrue(limiter.allow("a", 2, 60))
        self.assertFalse(limiter.allow("a", 2, 60))
        self.assertTrue(limiter.allow("b", 2, 60))

    def test_forwarded_address_uses_last_entry(self):
        request = types.SimpleNamespace(headers={"X-Forwarded-For": "6.6.6.6, 203.0.113.9"}, remote="10.0.0.1")
        self.assertEqual(S._client_ip(request), "203.0.113.9")


class TestEncryptedSaves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_key = os.environ.get("BACKUP_KEY")

    def tearDown(self):
        if self.old_key is None:
            os.environ.pop("BACKUP_KEY", None)
        else:
            os.environ["BACKUP_KEY"] = self.old_key

    def make_saver(self):
        from cogs.autosave import Autosave
        saver = Autosave.__new__(Autosave)
        saver.folder = self.tmp
        return saver

    def test_save_is_encrypted_and_reads_back(self):
        from cryptography.fernet import Fernet
        from cogs.autosave import ENCRYPTED_MARK
        os.environ["BACKUP_KEY"] = Fernet.generate_key().decode()
        saver = self.make_saver()
        tables = {"5": {"users": [{"guild_id": 5, "user_id": 7, "balance": 1234}]}}
        import datetime
        saver.write_file(5, tables, datetime.datetime.now(datetime.timezone.utc))
        with open(saver.path_for(5), "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(ENCRYPTED_MARK))
        self.assertNotIn(b"1234", raw)
        self.assertEqual(saver.read_file(5)["tables"], tables)

    def test_wrong_key_cannot_read(self):
        from cryptography.fernet import Fernet
        os.environ["BACKUP_KEY"] = Fernet.generate_key().decode()
        saver = self.make_saver()
        import datetime
        saver.write_file(5, {"x": 1}, datetime.datetime.now(datetime.timezone.utc))
        os.environ["BACKUP_KEY"] = Fernet.generate_key().decode()
        self.assertIsNone(saver.read_file(5))

    def test_plain_save_still_reads_without_a_key(self):
        os.environ.pop("BACKUP_KEY", None)
        saver = self.make_saver()
        import datetime
        saver.write_file(5, {"x": 1}, datetime.datetime.now(datetime.timezone.utc))
        self.assertEqual(saver.read_file(5)["tables"], {"x": 1})


if __name__ == "__main__":
    unittest.main()
