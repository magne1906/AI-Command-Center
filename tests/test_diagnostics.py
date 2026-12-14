"""Engine status must come back quickly when every local model server is down."""

from __future__ import annotations

import asyncio
import time
import unittest
from pathlib import Path

import httpx

from app.api_client import ApiCallError
from app.runners.qwen_runner import fetch_lm_studio_models
from app.server import create_app


class ModelProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_down_servers_are_probed_together_and_the_error_names_the_configured_url(self) -> None:
        seen: list[tuple[str, float, int]] = []

        async def fail(base_url: str, api_key: str, *, timeout: float = 8.0, max_attempts: int = 4) -> dict:
            seen.append((base_url, timeout, max_attempts))
            await asyncio.sleep(0.35)
            if "1234" in base_url:
                raise ApiCallError(
                    "Could not connect to http://127.0.0.1:1234/v1/models. The connection was refused or the host is down.",
                    kind="unreachable",
                )
            raise ApiCallError(
                f"Could not connect to {base_url}/models. The connection was refused or the host is down.",
                kind="unreachable",
            )

        import app.runners.qwen_runner as runner

        original = runner._probe_openai_models
        runner._probe_openai_models = fail
        try:
            started = time.perf_counter()
            status = await fetch_lm_studio_models("http://localhost:9/v1", "local", status_probe=True)
            elapsed = time.perf_counter() - started
        finally:
            runner._probe_openai_models = original

        self.assertGreaterEqual(len(seen), 3)
        self.assertLess(elapsed, 0.9)
        self.assertTrue(all(timeout <= 1.0 and attempts == 1 for _url, timeout, attempts in seen))
        self.assertTrue(all("localhost" not in url for url, _timeout, _attempts in seen))
        self.assertIn("127.0.0.1:9", status["error"])
        self.assertNotIn("1234", status["error"])
        self.assertEqual(status["url"].rstrip("/"), "http://localhost:9/v1")
        self.assertFalse(status["online"])

    async def test_a_closed_port_answers_within_a_couple_of_seconds(self) -> None:
        started = time.perf_counter()
        status = await fetch_lm_studio_models("http://127.0.0.1:9/v1", "local", allow_fallbacks=False, status_probe=True)
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0)
        self.assertFalse(status["online"])
        self.assertIn("127.0.0.1:9", status["error"])
        self.assertNotIn("1234", status["error"])


class DiagnosticsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent.parent / "data" / "_test_diag"
        if self.tmp.exists():
            import shutil

            from app.logging_setup import close_logging

            close_logging()
            shutil.rmtree(self.tmp)
        self.tmp.mkdir(parents=True)
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_diagnostics_endpoint_stays_fast_and_keeps_the_configured_url(self) -> None:
        async def fail(base_url: str, api_key: str, *, timeout: float = 8.0, max_attempts: int = 4) -> dict:
            await asyncio.sleep(0.3)
            raise ApiCallError(
                f"Could not connect to {base_url}/models. The connection was refused or the host is down.",
                kind="unreachable",
            )

        import app.runners.qwen_runner as runner

        original = runner._probe_openai_models
        runner._probe_openai_models = fail
        try:
            started = time.perf_counter()
            saved = await self.client.put("/api/settings", json={"lm_studio_url": "http://127.0.0.1:8080/v1"})
            elapsed = time.perf_counter() - started
            again = await self.client.get("/api/diagnostics")
        finally:
            runner._probe_openai_models = original

        self.assertEqual(saved.status_code, 200)
        self.assertLess(elapsed, 1.2)
        qwen = again.json()["qwen"]
        self.assertFalse(qwen["available"])
        self.assertIn("127.0.0.1:8080", qwen["error"])
        self.assertNotIn("1234", qwen["error"])
        self.assertIn("cursor", again.json())
        self.assertIn("antigravity", again.json())

    def test_a_slow_diagnostics_request_does_not_blank_every_engine(self) -> None:
        text = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text(encoding="utf-8")
        refresh = text.split("async function refreshDiagnostics()", 1)[1].split("function engineLabel", 1)[0]
        self.assertIn("err.timedOut", refresh)
        self.assertIn("markEnginesStillChecking", refresh)
        self.assertNotIn("markEnginesUnresponsive", refresh.split("if (err && err.timedOut)", 1)[0])
