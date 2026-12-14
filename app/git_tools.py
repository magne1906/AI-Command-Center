from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Optional
from .i18n import tr


def resolve_safe_path(
    project_root: str,
    relative_path: str,
    allowed_dirs: Optional[list[str]] = None,
) -> Path:
    root = Path(project_root).resolve()
    raw = Path(relative_path)
    candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    roots = [Path(d).resolve() for d in (allowed_dirs if allowed_dirs else [project_root])]
    for allowed in roots:
        if candidate == allowed or allowed in candidate.parents:
            return candidate
    raise ValueError(tr("Path '{path}' is outside the allowed working folders.", path=relative_path))


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def board_library_roots(data_dir: Optional[str] = None) -> list[Path]:
    """Built-in skills/roles/rules plus the user's library. Not the rest of data/."""
    repo = Path(__file__).resolve().parent.parent
    roots = [repo / "skills", repo / "roles", repo / "rules"]
    if data_dir:
        roots.append(Path(data_dir).resolve() / "library")
    return roots


def read_path_is_denied(candidate: Path, data_dir: Optional[str] = None) -> bool:
    """The database, secrets, and the board's data directory are never readable."""
    name = candidate.name
    if name == ".env" or name.startswith(".env."):
        return True
    if name == "command_center.db":
        return True
    if not data_dir:
        return False
    data = Path(data_dir).resolve()
    library = data / "library"
    if _inside(candidate, data) and not _inside(candidate, library):
        return True
    return False


def resolve_read_path(
    project_root: str,
    relative_path: str,
    allowed_dirs: Optional[list[str]] = None,
    data_dir: Optional[str] = None,
) -> Path:
    """Same roots as writes, plus the skills library. Secrets and data/ stay closed."""
    root = Path(project_root).resolve()
    raw = Path(relative_path)
    candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    if read_path_is_denied(candidate, data_dir):
        raise ValueError(tr("Path '{path}' is outside the allowed working folders.", path=relative_path))
    roots = [Path(d).resolve() for d in (allowed_dirs if allowed_dirs else [project_root])]
    roots.extend(board_library_roots(data_dir))
    for allowed in roots:
        if _inside(candidate, allowed):
            return candidate
    raise ValueError(tr("Path '{path}' is outside the allowed working folders.", path=relative_path))


def get_git_overview(project_path: str) -> dict[str, Any]:
    root = Path(project_path)
    if not root.is_dir():
        return {
            "is_git": False,
            "folder_missing": True,
            "error": tr("Folder not found: {path}", path=project_path),
            "branch": "",
            "files": [],
            "diff": "",
        }

    try:
        check = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if check.returncode != 0:
            return {"is_git": False, "branch": "", "files": [], "diff": ""}

        branch_proc = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        diff_proc = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if diff_proc.returncode != 0 or not diff_proc.stdout.strip():
            diff_proc = subprocess.run(
                ["git", "diff"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )

        files = []
        for line in status_proc.stdout.splitlines():
            if len(line) >= 3:
                code = line[:2].strip() or "M"
                filepath = line[3:].strip()
                files.append({"status": code, "path": filepath})

        diff_text = diff_proc.stdout
        if len(diff_text) > 120_000:
            diff_text = diff_text[:120_000] + "\n\n... [diff truncated at 120 KB] ..."

        return {
            "is_git": True,
            "branch": branch_proc.stdout.strip() or "HEAD",
            "files": files,
            "diff": diff_text,
        }
    except Exception as exc:
        return {"is_git": False, "error": str(exc), "branch": "", "files": [], "diff": ""}


def kill_process_tree_windows(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            timeout=5,
        )
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def launch_external_action(
    action: str,
    project_path: str,
    cursor_bin: Optional[str] = None,
    agy_bin: Optional[str] = None,
    prompt: str = "",
) -> dict[str, Any]:
    root = Path(project_path)
    if not root.is_dir():
        return {
            "ok": False,
            "folder_missing": True,
            "error": tr("Folder not found: {path}", path=project_path),
        }

    try:
        if action == "explorer":
            if os.name == "nt":
                os.startfile(str(root))  # type: ignore[attr-defined]
            return {"ok": True, "message": tr("Folder opened in Explorer")}

        if action == "cursor_ide":
            binary = cursor_bin or "cursor"
            subprocess.Popen([binary, str(root)], cwd=str(root), shell=(os.name == "nt"))
            return {"ok": True, "message": tr("Project is opening in Cursor IDE")}

        if action == "agy_terminal":
            binary = agy_bin or "agy"
            if os.name == "nt":
                cmd_args = ["cmd.exe", "/c", "start", "Antigravity CLI", "cmd.exe", "/k", binary]
                if prompt:
                    cmd_args.extend(["-i", prompt[:1500]])
                subprocess.Popen(cmd_args, cwd=str(root))
            return {"ok": True, "message": tr("Antigravity CLI window started")}

        if action == "powershell":
            if os.name == "nt":
                subprocess.Popen(
                    ["cmd.exe", "/c", "start", "PowerShell", "powershell.exe", "-NoExit"],
                    cwd=str(root),
                )
            return {"ok": True, "message": tr("PowerShell opened in the project folder")}

        return {"ok": False, "error": tr("Unknown action: {action}", action=action)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
