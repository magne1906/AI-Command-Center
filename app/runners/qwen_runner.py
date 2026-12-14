from __future__ import annotations

import asyncio
import difflib
import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from typing import Any, Awaitable, Callable, Optional

import httpx

from ..api_client import ApiCallError, openai_auth_headers, open_stream_with_retry, request_with_retry
from ..git_tools import get_git_overview, read_path_is_denied, resolve_read_path, resolve_safe_path
from ..i18n import translate_descriptions, tr

IGNORED_DIRS = {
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

QWEN_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files and folders inside a project directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path relative to the project root (default '.')"},
                    "max_depth": {"type": "integer", "description": "Walk depth (1..4, default 2)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file from the project, limited to a line range.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to the file, relative to the working folder"},
                    "start_line": {"type": "integer", "description": "First line to read (1-based, default 1)"},
                    "end_line": {"type": "integer", "description": "Last line to read (default 250)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Find a substring or identifier in the project's text files, or in one folder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Text to find"},
                    "file_pattern": {"type": "string", "description": "File-name glob, for example '*.py' or '*.ts'"},
                    "path": {"type": "string", "description": "Folder to search (default '.')"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Read the current git status and diff.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create a file or replace an existing file completely.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to the file, relative to the working folder"},
                    "content": {"type": "string", "description": "Full new contents of the file"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_in_file",
            "description": "Replace one exact old_text fragment with new_text in an existing file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to the file, relative to the working folder"},
                    "old_text": {"type": "string", "description": "Exact current text fragment"},
                    "new_text": {"type": "string", "description": "New text fragment"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_powershell",
            "description": "Run a Windows PowerShell command in the project (tests, build, linter).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "PowerShell command to run"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "Read one skill, role, or rule file by its name or id from the index. Use this when you cannot open files yourself.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill, role, or rule name or id from the index"},
                },
                "required": ["name"],
            },
        },
    },
]

TOOL_CALL_XML_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def parse_fallback_tool_calls(text: str) -> list[dict[str, Any]]:
    """Extracts <tool_call>{"name": ..., "arguments": ...}</tool_call> blocks emitted by Qwen templates."""
    calls: list[dict[str, Any]] = []
    for idx, match in enumerate(TOOL_CALL_XML_RE.finditer(text)):
        raw = match.group(1)
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "name" in obj:
                args = obj.get("arguments", {})
                if isinstance(args, str):
                    args = json.loads(args)
                calls.append(
                    {
                        "id": f"xmlcall_{idx}",
                        "name": str(obj["name"]),
                        "arguments": args if isinstance(args, dict) else {},
                    }
                )
        except Exception:
            continue
    return calls


async def _probe_openai_models(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 8.0,
    max_attempts: int = 4,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/models"
    headers = openai_auth_headers(api_key)
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
        resp = await request_with_retry(client, "GET", url, headers=headers, max_attempts=max_attempts)
        resp.raise_for_status()
        payload = resp.json()
        data_list = payload.get("data", [])
        models = [m.get("id", "") for m in data_list if m.get("id")]
        chat_models = [m for m in models if "embed" not in m.lower()]
        qwen_models = [m for m in chat_models if "qwen" in m.lower()]
        recommended = qwen_models[0] if qwen_models else (chat_models[0] if chat_models else "")

        max_ctx = 32768
        for m in data_list:
            if m.get("id") == recommended or len(data_list) == 1:
                ctx = (
                    m.get("context_length")
                    or m.get("max_model_len")
                    or m.get("max_context_length")
                    or (m.get("meta") or {}).get("n_ctx")
                )
                if isinstance(ctx, int) and ctx >= 4096:
                    max_ctx = ctx
                break

        return {
            "online": True,
            "url": base_url.rstrip("/"),
            "models": chat_models or models,
            "recommended": recommended,
            "context_length": max_ctx,
        }


# Status checks must finish while the board is still answering. A refused local
# port is quick, but a dropped packet or an IPv6 localhost lookup is not, and
# four retries of that wait is what made /api/diagnostics take half a minute.
STATUS_PROBE_TIMEOUT = 1.0


def _prefer_ipv4_loopback(url: str) -> str:
    """Use 127.0.0.1 instead of localhost so Windows does not try ::1 first."""
    text = (url or "").strip()
    parts = urlsplit(text)
    if (parts.hostname or "").lower() != "localhost":
        return text
    auth = ""
    if parts.username:
        auth = parts.username
        if parts.password:
            auth += f":{parts.password}"
        auth += "@"
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit((parts.scheme, f"{auth}127.0.0.1{port}", parts.path, parts.query, parts.fragment))


def _model_candidates(base_url: str, allow_fallbacks: bool) -> list[str]:
    clean = _prefer_ipv4_loopback(base_url).rstrip("/")
    candidates = [clean] if clean else []
    if clean and not clean.endswith("/v1"):
        candidates.append(clean + "/v1")
    if allow_fallbacks:
        for fallback in ("http://127.0.0.1:8080/v1", "http://127.0.0.1:11434/v1", "http://127.0.0.1:1234/v1"):
            if fallback not in candidates:
                candidates.append(fallback)
    return candidates


async def fetch_lm_studio_models(
    base_url: str,
    api_key: str = "local",
    allow_fallbacks: bool = True,
    *,
    status_probe: bool = False,
) -> dict[str, Any]:
    candidates = _model_candidates(base_url, allow_fallbacks)
    if status_probe:
        return await _probe_models_together(base_url, api_key, candidates)
    return await _probe_models_in_order(base_url, api_key, candidates)


async def _probe_models_together(base_url: str, api_key: str, candidates: list[str]) -> dict[str, Any]:
    """Probe every candidate at once and keep the configured URL's error if all fail."""

    async def one(candidate: str) -> tuple[str, Optional[dict[str, Any]], Optional[BaseException]]:
        try:
            found = await _probe_openai_models(
                candidate,
                api_key,
                timeout=STATUS_PROBE_TIMEOUT,
                max_attempts=1,
            )
            return candidate, found, None
        except Exception as exc:
            return candidate, None, exc

    tasks = [asyncio.create_task(one(candidate)) for candidate in candidates]
    failures: dict[str, BaseException] = {}
    success: Optional[dict[str, Any]] = None
    pending = set(tasks)
    try:
        while pending and success is None:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                candidate, found, exc = task.result()
                if found is not None:
                    success = found
                    break
                if exc is not None:
                    failures[candidate] = exc
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    if success is not None:
        return success
    primary = candidates[0] if candidates else ""
    exc = failures.get(primary)
    if exc is None and failures:
        exc = next(iter(failures.values()))
    message, kind = _probe_failure(exc, primary)
    return _offline(base_url, message, kind)


async def _probe_models_in_order(base_url: str, api_key: str, candidates: list[str]) -> dict[str, Any]:
    primary_err = ""
    primary_kind = ""
    for index, candidate in enumerate(candidates):
        try:
            return await _probe_openai_models(candidate, api_key)
        except ApiCallError as exc:
            if index == 0 or not primary_err:
                primary_err = str(exc)
                primary_kind = exc.kind
            if exc.kind in {"unauthorized", "forbidden", "rate_limited"} and index == 0:
                break
        except Exception as exc:
            if index == 0 or not primary_err:
                primary_err = str(exc)
    return _offline(base_url, primary_err, primary_kind)


def _probe_failure(exc: Optional[BaseException], url: str) -> tuple[str, str]:
    if isinstance(exc, ApiCallError):
        return str(exc), exc.kind
    if isinstance(exc, httpx.TimeoutException):
        return (
            tr(
                "Could not reach {url} in time. The model server is not running or did not answer.",
                url=url,
            ),
            "timeout",
        )
    if exc is not None and str(exc):
        return str(exc), "unreachable"
    return (
        tr(
            "Could not connect to {url}. The connection was refused or the host is down. Check the API URL and that the server is running.",
            url=url,
        ),
        "unreachable",
    )


def _offline(url: str, error: str, kind: str) -> dict[str, Any]:
    return {
        "online": False,
        "url": url,
        "models": [],
        "recommended": "",
        "error": error,
        "error_kind": kind,
    }


def _exec_list_files(
    project_path: str,
    args: dict[str, Any],
    allowed_dirs: Optional[list[str]] = None,
    data_dir: str = "",
) -> str:
    rel = str(args.get("path", ".") or ".")
    max_depth = max(1, min(4, int(args.get("max_depth", 2) or 2)))
    target = resolve_read_path(project_path, rel, allowed_dirs=allowed_dirs, data_dir=data_dir or None)
    root = target if Path(rel).is_absolute() and target.is_dir() else Path(project_path).resolve()
    if not target.exists():
        return tr("Path not found: {path}", path=rel)
    if target.is_file():
        return tr("File: {path} ({size} bytes)", path=target, size=target.stat().st_size)

    lines: list[str] = []

    def walk(curr: Path, depth: int) -> None:
        if depth > max_depth or len(lines) >= 250:
            return
        try:
            entries = sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if entry.name in IGNORED_DIRS or read_path_is_denied(entry, data_dir or None):
                continue
            try:
                rel_entry = entry.relative_to(root).as_posix()
            except ValueError:
                rel_entry = str(entry)
            if entry.is_dir():
                lines.append(f"[DIR]  {rel_entry}/")
                walk(entry, depth + 1)
            else:
                lines.append(f"[FILE] {rel_entry} ({entry.stat().st_size} B)")
            if len(lines) >= 250:
                lines.append(tr("... (list truncated at 250 entries)"))
                return

    walk(target, 1)
    return "\n".join(lines) if lines else tr("(folder is empty)")


def _exec_read_file(
    project_path: str,
    args: dict[str, Any],
    allowed_dirs: Optional[list[str]] = None,
    data_dir: str = "",
) -> str:
    rel = str(args.get("path", ""))
    start = max(1, int(args.get("start_line", 1) or 1))
    end = max(start, min(start + 220, int(args.get("end_line", start + 179) or (start + 179))))
    target = resolve_read_path(project_path, rel, allowed_dirs=allowed_dirs, data_dir=data_dir or None)
    if not target.is_file():
        return tr("File not found: {path}", path=rel)
    text = target.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    total = len(all_lines)
    chunk = all_lines[start - 1 : end]
    numbered = "\n".join(f"{idx}: {line[:240]}" for idx, line in enumerate(chunk, start=start))
    out = tr("File: {path} (lines {start}..{end} of {total})", path=rel, start=start, end=min(end, total), total=total) + "\n" + numbered
    if len(out) > 9000:
        out = out[:9000] + "\n" + tr("... [fragment truncated at 9000 characters]")
    return out


def _exec_search_code(
    project_path: str,
    args: dict[str, Any],
    allowed_dirs: Optional[list[str]] = None,
    data_dir: str = "",
) -> str:
    query = str(args.get("query", "")).strip()
    pattern = str(args.get("file_pattern", "*") or "*")
    search_dir = str(args.get("path", ".") or ".")
    if not query:
        return tr("Empty search query.")
    root = resolve_read_path(project_path, search_dir, allowed_dirs=allowed_dirs, data_dir=data_dir or None)
    if not root.is_dir():
        return tr("Folder not found: {path}", path=search_dir)
    hits: list[str] = []
    q_lower = query.lower()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in IGNORED_DIRS and not read_path_is_denied(Path(dirpath) / d, data_dir or None)
        ]
        for fname in filenames:
            if not fnmatch.fnmatch(fname, pattern):
                continue
            fpath = Path(dirpath) / fname
            if read_path_is_denied(fpath, data_dir or None):
                continue
            try:
                if fpath.stat().st_size > 512_000:
                    continue
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(content.splitlines(), start=1):
                if q_lower in line.lower():
                    rel = fpath.relative_to(root).as_posix()
                    hits.append(f"{rel}:{lineno}: {line.strip()[:180]}")
                    if len(hits) >= 80:
                        hits.append(tr("... (first 80 matches shown)"))
                        return "\n".join(hits)
    return "\n".join(hits) if hits else tr("No matches for '{query}'.", query=query)


def _build_diff_preview(old_content: str, new_content: str, rel_path: str) -> str:
    diff = difflib.unified_diff(
        old_content.splitlines(),
        new_content.splitlines(),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
        lineterm="",
    )
    text = "\n".join(diff)
    return text[:6000] if text else tr("(no text changes)")


ApprovalCallback = Callable[[str, str, dict[str, Any]], Awaitable[tuple[bool, str]]]
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


async def execute_qwen_tool(
    tool_name: str,
    args: dict[str, Any],
    project_path: str,
    permission_mode: str,
    request_approval: ApprovalCallback,
    allowed_dirs: Optional[list[str]] = None,
    library_dir: str = "",
) -> str:
    effective_root = allowed_dirs[0] if allowed_dirs else project_path
    try:
        if tool_name == "load_skill":
            from pathlib import Path

            from ..library import load_skill_record

            record = load_skill_record(str(args.get("name") or ""), Path(library_dir) if library_dir else None)
            if not record:
                return tr("No skill, role, or rule named {name}.", name=args.get("name") or "")
            return (
                f"# {record['name']}\n"
                + (record.get("description") or "")
                + "\n\n"
                + (record.get("instructions") or "")
            )
        if tool_name in {"list_files", "read_file", "search_code"}:
            runner = {
                "list_files": _exec_list_files,
                "read_file": _exec_read_file,
                "search_code": _exec_search_code,
            }[tool_name]
            try:
                return await asyncio.to_thread(runner, project_path, args, allowed_dirs, library_dir)
            except ValueError as exc:
                return str(exc)
        if tool_name == "git_diff":
            info = await asyncio.to_thread(get_git_overview, effective_root)
            if not info.get("is_git"):
                return info.get("error") or tr("The project folder is not a Git repository.")
            files_str = "\n".join(f"{f['status']} {f['path']}" for f in info.get("files", []))
            return tr("Branch: {branch}", branch=info.get("branch")) + "\n" + tr("Changed files:") + "\n" + (files_str or tr("(clean)")) + "\n\nDiff:\n" + info.get("diff", "")[:12000]

        if tool_name == "write_file":
            if permission_mode == "read_only":
                return tr("ACCESS DENIED: This card is read-only. Writing files is not allowed.")
            rel = str(args.get("path", ""))
            new_content = str(args.get("content", ""))
            target = resolve_safe_path(effective_root, rel, allowed_dirs=allowed_dirs)
            old_content = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
            preview = _build_diff_preview(old_content, new_content, rel)

            if permission_mode == "ask_approval":
                action_word = tr("Overwrite file") if target.exists() else tr("Create file")
                approved, note = await request_approval(
                    "write_file",
                    tr("{action}: {path} ({count} characters)", action=action_word, path=target, count=len(new_content)),
                    {"path": str(target), "diff": preview},
                )
                if not approved:
                    return tr("The user rejected writing '{path}'. Note: {note}", path=rel, note=note or tr("no comment"))

            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_content, encoding="utf-8")
            return tr("Wrote file {path} ({count} characters).", path=target, count=len(new_content))

        if tool_name == "replace_in_file":
            if permission_mode == "read_only":
                return tr("ACCESS DENIED: This card is read-only. Editing is not allowed.")
            rel = str(args.get("path", ""))
            old_text = str(args.get("old_text", ""))
            new_text = str(args.get("new_text", ""))
            target = resolve_safe_path(effective_root, rel, allowed_dirs=allowed_dirs)
            if not target.is_file():
                return tr("File not found: {path}", path=rel)
            current = target.read_text(encoding="utf-8", errors="replace")
            if old_text not in current:
                return tr("old_text was not found in {path}. Read the file again with read_file.", path=rel)
            updated = current.replace(old_text, new_text, 1)
            preview = _build_diff_preview(current, updated, rel)

            if permission_mode == "ask_approval":
                approved, note = await request_approval(
                    "replace_in_file",
                    tr("Edit file: {path}", path=target),
                    {"path": str(target), "diff": preview},
                )
                if not approved:
                    return tr("The user rejected the edit to '{path}'. Note: {note}", path=rel, note=note or tr("no comment"))

            target.write_text(updated, encoding="utf-8")
            return tr("Edit applied successfully to {path}.", path=target)

        if tool_name == "run_powershell":
            if permission_mode == "read_only":
                return tr("ACCESS DENIED: This card is read-only. Running commands is not allowed.")
            command = str(args.get("command", "")).strip()
            if not command:
                return tr("Empty command.")

            if permission_mode in ("ask_approval", "auto_edit"):
                approved, note = await request_approval(
                    "run_powershell",
                    tr("Run PowerShell in {folder}: {command}", folder=effective_root, command=command[:110]),
                    {"command": command, "cwd": effective_root},
                )
                if not approved:
                    return tr("The user rejected the command. Note: {note}", note=note or tr("no comment"))

            def _run_ps() -> str:
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", command],
                    cwd=effective_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                )
                out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
                return f"Exit code: {proc.returncode}\n{out.strip()[:8000]}"

            return await asyncio.to_thread(_run_ps)

        return tr("Unknown tool: {name}", name=tool_name)
    except Exception as exc:
        return tr("Tool {name} failed: {error}", name=tool_name, error=exc)


def _estimate_messages_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            total += len(c)
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            total += len(fn.get("name", "")) + len(fn.get("arguments", ""))
    return total


def _compact_context_messages(messages: list[dict[str, Any]], max_chars: int, aggressive: bool = False) -> None:
    """Keeps total prompt characters safely within the model's context window (e.g. 32K tokens)
    by shrinking older tool outputs first, while preserving system prompt, user query, and recent findings.
    """
    if _estimate_messages_chars(messages) <= max_chars and not aggressive:
        return

    keep_recent_tools = 2 if aggressive else 4
    snippet_limit = 320 if aggressive else 750

    tool_indices = [
        i
        for i, m in enumerate(messages)
        if m.get("role") == "tool"
        or (m.get("role") == "user" and isinstance(m.get("content"), str) and "<tool_response" in m["content"])
    ]
    compressible = tool_indices[:-keep_recent_tools] if len(tool_indices) > keep_recent_tools else (tool_indices if aggressive else [])

    for idx in compressible:
        content = str(messages[idx].get("content") or "")
        if len(content) > snippet_limit + 100:
            messages[idx]["content"] = (
                content[:snippet_limit]
                + "\n" + tr("... [truncated ({count} characters) to fit the model context]", count=len(content))
            )
        if not aggressive and _estimate_messages_chars(messages) <= max_chars:
            return

    # If still over budget, drop oldest intermediate (assistant tool_call + tool result) blocks
    while _estimate_messages_chars(messages) > max_chars and len(messages) > 6:
        # Find earliest assistant message with tool_calls after index 1
        drop_start = None
        for i in range(2, len(messages) - 4):
            if messages[i].get("role") == "assistant" and messages[i].get("tool_calls"):
                drop_start = i
                break
        if drop_start is None:
            break
        drop_end = drop_start + 1
        while drop_end < len(messages) and messages[drop_end].get("role") == "tool":
            drop_end += 1
        del messages[drop_start:drop_end]


def _is_context_overflow_error(status_code: int, err_body: str) -> bool:
    if status_code != 400:
        return False
    low = err_body.lower()
    return any(k in low for k in ("context", "token", "n_ctx", "exceed", "maximum", "too long", "prompt is too"))


async def _run_final_synthesis(
    *,
    client: httpx.AsyncClient,
    endpoint: str,
    headers: dict[str, str],
    chosen_model: str,
    api_messages: list[dict[str, Any]],
    max_chars_budget: int,
    step_num: int,
    on_event: EventCallback,
) -> str:
    await on_event("status", {"detail": tr("Qwen ({model}) is writing the final report...", model=chosen_model)})
    _compact_context_messages(api_messages, int(max_chars_budget * 0.82), aggressive=True)
    synth_messages = list(api_messages) + [
        {
            "role": "user",
            "content": (
                tr("Tool collection is finished. Do not call any more tools. Using everything already read, write a clear structured answer for the user.")
            ),
        }
    ]
    synth_payload: dict[str, Any] = {
        "model": chosen_model,
        "messages": synth_messages,
        "stream": True,
    }
    synth_buf: list[str] = []
    try:
        resp = await open_stream_with_retry(client, "POST", endpoint, headers=headers, json_body=synth_payload)
    except ApiCallError as exc:
        raise RuntimeError(str(exc)) from exc
    try:
        if resp.status_code >= 400:
            err_body = (await resp.aread()).decode("utf-8", errors="replace")
            raise RuntimeError(tr("Qwen API error while writing the report (HTTP {status}): {body}", status=resp.status_code, body=err_body[:500]))
        async for raw_line in resp.aiter_lines():
            line = raw_line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            r_piece = delta.get("reasoning_content") or delta.get("reasoning")
            if r_piece:
                await on_event("reasoning_chunk", {"delta": r_piece, "step": step_num})
            t_piece = delta.get("content")
            if t_piece:
                synth_buf.append(t_piece)
                await on_event("stream_chunk", {"delta": t_piece, "step": step_num})
    finally:
        closer = getattr(resp, "aclose", None)
        if closer is not None:
            await closer()
    return "".join(synth_buf).strip()


async def run_qwen_agent(
    *,
    base_url: str,
    api_key: str,
    allow_url_fallbacks: bool = True,
    model: str,
    system_prompt: str,
    conversation_messages: list[dict[str, str]],
    project_path: str,
    work_dirs: Optional[list[str]] = None,
    skills_block: str = "",
    permission_mode: str,
    on_event: EventCallback,
    request_approval: ApprovalCallback,
    max_steps: int = 30,
    library_dir: str = "",
    pause_gate: Optional[Callable[[], Awaitable[None]]] = None,
) -> tuple[str, list[str]]:
    status = await fetch_lm_studio_models(base_url, api_key, allow_fallbacks=allow_url_fallbacks)
    chosen_model = model.strip()

    if status.get("online"):
        active_base_url = str(status.get("url") or base_url)
        context_tokens = int(status.get("context_length") or 32768)
        available_models = status.get("models") or []
        if not chosen_model or (allow_url_fallbacks and available_models and chosen_model not in available_models):
            chosen_model = status.get("recommended") or chosen_model
    elif status.get("error_kind") in {"unauthorized", "forbidden", "rate_limited", "unreachable"}:
        raise RuntimeError(str(status.get("error") or status.get("error_kind")))
    elif chosen_model and not allow_url_fallbacks:
        # Some OpenAI-compatible gateways disable /models while supporting /chat/completions.
        # Auth and quota errors are handled above and are not reported as a dead server.
        clean_u = base_url.strip().rstrip("/")
        active_base_url = clean_u if clean_u.endswith("/v1") else clean_u
        context_tokens = 32768
    else:
        raise RuntimeError(
            tr("The model server is unreachable ({url}): {error}. Check that the local server (PolyStrata :8080, Ollama :11434, LM Studio :1234, or your own URL) is running.", url=base_url, error=status.get("error") or tr("no response"))
        )

    input_tokens_budget = max(8000, int(context_tokens * 0.68) - 1800)
    max_chars_budget = input_tokens_budget * 2

    if not chosen_model:
        raise RuntimeError(tr("No active model was found on the server. Set the model name in the agent settings."))

    await on_event("status", {"detail": tr("Model ({model}) is reading the project...", model=chosen_model)})

    mode_label = {
        "read_only": tr("READ ONLY — do not change files and do not run commands."),
        "ask_approval": tr("ASK FIRST — file edits and commands wait for the user."),
        "auto_edit": tr("AUTO EDIT — file edits run immediately, terminal commands still ask."),
        "full_auto": tr("FULL AUTO — every tool is allowed without asking."),
    }.get(permission_mode, permission_mode)

    effective_dirs = [d for d in (work_dirs or []) if Path(d).is_dir()] or [project_path]
    dirs_formatted = "\n".join(f"  - {d}" for d in effective_dirs)

    full_sys_prompt = (
        f"{system_prompt}\n\n"
        + tr("Primary working folder: {path}", path=effective_dirs[0]) + "\n"
        + tr("Allowed working folders (stay inside them):") + "\n" + dirs_formatted + "\n"
        + tr("Permission mode: {mode}", mode=mode_label) + "\n"
        + (f"\n{skills_block}\n\n" if skills_block else "")
        + tr("Use list_files, read_file, and search_code for folders, file reads, and code search. They accept relative and absolute paths and do not need a PowerShell approval. Use run_powershell only to run tests, a build, or git.")
    )

    api_messages: list[dict[str, Any]] = [{"role": "system", "content": full_sys_prompt}]
    api_messages.extend(conversation_messages)

    headers = openai_auth_headers(api_key, json_body=True)

    endpoint = active_base_url.rstrip("/") + "/chat/completions"
    final_answer_parts: list[str] = []
    executed_tools_log: list[str] = []
    use_native_tools = True

    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)) as client:
        for step in range(1, max_steps + 1):
            if pause_gate is not None:
                await pause_gate()
            _compact_context_messages(api_messages, max_chars_budget)
            await on_event("status", {"detail": tr("Qwen ({model}) · step {step}/{total}...", model=chosen_model, step=step, total=max_steps)})
            payload: dict[str, Any] = {
                "model": chosen_model,
                "messages": api_messages,
                "stream": True,
            }
            if use_native_tools:
                payload["tools"] = translate_descriptions(QWEN_TOOLS)
                payload["tool_choice"] = "auto"

            content_buf: list[str] = []
            reasoning_buf: list[str] = []
            tool_calls_acc: dict[int, dict[str, str]] = {}

            try:
                resp = await open_stream_with_retry(client, "POST", endpoint, headers=headers, json_body=payload)
                try:
                    if resp.status_code >= 400:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        if _is_context_overflow_error(resp.status_code, err_body):
                            await on_event(
                                "status",
                                {"detail": tr("Context limit reached — shrinking the buffer and writing the report...")},
                            )
                            synth_text = await _run_final_synthesis(
                                client=client,
                                endpoint=endpoint,
                                headers=headers,
                                chosen_model=chosen_model,
                                api_messages=api_messages,
                                max_chars_budget=max_chars_budget,
                                step_num=step,
                                on_event=on_event,
                            )
                            if synth_text:
                                final_answer_parts.append(synth_text)
                            break

                        if step == 1 and use_native_tools and ("tool" in err_body.lower() or "function" in err_body.lower()):
                            use_native_tools = False
                            api_messages[0]["content"] += (
                                tr("\nTo call a tool, use this format:\n")
                                + '<tool_call>{"name": "list_files", "arguments": {"path": "."}}</tool_call>'
                            )
                            continue

                        raise RuntimeError(tr("Qwen API error (HTTP {status}): {body}", status=resp.status_code, body=err_body[:500]))

                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":") or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        usage = chunk.get("usage") if isinstance(chunk.get("usage"), dict) else None
                        if usage and (usage.get("prompt_tokens") is not None or usage.get("completion_tokens") is not None or usage.get("cost") is not None):
                            await on_event(
                                "usage",
                                {
                                    "tokens_in": usage.get("prompt_tokens"),
                                    "tokens_out": usage.get("completion_tokens"),
                                    "cost": usage.get("cost"),
                                },
                            )
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        reasoning_piece = delta.get("reasoning_content") or delta.get("reasoning")
                        if reasoning_piece:
                            reasoning_buf.append(reasoning_piece)
                            await on_event("reasoning_chunk", {"delta": reasoning_piece, "step": step})

                        text_piece = delta.get("content")
                        if text_piece:
                            content_buf.append(text_piece)
                            await on_event("stream_chunk", {"delta": text_piece, "step": step})

                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            entry = tool_calls_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                            if tc.get("id"):
                                entry["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                entry["name"] += fn["name"]
                            if fn.get("arguments"):
                                entry["arguments"] += fn["arguments"]
                finally:
                    closer = getattr(resp, "aclose", None)
                    if closer is not None:
                        await closer()
            except ApiCallError as exc:
                raise RuntimeError(str(exc)) from exc
            except httpx.ConnectError as exc:
                raise RuntimeError(
                    tr(
                        "Could not connect to {url}. The connection was refused or the host is down. Check the API URL and that the server is running.",
                        url=active_base_url,
                    )
                ) from exc

            step_text = "".join(content_buf).strip()
            parsed_calls: list[dict[str, Any]] = []

            if tool_calls_acc:
                for idx in sorted(tool_calls_acc):
                    raw_tc = tool_calls_acc[idx]
                    try:
                        parsed_args = json.loads(raw_tc["arguments"]) if raw_tc["arguments"].strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {}
                    parsed_calls.append(
                        {
                            "id": raw_tc["id"] or f"call_{step}_{idx}",
                            "name": raw_tc["name"],
                            "arguments": parsed_args if isinstance(parsed_args, dict) else {},
                        }
                    )
            elif "<tool_call>" in step_text:
                parsed_calls = parse_fallback_tool_calls(step_text)

            if not parsed_calls:
                if step_text:
                    final_answer_parts.append(step_text)
                break

            # Record assistant turn + execute tools
            if tool_calls_acc:
                api_messages.append(
                    {
                        "role": "assistant",
                        "content": step_text or None,
                        "tool_calls": [
                            {
                                "id": c["id"],
                                "type": "function",
                                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)},
                            }
                            for c in parsed_calls
                        ],
                    }
                )
            else:
                api_messages.append({"role": "assistant", "content": step_text})

            for call in parsed_calls:
                t_name = call["name"]
                t_args = call["arguments"]
                arg_summary = json.dumps(t_args, ensure_ascii=False)[:140]
                executed_tools_log.append(f"{t_name}({arg_summary})")
                await on_event(
                    "tool_call",
                    {"tool": t_name, "arguments": t_args, "step": step},
                )
                result_text = await execute_qwen_tool(
                    tool_name=t_name,
                    args=t_args,
                    project_path=project_path,
                    permission_mode=permission_mode,
                    request_approval=request_approval,
                    allowed_dirs=effective_dirs,
                    library_dir=library_dir,
                )
                await on_event(
                    "tool_result",
                    {"tool": t_name, "preview": result_text[:500], "step": step},
                )
                if tool_calls_acc:
                    api_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "name": t_name,
                            "content": result_text,
                        }
                    )
                else:
                    api_messages.append(
                        {
                            "role": "user",
                            "content": f"<tool_response name=\"{t_name}\">\n{result_text}\n</tool_response>",
                        }
                    )
        else:
            synth_text = await _run_final_synthesis(
                client=client,
                endpoint=endpoint,
                headers=headers,
                chosen_model=chosen_model,
                api_messages=api_messages,
                max_chars_budget=max_chars_budget,
                step_num=max_steps + 1,
                on_event=on_event,
            )
            if synth_text:
                final_answer_parts.append(synth_text)
            final_answer_parts.append("\n\n*(step-limit) " + tr("A final report was written after {steps} tool steps.", steps=max_steps))

    return ("\n\n".join(p for p in final_answer_parts if p).strip() or tr("Task finished."), executed_tools_log)
