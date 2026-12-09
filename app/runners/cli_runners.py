from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import httpx

from ..git_tools import kill_process_tree_windows
from ..i18n import tr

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
    cmd = [agy_bin, "-p", prompt, "--output-format", "text"]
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
    cmd = [claude_bin, "-p", prompt, "--output-format", "text"]
    if model.strip():
        cmd.extend(["--model", model.strip()])
    if session_id.strip():
        cmd.extend(["--resume", session_id.strip()])
    for extra_dir in add_dirs or []:
        if extra_dir.strip():
            cmd.extend(["--add-dir", extra_dir.strip()])
    if permission_mode in ("full_auto", "auto_edit"):
        cmd.append("--dangerously-skip-permissions")
    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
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
        cmd = [cursor_bin, "agent", "-p", prompt, "--output-format", "text"]
    else:
        cmd = [cursor_bin, "-p", prompt, "--output-format", "text"]

    if model.strip():
        cmd.extend(["--model", model.strip()])

    if permission_mode in ("full_auto", "auto_edit"):
        cmd.extend(["--force", "--approve-mcps"])

    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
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
    cmd = [claude_bin, "-p", prompt, "--output-format", "text"]
    if model.strip():
        cmd.extend(["--model", model.strip()])
    if session_id.strip():
        cmd.extend(["--resume", session_id.strip()])
    for extra_dir in add_dirs or []:
        if extra_dir.strip():
            cmd.extend(["--add-dir", extra_dir.strip()])
    if permission_mode in ("full_auto", "auto_edit"):
        cmd.append("--dangerously-skip-permissions")
    if extra_args.strip():
        cmd.extend(shlex.split(extra_args.strip(), posix=False))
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


async def _run_streaming_subprocess(
    cmd: list[str],
    cwd: str,
    on_event: EventCallback,
    register_pid: ProcessRegisterCallback,
) -> tuple[int, str, Optional[str]]:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    # On Windows .cmd/.bat/.ps1 wrappers require shell or cmd /c when invoked via Popen
    use_cmd = cmd
    if os.name == "nt" and cmd[0].lower().endswith((".cmd", ".bat")):
        use_cmd = ["cmd.exe", "/c"] + cmd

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
        return rc, "".join(collected).strip(), detected_session
    except asyncio.CancelledError:
        kill_process_tree_windows(proc.pid)
        raise


async def run_antigravity_via_ls(
    *,
    ls_address: str,
    csrf_token: str,
    title: str,
    prompt: str,
    model: str,
    on_event: EventCallback,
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
    if permission_mode == "ask_approval":
        preview_cmd = _make_cmd("<PROMPT>", "full_auto")
        dirs_label = ", ".join(effective_dirs)
        approved, note = await request_approval(
            f"{engine}_cli_exec",
            tr("Allow {engine} CLI to run in [{folders}]?", engine=engine.upper(), folders=dirs_label),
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

    if permission_mode == "read_only":
        prompt = (
            tr("[READ ONLY: do not change files and do not delete data. Only analyze and write a plan or a report.]") + "\n\n"
            + prompt
        )

    cmd = _make_cmd(prompt, effective_mode)

    await on_event("status", {"detail": tr("Starting {program} in {folder}...", program=Path(cmd[0]).name, folder=primary_cwd)})
    rc, output, new_session = await _run_streaming_subprocess(
        cmd=cmd,
        cwd=primary_cwd,
        on_event=on_event,
        register_pid=register_pid,
    )

    final_session = new_session or session_id
    if rc != 0 and not output:
        raise RuntimeError(tr("Process {program} exited with code {code}.", program=Path(binary).name, code=rc))
    if rc != 0:
        output += "\n\n*" + tr("Process exit code: {code}", code=rc) + "*"
    return (output or tr("CLI run finished."), final_session)
