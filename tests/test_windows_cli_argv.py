"""Windows .CMD shims must not eat the composed prompt at the first newline."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from app.config import AppSettings
from app.database import Database
from app.i18n import current_lang, reply_directive
from app.runners.cli_runners import build_agy_command, build_claude_command, build_cursor_command
from app.runners.manager import RunManager
from app.runners.win_launch import prepare_launch, subprocess_argv


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


class WindowsCursorArgvTests(unittest.TestCase):
    def _install(self, root: Path) -> Path:
        cmd = root / "cursor-agent.CMD"
        cmd.write_text(
            '@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cursor-agent.ps1" %*\r\n',
            encoding="utf-8",
        )
        old = root / "versions" / "2026.11.01-aaaaaaa"
        new = root / "versions" / "2026.12.10-878bda3"
        _touch(old / "node.exe")
        _touch(old / "index.js")
        _touch(new / "node.exe")
        _touch(new / "index.js")
        return cmd

    def test_composed_prompt_survives_as_one_argument_after_the_flags(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            binary = self._install(root)
            db = Database(root / "board.db")
            manager = RunManager(db, AppSettings())
            title = (
                "\u041f\u0440\u043e\u0432\u0435\u0440\u044c \u043f\u0440\u043e\u0435\u043a\u0442, "
                "\u043d\u0430\u0439\u0434\u0438 \u0434\u044b\u0440\u044b \u0438 "
                "\u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0438 \u0432\u0430\u0440\u0438\u0430\u043d\u0442\u044b "
                "\u0438\u0441\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u044f"
            )
            request = title + '...\nLook at "quotes" & whoami | more > out.txt ^ %TEMP% < in'
            token = current_lang.set("ru")
            try:
                prompt = manager._build_cli_prompt(
                    {"id": "missing-task", "title": title, "description": "Look at storage.", "handoff_brief": ""},
                    {"name": "Cursor", "system_prompt": "Review the code.\nLook for holes."},
                    request,
                    [r"D:\Herd\copyfind.net"],
                    "### Skills\n- skill-qa",
                )
            finally:
                current_lang.reset(token)

            preamble = reply_directive("ru")
            self.assertTrue(prompt.startswith(preamble))
            self.assertNotIn("\n", preamble)
            self.assertLess(prompt.find("\n"), prompt.find(title))
            self.assertIn("skill-qa", prompt)
            self.assertIn("Look for holes.", prompt)
            self.assertIn(request, prompt)

            built = build_cursor_command(str(binary), prompt, "read_only")
            argv, env = prepare_launch(built, windows=True)

        self.assertTrue(argv[0].endswith("node.exe"))
        self.assertIn("2026.12.10-878bda3", argv[0])
        self.assertTrue(argv[1].endswith("index.js"))
        self.assertNotIn("cmd.exe", [Path(item).name.lower() for item in argv])
        self.assertEqual(argv[-1], prompt)
        self.assertLess(argv.index("--trust"), argv.index(prompt))
        self.assertLess(argv.index("--mode"), argv.index(prompt))
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        self.assertNotIn("--force", argv)

        line = subprocess.list2cmdline(argv)
        self.assertLess(line.find("--trust"), line.find("\n"))
        self.assertIn(title, line)
        self.assertIn(reply_directive("ru"), line)
        self.assertIn("& whoami", line)

        broken = subprocess.list2cmdline(["cmd.exe", "/c", str(binary), "-p", prompt, "--trust"])
        self.assertLess(broken.find("\n"), broken.find("--trust"))
        self.assertIsNotNone(env)
        assert env is not None
        self.assertEqual(env["CURSOR_INVOKED_AS"], "cursor-agent.CMD")

    def test_other_clis_keep_a_multiline_prompt_off_cmd_exe(self) -> None:
        prompt = 'First line only\nTask: fix "a & b" | sort > out.txt'
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            node = root / "node.exe"
            script = root / "cli.js"
            _touch(node)
            _touch(script)
            cmd = root / "claude.CMD"
            cmd.write_text(f'@echo off\r\n"%~dp0node.exe" "%~dp0cli.js" %*\r\n', encoding="utf-8")
            built = build_claude_command(str(cmd), prompt, "read_only")
            argv = subprocess_argv(built, windows=True)
            agy = subprocess_argv(build_agy_command(str(cmd), prompt, "read_only"), windows=True)

        self.assertEqual(argv[-1], prompt)
        self.assertTrue(argv[0].endswith("node.exe"))
        self.assertLess(argv.index("--permission-mode"), argv.index(prompt))
        self.assertNotIn("cmd.exe", [Path(item).name.lower() for item in argv])
        self.assertEqual(agy[-2:], ["-p", prompt])
        self.assertLess(agy.index("--output-format"), agy.index("-p"))
        self.assertLess(agy.index("--sandbox"), agy.index("-p"))
        self.assertNotIn("\n", subprocess.list2cmdline(argv[: argv.index(prompt)]))

    def test_dp0_expansion_keeps_a_users_path(self) -> None:
        from app.runners.win_launch import _expand_dp0

        expanded = _expand_dp0("%~dp0cli.js", Path("C:\\Users\\runner\\AppData\\Local\\Temp\\shim"))
        text = str(expanded)
        self.assertIn("cli.js", text)
        self.assertIn("Users", text)
        self.assertNotIn("%~dp0", text)
