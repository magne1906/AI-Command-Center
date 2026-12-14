"""One git worktree per write-capable run, so parallel tasks do not share a folder.

The worktree lives under the project's `.aicc/worktrees/` when that path is short
enough. On Windows a long path falls back to the board data directory. Rollback
is deleting the worktree and its branch. Merging is a local merge into the
branch the project is on now.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

# Leave room for the files git creates inside the worktree on Windows.
_MAX_PATH = 200


class WorktreeError(RuntimeError):
    pass


def _git(repo: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def git_repo_root(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    try:
        result = _git(path, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip())


def has_commits(repo: Path) -> bool:
    try:
        result = _git(repo, "rev-parse", "--verify", "HEAD")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def can_isolate(project_path: str, enabled: bool, write: bool) -> bool:
    if not enabled or not write:
        return False
    root = git_repo_root(Path(project_path))
    return root is not None and has_commits(root)


def current_branch(repo: Path) -> str:
    result = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    name = (result.stdout or "").strip()
    return name if name and name != "HEAD" else ""


def choose_worktree_dir(repo: Path, task_id: str, data_dir: Path) -> Path:
    inside = repo / ".aicc" / "worktrees" / task_id
    if len(str(inside)) <= _MAX_PATH:
        return inside
    return data_dir / "worktrees" / task_id


def _exclude_worktrees(repo: Path) -> None:
    exclude = repo / ".git" / "info" / "exclude"
    # A linked worktree's .git is a file, not the common git dir.
    common = _git(repo, "rev-parse", "--git-common-dir")
    if common.returncode == 0 and common.stdout.strip():
        git_dir = Path(common.stdout.strip())
        if not git_dir.is_absolute():
            git_dir = (repo / git_dir).resolve()
        exclude = git_dir / "info" / "exclude"
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text(encoding="utf-8", errors="replace") if exclude.is_file() else ""
        if ".aicc/worktrees/" not in text:
            exclude.write_text(text.rstrip() + "\n.aicc/worktrees/\n", encoding="utf-8")
    except OSError:
        return


def _unique_branch(repo: Path, base_name: str) -> str:
    name = base_name
    for index in range(1, 20):
        exists = _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")
        if exists.returncode != 0:
            return name
        name = f"{base_name}-{index}"
    return f"{base_name}-{base_name[-6:]}"


def create_task_worktree(project_path: Path, task_id: str, data_dir: Path) -> dict[str, str]:
    root = git_repo_root(project_path)
    if root is None or not has_commits(root):
        raise WorktreeError("This folder is not a git repository with a commit.")
    base = current_branch(root)
    if not base:
        raise WorktreeError("The project is not on a branch, so a worktree cannot be merged back later.")
    dest = choose_worktree_dir(root, task_id, data_dir)
    if dest.exists():
        raise WorktreeError(f"A worktree folder already exists: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _exclude_worktrees(root)
    branch = _unique_branch(root, f"aicc/{task_id}")
    try:
        added = _git(root, "worktree", "add", "-b", branch, str(dest), "HEAD", timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError("git worktree add timed out.") from exc
    if added.returncode != 0:
        detail = (added.stderr or added.stdout or "git worktree add failed.").strip()
        raise WorktreeError(detail)
    return {"path": str(dest), "branch": branch, "base": base, "repo": str(root)}


def remap_work_dirs(work_dirs: list[str], project_root: Path, worktree: Path) -> list[str]:
    root = project_root.resolve()
    mapped: list[str] = []
    for raw in work_dirs:
        path = Path(raw)
        try:
            relative = path.resolve().relative_to(root)
        except ValueError:
            mapped.append(str(path))
            continue
        mapped.append(str((worktree / relative).resolve()))
    return mapped or [str(worktree)]


def commit_worktree_result(worktree: Path, message: str) -> bool:
    """Commit whatever the run left uncommitted so a later merge can see it."""
    if not worktree.is_dir():
        return False
    try:
        status = _git(worktree, "status", "--porcelain")
    except (OSError, subprocess.TimeoutExpired):
        return False
    if status.returncode != 0 or not (status.stdout or "").strip():
        return False
    added = _git(worktree, "add", "-A")
    if added.returncode != 0:
        return False
    committed = _git(worktree, "commit", "-m", message)
    return committed.returncode == 0


def worktree_diff_text(project_path: Path, branch: str, limit: int = 12000) -> str:
    root = git_repo_root(project_path)
    if root is None or not branch:
        return ""
    result = _git(root, "diff", "--stat", f"HEAD...{branch}")
    body = _git(root, "diff", f"HEAD...{branch}")
    text = ((result.stdout or "") + "\n" + (body.stdout or "")).strip()
    if len(text) > limit:
        return text[:limit] + "\n…"
    return text


def merge_into_working_branch(project_path: Path, branch: str) -> dict[str, str]:
    root = git_repo_root(project_path)
    if root is None:
        return {"ok": "0", "message": "This folder is not a git repository."}
    dirty = _git(root, "status", "--porcelain", "--untracked-files=no")
    if dirty.returncode != 0:
        return {"ok": "0", "message": (dirty.stderr or "git status failed.").strip()}
    if dirty.stdout.strip():
        return {
            "ok": "0",
            "message": "The working branch has uncommitted changes. Commit or stash them, then merge.",
        }
    merged = _git(root, "merge", "--no-edit", branch, timeout=60)
    if merged.returncode != 0:
        _git(root, "merge", "--abort")
        detail = (merged.stdout or "") + "\n" + (merged.stderr or "")
        return {
            "ok": "0",
            "message": "The merge has conflicts, so nothing was changed on the working branch.",
            "detail": detail.strip()[:2000],
        }
    return {"ok": "1", "message": "Merged into the working branch."}


def remove_task_worktree(project_path: Path, worktree_path: str, branch: str) -> dict[str, str]:
    root = git_repo_root(project_path)
    if root is None:
        return {"ok": "0", "message": "This folder is not a git repository."}
    target = Path(worktree_path) if worktree_path else None
    if target is not None and target.exists():
        removed = _git(root, "worktree", "remove", str(target), timeout=60)
        if removed.returncode != 0:
            removed = _git(root, "worktree", "remove", "--force", str(target), timeout=60)
        if removed.returncode != 0:
            detail = (removed.stderr or removed.stdout or "").strip()
            return {
                "ok": "0",
                "message": "Could not remove the worktree. A file may be locked. " + detail,
            }
    _git(root, "worktree", "prune")
    if branch:
        deleted = _git(root, "branch", "-D", branch)
        if deleted.returncode != 0 and "not found" not in (deleted.stderr or "").lower():
            return {"ok": "0", "message": (deleted.stderr or "Could not delete the branch.").strip()}
    return {"ok": "1", "message": "Worktree discarded."}
