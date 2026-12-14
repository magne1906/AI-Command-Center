from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import httpx

from ..git_tools import kill_process_tree_windows
from ..i18n import tr
from ..work_snapshot import take_snapshot
from .win_launch import prepare_launch

ApprovalCallback = Callable[[str, str, dict[str, Any]], Awaitable[tuple[bool, str]]]
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
ProcessRegisterCallback = Callable[[int], None]


def build_agy_command(
    agy_bin: str,
    prompt: str,
    permission_mode: str,
    model: str = "",
    session_id: str = "",
    extra_args: str = "",
    add_dirs: Optional[list[str]] = None,
) -> list[str]:
    # agy -p takes the next argument as the prompt. Every other flag has to
    # come first, then -p and the prompt as its own argument so newlines survive.
    cmd = [agy_bin, "--output-format", "text"]
    if model.strip():
        cmd.extend(["--model", model.strip()])
    if session_id.strip():
        cmd.extend(["--conversation", session_id.strip()])
    for extra_dir in add_dirs or []:
        if extra_dir.strip():
            cmd.extend(["--add-dir", extra_dir.strip()])
    if permission_mode in ("full_auto", "auto_edit"):
        cmd.append("--dangerously-skip-permissions")
    elif permission_mode == "read_only":
        cmd.append("--sandbox")
    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
    cmd.extend(["-p", prompt])
    return cmd


def build_claude_command(
    claude_bin: str,
    prompt: str,
    permission_mode: str,
    model: str = "",
    session_id: str = "",
    extra_args: str = "",
    add_dirs: Optional[list[str]] = None,
) -> list[str]:
    cmd = [claude_bin, "-p", "--output-format", "text"]
    if model.strip():
        cmd.extend(["--model", model.strip()])
    if session_id.strip():
        cmd.extend(["--resume", session_id.strip()])
    for extra_dir in add_dirs or []:
        if extra_dir.strip():
            cmd.extend(["--add-dir", extra_dir.strip()])
    if permission_mode == "read_only":
        cmd.extend(["--permission-mode", "plan", "--allowedTools", "Read,Grep,Glob"])
    elif permission_mode in ("full_auto", "auto_edit"):
        cmd.append("--dangerously-skip-permissions")
    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
    cmd.append(prompt)
    return cmd


def build_codex_command(
    codex_bin: str,
    prompt: str,
    permission_mode: str,
    model: str = "",
    extra_args: str = "",
    add_dirs: Optional[list[str]] = None,
) -> list[str]:
    cmd = [codex_bin, "exec"]
    if model.strip():
        cmd.extend(["--model", model.strip()])
    for extra_dir in add_dirs or []:
        if extra_dir.strip():
            cmd.extend(["--add-dir", extra_dir.strip()])
    # --trust on codex exec persists project trust and lets that project's MCP
    # servers run outside the sandbox. The exec itself still starts without it,
    # so the board does not pass the flag. A leftover warning is explained on the card.
    if permission_mode in ("full_auto", "auto_edit"):
        cmd.append("--full-auto")
    elif permission_mode == "read_only":
        cmd.extend(["--sandbox", "read-only"])
    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
    cmd.append(prompt)
    return cmd


def build_custom_cli_command(
    cli_command: str,
    prompt: str,
    model: str = "",
    extra_args: str = "",
    cwd: str = "",
) -> list[str]:
    tokens = [t.strip("\"'") if (t.startswith('"') and t.endswith('"')) else t for t in shlex.split(cli_command.strip(), posix=False)]
    if not tokens:
        raise ValueError(tr("Set a launch command for the custom CLI agent."))

    exe = tokens[0]
    resolved_exe = shutil.which(exe) or exe
    out: list[str] = [resolved_exe]
    injected_prompt = False

    for tok in tokens[1:]:
        replaced = tok
        if "{prompt}" in replaced:
            replaced = replaced.replace("{prompt}", prompt)
            injected_prompt = True
        if "{model}" in replaced:
            replaced = replaced.replace("{model}", model.strip())
        if "{cwd}" in replaced:
            replaced = replaced.replace("{cwd}", cwd)
        if replaced:
            out.append(replaced)

    if extra_args.strip():
        for extra_tok in shlex.split(extra_args.strip(), posix=False):
            if "{prompt}" in extra_tok:
                out.append(extra_tok.replace("{prompt}", prompt))
                injected_prompt = True
            else:
                out.append(extra_tok)

    if not injected_prompt:
        out.append(prompt)
    return out


def build_cursor_command(
    cursor_bin: str,
    prompt: str,
    permission_mode: str,
    model: str = "",
    extra_args: str = "",
) -> list[str]:
    exe_name = Path(cursor_bin).stem.lower()
    if exe_name == "cursor":
        cmd = [cursor_bin, "agent", "-p", "--output-format", "text"]
    else:
        cmd = [cursor_bin, "-p", "--output-format", "text"]

    if model.strip():
        cmd.extend(["--model", model.strip()])

    if permission_mode == "read_only":
        cmd.extend(["--mode", "plan"])
    elif permission_mode in ("full_auto", "auto_edit"):
        cmd.extend(["--force", "--approve-mcps"])

    # --trust only skips the workspace-trust prompt. It is not --force / --yolo,
    # so read-only and ask runs stay on their own permission flags.
    # The prompt is last so a Windows shim cannot eat --trust when it stops
    # at the first newline. The launch step also avoids cmd.exe for .CMD files.
    extra = shlex.split(extra_args.strip(), posix=False) if extra_args.strip() else []
    if "--trust" not in extra:
        cmd.append("--trust")
    cmd.extend(extra)
    cmd.append(prompt)
    return cmd


def cli_trust_note(engine: str, output: str) -> str:
    """Explain a non-interactive trust failure. Empty when the output is not one."""
    lowered = (output or "").lower()
    if not any(marker in lowered for marker in _TRUST_MARKERS):
        return ""
    if engine == "cursor":
        return tr(
            "Cursor stopped because this folder is not trusted. The board passes --trust for a project you added. If Cursor still refuses, update the Cursor CLI, or run agent once in that folder and accept the trust prompt."
        )
    if engine == "claude":
        return tr(
            "Claude Code did not apply this folder's project permissions because the workspace is not trusted. Open Claude Code in the folder once and accept the trust prompt."
        )
    if engine == "codex":
        return tr(
            "Codex left this project's own settings turned off because the folder is not trusted. The run can continue. To load them, trust the project in Codex; that also allows the project's MCP servers to run outside the sandbox."
        )
    if engine == "antigravity":
        return tr(
            "Antigravity stopped to ask whether this folder is trusted, and the board cannot answer that prompt. The board records a project you added as trusted for Antigravity. If this message remains, open agy once in the folder and accept the prompt."
        )
    return ""


_TRUST_MARKERS = (
    "workspace trust required",
    "do you trust the contents of this directory",
    "do you trust the contents of this project",
    "this workspace has not been trusted",
    "workspace not trusted",
    "untrusted project-local configuration is disabled",
    "marked as untrusted",
)


def trust_antigravity_workspace(folder: str, settings_path: Optional[Path] = None) -> bool:
    """Remember a folder the user added, so agy does not block on its trust prompt.

    Antigravity has no --trust flag. It matches trustedWorkspaces by the exact
    launch path. A settings file that is not plain JSON is left unchanged.
    """
    target = settings_path or (Path.home() / ".gemini" / "antigravity-cli" / "settings.json")
    folder_text = str(Path(folder).resolve())
    data: dict[str, Any] = {}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(loaded, dict):
            return False
        data = loaded
    trusted = data.get("trustedWorkspaces")
    if not isinstance(trusted, list):
        trusted = []
    if folder_text not in [str(item) for item in trusted]:
        trusted.append(folder_text)
    data["trustedWorkspaces"] = trusted
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True


def read_only_cli_enforced(engine: str) -> bool:
    """True when the CLI has a real read-only flag. Custom CLIs do not."""
    return engine in {"antigravity", "cursor", "claude", "codex"}


def _extract_stream_text(raw_line: str) -> tuple[str, Optional[str]]:
    """Parses either plain text or JSONL line from agy / cursor-agent output.
    Returns (display_line, detected_session_id).
    """
    stripped = raw_line.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
            conv_id = obj.get("conversationId") or obj.get("conversation_id") or obj.get("session_id")
            text = (
                obj.get("text")
                or obj.get("content")
                or obj.get("delta")
                or obj.get("result")
                or obj.get("message")
                or ""
            )
            if isinstance(text, dict):
                text = text.get("content") or text.get("text") or json.dumps(text, ensure_ascii=False)
            return (str(text), str(conv_id) if conv_id else None)
        except json.JSONDecodeError:
            pass
    return (raw_line, None)


async def _wait_if_paused(pause_gate: Optional[Callable[[], Awaitable[None]]]) -> None:
    if pause_gate is not None:
        await pause_gate()


async def _run_streaming_subprocess(
    cmd: list[str],
    cwd: str,
    on_event: EventCallback,
    register_pid: ProcessRegisterCallback,
    pause_gate: Optional[Callable[[], Awaitable[None]]] = None,
) -> tuple[int, str, Optional[str]]:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    # A .CMD shim goes through cmd.exe, which ends the command at the first
    # newline. prepare_launch runs node.exe directly when the install layout
    # allows it, so the composed prompt stays one argument.
    await _wait_if_paused(pause_gate)
    use_cmd, env = prepare_launch(cmd, windows=(os.name == "nt"))

    proc = subprocess.Popen(
        use_cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )
    register_pid(proc.pid)

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in iter(proc.stdout.readline, ""):
                loop.call_soon_threadsafe(queue.put_nowait, line)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    collected: list[str] = []
    detected_session: Optional[str] = None

    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            text_piece, sess = _extract_stream_text(item)
            if sess:
                detected_session = sess
            if text_piece:
                collected.append(text_piece)
                await on_event("stream_chunk", {"delta": text_piece})
        rc = await asyncio.to_thread(proc.wait)
        if proc.stdout:
            proc.stdout.close()
        return rc, "".join(collected).strip(), detected_session
    except asyncio.CancelledError:
        kill_process_tree_windows(proc.pid)
        if proc.stdout:
            proc.stdout.close()
        raise


async def run_antigravity_via_ls(
    *,
    ls_address: str,
    csrf_token: str,
    title: str,
    prompt: str,
    model: str,
    on_event: EventCallback,
    pause_gate: Optional[Callable[[], Awaitable[None]]] = None,
) -> tuple[str, str]:
    """Creates and tracks a native Antigravity conversation via Connect HTTP+JSON ConversationService."""
    base = ls_address if ls_address.startswith("http") else f"http://{ls_address}"
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf_token,
    }
    body: dict[str, Any] = {
        "title": title[:100],
        "tags": ["ai-command-center"],
        "prompt": [{"text": prompt}],
    }
    if model.strip():
        body["model"] = model.strip()

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(f"{base}/product.v1.ConversationService/CreateConversation", headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        conv = data.get("conversation") or {}
        conv_id = conv.get("id", "")
        if not conv_id:
            raise RuntimeError(tr("ConversationService did not return a conversation id."))

        await on_event(
            "stream_chunk",
            {"delta": tr("Started a conversation in Antigravity IDE (`{id}`). Waiting for the agent to finish...\n", id=conv_id)},
        )

        summary = ""
        for _ in range(180):  # up to 6 minutes polling
            await _wait_if_paused(pause_gate)
            await asyncio.sleep(2.0)
            poll = await client.post(
                f"{base}/product.v1.ConversationService/GetConversation",
                headers=headers,
                json={"conversationId": conv_id},
            )
            poll.raise_for_status()
            c_state = (poll.json().get("conversation") or {}).get("state") or {}
            run_state = c_state.get("runState", "")
            summary = c_state.get("summary", "") or summary
            if run_state == "RUN_STATE_IDLE":
                break

        msg = (
            tr("Antigravity conversation finished.\n- **Conversation ID**: `{id}`\n- **Summary**: {summary}", id=conv_id, summary=summary or tr("Done in Antigravity"))
        )
        return msg, conv_id


async def _snapshot_dirs(dirs: list[str], on_event: EventCallback):
    await on_event("status", {"detail": tr("Snapshotting the working folders...")})
    snapshot = await asyncio.to_thread(take_snapshot, dirs)
    if snapshot.available:
        snapshot_id = uuid.uuid4().hex[:12]
        await on_event("snapshot", {"snapshot_id": snapshot_id, "available": True})
        detail = tr("Snapshot ready.") if snapshot.mode == "git" else tr("Snapshot ready ({count} files).", count=snapshot.file_count)
        if snapshot.git_root is not None and any((snapshot.git_root / name).is_dir() for name in ("storage", ".worktrees")):
            detail += " " + tr("Cache folders such as storage and .worktrees are not included in the snapshot.")
        if snapshot.skipped_large:
            detail += " " + tr("Some large files were not snapshotted and cannot be reverted automatically.")
        if snapshot.warning:
            detail += " " + snapshot.warning
        await on_event("status", {"detail": detail})
    else:
        await on_event("status", {"detail": snapshot.warning or tr("Automatic revert is not available for this run.")})
    return snapshot


async def run_cli_engine(
    *,
    engine: str,
    binary: Optional[str],
    cli_command: str = "",
    prompt: str,
    task_title: str,
    project_path: str,
    work_dirs: Optional[list[str]] = None,
    permission_mode: str,
    model: str,
    session_id: str,
    extra_args: str,
    ls_address: str = "",
    csrf_token: str = "",
    on_event: EventCallback,
    request_approval: ApprovalCallback,
    register_pid: ProcessRegisterCallback,
    pause_gate: Optional[Callable[[], Awaitable[None]]] = None,
) -> tuple[str, str]:
    effective_dirs = [d for d in (work_dirs or []) if Path(d).is_dir()] or [project_path]
    primary_cwd = effective_dirs[0]
    extra_dirs = effective_dirs[1:]

    # Optional native Antigravity Language Server bridge if configured and CLI binary not preferred
    if engine == "antigravity" and not binary and ls_address and csrf_token:
        return await run_antigravity_via_ls(
            ls_address=ls_address,
            csrf_token=csrf_token,
            title=task_title,
            prompt=prompt,
            model=model,
            on_event=on_event,
            pause_gate=pause_gate,
        )

    effective_bin = cli_command.strip() or binary or ""
    if engine == "custom_cli":
        if not effective_bin:
            raise RuntimeError(tr("Set a launch command for the custom CLI agent (for example: `aider --yes-always --message {prompt}`)."))
    elif not effective_bin:
        missing_labels = {
            "antigravity": tr("The `agy` CLI was not found. Set the path in Settings or on the agent."),
            "cursor": tr("The `cursor-agent` / `cursor` CLI was not found. Set the path in Settings or on the agent."),
            "claude": tr("`claude` (Claude Code) was not found. Install it or set the binary path on the agent."),
            "codex": tr("`codex` (OpenAI Codex CLI) was not found. Install it or set the binary path on the agent."),
        }
        raise RuntimeError(missing_labels.get(engine, tr("No CLI was found for engine {engine}.", engine=engine)))

    def _make_cmd(p_text: str, p_mode: str) -> list[str]:
        if engine == "antigravity":
            return build_agy_command(effective_bin, p_text, p_mode, model, session_id, extra_args, add_dirs=extra_dirs)
        if engine == "cursor":
            return build_cursor_command(effective_bin, p_text, p_mode, model, extra_args)
        if engine == "claude":
            return build_claude_command(effective_bin, p_text, p_mode, model, session_id, extra_args, add_dirs=extra_dirs)
        if engine == "codex":
            return build_codex_command(effective_bin, p_text, p_mode, model, extra_args, add_dirs=extra_dirs)
        return build_custom_cli_command(effective_bin, p_text, model=model, extra_args=extra_args, cwd=primary_cwd)

    effective_mode = permission_mode
    snapshot = None
    if permission_mode == "ask_approval":
        preview_cmd = _make_cmd("<PROMPT>", "full_auto")
        dirs_label = ", ".join(effective_dirs)
        approved, note = await request_approval(
            f"{engine}_cli_exec",
            tr(
                "Run {engine} in [{folders}]? Print mode cannot pause on each edit. The board snapshots the working folders and will ask you to keep or revert the diff.",
                engine=engine.upper(),
                folders=dirs_label,
            ),
            {
                "command": " ".join(preview_cmd),
                "cwd": primary_cwd,
                "work_dirs": effective_dirs,
                "prompt_preview": prompt[:1000],
            },
        )
        if not approved:
            return (tr("The user rejected the {engine} run. Note: {note}", engine=engine, note=note or tr("no comment")), session_id)
        effective_mode = "full_auto"
        snapshot = await _snapshot_dirs(effective_dirs, on_event)

    if permission_mode == "read_only":
        if read_only_cli_enforced(engine):
            prompt = (
                tr("[READ ONLY: the CLI is started in its read-only mode. Do not change files.]") + "\n\n" + prompt
            )
        else:
            prompt = (
                tr("[READ ONLY is not enforced by this CLI. Do not change files. The board will revert file edits in the working folders afterwards. Shell and network side effects are not blocked.]")
                + "\n\n"
                + prompt
            )
        snapshot = await _snapshot_dirs(effective_dirs, on_event)

    cmd = _make_cmd(prompt, effective_mode)

    if engine == "antigravity":
        trust_antigravity_workspace(primary_cwd)

    await on_event("status", {"detail": tr("Starting {program} in {folder}...", program=Path(cmd[0]).name, folder=primary_cwd)})
    try:
        rc, output, new_session = await _run_streaming_subprocess(
            cmd=cmd,
            cwd=primary_cwd,
            on_event=on_event,
            register_pid=register_pid,
            pause_gate=pause_gate,
        )
        await on_event("process_exit", {"exit_code": rc})
    except Exception:
        if snapshot is not None and snapshot.available:
            await asyncio.to_thread(snapshot.restore)
        raise

    final_session = new_session or session_id
    trust_note = cli_trust_note(engine, output or "")
    if trust_note:
        output = trust_note + "\n\n" + (output or "")
    if snapshot is not None and snapshot.warning:
        output = (output or "") + "\n\n" + snapshot.warning
    if snapshot is not None and snapshot.available:
        diff_text = await asyncio.to_thread(snapshot.unified_diff)
        if permission_mode == "read_only":
            if diff_text.strip():
                await asyncio.to_thread(snapshot.restore)
                if read_only_cli_enforced(engine):
                    output += "\n\n" + tr("Read-only mode reverted file changes the CLI still wrote.")
                else:
                    output += "\n\n" + tr(
                        "This CLI has no read-only flag. File changes in the working folders were reverted. Shell and network side effects are not blocked."
                    )
            else:
                snapshot.discard()
        elif permission_mode == "ask_approval":
            if diff_text.strip():
                keep, keep_note = await request_approval(
                    f"{engine}_cli_diff",
                    tr("Keep the file changes from {engine}? Reject reverts the working folders.", engine=engine.upper()),
                    {"diff": diff_text, "cwd": primary_cwd, "work_dirs": effective_dirs},
                )
                if not keep:
                    await asyncio.to_thread(snapshot.restore)
                    return (
                        tr("Changes were reverted. Note: {note}", note=keep_note or tr("no comment")),
                        final_session,
                    )
            snapshot.discard()

    if rc != 0 and not output:
        program = Path(cmd[0]).name if cmd else (binary or engine)
        raise RuntimeError(tr("Process {program} exited with code {code}.", program=program, code=rc))
    if rc != 0:
        output += "\n\n*" + tr("Process exit code: {code}", code=rc) + "*"
    return (output or tr("CLI run finished."), final_session)
