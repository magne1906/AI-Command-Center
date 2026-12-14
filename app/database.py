from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .config import DATA_DIR, DB_PATH
from .presets import DEFAULT_AGENTS, DEFAULT_SKILLS


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _duration_ms(started_at: str, ended_at: str) -> Optional[int]:
    if not started_at or not ended_at:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(ended_at)
    except ValueError:
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def parse_skill_markdown(raw_md: str, fallback_name: str = "New skill") -> dict[str, str]:
    """Parses optional YAML frontmatter (name, description, category) and Markdown body from SKILL.md."""
    text = raw_md.strip()
    name = fallback_name
    description = ""
    category = "Imported"
    when_to_use = ""
    body = text

    fm_match = re.match(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n([\s\S]*)$", text)
    if fm_match:
        fm_text, body = fm_match.group(1), fm_match.group(2).strip()
        for line in fm_text.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                k_clean = k.strip().lower()
                v_clean = v.strip()
                if k_clean == "name" and v_clean and v_clean not in (">-", "|"):
                    name = _unquote_scalar(v_clean)
                elif k_clean == "description" and v_clean and v_clean not in (">-", "|"):
                    description = _unquote_scalar(v_clean)
                elif k_clean in ("when-to-use", "when_to_use") and v_clean:
                    when_to_use = _unquote_scalar(v_clean)
                elif k_clean == "category" and v_clean:
                    category = _unquote_scalar(v_clean)

    if not description:
        first_para = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")), "")
        description = first_para[:180]

    return {
        "name": name,
        "category": category,
        "description": description,
        "when_to_use": when_to_use,
        "instructions": body or text,
    }


def _unquote_scalar(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        try:
            parsed = json.loads(text)
            if isinstance(parsed, str):
                return parsed
        except json.JSONDecodeError:
            return text[1:-1]
    return text


def _loads_list(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return []


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl_type: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    extra_dirs_json TEXT NOT NULL DEFAULT '[]',
                    description TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#6366f1',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skills (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'General',
                    description TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agents (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'developer',
                    avatar_color TEXT NOT NULL DEFAULT '#6366f1',
                    icon TEXT NOT NULL DEFAULT 'bot',
                    model TEXT NOT NULL DEFAULT '',
                    permission_mode TEXT NOT NULL DEFAULT 'ask_approval',
                    system_prompt TEXT NOT NULL DEFAULT '',
                    extra_args TEXT NOT NULL DEFAULT '',
                    api_base_url TEXT NOT NULL DEFAULT '',
                    api_key TEXT NOT NULL DEFAULT '',
                    cli_command TEXT NOT NULL DEFAULT '',
                    skill_ids_json TEXT NOT NULL DEFAULT '[]',
                    work_dirs_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'todo',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
                    permission_mode TEXT NOT NULL DEFAULT 'ask_approval',
                    external_session_id TEXT NOT NULL DEFAULT '',
                    handoff_brief TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    work_dirs_json TEXT NOT NULL DEFAULT '[]',
                    skill_ids_json TEXT NOT NULL DEFAULT '[]',
                    position INTEGER NOT NULL DEFAULT 0,
                    active_run_id TEXT NOT NULL DEFAULT '',
                    blocked_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    run_id TEXT NOT NULL DEFAULT '',
                    sender_type TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    engine TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    run_id TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS run_queue (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    project_id TEXT NOT NULL,
                    project_key TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT '',
                    seq INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, status, position);
                CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_approvals_task ON approvals(task_id, status);
                CREATE INDEX IF NOT EXISTS idx_run_queue_seq ON run_queue(seq);
                """
            )
            from .schema_migrations import apply_migrations

            apply_migrations(conn, self._ensure_column)

            now = utc_now()
            for sk in DEFAULT_SKILLS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO skills (id, name, category, description, instructions, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sk["id"], sk["name"], sk["category"], sk["description"], sk["instructions"], now, now),
                )

            for preset in DEFAULT_AGENTS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO agents
                    (id, name, engine, role, avatar_color, icon, model, permission_mode, system_prompt, extra_args, api_base_url, skill_ids_json, work_dirs_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, '[]', ?)
                    """,
                    (
                        preset["id"],
                        preset["name"],
                        preset["engine"],
                        preset["role"],
                        preset["avatar_color"],
                        preset["icon"],
                        preset["model"],
                        preset["permission_mode"],
                        preset["system_prompt"],
                        preset.get("api_base_url", ""),
                        json.dumps(preset.get("skill_ids", []), ensure_ascii=False),
                        now,
                    ),
                )

            self._export_user_library(conn)

            rev = conn.execute("SELECT value FROM settings WHERE key = 'content_rev'").fetchone()
            if not rev or rev[0] != "en-1":
                for sk in DEFAULT_SKILLS:
                    conn.execute(
                        """
                        UPDATE skills
                        SET name = ?, category = ?, description = ?, instructions = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (sk["name"], sk["category"], sk["description"], sk["instructions"], now, sk["id"]),
                    )
                for preset in DEFAULT_AGENTS:
                    conn.execute(
                        "UPDATE agents SET name = ?, system_prompt = ? WHERE id = ?",
                        (preset["name"], preset["system_prompt"], preset["id"]),
                    )
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('content_rev', 'en-1') "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                )

            count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if count == 0:
                default_proj_path = str(DATA_DIR.parent)
                conn.execute(
                    """
                    INSERT INTO projects (id, name, path, extra_dirs_json, description, color, created_at, updated_at)
                    VALUES (?, ?, ?, '[]', ?, ?, ?, ?)
                    """,
                    (
                        "proj-win-board",
                        "AI Command Center (win)",
                        default_proj_path,
                        "This local agent board",
                        "#6366f1",
                        now,
                        now,
                    ),
                )
            conn.commit()
        from .library import sync_library

        sync_library(self)

    def _export_user_library(self, conn: sqlite3.Connection) -> None:
        """Write real user edits to files before built-in text is refreshed."""
        from .library import export_agent_if_edited, export_skill_if_edited

        skill_rows = [dict(row) for row in conn.execute("SELECT * FROM skills").fetchall()]
        for row in skill_rows:
            export_skill_if_edited(self.db_path.parent, row)
        for row in conn.execute("SELECT * FROM agents").fetchall():
            item = dict(row)
            item["skill_ids"] = _loads_list(item.get("skill_ids_json"))
            item["work_dirs"] = _loads_list(item.get("work_dirs_json"))
            export_agent_if_edited(self.db_path.parent, item)

    # --- Settings ---
    def get_settings_dict(self) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def set_settings(self, values: dict[str, str]) -> None:
        with self._lock, self._connect() as conn:
            for k, v in values.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, str(v)),
                )
            conn.commit()

    # --- Projects ---
    @staticmethod
    def _deserialize_project(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["extra_dirs"] = _loads_list(d.pop("extra_dirs_json", "[]"))
        d["publish_guides"] = bool(int(d.get("publish_guides") or 0))
        d["use_worktrees"] = bool(int(d.get("use_worktrees") or 0))
        d["folder_missing"] = not Path(d.get("path") or "").is_dir()
        return d

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS task_count,
                       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'in_progress') AS running_count
                FROM projects p
                ORDER BY p.created_at ASC
                """
            ).fetchall()
            return [self._deserialize_project(r) for r in rows]

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._deserialize_project(row) if row else None

    def create_project(
        self,
        name: str,
        path: str,
        description: str = "",
        color: str = "#6366f1",
        extra_dirs: Optional[list[str]] = None,
        publish_guides: Optional[bool] = None,
        use_worktrees: Optional[bool] = None,
    ) -> dict[str, Any]:
        from .project_guides import guides_default_on

        pid = f"proj-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        extra_json = json.dumps(extra_dirs or [], ensure_ascii=False)
        guides = guides_default_on(path) if publish_guides is None else bool(publish_guides)
        trees = 1 if use_worktrees else 0
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, path, extra_dirs_json, description, color, publish_guides, use_worktrees, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, name.strip(), path.strip(), extra_json, description.strip(), color, 1 if guides else 0, trees, now, now),
            )
            conn.commit()
        return self.get_project(pid)  # type: ignore[return-value]

    def update_project(self, project_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {"name", "path", "description", "color"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "extra_dirs" and v is not None:
                updates["extra_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "publish_guides" and v is not None:
                updates["publish_guides"] = 1 if v else 0
            elif k == "use_worktrees" and v is not None:
                updates["use_worktrees"] = 1 if v else 0
            elif k in allowed and v is not None:
                updates[k] = v
        if not updates:
            return self.get_project(project_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [project_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_project(project_id)

    def relocate_project(self, project_id: str, new_path: str, apply: bool) -> Optional[dict[str, Any]]:
        from .i18n import tr
        from .relocate import build_relocate_plan, validate_directory

        project = self.get_project(project_id)
        if not project:
            return None
        target = validate_directory(new_path)
        resolved = str(target)
        same = project["path"] == resolved
        old = Path(project["path"])
        try:
            same = same or (old.exists() and old.resolve() == target)
        except OSError:
            pass
        if same:
            raise ValueError(tr("That is already the project folder."))
        plan = build_relocate_plan(
            project["path"],
            resolved,
            self.list_tasks(project_id),
            self.list_agents(mask_secret=True),
            list(project.get("extra_dirs") or []),
        )
        plan["apply"] = apply
        if not apply:
            return plan
        self.update_project(project_id, {"path": resolved, "extra_dirs": plan["extra_dirs"]})
        for item in plan["task_updates"]:
            self._set_work_dirs("tasks", item["id"], item["work_dirs"])
        for item in plan["agent_updates"]:
            self._set_work_dirs("agents", item["id"], item["work_dirs"])
        plan["project"] = self.get_project(project_id)
        return plan

    def _set_work_dirs(self, table: str, row_id: str, dirs: list[str]) -> None:
        if table not in ("tasks", "agents"):
            return
        payload = json.dumps(dirs, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE {table} SET work_dirs_json = ? WHERE id = ?", (payload, row_id))
            conn.commit()

    def delete_project(self, project_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Skills ---
    def list_skills(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM skills ORDER BY category ASC, name ASC").fetchall()
            return [dict(r) for r in rows]

    def get_skill(self, skill_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
            return dict(row) if row else None

    def get_skills_by_ids(self, skill_ids: list[str]) -> list[dict[str, Any]]:
        if not skill_ids:
            return []
        unique_ids = list(dict.fromkeys(skill_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM skills WHERE id IN ({placeholders})", unique_ids).fetchall()
            by_id = {r["id"]: dict(r) for r in rows}
            return [by_id[sid] for sid in unique_ids if sid in by_id]

    def create_skill(self, data: dict[str, Any]) -> dict[str, Any]:
        sid = data.get("id") or f"skill-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO skills (id, name, category, description, instructions, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    data["name"].strip(),
                    (data.get("category") or "General").strip(),
                    (data.get("description") or "").strip(),
                    (data.get("instructions") or "").strip(),
                    now,
                    now,
                ),
            )
            conn.commit()
        created = self.get_skill(sid)
        if created:
            from .library import write_user_skill

            created["when_to_use"] = (data.get("when_to_use") or "").strip()
            path = write_user_skill(self.db_path.parent, created)
            self._set_source_path("skills", sid, str(path))
            created = self.get_skill(sid)
        return created  # type: ignore[return-value]

    def upsert_skill_from_file(self, data: dict[str, Any]) -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT id FROM skills WHERE id = ?", (data["id"],)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE skills
                    SET name = ?, category = ?, description = ?, instructions = ?, source_path = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        data["name"],
                        data.get("category") or "General",
                        data.get("description") or "",
                        data.get("instructions") or "",
                        data.get("source_path") or "",
                        now,
                        data["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO skills (id, name, category, description, instructions, source_path, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        data["id"],
                        data["name"],
                        data.get("category") or "General",
                        data.get("description") or "",
                        data.get("instructions") or "",
                        data.get("source_path") or "",
                        now,
                        now,
                    ),
                )
            conn.commit()

    def _set_source_path(self, table: str, row_id: str, source_path: str) -> None:
        if table not in ("skills", "agents"):
            return
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE {table} SET source_path = ? WHERE id = ?", (source_path, row_id))
            conn.commit()

    def update_skill(self, skill_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {"name", "category", "description", "instructions"}
        updates = {k: str(v).strip() for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return self.get_skill(skill_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [skill_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE skills SET {cols} WHERE id = ?", vals)
            conn.commit()
        updated = self.get_skill(skill_id)
        if updated:
            from .library import write_user_skill

            path = write_user_skill(self.db_path.parent, updated)
            self._set_source_path("skills", skill_id, str(path))
            updated = self.get_skill(skill_id)
        return updated

    def delete_skill(self, skill_id: str, *, remove_files: bool = True) -> bool:
        if remove_files:
            from .library import hide_record

            hide_record(self, skill_id)
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Agents ---
    @staticmethod
    def _deserialize_agent(row: sqlite3.Row, mask_secret: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["skill_ids"] = _loads_list(d.pop("skill_ids_json", "[]"))
        d["work_dirs"] = _loads_list(d.pop("work_dirs_json", "[]"))
        d.setdefault("api_base_url", "")
        d.setdefault("cli_command", "")
        raw_key = d.get("api_key", "") or ""
        d["has_api_key"] = bool(raw_key)
        if mask_secret and raw_key:
            d["api_key"] = "***KEEP***"
        return d

    def list_agents(self, mask_secret: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM agents ORDER BY created_at ASC").fetchall()
            return [self._deserialize_agent(r, mask_secret=mask_secret) for r in rows]

    def get_agent(self, agent_id: str, mask_secret: bool = False) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            return self._deserialize_agent(row, mask_secret=mask_secret) if row else None

    def create_agent(self, data: dict[str, Any]) -> dict[str, Any]:
        aid = data.get("id") or f"agent-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        skills_json = json.dumps(data.get("skill_ids") or [], ensure_ascii=False)
        dirs_json = json.dumps(data.get("work_dirs") or [], ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agents
                (id, name, engine, role, avatar_color, icon, model, permission_mode, system_prompt, extra_args,
                 api_base_url, api_key, cli_command, skill_ids_json, work_dirs_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    data["name"].strip(),
                    data["engine"],
                    data.get("role", "developer"),
                    data.get("avatar_color", "#6366f1"),
                    data.get("icon", "bot"),
                    (data.get("model") or "").strip(),
                    data.get("permission_mode", "ask_approval"),
                    data.get("system_prompt", ""),
                    (data.get("extra_args") or "").strip(),
                    (data.get("api_base_url") or "").strip(),
                    "" if data.get("api_key") == "***KEEP***" else (data.get("api_key") or "").strip(),
                    (data.get("cli_command") or "").strip(),
                    skills_json,
                    dirs_json,
                    now,
                ),
            )
            conn.commit()
        created = self.get_agent(aid, mask_secret=False)
        if created:
            from .library import write_user_role

            path = write_user_role(self.db_path.parent, created)
            self._set_source_path("agents", aid, str(path))
        return self.get_agent(aid, mask_secret=True)  # type: ignore[return-value]

    def upsert_agent_from_file(self, data: dict[str, Any]) -> None:
        now = utc_now()
        skills_json = json.dumps(data.get("skill_ids") or [], ensure_ascii=False)
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT api_key, extra_args, work_dirs_json FROM agents WHERE id = ?", (data["id"],)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE agents
                    SET name = ?, engine = ?, role = ?, avatar_color = ?, icon = ?, model = ?,
                        permission_mode = ?, system_prompt = ?, api_base_url = ?, cli_command = ?,
                        skill_ids_json = ?, source_path = ?
                    WHERE id = ?
                    """,
                    (
                        data["name"],
                        data.get("engine") or "custom_cli",
                        data.get("role") or "developer",
                        data.get("avatar_color") or "#6366f1",
                        data.get("icon") or "bot",
                        data.get("model") or "",
                        data.get("permission_mode") or "ask_approval",
                        data.get("system_prompt") or "",
                        data.get("api_base_url") or "",
                        data.get("cli_command") or "",
                        skills_json,
                        data.get("source_path") or "",
                        data["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO agents
                    (id, name, engine, role, avatar_color, icon, model, permission_mode, system_prompt, extra_args,
                     api_base_url, api_key, cli_command, skill_ids_json, work_dirs_json, source_path, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', ?, ?, '[]', ?, ?)
                    """,
                    (
                        data["id"],
                        data["name"],
                        data.get("engine") or "custom_cli",
                        data.get("role") or "developer",
                        data.get("avatar_color") or "#6366f1",
                        data.get("icon") or "bot",
                        data.get("model") or "",
                        data.get("permission_mode") or "ask_approval",
                        data.get("system_prompt") or "",
                        data.get("api_base_url") or "",
                        data.get("cli_command") or "",
                        skills_json,
                        data.get("source_path") or "",
                        now,
                    ),
                )
            conn.commit()

    def update_agent(self, agent_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {
            "name",
            "engine",
            "role",
            "avatar_color",
            "icon",
            "model",
            "permission_mode",
            "system_prompt",
            "extra_args",
            "api_base_url",
            "cli_command",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "skill_ids" and v is not None:
                updates["skill_ids_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "work_dirs" and v is not None:
                updates["work_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "api_key" and v is not None and v != "***KEEP***":
                updates["api_key"] = str(v).strip()
            elif k in allowed and v is not None:
                updates[k] = str(v).strip() if isinstance(v, str) and k != "system_prompt" else v
        if not updates:
            return self.get_agent(agent_id, mask_secret=True)
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [agent_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agents SET {cols} WHERE id = ?", vals)
            conn.commit()
        updated = self.get_agent(agent_id, mask_secret=False)
        if updated:
            from .library import write_user_role

            path = write_user_role(self.db_path.parent, updated)
            self._set_source_path("agents", agent_id, str(path))
        return self.get_agent(agent_id, mask_secret=True)

    def delete_agent(self, agent_id: str, *, remove_files: bool = True) -> bool:
        if remove_files:
            from .library import hide_record

            hide_record(self, agent_id)
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Tasks ---
    def _deserialize_task(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["tags"] = _loads_list(item.pop("tags_json", "[]"))
        item["work_dirs"] = _loads_list(item.pop("work_dirs_json", "[]"))
        item["skill_ids"] = _loads_list(item.pop("skill_ids_json", "[]"))
        return item

    def list_tasks(self, project_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT t.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                           (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                    FROM tasks t
                    WHERE t.project_id = ?
                    ORDER BY t.position ASC, t.updated_at DESC
                    """,
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                           (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                    FROM tasks t
                    ORDER BY t.position ASC, t.updated_at DESC
                    """
                ).fetchall()
            return self._with_queue([self._deserialize_task(r) for r in rows])

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                       (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                FROM tasks t
                WHERE t.id = ?
                """,
                (task_id,),
            ).fetchone()
            task = self._deserialize_task(row) if row else None
            return self._with_queue([task])[0] if task else None

    def _queue_positions(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT task_id, project_key FROM run_queue ORDER BY seq ASC, created_at ASC"
            ).fetchall()
        counts: dict[str, int] = {}
        positions: dict[str, int] = {}
        for row in rows:
            key = row["project_key"]
            counts[key] = counts.get(key, 0) + 1
            positions[row["task_id"]] = counts[key]
        return positions

    def _with_queue(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        positions = self._queue_positions()
        for task in tasks:
            task["queue_position"] = positions.get(task["id"], 0)
        return tasks

    def list_queue(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT q.*, t.permission_mode, t.status AS task_status, a.engine, a.api_base_url
                FROM run_queue q
                JOIN tasks t ON t.id = q.task_id
                LEFT JOIN agents a ON a.id = q.agent_id
                ORDER BY q.seq ASC, q.created_at ASC
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def enqueue_run(
        self,
        run_id: str,
        task_id: str,
        project_id: str,
        project_key: str,
        prompt: str,
        agent_id: str,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_queue").fetchone()[0]
            conn.execute(
                """
                INSERT INTO run_queue (id, task_id, project_id, project_key, prompt, agent_id, seq, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, task_id, project_id, project_key, prompt, agent_id, int(seq), now),
            )
            conn.execute(
                """
                UPDATE tasks
                SET status = 'queued', active_run_id = ?, blocked_reason = '', updated_at = ?
                WHERE id = ?
                """,
                (run_id, now, task_id),
            )
            conn.commit()
        return self.get_task(task_id)  # type: ignore[return-value]

    def delete_queue_row(self, run_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM run_queue WHERE id = ?", (run_id,))
            conn.commit()

    def cancel_queued_task(self, task_id: str) -> Optional[dict[str, Any]]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM run_queue WHERE task_id = ?", (task_id,))
            if cur.rowcount:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'todo', active_run_id = '', blocked_reason = ?, updated_at = ?
                    WHERE id = ? AND status = 'queued'
                    """,
                    ("Removed from the queue.", now, task_id),
                )
            conn.commit()
            removed = cur.rowcount > 0
        if not removed:
            return None
        return self.get_task(task_id)

    # --- Runs ---
    def ensure_run(self, run_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO runs (
                        id, task_id, project_id, project_name, role, engine, model,
                        started_at, ended_at, duration_ms, status, exit_code, error_summary,
                        tokens_in, tokens_out, cost, snapshot_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', NULL, ?, NULL, '', NULL, NULL, NULL, '', ?)
                    """,
                    (
                        run_id,
                        fields.get("task_id") or "",
                        fields.get("project_id") or "",
                        fields.get("project_name") or "",
                        fields.get("role") or "",
                        fields.get("engine") or "",
                        fields.get("model") or "",
                        fields.get("started_at") or "",
                        fields.get("status") or "queued",
                        now,
                    ),
                )
            else:
                self._update_run_row(conn, run_id, fields, existing)
            conn.commit()
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row else {}

    def update_run(self, run_id: str, fields: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if existing is None:
                return
            self._update_run_row(conn, run_id, fields, existing)
            conn.commit()

    def add_run_usage(self, run_id: str, tokens_in: Any, tokens_out: Any, cost: Any = None) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT tokens_in, tokens_out, cost FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return
            def _add(current: Any, extra: Any) -> Optional[int]:
                if extra is None:
                    return current
                try:
                    amount = int(extra)
                except (TypeError, ValueError):
                    return current
                return int(current or 0) + amount

            next_cost = row["cost"]
            if cost is not None:
                try:
                    next_cost = float(row["cost"] or 0) + float(cost)
                except (TypeError, ValueError):
                    next_cost = row["cost"]
            conn.execute(
                "UPDATE runs SET tokens_in = ?, tokens_out = ?, cost = ? WHERE id = ?",
                (_add(row["tokens_in"], tokens_in), _add(row["tokens_out"], tokens_out), next_cost, run_id),
            )
            conn.commit()

    def finish_run(self, run_id: str, status: str, error_summary: str = "") -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT started_at, ended_at FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return
            if row["ended_at"]:
                return
            duration = _duration_ms(row["started_at"], now)
            conn.execute(
                """
                UPDATE runs
                SET status = ?, ended_at = ?, duration_ms = ?, error_summary = ?
                WHERE id = ?
                """,
                (status, now, duration, error_summary[:300], run_id),
            )
            conn.commit()

    @staticmethod
    def _update_run_row(conn: sqlite3.Connection, run_id: str, fields: dict[str, Any], existing: sqlite3.Row) -> None:
        allowed = {
            "task_id",
            "project_id",
            "project_name",
            "role",
            "engine",
            "model",
            "started_at",
            "status",
            "exit_code",
            "error_summary",
            "snapshot_id",
            "worktree_path",
            "worktree_branch",
        }
        updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed or value is None:
                continue
            if key == "started_at" and existing["started_at"]:
                continue
            updates[key] = value
        if not updates:
            return
        cols = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(f"UPDATE runs SET {cols} WHERE id = ?", [*updates.values(), run_id])

    def list_runs(
        self,
        project_id: str = "",
        since: str = "",
        until: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if since:
            clauses.append("created_at >= ?")
            params.append(since)
        if until:
            clauses.append("created_at <= ?")
            params.append(until)
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            qualified = [clause.replace("created_at", "r.created_at").replace("project_id", "r.project_id") for clause in clauses]
            rows = conn.execute(
                f"""
                SELECT r.*, COALESCE(t.title, '') AS task_title
                FROM runs r
                LEFT JOIN tasks t ON t.id = r.task_id
                WHERE {' AND '.join(qualified)}
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def run_stats(self, project_id: str = "", since: str = "", until: str = "") -> dict[str, Any]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if since:
            clauses.append("created_at >= ?")
            params.append(since)
        if until:
            clauses.append("created_at <= ?")
            params.append(until)
        where = " AND ".join(clauses)
        with self._lock, self._connect() as conn:
            totals = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS runs,
                    SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done_count,
                    SUM(CASE WHEN status IN ('done', 'error', 'stopped') THEN 1 ELSE 0 END) AS finished,
                    SUM(COALESCE(duration_ms, 0)) AS duration_ms,
                    SUM(tokens_in) AS tokens_in,
                    SUM(tokens_out) AS tokens_out,
                    SUM(cost) AS cost
                FROM runs
                WHERE {where}
                """,
                params,
            ).fetchone()
            grouped = conn.execute(
                f"""
                SELECT project_id, project_name, engine, model,
                       COUNT(*) AS runs,
                       SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done_count,
                       SUM(CASE WHEN status IN ('done', 'error', 'stopped') THEN 1 ELSE 0 END) AS finished,
                       SUM(COALESCE(duration_ms, 0)) AS duration_ms,
                       SUM(tokens_in) AS tokens_in,
                       SUM(tokens_out) AS tokens_out,
                       SUM(cost) AS cost
                FROM runs
                WHERE {where}
                GROUP BY project_id, project_name, engine, model
                ORDER BY runs DESC, engine ASC
                """,
                params,
            ).fetchall()
        finished = int(totals["finished"] or 0)
        done = int(totals["done_count"] or 0)
        return {
            "runs": int(totals["runs"] or 0),
            "done": done,
            "finished": finished,
            "success_rate": (done / finished) if finished else None,
            "duration_ms": int(totals["duration_ms"] or 0),
            "tokens_in": totals["tokens_in"],
            "tokens_out": totals["tokens_out"],
            "cost": totals["cost"],
            "by_engine": [dict(row) for row in grouped],
        }

    def create_task(self, data: dict[str, Any]) -> dict[str, Any]:
        tid = f"task-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        tags_json = json.dumps(data.get("tags") or [], ensure_ascii=False)
        work_dirs_json = json.dumps(data.get("work_dirs") or [], ensure_ascii=False)
        skill_ids_json = json.dumps(data.get("skill_ids") or [], ensure_ascii=False)
        agent_id = data.get("agent_id") or None
        permission_mode = data.get("permission_mode")
        if not permission_mode and agent_id:
            agent = self.get_agent(agent_id)
            permission_mode = agent["permission_mode"] if agent else "ask_approval"
        permission_mode = permission_mode or "ask_approval"

        with self._lock, self._connect() as conn:
            max_pos = conn.execute(
                "SELECT COALESCE(MAX(position), 0) FROM tasks WHERE project_id = ? AND status = ?",
                (data["project_id"], data.get("status", "todo")),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO tasks
                (id, project_id, title, description, status, priority, agent_id, permission_mode,
                 external_session_id, handoff_brief, tags_json, work_dirs_json, skill_ids_json,
                 position, active_run_id, blocked_reason, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, '', '', ?, ?)
                """,
                (
                    tid,
                    data["project_id"],
                    data["title"].strip(),
                    data.get("description", "").strip(),
                    data.get("status", "todo"),
                    data.get("priority", "medium"),
                    agent_id,
                    permission_mode,
                    data.get("handoff_brief", ""),
                    tags_json,
                    work_dirs_json,
                    skill_ids_json,
                    int(max_pos) + 10,
                    now,
                    now,
                ),
            )
            conn.commit()
        return self.get_task(tid)  # type: ignore[return-value]

    def update_task(self, task_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {
            "title",
            "description",
            "status",
            "priority",
            "agent_id",
            "permission_mode",
            "external_session_id",
            "handoff_brief",
            "position",
            "active_run_id",
            "blocked_reason",
            "worktree_path",
            "worktree_branch",
            "worktree_base",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "tags" and v is not None:
                updates["tags_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "work_dirs" and v is not None:
                updates["work_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "skill_ids" and v is not None:
                updates["skill_ids_json"] = json.dumps(v, ensure_ascii=False)
            elif k in allowed:
                updates[k] = v
        if not updates:
            return self.get_task(task_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [task_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM agents WHERE 1=0")  # no-op keep structure clean
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Messages ---
    def list_messages(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE task_id = ? ORDER BY created_at ASC",
                (task_id,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
                except json.JSONDecodeError:
                    d["metadata"] = {}
                result.append(d)
            return result

    def add_message(
        self,
        task_id: str,
        sender_type: str,
        content: str,
        sender_name: str = "",
        engine: str = "",
        run_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        mid = f"msg-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (id, task_id, run_id, sender_type, sender_name, engine, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, task_id, run_id, sender_type, sender_name, engine, content, meta_json, now),
            )
            conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (now, task_id))
            conn.commit()
        return {
            "id": mid,
            "task_id": task_id,
            "run_id": run_id,
            "sender_type": sender_type,
            "sender_name": sender_name,
            "engine": engine,
            "content": content,
            "metadata": metadata or {},
            "created_at": now,
        }

    # --- Approvals ---
    def create_approval(
        self,
        task_id: str,
        run_id: str,
        engine: str,
        tool_name: str,
        summary: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        aid = f"appr-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        payload_json = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals
                (id, task_id, run_id, engine, tool_name, summary, payload_json, status, decision_note, created_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, '')
                """,
                (aid, task_id, run_id, engine, tool_name, summary, payload_json, now),
            )
            conn.commit()
        return self.get_approval(aid)  # type: ignore[return-value]

    def get_approval(self, approval_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["payload"] = json.loads(d.pop("payload_json", "{}"))
            except json.JSONDecodeError:
                d["payload"] = {}
            return d

    def inbox_items(self) -> list[dict[str, Any]]:
        """Everything waiting on the user, across projects."""
        items: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            approvals = conn.execute(
                """
                SELECT a.id AS approval_id, a.summary, a.created_at, a.task_id,
                       t.title AS task_title, t.project_id, p.name AS project_name
                FROM approvals a
                JOIN tasks t ON t.id = a.task_id
                JOIN projects p ON p.id = t.project_id
                WHERE a.status = 'pending'
                ORDER BY a.created_at ASC
                """
            ).fetchall()
            waiting = conn.execute(
                """
                SELECT t.*, p.name AS project_name
                FROM tasks t
                JOIN projects p ON p.id = t.project_id
                WHERE t.status IN ('paused', 'review')
                ORDER BY t.updated_at DESC
                """
            ).fetchall()
            errors = conn.execute(
                """
                SELECT id, task_id, project_id, project_name, error_summary, created_at
                FROM runs
                WHERE status = 'error'
                ORDER BY created_at DESC
                LIMIT 30
                """
            ).fetchall()
        for row in approvals:
            items.append(
                {
                    "kind": "approval",
                    "id": row["approval_id"],
                    "approval_id": row["approval_id"],
                    "task_id": row["task_id"],
                    "task_title": row["task_title"],
                    "project_id": row["project_id"],
                    "project_name": row["project_name"],
                    "summary": row["summary"],
                    "created_at": row["created_at"],
                }
            )
        for row in waiting:
            branch = row["worktree_branch"] if "worktree_branch" in row.keys() else ""
            kind = "awaiting_merge" if row["status"] == "review" and branch else (
                "review" if row["status"] == "review" else "paused"
            )
            items.append(
                {
                    "kind": kind,
                    "id": row["id"],
                    "task_id": row["id"],
                    "task_title": row["title"],
                    "project_id": row["project_id"],
                    "project_name": row["project_name"],
                    "summary": row["title"],
                    "created_at": row["updated_at"],
                }
            )
        for row in errors:
            items.append(
                {
                    "kind": "error",
                    "id": row["id"],
                    "task_id": row["task_id"],
                    "task_title": row["error_summary"] or row["task_id"],
                    "project_id": row["project_id"],
                    "project_name": row["project_name"],
                    "summary": row["error_summary"],
                    "created_at": row["created_at"],
                }
            )
        return items

    def list_approvals(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE task_id = ? ORDER BY created_at DESC",
                (task_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except json.JSONDecodeError:
                    d["payload"] = {}
                out.append(d)
            return out

    def resolve_approval(self, approval_id: str, status: str, decision_note: str = "") -> Optional[dict[str, Any]]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE approvals SET status = ?, decision_note = ?, resolved_at = ? WHERE id = ?",
                (status, decision_note, now, approval_id),
            )
            conn.commit()
        return self.get_approval(approval_id)
