from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..run_queue import (
    SlotHolder,
    admits,
    concurrency_limits,
    engine_slot,
    is_write_capable,
    project_key,
)

from fastapi import WebSocket

from ..config import (
    AppSettings,
    detect_agy_binary,
    detect_claude_binary,
    detect_codex_binary,
    detect_cursor_agent_binary,
    detect_cursor_ide_binary,
    read_install_choice,
)
from ..database import Database, utc_now
from ..git_tools import kill_process_tree_windows
from ..i18n import localize_agent, reply_directive, tr
from ..library import build_prompt_index
from ..process_control import PauseGate, resume_process_tree, suspend_process_tree
from ..project_guides import publish_project_guides, render_managed_block
from .cli_runners import run_cli_engine
from .qwen_runner import fetch_lm_studio_models, run_qwen_agent


@dataclass
class ActiveRun:
    run_id: str
    task_id: str
    engine: str
    asyncio_task: Optional[asyncio.Task[Any]] = None
    pids: list[int] = field(default_factory=list)
    gate: PauseGate = field(default_factory=PauseGate)
    paused: bool = False
    pause_mode: str = ""
    suspended_pids: list[int] = field(default_factory=list)
    project_key: str = ""
    engine_slot: str = ""
    write_capable: bool = True
    isolated: bool = False
    worktree_path: str = ""
    worktree_branch: str = ""
    worktree_base: str = ""


class RunManager:
    def __init__(self, db: Database, settings: AppSettings) -> None:
        self.db = db
        self.settings = settings
        self._connections: set[WebSocket] = set()
        self._active_runs: dict[str, ActiveRun] = {}
        self._approval_Waiters: dict[str, asyncio.Future[tuple[bool, str]]] = {}
        self._model_probe_cache: Optional[tuple[str, float, dict[str, Any]]] = None
        self._schedule_lock = asyncio.Lock()
        self.recover_stuck_tasks()

    def refresh_settings_from_db(self) -> None:
        stored = self.db.get_settings_dict()
        if "lm_studio_url" in stored and stored["lm_studio_url"].strip():
            self.settings.lm_studio_url = stored["lm_studio_url"].strip()
        if "lm_studio_api_key" in stored:
            self.settings.lm_studio_api_key = stored["lm_studio_api_key"].strip()
        if "default_qwen_model" in stored:
            self.settings.default_qwen_model = stored["default_qwen_model"].strip()
        if "agy_bin" in stored:
            self.settings.agy_bin = stored["agy_bin"].strip() or detect_agy_binary()
        if "cursor_agent_bin" in stored:
            self.settings.cursor_agent_bin = stored["cursor_agent_bin"].strip() or detect_cursor_agent_binary()
        if "cursor_ide_bin" in stored:
            self.settings.cursor_ide_bin = stored["cursor_ide_bin"].strip() or detect_cursor_ide_binary()
        if "claude_bin" in stored:
            self.settings.claude_bin = stored["claude_bin"].strip() or detect_claude_binary()
        if "codex_bin" in stored:
            self.settings.codex_bin = stored["codex_bin"].strip() or detect_codex_binary()
        if "antigravity_ls_address" in stored:
            self.settings.antigravity_ls_address = stored["antigravity_ls_address"].strip()
        if "antigravity_csrf_token" in stored:
            self.settings.antigravity_csrf_token = stored["antigravity_csrf_token"].strip()

    async def connect_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect_ws(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self._connections:
            return
        packet = {"type": event_type, "data": payload}
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(packet)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)

    def is_task_running(self, task_id: str) -> bool:
        return task_id in self._active_runs

    def has_active_runs(self) -> bool:
        return bool(self._active_runs)

    async def get_diagnostics(self) -> dict[str, Any]:
        self.refresh_settings_from_db()
        lm_status = await self._model_probe()
        return {
            "antigravity": {
                "available": bool(self.settings.agy_bin or self.settings.antigravity_ls_address),
                "agy_bin": self.settings.agy_bin or "",
                "ls_connected": bool(self.settings.antigravity_ls_address and self.settings.antigravity_csrf_token),
            },
            "cursor": {
                "available": bool(self.settings.cursor_agent_bin),
                "cursor_agent_bin": self.settings.cursor_agent_bin or "",
                "cursor_ide_bin": self.settings.cursor_ide_bin or "",
            },
            "claude": {
                "available": bool(self.settings.claude_bin),
                "bin": self.settings.claude_bin or "",
            },
            "codex": {
                "available": bool(self.settings.codex_bin),
                "bin": self.settings.codex_bin or "",
            },
            "openai_api": {
                "available": True,
                "url": self.settings.lm_studio_url,
            },
            "custom_cli": {
                "available": True,
            },
            "qwen": {
                "available": bool(lm_status.get("online")),
                "url": lm_status.get("url") or self.settings.lm_studio_url,
                "models": lm_status.get("models", []),
                "recommended": self.settings.default_qwen_model or lm_status.get("recommended", ""),
                "error": lm_status.get("error", ""),
                "error_kind": lm_status.get("error_kind") or "",
            },
        }

    async def _model_probe(self) -> dict[str, Any]:
        """Short, shared status probe. Repeated panel refreshes reuse it for a few seconds."""
        key = f"{self.settings.lm_studio_url}\n{self.settings.lm_studio_api_key}"
        now = time.monotonic()
        cached = self._model_probe_cache
        if cached is not None and cached[0] == key and now - cached[1] < 5:
            return cached[2]
        status = await fetch_lm_studio_models(
            self.settings.lm_studio_url,
            self.settings.lm_studio_api_key,
            status_probe=True,
        )
        self._model_probe_cache = (key, time.monotonic(), status)
        return status

    def _resolve_task_work_dirs(self, project: dict[str, Any], task: dict[str, Any], agent: dict[str, Any]) -> list[str]:
        proj_root = Path(project["path"]).resolve()
        raw_dirs: list[str] = task.get("work_dirs") or agent.get("work_dirs") or []
        if not raw_dirs:
            base = [str(proj_root)]
            for extra in project.get("extra_dirs") or []:
                p = Path(extra)
                resolved = p.resolve() if p.is_absolute() else (proj_root / p).resolve()
                if resolved.is_dir() and str(resolved) not in base:
                    base.append(str(resolved))
            return base

        resolved_list: list[str] = []
        for d in raw_dirs:
            p = Path(d.strip())
            cand = p.resolve() if p.is_absolute() else (proj_root / p).resolve()
            if not cand.is_dir():
                raise ValueError(tr("Working folder was not found: {path}", path=d))
            if str(cand) not in resolved_list:
                resolved_list.append(str(cand))
        return resolved_list or [str(proj_root)]

    def _build_skills_block(self, task: dict[str, Any], agent: dict[str, Any]) -> str:
        combined_ids = list(dict.fromkeys((agent.get("skill_ids") or []) + (task.get("skill_ids") or [])))
        return build_prompt_index(self.db.db_path.parent, combined_ids)

    def recover_stuck_tasks(self) -> None:
        """A restarted board has no live approval waiters. Leave those cards runnable."""
        for task in self.db.list_tasks():
            if task.get("status") in ("waiting_approval", "in_progress", "paused") and task["id"] not in self._active_runs:
                reason = (
                    tr("The board restarted, so the paused run was stopped. You can run the task again.")
                    if task.get("status") == "paused"
                    else tr("The previous run is no longer active. You can run the task again.")
                )
                self._release_stuck_task(task["id"], reason)

    def _release_stuck_task(self, task_id: str, reason: str) -> None:
        for appr in self.db.list_approvals(task_id):
            if appr["status"] == "pending":
                self.db.resolve_approval(appr["id"], "rejected", reason)
                waiter = self._approval_Waiters.pop(appr["id"], None)
                if waiter and not waiter.done():
                    waiter.set_result((False, reason))
        self.db.update_task(
            task_id,
            {"status": "todo", "active_run_id": "", "blocked_reason": reason},
        )

    def _build_cli_prompt(
        self,
        task: dict[str, Any],
        agent: dict[str, Any],
        user_prompt: str,
        work_dirs: list[str],
        skills_block: str,
        guide_block: str = "",
    ) -> str:
        agent = localize_agent(agent)
        parts: list[str] = [reply_directive()]
        if guide_block:
            parts.append(guide_block)
        if agent.get("system_prompt"):
            parts.append(tr("Role and instructions:") + "\n" + agent["system_prompt"])
        if skills_block:
            parts.append(skills_block)
        dirs_str = "\n".join(f"- {d}" for d in work_dirs)
        parts.append(tr("Working folders for this task:") + "\n" + dirs_str)
        parts.append(tr("Task:") + " " + task["title"])
        if task.get("description"):
            parts.append(tr("Task description:") + "\n" + task["description"])
        if task.get("handoff_brief"):
            parts.append(tr("Handoff brief:") + "\n" + task["handoff_brief"])

        recent = self.db.list_messages(task["id"])[-6:]
        if len(recent) > 1:
            hist = "\n".join(
                f"[{m['sender_name'] or m['sender_type']}]: {m['content'][:800]}"
                for m in recent[:-1]
                if m["sender_type"] in ("user", "agent")
            )
            if hist:
                parts.append(tr("Earlier messages on this card:") + "\n" + hist)

        parts.append(tr("Current request:") + "\n" + user_prompt)
        return "\n\n---\n\n".join(parts)

    def _build_qwen_messages(self, task: dict[str, Any], user_prompt: str) -> list[dict[str, str]]:
        msgs: list[dict[str, str]] = []
        context_header = tr("Task card:") + " " + task["title"]
        if task.get("description"):
            context_header += "\n" + tr("Description:") + "\n" + task["description"]
        if task.get("handoff_brief"):
            context_header += "\n\n" + tr("Brief from the architect:") + "\n" + task["handoff_brief"]

        history = self.db.list_messages(task["id"])[-10:]
        injected_header = False
        for m in history:
            if m["sender_type"] == "user":
                content = f"{context_header}\n\n{m['content']}" if not injected_header else m["content"]
                injected_header = True
                if msgs and msgs[-1]["role"] == "user":
                    msgs[-1]["content"] += f"\n\n{m['content']}"
                else:
                    msgs.append({"role": "user", "content": content})
            elif m["sender_type"] == "agent":
                # Skip placeholder/empty messages from aborted runs
                if "*(step-limit)" in m["content"]:
                    continue
                if msgs and msgs[-1]["role"] == "assistant":
                    msgs[-1]["content"] += f"\n\n{m['content'][:6000]}"
                else:
                    msgs.append({"role": "assistant", "content": m["content"][:6000]})

        if not msgs:
            msgs.append({"role": "user", "content": f"{context_header}\n\n{user_prompt}"})
        return msgs

    def _remember_run(
        self,
        run_id: str,
        task: dict[str, Any],
        project: dict[str, Any],
        agent: dict[str, Any],
        status: str,
        *,
        started: bool = False,
    ) -> None:
        fields: dict[str, Any] = {
            "task_id": task["id"],
            "project_id": project["id"],
            "project_name": project.get("name") or "",
            "role": agent.get("role") or "",
            "engine": agent.get("engine") or "",
            "model": agent.get("model") or "",
            "status": status,
        }
        if started:
            fields["started_at"] = utc_now()
        self.db.ensure_run(run_id, fields)

    def _holders(self) -> list[SlotHolder]:
        return [
            SlotHolder(run.project_key, run.engine_slot, run.write_capable, run.isolated)
            for run in self._active_runs.values()
            if run.project_key
        ]

    def _limits(self) -> dict[str, int]:
        return concurrency_limits(self.db.get_settings_dict())

    def concurrency_settings(self) -> dict[str, int]:
        return self._limits()

    def _first_startable_queue_row(self) -> Optional[dict[str, Any]]:
        holders = self._holders()
        limits = self._limits()
        blocked: set[str] = set()
        for row in self.db.list_queue():
            project = self.db.get_project(row["project_id"])
            key = project_key(project["path"]) if project and project.get("path") else row["project_key"]
            if key in blocked:
                continue
            slot = engine_slot(
                row.get("engine") or "",
                row.get("api_base_url") or "",
                self.settings.lm_studio_url,
            )
            write = is_write_capable(row.get("permission_mode") or "ask_approval")
            from ..worktrees import can_isolate

            isolated = can_isolate(project["path"], bool(project.get("use_worktrees")), write) if project else False
            if admits(holders, key, slot, write, limits, isolated=isolated):
                return row
            blocked.add(key)
        return None

    async def pump_queue(self) -> None:
        """Start every queued run that can take a free project lock and engine slot."""
        while True:
            async with self._schedule_lock:
                row = self._first_startable_queue_row()
                if row is None:
                    return
                self.db.delete_queue_row(row["id"])
                task_id = row["task_id"]
                prompt = row["prompt"]
                agent_id = row.get("agent_id") or None
                run_id = row["id"]
            try:
                await self.start_run(task_id, prompt, agent_id, queued_run_id=run_id)
            except Exception as exc:
                current = self.db.get_task(task_id)
                if current and current.get("status") == "queued" and task_id not in self._active_runs:
                    failed = self.db.update_task(
                        task_id,
                        {"status": "todo", "active_run_id": "", "blocked_reason": str(exc)[:300]},
                    )
                    await self.broadcast("task_updated", {"task": failed})

    async def start_run(
        self,
        task_id: str,
        prompt: str,
        override_agent_id: Optional[str] = None,
        *,
        queued_run_id: str = "",
    ) -> dict[str, Any]:
        self.refresh_settings_from_db()

        task = self.db.get_task(task_id)
        if not task:
            raise ValueError(tr("Task not found."))

        project = self.db.get_project(task["project_id"])
        if not project:
            raise ValueError(tr("The task's project was not found."))

        project_path = project["path"]
        agent_id = override_agent_id or task.get("agent_id")
        if not agent_id:
            raise ValueError(tr("Assign an agent to the card before starting."))

        agent = self.db.get_agent(agent_id)
        if not agent:
            raise ValueError(tr("The selected agent was not found."))
        agent = localize_agent(agent)

        if override_agent_id and override_agent_id != task.get("agent_id"):
            task = self.db.update_task(task_id, {"agent_id": override_agent_id}) or task

        from ..relocate import FolderMissing

        try:
            work_dirs = self._resolve_task_work_dirs(project, task, agent)
        except ValueError:
            if not Path(project_path).is_dir():
                raise FolderMissing(project_path)
            raise
        if not Path(project_path).is_dir() and not (task.get("work_dirs") or agent.get("work_dirs")):
            raise FolderMissing(project_path)
        effective_project_path = project_path if Path(project_path).is_dir() else work_dirs[0]
        key = project_key(effective_project_path)
        perm_mode = task.get("permission_mode") or agent.get("permission_mode") or "ask_approval"
        slot = engine_slot(agent["engine"], agent.get("api_base_url") or "", self.settings.lm_studio_url)
        write = is_write_capable(perm_mode)
        from_queue = bool(queued_run_id)
        from ..worktrees import WorktreeError, can_isolate, create_task_worktree, remap_work_dirs

        isolate = can_isolate(project_path, bool(project.get("use_worktrees")), write)
        worktree_info: Optional[dict[str, str]] = None

        async with self._schedule_lock:
            if task_id in self._active_runs:
                raise ValueError(tr("An agent is already running on this task."))
            if not from_queue and any(row["task_id"] == task_id for row in self.db.list_queue()):
                raise ValueError(tr("This task is already in the queue."))
            if task.get("status") == "waiting_approval":
                self._release_stuck_task(task_id, "")
                task = self.db.get_task(task_id) or task
            run_id = queued_run_id or f"run-{uuid.uuid4().hex[:8]}"
            use_isolate = isolate and admits(self._holders(), key, slot, write, self._limits(), isolated=True)
            if use_isolate:
                try:
                    worktree_info = create_task_worktree(Path(project_path), task_id, self.db.db_path.parent)
                except WorktreeError:
                    use_isolate = False
                    worktree_info = None
            if not admits(self._holders(), key, slot, write, self._limits(), isolated=use_isolate):
                queued_task = self.db.enqueue_run(run_id, task_id, project["id"], key, prompt, agent["id"])
                active = None
            else:
                if worktree_info:
                    work_dirs = remap_work_dirs(work_dirs, Path(project_path), Path(worktree_info["path"]))
                    effective_project_path = worktree_info["path"]
                queued_task = None
                active = ActiveRun(
                    run_id=run_id,
                    task_id=task_id,
                    engine=agent["engine"],
                    project_key=key,
                    engine_slot=slot,
                    write_capable=write,
                    isolated=use_isolate,
                    worktree_path=(worktree_info or {}).get("path", ""),
                    worktree_branch=(worktree_info or {}).get("branch", ""),
                    worktree_base=(worktree_info or {}).get("base", ""),
                )
                self._active_runs[task_id] = active

        if queued_task is not None:
            if not from_queue:
                user_msg = self.db.add_message(
                    task_id=task_id,
                    sender_type="user",
                    sender_name=tr("You"),
                    content=prompt,
                    run_id=run_id,
                )
                await self.broadcast("message_added", {"task_id": task_id, "message": user_msg})
            self._remember_run(run_id, task, project, agent, "queued")
            await self.broadcast("task_updated", {"task": queued_task})
            return {
                "run_id": run_id,
                "task": queued_task,
                "queued": True,
                "queue_position": queued_task.get("queue_position") or 0,
            }

        assert active is not None
        guide_block = ""
        if project.get("publish_guides"):
            publish_project_guides(effective_project_path, self.db.db_path.parent)
        else:
            guide_block = render_managed_block(self.db.db_path.parent, Path(effective_project_path))
        skills_block = self._build_skills_block(task, agent)

        if not from_queue:
            user_msg = self.db.add_message(
                task_id=task_id,
                sender_type="user",
                sender_name=tr("You"),
                content=prompt,
                run_id=run_id,
            )
            await self.broadcast("message_added", {"task_id": task_id, "message": user_msg})

        updated_task = self.db.update_task(
            task_id,
            {"status": "in_progress", "active_run_id": run_id, "blocked_reason": ""},
        )
        self._remember_run(run_id, task, project, agent, "running", started=True)
        if active.worktree_branch:
            self.db.update_run(
                run_id,
                {"worktree_path": active.worktree_path, "worktree_branch": active.worktree_branch},
            )
        await self.broadcast("task_updated", {"task": updated_task})

        async def _runner_coro() -> None:
            async def on_event(ev_type: str, data: dict[str, Any]) -> None:
                if ev_type == "usage":
                    self.db.add_run_usage(run_id, data.get("tokens_in"), data.get("tokens_out"), data.get("cost"))
                elif ev_type == "process_exit":
                    self.db.update_run(run_id, {"exit_code": data.get("exit_code")})
                elif ev_type == "snapshot" and data.get("snapshot_id"):
                    self.db.update_run(run_id, {"snapshot_id": str(data.get("snapshot_id"))})
                await self.broadcast(
                    f"run_{ev_type}",
                    {"task_id": task_id, "run_id": run_id, "engine": agent["engine"], **data},
                )

            async def request_approval(tool_name: str, summary: str, payload: dict[str, Any]) -> tuple[bool, str]:
                appr = self.db.create_approval(
                    task_id=task_id,
                    run_id=run_id,
                    engine=agent["engine"],
                    tool_name=tool_name,
                    summary=summary,
                    payload=payload,
                )
                paused_task = self.db.update_task(
                    task_id,
                    {"status": "waiting_approval", "blocked_reason": summary},
                )
                await self.broadcast("task_updated", {"task": paused_task})
                await self.broadcast("approval_requested", {"task_id": task_id, "approval": appr})

                loop = asyncio.get_running_loop()
                fut: asyncio.Future[tuple[bool, str]] = loop.create_future()
                self._approval_Waiters[appr["id"]] = fut
                try:
                    approved, note = await fut
                finally:
                    self._approval_Waiters.pop(appr["id"], None)

                resumed_task = self.db.update_task(
                    task_id,
                    {
                        "status": "in_progress",
                        "blocked_reason": "" if approved else tr("Rejected: {summary}", summary=summary),
                    },
                )
                await self.broadcast("task_updated", {"task": resumed_task})
                return approved, note

            try:
                perm_mode = task.get("permission_mode") or agent.get("permission_mode") or "ask_approval"
                engine = agent["engine"]
                choice = read_install_choice(self.db.get_settings_dict())
                if choice["setup_complete"] and engine not in choice["enabled_engines"] and engine not in ("openai_api", "custom_cli"):
                    raise RuntimeError(
                        tr("This model is turned off. Turn it on with “Change model set”.")
                    )
                new_session_id = task.get("external_session_id", "")
                msg_meta: dict[str, Any] = {}

                if engine in ("qwen", "openai_api"):
                    qwen_model = agent.get("model") or (self.settings.default_qwen_model if engine == "qwen" else "")
                    custom_url = (agent.get("api_base_url") or "").strip()
                    custom_key = (agent.get("api_key") or "").strip()
                    qwen_msgs = self._build_qwen_messages(task, prompt)
                    reply_text, executed_tools = await run_qwen_agent(
                        base_url=custom_url or self.settings.lm_studio_url,
                        api_key=custom_key or self.settings.lm_studio_api_key,
                        allow_url_fallbacks=not bool(custom_url),
                        model=qwen_model,
                        system_prompt=reply_directive()
                        + "\n\n"
                        + (guide_block + "\n\n" if guide_block else "")
                        + (agent.get("system_prompt") or ""),
                        conversation_messages=qwen_msgs,
                        project_path=effective_project_path,
                        work_dirs=work_dirs,
                        skills_block=skills_block,
                        permission_mode=perm_mode,
                        on_event=on_event,
                        request_approval=request_approval,
                        library_dir=str(self.db.db_path.parent),
                        pause_gate=active.gate.wait,
                    )
                    if executed_tools:
                        msg_meta["tools"] = executed_tools
                elif engine in ("antigravity", "cursor", "claude", "codex", "custom_cli"):
                    binary = {
                        "antigravity": self.settings.agy_bin,
                        "cursor": self.settings.cursor_agent_bin,
                        "claude": self.settings.claude_bin,
                        "codex": self.settings.codex_bin,
                        "custom_cli": None,
                    }[engine]
                    full_prompt = self._build_cli_prompt(task, agent, prompt, work_dirs, skills_block, guide_block)
                    reply_text, new_session_id = await run_cli_engine(
                        engine=engine,
                        binary=binary,
                        cli_command=agent.get("cli_command", ""),
                        prompt=full_prompt,
                        task_title=task["title"],
                        project_path=effective_project_path,
                        work_dirs=work_dirs,
                        permission_mode=perm_mode,
                        model=agent.get("model", ""),
                        session_id=new_session_id,
                        extra_args=agent.get("extra_args", ""),
                        ls_address=self.settings.antigravity_ls_address,
                        csrf_token=self.settings.antigravity_csrf_token,
                        on_event=on_event,
                        request_approval=request_approval,
                        register_pid=lambda pid: active.pids.append(pid),
                        pause_gate=active.gate.wait,
                    )
                else:
                    raise RuntimeError(tr("Unsupported agent engine: {engine}", engine=engine))

                agent_msg = self.db.add_message(
                    task_id=task_id,
                    sender_type="agent",
                    sender_name=agent["name"],
                    engine=engine,
                    content=reply_text,
                    run_id=run_id,
                    metadata=msg_meta,
                )
                await self.broadcast("message_added", {"task_id": task_id, "message": agent_msg})

                update_fields: dict[str, Any] = {
                    "status": "review",
                    "active_run_id": "",
                }
                if new_session_id:
                    update_fields["external_session_id"] = new_session_id
                # Auto-populate handoff brief when specialist/architect produces a brief/plan
                if agent.get("role") in ("architect", "seo", "marketer", "web_designer") and reply_text and not task.get("handoff_brief"):
                    update_fields["handoff_brief"] = reply_text[:6000]

                self._commit_worktree(task_id)
                done_task = self.db.update_task(task_id, update_fields)
                self.db.finish_run(run_id, "done")
                await self.broadcast("task_updated", {"task": done_task})
                await self.broadcast("run_finished", {"task_id": task_id, "run_id": run_id, "ok": True})

            except asyncio.CancelledError:
                self._commit_worktree(task_id)
                sys_msg = self.db.add_message(
                    task_id=task_id,
                    sender_type="system",
                    sender_name=tr("System"),
                    engine=agent["engine"],
                    content=tr("Stopped by the user."),
                    run_id=run_id,
                )
                await self.broadcast("message_added", {"task_id": task_id, "message": sys_msg})
                stopped_task = self.db.update_task(
                    task_id,
                    {"status": "todo", "active_run_id": "", "blocked_reason": tr("Stopped by the user")},
                )
                self.db.finish_run(run_id, "stopped", tr("Stopped by the user."))
                await self.broadcast("task_updated", {"task": stopped_task})
                await self.broadcast("run_finished", {"task_id": task_id, "run_id": run_id, "ok": False})

            except Exception as exc:
                self._commit_worktree(task_id)
                self._release_stuck_task(task_id, "")
                err_msg = self.db.add_message(
                    task_id=task_id,
                    sender_type="error",
                    sender_name=agent["name"],
                    engine=agent["engine"],
                    content=tr("Run error: {error}", error=exc),
                    run_id=run_id,
                )
                await self.broadcast("message_added", {"task_id": task_id, "message": err_msg})
                failed_task = self.db.update_task(
                    task_id,
                    {"status": "todo", "active_run_id": "", "blocked_reason": str(exc)[:300]},
                )
                self.db.finish_run(run_id, "error", str(exc))
                await self.broadcast("task_updated", {"task": failed_task})
                await self.broadcast("run_finished", {"task_id": task_id, "run_id": run_id, "ok": False, "error": str(exc)})
            finally:
                finished = self._active_runs.get(task_id)
                if finished and finished.worktree_branch:
                    saved = self.db.update_task(
                        task_id,
                        {
                            "worktree_path": finished.worktree_path,
                            "worktree_branch": finished.worktree_branch,
                            "worktree_base": finished.worktree_base,
                        },
                    )
                    self.db.update_run(
                        run_id,
                        {"worktree_path": finished.worktree_path, "worktree_branch": finished.worktree_branch},
                    )
                    await self.broadcast("task_updated", {"task": saved})
                self._active_runs.pop(task_id, None)
                await self.pump_queue()

        active.asyncio_task = asyncio.create_task(_runner_coro())
        return {"run_id": run_id, "task": updated_task, "queued": False, "queue_position": 0}

    def _commit_worktree(self, task_id: str) -> None:
        run = self._active_runs.get(task_id)
        if not run or not run.worktree_path:
            return
        from ..worktrees import commit_worktree_result

        commit_worktree_result(Path(run.worktree_path), f"AI Command Center {run.run_id}")

    def is_task_paused(self, task_id: str) -> bool:
        active = self._active_runs.get(task_id)
        return bool(active and active.paused)

    def pause_mode(self, task_id: str) -> str:
        active = self._active_runs.get(task_id)
        return active.pause_mode if active else ""

    async def pause_run(self, task_id: str) -> dict[str, Any]:
        active = self._active_runs.get(task_id)
        if not active:
            raise ValueError(tr("This run is not active."))
        if not active.paused:
            suspended = suspend_process_tree(active.pids) if active.pids else False
            active.paused = True
            active.pause_mode = "suspended" if suspended else "between_steps"
            active.suspended_pids = list(active.pids) if suspended else []
            active.gate.pause()
        note = _pause_note(active.pause_mode)
        self.db.update_run(active.run_id, {"status": "paused"})
        task = self.db.update_task(task_id, {"status": "paused", "blocked_reason": ""})
        await self.broadcast("task_updated", {"task": task})
        await self.broadcast("run_status", {"task_id": task_id, "run_id": active.run_id, "detail": note})
        return {"ok": True, "task": task, "pause_mode": active.pause_mode, "note": note}

    async def resume_run(self, task_id: str) -> dict[str, Any]:
        active = self._active_runs.get(task_id)
        if not active:
            raise ValueError(tr("This run is not active."))
        if active.paused:
            if active.suspended_pids:
                resume_process_tree(active.suspended_pids)
            active.suspended_pids = []
            active.paused = False
            active.pause_mode = ""
            active.gate.resume()
        self.db.update_run(active.run_id, {"status": "running"})
        task = self.db.update_task(task_id, {"status": "in_progress", "blocked_reason": ""})
        await self.broadcast("task_updated", {"task": task})
        await self.broadcast(
            "run_status",
            {"task_id": task_id, "run_id": active.run_id, "detail": tr("● The agent is working...")},
        )
        return {"ok": True, "task": task, "pause_mode": ""}

    async def stop_run(self, task_id: str) -> bool:
        active = self._active_runs.get(task_id)
        if not active:
            existing = self.db.get_task(task_id)
            queued_run_id = (existing or {}).get("active_run_id") or ""
            cancelled = self.db.cancel_queued_task(task_id)
            if cancelled:
                note = self.db.add_message(
                    task_id,
                    "system",
                    tr("Removed from the queue."),
                    sender_name=tr("System"),
                    run_id=queued_run_id,
                )
                await self.broadcast("message_added", {"task_id": task_id, "message": note})
                if queued_run_id:
                    self.db.finish_run(queued_run_id, "stopped", "Removed from the queue.")
                await self.broadcast("task_updated", {"task": cancelled})
                await self.pump_queue()
                return True
            task = self.db.get_task(task_id)
            if task and task.get("status") in ("waiting_approval", "in_progress", "paused"):
                reason = tr("Stopped. You can run the task again.")
                self._release_stuck_task(task_id, reason)
                await self.broadcast("task_updated", {"task": self.db.get_task(task_id)})
                return True
            self.db.update_task(task_id, {"active_run_id": ""})
            return False

        if active.paused and active.suspended_pids:
            resume_process_tree(active.suspended_pids)
        for pid in list(active.pids):
            kill_process_tree_windows(pid)

        # Cancel any pending approvals for this task
        for appr in self.db.list_approvals(task_id):
            if appr["status"] == "pending":
                self.db.resolve_approval(appr["id"], "rejected", tr("Run stopped"))
                waiter = self._approval_Waiters.pop(appr["id"], None)
                if waiter and not waiter.done():
                    waiter.set_result((False, tr("Run stopped")))

        if active.asyncio_task and not active.asyncio_task.done():
            active.asyncio_task.cancel()
            try:
                await active.asyncio_task
            except asyncio.CancelledError:
                pass
        return True

    async def resolve_approval(self, approval_id: str, approved: bool, note: str = "") -> Optional[dict[str, Any]]:
        status = "approved" if approved else "rejected"
        resolved = self.db.resolve_approval(approval_id, status, note)
        if not resolved:
            return None
        waiter = self._approval_Waiters.get(approval_id)
        if waiter and not waiter.done():
            waiter.set_result((approved, note))
        else:
            task = self.db.get_task(resolved["task_id"])
            pending = [item for item in self.db.list_approvals(resolved["task_id"]) if item["status"] == "pending"]
            if task and task.get("status") == "waiting_approval" and not pending and resolved["task_id"] not in self._active_runs:
                self.db.update_task(
                    resolved["task_id"],
                    {
                        "status": "todo",
                        "active_run_id": "",
                        "blocked_reason": tr("The previous run is no longer active. You can run the task again."),
                    },
                )
        await self.broadcast("approval_resolved", {"task_id": resolved["task_id"], "approval": resolved})
        return resolved


def _pause_note(mode: str) -> str:
    if mode == "suspended":
        return tr("Paused. The process is suspended.")
    return tr(
        "Paused between steps. This engine cannot freeze the model server; the current reply finishes, then the run waits."
    )
