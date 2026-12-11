"""Publish a managed pointer block so any coding agent can find skills and rules."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .library import build_prompt_index, iter_role_files, role_from_markdown

START = "<!-- AICC:managed:start -->"
END = "<!-- AICC:managed:end -->"

_GUIDE_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")


def _role_lines(data_dir: Path) -> list[str]:
    lines: list[str] = []
    for path in iter_role_files(data_dir):
        role = role_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            source_path=str(path),
        )
        blurb = role.get("when_to_use") or role.get("description") or role.get("role") or ""
        lines.append(f"- {role['name']} ({role.get('engine') or 'agent'}) — {blurb} — `{role['source_path']}`")
    return lines


def render_managed_block(data_dir: Path) -> str:
    index = build_prompt_index(data_dir, [])
    roles = "\n".join(_role_lines(data_dir))
    body = "\n".join(
        [
            START,
            "# AI Command Center",
            "",
            "This block is written by AI Command Center. Keep your own notes outside the markers.",
            "Skills and rules are files. Open one when it matches the task. Do not paste every skill into the prompt.",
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


def publish_project_guides(project_path: str, data_dir: Optional[Path] = None) -> None:
    root = Path(project_path)
    if not root.is_dir():
        return
    library = data_dir or Path(__file__).resolve().parent.parent / "data"
    block = render_managed_block(library)
    for name in _GUIDE_FILES:
        upsert_managed_block(root / name, block)
    rules_dir = root / ".cursor" / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "ai-command-center.mdc").write_text(_cursor_rule(block), encoding="utf-8")
