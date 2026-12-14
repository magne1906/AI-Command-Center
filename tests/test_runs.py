"""Runs table, schema migrations, and the history API."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

from app.database import Database
from app.schema_migrations import SCHEMA_VERSION
from app.server import create_app


class MigrationTests(unittest.TestCase):
    def test_fresh_database_is_at_the_current_version(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Database(Path(tmp.name) / "board.db")
        with db._connect() as conn:
            version = conn.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()[0]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertIn("runs", tables)
        Database(Path(tmp.name) / "board.db")
        with db._connect() as conn:
            again = conn.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()[0]
        self.assertEqual(again, SCHEMA_VERSION)

    def test_old_database_gains_columns_and_the_runs_table(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "old.db"
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                """
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#6366f1',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()
        Database(path)
        check = sqlite3.connect(path)
        try:
            check.row_factory = sqlite3.Row
            columns = {row["name"] for row in check.execute("PRAGMA table_info(projects)")}
            version = check.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()["version"]
            runs = check.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'runs'").fetchone()
        finally:
            check.close()
        self.assertIn("publish_guides", columns)
        self.assertIn("extra_dirs_json", columns)
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertIsNotNone(runs)


class RunHistoryApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-runs-"))
        self.folder = self.tmp / "proj"
        self.folder.mkdir()
        self.script = self.tmp / "ok.py"
        self.script.write_text("print('ok')\n", encoding="utf-8")
        self.sleep_script = self.tmp / "sleep.py"
        self.sleep_script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        self.project = (await self.client.post("/api/projects", json={"name": "P", "path": str(self.folder)})).json()

    async def asyncTearDown(self) -> None:
        try:
            listed = (await self.client.get("/api/tasks")).json()
            for item in listed:
                if item["status"] in ("in_progress", "paused", "queued", "waiting_approval"):
                    await self.client.post(f"/api/tasks/{item['id']}/stop")
        finally:
            await self.client.aclose()
            import shutil

            shutil.rmtree(self.tmp, ignore_errors=True)

    async def _agent(self, script: Path) -> dict:
        created = await self.client.post(
            "/api/agents",
            json={
                "name": "Runner",
                "engine": "custom_cli",
                "role": "developer",
                "permission_mode": "full_auto",
                "model": "none",
                "cli_command": f'"{sys.executable}" "{script}"',
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        return created.json()

    async def test_a_finished_run_is_stored_and_counted(self) -> None:
        agent = await self._agent(self.script)
        task = (
            await self.client.post(
                "/api/tasks",
                json={
                    "project_id": self.project["id"],
                    "title": "Say ok",
                    "agent_id": agent["id"],
                    "permission_mode": "full_auto",
                    "auto_run": False,
                },
            )
        ).json()
        started = await self.client.post(f"/api/tasks/{task['id']}/run", json={"prompt": "go"})
        self.assertEqual(started.status_code, 200, started.text)
        found = None
        for _ in range(40):
            payload = (await self.client.get("/api/runs", params={"project_id": self.project["id"]})).json()
            rows = payload["runs"]
            if rows and rows[0]["status"] in ("done", "error"):
                found = rows[0]
                break
            await asyncio.sleep(0.05)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found["status"], "done")
        self.assertEqual(found["engine"], "custom_cli")
        self.assertEqual(found["role"], "developer")
        self.assertEqual(found["model"], "none")
        self.assertEqual(found["task_title"], "Say ok")
        self.assertEqual(found["exit_code"], 0)
        self.assertIsNone(found["tokens_in"])
        self.assertIsNone(found["cost"])
        self.assertEqual(found["snapshot_id"], "")
        self.assertGreaterEqual(found["duration_ms"], 0)
        stats = (await self.client.get("/api/runs/stats", params={"project_id": self.project["id"]})).json()
        self.assertEqual(stats["runs"], 1)
        self.assertEqual(stats["done"], 1)
        self.assertEqual(stats["success_rate"], 1)
        self.assertEqual(stats["by_engine"][0]["engine"], "custom_cli")

    async def test_queued_run_is_recorded_until_it_is_cancelled(self) -> None:
        agent = await self._agent(self.sleep_script)
        first = (
            await self.client.post(
                "/api/tasks",
                json={
                    "project_id": self.project["id"],
                    "title": "Hold",
                    "agent_id": agent["id"],
                    "permission_mode": "full_auto",
                    "auto_run": False,
                },
            )
        ).json()
        second = (
            await self.client.post(
                "/api/tasks",
                json={
                    "project_id": self.project["id"],
                    "title": "Wait",
                    "agent_id": agent["id"],
                    "permission_mode": "full_auto",
                    "auto_run": False,
                },
            )
        ).json()
        await self.client.post(f"/api/tasks/{first['id']}/run", json={"prompt": "go"})
        queued = await self.client.post(f"/api/tasks/{second['id']}/run", json={"prompt": "later"})
        self.assertTrue(queued.json()["queued"])
        rows = (await self.client.get("/api/runs", params={"project_id": self.project["id"]})).json()["runs"]
        waiting = next(item for item in rows if item["task_id"] == second["id"])
        self.assertEqual(waiting["status"], "queued")
        self.assertEqual(waiting["started_at"], "")
        await self.client.post(f"/api/tasks/{second['id']}/stop")
        rows = (await self.client.get("/api/runs", params={"project_id": self.project["id"]})).json()["runs"]
        waiting = next(item for item in rows if item["task_id"] == second["id"])
        self.assertEqual(waiting["status"], "stopped")

    def test_usage_adds_tokens_and_leaves_cost_null(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Database(Path(tmp.name) / "board.db")
        db.ensure_run("run-1", {"task_id": "t", "project_id": "p", "engine": "qwen", "status": "running", "started_at": "2026-01-01T00:00:00+00:00"})
        db.add_run_usage("run-1", 10, 4, None)
        db.add_run_usage("run-1", 3, 1, None)
        row = db.list_runs()[0]
        self.assertEqual(row["tokens_in"], 13)
        self.assertEqual(row["tokens_out"], 5)
        self.assertIsNone(row["cost"])
