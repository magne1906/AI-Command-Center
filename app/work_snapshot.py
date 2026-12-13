"""Snapshot working folders so a CLI run can be kept or reverted.

The snapshot runs off the request thread. It never reads a whole large tree into
memory: git repos use git itself, cache directories are skipped, and a file or
byte cap skips the snapshot instead of growing without bound.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from .i18n import tr

SKIP_DIRS = {
    ".git",
    ".cache",
    ".idea",
    ".mypy_cache",
    ".next",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    ".worktrees",
    "__pycache__",
    "build",
    "cache",
    "coverage",
    "dist",
    "node_modules",
    "storage",
    "target",
    "vendor",
    "venv",
}

MAX_FILE_BYTES = 5_000_000
MAX_SNAPSHOT_FILES = 8_000
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_DIRTY_FILES = 400
GIT_TIMEOUT_SEC = 20


class WorkSnapshot:
    def __init__(self) -> None:
        self.available = False
        self.warning = ""
        self.file_count = 0
        self.mode = "skipped"
        self.roots: list[Path] = []
        self.files: dict[str, bytes] = {}
        self.skipped_large: list[str] = []
        self.git_root: Optional[Path] = None
        self.pathspecs: list[str] = ["."]
        self.dirty: dict[str, Optional[bytes]] = {}
        self.untracked: set[str] = set()

    def unified_diff(self, limit: int = 12000) -> str:
        if not self.available:
            return ""
        if self.mode == "git" and self.git_root is not None:
            return _git_diff_text(self, limit)
        return _file_diff_text(self, limit)

    def restore(self) -> None:
        if not self.available:
            return
        if self.mode == "git" and self.git_root is not None:
            _git_restore(self)
            return
        _file_restore(self)

    def discard(self) -> None:
        self.files.clear()
        self.dirty.clear()
        self.untracked.clear()


def take_snapshot(dirs: list[str]) -> WorkSnapshot:
    snap = WorkSnapshot()
    for raw in dirs:
        path = Path(raw)
        if path.exists():
            snap.roots.append(path.resolve())
    if not snap.roots:
        snap.available = True
        snap.mode = "files"
        return snap
    git_root = _git_toplevel(snap.roots[0])
    if (
        git_root is not None
        and all(_is_inside(path, git_root) for path in snap.roots)
        and not any(_is_git_ignored(git_root, path) for path in snap.roots)
    ):
        return _take_git_snapshot(snap, git_root)
    return _take_file_snapshot(snap)


def _too_many_files(count: int) -> str:
    return tr(
        "This project is too large to snapshot (more than {count} files). Automatic revert is not available for this run.",
        count=count,
    )


def _too_many_bytes() -> str:
    return tr(
        "This project is too large to snapshot (more than {megabytes} MB of text). Automatic revert is not available for this run.",
        megabytes=MAX_SNAPSHOT_BYTES // (1024 * 1024),
    )


def _snapshot_megabytes() -> int:
    return MAX_SNAPSHOT_BYTES // (1024 * 1024)


def _git_status_failed() -> str:
    return tr(
        "Git status could not be read, so the board did not snapshot this repository. Automatic revert is not available for this run. Git can still roll back tracked files to the last commit."
    )


def _git_changed_bytes() -> str:
    return tr(
        "There is more than {megabytes} MB of changed or untracked text, so the board did not keep a full snapshot. Automatic revert is not available for this run. Git can still roll back tracked files to the last commit.",
        megabytes=_snapshot_megabytes(),
    )


def _git_untracked_bytes() -> str:
    return tr(
        "Some untracked files were left out of the snapshot because they exceed {megabytes} MB. The board can still revert tracked files and remove files the agent adds. Git can roll back tracked files to the last commit.",
        megabytes=_snapshot_megabytes(),
    )


def _too_many_changed_files(count: int) -> str:
    return tr(
        "There are more than {count} changed or untracked files, so the board did not keep a full snapshot. Automatic revert is not available for this run. Git can still roll back tracked files to the last commit.",
        count=count,
    )


def _read_for_snapshot(path: Path, total: int) -> tuple[Optional[bytes], int, str]:
    """Return file bytes, the new total, and '' | 'large' | 'cap' | 'missing'."""
    if not path.is_file():
        return None, total, "missing"
    try:
        size = path.stat().st_size
    except OSError:
        return None, total, "missing"
    if size > MAX_FILE_BYTES:
        return None, total, "large"
    if total + size > MAX_SNAPSHOT_BYTES:
        return None, total, "cap"
    try:
        return path.read_bytes(), total + size, ""
    except OSError:
        return None, total, "missing"


def _take_file_snapshot(snap: WorkSnapshot) -> WorkSnapshot:
    total = 0
    for root in snap.roots:
        if root.is_file():
            if not _capture_file(snap, root, total):
                return _skip(snap, _too_many_bytes())
            total += len(snap.files.get(str(root), b""))
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
            for name in filenames:
                snap.file_count += 1
                if snap.file_count > MAX_SNAPSHOT_FILES:
                    snap.files.clear()
                    return _skip(snap, _too_many_files(MAX_SNAPSHOT_FILES))
                path = Path(dirpath) / name
                added = _capture_file(snap, path, total)
                if added is None:
                    continue
                if added < 0:
                    snap.files.clear()
                    return _skip(snap, _too_many_bytes())
                total += added
    snap.available = True
    snap.mode = "files"
    return snap


def _capture_file(snap: WorkSnapshot, path: Path, total: int) -> Optional[int]:
    """Store one file. None means skipped, -1 means the byte cap was hit."""
    key = str(path.resolve())
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > MAX_FILE_BYTES:
        snap.skipped_large.append(key)
        return None
    if total + size > MAX_SNAPSHOT_BYTES:
        return -1
    try:
        snap.files[key] = path.read_bytes()
    except OSError:
        snap.skipped_large.append(key)
        return None
    return size


def _file_diff_text(snap: WorkSnapshot, limit: int) -> str:
    import difflib

    current = _current_file_map(snap)
    chunks: list[str] = []
    for key in sorted(set(snap.files) | set(current)):
        before = snap.files.get(key)
        after = current.get(key)
        if before == after:
            continue
        if before is None:
            chunks.append(tr("Added file: {path}", path=key))
            text = _decode(after or b"")
            if text is not None:
                chunks.append(text[:2000])
            continue
        if after is None:
            chunks.append(tr("Deleted file: {path}", path=key))
            continue
        old = _decode(before)
        new = _decode(after)
        if old is None or new is None:
            chunks.append(tr("Binary or non-text file changed: {path}", path=key))
            continue
        diff = "\n".join(
            difflib.unified_diff(
                old.splitlines(),
                new.splitlines(),
                fromfile=f"a/{Path(key).name}",
                tofile=f"b/{Path(key).name}",
                lineterm="",
            )
        )
        chunks.append(diff or tr("File changed: {path}", path=key))
    if snap.skipped_large:
        chunks.append(tr("Some large files were not snapshotted and cannot be reverted automatically."))
    return _clip("\n".join(chunk for chunk in chunks if chunk).strip(), limit)


def _current_file_map(snap: WorkSnapshot) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    count = 0
    for root in snap.roots:
        if root.is_file():
            try:
                if root.stat().st_size <= MAX_FILE_BYTES:
                    found[str(root)] = root.read_bytes()
            except OSError:
                continue
            continue
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
            for name in filenames:
                count += 1
                if count > MAX_SNAPSHOT_FILES:
                    return found
                path = Path(dirpath) / name
                key = str(path.resolve())
                if key in snap.skipped_large:
                    continue
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        continue
                    found[key] = path.read_bytes()
                except OSError:
                    continue
    return found


def _file_restore(snap: WorkSnapshot) -> None:
    current = _current_file_map(snap)
    for key, content in snap.files.items():
        path = Path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    for key in current:
        if key not in snap.files and key not in snap.skipped_large:
            path = Path(key)
            if path.is_file() and _is_inside_any(path, snap.roots):
                path.unlink()


def _take_git_snapshot(snap: WorkSnapshot, git_root: Path) -> WorkSnapshot:
    snap.git_root = git_root
    snap.mode = "git"
    snap.pathspecs = _scoped_pathspecs(git_root, snap.roots)
    try:
        entries = _git_status(git_root, snap.pathspecs)
    except subprocess.TimeoutExpired:
        return _skip(snap, tr("Reading git status took too long. Automatic revert is not available for this run."))
    except (OSError, subprocess.CalledProcessError):
        # A detected git repo must not fall back to reading the whole tree.
        # That walk is what reports a 64 MB project cap on a repository.
        return _skip(snap, _git_status_failed())

    if len(entries) > MAX_SNAPSHOT_FILES:
        return _skip(snap, _too_many_changed_files(len(entries)))

    tracked = [(status, path) for status, path in entries if status != "??"]
    untracked = [path for status, path in entries if status == "??"]
    if len(tracked) > MAX_DIRTY_FILES:
        return _skip(snap, _too_many_changed_files(len(tracked)))

    total = 0
    tracked_overflow = False
    for _status, path in tracked:
        content, total, outcome = _read_for_snapshot(git_root / path, total)
        if outcome == "cap":
            tracked_overflow = True
            break
        if outcome == "large":
            snap.skipped_large.append(path)
            continue
        if outcome == "missing":
            snap.dirty[path] = None
            continue
        if content is not None:
            snap.dirty[path] = content
    if tracked_overflow:
        return _skip(snap, _git_changed_bytes())

    untracked_overflow = False
    for path in untracked:
        snap.untracked.add(path)
        content, total, outcome = _read_for_snapshot(git_root / path, total)
        if outcome == "cap":
            untracked_overflow = True
            continue
        if outcome == "large":
            snap.skipped_large.append(path)
            continue
        if content is not None:
            snap.files[path] = content
    snap.file_count = len(entries)
    snap.available = True
    if untracked_overflow:
        snap.warning = _git_untracked_bytes()
    return snap


def _git_diff_text(snap: WorkSnapshot, limit: int) -> str:
    """Diff against the snapshot, so a pre-existing edit is not shown as the agent's change."""
    assert snap.git_root is not None
    try:
        now = _git_status(snap.git_root, snap.pathspecs)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        now = []
    parts: list[str] = []
    seen: set[str] = set()
    fresh: list[str] = []
    for status, path in now:
        seen.add(path)
        if status == "??":
            if path not in snap.untracked:
                parts.append(tr("Added file: {path}", path=path))
                continue
            baseline = snap.files.get(path)
        elif path not in snap.dirty:
            fresh.append(path)
            continue
        else:
            baseline = snap.dirty.get(path)
        if baseline is None:
            continue
        _append_bytes_diff(parts, path, baseline, _read_repo_file(snap.git_root, path))
    for path, baseline in snap.dirty.items():
        if path in seen or baseline is None:
            continue
        _append_bytes_diff(parts, path, baseline, _read_repo_file(snap.git_root, path))
    for path, baseline in snap.files.items():
        if path in seen:
            continue
        _append_bytes_diff(parts, path, baseline, b"")
    if fresh:
        try:
            result = _git(
                snap.git_root,
                ["diff", "--no-color", "--no-ext-diff", "HEAD", "--", *fresh],
                timeout=GIT_TIMEOUT_SEC,
            )
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is not None and result.stdout and result.stdout.strip():
            parts.append(result.stdout.rstrip())
    return _clip("\n".join(part for part in parts if part).strip(), limit)


def _git_restore(snap: WorkSnapshot) -> None:
    assert snap.git_root is not None
    try:
        now = _git_status(snap.git_root, snap.pathspecs)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return
    for status, path in now:
        if status == "??" and path not in snap.untracked:
            target = snap.git_root / path
            if target.is_file():
                target.unlink()
            elif target.is_dir():
                _delete_tree(target)
    for path, content in snap.files.items():
        target = snap.git_root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    tracked = [path for status, path in now if status != "??"]
    if tracked:
        _git(
            snap.git_root,
            ["restore", "--source=HEAD", "--worktree", "--staged", "--", *tracked],
            timeout=GIT_TIMEOUT_SEC,
            check=False,
        )
    for path, content in snap.dirty.items():
        target = snap.git_root / path
        if content is None:
            if target.is_file():
                target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _git_status(root: Path, pathspecs: list[str]) -> list[tuple[str, str]]:
    result = _git(
        root,
        ["status", "--porcelain", "-z", "--untracked-files=all", "--", *(pathspecs or ["."])],
        timeout=GIT_TIMEOUT_SEC,
    )
    return _parse_porcelain_z(result.stdout.encode("utf-8", errors="surrogateescape") if isinstance(result.stdout, str) else result.stdout)


def _git(root: Path, args: list[str], timeout: int, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=check,
        env=env,
    )


def _scoped_pathspecs(git_root: Path, roots: list[Path]) -> list[str]:
    specs: list[str] = []
    base = git_root.resolve()
    for path in roots:
        try:
            rel = path.resolve().relative_to(base)
        except ValueError:
            continue
        specs.append("." if rel == Path(".") else rel.as_posix())
    if not specs:
        specs = ["."]
    for name in sorted(SKIP_DIRS):
        if name != ".git":
            specs.append(f":(exclude){name}")
    return specs


def _read_repo_file(root: Path, rel: str) -> bytes:
    target = root / rel
    try:
        if target.is_file() and target.stat().st_size <= MAX_FILE_BYTES:
            return target.read_bytes()
    except OSError:
        return b""
    return b""


def _append_bytes_diff(parts: list[str], path: str, before: bytes, after: bytes) -> None:
    if before == after:
        return
    old = _decode(before)
    new = _decode(after)
    if old is None or new is None:
        parts.append(tr("Binary or non-text file changed: {path}", path=path))
        return
    import difflib

    diff = "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    parts.append(diff or tr("File changed: {path}", path=path))


def _parse_porcelain_z(raw: bytes) -> list[tuple[str, str]]:
    if not raw:
        return []
    parts = raw.split(b"\0")
    rows: list[tuple[str, str]] = []
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if len(entry) < 4:
            continue
        status = entry[:2].decode("ascii", errors="replace")
        path = entry[3:].decode("utf-8", errors="surrogateescape")
        if "R" in status or "C" in status:
            if index < len(parts) and parts[index]:
                path = parts[index].decode("utf-8", errors="surrogateescape")
                index += 1
        path = path.replace("\\", "/")
        rows.append((status, path))
    return rows


def _is_git_ignored(git_root: Path, path: Path) -> bool:
    """A folder ignored by an outer repo must be snapshotted as files, not as an empty git status."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--", str(path)],
            cwd=str(git_root),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _git_toplevel(path: Path) -> Optional[Path]:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(path if path.is_dir() else path.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    text = result.stdout.strip().strip('"')
    if not text:
        return None
    candidate = Path(text)
    try:
        return candidate.resolve()
    except OSError:
        return candidate


def _skip(snap: WorkSnapshot, warning: str) -> WorkSnapshot:
    snap.available = False
    snap.mode = "skipped"
    snap.warning = warning
    snap.files.clear()
    snap.dirty.clear()
    return snap


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n" + tr("... [diff truncated]")


def _decode(data: bytes) -> Optional[str]:
    if b"\x00" in data[:1024]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _is_inside(path: Path, root: Path) -> bool:
    try:
        left = os.path.normcase(os.path.normpath(str(path.resolve())))
        right = os.path.normcase(os.path.normpath(str(root.resolve())))
    except OSError:
        return False
    return left == right or left.startswith(right + os.sep)


def _is_inside_any(path: Path, roots: list[Path]) -> bool:
    return any(_is_inside(path, root) for root in roots)


def _delete_tree(path: Path) -> None:
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            _delete_tree(child)
        else:
            child.unlink(missing_ok=True)
    path.rmdir()
