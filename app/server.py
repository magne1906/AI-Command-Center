from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import subprocess
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .access_control import is_loopback_host, requires_access_key
from .local_guard import LoginRateLimiter, host_is_allowed, needs_session_cookie, origin_is_allowed
from .config import INSTALL_ENGINES, STATIC_DIR, AppSettings, get_lan_ips, read_install_choice
from .project_guides import publish_project_guides
from .fs_browse import is_hidden_service_dir, resolve_new_folder
from .relocate import FolderMissing, client_may_open_folder_dialog, pick_folder_native, suggest_replacement_folders
from .updater import (
    UpdateError,
    check_for_updates,
    install_root_of,
    install_update,
    public_status,
    restart_exit_code,
    rollback_update,
    update_supervisor,
)
from .backup import (
    build_diagnostics_zip,
    create_backup,
    list_backups,
    maybe_daily_backup,
    prune_backups,
    restore_backup,
)
from .database import Database, parse_skill_markdown, utc_now
from .logging_setup import setup_logging
from .git_tools import get_git_overview, launch_external_action
from .worktrees import merge_into_working_branch, remove_task_worktree, worktree_diff_text
from .i18n import current_lang, overlay_for_client, resolve_lang, tr
from .qr_svg import generate_qr_svg
from .runners.manager import RunManager
from .runners.qwen_runner import fetch_lm_studio_models
from .skill_importer import fetch_skills_from_url
from .tunnel import TunnelManager


class ProjectCreate(BaseModel):
    name: str
    path: str
    extra_dirs: list[str] = Field(default_factory=list)
    description: str = ""
    color: str = "#6366f1"
    publish_guides: Optional[bool] = None
    use_worktrees: Optional[bool] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    path: Optional[str] = None
    extra_dirs: Optional[list[str]] = None
    description: Optional[str] = None
    color: Optional[str] = None
    publish_guides: Optional[bool] = None
    use_worktrees: Optional[bool] = None


class SkillCreate(BaseModel):
    name: str
    category: str = "General"
    description: str = ""
    instructions: str


class SkillUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    instructions: Optional[str] = None


class SkillImportRequest(BaseModel):
    markdown: str = ""
    file_path: str = ""
    url: str = ""
    fallback_name: str = "Imported skill"


class SetupRequest(BaseModel):
    engines: list[str] = Field(default_factory=list)
    qwen_models: list[str] = Field(default_factory=list)


class AgentCreate(BaseModel):
    name: str
    engine: str
    role: str = "developer"
    avatar_color: str = "#6366f1"
    icon: str = "bot"
    model: str = ""
    permission_mode: str = "ask_approval"
    system_prompt: str = ""
    extra_args: str = ""
    api_base_url: str = ""
    api_key: str = ""
    cli_command: str = ""
    skill_ids: list[str] = Field(default_factory=list)
    work_dirs: list[str] = Field(default_factory=list)


class AgentUpdate(BaseModel):
    name: Optional[str] = None
    engine: Optional[str] = None
    role: Optional[str] = None
    avatar_color: Optional[str] = None
    icon: Optional[str] = None
    model: Optional[str] = None
    permission_mode: Optional[str] = None
    system_prompt: Optional[str] = None
    extra_args: Optional[str] = None
    api_base_url: Optional[str] = None
    api_key: Optional[str] = None
    cli_command: Optional[str] = None
    skill_ids: Optional[list[str]] = None
    work_dirs: Optional[list[str]] = None


class OpenAIProbeRequest(BaseModel):
    api_base_url: str
    api_key: str = ""
    agent_id: str = ""


class TaskCreate(BaseModel):
    project_id: str
    title: str
    description: str = ""
    status: str = "todo"
    priority: str = "medium"
    agent_id: Optional[str] = None
    permission_mode: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    work_dirs: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    initial_prompt: str = ""
    auto_run: bool = False


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[str] = None
    agent_id: Optional[str] = None
    permission_mode: Optional[str] = None
    handoff_brief: Optional[str] = None
    tags: Optional[list[str]] = None
    work_dirs: Optional[list[str]] = None
    skill_ids: Optional[list[str]] = None
    position: Optional[int] = None


class RunRequest(BaseModel):
    prompt: str
    agent_id: Optional[str] = None


class HandoffRequest(BaseModel):
    target_agent_id: str
    brief: str
    permission_mode: Optional[str] = None
    auto_start: bool = True
    instruction: str = "Implement the task exactly as the architect's brief describes."


class ApprovalDecision(BaseModel):
    approved: bool
    note: str = ""


class ExternalOpenRequest(BaseModel):
    action: str
    prompt: str = ""


class TunnelStartRequest(BaseModel):
    provider: str = "cloudflared"


class RelocateRequest(BaseModel):
    path: str
    apply: bool = False


class MkdirRequest(BaseModel):
    parent: str
    name: str


class TokenLoginRequest(BaseModel):
    token: str


class UpdatePrefs(BaseModel):
    auto_check: Optional[bool] = None
    auto_install: Optional[bool] = None
    interval_hours: Optional[int] = None
    branch: Optional[str] = None
    github_token: Optional[str] = None


class UpdateInstall(BaseModel):
    restart: bool = True


def _trust_lan_enabled(db: Any) -> bool:
    raw = db.get_settings_dict().get("trust_lan", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _render_remote_login_html() -> str:
    lang = current_lang.get()
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>__LOGIN_TITLE__</title>
  <style>
    body { margin:0; min-height:100dvh; display:flex; align-items:center; justify-content:center; background:#0b0f17; color:#e6edf7; font-family:"Segoe UI",sans-serif; padding:16px; }
    .card { background:#151d2c; border:1px solid #263248; border-radius:12px; padding:24px; width:min(380px,100%); box-shadow:0 16px 40px rgba(0,0,0,0.5); }
    h2 { margin:0 0 8px; font-size:18px; }
    p { margin:0 0 16px; font-size:13px; color:#93a3bf; line-height:1.45; }
    input { width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px; border:1px solid #33425e; background:#0b0f17; color:#fff; font-size:14px; margin-bottom:12px; }
    button { width:100%; padding:10px; border-radius:8px; border:none; background:#6366f1; color:#fff; font-weight:600; font-size:14px; cursor:pointer; }
    .err { color:#fca5a5; font-size:12.5px; margin-top:10px; display:none; }
  </style>
</head>
<body>
  <div class="card">
    <h2>🔒 AI Command Center</h2>
    <p>__LOGIN_BODY__</p>
    <input type="password" id="tok" placeholder="__LOGIN_KEY__" autofocus onkeydown="if(event.key==='Enter')login()" />
    <button onclick="login()">__LOGIN_BUTTON__</button>
    <div class="err" id="err">__LOGIN_ERROR__</div>
  </div>
  <script>
    async function login() {
      const token = document.getElementById('tok').value.trim();
      const r = await fetch('/api/auth/login', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({token}) });
      if (r.ok) location.replace('/');
      else document.getElementById('err').style.display = 'block';
    }
  </script>
</body>
</html>"""
    html = (
        html.replace("__LOGIN_TITLE__", tr("Sign in · AI Command Center"))
        .replace("__LOGIN_BODY__", tr("Remote access is protected. Scan the QR code from Settings on the computer, or enter the access key:"))
        .replace("__LOGIN_KEY__", tr("Access key..."))
        .replace("__LOGIN_BUTTON__", tr("Sign in"))
        .replace("__LOGIN_ERROR__", tr("Wrong access key"))
    )
    return html.replace('lang="en"', f'lang="{lang}"', 1)


async def _exit_after_response() -> None:
    await asyncio.sleep(0.5)
    os._exit(restart_exit_code())


def create_app(db_path: Optional[Path] = None, auto_updates: bool = False) -> FastAPI:
    settings = AppSettings()
    db = Database(db_path) if db_path else Database()
    setup_logging(db.db_path.parent)
    logging.getLogger("aicc").info("board started")
    manager = RunManager(db, settings)
    manager.refresh_settings_from_db()

    app = FastAPI(title="AI Command Center (Windows)", version="1.0.0")
    tunnel_mgr = TunnelManager()
    app.state.db = db
    app.state.settings = settings
    app.state.manager = manager
    app.state.tunnel = tunnel_mgr

    def get_or_create_access_token() -> str:
        stored = db.get_settings_dict().get("remote_access_token", "").strip()
        if not stored:
            stored = secrets.token_urlsafe(16)
            db.set_settings({"remote_access_token": stored})
        return stored

    get_or_create_access_token()
    login_limiter = LoginRateLimiter()

    def get_or_create_session_secret() -> str:
        stored = db.get_settings_dict().get("session_secret", "").strip()
        if not stored:
            stored = secrets.token_urlsafe(32)
            db.set_settings({"session_secret": stored})
        return stored

    def extra_hosts() -> set[str]:
        return set(get_lan_ips())

    def stamp_session(response: Response) -> None:
        response.set_cookie(
            key="aicc_session",
            value=get_or_create_session_secret(),
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="strict",
            path="/",
        )

    def stamp_access_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            key="aicc_token",
            value=token,
            max_age=30 * 24 * 3600,
            httponly=True,
            samesite="strict",
            path="/",
        )
        stamp_session(response)

    def cors_headers(origin: str) -> dict[str, str]:
        if not origin or not origin_is_allowed(origin, port=int(settings.port), extra_hosts=extra_hosts()):
            return {}
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Headers": "Content-Type, X-AICC-Token, X-AICC-Lang",
            "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
            "Vary": "Origin",
        }

    def is_request_authorized(
        req_headers: Any,
        cookies: dict[str, str],
        query_token: str = "",
        client_host: str = "",
    ) -> bool:
        if not requires_access_key(client_host, req_headers, trust_lan=_trust_lan_enabled(db)):
            return True
        expected = get_or_create_access_token()
        provided = (
            query_token.strip()
            or cookies.get("aicc_token", "").strip()
            or (req_headers.get("x-aicc-token") or "").strip()
        )
        return bool(provided) and secrets.compare_digest(provided, expected)

    @app.middleware("http")
    async def security_and_cache_middleware(request: Request, call_next: Any) -> Any:
        current_lang.set(
            resolve_lang(
                request.headers.get("accept-language", ""),
                request.headers.get("x-aicc-lang", ""),
            )
        )
        path = request.url.path
        method = request.method.upper()
        host_header = request.headers.get("host", "")
        origin = request.headers.get("origin", "")
        client_host = request.client.host if request.client else ""
        q_token = request.query_params.get("token", "").strip()
        allowed_extra = extra_hosts()
        cors = cors_headers(origin)

        def deny(status: int, detail: str) -> Response:
            body = JSONResponse({"detail": detail}, status_code=status)
            for key, value in cors.items():
                body.headers[key] = value
            return body

        if not host_is_allowed(host_header, port=int(settings.port), extra_hosts=allowed_extra):
            return deny(403, tr("This host is not allowed."))
        if not origin_is_allowed(origin, port=int(settings.port), extra_hosts=allowed_extra):
            return deny(403, tr("This origin is not allowed."))

        if method == "OPTIONS":
            return Response(status_code=204, headers=cors)

        token_ok = bool(q_token) and secrets.compare_digest(q_token, get_or_create_access_token())
        if token_ok and method == "GET" and path == "/":
            response = RedirectResponse(url="/", status_code=302)
            stamp_access_cookie(response, q_token)
            for key, value in cors.items():
                response.headers[key] = value
            return response

        if path == "/api/auth/login" and method == "POST":
            if not login_limiter.allow(client_host or host_header or "unknown"):
                return deny(429, tr("Too many login attempts. Wait a minute and try again."))

        if path not in ("/api/auth/login", "/favicon.ico"):
            if not is_request_authorized(request.headers, request.cookies, "", client_host):
                if path == "/":
                    page = HTMLResponse(_render_remote_login_html(), status_code=401)
                    if is_loopback_host(client_host):
                        stamp_session(page)
                    return page
                return deny(401, tr("An access key is required"))

        if path != "/api/auth/login" and needs_session_cookie(method, client_host, host_header):
            provided = request.cookies.get("aicc_session", "")
            expected_session = get_or_create_session_secret()
            if len(provided) != len(expected_session) or not secrets.compare_digest(provided, expected_session):
                return deny(403, tr("A session cookie is required."))

        response = await call_next(request)
        if token_ok:
            stamp_access_cookie(response, q_token)
        elif path == "/" and method == "GET" and is_loopback_host(client_host):
            stamp_session(response)
        for key, value in cors.items():
            response.headers[key] = value
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    @app.middleware("http")
    async def language_middleware(request: Request, call_next: Any) -> Any:
        token = current_lang.set(
            resolve_lang(
                request.headers.get("accept-language", ""),
                request.headers.get("x-aicc-lang", ""),
            )
        )
        try:
            return await call_next(request)
        finally:
            current_lang.reset(token)

    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> Any:
        index_file = STATIC_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return JSONResponse({"status": "UI files not yet generated"})

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Any:
        ico_file = STATIC_DIR / "icon.ico"
        if ico_file.is_file():
            return FileResponse(str(ico_file))
        raise HTTPException(status_code=404)

    @app.get("/api/bootstrap")
    async def bootstrap() -> dict[str, Any]:
        manager.refresh_settings_from_db()
        projects = db.list_projects()
        agents = db.list_agents(mask_secret=True)
        skills = db.list_skills()
        lan_ips = get_lan_ips()
        lan_urls = [f"http://{ip}:{settings.port}" for ip in lan_ips]
        install = read_install_choice(db.get_settings_dict())
        return {
            "projects": projects,
            "agents": agents,
            "skills": skills,
            "lan_urls": lan_urls,
            "local_url": f"http://127.0.0.1:{settings.port}",
            "engine_catalog": INSTALL_ENGINES,
            "settings": {
                "lm_studio_url": settings.lm_studio_url,
                "default_qwen_model": settings.default_qwen_model,
                "agy_bin": settings.agy_bin or "",
                "cursor_agent_bin": settings.cursor_agent_bin or "",
                "cursor_ide_bin": settings.cursor_ide_bin or "",
                "claude_bin": settings.claude_bin or "",
                "codex_bin": settings.codex_bin or "",
                "antigravity_ls_address": settings.antigravity_ls_address,
                "has_csrf_token": bool(settings.antigravity_csrf_token),
                "setup_complete": install["setup_complete"],
                "enabled_engines": install["enabled_engines"],
                "enabled_qwen_models": install["enabled_qwen_models"],
                "trust_lan": _trust_lan_enabled(db),
                "concurrency": manager.concurrency_settings(),
            },
        }

    @app.get("/api/i18n")
    async def i18n_pack(request: Request) -> dict[str, Any]:
        lang = resolve_lang(
            request.headers.get("accept-language", ""),
            request.headers.get("x-aicc-lang", ""),
        )
        current_lang.set(lang)
        return overlay_for_client(db.list_skills(), db.list_agents(), lang)

    def _assert_engine_allowed(engine: str) -> None:
        known = {item["id"] for item in INSTALL_ENGINES}
        if engine not in known:
            raise HTTPException(status_code=400, detail=tr("Unknown engine"))
        choice = read_install_choice(db.get_settings_dict())
        if choice["setup_complete"] and engine not in choice["enabled_engines"] and engine not in ("openai_api", "custom_cli"):
            raise HTTPException(
                status_code=400,
                detail=tr("This model is turned off. Turn it on with “Change model set”."),
            )

    @app.post("/api/setup")
    async def save_setup(body: SetupRequest) -> dict[str, Any]:
        known = [item["id"] for item in INSTALL_ENGINES]
        engines = [item for item in known if item in {e.strip() for e in body.engines}]
        if not engines:
            raise HTTPException(status_code=400, detail=tr("Pick at least one model."))
        models: list[str] = []
        if "qwen" in engines:
            seen: set[str] = set()
            for name in body.qwen_models:
                clean = name.strip()
                if clean and clean not in seen:
                    seen.add(clean)
                    models.append(clean)
        values = {
            "setup_complete": "1",
            "enabled_engines": json.dumps(engines, ensure_ascii=False),
            "enabled_qwen_models": json.dumps(models, ensure_ascii=False),
        }
        if models:
            current = db.get_settings_dict().get("default_qwen_model", "").strip()
            if current not in models:
                values["default_qwen_model"] = models[0]
        db.set_settings(values)
        manager.refresh_settings_from_db()
        choice = read_install_choice(db.get_settings_dict())
        return {
            "ok": True,
            "setup_complete": True,
            "enabled_engines": choice["enabled_engines"],
            "enabled_qwen_models": choice["enabled_qwen_models"],
            "default_qwen_model": db.get_settings_dict().get("default_qwen_model", ""),
        }

    @app.post("/api/auth/login")
    async def auth_login(body: TokenLoginRequest) -> Response:
        expected = get_or_create_access_token()
        provided = body.token.strip()
        if len(provided) != len(expected) or not secrets.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail=tr("Wrong access key"))
        resp = JSONResponse({"ok": True})
        stamp_access_cookie(resp, expected)
        return resp

    @app.get("/api/qr")
    async def render_qr(text: str) -> Response:
        if not text.strip():
            raise HTTPException(status_code=400, detail=tr("QR text is empty"))
        svg = generate_qr_svg(text.strip())
        return Response(content=svg, media_type="image/svg+xml")

    def _build_remote_access_payload() -> dict[str, Any]:
        token = get_or_create_access_token()
        lan_ips = get_lan_ips()
        lan_entries = []
        for ip in lan_ips:
            url = f"http://{ip}:{settings.port}/"
            is_vpn = ip.startswith("100.")
            lan_entries.append(
                {
                    "ip": ip,
                    "url": url,
                    "kind": tr("Tailscale / mesh VPN") if is_vpn else tr("Wi-Fi LAN"),
                    "qr_svg": generate_qr_svg(url),
                }
            )
        t_status = tunnel_mgr.get_status()
        pub_url = t_status.get("public_url") or ""
        auth_url = pub_url or ""
        return {
            "local_url": f"http://127.0.0.1:{settings.port}",
            "lan_entries": lan_entries,
            "access_token": token,
            "trust_lan": _trust_lan_enabled(db),
            "tunnel": {
                **t_status,
                "auth_url": auth_url,
                "qr_svg": generate_qr_svg(auth_url) if auth_url else "",
            },
        }

    @app.get("/api/remote-access")
    async def get_remote_access() -> dict[str, Any]:
        return _build_remote_access_payload()

    @app.post("/api/remote-access/rotate-token")
    async def rotate_remote_token() -> dict[str, Any]:
        new_tok = secrets.token_urlsafe(16)
        db.set_settings({"remote_access_token": new_tok})
        return _build_remote_access_payload()

    @app.post("/api/tunnel/start")
    async def start_internet_tunnel(body: TunnelStartRequest) -> dict[str, Any]:
        try:
            await tunnel_mgr.start(settings.port, body.provider)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_remote_access_payload()

    @app.post("/api/tunnel/stop")
    async def stop_internet_tunnel() -> dict[str, Any]:
        await asyncio.to_thread(tunnel_mgr.stop_sync)
        return _build_remote_access_payload()

    @app.get("/api/diagnostics")
    async def diagnostics() -> dict[str, Any]:
        return await manager.get_diagnostics()

    @app.put("/api/settings")
    async def update_settings(payload: dict[str, str]) -> dict[str, Any]:
        allowed_keys = {
            "lm_studio_url",
            "lm_studio_api_key",
            "default_qwen_model",
            "agy_bin",
            "cursor_agent_bin",
            "cursor_ide_bin",
            "claude_bin",
            "codex_bin",
            "antigravity_ls_address",
            "antigravity_csrf_token",
            "trust_lan",
            "concurrency_local",
            "concurrency_openai_api",
            "concurrency_cursor",
            "concurrency_claude",
            "concurrency_codex",
            "concurrency_antigravity",
            "concurrency_custom_cli",
            "backup_keep",
        }
        clean = {}
        for key, value in payload.items():
            if key not in allowed_keys:
                continue
            text = str(value)
            if key.startswith("concurrency_"):
                number = int(text) if text.strip().isdigit() else 1
                text = str(max(1, min(8, number)))
            elif key == "backup_keep":
                number = int(text) if text.strip().isdigit() else 7
                text = str(max(1, min(30, number)))
            clean[key] = text
        db.set_settings(clean)
        manager.refresh_settings_from_db()
        diag = await manager.get_diagnostics()
        return {"ok": True, "diagnostics": diag}

    @app.get("/api/fs/dirs")
    async def list_fs_dirs(path: str = "", show_hidden: bool = False) -> dict[str, Any]:
        import os

        drives: list[str] = []
        if hasattr(os, "listdrives"):
            drives = [d if d.endswith("\\") else d + "\\" for d in os.listdrives()]
        else:
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                dp = f"{letter}:\\"
                if Path(dp).exists():
                    drives.append(dp)

        raw = path.strip()
        if not raw:
            default_start = STATIC_DIR.parent.parent
            target = default_start if default_start.is_dir() else STATIC_DIR.parent
        else:
            cand = Path(raw)
            if cand.is_file():
                cand = cand.parent
            target = cand if cand.is_dir() else STATIC_DIR.parent

        target_resolved = target.resolve()
        parent_str = str(target_resolved.parent) if target_resolved.parent != target_resolved else ""

        subdirs: list[dict[str, str]] = []
        hidden_omitted = 0
        try:
            for entry in sorted(target_resolved.iterdir(), key=lambda p: p.name.lower()):
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                if is_hidden_service_dir(entry.name):
                    hidden_omitted += 1
                    if not show_hidden:
                        continue
                subdirs.append({"name": entry.name, "path": str(entry), "hidden": is_hidden_service_dir(entry.name)})
        except OSError as exc:
            raise HTTPException(status_code=400, detail=tr("Cannot access folder {path}: {error}", path=target_resolved, error=exc)) from exc

        return {
            "current": str(target_resolved),
            "parent": parent_str,
            "drives": drives,
            "dirs": subdirs[:400],
            "hidden_omitted": hidden_omitted,
        }

    @app.post("/api/fs/mkdir")
    async def make_fs_dir(body: MkdirRequest) -> dict[str, Any]:
        parent = Path(body.parent.strip())
        if not parent.is_dir():
            raise HTTPException(status_code=400, detail=tr("Folder not found: {path}", path=body.parent))
        try:
            target = resolve_new_folder(parent, body.name)
            target.mkdir(parents=False, exist_ok=False)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=400, detail=tr("Could not create the folder: {error}", error=exc)) from exc
        return {"path": str(target), "name": target.name, "parent": str(parent.resolve())}

    @app.post("/api/fs/pick-folder")
    async def pick_folder(request: Request) -> dict[str, Any]:
        client_host = request.client.host if request.client else ""
        if not client_may_open_folder_dialog(client_host):
            raise HTTPException(
                status_code=403,
                detail=tr("Folder dialog is only available on this computer. Type the path instead."),
            )
        initial = request.query_params.get("initial", "")
        try:
            chosen = await asyncio.to_thread(pick_folder_native, initial)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not chosen:
            return {"cancelled": True, "path": ""}
        return {"cancelled": False, "path": chosen}

    # --- Projects ---
    @app.get("/api/projects")
    async def list_projects() -> list[dict[str, Any]]:
        return db.list_projects()

    @app.post("/api/projects")
    async def create_project(body: ProjectCreate) -> dict[str, Any]:
        p = Path(body.path.strip())
        if not p.exists():
            raise HTTPException(status_code=400, detail=tr("Folder does not exist: {path}", path=body.path))
        proj = db.create_project(
            body.name,
            str(p.resolve()),
            body.description,
            body.color,
            body.extra_dirs,
            body.publish_guides,
            body.use_worktrees,
        )
        if proj.get("publish_guides"):
            publish_project_guides(proj["path"], db.db_path.parent)
        await manager.broadcast("project_created", {"project": proj})
        return proj

    @app.patch("/api/projects/{project_id}")
    async def update_project(project_id: str, body: ProjectUpdate) -> dict[str, Any]:
        fields = body.model_dump(exclude_none=True)
        if "path" in fields:
            p = Path(fields["path"].strip())
            if not p.exists():
                raise HTTPException(status_code=400, detail=tr("Folder does not exist: {path}", path=fields["path"]))
            fields["path"] = str(p.resolve())
        updated = db.update_project(project_id, fields)
        if updated and updated.get("publish_guides") and ("path" in fields or fields.get("publish_guides")):
            publish_project_guides(updated["path"], db.db_path.parent)
        if not updated:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        return updated

    @app.get("/api/projects/{project_id}/folder-suggestions")
    async def project_folder_suggestions(project_id: str) -> dict[str, Any]:
        proj = db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        return {
            "path": proj["path"],
            "folder_missing": proj.get("folder_missing", False),
            "suggestions": suggest_replacement_folders(proj["path"]),
        }

    @app.post("/api/projects/{project_id}/relocate")
    async def relocate_project(project_id: str, body: RelocateRequest) -> dict[str, Any]:
        try:
            plan = db.relocate_project(project_id, body.path, body.apply)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if plan is None:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        if body.apply and plan.get("project") and plan["project"].get("publish_guides"):
            publish_project_guides(plan["project"]["path"], db.db_path.parent)
            await manager.broadcast("project_updated", {"project": plan["project"]})
        return plan

    @app.delete("/api/projects/{project_id}")
    async def delete_project(project_id: str) -> dict[str, Any]:
        ok = db.delete_project(project_id)
        if not ok:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        return {"ok": True}

    @app.get("/api/projects/{project_id}/git")
    async def project_git(project_id: str) -> dict[str, Any]:
        proj = db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        return await asyncio.to_thread(get_git_overview, proj["path"])

    @app.post("/api/projects/{project_id}/open")
    async def project_open_external(project_id: str, body: ExternalOpenRequest) -> dict[str, Any]:
        proj = db.get_project(project_id)
        if not proj:
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        manager.refresh_settings_from_db()
        res = await asyncio.to_thread(
            launch_external_action,
            body.action,
            proj["path"],
            settings.cursor_ide_bin or settings.cursor_agent_bin,
            settings.agy_bin,
            body.prompt,
        )
        if not res.get("ok"):
            if res.get("folder_missing"):
                raise HTTPException(
                    status_code=409,
                    detail={"code": "folder_missing", "message": res.get("error", ""), "path": proj["path"]},
                )
            raise HTTPException(status_code=400, detail=res.get("error", tr("Could not start")))
        return res

    # --- Skills ---
    @app.get("/api/skills")
    async def list_skills() -> list[dict[str, Any]]:
        return db.list_skills()

    @app.post("/api/skills")
    async def create_skill(body: SkillCreate) -> dict[str, Any]:
        if not body.name.strip() or not body.instructions.strip():
            raise HTTPException(status_code=400, detail=tr("Enter a skill name and instructions"))
        return db.create_skill(body.model_dump())

    @app.post("/api/skills/import")
    async def import_skill(body: SkillImportRequest) -> dict[str, Any]:
        target_url = body.url.strip()
        if not target_url and body.file_path.strip().lower().startswith(("http://", "https://")):
            target_url = body.file_path.strip()

        if target_url:
            try:
                parsed_list = await fetch_skills_from_url(target_url)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=tr("Could not download from GitHub/URL: {error}", error=exc)) from exc
            created = [db.create_skill(item) for item in parsed_list]
            return {**created[0], "imported": created, "count": len(created)}

        raw_md = body.markdown.strip()
        fallback = body.fallback_name.strip() or "Imported skill"
        if not raw_md and body.file_path.strip():
            fp = Path(body.file_path.strip())
            if fp.is_dir():
                skill_files = list(fp.rglob("SKILL.md")) or list(fp.glob("*.md"))
                if not skill_files:
                    raise HTTPException(status_code=400, detail=tr("No SKILL.md files in folder: {path}", path=fp))
                created_local = []
                for sf in skill_files[:30]:
                    fb = sf.parent.name if sf.name.upper() == "SKILL.MD" else sf.stem
                    txt = sf.read_text(encoding="utf-8", errors="replace")
                    if txt.strip():
                        created_local.append(db.create_skill(parse_skill_markdown(txt, fallback_name=fb)))
                if not created_local:
                    raise HTTPException(status_code=400, detail=tr("The skill files are empty"))
                return {**created_local[0], "imported": created_local, "count": len(created_local)}
            if not fp.is_file():
                raise HTTPException(status_code=400, detail=tr("Skill file not found: {path}", path=fp))
            fallback = fp.parent.name if fp.name.upper() == "SKILL.MD" else fp.stem
            raw_md = fp.read_text(encoding="utf-8", errors="replace")

        if not raw_md:
            raise HTTPException(status_code=400, detail=tr("Pass a GitHub link, Markdown, or a path to SKILL.md"))
        parsed = parse_skill_markdown(raw_md, fallback_name=fallback)
        single = db.create_skill(parsed)
        return {**single, "imported": [single], "count": 1}

    @app.patch("/api/skills/{skill_id}")
    async def update_skill(skill_id: str, body: SkillUpdate) -> dict[str, Any]:
        updated = db.update_skill(skill_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail=tr("Skill not found"))
        return updated

    @app.delete("/api/skills/{skill_id}")
    async def delete_skill(skill_id: str) -> dict[str, Any]:
        if not db.delete_skill(skill_id):
            raise HTTPException(status_code=404, detail=tr("Skill not found"))
        return {"ok": True}

    # --- Agents ---
    @app.get("/api/agents")
    async def list_agents() -> list[dict[str, Any]]:
        return db.list_agents(mask_secret=True)

    @app.post("/api/agents/probe-openai")
    async def probe_openai_endpoint(body: OpenAIProbeRequest) -> dict[str, Any]:
        url = body.api_base_url.strip() or settings.lm_studio_url
        key = body.api_key.strip()
        if (not key or key == "***KEEP***") and body.agent_id.strip():
            existing = db.get_agent(body.agent_id.strip(), mask_secret=False)
            if existing:
                key = (existing.get("api_key") or "").strip()
        if not key or key == "***KEEP***":
            key = settings.lm_studio_api_key
        return await fetch_lm_studio_models(url, key, allow_fallbacks=False)

    @app.post("/api/agents")
    async def create_agent(body: AgentCreate) -> dict[str, Any]:
        _assert_engine_allowed(body.engine)
        return db.create_agent(body.model_dump())

    @app.patch("/api/agents/{agent_id}")
    async def update_agent(agent_id: str, body: AgentUpdate) -> dict[str, Any]:
        if body.engine is not None:
            _assert_engine_allowed(body.engine)
        updated = db.update_agent(agent_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail=tr("Agent not found"))
        return updated

    @app.delete("/api/agents/{agent_id}")
    async def delete_agent(agent_id: str) -> dict[str, Any]:
        if not db.delete_agent(agent_id):
            raise HTTPException(status_code=404, detail=tr("Agent not found"))
        return {"ok": True}

    # --- Runs ---
    @app.get("/api/runs")
    async def list_runs(project_id: str = "", since: str = "", until: str = "") -> dict[str, Any]:
        return {"runs": db.list_runs(project_id=project_id, since=since, until=until)}

    @app.get("/api/runs/stats")
    async def runs_stats(project_id: str = "", since: str = "", until: str = "") -> dict[str, Any]:
        return db.run_stats(project_id=project_id, since=since, until=until)

    @app.get("/api/inbox")
    async def inbox() -> dict[str, Any]:
        items = db.inbox_items()
        return {"count": len(items), "items": items}

    # --- Tasks ---
    @app.get("/api/tasks")
    async def list_tasks(project_id: Optional[str] = None) -> list[dict[str, Any]]:
        return db.list_tasks(project_id)

    @app.post("/api/tasks")
    async def create_task(body: TaskCreate) -> dict[str, Any]:
        if not db.get_project(body.project_id):
            raise HTTPException(status_code=404, detail=tr("Project not found"))
        task = db.create_task(body.model_dump())
        await manager.broadcast("task_created", {"task": task})

        if body.auto_run and task.get("agent_id"):
            prompt = body.initial_prompt.strip() or body.description.strip() or body.title.strip()
            try:
                await manager.start_run(task["id"], prompt)
            except FolderMissing as exc:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "folder_missing", "message": str(exc), "path": exc.path},
                ) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            task = db.get_task(task["id"]) or task
        elif body.initial_prompt.strip():
            db.add_message(task["id"], "user", body.initial_prompt.strip(), sender_name=tr("You"))
            task = db.get_task(task["id"]) or task

        return task

    @app.get("/api/tasks/{task_id}/detail")
    async def get_task_detail(task_id: str) -> dict[str, Any]:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail=tr("Task not found."))
        return {
            "task": task,
            "messages": db.list_messages(task_id),
            "approvals": db.list_approvals(task_id),
            "is_running": manager.is_task_running(task_id),
            "is_paused": manager.is_task_paused(task_id) or task.get("status") == "paused",
            "pause_mode": manager.pause_mode(task_id),
        }

    @app.patch("/api/tasks/{task_id}")
    async def update_task(task_id: str, body: TaskUpdate) -> dict[str, Any]:
        existing = db.get_task(task_id)
        if existing and existing.get("status") == "paused" and body.status not in (None, "paused"):
            raise HTTPException(
                status_code=409,
                detail=tr("Resume or stop the paused run before moving the card."),
            )
        if existing and existing.get("status") == "queued" and body.status not in (None, "queued"):
            raise HTTPException(
                status_code=409,
                detail=tr("Cancel the queued run before moving the card."),
            )
        updated = db.update_task(task_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail=tr("Task not found."))
        await manager.broadcast("task_updated", {"task": updated})
        return updated

    @app.delete("/api/tasks/{task_id}")
    async def delete_task(task_id: str) -> dict[str, Any]:
        await manager.stop_run(task_id)
        if not db.delete_task(task_id):
            raise HTTPException(status_code=404, detail=tr("Task not found."))
        await manager.broadcast("task_deleted", {"task_id": task_id})
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/run")
    async def run_task(task_id: str, body: RunRequest) -> dict[str, Any]:
        if not body.prompt.strip():
            raise HTTPException(status_code=400, detail=tr("Enter a message or an instruction for the agent"))
        try:
            return await manager.start_run(task_id, body.prompt.strip(), body.agent_id)
        except FolderMissing as exc:
            raise HTTPException(
                status_code=409,
                detail={"code": "folder_missing", "message": str(exc), "path": exc.path},
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _worktree_task(task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail=tr("Task not found."))
        if manager.is_task_running(task_id):
            raise HTTPException(status_code=409, detail=tr("Wait for the current run to finish, or stop it first"))
        if not task.get("worktree_branch"):
            raise HTTPException(status_code=404, detail=tr("This card has no worktree."))
        project = db.get_project(task["project_id"])
        if not project:
            raise HTTPException(status_code=404, detail=tr("The task's project was not found."))
        return task, project

    @app.get("/api/tasks/{task_id}/worktree")
    async def task_worktree(task_id: str) -> dict[str, Any]:
        task, project = _worktree_task(task_id)
        return {
            "path": task.get("worktree_path") or "",
            "branch": task.get("worktree_branch") or "",
            "base": task.get("worktree_base") or "",
            "diff": worktree_diff_text(Path(project["path"]), task.get("worktree_branch") or ""),
        }

    @app.post("/api/tasks/{task_id}/worktree/merge")
    async def merge_task_worktree(task_id: str) -> dict[str, Any]:
        task, project = _worktree_task(task_id)
        result = merge_into_working_branch(Path(project["path"]), task["worktree_branch"])
        if result.get("ok") != "1":
            raise HTTPException(status_code=409, detail=result.get("message") or tr("The merge has conflicts, so nothing was changed on the working branch."))
        removed = remove_task_worktree(Path(project["path"]), task.get("worktree_path") or "", task["worktree_branch"])
        updated = db.update_task(task_id, {"worktree_path": "", "worktree_branch": "", "worktree_base": ""})
        note = db.add_message(
            task_id,
            "system",
            result["message"] if removed.get("ok") == "1" else result["message"] + " " + removed.get("message", ""),
            sender_name=tr("System"),
        )
        await manager.broadcast("message_added", {"task_id": task_id, "message": note})
        await manager.broadcast("task_updated", {"task": updated})
        return {"ok": True, "task": updated, "remove": removed}

    @app.post("/api/tasks/{task_id}/worktree/reject")
    async def reject_task_worktree(task_id: str) -> dict[str, Any]:
        task, project = _worktree_task(task_id)
        removed = remove_task_worktree(Path(project["path"]), task.get("worktree_path") or "", task["worktree_branch"])
        if removed.get("ok") != "1":
            raise HTTPException(status_code=409, detail=removed.get("message") or tr("Could not remove the worktree. A file may be locked."))
        updated = db.update_task(task_id, {"worktree_path": "", "worktree_branch": "", "worktree_base": ""})
        note = db.add_message(task_id, "system", tr("Worktree discarded."), sender_name=tr("System"))
        await manager.broadcast("message_added", {"task_id": task_id, "message": note})
        await manager.broadcast("task_updated", {"task": updated})
        return {"ok": True, "task": updated}

    @app.post("/api/tasks/{task_id}/stop")
    async def stop_task(task_id: str) -> dict[str, Any]:
        stopped = await manager.stop_run(task_id)
        return {"ok": True, "stopped": stopped}

    @app.post("/api/tasks/{task_id}/pause")
    async def pause_task(task_id: str) -> dict[str, Any]:
        try:
            return await manager.pause_run(task_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/tasks/{task_id}/resume")
    async def resume_task(task_id: str) -> dict[str, Any]:
        try:
            return await manager.resume_run(task_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/tasks/{task_id}/handoff")
    async def handoff_task(task_id: str, body: HandoffRequest) -> dict[str, Any]:
        task = db.get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail=tr("Task not found."))
        target_agent = db.get_agent(body.target_agent_id)
        if not target_agent:
            raise HTTPException(status_code=404, detail=tr("Target agent not found"))
        if manager.is_task_running(task_id) or task.get("status") == "queued":
            raise HTTPException(status_code=400, detail=tr("Wait for the current run to finish, or stop it first"))

        new_perm = body.permission_mode or target_agent.get("permission_mode") or "ask_approval"
        updated = db.update_task(
            task_id,
            {
                "agent_id": target_agent["id"],
                "handoff_brief": body.brief.strip(),
                "permission_mode": new_perm,
                "external_session_id": "",
            },
        )
        handoff_msg = db.add_message(
            task_id=task_id,
            sender_type="system",
            sender_name=tr("Handoff"),
            engine=target_agent["engine"],
            content=tr("Brief handed to **{name}** ({engine}).", name=target_agent["name"], engine=target_agent["engine"].upper()),
        )
        await manager.broadcast("message_added", {"task_id": task_id, "message": handoff_msg})
        await manager.broadcast("task_updated", {"task": updated})

        if body.auto_start:
            try:
                return await manager.start_run(task_id, body.instruction.strip(), target_agent["id"])
            except FolderMissing as exc:
                raise HTTPException(
                    status_code=409,
                    detail={"code": "folder_missing", "message": str(exc), "path": exc.path},
                ) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "task": updated}

    @app.post("/api/approvals/{approval_id}/resolve")
    async def resolve_approval(approval_id: str, body: ApprovalDecision) -> dict[str, Any]:
        resolved = await manager.resolve_approval(approval_id, body.approved, body.note)
        if not resolved:
            raise HTTPException(status_code=404, detail=tr("Approval request not found"))
        return resolved

    def _update_root() -> Path:
        return install_root_of(app)

    @app.get("/api/updates")
    async def updates_status() -> dict[str, Any]:
        return public_status(db, _update_root())

    @app.put("/api/updates/settings")
    async def save_update_settings(body: UpdatePrefs) -> dict[str, Any]:
        values: dict[str, str] = {}
        if body.auto_check is not None:
            values["update_auto_check"] = "1" if body.auto_check else "0"
        if body.auto_install is not None:
            values["update_auto_install"] = "1" if body.auto_install else "0"
        if body.interval_hours is not None:
            values["update_interval_hours"] = str(max(1, min(168, int(body.interval_hours))))
        if body.branch is not None and body.branch.strip():
            values["update_branch"] = body.branch.strip()
        if body.github_token is not None and body.github_token != "***":
            values["github_token"] = body.github_token.strip()
        if values:
            db.set_settings(values)
        return public_status(db, _update_root())

    @app.post("/api/updates/check")
    async def updates_check() -> dict[str, Any]:
        status = await asyncio.to_thread(check_for_updates, db, _update_root())
        await manager.broadcast("update_status", status)
        return status

    @app.post("/api/updates/install")
    async def updates_install(body: UpdateInstall) -> dict[str, Any]:
        try:
            status = await asyncio.to_thread(
                install_update,
                db,
                _update_root(),
                busy=manager.has_active_runs(),
                host=settings.host,
                port=int(settings.port),
                restart=body.restart,
            )
        except UpdateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await manager.broadcast("update_status", status)
        if status.get("restarting"):
            asyncio.create_task(_exit_after_response())
        return status

    @app.post("/api/updates/rollback")
    async def updates_rollback(body: UpdateInstall) -> dict[str, Any]:
        try:
            status = await asyncio.to_thread(
                rollback_update,
                db,
                _update_root(),
                busy=manager.has_active_runs(),
                host=settings.host,
                port=int(settings.port),
                restart=body.restart,
            )
        except UpdateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if status.get("restarting"):
            asyncio.create_task(_exit_after_response())
        return status

    @app.post("/api/updates/dismiss")
    async def updates_dismiss() -> dict[str, Any]:
        db.set_settings({"update_notice": ""})
        return public_status(db, _update_root())

    def _data_dir() -> Path:
        return db.db_path.parent

    @app.get("/api/backups")
    async def backups_list() -> dict[str, Any]:
        return {"backups": list_backups(_data_dir()), "keep": int(db.get_settings_dict().get("backup_keep") or 7)}

    @app.post("/api/backups")
    async def backups_create() -> dict[str, Any]:
        path = await asyncio.to_thread(create_backup, db.db_path, _data_dir())
        keep = int(db.get_settings_dict().get("backup_keep") or 7)
        await asyncio.to_thread(prune_backups, _data_dir(), keep)
        db.set_settings({"backup_last": utc_now()})
        return {"ok": True, "name": path.name, "backups": list_backups(_data_dir())}

    @app.post("/api/backups/restore")
    async def backups_restore(body: dict[str, Any]) -> dict[str, Any]:
        if body.get("confirm") is not True:
            raise HTTPException(status_code=400, detail=tr("Confirm the restore first."))
        if manager.has_active_runs():
            raise HTTPException(status_code=409, detail=tr("Stop running agents before restore."))
        name = str(body.get("name") or "")
        try:
            pre = await asyncio.to_thread(restore_backup, db.db_path, _data_dir(), name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "pre_restore": pre.name}

    @app.get("/api/diagnostics/download")
    async def download_diagnostics() -> Response:
        settings_dump = db.get_settings_dict()
        runs = db.list_runs(limit=50)
        payload = build_diagnostics_zip(db.db_path, _data_dir(), settings_dump, runs)
        return Response(
            content=payload,
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=aicc-diagnostics.zip"},
        )

    @app.on_event("startup")
    async def _resume_queued_runs() -> None:
        await manager.pump_queue()
        try:
            created = await asyncio.to_thread(
                maybe_daily_backup,
                db.db_path,
                _data_dir(),
                db.get_settings_dict(),
            )
            if created is not None:
                db.set_settings({"backup_last": utc_now()})
        except Exception:
            logging.getLogger("aicc").exception("daily backup failed")

    if auto_updates:

        @app.on_event("startup")
        async def _start_update_checks() -> None:
            app.state.update_task = asyncio.create_task(update_supervisor(app))

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        client_host = ws.client.host if ws.client else ""
        if not host_is_allowed(ws.headers.get("host", ""), port=int(settings.port), extra_hosts=extra_hosts()):
            await ws.close(code=1008)
            return
        if not is_request_authorized(ws.headers, ws.cookies, "", client_host):
            await ws.close(code=1008)
            return
        await manager.connect_ws(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            manager.disconnect_ws(ws)
        except Exception:
            manager.disconnect_ws(ws)

    return app
