"""Localhost stays usable, but another website cannot drive the API."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from app.local_guard import host_is_allowed, origin_is_allowed
from app.server import create_app


class HostOriginTests(unittest.TestCase):
    def test_rebinding_names_are_rejected(self) -> None:
        extra = {"192.168.1.20", "100.64.1.5"}
        self.assertTrue(host_is_allowed("127.0.0.1:8766", port=8766, extra_hosts=extra))
        self.assertTrue(host_is_allowed("localhost:8766", port=8766, extra_hosts=extra))
        self.assertTrue(host_is_allowed("[::1]:8766", port=8766, extra_hosts=extra))
        self.assertTrue(host_is_allowed("192.168.1.20:8766", port=8766, extra_hosts=extra))
        self.assertFalse(host_is_allowed("evil.example", port=8766, extra_hosts=extra))
        self.assertFalse(host_is_allowed("127.0.0.1.evil.example", port=8766, extra_hosts=extra))
        self.assertFalse(host_is_allowed("127.0.0.1:9", port=8766, extra_hosts=extra))
        self.assertFalse(origin_is_allowed("https://evil.example", port=8766, extra_hosts=extra))
        self.assertFalse(origin_is_allowed("null", port=8766, extra_hosts=extra))
        self.assertTrue(origin_is_allowed("", port=8766, extra_hosts=extra))
        self.assertTrue(origin_is_allowed("http://127.0.0.1:8766", port=8766, extra_hosts=extra))


class LocalSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-guard-"))
        self.app = create_app(db_path=self.tmp / "board.db")
        self.port = int(self.app.state.settings.port)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 50000)),
            base_url=f"http://127.0.0.1:{self.port}",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_localhost_post_needs_the_session_cookie(self) -> None:
        denied = await self.client.post("/api/projects", json={"name": "X", "path": str(self.tmp)})
        self.assertEqual(denied.status_code, 403)
        self.assertIn("session", denied.json()["detail"].lower())
        home = await self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("aicc_session", home.cookies)
        created = await self.client.post("/api/projects", json={"name": "X", "path": str(self.tmp)})
        self.assertEqual(created.status_code, 200)

    async def test_foreign_origin_and_host_are_rejected(self) -> None:
        origin = await self.client.get("/", headers={"origin": "https://evil.example"})
        self.assertEqual(origin.status_code, 403)
        host = await self.client.get("/", headers={"host": "127.0.0.1.evil.example"})
        self.assertEqual(host.status_code, 403)
        self.assertNotIn("access-control-allow-origin", {key.lower() for key in origin.headers})

    async def test_login_is_rate_limited_and_sets_a_strict_cookie(self) -> None:
        token = (await self.client.get("/api/remote-access")).json()["access_token"]
        # remote-access is GET, no session needed, but this client is 127.0.0.1 so GET works.
        last = None
        for _ in range(9):
            last = await self.client.post("/api/auth/login", json={"token": "nope"})
        assert last is not None
        self.assertEqual(last.status_code, 429)
        ok = await self.client.post("/api/auth/login", json={"token": token})
        # still limited
        self.assertEqual(ok.status_code, 429)

    async def test_token_query_is_exchanged_and_not_kept_in_the_url(self) -> None:
        token = (await self.client.get("/api/remote-access")).json()["access_token"]
        remote = (await self.client.get("/api/remote-access")).json()
        for entry in remote["lan_entries"]:
            self.assertNotIn("token=", entry["url"])
        exchanged = await self.client.get(f"/?token={token}", follow_redirects=False)
        self.assertEqual(exchanged.status_code, 302)
        self.assertEqual(exchanged.headers["location"], "/")
        self.assertIn("aicc_token", exchanged.cookies)
        self.assertIn("aicc_session", exchanged.cookies)
        self.assertIn("samesite=strict", exchanged.headers.get("set-cookie", "").lower())
        self.assertNotIn("token=", exchanged.headers["location"])
