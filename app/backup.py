"""Zip backups of the board database and library.

The database is copied with SQLite's online backup API so a file copy does not
run against the open database. A daily backup keeps the newest files and drops
the rest. Restore writes a fresh backup first.
"""

from __future__ import annotations

import io
import json
import logging
import platform
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .version import VERSION

log = logging.getLogger("aicc.backup")

_SECRET_HINTS = ("token", "key", "secret", "password", "csrf")


def backup_dir(data_dir: Path) -> Path:
    folder = data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def library_dir(data_dir: Path) -> Path:
    return data_dir / "library"


def create_backup(db_path: Path, data_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = backup_dir(data_dir) / f"aicc-{stamp}.zip"
    if dest.exists():
        dest = backup_dir(data_dir) / f"aicc-{stamp}-{datetime.now(timezone.utc).microsecond}.zip"
    snapshot = dest.with_suffix(".snapshot.db")
    try:
        _online_backup(db_path, snapshot)
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, "command_center.db")
            lib = library_dir(data_dir)
            if lib.is_dir():
                for path in lib.rglob("*"):
                    if path.is_file():
                        archive.write(path, (Path("library") / path.relative_to(lib)).as_posix())
    finally:
        snapshot.unlink(missing_ok=True)
    log.info("backup created %s", dest.name)
    return dest


def _online_backup(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def list_backups(data_dir: Path) -> list[dict[str, Any]]:
    folder = backup_dir(data_dir)
    found = []
    for path in sorted(folder.glob("aicc-*.zip"), reverse=True):
        found.append(
            {
                "name": path.name,
                "size": path.stat().st_size,
                "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
            }
        )
    return found


def prune_backups(data_dir: Path, keep: int) -> list[str]:
    keep = max(1, min(30, int(keep)))
    paths = sorted(backup_dir(data_dir).glob("aicc-*.zip"), key=lambda item: item.name, reverse=True)
    removed = []
    for path in paths[keep:]:
        path.unlink(missing_ok=True)
        removed.append(path.name)
    return removed


def restore_backup(db_path: Path, data_dir: Path, name: str) -> Path:
    archive_path = _safe_backup_path(data_dir, name)
    pre = create_backup(db_path, data_dir)
    log.info("pre-restore backup %s before restoring %s", pre.name, name)
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if "command_center.db" not in names:
            raise ValueError("The backup does not contain command_center.db.")
        extracted = data_dir / "backups" / ".restore-tmp.db"
        extracted.write_bytes(archive.read("command_center.db"))
        try:
            _online_backup(extracted, db_path)
        finally:
            extracted.unlink(missing_ok=True)
        lib = library_dir(data_dir)
        if lib.exists():
            shutil.rmtree(lib)
        lib.mkdir(parents=True, exist_ok=True)
        for member in names:
            if not member.startswith("library/") or member.endswith("/") or ".." in Path(member).parts:
                continue
            target = lib / member[len("library/") :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))
    log.info("restored backup %s", name)
    return pre


def _safe_backup_path(data_dir: Path, name: str) -> Path:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError("Unknown backup.")
    path = (backup_dir(data_dir) / name).resolve()
    if path.parent != backup_dir(data_dir).resolve() or not path.is_file():
        raise ValueError("Unknown backup.")
    return path


def maybe_daily_backup(db_path: Path, data_dir: Path, settings: dict[str, str], now: Optional[datetime] = None) -> Optional[Path]:
    moment = now or datetime.now(timezone.utc)
    last = (settings.get("backup_last") or "").strip()
    due = True
    if last:
        try:
            previous = datetime.fromisoformat(last)
            due = (moment - previous).total_seconds() >= 20 * 3600
        except ValueError:
            due = True
    if not due:
        return None
    path = create_backup(db_path, data_dir)
    keep_raw = str(settings.get("backup_keep") or "7").strip()
    keep = int(keep_raw) if keep_raw.isdigit() else 7
    prune_backups(data_dir, keep)
    return path


def redact_settings(settings: dict[str, str]) -> dict[str, str]:
    clean = {}
    for key, value in settings.items():
        lowered = key.lower()
        if any(hint in lowered for hint in _SECRET_HINTS):
            clean[key] = "***"
        else:
            clean[key] = value
    return clean


def build_diagnostics_zip(db_path: Path, data_dir: Path, settings: dict[str, str], runs: list[dict[str, Any]]) -> bytes:
    logs = data_dir / "logs" / "aicc.log"
    log_text = ""
    if logs.is_file():
        log_text = logs.read_text(encoding="utf-8", errors="replace")[-80_000:]
    summary = {
        "version": VERSION,
        "python": sys.version,
        "platform": platform.platform(),
        "runs": len(runs),
        "by_status": {},
    }
    counts: dict[str, int] = {}
    for row in runs:
        status = str(row.get("status") or "")
        counts[status] = counts.get(status, 0) + 1
    summary["by_status"] = counts
    recent = []
    for row in runs[:20]:
        recent.append(
            {
                "id": row.get("id"),
                "task_id": row.get("task_id"),
                "project_name": row.get("project_name"),
                "engine": row.get("engine"),
                "model": row.get("model"),
                "status": row.get("status"),
                "started_at": row.get("started_at"),
                "duration_ms": row.get("duration_ms"),
                "error_summary": row.get("error_summary") or "",
            }
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("version.txt", VERSION + "\n")
        archive.writestr("environment.json", json.dumps({"python": sys.version, "platform": platform.platform()}, indent=2))
        archive.writestr("settings.json", json.dumps(redact_settings(settings), ensure_ascii=False, indent=2))
        archive.writestr("runs-summary.json", json.dumps({"summary": summary, "recent": recent}, ensure_ascii=False, indent=2))
        archive.writestr("logs/aicc.log", log_text)
    return buffer.getvalue()
