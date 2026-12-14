"""Model read tools stay inside the project and the skills library."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.runners.qwen_runner import execute_qwen_tool


class ReadRootTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="aicc-read-"))
        self.project = self.tmp / "app"
        self.project.mkdir()
        (self.project / "main.txt").write_text("hello project\n", encoding="utf-8")
        (self.project / ".env").write_text("SECRET=1\n", encoding="utf-8")
        self.data = self.tmp / "data"
        self.data.mkdir()
        (self.data / "command_center.db").write_text("db", encoding="utf-8")
        library = self.data / "library" / "skills" / "demo"
        library.mkdir(parents=True)
        (library / "SKILL.md").write_text("library skill\n", encoding="utf-8")
        self.outside = self.tmp / "outside.txt"
        self.outside.write_text("outside\n", encoding="utf-8")

    async def asyncTearDown(self) -> None:
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    async def _read(self, path: str) -> str:
        return await execute_qwen_tool(
            "read_file",
            {"path": path},
            str(self.project),
            "read_only",
            _allow,
            allowed_dirs=[str(self.project)],
            library_dir=str(self.data),
        )

    async def test_reads_stay_inside_the_project_and_library(self) -> None:
        inside = await self._read("main.txt")
        self.assertIn("hello project", inside)
        skill = await self._read(str(self.data / "library" / "skills" / "demo" / "SKILL.md"))
        self.assertIn("library skill", skill)
        builtin = Path(__file__).resolve().parent.parent / "skills" / "skill-qa" / "SKILL.md"
        if builtin.is_file():
            loaded = await self._read(str(builtin))
            self.assertNotIn("outside the allowed", loaded.lower())

    async def test_secrets_database_and_outside_paths_are_denied(self) -> None:
        for path in (str(self.outside), str(self.data / "command_center.db"), str(self.project / ".env"), str(self.data / "notes.txt")):
            (self.data / "notes.txt").write_text("notes\n", encoding="utf-8")
            result = await self._read(path)
            self.assertIn("outside the allowed", result.lower(), path)
        listed = await execute_qwen_tool(
            "list_files",
            {"path": str(self.outside.parent)},
            str(self.project),
            "read_only",
            _allow,
            allowed_dirs=[str(self.project)],
            library_dir=str(self.data),
        )
        self.assertIn("outside the allowed", listed.lower())


async def _allow(*_args):
    return True, ""
