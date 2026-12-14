from __future__ import annotations

import asyncio
import shutil
import unittest
import uuid
from pathlib import Path

import httpx

from app.git_tools import resolve_safe_path
from app.runners.cli_runners import build_agy_command, build_cursor_command, build_custom_cli_command
from app.runners.qwen_runner import execute_qwen_tool, parse_fallback_tool_calls
from app.server import create_app
from app.skill_importer import parse_github_url


class BoardVerificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        base_tmp = Path(__file__).resolve().parent.parent / "data" / f"_test_{uuid.uuid4().hex[:8]}"
        base_tmp.mkdir(parents=True, exist_ok=True)
        self.tmp_path = base_tmp
        self.db_file = self.tmp_path / "test_board.db"
        self.project_dir = self.tmp_path / "sample_proj"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        (self.project_dir / "hello.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

        self.app = create_app(db_path=self.db_file)
        self.transport = httpx.ASGITransport(app=self.app)
        self.client = httpx.AsyncClient(transport=self.transport, base_url="http://testserver")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        shutil.rmtree(self.tmp_path, ignore_errors=True)

    async def test_ui_and_bootstrap_and_task_flow(self) -> None:
        r_ui = await self.client.get("/")
        self.assertEqual(r_ui.status_code, 200)
        self.assertIn("AI Command Center", r_ui.text)

        r_boot = await self.client.get("/api/bootstrap")
        self.assertEqual(r_boot.status_code, 200)
        boot = r_boot.json()
        self.assertGreaterEqual(len(boot["agents"]), 8)
        roles = {a["role"] for a in boot["agents"]}
        self.assertTrue({"architect", "developer", "reviewer", "seo", "marketer", "web_designer"}.issubset(roles))
        self.assertGreaterEqual(len(boot["skills"]), 13)
        skill_ids = {s["id"] for s in boot["skills"]}
        self.assertTrue(
            {
                "skill-seo-audit",
                "skill-marketing-cro",
                "skill-web-uiux",
                "skill-clean-code",
                "skill-video-edit",
                "skill-voiceover",
                "skill-image-gen",
                "skill-visual-design",
                "skill-editorial",
                "skill-copywriting",
                "skill-smm",
                "skill-qa",
                "skill-handoff",
            }.issubset(skill_ids)
        )
        editorial = next(s for s in boot["skills"] if s["id"] == "skill-editorial")
        self.assertIn("Anti-AI", editorial["instructions"])
        for style_name in ("Wire", "Reportage", "Explainer", "Column", "How-to", "Post"):
            self.assertIn(style_name, editorial["instructions"])
        self.assertIn("Style:", editorial["instructions"])
        self.assertIn("Which models to use", r_ui.text)
        self.assertIn("Graphics", r_ui.text)
        self.assertIn("Editing", r_ui.text)
        self.assertIn('id="setUiLanguage"', r_ui.text)
        self.assertIn("Same as the browser", r_ui.text)
        self.assertIn("aicc.lang", r_ui.text)

        english = await self.client.get("/api/i18n")
        self.assertEqual(english.status_code, 200)
        self.assertEqual(english.json()["lang"], "en")
        russian = await self.client.get("/api/i18n", headers={"X-AICC-Lang": "ru"})
        self.assertEqual(russian.status_code, 200)
        ru_pack = russian.json()
        self.assertEqual(ru_pack["lang"], "ru")
        self.assertNotEqual(ru_pack["messages"]["Interface language"], "Interface language")
        self.assertNotEqual(ru_pack["messages"]["Cancel"], "Cancel")
        self.assertIn("Style: Wire", ru_pack["skills"]["skill-editorial"]["instructions"])
        engines = {a["engine"] for a in boot["agents"]}
        self.assertTrue({"antigravity", "cursor", "qwen", "claude", "codex"}.issubset(engines))
        self.assertFalse(boot["settings"]["setup_complete"])
        self.assertGreaterEqual(len(boot["engine_catalog"]), 5)

        # Create & import skills
        r_sk = await self.client.post(
            "/api/skills/import",
            json={"markdown": "---\nname: Test SEO skill\ndescription: Check titles\n---\nCheck H1 and title."},
        )
        self.assertEqual(r_sk.status_code, 200)
        imported_skill = r_sk.json()
        self.assertEqual(imported_skill["name"], "Test SEO skill")

        # Create project and subfolder for work_dirs test
        sub_dir = self.project_dir / "seo_pages"
        sub_dir.mkdir(exist_ok=True)
        r_proj = await self.client.post(
            "/api/projects",
            json={"name": "TestApp", "path": str(self.project_dir), "description": "Unit test project"},
        )
        self.assertEqual(r_proj.status_code, 200)
        proj = r_proj.json()

        # Create task assigned to Antigravity Architect with explicit work_dirs and skill_ids
        r_task = await self.client.post(
            "/api/tasks",
            json={
                "project_id": proj["id"],
                "title": "Design the greeting module",
                "description": "Add the user name to greet()",
                "agent_id": "agy-architect",
                "priority": "high",
                "work_dirs": [str(sub_dir)],
                "skill_ids": [imported_skill["id"]],
                "auto_run": False,
            },
        )
        self.assertEqual(r_task.status_code, 200)
        task = r_task.json()
        self.assertEqual(task["permission_mode"], "read_only")
        self.assertEqual(task["work_dirs"], [str(sub_dir)])
        self.assertIn(imported_skill["id"], task["skill_ids"])

        # Handoff to Qwen Developer without auto_start
        r_ho = await self.client.post(
            f"/api/tasks/{task['id']}/handoff",
            json={
                "target_agent_id": "qwen-coder",
                "brief": "1. Change greet(name='World') in hello.py",
                "permission_mode": "ask_approval",
                "auto_start": False,
            },
        )
        self.assertEqual(r_ho.status_code, 200)

        r_det = await self.client.get(f"/api/tasks/{task['id']}/detail")
        self.assertEqual(r_det.status_code, 200)
        det = r_det.json()
        self.assertEqual(det["task"]["agent_id"], "qwen-coder")
        self.assertIn("greet", det["task"]["handoff_brief"])
        self.assertEqual(len(det["messages"]), 1)

        # Verify QR endpoint & Remote Internet Token Protection
        r_ra = await self.client.get("/api/remote-access")
        self.assertEqual(r_ra.status_code, 200)
        ra = r_ra.json()
        token = ra["access_token"]
        self.assertTrue(len(token) >= 16)

        r_qr = await self.client.get("/api/qr", params={"text": "http://192.168.0.74:8766"})
        self.assertEqual(r_qr.status_code, 200)
        self.assertIn("<svg", r_qr.text)

        # Simulated Cloudflare Tunnel external request without token -> 401
        r_unauth = await self.client.get("/api/bootstrap", headers={"Cf-Connecting-Ip": "203.0.113.10"})
        self.assertEqual(r_unauth.status_code, 401)

        # Simulated Cloudflare Tunnel external request with QR token -> 200 + sets cookie
        r_auth = await self.client.get(
            f"/?token={token}",
            headers={"Cf-Connecting-Ip": "203.0.113.10"},
            follow_redirects=False,
        )
        self.assertEqual(r_auth.status_code, 302)
        self.assertNotIn("token=", r_auth.headers["location"])
        self.assertIn("aicc_token", r_auth.cookies)

        # Verify OpenAI API / FreeLLMAPI agent creation & secret masking
        r_ag = await self.client.post(
            "/api/agents",
            json={
                "name": "FreeLLMAPI Coder",
                "engine": "openai_api",
                "role": "developer",
                "model": "llama-3.3-70b-versatile",
                "api_base_url": "http://127.0.0.1:31415/v1",
                "api_key": "freellmapi-secret-test-key",
            },
        )
        self.assertEqual(r_ag.status_code, 200)
        ag_data = r_ag.json()
        self.assertTrue(ag_data["has_api_key"])
        self.assertEqual(ag_data["api_key"], "***KEEP***")
        self.assertEqual(ag_data["api_base_url"], "http://127.0.0.1:31415/v1")

        custom_cmd = build_custom_cli_command("aider --yes-always --message {prompt}", "Fix bug")
        self.assertEqual(custom_cmd[-1], "Fix bug")

    async def test_qwen_tools_and_approval_gate(self) -> None:
        # Path traversal guard
        with self.assertRaises(ValueError):
            resolve_safe_path(str(self.project_dir), "../outside.txt")

        # Read-only blocks writes
        denied = await execute_qwen_tool(
            "write_file",
            {"path": "new.txt", "content": "123"},
            str(self.project_dir),
            "read_only",
            lambda *_: asyncio.sleep(0, result=(True, "")),
        )
        self.assertIn("ACCESS DENIED", denied)
        self.assertFalse((self.project_dir / "new.txt").exists())

        # Ask approval rejects edit when user declines
        async def reject_cb(tool: str, summary: str, payload: dict) -> tuple[bool, str]:
            self.assertEqual(tool, "replace_in_file")
            self.assertIn("-    return 'hi'", payload["diff"])
            return (False, "Do not change the quotes")

        res_rej = await execute_qwen_tool(
            "replace_in_file",
            {"path": "hello.py", "old_text": "return 'hi'", "new_text": "return 'hello'"},
            str(self.project_dir),
            "ask_approval",
            reject_cb,
        )
        self.assertIn("rejected", res_rej)
        self.assertIn("return 'hi'", (self.project_dir / "hello.py").read_text(encoding="utf-8"))

        # Ask approval applies edit when user approves
        async def approve_cb(tool: str, summary: str, payload: dict) -> tuple[bool, str]:
            return (True, "Ok")

        res_ok = await execute_qwen_tool(
            "replace_in_file",
            {"path": "hello.py", "old_text": "return 'hi'", "new_text": "return 'hello'"},
            str(self.project_dir),
            "ask_approval",
            approve_cb,
        )
        self.assertIn("applied successfully", res_ok)
        self.assertIn("return 'hello'", (self.project_dir / "hello.py").read_text(encoding="utf-8"))

    def test_cli_builders_and_xml_parser(self) -> None:
        agy_ro = build_agy_command("agy.exe", "Check code", "read_only", model="flash", session_id="conv-123")
        self.assertIn("--sandbox", agy_ro)
        self.assertIn("conv-123", agy_ro)

        agy_auto = build_agy_command("agy.exe", "Fix bug", "full_auto")
        self.assertIn("--dangerously-skip-permissions", agy_auto)

        cur_cmd = build_cursor_command("C:/bin/cursor.cmd", "Implement API", "full_auto")
        self.assertEqual(cur_cmd[:3], ["C:/bin/cursor.cmd", "agent", "-p"])
        self.assertIn("--force", cur_cmd)

        cur_agent_cmd = build_cursor_command("C:/bin/cursor-agent.exe", "Implement API", "read_only")
        self.assertEqual(cur_agent_cmd[:2], ["C:/bin/cursor-agent.exe", "-p"])
        self.assertNotIn("--force", cur_agent_cmd)

        xml_calls = parse_fallback_tool_calls(
            'I will check the files:\n<tool_call>{"name": "list_files", "arguments": {"path": "."}}</tool_call>'
        )
        self.assertEqual(len(xml_calls), 1)
        self.assertEqual(xml_calls[0]["name"], "list_files")

        gh_blob = parse_github_url("https://github.com/anthropics/skills/blob/main/skills/seo-audit/SKILL.md")
        self.assertEqual(gh_blob["kind"], "raw")
        self.assertEqual(gh_blob["name"], "seo-audit")
        self.assertIn("raw.githubusercontent.com/anthropics/skills/main/skills/seo-audit/SKILL.md", gh_blob["url"])

        gh_tree = parse_github_url("https://github.com/anthropics/skills/tree/main/skills")
        self.assertEqual(gh_tree["kind"], "gh_tree")
        self.assertEqual(gh_tree["path"], "skills")

        gh_repo = parse_github_url("https://github.com/anthropics/skills")
        self.assertEqual(gh_repo["kind"], "gh_repo")
        self.assertEqual(gh_repo["repo"], "skills")

    async def test_setup_chooses_engines(self) -> None:
        empty = await self.client.post("/api/setup", json={"engines": [], "qwen_models": []})
        self.assertEqual(empty.status_code, 400)

        saved = await self.client.post(
            "/api/setup",
            json={"engines": ["codex", "cursor", "nope"], "qwen_models": ["should-ignore"]},
        )
        self.assertEqual(saved.status_code, 200)
        body = saved.json()
        self.assertEqual(body["enabled_engines"], ["cursor", "codex"])
        self.assertEqual(body["enabled_qwen_models"], [])

        boot = (await self.client.get("/api/bootstrap")).json()
        self.assertTrue(boot["settings"]["setup_complete"])
        self.assertEqual(boot["settings"]["enabled_engines"], ["cursor", "codex"])

        denied = await self.client.post(
            "/api/agents",
            json={"name": "Extra Qwen", "engine": "qwen", "system_prompt": "no"},
        )
        self.assertEqual(denied.status_code, 400)

        created = await self.client.post(
            "/api/agents",
            json={"name": "Another Codex", "engine": "codex", "system_prompt": "yes"},
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["engine"], "codex")


class SourceLanguageTests(unittest.TestCase):
    def test_program_source_is_english(self) -> None:
        root = Path(__file__).resolve().parent.parent
        banned = []
        for folder, names in (
            (root / "app", "*.py"),
            (root / "static", "*.js"),
            (root / "static", "*.html"),
            (root / "static", "*.css"),
            (root / "tests", "*.py"),
        ):
            for path in folder.glob(names):
                if "locales" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8")
                if any("\u0400" <= ch <= "\u04FF" for ch in text):
                    banned.append(str(path.relative_to(root)))
        self.assertEqual(banned, [])


if __name__ == "__main__":
    unittest.main()
