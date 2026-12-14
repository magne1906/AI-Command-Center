"""Launch Windows CLI shims without letting cmd.exe re-parse the prompt.

cursor-agent.CMD (and many other CLI shims) are batch files. CreateProcess
hands those to cmd.exe, and cmd.exe ends the command at the first newline
even inside quotes. A board prompt starts with a one-line language preamble
and then the role, skills, and task, so the CLI was only seeing the preamble
and was also missing every flag after it, including --trust.

The installer's shim only starts node.exe on index.js. Launching that pair
directly uses the C runtime argument parser, which keeps a quoted multi-line
prompt intact.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

# cursor-agent.ps1 picks the newest versions/<YYYY.M.D[-HH-MM-SS]-hash> directory.
_VERSION_DIR_RE = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})(-\d{2}-\d{2}-\d{2})?-[0-9a-fA-F]+$")
_ENTRY_NAMES = ("index.js", "cursor-agent.js")
_QUOTED_NODE_CALL = re.compile(r'(?i)"([^"]*node(?:\.exe)?)"\s+"([^"]+\.js)"')


def prepare_launch(cmd: list[str], *, windows: bool) -> tuple[list[str], Optional[dict[str, str]]]:
    """Return the argv and optional environment for Popen."""
    argv = subprocess_argv(cmd, windows=windows)
    if not windows or not cmd or not argv:
        return argv, None
    if Path(argv[0]).name.lower() != "node.exe":
        return argv, None
    return argv, _cursor_env(cmd[0])


def subprocess_argv(cmd: list[str], *, windows: bool) -> list[str]:
    """Argv that reaches the program. On Windows a resolved .CMD does not use cmd.exe."""
    if not cmd:
        return []
    if not windows or not _is_batch(cmd[0]):
        return list(cmd)
    resolved = resolve_batch_target(cmd[0])
    if resolved:
        return [*resolved, *cmd[1:]]
    # No real executable was found. cmd.exe still drops everything after a
    # newline, so this path cannot carry a multi-line prompt. Callers keep
    # flags before the prompt so --trust is not one of the dropped tokens.
    return ["cmd.exe", "/d", "/s", "/c", *cmd]


def resolve_batch_target(bin_path: str) -> Optional[list[str]]:
    """node.exe plus the script a cursor-agent or npm .CMD would have started."""
    if not _is_batch(bin_path):
        return None
    base = Path(bin_path).parent
    direct = _node_entry(base)
    if direct:
        return direct
    best: Optional[list[str]] = None
    best_key: Optional[tuple[int, int, int, str, str]] = None
    versions = base / "versions"
    if versions.is_dir():
        for child in versions.iterdir():
            match = _VERSION_DIR_RE.match(child.name)
            if match is None or not child.is_dir():
                continue
            entry = _node_entry(child)
            if entry is None:
                continue
            key = (int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4) or "", child.name)
            if best_key is None or key > best_key:
                best_key = key
                best = entry
    if best:
        return best
    return _entry_from_batch_text(Path(bin_path))


def _node_entry(directory: Path) -> Optional[list[str]]:
    node = directory / "node.exe"
    if not node.is_file():
        return None
    for name in _ENTRY_NAMES:
        script = directory / name
        if script.is_file():
            return [str(node), str(script)]
    return None


def _entry_from_batch_text(path: Path) -> Optional[list[str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _QUOTED_NODE_CALL.search(text)
    if match is None:
        return None
    node = _expand_dp0(match.group(1), path.parent)
    script = _expand_dp0(match.group(2), path.parent)
    if node.is_file() and script.is_file():
        return [str(node), str(script)]
    return None


def _expand_dp0(token: str, base: Path) -> Path:
    # A replacement string would treat \U in C:\Users\... as a regex escape.
    prefix = str(base) + os.sep
    expanded = re.sub(r"(?i)%~dp0", lambda _match: prefix, token)
    return Path(expanded)


def _is_batch(path: str) -> bool:
    return path.lower().endswith((".cmd", ".bat"))


def _cursor_env(original_bin: str) -> Optional[dict[str, str]]:
    """Settings cursor-agent.ps1 would have applied before starting node."""
    lowered = original_bin.lower()
    if "cursor-agent" not in lowered:
        return None
    env = os.environ.copy()
    env.setdefault("CURSOR_INVOKED_AS", Path(original_bin).name)
    local = env.get("LOCALAPPDATA")
    if local:
        env.setdefault("NODE_COMPILE_CACHE", str(Path(local) / "cursor-compile-cache"))
    return env
