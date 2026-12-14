"""The waiting inbox lists approvals, reviews, pauses, and errors."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from app.server import create_app


class InboxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-inbox-"))
        self.folder = self.tmp / "proj"
        self.folder.mkdir()
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.project = (await self.client.post("/api/projects", json={"name": "P", "path": str(self.folder)})).json()
        self.db = self.app.state.db

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def _task(self, title: str) -> dict:
        created = await self.client.post(
            "/api/tasks",
            json={"project_id": self.project["id"], "title": title, "auto_run": False},
        )
        self.assertEqual(created.status_code, 200, created.text)
        return created.json()

    async def test_inbox_lists_each_kind_and_approval_can_be_cleared(self) -> None:
        paused = await self._task("Hold")
        review = await self._task("Look")
        failed = await self._task("Broke")
        marked = await self.client.patch(f"/api/tasks/{paused['id']}", json={"status": "paused"})
        self.assertEqual(marked.status_code, 200)
        reviewed = await self.client.patch(f"/api/tasks/{review['id']}", json={"status": "review"})
        self.assertEqual(reviewed.status_code, 200)
        approval = self.db.create_approval(failed["id"], "run-1", "custom_cli", "write_file", "Write the file?", {})
        self.db.ensure_run(
            "run-err",
            {
                "task_id": failed["id"],
                "project_id": self.project["id"],
                "project_name": "P",
                "engine": "custom_cli",
                "status": "running",
                "started_at": "2026-01-01T00:00:00+00:00",
            },
        )
        self.db.finish_run("run-err", "error", "disk full")
        branched = await self._task("Merge me")
        saved = self.db.update_task(
            branched["id"],
            {"status": "review", "worktree_branch": "aicc/task-demo", "worktree_base": "main", "worktree_path": "/tmp/wt"},
        )
        self.assertEqual(saved["worktree_branch"], "aicc/task-demo")

        inbox = (await self.client.get("/api/inbox")).json()
        kinds = {item["kind"] for item in inbox["items"]}
        self.assertIn("paused", kinds)
        self.assertIn("review", kinds)
        self.assertIn("awaiting_merge", kinds)
        self.assertIn("approval", kinds)
        self.assertIn("error", kinds)
        self.assertEqual(inbox["count"], len(inbox["items"]))
        self.assertGreaterEqual(inbox["count"], 4)

        decided = await self.client.post(
            f"/api/approvals/{approval['id']}/resolve",
            json={"approved": False, "note": ""},
        )
        self.assertEqual(decided.status_code, 200)
        again = (await self.client.get("/api/inbox")).json()
        self.assertFalse(any(item.get("approval_id") == approval["id"] for item in again["items"]))
