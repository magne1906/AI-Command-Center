"""A supervised launcher restarts main.py itself. Otherwise a detached helper does."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.updater import (
    RESTART_EXIT_CODE,
    is_supervised,
    launch_restart,
    prepare_restart,
    restart_exit_code,
    windows_restart_creationflags,
)


class RestartExitTests(unittest.TestCase):
    def test_supervised_launcher_exits_75_and_does_not_spawn(self) -> None:
        env = {"AICC_SUPERVISED": "1"}
        self.assertTrue(is_supervised(env))
        self.assertEqual(restart_exit_code(env), RESTART_EXIT_CODE)
        self.assertEqual(RESTART_EXIT_CODE, 75)
        with patch("app.updater.subprocess.Popen") as popen:
            code = prepare_restart("127.0.0.1", 8766, Path("."), env)
        self.assertEqual(code, 75)
        popen.assert_not_called()

    def test_unsupervised_restart_spawns_the_helper_and_exits_0(self) -> None:
        env = {}
        self.assertFalse(is_supervised(env))
        self.assertEqual(restart_exit_code(env), 0)
        with patch("app.updater.subprocess.Popen") as popen:
            code = prepare_restart("0.0.0.0", 8766, Path("."), env)
        self.assertEqual(code, 0)
        popen.assert_called_once()
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[1], "-c")
        self.assertIn("main.py", cmd[2])
        self.assertIn("8766", cmd)

    def test_windows_fallback_breaks_away_into_a_new_console(self) -> None:
        flags = windows_restart_creationflags(breakaway=True)
        self.assertTrue(flags & 0x01000000)
        self.assertTrue(flags & 0x00000010)
        self.assertFalse(flags & 0x00000008)
        plain = windows_restart_creationflags(breakaway=False)
        self.assertFalse(plain & 0x01000000)
        self.assertTrue(plain & 0x00000010)

    def test_windows_helper_retries_without_breakaway(self) -> None:
        calls: list[int] = []

        def fake_popen(*_args, **kwargs):
            flags = int(kwargs.get("creationflags") or 0)
            calls.append(flags)
            if flags & 0x01000000:
                raise OSError("breakaway denied")

            class Proc:
                pass

            return Proc()

        with patch.dict(os.environ, {"AICC_SUPERVISED": ""}, clear=False):
            os.environ.pop("AICC_SUPERVISED", None)
            with patch("app.updater.os.name", "nt"):
                with patch("app.updater.subprocess.Popen", fake_popen):
                    launch_restart("127.0.0.1", 8766, Path("."))
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0] & 0x01000000)
        self.assertFalse(calls[1] & 0x01000000)
        self.assertTrue(calls[1] & 0x00000010)

    def test_launchers_loop_on_the_restart_code(self) -> None:
        root = Path(__file__).resolve().parent.parent
        bat = (root / "start.bat").read_text(encoding="utf-8")
        ps1 = (root / "start.ps1").read_text(encoding="utf-8")
        shell = (root / "start.sh").read_text(encoding="utf-8")
        for text in (bat, ps1, shell):
            self.assertIn("AICC_SUPERVISED", text)
            self.assertIn("75", text)
            self.assertNotIn("8765", text)
        lines = [line.strip() for line in bat.splitlines()]
        self.assertLess(lines.index("python main.py --open"), lines.index("if not errorlevel 75 goto done"))
        self.assertLess(lines.index("if not errorlevel 75 goto done"), lines.index("python main.py"))
