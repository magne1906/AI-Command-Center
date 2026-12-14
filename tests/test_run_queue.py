"""One writer per project, engine caps, and a queue that survives restart."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

from app.config import AppSettings
from app.database import Database
from app.run_queue import SlotHolder, admits, engine_slot, is_write_capable, project_key
from app.runners.manager import RunManager
from app.server import create_app


class AdmissionTests(unittest.TestCase):
    def test_slots_and_who_may_start(self) -> None:
        self.assertEqual(engine_slot("qwen", "", "http://127.0.0.1:8080/v1"), "local")
        self.assertEqual(engine_slot("openai_api", "http://localhost:8080/v1", ""), "local")
        self.assertEqual(engine_slot("openai_api", "https://api.example.com/v1", ""), "openai_api")
        self.assertTrue(is_write_capable("ask_approval"))
        self.assertTrue(is_write_capable("full_auto"))
        self.assertFalse(is_write_capable("read_only"))

        limits = {"local": 1, "custom_cli": 2, "cursor": 2}
        writer = SlotHolder("proj", "custom_cli", True)
        self.assertFalse(admits([writer], "proj", "custom_cli", False, limits))
        self.assertTrue(admits([], "proj", "custom_cli", False, limits))
        reader = SlotHolder("proj", "custom_cli", False)
        self.assertTrue(admits([reader], "proj", "custom_cli", False, limits))
        self.assertFalse(admits([reader], "proj", "custom_cli", True, limits))
        self.assertFalse(admits([reader], "other", "custom_cli", False, {"custom_cli": 1}))

    def test_restart_keeps_a_queued_card(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "proj"
        folder.mkdir()
        db = Database(Path(tmp.name) / "board.db")
        project = db.create_project("P", str(folder))
        task = db.create_task({"project_id": project["id"], "title": "Wait"})
        db.enqueue_run("run-1", task["id"], project["id"], project_key(str(folder)), "do it", "")
        RunManager(db, AppSettings())
        again = db.get_task(task["id"])
        assert again is not None
        self.assertEqual(again["status"], "queued")
        self.assertEqual(again["queue_position"], 1)
        self.assertEqual(len(db.list_queue()), 1)


class QueueApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-queue-"))
        self.folder = self.tmp / "proj"
        self.other = self.tmp / "other"
        self.folder.mkdir()
        self.other.mkdir()
        self.script = self.tmp / "sleep_run.py"
        self.script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.project = (await self.client.post("/api/projects", json={"name": "P", "path": str(self.folder)})).json()
        self.second_project = (
            await self.client.post("/api/projects", json={"name": "Q", "path": str(self.other)})
        ).json()
        self.agent = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Sleeper",
                    "engine": "custom_cli",
                    "permission_mode": "full_auto",
                    "cli_command": f'"{sys.executable}" "{self.script}"',
                },
            )
        ).json()

    async def asyncTearDown(self) -> None:
        try:
            for _ in range(8):
                listed = (await self.client.get("/api/tasks")).json()
                live = [
                    item
                    for item in listed
                    if item["status"] in ("in_progress", "paused", "queued", "waiting_approval")
                ]
                if not live:
                    break
                for item in live:
                    await self.client.post(f"/api/tasks/{item['id']}/stop")
                await asyncio.sleep(0.05)
        finally:
            await self.client.aclose()
            import shutil

            shutil.rmtree(self.tmp, ignore_errors=True)

    async def _task(self, project_id: str, title: str, mode: str) -> dict:
        created = await self.client.post(
            "/api/tasks",
            json={
                "project_id": project_id,
                "title": title,
                "agent_id": self.agent["id"],
                "permission_mode": mode,
                "auto_run": False,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        return created.json()

    async def _run(self, task_id: str) -> dict:
        started = await self.client.post(f"/api/tasks/{task_id}/run", json={"prompt": "go"})
        self.assertEqual(started.status_code, 200, started.text)
        return started.json()

    async def test_writer_queues_the_next_card_and_a_stop_starts_it(self) -> None:
        first = await self._task(self.project["id"], "First", "full_auto")
        second = await self._task(self.project["id"], "Second", "full_auto")
        started = await self._run(first["id"])
        self.assertFalse(started["queued"])
        waiting = await self._run(second["id"])
        self.assertTrue(waiting["queued"])
        self.assertEqual(waiting["queue_position"], 1)
        self.assertEqual(waiting["task"]["status"], "queued")

        blocked = await self.client.patch(f"/api/tasks/{second['id']}", json={"status": "done"})
        self.assertEqual(blocked.status_code, 409)

        stopped = await self.client.post(f"/api/tasks/{first['id']}/stop")
        self.assertEqual(stopped.status_code, 200)
        moved = {}
        for _ in range(40):
            detail = (await self.client.get(f"/api/tasks/{second['id']}/detail")).json()
            moved = detail["task"]
            if moved["status"] == "in_progress":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(moved["status"], "in_progress")

    async def test_pause_keeps_the_lock_and_cancel_leaves_the_queue(self) -> None:
        first = await self._task(self.project["id"], "Hold", "full_auto")
        second = await self._task(self.project["id"], "Later", "full_auto")
        await self._run(first["id"])
        paused = await self.client.post(f"/api/tasks/{first['id']}/pause")
        self.assertEqual(paused.status_code, 200)
        waiting = await self._run(second["id"])
        self.assertTrue(waiting["queued"])
        resumed = await self.client.post(f"/api/tasks/{first['id']}/resume")
        self.assertEqual(resumed.status_code, 200)
        still = (await self.client.get(f"/api/tasks/{second['id']}/detail")).json()["task"]
        self.assertEqual(still["status"], "queued")

        cancelled = await self.client.post(f"/api/tasks/{second['id']}/stop")
        self.assertEqual(cancelled.status_code, 200)
        after = (await self.client.get(f"/api/tasks/{second['id']}/detail")).json()["task"]
        self.assertEqual(after["status"], "todo")
        self.assertEqual(after["blocked_reason"], "Removed from the queue.")
        self.assertEqual(after["queue_position"], 0)

    async def test_read_only_runs_share_a_project_until_a_writer_arrives(self) -> None:
        saved = await self.client.put("/api/settings", json={"concurrency_custom_cli": "2"})
        self.assertEqual(saved.status_code, 200)
        boot = (await self.client.get("/api/bootstrap")).json()
        self.assertEqual(boot["settings"]["concurrency"]["custom_cli"], 2)
        self.assertEqual(boot["settings"]["concurrency"]["local"], 1)

        first = await self._task(self.project["id"], "Read A", "read_only")
        second = await self._task(self.project["id"], "Read B", "read_only")
        writer = await self._task(self.project["id"], "Write", "full_auto")
        self.assertFalse((await self._run(first["id"]))["queued"])
        self.assertFalse((await self._run(second["id"]))["queued"])
        queued = await self._run(writer["id"])
        self.assertTrue(queued["queued"])

    async def test_engine_cap_queues_a_second_project(self) -> None:
        first = await self._task(self.project["id"], "Here", "full_auto")
        second = await self._task(self.second_project["id"], "There", "full_auto")
        self.assertFalse((await self._run(first["id"]))["queued"])
        queued = await self._run(second["id"])
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["queue_position"], 1)

    async def test_local_concurrency_setting_is_clamped(self) -> None:
        saved = await self.client.put("/api/settings", json={"concurrency_local": "99"})
        self.assertEqual(saved.status_code, 200)
        boot = (await self.client.get("/api/bootstrap")).json()
        self.assertEqual(boot["settings"]["concurrency"]["local"], 8)
