"""Snapshot working folders so a CLI run can be kept or reverted."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from .i18n import tr

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".idea",
    "vendor",
    "target",
}
MAX_FILE_BYTES = 5_000_000


class WorkSnapshot:
    def __init__(self, roots: list[Path]) -> None:
        self.roots = [p.resolve() for p in roots if p.exists()]
        self.files: dict[str, Optional[bytes]] = {}
        self.skipped: list[str] = []
        for root in self.roots:
            if root.is_file():
                self._capture(root, root.parent)
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
                for name in filenames:
                    self._capture(Path(dirpath) / name, root)

    def _capture(self, path: Path, root: Path) -> None:
        key = str(path.resolve())
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size > MAX_FILE_BYTES:
            self.skipped.append(key)
            return
        try:
            self.files[key] = path.read_bytes()
        except OSError:
            self.skipped.append(key)

    def _in_roots(self, path: Path) -> bool:
        resolved = path.resolve()
        for root in self.roots:
            if resolved == root or root in resolved.parents:
                return True
        return False

    def current_files(self) -> dict[str, Optional[bytes]]:
        found: dict[str, Optional[bytes]] = {}
        for root in self.roots:
            if root.is_file():
                if root.is_file() and root.stat().st_size <= MAX_FILE_BYTES:
                    found[str(root)] = root.read_bytes()
                continue
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [name for name in dirnames if name not in SKIP_DIRS]
                for name in filenames:
                    path = Path(dirpath) / name
                    key = str(path.resolve())
                    if key in self.skipped:
                        continue
                    try:
                        if path.stat().st_size > MAX_FILE_BYTES:
                            continue
                        found[key] = path.read_bytes()
                    except OSError:
                        continue
        return found

    def unified_diff(self, limit: int = 12000) -> str:
        import difflib

        current = self.current_files()
        chunks: list[str] = []
        keys = sorted(set(self.files) | set(current))
        for key in keys:
            before = self.files.get(key)
            after = current.get(key)
            if before == after:
                continue
            rel = key
            if before is None:
                chunks.append(tr("Added file: {path}", path=rel))
                text = _decode(after or b"")
                if text is not None:
                    chunks.append(text[:2000])
                continue
            if after is None:
                chunks.append(tr("Deleted file: {path}", path=rel))
                continue
            old = _decode(before)
            new = _decode(after)
            if old is None or new is None:
                chunks.append(tr("Binary or non-text file changed: {path}", path=rel))
                continue
            diff = "\n".join(
                difflib.unified_diff(
                    old.splitlines(),
                    new.splitlines(),
                    fromfile=f"a/{Path(rel).name}",
                    tofile=f"b/{Path(rel).name}",
                    lineterm="",
                )
            )
            chunks.append(diff or tr("File changed: {path}", path=rel))
        if self.skipped:
            chunks.append(tr("Some large files were not snapshotted and cannot be reverted automatically."))
        text = "\n".join(chunk for chunk in chunks if chunk).strip()
        if len(text) > limit:
            return text[:limit] + "\n" + tr("... [diff truncated]")
        return text

    def restore(self) -> None:
        current = self.current_files()
        for key, content in self.files.items():
            path = Path(key)
            if content is None:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for key in current:
            if key not in self.files and key not in self.skipped:
                path = Path(key)
                if self._in_roots(path) and path.is_file():
                    path.unlink()

    def discard(self) -> None:
        self.files.clear()


def take_snapshot(dirs: list[str]) -> WorkSnapshot:
    roots = []
    for raw in dirs:
        path = Path(raw)
        if path.exists():
            roots.append(path)
    return WorkSnapshot(roots)


def _decode(data: bytes) -> Optional[str]:
    if b"\x00" in data[:1024]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None
