"""Git worktrees isolate write runs and merge back only when asked."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

from app.server import create_app
from app.worktrees import choose_worktree_dir, remove_task_worktree


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _init_repo(folder: Path) -> None:
    _git(folder, "init", "-b", "main")
    _git(folder, "config", "user.email", "test@example.com")
    _git(folder, "config", "user.name", "Test")
    (folder / "readme.txt").write_text("base\n", encoding="utf-8")
    _git(folder, "add", "readme.txt")
    _git(folder, "commit", "-m", "init")


class WorktreePathTests(unittest.TestCase):
    def test_long_windows_paths_leave_the_project(self) -> None:
        repo = Path("C:/") / ("p" * 180)
        data = Path("D:/board/data")
        chosen = choose_worktree_dir(repo, "task-abcdef12", data)
        self.assertEqual(chosen, data / "worktrees" / "task-abcdef12")

    def test_short_paths_stay_inside_the_project(self) -> None:
        repo = Path("/tmp/app")
        chosen = choose_worktree_dir(repo, "task-abcdef12", Path("/tmp/data"))
        self.assertEqual(chosen, repo / ".aicc" / "worktrees" / "task-abcdef12")

    def test_missing_worktree_still_deletes_the_branch(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "repo"
        folder.mkdir()
        _init_repo(folder)
        _git(folder, "branch", "aicc/task-old")
        result = remove_task_worktree(folder, str(folder / "missing-worktree"), "aicc/task-old")
        self.assertEqual(result["ok"], "1")
        listed = subprocess.run(["git", "branch"], cwd=folder, check=True, capture_output=True, text=True)
        self.assertNotIn("aicc/task-old", listed.stdout)


class WorktreeApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-wt-"))
        self.repo = self.tmp / "repo"
        self.plain = self.tmp / "plain"
        self.repo.mkdir()
        self.plain.mkdir()
        _init_repo(self.repo)
        self.script = self.tmp / "write_run.py"
        self.script.write_text(
            "from pathlib import Path\nPath('agent.txt').write_text('from-agent\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )
        self.sleep_script = self.tmp / "sleep_run.py"
        self.sleep_script.write_text("import time\ntime.sleep(2)\n", encoding="utf-8")
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        created = await self.client.post("/api/projects", json={"name": "Repo", "path": str(self.repo)})
        self.project = created.json()
        self.assertFalse(self.project["use_worktrees"])
        turned = await self.client.patch(
            f"/api/projects/{self.project['id']}",
            json={"use_worktrees": True, "publish_guides": False},
        )
        self.assertEqual(turned.status_code, 200)
        self.assertTrue(turned.json()["use_worktrees"])
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            (self.repo / name).unlink(missing_ok=True)
        rules = self.repo / ".cursor"
        if rules.exists():
            import shutil

            shutil.rmtree(rules, ignore_errors=True)
        pointer = self.repo / ".aicc"
        if pointer.exists():
            import shutil

            shutil.rmtree(pointer, ignore_errors=True)
        self.agent = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Writer",
                    "engine": "custom_cli",
                    "permission_mode": "full_auto",
                    "cli_command": f'"{sys.executable}" "{self.script}"',
                },
            )
        ).json()

    async def asyncTearDown(self) -> None:
        try:
            listed = (await self.client.get("/api/tasks")).json()
            for item in listed:
                if item["status"] in ("in_progress", "paused", "queued", "waiting_approval"):
                    await self.client.post(f"/api/tasks/{item['id']}/stop")
                if item.get("worktree_branch"):
                    await self.client.post(f"/api/tasks/{item['id']}/worktree/reject")
        finally:
            await self.client.aclose()
            import shutil

            shutil.rmtree(self.tmp, ignore_errors=True)

    async def _task(self, project_id: str, title: str) -> dict:
        created = await self.client.post(
            "/api/tasks",
            json={
                "project_id": project_id,
                "title": title,
                "agent_id": self.agent["id"],
                "permission_mode": "full_auto",
                "auto_run": False,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        return created.json()

    async def _wait_review(self, task_id: str) -> dict:
        task = {}
        for _ in range(50):
            task = (await self.client.get(f"/api/tasks/{task_id}/detail")).json()["task"]
            if task["status"] == "review" and task.get("worktree_branch"):
                return task
            await asyncio.sleep(0.05)
        self.fail(f"run did not finish in a worktree: {task}")

    async def test_run_stays_out_of_the_working_tree_until_merge(self) -> None:
        task = await self._task(self.project["id"], "Write aside")
        started = await self.client.post(f"/api/tasks/{task['id']}/run", json={"prompt": "write"})
        self.assertEqual(started.status_code, 200, started.text)
        self.assertFalse(started.json()["queued"])
        done = await self._wait_review(task["id"])
        self.assertTrue(done["worktree_branch"].startswith("aicc/"))
        self.assertFalse((self.repo / "agent.txt").exists())
        self.assertTrue((Path(done["worktree_path"]) / "agent.txt").is_file())
        diff = (await self.client.get(f"/api/tasks/{task['id']}/worktree")).json()
        self.assertIn("agent.txt", diff["diff"])
        runs = (await self.client.get("/api/runs", params={"project_id": self.project["id"]})).json()["runs"]
        self.assertEqual(runs[0]["worktree_branch"], done["worktree_branch"])
        self.assertEqual(runs[0]["worktree_path"], done["worktree_path"])

        merged = await self.client.post(f"/api/tasks/{task['id']}/worktree/merge")
        self.assertEqual(merged.status_code, 200, merged.text)
        self.assertEqual((self.repo / "agent.txt").read_text(encoding="utf-8"), "from-agent\n")
        self.assertFalse(merged.json()["task"]["worktree_branch"])
        self.assertFalse(Path(done["worktree_path"]).exists())

    async def test_conflicts_leave_the_working_branch_untouched(self) -> None:
        task = await self._task(self.project["id"], "Conflict")
        await self.client.post(f"/api/tasks/{task['id']}/run", json={"prompt": "write"})
        done = await self._wait_review(task["id"])
        (self.repo / "agent.txt").write_text("other\n", encoding="utf-8")
        _git(self.repo, "add", "agent.txt")
        _git(self.repo, "commit", "-m", "other")
        rejected = await self.client.post(f"/api/tasks/{task['id']}/worktree/merge")
        self.assertEqual(rejected.status_code, 409)
        self.assertIn("conflicts", rejected.json()["detail"].lower())
        self.assertEqual((self.repo / "agent.txt").read_text(encoding="utf-8"), "other\n")
        self.assertTrue(Path(done["worktree_path"]).exists())

    async def test_discard_removes_the_branch(self) -> None:
        task = await self._task(self.project["id"], "Drop")
        await self.client.post(f"/api/tasks/{task['id']}/run", json={"prompt": "write"})
        done = await self._wait_review(task["id"])
        result = await self.client.post(f"/api/tasks/{task['id']}/worktree/reject")
        self.assertEqual(result.status_code, 200, result.text)
        listed = subprocess.run(["git", "branch"], cwd=self.repo, check=True, capture_output=True, text=True)
        self.assertNotIn(done["worktree_branch"], listed.stdout)

    async def test_two_write_runs_proceed_together(self) -> None:
        saved = await self.client.put("/api/settings", json={"concurrency_custom_cli": "2"})
        self.assertEqual(saved.status_code, 200)
        sleeper = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Sleeper",
                    "engine": "custom_cli",
                    "permission_mode": "full_auto",
                    "cli_command": f'"{sys.executable}" "{self.sleep_script}"',
                },
            )
        ).json()
        first = await self._task(self.project["id"], "One")
        second = await self._task(self.project["id"], "Two")
        await self.client.patch(f"/api/tasks/{first['id']}", json={"agent_id": sleeper["id"]})
        await self.client.patch(f"/api/tasks/{second['id']}", json={"agent_id": sleeper["id"]})
        left, right = await asyncio.gather(
            self.client.post(f"/api/tasks/{first['id']}/run", json={"prompt": "a"}),
            self.client.post(f"/api/tasks/{second['id']}/run", json={"prompt": "b"}),
        )
        self.assertFalse(left.json()["queued"])
        self.assertFalse(right.json()["queued"])
        listed = (await self.client.get(f"/api/tasks?project_id={self.project['id']}")).json()
        running = [item for item in listed if item["status"] == "in_progress"]
        self.assertGreaterEqual(len(running), 2)

    async def test_without_git_a_second_writer_still_waits(self) -> None:
        plain = (await self.client.post("/api/projects", json={"name": "Plain", "path": str(self.plain)})).json()
        await self.client.patch(f"/api/projects/{plain['id']}", json={"use_worktrees": True})
        await self.client.put("/api/settings", json={"concurrency_custom_cli": "2"})
        sleeper = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Plain sleeper",
                    "engine": "custom_cli",
                    "permission_mode": "full_auto",
                    "cli_command": f'"{sys.executable}" "{self.sleep_script}"',
                },
            )
        ).json()
        first = await self._task(plain["id"], "A")
        second = await self._task(plain["id"], "B")
        await self.client.patch(f"/api/tasks/{first['id']}", json={"agent_id": sleeper["id"]})
        await self.client.patch(f"/api/tasks/{second['id']}", json={"agent_id": sleeper["id"]})
        started = await self.client.post(f"/api/tasks/{first['id']}/run", json={"prompt": "a"})
        self.assertFalse(started.json()["queued"])
        waiting = await self.client.post(f"/api/tasks/{second['id']}/run", json={"prompt": "b"})
        self.assertTrue(waiting.json()["queued"])
