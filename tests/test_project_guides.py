"""Optional project guide files, relative paths, and prompt fallback."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from app.project_guides import START, guides_default_on, publish_project_guides, render_managed_block
from app.runners.manager import RunManager


class ProjectGuideTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        (self.library / "skills" / "review").mkdir(parents=True)
        (self.library / "skills" / "review" / "SKILL.md").write_text(
            "---\nname: Review\ndescription: Look at a diff\n---\n\nRead the diff.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dirty_repo_and_existing_notes_stay_off(self) -> None:
        project = self.root / "app"
        project.mkdir()
        subprocess.run(["git", "init"], cwd=project, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=project, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=project, check=True)
        (project / "main.py").write_text("print(1)\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=project, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=project, check=True, capture_output=True)
        (project / "main.py").write_text("print(2)\n", encoding="utf-8")
        self.assertFalse(guides_default_on(str(project)))

    def test_publish_uses_relative_paths_and_skips_unchanged_bytes(self) -> None:
        project = self.root / "fresh"
        project.mkdir()
        self.assertTrue(guides_default_on(str(project)))
        publish_project_guides(str(project), self.library)
        agents = (project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn(START, agents)
        self.assertNotIn(str(self.library.resolve()), agents)
        self.assertTrue((project / ".aicc" / "library.path").is_file())
        before = (project / "AGENTS.md").read_bytes()
        stamp = (project / "AGENTS.md").stat().st_mtime_ns
        publish_project_guides(str(project), self.library)
        self.assertEqual((project / "AGENTS.md").read_bytes(), before)
        self.assertEqual((project / "AGENTS.md").stat().st_mtime_ns, stamp)

    def test_prompt_carries_the_guide_when_files_are_not_written(self) -> None:
        block = render_managed_block(self.library, self.root / "fresh")
        manager = RunManager.__new__(RunManager)
        manager.db = type("DB", (), {"list_messages": lambda self, task_id: []})()
        prompt = manager._build_cli_prompt(
            {"id": "t", "title": "Check", "description": ""},
            {"system_prompt": ""},
            "Do the task",
            [str(self.root)],
            "",
            block,
        )
        self.assertIn(START, prompt)
        self.assertIn("Skills and rules index", prompt)
        self.assertIn("Do the task", prompt)
