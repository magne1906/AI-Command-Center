from __future__ import annotations

import argparse
import json
import socket
import urllib.request
import webbrowser
from threading import Timer
from typing import Optional

import uvicorn

from app.config import AppSettings
from app.server import create_app
from app.version import VERSION


def find_existing_instance(start_port: int = 8765) -> Optional[str]:
    """Checks if AI Command Center is already running locally to avoid duplicate instances."""
    for port in range(start_port, start_port + 10):
        url = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{url}/api/bootstrap", timeout=0.6) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    if isinstance(data, dict) and "projects" in data and "agents" in data:
                        return url
        except Exception:
            continue
    return None


def find_free_port(preferred: int, host: str = "0.0.0.0") -> int:
    for candidate in range(preferred, preferred + 25):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s1:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    s1.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                s1.bind((host, candidate))
            if host == "0.0.0.0":
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s2:
                    s2.bind(("127.0.0.1", candidate))
            return candidate
        except OSError:
            continue
    return preferred


def main() -> None:
    settings = AppSettings()
    parser = argparse.ArgumentParser(description="AI Command Center for Windows (Antigravity + Cursor + Qwen)")
    parser.add_argument("--host", default=settings.host, help="Server host (default 0.0.0.0 so phones on Wi-Fi can connect)")
    parser.add_argument("--port", type=int, default=0, help="Server port (default 8765, or the next free port)")
    parser.add_argument("--open", action="store_true", help="Open the board in the browser")
    args = parser.parse_args()

    if args.open and args.port == 0:
        existing_url = find_existing_instance(settings.port)
        if existing_url:
            print(f"\n  AI Command Center is already running: {existing_url} — opening the browser...", flush=True)
            webbrowser.open(existing_url)
            return

    port = args.port if args.port > 0 else find_free_port(settings.port, args.host)
    app = create_app(auto_updates=True)
    app.state.settings.port = port

    url = f"http://127.0.0.1:{port}"
    print(f"\n  AI Command Center {VERSION} is running: {url}", flush=True)
    if args.open:
        Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
