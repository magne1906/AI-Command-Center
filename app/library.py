"""Skills, roles, and shared rules stored as files. SQLite is only an index."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from .config import BASE_DIR, DATA_DIR
from .i18n import load_pack
from .presets import DEFAULT_AGENTS, DEFAULT_SKILLS

SKILL_FILE = "SKILL.md"
ROLE_FILE = "ROLE.md"
HIDDEN_KEY = "library_hidden_json"

_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n([\s\S]*)$")


def shipped_skills_dir() -> Path:
    return BASE_DIR / "skills"


def shipped_roles_dir() -> Path:
    return BASE_DIR / "roles"


def shipped_rules_dir() -> Path:
    return BASE_DIR / "rules"


def user_library_root(data_dir: Optional[Path] = None) -> Path:
    return (data_dir or DATA_DIR) / "library"


def _norm(value: str) -> str:
    return " ".join((value or "").split())


def _yaml_value(value: Any) -> str:
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def dump_frontmatter(fields: list[tuple[str, Any]]) -> str:
    lines = ["---"]
    for key, value in fields:
        lines.append(f"{key}: {_yaml_value(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    text = raw.lstrip("\ufeff")
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text.strip()
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        meta[key.strip().lower()] = _parse_yaml_scalar(raw_value.strip())
    return meta, match.group(2).strip()


def _parse_yaml_scalar(raw: str) -> Any:
    if not raw:
        return ""
    if raw[0] in "\"'[{":
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    return raw.strip().strip("\"'")


def skill_markdown(skill: dict[str, Any]) -> str:
    when = (skill.get("when_to_use") or skill.get("when-to-use") or "").strip()
    if not when:
        when = f"Use when this fits: {skill.get('description', '').strip()}".strip()
    header = dump_frontmatter(
        [
            ("name", skill.get("name") or "Skill"),
            ("description", skill.get("description") or ""),
            ("when-to-use", when),
            ("category", skill.get("category") or "General"),
            ("id", skill.get("id") or ""),
        ]
    )
    body = (skill.get("instructions") or "").strip()
    return header + "\n" + body + ("\n" if body else "")


def role_markdown(agent: dict[str, Any]) -> str:
    prompt = (agent.get("system_prompt") or "").strip()
    description = (agent.get("description") or "").strip() or _first_sentence(prompt)
    when = (agent.get("when_to_use") or "").strip() or f"Use when assigning the {agent.get('role') or 'agent'} role."
    header = dump_frontmatter(
        [
            ("name", agent.get("name") or "Role"),
            ("description", description),
            ("when-to-use", when),
            ("id", agent.get("id") or ""),
            ("engine", agent.get("engine") or ""),
            ("role", agent.get("role") or "developer"),
            ("permission_mode", agent.get("permission_mode") or "ask_approval"),
            ("model", agent.get("model") or ""),
            ("avatar_color", agent.get("avatar_color") or "#6366f1"),
            ("icon", agent.get("icon") or "bot"),
            ("skill_ids", list(agent.get("skill_ids") or [])),
            ("api_base_url", agent.get("api_base_url") or ""),
            ("cli_command", agent.get("cli_command") or ""),
        ]
    )
    return header + "\n" + prompt + ("\n" if prompt else "")


def rule_markdown(name: str, description: str, body: str, rule_id: str) -> str:
    header = dump_frontmatter(
        [
            ("name", name),
            ("description", description),
            ("when-to-use", f"Use when this fits: {description}"),
            ("id", rule_id),
        ]
    )
    return header + "\n" + body.strip() + "\n"


def _first_sentence(text: str) -> str:
    clean = " ".join(text.split())
    if not clean:
        return ""
    return clean[:180]


def skill_from_markdown(raw: str, *, fallback_id: str, fallback_name: str, source_path: str) -> dict[str, Any]:
    meta, body = parse_frontmatter(raw)
    name = str(meta.get("name") or fallback_name or fallback_id)
    description = str(meta.get("description") or "")
    if not description:
        description = _first_sentence(body)
    return {
        "id": str(meta.get("id") or fallback_id),
        "name": name,
        "category": str(meta.get("category") or "General"),
        "description": description,
        "when_to_use": str(meta.get("when-to-use") or meta.get("when_to_use") or ""),
        "instructions": body.strip() or raw.strip(),
        "source_path": source_path,
    }


def role_from_markdown(raw: str, *, fallback_id: str, source_path: str) -> dict[str, Any]:
    meta, body = parse_frontmatter(raw)
    skill_ids = meta.get("skill_ids") or []
    if isinstance(skill_ids, str):
        skill_ids = [part.strip() for part in skill_ids.split(",") if part.strip()]
    if not isinstance(skill_ids, list):
        skill_ids = []
    return {
        "id": str(meta.get("id") or fallback_id),
        "name": str(meta.get("name") or fallback_id),
        "description": str(meta.get("description") or ""),
        "when_to_use": str(meta.get("when-to-use") or ""),
        "engine": str(meta.get("engine") or "custom_cli"),
        "role": str(meta.get("role") or "developer"),
        "permission_mode": str(meta.get("permission_mode") or "ask_approval"),
        "model": str(meta.get("model") or ""),
        "avatar_color": str(meta.get("avatar_color") or "#6366f1"),
        "icon": str(meta.get("icon") or "bot"),
        "skill_ids": [str(item) for item in skill_ids if str(item).strip()],
        "api_base_url": str(meta.get("api_base_url") or ""),
        "cli_command": str(meta.get("cli_command") or ""),
        "system_prompt": body.strip(),
        "source_path": source_path,
    }


def ensure_shipped_files() -> None:
    """Write built-in files only when they are missing, so git copies stay intact."""
    for skill in DEFAULT_SKILLS:
        path = shipped_skills_dir() / skill["id"] / SKILL_FILE
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(skill_markdown(skill), encoding="utf-8")
    for agent in DEFAULT_AGENTS:
        path = shipped_roles_dir() / agent["id"] / ROLE_FILE
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(role_markdown(agent), encoding="utf-8")
    rules = shipped_rules_dir()
    shared = rules / "shared.md"
    if not shared.is_file():
        rules.mkdir(parents=True, exist_ok=True)
        shared.write_text(
            rule_markdown(
                "Shared board rules",
                "Rules every agent on this board should follow.",
                "\n".join(
                    [
                        "- Stay inside the task working folders.",
                        "- Windows paths may contain backslashes. Treat them as normal paths.",
                        "- Do not remove notes that sit outside the AI Command Center managed block in AGENTS.md, CLAUDE.md, or GEMINI.md.",
                        "- Read a skill or rule file only when the task needs it. The prompt lists names, not the full text.",
                        "- Prefer a small edit, then say what changed and how it was checked.",
                    ]
                ),
                "rules-shared",
            ),
            encoding="utf-8",
        )


def _known_skill_texts(skill_id: str) -> set[str]:
    known: set[str] = set()
    preset = next((item for item in DEFAULT_SKILLS if item["id"] == skill_id), None)
    if preset:
        for key in ("name", "category", "description", "instructions"):
            known.add(_norm(str(preset.get(key) or "")))
    for lang in ("uk", "ru", "es", "pt"):
        pack = (load_pack(lang).get("skills") or {}).get(skill_id) or {}
        for key in ("name", "category", "description", "instructions"):
            if pack.get(key):
                known.add(_norm(str(pack[key])))
    known.discard("")
    return known


def _known_agent_texts(agent_id: str) -> set[str]:
    known: set[str] = set()
    preset = next((item for item in DEFAULT_AGENTS if item["id"] == agent_id), None)
    if preset:
        known.add(_norm(str(preset.get("name") or "")))
        known.add(_norm(str(preset.get("system_prompt") or "")))
    for lang in ("uk", "ru", "es", "pt"):
        pack = (load_pack(lang).get("agents") or {}).get(agent_id) or {}
        for key in ("name", "system_prompt"):
            if pack.get(key):
                known.add(_norm(str(pack[key])))
    known.discard("")
    return known


def _skill_is_user_edit(row: dict[str, Any]) -> bool:
    preset = next((item for item in DEFAULT_SKILLS if item["id"] == row["id"]), None)
    if preset is None:
        return True
    known = _known_skill_texts(row["id"])
    for key in ("name", "category", "description", "instructions"):
        if _norm(str(row.get(key) or "")) not in known:
            return True
    return False


def _agent_is_user_edit(row: dict[str, Any]) -> bool:
    preset = next((item for item in DEFAULT_AGENTS if item["id"] == row["id"]), None)
    if preset is None:
        return True
    known = _known_agent_texts(row["id"])
    if _norm(str(row.get("name") or "")) not in known:
        return True
    if _norm(str(row.get("system_prompt") or "")) not in known:
        return True
    for key in ("engine", "role", "permission_mode", "model", "api_base_url", "cli_command"):
        if str(row.get(key) or "") != str(preset.get(key) or ""):
            return True
    if list(row.get("skill_ids") or []) != list(preset.get("skill_ids") or []):
        return True
    return False


def hidden_ids(db: Any) -> set[str]:
    raw = db.get_settings_dict().get(HIDDEN_KEY, "")
    if not raw:
        return set()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return set()
    if not isinstance(parsed, list):
        return set()
    return {str(item) for item in parsed if str(item).strip()}


def set_hidden_ids(db: Any, ids: set[str]) -> None:
    db.set_settings({HIDDEN_KEY: json.dumps(sorted(ids), ensure_ascii=False)})


def write_user_skill(data_dir: Path, skill: dict[str, Any]) -> Path:
    folder = user_library_root(data_dir) / "skills" / skill["id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / SKILL_FILE
    path.write_text(skill_markdown(skill), encoding="utf-8")
    return path


def write_user_role(data_dir: Path, agent: dict[str, Any]) -> Path:
    folder = user_library_root(data_dir) / "roles" / agent["id"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ROLE_FILE
    path.write_text(role_markdown(agent), encoding="utf-8")
    return path


def export_skill_if_edited(data_dir: Path, skill: dict[str, Any]) -> None:
    if not skill.get("id") or not _skill_is_user_edit(skill):
        return
    dest = user_library_root(data_dir) / "skills" / skill["id"] / SKILL_FILE
    if dest.is_file():
        return
    write_user_skill(data_dir, skill)


def export_agent_if_edited(data_dir: Path, agent: dict[str, Any]) -> None:
    if not agent.get("id") or not _agent_is_user_edit(agent):
        return
    dest = user_library_root(data_dir) / "roles" / agent["id"] / ROLE_FILE
    if dest.is_file():
        return
    safe = dict(agent)
    safe.pop("api_key", None)
    write_user_role(data_dir, safe)


def hide_record(db: Any, record_id: str) -> None:
    ids = hidden_ids(db)
    ids.add(record_id)
    set_hidden_ids(db, ids)
    root = user_library_root(db.db_path.parent)
    for folder in (root / "skills" / record_id, root / "roles" / record_id):
        if folder.is_dir():
            for child in folder.glob("*"):
                if child.is_file():
                    child.unlink()
            folder.rmdir()


def export_user_edits(db: Any) -> None:
    """Copy DB rows that are real user edits into the library. Never overwrite an existing file."""
    data_dir = db.db_path.parent
    for skill in db.list_skills():
        if not _skill_is_user_edit(skill):
            continue
        dest = user_library_root(data_dir) / "skills" / skill["id"] / SKILL_FILE
        if dest.is_file():
            continue
        write_user_skill(data_dir, skill)
    for agent in db.list_agents(mask_secret=False):
        if not _agent_is_user_edit(agent):
            continue
        dest = user_library_root(data_dir) / "roles" / agent["id"] / ROLE_FILE
        if dest.is_file():
            continue
        safe = dict(agent)
        safe["api_key"] = ""
        write_user_role(data_dir, safe)


def _collect_markdown(root: Path, filename: str) -> list[Path]:
    if not root.is_dir():
        return []
    found = [path for path in root.glob(f"*/{filename}") if path.is_file()]
    found.sort()
    return found


def iter_skill_files(data_dir: Path) -> list[Path]:
    by_id: dict[str, Path] = {}
    for path in _collect_markdown(shipped_skills_dir(), SKILL_FILE):
        by_id[path.parent.name] = path
    for path in _collect_markdown(user_library_root(data_dir) / "skills", SKILL_FILE):
        by_id[path.parent.name] = path
    return list(by_id.values())


def iter_role_files(data_dir: Path) -> list[Path]:
    by_id: dict[str, Path] = {}
    for path in _collect_markdown(shipped_roles_dir(), ROLE_FILE):
        by_id[path.parent.name] = path
    for path in _collect_markdown(user_library_root(data_dir) / "roles", ROLE_FILE):
        by_id[path.parent.name] = path
    return list(by_id.values())


def iter_rule_files(data_dir: Path) -> list[Path]:
    by_name: dict[str, Path] = {}
    for root in (shipped_rules_dir(), user_library_root(data_dir) / "rules"):
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.md")):
            by_name[path.name] = path
    return list(by_name.values())


def load_skill_record(name_or_id: str, data_dir: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """On-demand read of one skill, role, or rule. Used by engines that cannot open files."""
    needle = (name_or_id or "").strip().lower()
    if not needle:
        return None
    root = data_dir or DATA_DIR
    records: list[dict[str, Any]] = []
    for path in iter_skill_files(root):
        record = skill_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            fallback_name=path.parent.name,
            source_path=str(path),
        )
        records.append(record)
    for path in iter_role_files(root):
        role = role_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            source_path=str(path),
        )
        records.append(
            {
                "id": role["id"],
                "name": role["name"],
                "description": role.get("description") or "",
                "instructions": role.get("system_prompt") or "",
                "source_path": role["source_path"],
                "kind": "role",
            }
        )
    for path in iter_rule_files(root):
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        records.append(
            {
                "id": str(meta.get("id") or path.stem),
                "name": str(meta.get("name") or path.stem),
                "description": str(meta.get("description") or ""),
                "instructions": body.strip(),
                "source_path": str(path),
                "kind": "rule",
            }
        )
    for record in records:
        haystacks = {
            str(record.get("id") or "").lower(),
            str(record.get("name") or "").lower(),
            Path(str(record.get("source_path") or "")).parent.name.lower(),
        }
        if needle in haystacks:
            return record
    return None


def build_prompt_index(data_dir: Path, required_ids: list[str]) -> str:
    """Name, description, and path only. Full text stays in the files."""
    from .i18n import tr

    required = set(required_ids)
    skills: list[dict[str, Any]] = []
    for path in iter_skill_files(data_dir):
        record = skill_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            fallback_name=path.parent.name,
            source_path=str(path),
        )
        skills.append(record)
    rules: list[tuple[str, str, str]] = []
    for path in iter_rule_files(data_dir):
        meta, _body = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        rules.append((str(meta.get("name") or path.stem), str(meta.get("description") or ""), str(path)))

    def line(record: dict[str, Any]) -> str:
        blurb = record.get("when_to_use") or record.get("description") or ""
        return f"- {record['name']} — {blurb} — `{record['source_path']}`"

    required_lines = [line(item) for item in skills if item["id"] in required]
    other_lines = [line(item) for item in skills if item["id"] not in required]
    rule_lines = [f"- {name} — {desc} — `{path}`" for name, desc, path in rules]
    parts = [
        tr("### Skills and rules index"),
        tr("Read a file only when it fits this task. The full skill text is not in this prompt."),
        tr("If you cannot open files, call load_skill with the name or id."),
    ]
    if required_lines:
        parts.append(tr("Required for this task (read these first):"))
        parts.extend(required_lines)
    if other_lines:
        parts.append(tr("Other skills:"))
        parts.extend(other_lines)
    if rule_lines:
        parts.append(tr("Rules:"))
        parts.extend(rule_lines)
    return "\n".join(parts)


def reindex_database(db: Any) -> None:
    """Files win. API keys already stored in SQLite are left in place."""
    ensure_shipped_files()
    data_dir = db.db_path.parent
    hidden = hidden_ids(db)
    for path in iter_skill_files(data_dir):
        record = skill_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            fallback_name=path.parent.name,
            source_path=str(path),
        )
        if record["id"] in hidden:
            continue
        db.upsert_skill_from_file(record)
    for path in iter_role_files(data_dir):
        record = role_from_markdown(
            path.read_text(encoding="utf-8", errors="replace"),
            fallback_id=path.parent.name,
            source_path=str(path),
        )
        if record["id"] in hidden:
            continue
        db.upsert_agent_from_file(record)
    for hidden_id in hidden:
        db.delete_skill(hidden_id, remove_files=False)
        db.delete_agent(hidden_id, remove_files=False)


def sync_library(db: Any) -> None:
    ensure_shipped_files()
    export_user_edits(db)
    reindex_database(db)
