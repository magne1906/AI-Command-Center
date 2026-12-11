"""Update checks: version order, git fast-forward, dirty and diverged refusals, zip safety."""

from __future__ import annotations

import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path

import httpx

from app.database import Database
from app.runners.manager import ActiveRun
from app.server import create_app
from app.updater import UpdateError, compare_versions, query_github
from app.version import VERSION

ROOT = Path(__file__).resolve().parent.parent


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _init_origin(path: Path) -> None:
    path.mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "app").mkdir()
    (path / "app" / "version.py").write_text('VERSION = "1.0.0"\n', encoding="utf-8")
    (path / "main.py").write_text("print('v1')\n", encoding="utf-8")
    (path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "first")


def _clone(origin: Path, dest: Path) -> None:
    _git(origin.parent, "clone", str(origin), dest.name)
    _git(dest, "config", "user.email", "test@example.com")
    _git(dest, "config", "user.name", "Test")


class VersionTests(unittest.TestCase):
    def test_compare_versions(self) -> None:
        self.assertEqual(compare_versions("1.2.0", "1.1.9"), 1)
        self.assertEqual(compare_versions("1.2", "1.2.0"), 0)
        self.assertEqual(compare_versions("v1.0.0", "1.0.1"), -1)
        self.assertEqual(compare_versions("1.10.0", "1.9.0"), 1)
        self.assertTrue(VERSION)

    def test_github_auth_and_network_errors(self) -> None:
        def denied(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"message": "bad credentials"})

        with httpx.Client(transport=httpx.MockTransport(denied)) as client:
            with self.assertRaises(UpdateError) as caught:
                query_github(client, "magne1906/AI-Command-Center", "main", "secret")
        self.assertEqual(caught.exception.code, "auth")
        self.assertIn("401", str(caught.exception))

        def offline(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with httpx.Client(transport=httpx.MockTransport(offline)) as client:
            with self.assertRaises(UpdateError) as caught_net:
                query_github(client, "magne1906/AI-Command-Center", "main", "")
        self.assertEqual(caught_net.exception.code, "network")


class GitUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = ROOT / "data" / f"_test_upd_{id(self):x}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.origin = self.tmp / "origin"
        self.clone = self.tmp / "install"
        _init_origin(self.origin)
        _clone(self.origin, self.clone)
        self.db_file = self.tmp / "board.db"
        self.app = create_app(db_path=self.db_file)
        self.app.state.update_root = self.clone
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_fast_forward_and_keeps_untracked_files(self) -> None:
        (self.origin / "main.py").write_text("print('v2')\n", encoding="utf-8")
        _git(self.origin, "add", "main.py")
        _git(self.origin, "commit", "-m", "second subject")
        (self.clone / "notes.txt").write_text("keep me\n", encoding="utf-8")

        checked = await self.client.post("/api/updates/check")
        self.assertEqual(checked.status_code, 200)
        body = checked.json()
        self.assertEqual(body["code"], "available")
        self.assertIn("second subject", body["changelog"])

        installed = await self.client.post("/api/updates/install", json={"restart": False})
        self.assertEqual(installed.status_code, 200)
        self.assertEqual((self.clone / "main.py").read_text(encoding="utf-8"), "print('v2')\n")
        self.assertEqual((self.clone / "notes.txt").read_text(encoding="utf-8"), "keep me\n")
        self.assertIn("second subject", installed.json()["notice"]["changelog"])

    async def test_dirty_tree_is_refused(self) -> None:
        (self.origin / "main.py").write_text("print('v2')\n", encoding="utf-8")
        _git(self.origin, "commit", "-am", "remote edit")
        (self.clone / "main.py").write_text("local edit\n", encoding="utf-8")

        checked = (await self.client.post("/api/updates/check")).json()
        self.assertEqual(checked["code"], "dirty")
        self.assertTrue(checked["available"])
        refused = await self.client.post("/api/updates/install", json={"restart": False})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("uncommitted", refused.json()["detail"].lower())
        self.assertEqual((self.clone / "main.py").read_text(encoding="utf-8"), "local edit\n")

    async def test_diverged_history_is_refused(self) -> None:
        (self.clone / "main.py").write_text("local\n", encoding="utf-8")
        _git(self.clone, "commit", "-am", "local only")
        (self.origin / "main.py").write_text("remote\n", encoding="utf-8")
        _git(self.origin, "commit", "-am", "remote only")

        checked = (await self.client.post("/api/updates/check")).json()
        self.assertEqual(checked["code"], "diverged")
        refused = await self.client.post("/api/updates/install", json={"restart": False})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("diverged", refused.json()["detail"].lower())
        self.assertEqual((self.clone / "main.py").read_text(encoding="utf-8"), "local\n")

    async def test_running_task_blocks_install(self) -> None:
        self.app.state.manager._active_runs["task-1"] = ActiveRun(run_id="run-1", task_id="task-1", engine="qwen")
        refused = await self.client.post("/api/updates/install", json={"restart": False})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("running", refused.json()["detail"].lower())


class ZipUpdateTests(unittest.TestCase):
    def test_zip_replaces_app_files_and_leaves_data(self) -> None:
        tmp = ROOT / "data" / "_test_zip_upd"
        if tmp.exists():
            shutil.rmtree(tmp)
        root = tmp / "install"
        (root / "app").mkdir(parents=True)
        (root / "main.py").write_text("old\n", encoding="utf-8")
        (root / "app" / "version.py").write_text('VERSION = "1.0.0"\n', encoding="utf-8")
        (root / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        data = root / "data"
        data.mkdir()
        (data / "command_center.db").write_text("SECRET-DB", encoding="utf-8")
        skill = data / "library" / "skills" / "mine"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("USER SKILL", encoding="utf-8")

        bundle = tmp / "bundle"
        (bundle / "app").mkdir(parents=True)
        (bundle / "main.py").write_text("new\n", encoding="utf-8")
        (bundle / "app" / "version.py").write_text('VERSION = "1.2.0"\n', encoding="utf-8")
        (bundle / "requirements.txt").write_text("fastapi\nhttpx\n", encoding="utf-8")
        evil = bundle / "data"
        evil.mkdir()
        (evil / "command_center.db").write_text("EVIL", encoding="utf-8")
        (evil / "library" / "skills" / "mine").mkdir(parents=True)
        (evil / "library" / "skills" / "mine" / "SKILL.md").write_text("EVIL SKILL", encoding="utf-8")
        archive = tmp / "update.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            for path in bundle.rglob("*"):
                if path.is_file():
                    handle.write(path, Path("pkg") / path.relative_to(bundle))

        db = Database(data / "board.db")
        pending = data / "updates"
        pending.mkdir(parents=True, exist_ok=True)
        (pending / "pending.zip").write_bytes(archive.read_bytes())
        (pending / "pending.json").write_text(
            '{"version": "1.2.0", "commit": "abc", "changelog": ["zip note"]}',
            encoding="utf-8",
        )
        from app.updater import install_update

        try:
            result = install_update(db, root, busy=False, run_pip=False, restart=False)
            self.assertEqual((root / "main.py").read_text(encoding="utf-8"), "new\n")
            self.assertIn("1.2.0", (root / "app" / "version.py").read_text(encoding="utf-8"))
            self.assertEqual((data / "command_center.db").read_text(encoding="utf-8"), "SECRET-DB")
            self.assertEqual((skill / "SKILL.md").read_text(encoding="utf-8"), "USER SKILL")
            self.assertEqual((root / "data" / "updates" / "backup" / "main.py").read_text(encoding="utf-8"), "old\n")
            self.assertIn("zip note", result["notice"]["changelog"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class UpdateAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = ROOT / "data" / f"_test_upd_access_{id(self):x}"
        self.tmp.mkdir(parents=True)
        self.app = create_app(db_path=self.tmp / "board.db")
        self.local = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.lan = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("192.168.1.40", 4400)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.local.aclose()
        await self.lan.aclose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_updates_endpoint_requires_the_access_key_off_localhost(self) -> None:
        self.assertEqual((await self.lan.get("/api/updates")).status_code, 401)
        page = await self.local.get("/")
        self.assertIn("Check for updates", page.text)
        status = await self.local.get("/api/updates")
        self.assertEqual(status.status_code, 200)
        self.assertTrue(status.json()["auto_check"])
        self.assertFalse(status.json()["auto_install"])


if __name__ == "__main__":
    unittest.main()
