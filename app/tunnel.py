from __future__ import annotations

import asyncio
import atexit
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

import httpx

from .git_tools import kill_process_tree_windows
from .i18n import tr

CLOUDFLARE_URL_RE = re.compile(r"(https://[a-zA-Z0-9-]+\.trycloudflare\.com)")
NGROK_URL_RE = re.compile(r"url=(https://[^\s\"']+)")


def detect_cloudflared() -> Optional[str]:
    found = shutil.which("cloudflared")
    if found:
        return found
    for p in (
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
    ):
        if p.is_file():
            return str(p)
    return None


def detect_ngrok() -> Optional[str]:
    found = shutil.which("ngrok")
    if found:
        return found
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    winget_pkgs = local_app / "Microsoft" / "WinGet" / "Packages"
    if winget_pkgs.is_dir():
        for match in winget_pkgs.glob("Ngrok.Ngrok*/ngrok.exe"):
            if match.is_file():
                return str(match)
    return None


class TunnelManager:
    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen[str]] = None
        self._provider: str = ""
        self._public_url: str = ""
        self._error: str = ""
        self._logs: list[str] = []
        self._lock = threading.Lock()
        atexit.register(self.stop_sync)

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def get_status(self) -> dict[str, Any]:
        running = self.is_running()
        if not running and self._proc is not None:
            self._public_url = ""
        return {
            "running": running,
            "provider": self._provider if running else "",
            "public_url": self._public_url if running else "",
            "error": self._error,
            "cloudflared_bin": detect_cloudflared() or "",
            "ngrok_bin": detect_ngrok() or "",
            "logs": self._logs[-10:],
        }

    def stop_sync(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._public_url = ""
            self._provider = ""
        if proc is not None and proc.poll() is None:
            kill_process_tree_windows(proc.pid)

    async def start(self, local_port: int, provider: str = "cloudflared") -> dict[str, Any]:
        await asyncio.to_thread(self.stop_sync)
        self._error = ""
        self._logs = []

        if provider == "ngrok":
            binary = detect_ngrok()
            if not binary:
                raise RuntimeError(tr("ngrok.exe was not found. Use a Cloudflare Tunnel or install ngrok."))
            cmd = [binary, "http", str(local_port), "--log=stdout"]
        else:
            provider = "cloudflared"
            binary = detect_cloudflared()
            if not binary:
                raise RuntimeError(
                    tr("cloudflared.exe was not found. Install Cloudflare Tunnel (`winget install Cloudflare.cloudflared`).")
                )
            cmd = [binary, "tunnel", "--url", f"http://127.0.0.1:{local_port}", "--no-autoupdate"]

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        with self._lock:
            self._proc = proc
            self._provider = provider

        def _watch_output() -> None:
            assert proc.stdout is not None
            for raw_line in iter(proc.stdout.readline, ""):
                line = raw_line.strip()
                if not line:
                    continue
                self._logs.append(line)
                if len(self._logs) > 40:
                    self._logs = self._logs[-40:]
                if provider == "cloudflared":
                    m = CLOUDFLARE_URL_RE.search(line)
                    if m:
                        self._public_url = m.group(1)
                elif provider == "ngrok":
                    m = NGROK_URL_RE.search(line)
                    if m:
                        self._public_url = m.group(1)

        threading.Thread(target=_watch_output, daemon=True).start()

        # Wait up to ~12 seconds for the public HTTPS URL to appear
        for _ in range(30):
            await asyncio.sleep(0.4)
            if self._public_url:
                break
            if proc.poll() is not None:
                tail = "\n".join(self._logs[-5:])
                self._error = tr("Tunnel exited with code {code}: {tail}", code=proc.returncode, tail=tail)
                break
            if provider == "ngrok" and not self._public_url:
                try:
                    async with httpx.AsyncClient(timeout=1.0) as client:
                        r = await client.get("http://127.0.0.1:4040/api/tunnels")
                        if r.status_code == 200:
                            for t in r.json().get("tunnels") or []:
                                pub = str(t.get("public_url") or "")
                                if pub.startswith("https://"):
                                    self._public_url = pub
                                    break
                except Exception:
                    pass

        return self.get_status()
