"""Pause suspends a CLI process tree and holds an API runner between steps."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

from app.database import Database
from app.process_control import PauseGate, process_is_stopped, resume_process_tree, suspend_process_tree
from app.runners.manager import RunManager
from app.runners.qwen_runner import run_qwen_agent
from app.server import create_app
from app.config import AppSettings


class ProcessSuspendTests(unittest.TestCase):
    @unittest.skipUnless(os.name != "nt", "process state is read from /proc")
    def test_suspend_stops_a_process_and_its_child(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="aicc-pause-"))
        child = root / "child.py"
        child.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
        parent = root / "parent.py"
        parent.write_text(
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, r'{child}'])\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        proc = __import__("subprocess").Popen([sys.executable, str(parent)])
        try:
            children: list[int] = []
            for _ in range(30):
                children = _child_pids(proc.pid)
                if children:
                    break
                __import__("time").sleep(0.05)
            self.assertTrue(children)
            self.assertTrue(suspend_process_tree([proc.pid]))
            stopped = False
            for _ in range(20):
                stopped = bool(process_is_stopped(proc.pid)) and all(process_is_stopped(child) for child in children)
                if stopped:
                    break
                __import__("time").sleep(0.05)
            self.assertTrue(stopped)
            self.assertTrue(resume_process_tree([proc.pid]))
            self.assertFalse(process_is_stopped(proc.pid))
        finally:
            proc.kill()
            for child in _child_pids(proc.pid):
                try:
                    os.kill(child, 9)
                except OSError:
                    pass
            proc.wait(timeout=5)


class PauseApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-pause-api-"))
        self.project = self.tmp / "proj"
        self.project.mkdir()
        self.pidfile = self.tmp / "pid.txt"
        script = self.tmp / "sleep_run.py"
        script.write_text(
            "import os, time\n"
            f"open(r'{self.pidfile}', 'w', encoding='utf-8').write(str(os.getpid()))\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        project = (await self.client.post("/api/projects", json={"name": "P", "path": str(self.project)})).json()
        agent = (
            await self.client.post(
                "/api/agents",
                json={
                    "name": "Sleeper",
                    "engine": "custom_cli",
                    "permission_mode": "full_auto",
                    "cli_command": f'"{sys.executable}" "{script}"',
                },
            )
        ).json()
        self.task = (
            await self.client.post(
                "/api/tasks",
                json={
                    "project_id": project["id"],
                    "title": "Sleep",
                    "agent_id": agent["id"],
                    "permission_mode": "full_auto",
                    "auto_run": False,
                },
            )
        ).json()

    async def asyncTearDown(self) -> None:
        if not self.client.is_closed:
            await self.client.post(f"/api/tasks/{self.task['id']}/stop")
            await self.client.aclose()
        if self.pidfile.is_file():
            try:
                os.kill(int(self.pidfile.read_text(encoding="utf-8").strip()), 9)
            except OSError:
                pass
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_pause_suspends_the_cli_and_survives_a_reload(self) -> None:
        started = await self.client.post(f"/api/tasks/{self.task['id']}/run", json={"prompt": "sleep"})
        self.assertEqual(started.status_code, 200)
        paused = None
        pid = 0
        for _ in range(40):
            if self.pidfile.is_file():
                pid = int(self.pidfile.read_text(encoding="utf-8").strip())
                response = await self.client.post(f"/api/tasks/{self.task['id']}/pause")
                self.assertEqual(response.status_code, 200)
                paused = response.json()
                stopped = process_is_stopped(pid)
                if paused["pause_mode"] == "suspended" and stopped is not False:
                    break
                await self.client.post(f"/api/tasks/{self.task['id']}/resume")
            await asyncio.sleep(0.05)
        self.assertIsNotNone(paused)
        assert paused is not None
        self.assertEqual(paused["pause_mode"], "suspended")
        self.assertEqual(paused["task"]["status"], "paused")
        if process_is_stopped(pid) is not None:
            self.assertTrue(process_is_stopped(pid))

        detail = await self.client.get(f"/api/tasks/{self.task['id']}/detail")
        body = detail.json()
        self.assertTrue(body["is_paused"])
        self.assertEqual(body["pause_mode"], "suspended")
        self.assertEqual(body["task"]["status"], "paused")
        listed = await self.client.get(f"/api/tasks?project_id={self.task['project_id']}")
        match = next(item for item in listed.json() if item["id"] == self.task["id"])
        self.assertEqual(match["status"], "paused")

        moved = await self.client.patch(f"/api/tasks/{self.task['id']}", json={"status": "done"})
        self.assertEqual(moved.status_code, 409)

        resumed = await self.client.post(f"/api/tasks/{self.task['id']}/resume")
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.json()["task"]["status"], "in_progress")
        self.assertFalse(process_is_stopped(pid))

    async def test_restart_clears_a_paused_card(self) -> None:
        created = await self.client.post(
            "/api/tasks",
            json={"project_id": self.task["project_id"], "title": "Stuck", "auto_run": False},
        )
        stuck = created.json()
        marked = await self.client.patch(f"/api/tasks/{stuck['id']}", json={"status": "paused"})
        self.assertEqual(marked.status_code, 200)
        await self.client.aclose()
        reloaded = create_app(db_path=self.tmp / "board.db")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=reloaded), base_url="http://testserver")
        try:
            detail = await client.get(f"/api/tasks/{stuck['id']}/detail")
        finally:
            await client.aclose()
        task = detail.json()["task"]
        self.assertEqual(task["status"], "todo")
        self.assertIn("paused run was stopped", task["blocked_reason"].lower())


class ApiPauseTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_runner_waits_before_the_next_step(self) -> None:
        gate = PauseGate()
        gate.pause()
        order: list[str] = []

        async def fake_fetch(*_args, **_kwargs):
            order.append("fetch")
            return {
                "online": True,
                "url": "http://127.0.0.1:9/v1",
                "models": ["demo"],
                "recommended": "demo",
                "context_length": 8000,
            }

        async def fake_open(*_args, **_kwargs):
            order.append("http")
            raise RuntimeError("stop after the gate")

        import app.runners.qwen_runner as runner

        original_fetch = runner.fetch_lm_studio_models
        original_open = runner.open_stream_with_retry
        runner.fetch_lm_studio_models = fake_fetch
        runner.open_stream_with_retry = fake_open
        folder = Path(tempfile.mkdtemp(prefix="aicc-qwen-pause-"))

        async def go() -> None:
            try:
                await run_qwen_agent(
                    base_url="http://127.0.0.1:9/v1",
                    api_key="local",
                    allow_url_fallbacks=False,
                    model="demo",
                    system_prompt="Be brief.",
                    conversation_messages=[{"role": "user", "content": "hi"}],
                    project_path=str(folder),
                    permission_mode="full_auto",
                    on_event=_noop,
                    request_approval=_no_approval,
                    max_steps=1,
                    pause_gate=gate.wait,
                )
            except RuntimeError:
                order.append("raised")

        try:
            task = asyncio.create_task(go())
            await asyncio.sleep(0.1)
            self.assertEqual(order, ["fetch"])
            gate.resume()
            await asyncio.wait_for(task, timeout=2)
        finally:
            runner.fetch_lm_studio_models = original_fetch
            runner.open_stream_with_retry = original_open
        self.assertEqual(order, ["fetch", "http", "raised"])

    async def test_pause_without_a_process_is_between_steps(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="aicc-gate-"))
        db = Database(folder / "board.db")
        manager = RunManager(db, AppSettings())
        from app.runners.manager import ActiveRun

        project = db.create_project("P", str(folder))
        task = db.create_task({"project_id": project["id"], "title": "API"})
        active = ActiveRun(run_id="run-1", task_id=task["id"], engine="openai_api")
        manager._active_runs[task["id"]] = active
        db.update_task(task["id"], {"status": "in_progress", "active_run_id": "run-1"})
        result = await manager.pause_run(task["id"])
        self.assertEqual(result["pause_mode"], "between_steps")
        self.assertIn("cannot freeze", result["note"])
        self.assertEqual(result["task"]["status"], "paused")
        resumed = await manager.resume_run(task["id"])
        self.assertEqual(resumed["task"]["status"], "in_progress")


def _child_pids(pid: int) -> list[int]:
    found: list[int] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return found
    for name in proc.iterdir():
        if not name.name.isdigit():
            continue
        try:
            stat = (name / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        marker = stat.rfind(")")
        parts = stat[marker + 2 :].split()
        if len(parts) >= 2 and int(parts[1]) == pid:
            found.append(int(name.name))
    return found


async def _noop(*_args, **_kwargs):
    return None


async def _no_approval(*_args, **_kwargs):
    return True, ""
