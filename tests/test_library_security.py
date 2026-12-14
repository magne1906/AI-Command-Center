"""Fresh install, skill files, LAN access key, and OpenAI error text."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path

import httpx

from app.database import Database
from app.library import build_prompt_index, load_skill_record
from app.project_guides import END, START
from app.runners.cli_runners import (
    build_claude_command,
    build_codex_command,
    build_cursor_command,
    read_only_cli_enforced,
    run_cli_engine,
)
from app.runners.qwen_runner import execute_qwen_tool, fetch_lm_studio_models
from app.server import create_app
from app.work_snapshot import take_snapshot


ROOT = Path(__file__).resolve().parent.parent


def _flatten(value, prefix=""):
    keys = set()
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(item, dict):
                keys |= _flatten(item, path)
            else:
                keys.add(path)
    return keys


class LocaleKeyTests(unittest.TestCase):
    def test_locale_files_match_english_keys(self) -> None:
        folder = ROOT / "static" / "locales"
        english = json.loads((folder / "en.json").read_text(encoding="utf-8"))
        expected = _flatten(english)
        self.assertGreater(len(expected), 400)
        for path in sorted(folder.glob("*.json")):
            packed = json.loads(path.read_text(encoding="utf-8"))
            keys = _flatten(packed)
            self.assertEqual(keys, expected, path.name)

    def test_cli_builders_are_not_duplicated(self) -> None:
        text = (ROOT / "app" / "runners" / "cli_runners.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("def build_claude_command"), 1)
        self.assertEqual(text.count("def build_codex_command"), 1)
        self.assertEqual(text.count("def build_custom_cli_command"), 1)
        claude = build_claude_command("claude", "Look", "read_only")
        self.assertIn("--permission-mode", claude)
        self.assertIn("plan", claude)
        self.assertIn("Read,Grep,Glob", claude)
        cursor = build_cursor_command("cursor-agent", "Look", "read_only")
        self.assertIn("--mode", cursor)
        self.assertIn("plan", cursor)
        self.assertIn("--trust", cursor)
        self.assertNotIn("--force", cursor)
        self.assertNotIn("--yolo", cursor)
        codex = build_codex_command("codex", "Look", "read_only")
        self.assertIn("read-only", codex)
        self.assertFalse(read_only_cli_enforced("custom_cli"))
        self.assertTrue(read_only_cli_enforced("claude"))


class OpenAiErrorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._servers = []

    async def asyncTearDown(self) -> None:
        for server in self._servers:
            server.close()
            await server.wait_closed()

    async def _serve(self, handler) -> int:
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self._servers.append(server)
        return server.sockets[0].getsockname()[1]

    async def test_unauthorized_is_not_called_unreachable(self) -> None:
        seen = {}

        async def handler(reader, writer) -> None:
            raw = await reader.read(4096)
            seen["header"] = raw.decode("utf-8", errors="replace")
            body = b'{"error":"invalid api key"}'
            writer.write(
                b"HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + body
            )
            await writer.drain()
            writer.close()

        port = await self._serve(handler)
        status = await fetch_lm_studio_models(
            f"http://127.0.0.1:{port}/v1",
            "Bearer secret-key",
            allow_fallbacks=False,
        )
        self.assertFalse(status["online"])
        self.assertIn("401", status["error"])
        self.assertNotIn("unreachable", status["error"].lower())
        self.assertNotIn("unavailable", status["error"].lower())
        self.assertIn("Authorization: Bearer secret-key", seen["header"])
        self.assertNotIn("Bearer Bearer", seen["header"])

    async def test_rate_limit_retries_then_succeeds(self) -> None:
        hits = {"n": 0}

        async def handler(reader, writer) -> None:
            await reader.read(4096)
            hits["n"] += 1
            if hits["n"] < 3:
                body = b'{"error":"free tier suspended"}'
                head = b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 0\r\nContent-Length: " + str(len(body)).encode()
            else:
                body = b'{"data":[{"id":"demo-model"}]}'
                head = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode()
            writer.write(head + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
            writer.close()

        port = await self._serve(handler)

        async def no_wait(_delay: float) -> None:
            return None

        original = asyncio.sleep
        import app.api_client as api_client

        api_client.asyncio.sleep = no_wait
        try:
            status = await fetch_lm_studio_models(f"http://127.0.0.1:{port}/v1", "key", allow_fallbacks=False)
        finally:
            api_client.asyncio.sleep = original
        self.assertTrue(status["online"])
        self.assertIn("demo-model", status["models"])
        self.assertGreaterEqual(hits["n"], 3)

    async def test_connection_refused_is_explicit(self) -> None:
        import app.api_client as api_client

        async def no_wait(_delay: float) -> None:
            return None

        original = api_client.asyncio.sleep
        api_client.asyncio.sleep = no_wait
        try:
            status = await fetch_lm_studio_models("http://127.0.0.1:9/v1", "key", allow_fallbacks=False)
        finally:
            api_client.asyncio.sleep = original
        self.assertFalse(status["online"])
        self.assertIn("Could not connect", status["error"])
        self.assertNotIn("401", status["error"])
        self.assertEqual(status.get("error_kind"), "unreachable")


class AccessAndLibraryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = ROOT / "data" / f"_test_lib_{id(self):x}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.db_file = self.tmp / "board.db"
        self.project = self.tmp / "existing_app"
        self.project.mkdir()
        (self.project / "main.py").write_text("print('hello')\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("# Team notes\nDo not delete this.\n", encoding="utf-8")
        (self.project / "CLAUDE.md").write_text("Claude user rules stay.\n", encoding="utf-8")
        rules = self.project / ".cursor" / "rules"
        rules.mkdir(parents=True)
        (rules / "mine.mdc").write_text("my rule\n", encoding="utf-8")
        subprocess.run(["git", "init"], cwd=self.project, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.project, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.project, check=True)
        subprocess.run(["git", "add", "main.py", "AGENTS.md", "CLAUDE.md"], cwd=self.project, check=True)
        subprocess.run(["git", "commit", "-m", "existing work"], cwd=self.project, check=True, capture_output=True)

        self.app = create_app(db_path=self.db_file)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )
        self.lan = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("192.168.1.50", 5000)),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await self.lan.aclose()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_fresh_install_keeps_existing_project_files(self) -> None:
        boot = (await self.client.get("/api/bootstrap")).json()
        self.assertFalse(boot["settings"]["setup_complete"])
        self.assertFalse(boot["settings"]["trust_lan"])
        self.assertGreaterEqual(len(boot["skills"]), 13)
        self.assertGreaterEqual(len(boot["agents"]), 9)
        self.assertTrue((ROOT / "skills" / "skill-seo-audit" / "SKILL.md").is_file())
        self.assertTrue((ROOT / "roles" / "freellmapi-dev" / "ROLE.md").is_file())
        self.assertTrue((ROOT / "rules" / "shared.md").is_file())

        created = await self.client.post(
            "/api/projects",
            json={"name": "Existing", "path": str(self.project), "description": "already in progress"},
        )
        self.assertEqual(created.status_code, 200)

        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        claude = (self.project / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Do not delete this.", agents)
        self.assertIn("Claude user rules stay.", claude)
        self.assertNotIn(START, agents)
        self.assertFalse(created.json()["publish_guides"])
        enabled = await self.client.patch(f"/api/projects/{created.json()['id']}", json={"publish_guides": True})
        self.assertEqual(enabled.status_code, 200)
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(agents.count(START), 1)
        self.assertIn(END, agents)
        self.assertIn("SKILL.md", agents)
        self.assertNotIn(str(self.db_file.parent.resolve()), agents)
        self.assertEqual((self.project / ".cursor" / "rules" / "mine.mdc").read_text(encoding="utf-8"), "my rule\n")
        pointer = self.project / ".cursor" / "rules" / "ai-command-center.mdc"
        self.assertTrue(pointer.is_file())
        self.assertIn(START, pointer.read_text(encoding="utf-8"))
        self.assertNotIn("my rule", pointer.read_text(encoding="utf-8"))

        from app.project_guides import publish_project_guides

        publish_project_guides(str(self.project), self.db_file.parent)
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8").count(START), 1)

        loaded = await execute_qwen_tool(
            "load_skill",
            {"name": "skill-seo-audit"},
            str(self.project),
            "read_only",
            lambda *_args: asyncio.sleep(0, result=(True, "")),
            library_dir=str(self.db_file.parent),
        )
        self.assertIn("exactly one", loaded)
        index = build_prompt_index(self.db_file.parent, ["skill-seo-audit"])
        self.assertIn("skill-seo-audit", index)
        self.assertNotIn("exactly one", index)
        record = load_skill_record("rules-shared", self.db_file.parent)
        self.assertIsNotNone(record)
        self.assertIn("working folders", record["instructions"])

    async def test_lan_requires_key_unless_opt_in_and_websocket_matches(self) -> None:
        open_board = await self.client.get("/api/bootstrap")
        self.assertEqual(open_board.status_code, 200)
        denied = await self.lan.get("/api/bootstrap")
        self.assertEqual(denied.status_code, 401)
        token = (await self.client.get("/api/remote-access")).json()["access_token"]
        remote = (await self.client.get("/api/remote-access")).json()
        if remote["lan_entries"]:
            self.assertNotIn("token=", remote["lan_entries"][0]["url"])
            self.assertNotIn(token, remote["lan_entries"][0]["url"])
        allowed = await self.lan.get("/api/bootstrap", headers={"x-aicc-token": token})
        self.assertEqual(allowed.status_code, 200)
        proxied = await self.client.get("/api/bootstrap", headers={"x-forwarded-for": "203.0.113.10"})
        self.assertEqual(proxied.status_code, 401)

        saved = await self.client.put("/api/settings", json={"trust_lan": "1"})
        self.assertEqual(saved.status_code, 200)
        trusted = await self.lan.get("/api/bootstrap")
        self.assertEqual(trusted.status_code, 200)
        still_proxied = await self.lan.get("/api/bootstrap", headers={"cf-connecting-ip": "203.0.113.10"})
        self.assertEqual(still_proxied.status_code, 401)

        from starlette.testclient import TestClient

        with TestClient(self.app) as sync_client:
            with self.assertRaises(Exception):
                with sync_client.websocket_connect("/ws", headers={"x-forwarded-for": "203.0.113.9"}):
                    pass
            with sync_client.websocket_connect("/ws", headers={"x-forwarded-for": "203.0.113.9", "x-aicc-token": token}) as socket:
                socket.close()

    async def test_stuck_approval_can_be_stopped_and_retried_state(self) -> None:
        created = await self.client.post(
            "/api/projects",
            json={"name": "Existing", "path": str(self.project)},
        )
        project_id = created.json()["id"]
        task = (
            await self.client.post(
                "/api/tasks",
                json={"project_id": project_id, "title": "Keep going", "agent_id": "qwen-coder", "auto_run": False},
            )
        ).json()
        patched = await self.client.patch(
            f"/api/tasks/{task['id']}",
            json={"status": "waiting_approval", "blocked_reason": "engine failed"},
        )
        self.assertEqual(patched.status_code, 200)
        stopped = await self.client.post(f"/api/tasks/{task['id']}/stop")
        self.assertTrue(stopped.json()["stopped"])
        detail = (await self.client.get(f"/api/tasks/{task['id']}/detail")).json()
        self.assertEqual(detail["task"]["status"], "todo")
        self.assertIn("run", detail["task"]["blocked_reason"].lower())

    async def test_old_database_skill_edit_migrates_to_a_file(self) -> None:
        db = Database(self.db_file)
        with sqlite3.connect(self.db_file) as conn:
            conn.execute(
                "UPDATE skills SET instructions = ? WHERE id = ?",
                ("USER EDIT unique marker for seo", "skill-seo-audit"),
            )
            conn.execute(
                "UPDATE agents SET system_prompt = ? WHERE id = ?",
                ("USER ROLE unique marker", "qwen-coder"),
            )
        library_skill = self.db_file.parent / "library" / "skills" / "skill-seo-audit"
        if library_skill.exists():
            import shutil

            shutil.rmtree(library_skill)
        reopened = Database(self.db_file)
        skill = reopened.get_skill("skill-seo-audit")
        self.assertIn("USER EDIT unique marker", skill["instructions"])
        skill_file = self.db_file.parent / "library" / "skills" / "skill-seo-audit" / "SKILL.md"
        self.assertIn("USER EDIT unique marker", skill_file.read_text(encoding="utf-8"))
        self.assertNotIn("USER EDIT", (ROOT / "skills" / "skill-seo-audit" / "SKILL.md").read_text(encoding="utf-8"))
        role_file = self.db_file.parent / "library" / "roles" / "qwen-coder" / "ROLE.md"
        self.assertIn("USER ROLE unique marker", role_file.read_text(encoding="utf-8"))
        skill_file.write_text(
            skill_file.read_text(encoding="utf-8").replace("USER EDIT unique marker", "FILE WINS unique marker"),
            encoding="utf-8",
        )
        again = Database(self.db_file)
        self.assertIn("FILE WINS unique marker", again.get_skill("skill-seo-audit")["instructions"])
        self.assertIn("USER ROLE unique marker", again.get_agent("qwen-coder")["system_prompt"])

    async def test_import_writes_a_skill_file(self) -> None:
        response = await self.client.post(
            "/api/skills/import",
            json={"markdown": "---\nname: Imported check\ndescription: Look at titles\nwhen-to-use: When auditing titles\n---\nCheck the title tag.\n"},
        )
        self.assertEqual(response.status_code, 200)
        imported = response.json()
        folder = self.db_file.parent / "library" / "skills" / imported["id"] / "SKILL.md"
        self.assertTrue(folder.is_file())
        text = folder.read_text(encoding="utf-8")
        self.assertIn("Imported check", text)
        self.assertIn("when-to-use", text)
        self.assertIn("Check the title tag.", text)

    async def test_custom_cli_ask_reverts_until_the_diff_is_kept(self) -> None:
        (self.project / "hello.txt").write_text("old\n", encoding="utf-8")
        script = self.tmp / "edit_once.py"
        script.write_text(
            "from pathlib import Path\nimport os\n"
            "os.chdir(os.environ.get('TARGET', '.'))\n"
            "Path('hello.txt').write_text('new\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )
        decisions = {"diff": False}

        async def approve(tool, summary, payload):
            if str(tool).endswith("_cli_diff"):
                self.assertIn("new", payload.get("diff", ""))
                return decisions["diff"], "no thanks"
            return True, ""

        async def on_event(_kind, _data):
            return None

        text, _session = await run_cli_engine(
            engine="custom_cli",
            binary=None,
            cli_command=f'"{sys.executable}" "{script}"',
            prompt="edit",
            task_title="edit",
            project_path=str(self.project),
            work_dirs=[str(self.project)],
            permission_mode="ask_approval",
            model="",
            session_id="",
            extra_args="",
            on_event=on_event,
            request_approval=approve,
            register_pid=lambda _pid: None,
        )
        self.assertIn("reverted", text.lower())
        self.assertEqual((self.project / "hello.txt").read_text(encoding="utf-8"), "old\n")

        decisions["diff"] = True
        text_ok, _session = await run_cli_engine(
            engine="custom_cli",
            binary=None,
            cli_command=f'"{sys.executable}" "{script}"',
            prompt="edit",
            task_title="edit",
            project_path=str(self.project),
            work_dirs=[str(self.project)],
            permission_mode="ask_approval",
            model="",
            session_id="",
            extra_args="",
            on_event=on_event,
            request_approval=approve,
            register_pid=lambda _pid: None,
        )
        self.assertNotIn("reverted", text_ok.lower())
        self.assertEqual((self.project / "hello.txt").read_text(encoding="utf-8"), "new\n")

        (self.project / "hello.txt").write_text("old\n", encoding="utf-8")

        async def no_approval(*_args):
            raise AssertionError("read-only custom CLI should not ask first")

        await run_cli_engine(
            engine="custom_cli",
            binary=None,
            cli_command=f'"{sys.executable}" "{script}"',
            prompt="edit",
            task_title="edit",
            project_path=str(self.project),
            work_dirs=[str(self.project)],
            permission_mode="read_only",
            model="",
            session_id="",
            extra_args="",
            on_event=on_event,
            request_approval=no_approval,
            register_pid=lambda _pid: None,
        )
        self.assertEqual((self.project / "hello.txt").read_text(encoding="utf-8"), "old\n")

    def test_snapshot_restores_new_and_changed_files(self) -> None:
        folder = self.tmp / "snap"
        folder.mkdir()
        target = folder / "note.txt"
        target.write_text("before\n", encoding="utf-8")
        shot = take_snapshot([str(folder)])
        target.write_text("after\n", encoding="utf-8")
        (folder / "extra.txt").write_text("new\n", encoding="utf-8")
        diff = shot.unified_diff()
        self.assertIn("after", diff)
        self.assertIn("extra.txt", diff)
        shot.restore()
        self.assertEqual(target.read_text(encoding="utf-8"), "before\n")
        self.assertFalse((folder / "extra.txt").exists())


class UpgradeOnExistingDatabaseTests(unittest.TestCase):
    def test_second_open_does_not_duplicate_library_files(self) -> None:
        tmp = ROOT / "data" / "_test_upgrade_once"
        if tmp.exists():
            import shutil

            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        try:
            db_file = tmp / "command_center.db"
            Database(db_file)
            with sqlite3.connect(db_file) as conn:
                conn.execute(
                    "INSERT INTO skills (id, name, category, description, instructions, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("skill-custom-old", "Old custom", "Imported", "from the old board", "Keep this body.", "t", "t"),
                )
            Database(db_file)
            folder = tmp / "library" / "skills" / "skill-custom-old"
            self.assertEqual(len(list(folder.glob("SKILL.md"))), 1)
            self.assertIn("Keep this body.", (folder / "SKILL.md").read_text(encoding="utf-8"))
            Database(db_file)
            self.assertEqual(len(list(folder.glob("SKILL.md"))), 1)
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
