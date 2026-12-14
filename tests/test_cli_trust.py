"""Board-launched CLIs must not stall on a workspace trust prompt."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from app.runners.cli_runners import (
    build_codex_command,
    build_cursor_command,
    cli_trust_note,
    run_cli_engine,
    trust_antigravity_workspace,
)

CURSOR_TRUST_OUTPUT = """⚠ Workspace Trust Required
Cursor Agent can execute code and access files in this directory.
Do you trust the contents of this directory?
D:\\Herd\\copyfind.net
To proceed, you can either:
• Run 'agent' interactively to decide
• Pass --trust, --yolo, or -f if you trust this directory
"""


class CursorTrustFlagTests(unittest.TestCase):
    def test_trust_is_passed_without_turning_on_force(self) -> None:
        read_only = build_cursor_command("cursor-agent", "Look", "read_only")
        self.assertIn("--trust", read_only)
        self.assertIn("--mode", read_only)
        self.assertNotIn("--force", read_only)
        self.assertNotIn("--yolo", read_only)
        self.assertNotIn("-f", read_only)

        editing = build_cursor_command("C:/Tools/cursor.cmd", "Implement", "full_auto")
        self.assertEqual(editing[:3], ["C:/Tools/cursor.cmd", "agent", "-p"])
        self.assertIn("--trust", editing)
        self.assertIn("--force", editing)
        self.assertEqual(editing.count("--trust"), 1)

        again = build_cursor_command("cursor-agent", "Look", "ask_approval", extra_args="--trust")
        self.assertEqual(again.count("--trust"), 1)

    def test_codex_does_not_persist_trust_from_the_board(self) -> None:
        command = build_codex_command("codex", "Look", "read_only")
        self.assertNotIn("--trust", command)
        self.assertIn("read-only", command)

    def test_sample_cursor_output_is_explained(self) -> None:
        note = cli_trust_note("cursor", CURSOR_TRUST_OUTPUT)
        self.assertIn("--trust", note)
        self.assertIn("not trusted", note.lower())
        self.assertEqual(cli_trust_note("cursor", "Implemented the handler."), "")
        self.assertIn("Claude Code", cli_trust_note("claude", "this workspace has not been trusted"))
        self.assertIn("sandbox", cli_trust_note("codex", "warning: Untrusted project-local configuration is disabled."))
        self.assertIn("agy", cli_trust_note("antigravity", "Do you trust the contents of this project?"))

    def test_antigravity_trust_list_is_exact_and_leaves_other_json_alone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            settings = root / "settings.json"
            folder = root / "project"
            folder.mkdir()
            other = root / "other.json"
            settings.write_text('{"theme": "dark", "trustedWorkspaces": ["C:/already"]}\n', encoding="utf-8")
            self.assertTrue(trust_antigravity_workspace(str(folder), settings))
            self.assertTrue(trust_antigravity_workspace(str(folder), settings))
            saved = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(saved["theme"], "dark")
            self.assertEqual(saved["trustedWorkspaces"], ["C:/already", str(folder.resolve())])

            broken = root / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            before = broken.read_text(encoding="utf-8")
            self.assertFalse(trust_antigravity_workspace(str(folder), broken))
            self.assertEqual(broken.read_text(encoding="utf-8"), before)
            self.assertFalse(other.exists())


class CursorTrustRunTests(unittest.IsolatedAsyncioTestCase):
    async def test_trust_refusal_is_explained_on_the_card(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "app"
            project.mkdir()
            binary = _executable_stub(
                root / "cursor-agent",
                "#!/bin/sh\nprintf '%s\\n' 'Workspace Trust Required'\nprintf '%s\\n' 'Pass --trust if you trust this directory'\nexit 1\n",
                "@echo off\r\necho Workspace Trust Required\r\necho Pass --trust if you trust this directory\r\nexit /b 1\r\n",
            )

            text, _session = await run_cli_engine(
                engine="cursor",
                binary=str(binary),
                prompt="look",
                task_title="look",
                project_path=str(project),
                work_dirs=[str(project)],
                permission_mode="read_only",
                model="",
                session_id="",
                extra_args="",
                on_event=_noop,
                request_approval=_no_approval,
                register_pid=lambda _pid: None,
            )
        self.assertIn("not trusted", text.lower())
        self.assertIn("Workspace Trust Required", text)
        self.assertIn("exit code: 1", text.lower())

    async def test_antigravity_records_the_launch_folder(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            project = root / "app"
            project.mkdir()
            home = root / "home"
            home.mkdir()
            binary = _executable_stub(root / "agy", "#!/bin/sh\nexit 0\n", "@echo off\r\nexit /b 0\r\n")
            previous_home = os.environ.get("HOME")
            previous_profile = os.environ.get("USERPROFILE")
            os.environ["HOME"] = str(home)
            os.environ["USERPROFILE"] = str(home)
            try:
                text, _session = await run_cli_engine(
                    engine="antigravity",
                    binary=str(binary),
                    prompt="look",
                    task_title="look",
                    project_path=str(project),
                    work_dirs=[str(project)],
                    permission_mode="full_auto",
                    model="",
                    session_id="",
                    extra_args="",
                    on_event=_noop,
                    request_approval=_no_approval,
                    register_pid=lambda _pid: None,
                )
            finally:
                _restore_env("HOME", previous_home)
                _restore_env("USERPROFILE", previous_profile)
            saved = json.loads((home / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn(str(project.resolve()), saved["trustedWorkspaces"])
        self.assertNotIn("not trusted", text.lower())


def _executable_stub(path: Path, unix: str, windows: str) -> str:
    """A shell script on Unix, a .cmd on Windows. CreateProcess cannot run a shebang file."""
    if os.name == "nt":
        target = path.with_suffix(".cmd")
        target.write_text(windows, encoding="utf-8")
        return str(target)
    path.write_text(unix, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def _restore_env(name: str, previous: str | None) -> None:
    if previous is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = previous


async def _noop(_kind, _data):
    return None


async def _no_approval(*_args):
    raise AssertionError("this run should not ask for approval")
