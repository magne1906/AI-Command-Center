"""Folder browsing helpers: hide service directories and validate new folder names."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .i18n import tr

_INVALID_CHARS = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
_SERVICE_NAMES = {"__pycache__", "node_modules", "venv"}


def is_hidden_service_dir(name: str) -> bool:
    """Dot-folders and well-known service directories stay out of the picker unless asked."""
    text = name or ""
    if not text or text in {".", ".."}:
        return True
    if text.startswith(".") or text.startswith("$"):
        return True
    return text.casefold() in _SERVICE_NAMES


def folder_name_error(name: str) -> Optional[str]:
    """Return a translated reason the name cannot be created, or None when it is acceptable."""
    text = name or ""
    if not text.strip():
        return tr("Enter a folder name.")
    if text != text.strip() or text.endswith(".") or text.endswith(" "):
        return tr("That folder name is not allowed on Windows: {name}", name=text)
    if any(ord(char) < 32 or char in _INVALID_CHARS for char in text):
        return tr("That folder name is not allowed on Windows: {name}", name=text)
    if ".." in text or "/" in text or "\\" in text:
        return tr("The new folder must stay inside the current folder.")
    stem = text.split(".", 1)[0].upper()
    if stem in _RESERVED:
        return tr("That folder name is reserved on Windows: {name}", name=text)
    return None


def resolve_new_folder(parent: Path, name: str) -> Path:
    """Resolve parent/name and refuse anything that is not a direct child of parent."""
    if not parent.is_dir():
        raise ValueError(tr("Folder not found: {path}", path=parent))
    reason = folder_name_error(name)
    if reason:
        raise ValueError(reason)
    root = parent.resolve()
    target = (root / name).resolve()
    if target.parent != root:
        raise ValueError(tr("The new folder must stay inside the current folder."))
    if target.exists():
        raise ValueError(tr("A folder with that name already exists."))
    return target
