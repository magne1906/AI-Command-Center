"""Who may run now: one writer per project folder, and a cap per engine.

Queued rows live in SQLite. A board restart leaves them queued and starts
the next one when the project lock and the engine slot are both free.
A paused run stays in the active set, so it keeps the lock.

Read-only runs may share a project with other read-only runs. Ask, auto-edit,
and full-auto can write or restore a snapshot, so they take the lock alone.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_LIMITS = {
    "local": 1,
    "openai_api": 3,
    "cursor": 2,
    "claude": 2,
    "codex": 2,
    "antigravity": 2,
    "custom_cli": 1,
}

_LIMIT_FLOOR = 1
_LIMIT_CEILING = 8


@dataclass(frozen=True)
class SlotHolder:
    project_key: str
    engine_slot: str
    write_capable: bool
    isolated: bool = False


def project_key(path: str) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def is_write_capable(permission_mode: str) -> bool:
    return (permission_mode or "ask_approval") != "read_only"


def is_loopback_url(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").strip().lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def engine_slot(engine: str, api_base_url: str = "", lm_studio_url: str = "") -> str:
    """Local Qwen and any loopback OpenAI-compatible URL share one slot."""
    if engine == "qwen":
        return "local"
    if engine == "openai_api":
        target = (api_base_url or "").strip() or (lm_studio_url or "").strip()
        if not target or is_loopback_url(target):
            return "local"
        return "openai_api"
    return engine or "custom_cli"


def concurrency_limits(settings: dict[str, str]) -> dict[str, int]:
    limits = dict(DEFAULT_LIMITS)
    for name, default in DEFAULT_LIMITS.items():
        raw = str(settings.get(f"concurrency_{name}", "") or "").strip()
        if raw.isdigit():
            limits[name] = max(_LIMIT_FLOOR, min(_LIMIT_CEILING, int(raw)))
        else:
            limits[name] = default
    return limits


def admits(
    holders: list[SlotHolder],
    project_key_value: str,
    engine_slot_value: str,
    write_capable: bool,
    limits: dict[str, int],
    *,
    isolated: bool = False,
) -> bool:
    """True when this run may start without waiting.

    A worktree run is isolated: it does not take the project lock, and it does
    not block other isolated runs. The engine cap still counts every run.
    """
    same_project = [item for item in holders if item.project_key == project_key_value and not item.isolated]
    if not isolated:
        if any(item.write_capable for item in same_project):
            return False
        if write_capable and same_project:
            return False
    limit = limits.get(engine_slot_value, 1)
    used = sum(1 for item in holders if item.engine_slot == engine_slot_value)
    return used < limit
