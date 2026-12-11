"""Point a project at a new folder when the old one was renamed or moved."""

from __future__ import annotations

import difflib
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from .i18n import tr

_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


class FolderMissing(Exception):
    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(tr("Folder not found: {path}", path=path))


def is_relative_user_path(text: str) -> bool:
    raw = (text or "").strip().strip('"')
    if not raw:
        return True
    if _DRIVE_RE.match(raw) or raw.startswith("\\\\") or raw.startswith("//"):
        return False
    if raw.startswith("/") or raw.startswith("\\"):
        return False
    return True


def _tokens(text: str) -> list[str]:
    raw = (text or "").strip().strip('"').replace("/", "\\")
    return [part for part in raw.split("\\") if part and part != "."]


def rebase_path(old_root: str, new_root: str, candidate: str) -> Optional[str]:
    """If candidate is old_root or inside it, return the same relative path under new_root.

    Relative paths are left unchanged (None). Comparison ignores case and slash style.
    """
    if is_relative_user_path(candidate):
        return None
    old_tokens = _tokens(old_root)
    cand_tokens = _tokens(candidate)
    if not old_tokens or len(cand_tokens) < len(old_tokens):
        return None
    for left, right in zip(cand_tokens, old_tokens):
        if left.casefold() != right.casefold():
            return None
    suffix = cand_tokens[len(old_tokens) :]
    base = new_root.strip().strip('"').rstrip("\\/")
    if not suffix:
        return base
    windows = "\\" in new_root or _DRIVE_RE.match(new_root) or new_root.startswith("\\\\")
    sep = "\\" if windows and not new_root.startswith("/") else "/"
    return base + sep + sep.join(suffix)


def folder_is_missing(path: str) -> bool:
    text = (path or "").strip()
    if not text:
        return True
    return not Path(text).is_dir()


def validate_directory(path: str) -> Path:
    text = (path or "").strip().strip('"')
    if not text:
        raise ValueError(tr("Enter a folder path."))
    target = Path(text)
    if not target.exists():
        raise ValueError(tr("Folder not found: {path}", path=text))
    if not target.is_dir():
        raise ValueError(tr("That path is not a folder: {path}", path=text))
    return target.resolve()


def _rewrite_list(old_root: str, new_root: str, paths: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    updated: list[str] = []
    changes: list[dict[str, str]] = []
    for item in paths:
        mapped = rebase_path(old_root, new_root, item)
        if mapped and mapped != item:
            updated.append(mapped)
            changes.append({"from": item, "to": mapped})
        else:
            updated.append(item)
    return updated, changes


def build_relocate_plan(
    old_path: str,
    new_path: str,
    tasks: list[dict[str, Any]],
    agents: list[dict[str, Any]],
    extra_dirs: list[str],
) -> dict[str, Any]:
    changes: list[dict[str, Any]] = []
    task_updates: list[dict[str, Any]] = []
    for task in tasks:
        rewritten, pairs = _rewrite_list(old_path, new_path, list(task.get("work_dirs") or []))
        if pairs:
            task_updates.append({"id": task["id"], "work_dirs": rewritten})
            changes.append(
                {
                    "kind": "task",
                    "id": task["id"],
                    "title": task.get("title") or "",
                    "paths": pairs,
                }
            )
    agent_updates: list[dict[str, Any]] = []
    for agent in agents:
        rewritten, pairs = _rewrite_list(old_path, new_path, list(agent.get("work_dirs") or []))
        if pairs:
            agent_updates.append({"id": agent["id"], "work_dirs": rewritten})
            changes.append(
                {
                    "kind": "agent",
                    "id": agent["id"],
                    "title": agent.get("name") or "",
                    "paths": pairs,
                }
            )
    extra_rewritten, extra_pairs = _rewrite_list(old_path, new_path, list(extra_dirs or []))
    if extra_pairs:
        changes.append({"kind": "extra_dir", "id": "", "title": "", "paths": extra_pairs})
    update_count = sum(len(item["paths"]) for item in changes)
    return {
        "old_path": old_path,
        "new_path": new_path,
        "changes": changes,
        "update_count": update_count,
        "task_updates": task_updates,
        "agent_updates": agent_updates,
        "extra_dirs": extra_rewritten,
    }


def _existing_parent(path: str) -> Optional[Path]:
    current = Path(path)
    for _ in range(6):
        parent = current.parent
        if parent == current:
            return None
        if parent.is_dir():
            return parent
        current = parent
    return None


def _git_remote(folder: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=str(folder),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def suggest_replacement_folders(old_path: str, limit: int = 6) -> list[dict[str, str]]:
    parent = _existing_parent(old_path)
    if parent is None:
        return []
    tokens = _tokens(old_path)
    old_name = tokens[-1] if tokens else ""
    if not old_name:
        return []
    scored: list[tuple[float, str, str, str]] = []
    try:
        children = list(parent.iterdir())
    except OSError:
        return []
    for child in children:
        try:
            if not child.is_dir() or child.name.startswith("."):
                continue
        except OSError:
            continue
        if str(child.resolve()) == str(Path(old_path).resolve()) if Path(old_path).exists() else False:
            continue
        ratio = difflib.SequenceMatcher(None, old_name.casefold(), child.name.casefold()).ratio()
        remote = _git_remote(child)
        reason = ""
        if remote and old_name.casefold() in remote.casefold():
            reason = tr("Git remote mentions the old folder name")
            ratio = max(ratio, 0.85)
        elif ratio >= 0.45:
            reason = tr("Similar folder name")
        if not reason:
            continue
        scored.append((ratio, str(child), reason, remote))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {"path": path, "reason": reason, "git_remote": remote}
        for _score, path, reason, remote in scored[:limit]
    ]


def client_may_open_folder_dialog(client_host: str) -> bool:
    from .access_control import is_loopback_host

    return is_loopback_host(client_host)


def pick_folder_native(initial: str = "") -> str:
    """Open a native folder dialog on this computer. Empty string means the user cancelled."""
    if os.name == "nt":
        return _pick_folder_windows(initial)
    return _pick_folder_tk(initial)


def _pick_folder_windows(initial: str) -> str:
    script = r"""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = 'Choose the project folder'
$dialog.ShowNewFolderButton = $false
$initial = $env:AICC_PICK_INITIAL
if ($initial -and (Test-Path -LiteralPath $initial -PathType Container)) {
  $dialog.SelectedPath = $initial
}
$result = $dialog.ShowDialog()
if ($result -eq [System.Windows.Forms.DialogResult]::OK) {
  Write-Output $dialog.SelectedPath
}
"""
    env = os.environ.copy()
    env["AICC_PICK_INITIAL"] = initial or ""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(tr("Could not open the folder dialog: {error}", error=exc)) from exc
    return (result.stdout or "").strip().splitlines()[-1].strip() if (result.stdout or "").strip() else ""


def _pick_folder_tk(initial: str) -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as exc:
        raise RuntimeError(tr("Could not open the folder dialog: {error}", error=exc)) from exc
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    try:
        chosen = filedialog.askdirectory(initialdir=initial or None, parent=root) or ""
    except tk.TclError as exc:
        raise RuntimeError(tr("Could not open the folder dialog: {error}", error=exc)) from exc
    finally:
        root.destroy()
    return chosen
