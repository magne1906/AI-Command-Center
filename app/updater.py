"""Check and apply updates from GitHub without discarding local work or data/."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import BASE_DIR
from .i18n import tr
from .version import VERSION

GITHUB_REPO = os.environ.get("AICC_UPDATE_REPO", "magne1906/AI-Command-Center")
DEFAULT_BRANCH = "main"
DEFAULT_INTERVAL_HOURS = 6
# sysexits EX_TEMPFAIL. start.bat / start.ps1 / start.sh loop on this code.
RESTART_EXIT_CODE = 75
SUPERVISED_ENV = "AICC_SUPERVISED"
_CREATE_NEW_CONSOLE = 0x00000010
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_VERSION_RE = re.compile(r"""VERSION\s*=\s*["']([^"']+)["']""")


class UpdateError(Exception):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def compare_versions(left: str, right: str) -> int:
    """Return 1 when left is newer, -1 when right is newer, 0 when they match."""
    a = _version_parts(left)
    b = _version_parts(right)
    width = max(len(a), len(b))
    a = a + (0,) * (width - len(a))
    b = b + (0,) * (width - len(b))
    if a > b:
        return 1
    if a < b:
        return -1
    return 0


def _version_parts(value: str) -> tuple[int, ...]:
    text = (value or "").strip().lstrip("vV")
    parts: list[int] = []
    for chunk in re.split(r"[.\-+]", text):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        if digits:
            parts.append(int(digits))
    return tuple(parts)


def read_version_text(text: str) -> str:
    match = _VERSION_RE.search(text or "")
    return match.group(1).strip() if match else ""


def read_local_version(root: Path) -> str:
    path = root / "app" / "version.py"
    if path.is_file():
        found = read_version_text(path.read_text(encoding="utf-8", errors="replace"))
        if found:
            return found
    return VERSION


def file_digest(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_git_checkout(root: Path) -> bool:
    return (root / ".git").exists()


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    return env


def run_git(root: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=check,
            env=_git_env(),
        )
    except FileNotFoundError as exc:
        raise UpdateError(tr("Git was not found on this computer, so the checkout cannot be updated."), "git_missing") from exc


def git_commit(root: Path) -> str:
    if not is_git_checkout(root):
        return ""
    try:
        result = run_git(root, ["rev-parse", "--short=8", "HEAD"])
    except (UpdateError, subprocess.CalledProcessError):
        return ""
    return result.stdout.strip()


def current_branch(root: Path) -> str:
    result = run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    return result.stdout.strip()


def tracked_changes(root: Path) -> list[str]:
    """Uncommitted changes to tracked files. Untracked files are ignored on purpose."""
    result = run_git(root, ["status", "--porcelain", "--untracked-files=no"])
    lines = [line[3:].strip() for line in result.stdout.splitlines() if line.strip()]
    return lines


def _rev(root: Path, ref: str) -> str:
    result = run_git(root, ["rev-parse", ref])
    return result.stdout.strip()


def commit_subjects(root: Path, old: str, new: str, limit: int = 20) -> list[str]:
    if not old or not new or old == new:
        return []
    result = run_git(root, ["log", "--pretty=%s", f"{old}..{new}", f"-n{limit}"], check=False)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def inspect_git(root: Path, branch: str, fetch: bool = True) -> dict[str, Any]:
    """Fetch and compare HEAD with origin/<branch>. Never changes the working tree."""
    branch = (branch or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
    if fetch:
        fetched = run_git(root, ["fetch", "origin", branch], check=False)
        if fetched.returncode != 0:
            detail = (fetched.stderr or fetched.stdout or "").strip()
            low = detail.lower()
            if "authentication" in low or "401" in low or "403" in low or "could not read" in low and "username" in low:
                raise UpdateError(
                    tr("Git could not authenticate with GitHub. This machine needs working git credentials for the repository. {detail}", detail=detail[:300]),
                    "auth",
                )
            if "could not resolve" in low or "network" in low or "unable to access" in low or "failed to connect" in low:
                raise UpdateError(
                    tr("No network connection. Check the internet and try again."),
                    "network",
                )
            raise UpdateError(
                tr("Could not fetch updates from origin. {detail}", detail=detail[:300] or tr("unknown git error")),
                "fetch",
            )
    local_branch = current_branch(root)
    local = _rev(root, "HEAD")
    remote_ref = f"origin/{branch}"
    try:
        remote = _rev(root, remote_ref)
    except subprocess.CalledProcessError as exc:
        raise UpdateError(
            tr("The remote branch {branch} was not found after fetch.", branch=branch),
            "fetch",
        ) from exc
    base = run_git(root, ["merge-base", "HEAD", remote_ref]).stdout.strip()
    dirty = tracked_changes(root)
    if local == remote:
        relation = "up_to_date"
    elif base == local:
        relation = "fast_forward"
    elif base == remote:
        relation = "ahead"
    else:
        relation = "diverged"
    return {
        "mode": "git",
        "branch": branch,
        "local_branch": local_branch,
        "local_commit": local,
        "remote_commit": remote,
        "relation": relation,
        "dirty": dirty,
        "changelog": commit_subjects(root, local, remote) if relation == "fast_forward" else [],
        "version": read_local_version(root),
    }


def apply_git_fast_forward(root: Path, branch: str) -> dict[str, Any]:
    info = inspect_git(root, branch, fetch=True)
    _guard_git_apply(info, branch)
    before = file_digest(root / "requirements.txt")
    merged = run_git(root, ["merge", "--ff-only", f"origin/{branch}"], check=False)
    if merged.returncode != 0:
        detail = (merged.stderr or merged.stdout or "").strip()
        raise UpdateError(
            tr("Could not fast-forward. {detail}", detail=detail[:300] or tr("git merge --ff-only failed")),
            "ff_failed",
        )
    after = file_digest(root / "requirements.txt")
    info["version"] = read_local_version(root)
    info["commit"] = git_commit(root)
    info["pip_needed"] = before != after
    info["applied"] = True
    return info


def _guard_git_apply(info: dict[str, Any], branch: str) -> None:
    local_branch = info.get("local_branch") or ""
    if local_branch in ("", "HEAD") or local_branch != branch:
        raise UpdateError(
            tr(
                "This checkout is on {current}, not {branch}. Updates fast-forward only that branch and will not switch branches.",
                current=local_branch or tr("a detached commit"),
                branch=branch,
            ),
            "wrong_branch",
        )
    if info.get("dirty"):
        files = ", ".join(info["dirty"][:8])
        raise UpdateError(
            tr(
                "This folder has uncommitted changes to tracked files ({files}). Commit or stash them, then update. The board will not discard your changes.",
                files=files or tr("tracked files"),
            ),
            "dirty",
        )
    relation = info.get("relation")
    if relation == "diverged":
        raise UpdateError(
            tr(
                "History has diverged from {branch}. Fast-forward only. The board will not merge or discard local commits.",
                branch=branch,
            ),
            "diverged",
        )
    if relation != "fast_forward":
        raise UpdateError(tr("Already up to date ({version}).", version=info.get("version") or VERSION), "up_to_date")


def github_headers(token: str) -> dict[str, str]:
    headers = {
        "User-Agent": "AI-Command-Center",
        "Accept": "application/vnd.github+json",
    }
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def query_github(client: httpx.Client, repo: str, branch: str, token: str) -> dict[str, Any]:
    """Ask GitHub what the latest release or branch commit is. Does not extract files."""
    headers = github_headers(token)
    try:
        release = client.get(f"https://api.github.com/repos/{repo}/releases/latest", headers=headers)
    except httpx.TransportError as exc:
        raise UpdateError(tr("No network connection. Check the internet and try again."), "network") from exc
    if release.status_code == 401:
        raise UpdateError(
            tr("GitHub rejected the token (HTTP 401). Add a token in Settings for a private repository."),
            "auth",
        )
    if release.status_code == 200:
        payload = release.json()
        tag = str(payload.get("tag_name") or "").strip()
        return {
            "kind": "release",
            "version": tag.lstrip("vV") or tag,
            "tag": tag,
            "notes": str(payload.get("body") or "").strip(),
            "zip_url": str(payload.get("zipball_url") or ""),
            "commit": "",
        }
    try:
        commit = client.get(f"https://api.github.com/repos/{repo}/commits/{branch}", headers=headers)
    except httpx.TransportError as exc:
        raise UpdateError(tr("No network connection. Check the internet and try again."), "network") from exc
    if commit.status_code == 401:
        raise UpdateError(
            tr("GitHub rejected the token (HTTP 401). Add a token in Settings for a private repository."),
            "auth",
        )
    if commit.status_code != 200:
        raise UpdateError(
            tr("GitHub returned HTTP {status} for {repo}.", status=commit.status_code, repo=repo),
            "github",
        )
    sha = str((commit.json() or {}).get("sha") or "")
    version = _remote_version(client, repo, branch, headers)
    return {
        "kind": "branch",
        "version": version,
        "tag": "",
        "notes": "",
        "zip_url": f"https://api.github.com/repos/{repo}/zipball/{branch}",
        "commit": sha,
    }


def _remote_version(client: httpx.Client, repo: str, branch: str, headers: dict[str, str]) -> str:
    response = client.get(f"https://api.github.com/repos/{repo}/contents/app/version.py", params={"ref": branch}, headers=headers)
    if response.status_code != 200:
        return ""
    import base64

    content = (response.json() or {}).get("content") or ""
    try:
        text = base64.b64decode(content).decode("utf-8", errors="replace")
    except Exception:
        return ""
    return read_version_text(text)


def download_zip(client: httpx.Client, url: str, token: str, dest: Path) -> None:
    headers = github_headers(token)
    headers["Accept"] = "application/vnd.github+json"
    try:
        response = client.get(url, headers=headers, follow_redirects=True)
    except httpx.TransportError as exc:
        raise UpdateError(tr("No network connection. Check the internet and try again."), "network") from exc
    if response.status_code == 401:
        raise UpdateError(
            tr("GitHub rejected the token (HTTP 401). Add a token in Settings for a private repository."),
            "auth",
        )
    if response.status_code != 200 or not response.content:
        raise UpdateError(tr("Could not download the update (HTTP {status}).", status=response.status_code), "download")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(response.content)


def _safe_target(dest: Path, relative: Path) -> Optional[Path]:
    if not relative.parts or relative.parts[0] in {"data", ".git"}:
        return None
    if any(part == ".." for part in relative.parts):
        return None
    target = (dest / relative).resolve()
    root = dest.resolve()
    if target != root and root not in target.parents:
        return None
    return target


def apply_extracted_tree(source: Path, dest: Path, backup: Path) -> None:
    """Copy app files over dest. Never reads or writes dest/data. Previous files go to backup."""
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(source)
        target = _safe_target(dest, relative)
        if target is None:
            continue
        if target.is_file():
            saved = backup / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def zip_root(extracted: Path) -> Path:
    entries = [item for item in extracted.iterdir() if item.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extracted


def apply_zip_archive(archive: Path, dest: Path, backup: Path) -> None:
    staging = dest / "data" / "updates" / "extract"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = Path(info.filename)
            if name.is_absolute() or ".." in name.parts:
                raise UpdateError(tr("The update archive contains an unsafe path."), "archive")
        bundle.extractall(staging)
    apply_extracted_tree(zip_root(staging), dest, backup)
    shutil.rmtree(staging, ignore_errors=True)


def restore_backup(backup: Path, dest: Path) -> None:
    if not backup.is_dir():
        raise UpdateError(tr("There is no previous version to restore."), "no_backup")
    for path in backup.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(backup)
        target = _safe_target(dest, relative)
        if target is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def pip_install(root: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
        cwd=str(root),
        check=False,
    )


def restart_argv(host: str, port: int) -> list[str]:
    return [sys.executable, "main.py", "--host", host, "--port", str(port)]


def is_supervised(env: Optional[dict[str, str]] = None) -> bool:
    """True when start.bat, start.ps1, or start.sh will restart us in this console."""
    source = os.environ if env is None else env
    return str(source.get(SUPERVISED_ENV, "")).strip().lower() in {"1", "true", "yes", "on"}


def restart_exit_code(env: Optional[dict[str, str]] = None) -> int:
    """75 asks the launcher to start main.py again. 0 is for the detached fallback."""
    return RESTART_EXIT_CODE if is_supervised(env) else 0


def windows_restart_creationflags(*, breakaway: bool) -> int:
    """A new console, broken out of the parent's job when Windows allows it."""
    flags = _CREATE_NEW_CONSOLE | _CREATE_NEW_PROCESS_GROUP
    if breakaway:
        flags |= _CREATE_BREAKAWAY_FROM_JOB
    return flags


def _popen_detached(cmd: list[str], cwd: str) -> None:
    if os.name != "nt":
        subprocess.Popen(
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return
    last_error: Optional[OSError] = None
    for breakaway in (True, False):
        try:
            subprocess.Popen(
                cmd,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=windows_restart_creationflags(breakaway=breakaway),
                close_fds=True,
            )
            return
        except OSError as exc:
            last_error = exc
    if last_error is not None:
        raise last_error


def launch_restart(host: str, port: int, root: Path) -> None:
    """Fallback when no launcher is waiting: a detached helper starts main.py."""
    helper = (
        "import os, socket, subprocess, sys, time\n"
        "host, port, root = sys.argv[1], int(sys.argv[2]), sys.argv[3]\n"
        "for _ in range(80):\n"
        "    sock = socket.socket()\n"
        "    sock.settimeout(0.2)\n"
        "    try:\n"
        "        busy = sock.connect_ex(('127.0.0.1', port)) == 0\n"
        "    except OSError:\n"
        "        busy = False\n"
        "    finally:\n"
        "        sock.close()\n"
        "    if not busy:\n"
        "        break\n"
        "    time.sleep(0.25)\n"
        "cmd = [sys.executable, 'main.py', '--host', host, '--port', str(port)]\n"
        "if os.name != 'nt':\n"
        "    subprocess.Popen(cmd, cwd=root, start_new_session=True)\n"
        "else:\n"
        "    new_console, new_group, breakaway = 0x00000010, 0x00000200, 0x01000000\n"
        "    last = None\n"
        "    for flags in (new_console | new_group | breakaway, new_console | new_group):\n"
        "        try:\n"
        "            subprocess.Popen(cmd, cwd=root, creationflags=flags, close_fds=True)\n"
        "            last = None\n"
        "            break\n"
        "        except OSError as exc:\n"
        "            last = exc\n"
        "    if last is not None:\n"
        "        raise last\n"
    )
    _popen_detached([sys.executable, "-c", helper, host, str(port), str(root)], str(root))


def prepare_restart(host: str, port: int, root: Path, env: Optional[dict[str, str]] = None) -> int:
    """Supervised launchers restart in-process. Everyone else gets the helper."""
    if is_supervised(env):
        return RESTART_EXIT_CODE
    launch_restart(host, port, root)
    return 0


def status_from_git(info: dict[str, Any]) -> dict[str, Any]:
    relation = info["relation"]
    version = info.get("version") or VERSION
    if info.get("local_branch") not in (info.get("branch"),):
        return {
            "state": "wrong_branch",
            "code": "wrong_branch",
            "available": False,
            "message": tr(
                "This checkout is on {current}, not {branch}. Updates fast-forward only that branch and will not switch branches.",
                current=info.get("local_branch") or tr("a detached commit"),
                branch=info.get("branch"),
            ),
        }
    if relation == "fast_forward" and info.get("dirty"):
        files = ", ".join(info["dirty"][:8])
        return {
            "state": "dirty",
            "code": "dirty",
            "available": True,
            "message": tr(
                "An update is available, but this folder has uncommitted changes to tracked files ({files}). Commit or stash them first. The board will not discard your changes.",
                files=files or tr("tracked files"),
            ),
        }
    if relation == "fast_forward":
        return {
            "state": "available",
            "code": "available",
            "available": True,
            "message": tr("An update is available."),
        }
    if relation == "diverged":
        return {
            "state": "diverged",
            "code": "diverged",
            "available": False,
            "message": tr(
                "History has diverged from {branch}. Fast-forward only. The board will not merge or discard local commits.",
                branch=info.get("branch"),
            ),
        }
    if relation == "ahead":
        return {
            "state": "ahead",
            "code": "ahead",
            "available": False,
            "message": tr("This checkout is ahead of {branch}. There is nothing new to fast-forward.", branch=info.get("branch")),
        }
    return {
        "state": "up_to_date",
        "code": "up_to_date",
        "available": False,
        "message": tr("Already up to date ({version}).", version=version),
    }


def describe_install(version: str, commit: str, changelog: list[str]) -> dict[str, Any]:
    return {
        "version": version,
        "commit": commit,
        "changelog": changelog[:20],
        "at": datetime.now(timezone.utc).isoformat(),
    }


def install_root_of(app: Any) -> Path:
    custom = getattr(app.state, "update_root", None)
    return Path(custom) if custom else BASE_DIR


def updates_dir(root: Path) -> Path:
    path = root / "data" / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bool_setting(stored: dict[str, str], key: str, default: bool) -> bool:
    raw = stored.get(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _interval(stored: dict[str, str]) -> int:
    try:
        hours = int(stored.get("update_interval_hours", "") or DEFAULT_INTERVAL_HOURS)
    except ValueError:
        hours = DEFAULT_INTERVAL_HOURS
    return max(1, min(168, hours))


def _token(stored: dict[str, str]) -> str:
    saved = stored.get("github_token", "").strip()
    if saved:
        return saved
    return os.environ.get("AICC_GITHUB_TOKEN", "").strip() or os.environ.get("GITHUB_TOKEN", "").strip()


def _branch(stored: dict[str, str]) -> str:
    return (stored.get("update_branch", "") or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH


def _notice(stored: dict[str, str]) -> Optional[dict[str, Any]]:
    import json

    raw = stored.get("update_notice", "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def public_status(db: Any, root: Path) -> dict[str, Any]:
    import json

    stored = db.get_settings_dict()
    last: dict[str, Any] = {}
    raw = stored.get("update_last_status", "").strip()
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                last = loaded
        except json.JSONDecodeError:
            last = {}
    backup = root / "data" / "updates" / "backup"
    return {
        "version": read_local_version(root),
        "commit": git_commit(root),
        "mode": "git" if is_git_checkout(root) else "zip",
        "branch": _branch(stored),
        "auto_check": _bool_setting(stored, "update_auto_check", True),
        "auto_install": _bool_setting(stored, "update_auto_install", False),
        "interval_hours": _interval(stored),
        "last_check": stored.get("update_last_check", ""),
        "has_github_token": bool(_token(stored)),
        "state": last.get("state", "unknown"),
        "code": last.get("code", ""),
        "available": bool(last.get("available")),
        "message": last.get("message", ""),
        "changelog": last.get("changelog") or [],
        "remote_version": last.get("remote_version", ""),
        "remote_commit": last.get("remote_commit", ""),
        "notice": _notice(stored),
        "backup_available": backup.is_dir() and any(backup.rglob("*")),
    }


def _save_status(db: Any, payload: dict[str, Any]) -> None:
    import json

    db.set_settings(
        {
            "update_last_check": datetime.now(timezone.utc).isoformat(),
            "update_last_status": json.dumps(
                {
                    "state": payload.get("state", ""),
                    "code": payload.get("code", ""),
                    "available": bool(payload.get("available")),
                    "message": payload.get("message", ""),
                    "changelog": payload.get("changelog") or [],
                    "remote_version": payload.get("remote_version", ""),
                    "remote_commit": payload.get("remote_commit", ""),
                },
                ensure_ascii=False,
            ),
        }
    )


def check_for_updates(db: Any, root: Path, repo: str = GITHUB_REPO) -> dict[str, Any]:
    stored = db.get_settings_dict()
    branch = _branch(stored)
    try:
        if is_git_checkout(root):
            info = inspect_git(root, branch, fetch=True)
            summary = status_from_git(info)
            payload = {
                **summary,
                "changelog": info.get("changelog") or [],
                "remote_version": "",
                "remote_commit": info.get("remote_commit", ""),
                "version": read_local_version(root),
                "commit": git_commit(root),
            }
        else:
            payload = _check_zip(db, root, repo, branch, _token(stored))
    except UpdateError as exc:
        payload = {"state": "error", "code": exc.code, "available": False, "message": str(exc), "changelog": []}
    except Exception as exc:
        payload = {
            "state": "error",
            "code": "error",
            "available": False,
            "message": tr("Could not check for updates: {error}", error=exc),
            "changelog": [],
        }
    _save_status(db, payload)
    return public_status(db, root)


def _check_zip(db: Any, root: Path, repo: str, branch: str, token: str) -> dict[str, Any]:
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        remote = query_github(client, repo, branch, token)
        local_version = read_local_version(root)
        stored = db.get_settings_dict()
        installed = stored.get("installed_commit", "").strip()
        newer = False
        if remote.get("kind") == "release" and remote.get("version"):
            newer = compare_versions(remote["version"], local_version) > 0
        elif remote.get("commit"):
            if not installed:
                if remote.get("version") and compare_versions(remote["version"], local_version) > 0:
                    newer = True
                else:
                    db.set_settings({"installed_commit": remote["commit"]})
                    newer = False
            else:
                newer = remote["commit"] != installed
        changelog = [line.strip() for line in str(remote.get("notes") or "").splitlines() if line.strip()][:20]
        if newer and remote.get("zip_url"):
            archive = updates_dir(root) / "pending.zip"
            download_zip(client, remote["zip_url"], token, archive)
            import json

            (updates_dir(root) / "pending.json").write_text(
                json.dumps(
                    {
                        "version": remote.get("version") or "",
                        "commit": remote.get("commit") or "",
                        "changelog": changelog,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return {
                "state": "available",
                "code": "available",
                "available": True,
                "message": tr("An update is available."),
                "changelog": changelog,
                "remote_version": remote.get("version") or "",
                "remote_commit": remote.get("commit") or "",
            }
    return {
        "state": "up_to_date",
        "code": "up_to_date",
        "available": False,
        "message": tr("Already up to date ({version}).", version=read_local_version(root)),
        "changelog": [],
        "remote_version": remote.get("version") or "",
        "remote_commit": remote.get("commit") or "",
    }


def install_update(
    db: Any,
    root: Path,
    *,
    busy: bool,
    run_pip: bool = True,
    restart: bool = False,
    host: str = "0.0.0.0",
    port: int = 8765,
    repo: str = GITHUB_REPO,
) -> dict[str, Any]:
    if busy:
        raise UpdateError(
            tr("An agent is still running. The update waits until the run finishes."),
            "busy",
        )
    stored = db.get_settings_dict()
    branch = _branch(stored)
    if is_git_checkout(root):
        info = apply_git_fast_forward(root, branch)
        version = info.get("version") or read_local_version(root)
        commit = info.get("commit") or ""
        changelog = info.get("changelog") or []
        pip_needed = bool(info.get("pip_needed"))
        if info.get("remote_commit"):
            db.set_settings({"installed_commit": info["remote_commit"]})
    else:
        archive = updates_dir(root) / "pending.zip"
        if not archive.is_file():
            _check_zip(db, root, repo, branch, _token(stored))
        if not archive.is_file():
            raise UpdateError(tr("Already up to date ({version}).", version=read_local_version(root)), "up_to_date")
        import json

        meta: dict[str, Any] = {}
        meta_path = updates_dir(root) / "pending.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                meta = {}
        before = file_digest(root / "requirements.txt")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        backup = updates_dir(root) / "backup"
        if backup.exists():
            shutil.rmtree(backup)
        backup.mkdir(parents=True, exist_ok=True)
        apply_zip_archive(archive, root, backup)
        after = file_digest(root / "requirements.txt")
        version = read_local_version(root) or str(meta.get("version") or "")
        commit = str(meta.get("commit") or "")
        changelog = list(meta.get("changelog") or [])
        pip_needed = before != after
        if commit:
            db.set_settings({"installed_commit": commit})
        archive.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
    if pip_needed and run_pip:
        pip_install(root)
    notice = describe_install(version, commit, changelog)
    import json

    db.set_settings({"update_notice": json.dumps(notice, ensure_ascii=False)})
    _save_status(
        db,
        {
            "state": "up_to_date",
            "code": "up_to_date",
            "available": False,
            "message": tr("Updated to {version}.", version=version),
            "changelog": changelog,
            "remote_version": version,
            "remote_commit": commit,
        },
    )
    if restart:
        prepare_restart(host, port, root)
    refreshed = public_status(db, root)
    refreshed["restarting"] = restart
    refreshed["pip_needed"] = pip_needed
    return refreshed


def rollback_update(db: Any, root: Path, *, busy: bool, restart: bool = False, host: str = "0.0.0.0", port: int = 8765) -> dict[str, Any]:
    if busy:
        raise UpdateError(tr("An agent is still running. The update waits until the run finishes."), "busy")
    backup = updates_dir(root) / "backup"
    restore_backup(backup, root)
    version = read_local_version(root)
    import json

    notice = describe_install(version, git_commit(root), [tr("Restored the previous version.")])
    db.set_settings({"update_notice": json.dumps(notice, ensure_ascii=False)})
    if restart:
        prepare_restart(host, port, root)
    payload = public_status(db, root)
    payload["restarting"] = restart
    return payload


async def update_supervisor(app: Any) -> None:
    import asyncio

    await asyncio.sleep(3)
    while True:
        stored = app.state.db.get_settings_dict()
        hours = _interval(stored)
        if _bool_setting(stored, "update_auto_check", True):
            root = install_root_of(app)
            try:
                status = await asyncio.to_thread(check_for_updates, app.state.db, root)
                if status.get("available") and _bool_setting(app.state.db.get_settings_dict(), "update_auto_install", False):
                    if app.state.manager.has_active_runs():
                        status["code"] = "busy"
                        status["message"] = tr("An agent is still running. The update waits until the run finishes.")
                    else:
                        status = await asyncio.to_thread(
                            install_update,
                            app.state.db,
                            root,
                            busy=False,
                            host=app.state.settings.host,
                            port=int(getattr(app.state.settings, "port", None) or 8765),
                        )
                await app.state.manager.broadcast("update_status", status)
                if status.get("restarting"):
                    await asyncio.sleep(0.4)
                    os._exit(restart_exit_code())
            except Exception:
                pass
        await asyncio.sleep(hours * 3600)
