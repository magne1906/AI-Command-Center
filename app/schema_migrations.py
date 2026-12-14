"""Numbered schema migrations. Startup applies any version that is not recorded yet."""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 3


def apply_migrations(conn: sqlite3.Connection, ensure_column) -> int:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            version INTEGER NOT NULL
        )
        """
    )
    row = conn.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()
    version = int(row[0]) if row else 0
    if version < 1:
        _migration_1_legacy_columns(conn, ensure_column)
        version = 1
    if version < 2:
        _migration_2_runs(conn)
        version = 2
    if version < 3:
        _migration_3_worktrees(conn, ensure_column)
        version = 3
    conn.execute(
        """
        INSERT INTO schema_version (id, version) VALUES (1, ?)
        ON CONFLICT(id) DO UPDATE SET version = excluded.version
        """,
        (version,),
    )
    return version


def _migration_1_legacy_columns(conn: sqlite3.Connection, ensure_column) -> None:
    """Columns added with ALTER TABLE before schema versions existed."""
    ensure_column(conn, "projects", "extra_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column(conn, "projects", "publish_guides", "INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "agents", "skill_ids_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column(conn, "agents", "work_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column(conn, "agents", "api_base_url", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "agents", "api_key", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "agents", "cli_command", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "agents", "source_path", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "skills", "source_path", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "tasks", "work_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
    ensure_column(conn, "tasks", "skill_ids_json", "TEXT NOT NULL DEFAULT '[]'")


def _migration_2_runs(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            project_id TEXT NOT NULL DEFAULT '',
            project_name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT '',
            engine TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL DEFAULT '',
            ended_at TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER,
            status TEXT NOT NULL,
            exit_code INTEGER,
            error_summary TEXT NOT NULL DEFAULT '',
            tokens_in INTEGER,
            tokens_out INTEGER,
            cost REAL,
            snapshot_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status, created_at);
        """
    )


def _migration_3_worktrees(conn: sqlite3.Connection, ensure_column) -> None:
    ensure_column(conn, "projects", "use_worktrees", "INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "tasks", "worktree_path", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "tasks", "worktree_branch", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "tasks", "worktree_base", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "runs", "worktree_path", "TEXT NOT NULL DEFAULT ''")
    ensure_column(conn, "runs", "worktree_branch", "TEXT NOT NULL DEFAULT ''")
