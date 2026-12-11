"""Missing project folders can be pointed at a new path, and work folders move with them."""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

import httpx

from app.relocate import client_may_open_folder_dialog, rebase_path
from app.server import create_app

ROOT = Path(__file__).resolve().parent.parent


class RebasePathTests(unittest.TestCase):
    def test_windows_and_relative_paths(self) -> None:
        old = r"D:\Herd\youtube"
        new = r"D:\Work\yt"
        self.assertEqual(rebase_path(old, new, r"D:\Herd\youtube"), new)
        self.assertEqual(rebase_path(old, new, r"D:/Herd/youtube/src"), r"D:\Work\yt\src")
        self.assertEqual(rebase_path(old, new, r"d:\herd\youtube\SEO"), r"D:\Work\yt\SEO")
        self.assertIsNone(rebase_path(old, new, "src"))
        self.assertIsNone(rebase_path(old, new, r"D:\Other\app"))

    def test_posix_paths(self) -> None:
        self.assertEqual(rebase_path("/data/old", "/data/new", "/data/old/lib"), "/data/new/lib")
        self.assertIsNone(rebase_path("/data/old", "/data/new", "notes"))

    def test_loopback_may_open_the_dialog(self) -> None:
        self.assertTrue(client_may_open_folder_dialog("127.0.0.1"))
        self.assertFalse(client_may_open_folder_dialog("192.168.1.20"))


class RelocateApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = ROOT / "data" / f"_test_relocate_{id(self):x}"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        self.old = self.tmp / "youtube"
        self.moved = self.tmp / "youtube-renamed"
        (self.old / "src").mkdir(parents=True)
        (self.old / "docs").mkdir()
        (self.tmp / "elsewhere").mkdir()
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.lan = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("192.168.1.33", 4400)),
            base_url="http://testserver",
        )
        created = await self.client.post(
            "/api/projects",
            json={"name": "YouTube", "path": str(self.old), "extra_dirs": [str(self.old / "docs"), str(self.tmp / "elsewhere")]},
        )
        self.assertEqual(created.status_code, 200)
        self.project = created.json()
        self.assertFalse(self.project["folder_missing"])

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.lan.aclose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_missing_folder_is_reported_and_path_rewrite_keeps_outside_paths(self) -> None:
        task = await self.client.post(
            "/api/tasks",
            json={
                "project_id": self.project["id"],
                "title": "Keep the pages",
                "work_dirs": [str(self.old / "src"), "notes"],
                "auto_run": False,
            },
        )
        self.assertEqual(task.status_code, 200)
        agent = await self.client.post(
            "/api/agents",
            json={
                "name": "Mover",
                "engine": "codex",
                "work_dirs": [str(self.old / "src"), str(self.tmp / "elsewhere")],
            },
        )
        self.assertEqual(agent.status_code, 200)

        self.old.rename(self.moved)
        listed = (await self.client.get("/api/projects")).json()
        current = next(item for item in listed if item["id"] == self.project["id"])
        self.assertTrue(current["folder_missing"])

        git_info = (await self.client.get(f"/api/projects/{self.project['id']}/git")).json()
        self.assertTrue(git_info["folder_missing"])
        self.assertIn(str(self.old), git_info["error"])

        hints = (await self.client.get(f"/api/projects/{self.project['id']}/folder-suggestions")).json()
        self.assertTrue(any(item["path"] == str(self.moved) for item in hints["suggestions"]))

        missing = await self.client.post("/api/projects/relocate-nope", json={"path": str(self.moved)})
        self.assertIn(missing.status_code, (404, 405))

        bad_file = self.tmp / "not-a-dir.txt"
        bad_file.write_text("x", encoding="utf-8")
        rejected_file = await self.client.post(
            f"/api/projects/{self.project['id']}/relocate",
            json={"path": str(bad_file), "apply": False},
        )
        self.assertEqual(rejected_file.status_code, 400)
        missing_path = await self.client.post(
            f"/api/projects/{self.project['id']}/relocate",
            json={"path": str(self.tmp / "no-such"), "apply": True},
        )
        self.assertEqual(missing_path.status_code, 400)

        preview = await self.client.post(
            f"/api/projects/{self.project['id']}/relocate",
            json={"path": str(self.moved), "apply": False},
        )
        self.assertEqual(preview.status_code, 200)
        body = preview.json()
        self.assertGreaterEqual(body["update_count"], 3)
        self.assertFalse(body["apply"])

        applied = await self.client.post(
            f"/api/projects/{self.project['id']}/relocate",
            json={"path": str(self.moved), "apply": True},
        )
        self.assertEqual(applied.status_code, 200)
        project = applied.json()["project"]
        self.assertEqual(project["path"], str(self.moved))
        self.assertFalse(project["folder_missing"])
        self.assertIn(str(self.moved / "docs"), project["extra_dirs"])
        self.assertIn(str(self.tmp / "elsewhere"), project["extra_dirs"])

        tasks = (await self.client.get("/api/tasks", params={"project_id": self.project["id"]})).json()
        self.assertEqual(tasks[0]["work_dirs"], [str(self.moved / "src"), "notes"])
        agents = (await self.client.get("/api/agents")).json()
        mover = next(item for item in agents if item["id"] == agent.json()["id"])
        self.assertEqual(mover["work_dirs"][0], str(self.moved / "src"))
        self.assertEqual(mover["work_dirs"][1], str(self.tmp / "elsewhere"))
        self.assertIn("AICC:managed:start", (self.moved / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertTrue((self.moved / "CLAUDE.md").is_file())

        run = await self.client.post(
            "/api/tasks",
            json={"project_id": self.project["id"], "title": "after", "auto_run": False},
        )
        self.moved.rename(self.tmp / "gone-again")
        started = await self.client.post(f"/api/tasks/{run.json()['id']}/run", json={"prompt": "go", "agent_id": mover["id"]})
        self.assertEqual(started.status_code, 409)
        self.assertEqual(started.json()["detail"]["code"], "folder_missing")

    async def test_remote_client_cannot_open_the_folder_dialog(self) -> None:
        self.assertEqual((await self.lan.post("/api/fs/pick-folder")).status_code, 401)
        token = (await self.client.get("/api/remote-access")).json()["access_token"]
        denied = await self.lan.post("/api/fs/pick-folder", headers={"x-aicc-token": token})
        self.assertEqual(denied.status_code, 403)
        script = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Choose another folder", script)
        self.assertIn("folder_missing", script)


if __name__ == "__main__":
    unittest.main()
