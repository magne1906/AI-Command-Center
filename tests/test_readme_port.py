"""Install docs describe the real port choice and the supervised launcher."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ReadmePortTests(unittest.TestCase):
    def test_both_readmes_explain_8766_and_the_restart_loop(self) -> None:
        for name in ("README.md", "README.uk.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("find_free_port", text)
            self.assertIn("8766", text)
            self.assertIn("8765", text)
            self.assertIn("AICC_SUPERVISED=1", text)
            self.assertIn("75", text)
            self.assertIn("python main.py --open", text)
            self.assertNotIn("http://127.0.0.1:8765`.", text)
