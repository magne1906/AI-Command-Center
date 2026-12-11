from __future__ import annotations

import json
import os
import shutil
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "command_center.db"
STATIC_DIR = BASE_DIR / "static"


def _candidate_paths(env_var: str, names: list[str], extra_dirs: list[Path]) -> Optional[str]:
    override = os.environ.get(env_var, "").strip()
    if override and Path(override).exists():
        return override

    for name in names:
        found = shutil.which(name)
        if found:
            return found

    for directory in extra_dirs:
        if not directory.exists():
            continue
        for name in names:
            for ext in ("", ".exe", ".cmd", ".bat", ".ps1"):
                candidate = directory / f"{name}{ext}"
                if candidate.is_file():
                    return str(candidate)
    return None


def detect_agy_binary() -> Optional[str]:
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming_app = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    extra = [
        local_app / "agy" / "bin",
        roaming_app / "Antigravity" / "bin",
        home / ".gemini" / "antigravity" / "bin",
        local_app / "Programs" / "Antigravity" / "bin",
    ]
    return _candidate_paths("AGY_BIN", ["agy"], extra)


def detect_cursor_agent_binary() -> Optional[str]:
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    extra = [
        local_app / "cursor-agent",
        local_app / "Programs" / "cursor" / "resources" / "app" / "bin",
    ]
    return _candidate_paths("CURSOR_AGENT_BIN", ["cursor-agent", "cursor"], extra)


def detect_cursor_ide_binary() -> Optional[str]:
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    extra = [
        local_app / "Programs" / "cursor" / "resources" / "app" / "bin",
        local_app / "Programs" / "cursor",
    ]
    return _candidate_paths("CURSOR_BIN", ["cursor", "Cursor"], extra)


def detect_lms_binary() -> Optional[str]:
    home = Path.home()
    extra = [home / ".lmstudio" / "bin"]
    return _candidate_paths("LMS_BIN", ["lms"], extra)


def detect_claude_binary() -> Optional[str]:
    home = Path.home()
    roaming_app = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    extra = [
        roaming_app / "npm",
        home / ".local" / "bin",
        local_app / "Programs" / "claude",
    ]
    return _candidate_paths("CLAUDE_BIN", ["claude"], extra)


def detect_codex_binary() -> Optional[str]:
    home = Path.home()
    roaming_app = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    extra = [
        roaming_app / "npm",
        home / ".local" / "bin",
    ]
    return _candidate_paths("CODEX_BIN", ["codex"], extra)


def get_lan_ips() -> list[str]:
    ips: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.add(ip)
    except OSError:
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass

    return sorted(ips)


INSTALL_ENGINES: list[dict[str, str]] = [
    {
        "id": "antigravity",
        "label": "Antigravity",
        "hint": "agy CLI. Architect and developer.",
        "read_only_enforced": "1",
    },
    {
        "id": "cursor",
        "label": "Cursor",
        "hint": "cursor-agent, and opening the project in the IDE.",
        "read_only_enforced": "1",
    },
    {
        "id": "qwen",
        "label": "Qwen, local",
        "hint": "PolyStrata, LM Studio, or Ollama. If the server is already running, you can pick models below.",
        "read_only_enforced": "1",
    },
    {
        "id": "openai_api",
        "label": "OpenAI API / FreeLLMAPI",
        "hint": "Any OpenAI-compatible endpoint with custom URL & API key (FreeLLMAPI, Ollama, LM Studio, OpenRouter).",
        "read_only_enforced": "1",
    },
    {
        "id": "claude",
        "label": "Claude Code",
        "hint": "CLI claude.",
        "read_only_enforced": "1",
    },
    {
        "id": "codex",
        "label": "Codex",
        "hint": "CLI codex.",
        "read_only_enforced": "1",
    },
    {
        "id": "custom_cli",
        "label": "Custom CLI",
        "hint": "Any terminal AI CLI tool (aider, opencode, etc.).",
        "read_only_enforced": "0",
    },
]


def _json_str_list(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def read_install_choice(stored: dict[str, str]) -> dict[str, Any]:
    """Engines the board may show. Before the first choice, every known engine stays available."""
    known = [item["id"] for item in INSTALL_ENGINES]
    done = stored.get("setup_complete") == "1"
    engines = [item for item in _json_str_list(stored.get("enabled_engines", "")) if item in known]
    models = _json_str_list(stored.get("enabled_qwen_models", ""))
    if not done or not engines:
        engines = known
        if not done:
            models = []
    return {
        "setup_complete": done,
        "enabled_engines": engines,
        "enabled_qwen_models": models,
    }


@dataclass
class AppSettings:
    host: str = os.environ.get("AICC_HOST", "0.0.0.0")
    port: int = int(os.environ.get("AICC_PORT", "8765"))
    lm_studio_url: str = os.environ.get("LM_STUDIO_URL", "http://127.0.0.1:8080/v1")
    lm_studio_api_key: str = os.environ.get("LM_STUDIO_API_KEY", "local")
    default_qwen_model: str = os.environ.get("QWEN_MODEL", "")
    agy_bin: Optional[str] = field(default_factory=detect_agy_binary)
    cursor_agent_bin: Optional[str] = field(default_factory=detect_cursor_agent_binary)
    cursor_ide_bin: Optional[str] = field(default_factory=detect_cursor_ide_binary)
    claude_bin: Optional[str] = field(default_factory=detect_claude_binary)
    codex_bin: Optional[str] = field(default_factory=detect_codex_binary)
    lms_bin: Optional[str] = field(default_factory=detect_lms_binary)
    antigravity_ls_address: str = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    antigravity_csrf_token: str = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
