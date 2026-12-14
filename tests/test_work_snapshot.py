"""Snapshots stay bounded and off the request thread."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx

from app.server import create_app
from app.work_snapshot import MAX_SNAPSHOT_FILES, take_snapshot


def _git(cwd: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=cwd, stdout=subprocess.DEVNULL)


class SnapshotBoundsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-snap-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cache_dirs_are_not_loaded(self) -> None:
        folder = self.tmp / "app"
        folder.mkdir()
        (folder / "keep.txt").write_text("keep\n", encoding="utf-8")
        storage = folder / "storage"
        storage.mkdir()
        (storage / "secret.txt").write_text("secret\n", encoding="utf-8")
        worktrees = folder / ".worktrees"
        worktrees.mkdir()
        (worktrees / "other.txt").write_text("other\n", encoding="utf-8")

        shot = take_snapshot([str(folder)])
        self.assertTrue(shot.available)
        self.assertEqual(shot.mode, "files")
        self.assertEqual(shot.file_count, 1)
        joined = "\n".join(shot.files)
        self.assertIn("keep.txt", joined)
        self.assertNotIn("storage", joined)
        self.assertNotIn(".worktrees", joined)
        (storage / "secret.txt").write_text("changed\n", encoding="utf-8")
        shot.restore()
        self.assertEqual((storage / "secret.txt").read_text(encoding="utf-8"), "changed\n")
        self.assertEqual((folder / "keep.txt").read_text(encoding="utf-8"), "keep\n")

    def test_over_the_file_cap_skips_revert(self) -> None:
        folder = self.tmp / "wide"
        folder.mkdir()
        for index in range(6):
            (folder / f"f{index}.txt").write_text("x\n", encoding="utf-8")
        with patch("app.work_snapshot.MAX_SNAPSHOT_FILES", 3):
            shot = take_snapshot([str(folder)])
        self.assertFalse(shot.available)
        self.assertEqual(shot.files, {})
        self.assertIn("Automatic revert is not available", shot.warning)
        self.assertIn(str(3), shot.warning)

    def test_over_the_byte_cap_skips_revert(self) -> None:
        folder = self.tmp / "heavy"
        folder.mkdir()
        (folder / "a.txt").write_bytes(b"a" * 40)
        (folder / "b.txt").write_bytes(b"b" * 40)
        with patch("app.work_snapshot.MAX_SNAPSHOT_BYTES", 50):
            shot = take_snapshot([str(folder)])
        self.assertFalse(shot.available)
        self.assertEqual(shot.files, {})
        self.assertIn("Automatic revert is not available", shot.warning)

    def test_git_snapshot_restores_user_edits_and_drops_new_files(self) -> None:
        root = self.tmp / "repo"
        root.mkdir()
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "test@example.com")
        _git(root, "config", "user.name", "Test")
        (root / "app.txt").write_text("v1\n", encoding="utf-8")
        (root / "storage").mkdir()
        (root / "storage" / "cache.txt").write_text("cache\n", encoding="utf-8")
        _git(root, "add", "app.txt")
        _git(root, "commit", "-m", "one")
        (root / "app.txt").write_text("user\n", encoding="utf-8")
        (root / "note.txt").write_text("old note\n", encoding="utf-8")

        shot = take_snapshot([str(root)])
        self.assertTrue(shot.available)
        self.assertEqual(shot.mode, "git")
        self.assertNotIn("storage/cache.txt", shot.untracked)
        self.assertNotIn("storage/cache.txt", shot.files)

        (root / "app.txt").write_text("agent\n", encoding="utf-8")
        (root / "note.txt").write_text("new note\n", encoding="utf-8")
        (root / "created.txt").write_text("new\n", encoding="utf-8")
        (root / "storage" / "cache.txt").write_text("agent-cache\n", encoding="utf-8")
        diff = shot.unified_diff()
        self.assertIn("user", diff)
        self.assertIn("agent", diff)
        self.assertIn("new note", diff)
        self.assertIn("created.txt", diff)
        self.assertNotIn("v1", diff)

        shot.restore()
        self.assertEqual((root / "app.txt").read_text(encoding="utf-8"), "user\n")
        self.assertEqual((root / "note.txt").read_text(encoding="utf-8"), "old note\n")
        self.assertFalse((root / "created.txt").exists())
        self.assertEqual((root / "storage" / "cache.txt").read_text(encoding="utf-8"), "agent-cache\n")

    def test_ignored_folder_inside_an_outer_repo_is_still_snapshotted(self) -> None:
        folder = Path(__file__).resolve().parent.parent / "data" / f"_snap_ignored_{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True)
        try:
            (folder / "note.txt").write_text("before\n", encoding="utf-8")
            shot = take_snapshot([str(folder)])
            self.assertEqual(shot.mode, "files")
            self.assertTrue(shot.available)
            (folder / "note.txt").write_text("after\n", encoding="utf-8")
            (folder / "extra.txt").write_text("new\n", encoding="utf-8")
            self.assertIn("after", shot.unified_diff())
            shot.restore()
            self.assertEqual((folder / "note.txt").read_text(encoding="utf-8"), "before\n")
            self.assertFalse((folder / "extra.txt").exists())
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_failed_git_status_does_not_read_the_work_tree(self) -> None:
        root = self.tmp / "broken-git"
        root.mkdir()
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "test@example.com")
        _git(root, "config", "user.name", "Test")
        (root / "app.txt").write_text("v1\n", encoding="utf-8")
        _git(root, "add", "app.txt")
        _git(root, "commit", "-m", "one")
        (root / "huge.txt").write_bytes(b"h" * 200_000)

        def broken(*_args, **_kwargs):
            raise subprocess.CalledProcessError(128, "git")

        with patch("app.work_snapshot._git_status", broken):
            shot = take_snapshot([str(root)])
        self.assertFalse(shot.available)
        self.assertEqual(shot.files, {})
        self.assertIn("Git status could not be read", shot.warning)
        self.assertIn("last commit", shot.warning)

    def test_untracked_bytes_do_not_drop_tracked_revert(self) -> None:
        root = self.tmp / "dirty-git"
        root.mkdir()
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "test@example.com")
        _git(root, "config", "user.name", "Test")
        (root / "app.txt").write_text("v1\n", encoding="utf-8")
        _git(root, "add", "app.txt")
        _git(root, "commit", "-m", "one")
        (root / "app.txt").write_text("user\n", encoding="utf-8")
        (root / "blob.txt").write_bytes(b"u" * 80)
        with patch("app.work_snapshot.MAX_SNAPSHOT_BYTES", 40):
            shot = take_snapshot([str(root)])
        self.assertTrue(shot.available)
        self.assertEqual(shot.mode, "git")
        self.assertIn("untracked", shot.warning.lower())
        self.assertIn("last commit", shot.warning)
        (root / "app.txt").write_text("agent\n", encoding="utf-8")
        (root / "created.txt").write_text("new\n", encoding="utf-8")
        shot.restore()
        self.assertEqual((root / "app.txt").read_text(encoding="utf-8"), "user\n")
        self.assertFalse((root / "created.txt").exists())

    def test_git_status_timeout_skips_the_snapshot(self) -> None:
        root = self.tmp / "slow-git"
        root.mkdir()
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "test@example.com")
        _git(root, "config", "user.name", "Test")
        (root / "app.txt").write_text("v1\n", encoding="utf-8")
        _git(root, "add", "app.txt")
        _git(root, "commit", "-m", "one")

        def timed_out(*_args, **_kwargs):
            raise subprocess.TimeoutExpired(cmd="git", timeout=20)

        with patch("app.work_snapshot._git_status", timed_out):
            shot = take_snapshot([str(root)])
        self.assertFalse(shot.available)
        self.assertIn("Automatic revert is not available", shot.warning)
        self.assertLessEqual(MAX_SNAPSHOT_FILES, 8000)


class AskSnapshotStaysResponsiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-live-snap-"))
        self.folder = self.tmp / "large"
        self.folder.mkdir()
        (self.folder / "storage").mkdir()
        (self.folder / "storage" / "secret.txt").write_text("secret\n", encoding="utf-8")
        (self.folder / ".worktrees").mkdir()
        (self.folder / ".worktrees" / "skip.txt").write_text("skip\n", encoding="utf-8")
        for index in range(2500):
            (self.folder / f"f{index:04d}.txt").write_text("a", encoding="utf-8")
        self.script = self.tmp / "touch_once.py"
        self.script.write_text(
            "from pathlib import Path\nPath('hello.txt').write_text('new\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )
        self.db_file = self.tmp / "board.db"
        self.app = create_app(db_path=self.db_file)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.probe = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.probe.aclose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_api_answers_during_ask_mode_snapshot(self) -> None:
        import asyncio
        from pathlib import Path as PathCls

        project = (
            await self.client.post("/api/projects", json={"name": "Large", "path": str(self.folder)})
        ).json()
        agent = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Touch",
                    "engine": "custom_cli",
                    "permission_mode": "ask_approval",
                    "cli_command": f'"{sys.executable}" "{self.script}"',
                },
            )
        ).json()
        task = (
            await self.client.post(
                "/api/tasks",
                json={
                    "project_id": project["id"],
                    "title": "Touch a file",
                    "agent_id": agent["id"],
                    "permission_mode": "ask_approval",
                    "work_dirs": [str(self.folder)],
                    "auto_run": False,
                },
            )
        ).json()
        started = await self.client.post(f"/api/tasks/{task['id']}/run", json={"prompt": "edit the folder"})
        self.assertEqual(started.status_code, 200)

        approval_id = ""
        for _ in range(50):
            detail = (await self.client.get(f"/api/tasks/{task['id']}/detail")).json()
            pending = [item for item in detail["approvals"] if item["status"] == "pending"]
            if pending:
                approval_id = pending[0]["id"]
                break
            await asyncio.sleep(0.05)
        self.assertTrue(approval_id)

        real_read = PathCls.read_bytes
        state = {"on": False, "reads": 0}
        folder = os.path.normcase(str(self.folder.resolve()))

        def slow_read(path_obj):
            if state["on"]:
                try:
                    resolved = os.path.normcase(str(PathCls(path_obj).resolve()))
                except OSError:
                    resolved = ""
                if resolved.startswith(folder + os.sep):
                    state["reads"] += 1
                    if state["reads"] <= 80:
                        time.sleep(0.012)
            return real_read(path_obj)

        async def sample_api():
            samples: list[float] = []
            deadline = time.perf_counter() + 0.85
            while time.perf_counter() < deadline:
                started_at = time.perf_counter()
                page = await self.probe.get("/")
                detail = await self.probe.get(f"/api/tasks/{task['id']}/detail")
                projects = await self.probe.get("/api/projects")
                self.assertEqual(page.status_code, 200)
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(projects.status_code, 200)
                samples.append(time.perf_counter() - started_at)
                await asyncio.sleep(0.02)
            return samples

        with patch.object(PathCls, "read_bytes", slow_read):
            state["on"] = True
            watcher = asyncio.create_task(sample_api())
            await asyncio.sleep(0.05)
            resolved = await self.client.post(
                f"/api/approvals/{approval_id}/resolve",
                json={"approved": True, "note": ""},
            )
            self.assertEqual(resolved.status_code, 200)
            samples = await watcher
            state["on"] = False

        self.assertGreaterEqual(len(samples), 3)
        self.assertLess(max(samples), 0.45, samples)
        self.assertGreaterEqual(state["reads"], 40)

        for _ in range(80):
            detail = (await self.client.get(f"/api/tasks/{task['id']}/detail")).json()
            pending = [item for item in detail["approvals"] if item["status"] == "pending"]
            if pending:
                await self.client.post(
                    f"/api/approvals/{pending[0]['id']}/resolve",
                    json={"approved": False, "note": "revert"},
                )
                break
            if detail["task"]["status"] not in ("in_progress", "waiting_approval"):
                break
            await asyncio.sleep(0.05)
        for _ in range(40):
            detail = (await self.client.get(f"/api/tasks/{task['id']}/detail")).json()
            if detail["task"]["status"] not in ("in_progress", "waiting_approval"):
                break
            await asyncio.sleep(0.05)
        self.assertEqual((self.folder / "storage" / "secret.txt").read_text(encoding="utf-8"), "secret\n")
