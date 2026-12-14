"""Publish a managed pointer block so any coding agent can find skills and rules."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from .library import build_prompt_index, iter_role_files, role_from_markdown

START = "<!-- AICC:managed:start -->"
END = "<!-- AICC:managed:end -->"

_GUIDE_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")


def _relative(project: Path, target: str) -> str:
    try:
        return Path(os.path.relpath(target, project)).as_posix()
    except ValueError:
        return Path(target).name


def _role_lines(data_dir: Path, project: Optional[Path] = None) -> list[str]:
    lines: list[str] = []
    for path in iter_role_files(data_dir):
        role = role_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            source_path=str(path),
        )
        shown = _relative(project, role["source_path"]) if project is not None else role["source_path"]
        blurb = role.get("when_to_use") or role.get("description") or role.get("role") or ""
        lines.append(f"- {role['name']} ({role.get('engine') or 'agent'}) — {blurb} — `{shown}`")
    return lines


def render_managed_block(data_dir: Path, project: Optional[Path] = None) -> str:
    index = build_prompt_index(data_dir, [])
    if project is not None:
        for path in list(iter_role_files(data_dir)):
            index = index.replace(str(path), _relative(project, str(path)))
        from .library import iter_skill_files, iter_rule_files

        for path in list(iter_skill_files(data_dir)) + list(iter_rule_files(data_dir)):
            index = index.replace(str(path), _relative(project, str(path)))
    roles = "\n".join(_role_lines(data_dir, project))
    body = "\n".join(
        [
            START,
            "# AI Command Center",
            "",
            "This block is written by AI Command Center. Keep your own notes outside the markers.",
            "Skills and rules are files. Open one when it matches the task. Do not paste every skill into the prompt.",
            "Paths below are relative to this project. If a path is only a file name, read `.aicc/library.path` for the library folder.",
            "",
            index,
            "",
            "## Roles",
            roles or "- (no roles yet)",
            "",
            "Engines that cannot open files should call load_skill(name) for a single entry.",
            END,
            "",
        ]
    )
    return body


def upsert_managed_block(path: Path, block: str) -> None:
    """Insert or replace only the marked block. Other text in the file stays."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    start = existing.find(START)
    end = existing.find(END)
    if start != -1 and end != -1 and end >= start:
        end_pos = end + len(END)
        updated = existing[:start].rstrip() + "\n\n" + block.strip() + "\n" + existing[end_pos:].lstrip("\n")
        if not existing[:start].strip():
            updated = block.strip() + "\n" + existing[end_pos:].lstrip("\n")
    elif existing.strip():
        updated = existing.rstrip() + "\n\n" + block.strip() + "\n"
    else:
        updated = block.strip() + "\n"
    if path.is_file():
        current = path.read_text(encoding="utf-8", errors="replace")
        if current == updated:
            return
    path.write_text(updated, encoding="utf-8")


def _cursor_rule(block: str) -> str:
    return "\n".join(
        [
            "---",
            "description: Pointer to AI Command Center skills, roles, and rules. Read a file only when the task needs it.",
            "alwaysApply: false",
            "---",
            "",
            block.strip(),
            "",
        ]
    )


def guides_default_on(project_path: str) -> bool:
    """Existing dirty git trees and projects that already have their own guides stay off."""
    root = Path(project_path)
    if not root.is_dir():
        return False
    if _git_dirty(root):
        return False
    for name in _GUIDE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if START not in text:
            return False
    return True


def _git_dirty(root: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--", "."],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return True
    if result.returncode != 0:
        return False
    return bool(result.stdout.strip())


def _write_library_pointer(root: Path, library: Path) -> None:
    pointer = root / ".aicc" / "library.path"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    text = _relative(root, str(library)) + "\n"
    if pointer.is_file() and pointer.read_text(encoding="utf-8", errors="replace") == text:
        return
    pointer.write_text(text, encoding="utf-8")


def publish_project_guides(project_path: str, data_dir: Optional[Path] = None) -> None:
    root = Path(project_path)
    if not root.is_dir():
        return
    library = data_dir or Path(__file__).resolve().parent.parent / "data"
    block = render_managed_block(library, root)
    _write_library_pointer(root, library)
    for name in _GUIDE_FILES:
        upsert_managed_block(root / name, block)
    rules_dir = root / ".cursor" / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    rule_path = rules_dir / "ai-command-center.mdc"
    rule_text = _cursor_rule(block)
    if not rule_path.is_file() or rule_path.read_text(encoding="utf-8", errors="replace") != rule_text:
        rule_path.write_text(rule_text, encoding="utf-8")
