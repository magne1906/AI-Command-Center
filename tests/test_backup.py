"""Backups use SQLite's online backup API, and diagnostics hide secrets."""

from __future__ import annotations

import io
import logging
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from app.backup import build_diagnostics_zip, maybe_daily_backup, prune_backups, redact_settings
from app.logging_setup import close_logging, setup_logging
from app.server import create_app


class BackupUnitTests(unittest.TestCase):
    def test_redact_hides_tokens_and_keys(self) -> None:
        clean = redact_settings(
            {
                "github_token": "ghp_secret",
                "lm_studio_api_key": "sk-live",
                "antigravity_csrf_token": "csrf",
                "default_qwen_model": "qwen",
                "backup_keep": "7",
            }
        )
        self.assertEqual(clean["github_token"], "***")
        self.assertEqual(clean["lm_studio_api_key"], "***")
        self.assertEqual(clean["antigravity_csrf_token"], "***")
        self.assertEqual(clean["default_qwen_model"], "qwen")
        blob = build_diagnostics_zip(Path("missing.db"), Path(tempfile.mkdtemp()), clean, [{"status": "done", "id": "r", "error_summary": ""}])
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            settings = archive.read("settings.json").decode("utf-8")
            self.assertNotIn("ghp_secret", settings)
            self.assertNotIn("sk-live", settings)
            self.assertIn("qwen", settings)
            self.assertIn("version.txt", archive.namelist())

    def test_prune_keeps_the_newest(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        folder = data / "backups"
        folder.mkdir()
        for index in range(9):
            (folder / f"aicc-2026010{index}-000000.zip").write_bytes(b"x")
        removed = prune_backups(data, 7)
        self.assertEqual(len(removed), 2)
        left = sorted(path.name for path in folder.glob("aicc-*.zip"))
        self.assertEqual(len(left), 7)
        self.assertNotIn("aicc-20260100-000000.zip", left)

    def test_daily_backup_runs_once_until_it_is_due(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        db_path = data / "command_center.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute("INSERT INTO notes VALUES ('one')")
        conn.commit()
        conn.close()
        (data / "library").mkdir()
        (data / "library" / "hello.txt").write_text("hi", encoding="utf-8")
        first = maybe_daily_backup(db_path, data, {})
        self.assertIsNotNone(first)
        second = maybe_daily_backup(db_path, data, {"backup_last": datetime.now(timezone.utc).isoformat()})
        self.assertIsNone(second)
        old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        third = maybe_daily_backup(db_path, data, {"backup_last": old, "backup_keep": "7"})
        self.assertIsNotNone(third)

    def test_log_file_receives_a_line(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        setup_logging(data)
        logging.getLogger("aicc").info("backup test line")
        for handler in logging.getLogger("aicc").handlers:
            handler.flush()
        text = (data / "logs" / "aicc.log").read_text(encoding="utf-8")
        close_logging()
        self.assertIn("backup test line", text)


class BackupApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-bak-"))
        self.folder = self.tmp / "proj"
        self.folder.mkdir()
        self.app = create_app(db_path=self.tmp / "board.db")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")
        await self.client.post("/api/projects", json={"name": "P", "path": str(self.folder)})

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_backup_round_trip_and_diagnostics_hide_the_token(self) -> None:
        library = self.tmp / "library"
        library.mkdir()
        (library / "hello.txt").write_text("before", encoding="utf-8")
        self.app.state.db.set_settings({"github_token": "ghp_super_secret", "default_qwen_model": "qwen"})
        created = await self.client.post("/api/backups")
        self.assertEqual(created.status_code, 200, created.text)
        name = created.json()["name"]
        with zipfile.ZipFile(self.tmp / "backups" / name) as archive:
            self.assertIn("command_center.db", archive.namelist())
            self.assertIn("library/hello.txt", archive.namelist())
            raw = archive.read("command_center.db")
        snapshot = self.tmp / "opened.db"
        snapshot.write_bytes(raw)
        conn = sqlite3.connect(snapshot)
        try:
            self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE name = 'settings'").fetchone())
        finally:
            conn.close()

        (library / "hello.txt").write_text("after", encoding="utf-8")
        refused = await self.client.post("/api/backups/restore", json={"name": name, "confirm": False})
        self.assertEqual(refused.status_code, 400)
        restored = await self.client.post("/api/backups/restore", json={"name": name, "confirm": True})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertTrue(restored.json()["pre_restore"])
        self.assertEqual((library / "hello.txt").read_text(encoding="utf-8"), "before")
        self.assertGreaterEqual(len(list((self.tmp / "backups").glob("aicc-*.zip"))), 2)

        downloaded = await self.client.get("/api/diagnostics/download")
        self.assertEqual(downloaded.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
            settings = archive.read("settings.json").decode("utf-8")
            self.assertNotIn("ghp_super_secret", settings)
            self.assertIn("qwen", settings)
            self.assertIn("logs/aicc.log", archive.namelist())
            self.assertIn("1.1.0", archive.read("version.txt").decode("utf-8"))
