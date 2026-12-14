"""The test workflow and pinned dependencies stay in the repo."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class CiFilesTests(unittest.TestCase):
    def test_requirements_are_pinned(self) -> None:
        lines = [
            line.strip()
            for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertGreaterEqual(len(lines), 4)
        for line in lines:
            self.assertIn("==", line)
            self.assertNotIn(">=", line)

    def test_workflow_runs_pytest_on_windows_and_ubuntu(self) -> None:
        text = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("ubuntu-latest", text)
        self.assertIn("windows-latest", text)
        self.assertIn("python-version: \"3.12\"", text)
        self.assertIn("pytest", text)
        self.assertIn("requirements.txt", text)
