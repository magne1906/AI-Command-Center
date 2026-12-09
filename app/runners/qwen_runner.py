from __future__ import annotations

import asyncio
import difflib
import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import httpx

from ..git_tools import get_git_overview, resolve_safe_path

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
            "description": "Показать список файлов и папок внутри директории проекта.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь от корня проекта (по умолчанию '.')"},
                    "max_depth": {"type": "integer", "description": "Глубина обхода (1..4, по умолчанию 2)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Прочитать содержимое текстового файла проекта по диапазону строк.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь к файлу"},
                    "start_line": {"type": "integer", "description": "Начальная строка (1-based, по умолчанию 1)"},
                    "end_line": {"type": "integer", "description": "Конечная строка (по умолчанию 250)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Найти подстроку или идентификатор во всех текстовых файлах проекта или указанной папки.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Искомая строка"},
                    "file_pattern": {"type": "string", "description": "Glob-фильтр имён файлов, например '*.py' или '*.ts'"},
                    "path": {"type": "string", "description": "Папка для поиска (по умолчанию '.')"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Получить текущий статус и git diff проекта.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Создать новый файл или полностью перезаписать существующий файл в проекте.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь к файлу"},
                    "content": {"type": "string", "description": "Полное новое содержимое файла"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_in_file",
            "description": "Точечно заменить фрагмент old_text на new_text в существующем файле.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь к файлу"},
                    "old_text": {"type": "string", "description": "Точный исходный фрагмент текста"},
                    "new_text": {"type": "string", "description": "Новый фрагмент текста"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_powershell",
            "description": "Выполнить команду Windows PowerShell в корне проекта (тесты, сборка, линтер).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Команда PowerShell для выполнения"},
                },
                "required": ["command"],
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


async def _probe_openai_models(base_url: str, api_key: str) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(timeout=4.0) as client:
        resp = await client.get(url, headers=headers)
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


async def fetch_lm_studio_models(
    base_url: str,
    api_key: str = "local",
    allow_fallbacks: bool = True,
) -> dict[str, Any]:
    clean = base_url.strip().rstrip("/")
    candidates = [clean]
    if not clean.endswith("/v1"):
        candidates.append(clean + "/v1")

    if allow_fallbacks:
        for fallback in ("http://127.0.0.1:8080/v1", "http://127.0.0.1:11434/v1", "http://127.0.0.1:1234/v1"):
            if fallback not in candidates:
                candidates.append(fallback)

    last_err = ""
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return await _probe_openai_models(candidate, api_key)
        except Exception as exc:
            if not last_err:
                last_err = str(exc)

    return {
        "online": False,
        "url": base_url,
        "models": [],
        "recommended": "",
        "error": last_err,
    }


def _resolve_read_path(project_path: str, raw_path: str) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p.resolve()
    return (Path(project_path).resolve() / raw_path).resolve()


def _exec_list_files(project_path: str, args: dict[str, Any]) -> str:
    rel = str(args.get("path", ".") or ".")
    max_depth = max(1, min(4, int(args.get("max_depth", 2) or 2)))
    target = _resolve_read_path(project_path, rel)
    root = target if Path(rel).is_absolute() and target.is_dir() else Path(project_path).resolve()
    if not target.exists():
        return f"Путь не найден: {rel}"
    if target.is_file():
        return f"Файл: {target} ({target.stat().st_size} байт)"

    lines: list[str] = []

    def walk(curr: Path, depth: int) -> None:
        if depth > max_depth or len(lines) >= 250:
            return
        try:
            entries = sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            if entry.name in IGNORED_DIRS:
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
                lines.append("... (список сокращён до 250 элементов)")
                return

    walk(target, 1)
    return "\n".join(lines) if lines else "(папка пуста)"


def _exec_read_file(project_path: str, args: dict[str, Any]) -> str:
    rel = str(args.get("path", ""))
    start = max(1, int(args.get("start_line", 1) or 1))
    end = max(start, min(start + 220, int(args.get("end_line", start + 179) or (start + 179))))
    target = _resolve_read_path(project_path, rel)
    if not target.is_file():
        return f"Файл не найден: {rel}"
    text = target.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    total = len(all_lines)
    chunk = all_lines[start - 1 : end]
    numbered = "\n".join(f"{idx}: {line[:240]}" for idx, line in enumerate(chunk, start=start))
    out = f"Файл: {rel} (строки {start}..{min(end, total)} из {total})\n{numbered}"
    if len(out) > 9000:
        out = out[:9000] + "\n... [фрагмент ограничен 9000 симв. для экономии контекста]"
    return out


def _exec_search_code(project_path: str, args: dict[str, Any]) -> str:
    query = str(args.get("query", "")).strip()
    pattern = str(args.get("file_pattern", "*") or "*")
    search_dir = str(args.get("path", ".") or ".")
    if not query:
        return "Пустой поисковый запрос."
    root = _resolve_read_path(project_path, search_dir)
    if not root.is_dir():
        return f"Папка не найдена: {search_dir}"
    hits: list[str] = []
    q_lower = query.lower()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for fname in filenames:
            if not fnmatch.fnmatch(fname, pattern):
                continue
            fpath = Path(dirpath) / fname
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
                        hits.append("... (показаны первые 80 совпадений)")
                        return "\n".join(hits)
    return "\n".join(hits) if hits else f"Совпадений для '{query}' не найдено."


def _build_diff_preview(old_content: str, new_content: str, rel_path: str) -> str:
    diff = difflib.unified_diff(
        old_content.splitlines(),
        new_content.splitlines(),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
        lineterm="",
    )
    text = "\n".join(diff)
    return text[:6000] if text else "(без текстовых отличий)"


ApprovalCallback = Callable[[str, str, dict[str, Any]], Awaitable[tuple[bool, str]]]
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


async def execute_qwen_tool(
    tool_name: str,
    args: dict[str, Any],
    project_path: str,
    permission_mode: str,
    request_approval: ApprovalCallback,
    allowed_dirs: Optional[list[str]] = None,
) -> str:
    effective_root = allowed_dirs[0] if allowed_dirs else project_path
    try:
        if tool_name == "list_files":
            return await asyncio.to_thread(_exec_list_files, effective_root, args)
        if tool_name == "read_file":
            return await asyncio.to_thread(_exec_read_file, effective_root, args)
        if tool_name == "search_code":
            return await asyncio.to_thread(_exec_search_code, effective_root, args)
        if tool_name == "git_diff":
            info = await asyncio.to_thread(get_git_overview, effective_root)
            if not info.get("is_git"):
                return info.get("error") or "Папка проекта не является Git-репозиторием."
            files_str = "\n".join(f"{f['status']} {f['path']}" for f in info.get("files", []))
            return f"Ветка: {info.get('branch')}\nИзменённые файлы:\n{files_str or '(чисто)'}\n\nDiff:\n{info.get('diff', '')[:12000]}"

        if tool_name == "write_file":
            if permission_mode == "read_only":
                return "ОШИБКА ДОСТУПА: Карточка в режиме 'Только чтение / Архитектор'. Запись файлов запрещена."
            rel = str(args.get("path", ""))
            new_content = str(args.get("content", ""))
            target = resolve_safe_path(effective_root, rel, allowed_dirs=allowed_dirs)
            old_content = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
            preview = _build_diff_preview(old_content, new_content, rel)

            if permission_mode == "ask_approval":
                action_word = "Перезаписать файл" if target.exists() else "Создать файл"
                approved, note = await request_approval(
                    "write_file",
                    f"{action_word}: {target} ({len(new_content)} симв.)",
                    {"path": str(target), "diff": preview},
                )
                if not approved:
                    return f"Пользователь отклонил запись файла '{rel}'. Комментарий: {note or 'без комментария'}"

            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_content, encoding="utf-8")
            return f"Успешно записан файл {target} ({len(new_content)} символов)."

        if tool_name == "replace_in_file":
            if permission_mode == "read_only":
                return "ОШИБКА ДОСТУПА: Карточка в режиме 'Только чтение / Архитектор'. Редактирование запрещено."
            rel = str(args.get("path", ""))
            old_text = str(args.get("old_text", ""))
            new_text = str(args.get("new_text", ""))
            target = resolve_safe_path(effective_root, rel, allowed_dirs=allowed_dirs)
            if not target.is_file():
                return f"Файл не найден: {rel}"
            current = target.read_text(encoding="utf-8", errors="replace")
            if old_text not in current:
                return f"Фрагмент old_text не найден в файле {rel}. Прочитайте актуальное содержимое через read_file."
            updated = current.replace(old_text, new_text, 1)
            preview = _build_diff_preview(current, updated, rel)

            if permission_mode == "ask_approval":
                approved, note = await request_approval(
                    "replace_in_file",
                    f"Изменить файл: {target}",
                    {"path": str(target), "diff": preview},
                )
                if not approved:
                    return f"Пользователь отклонил правку '{rel}'. Комментарий: {note or 'без комментария'}"

            target.write_text(updated, encoding="utf-8")
            return f"Правка успешно применена к файлу {target}."

        if tool_name == "run_powershell":
            if permission_mode == "read_only":
                return "ОШИБКА ДОСТУПА: В режиме 'Только чтение / Архитектор' запуск команд запрещён."
            command = str(args.get("command", "")).strip()
            if not command:
                return "Пустая команда."

            if permission_mode in ("ask_approval", "auto_edit"):
                approved, note = await request_approval(
                    "run_powershell",
                    f"Выполнить PowerShell в {effective_root}: {command[:110]}",
                    {"command": command, "cwd": effective_root},
                )
                if not approved:
                    return f"Пользователь отклонил выполнение команды. Комментарий: {note or 'без комментария'}"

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

        return f"Неизвестный инструмент: {tool_name}"
    except Exception as exc:
        return f"Ошибка выполнения инструмента {tool_name}: {exc}"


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
                + f"\n... [сокращено ({len(content)} симв.) для удержания в окне контекста модели]"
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
    await on_event("status", {"detail": f"Qwen ({chosen_model}) формирует итоговый отчёт по собранным данным..."})
    _compact_context_messages(api_messages, int(max_chars_budget * 0.82), aggressive=True)
    synth_messages = list(api_messages) + [
        {
            "role": "user",
            "content": (
                "Инструментальный сбор данных завершён. Не вызывай больше инструменты — "
                "на основе всей уже прочитанной информации составь подробный, структурированный итоговый ответ пользователю."
            ),
        }
    ]
    synth_payload: dict[str, Any] = {
        "model": chosen_model,
        "messages": synth_messages,
        "stream": True,
    }
    synth_buf: list[str] = []
    async with client.stream("POST", endpoint, headers=headers, json=synth_payload) as resp:
        if resp.status_code >= 400:
            err_body = (await resp.aread()).decode("utf-8", errors="replace")
            raise RuntimeError(f"Ошибка Qwen API при формировании отчёта (HTTP {resp.status_code}): {err_body[:500]}")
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
) -> tuple[str, list[str]]:
    status = await fetch_lm_studio_models(base_url, api_key, allow_fallbacks=allow_url_fallbacks)
    chosen_model = model.strip()

    if status.get("online"):
        active_base_url = str(status.get("url") or base_url)
        context_tokens = int(status.get("context_length") or 32768)
        available_models = status.get("models") or []
        if not chosen_model or (allow_url_fallbacks and available_models and chosen_model not in available_models):
            chosen_model = status.get("recommended") or chosen_model
    elif chosen_model and not allow_url_fallbacks:
        # Some OpenAI-compatible gateways disable /models while supporting /chat/completions
        clean_u = base_url.strip().rstrip("/")
        active_base_url = clean_u if clean_u.endswith("/v1") else clean_u
        context_tokens = 32768
    else:
        raise RuntimeError(
            f"Сервер ИИ недоступен ({base_url}): {status.get('error') or 'нет ответа'}. "
            "Проверьте, что локальный сервер (PolyStrata :8080, Ollama :11434, LM Studio :1234 или свой URL) запущен."
        )

    input_tokens_budget = max(8000, int(context_tokens * 0.68) - 1800)
    max_chars_budget = input_tokens_budget * 2

    if not chosen_model:
        raise RuntimeError("На сервере ИИ не найдена активная модель. Укажите имя модели в настройках агента.")

    await on_event("status", {"detail": f"Модель ({chosen_model}) анализирует проект..."})

    mode_label = {
        "read_only": "ТОЛЬКО ЧТЕНИЕ (Архитектор/Ревьюер) — не изменяй файлы и не запускай команды.",
        "ask_approval": "С ПОДТВЕРЖДЕНИЕМ — правки файлов и команды проходят подтверждение пользователя.",
        "auto_edit": "АВТО-ПРАВКИ — редактирование файлов разрешено сразу, команды терминала требуют подтверждения.",
        "full_auto": "ПОЛНЫЙ АВТОПИЛОТ — все инструменты разрешены автоматически.",
    }.get(permission_mode, permission_mode)

    effective_dirs = [d for d in (work_dirs or []) if Path(d).is_dir()] or [project_path]
    dirs_formatted = "\n".join(f"  - {d}" for d in effective_dirs)

    full_sys_prompt = (
        f"{system_prompt}\n\n"
        f"Основная рабочая папка: {effective_dirs[0]}\n"
        f"Разрешённые рабочие папки (работай именно в них):\n{dirs_formatted}\n"
        f"Режим разрешений: {mode_label}\n"
        + (f"\n{skills_block}\n\n" if skills_block else "")
        + "ВАЖНО: Для обхода папок, чтения файлов и поиска по коду ВСЕГДА используй быстрые встроенные инструменты "
        "`list_files`, `read_file` и `search_code` (они поддерживают как относительные, так и абсолютные пути и НЕ требуют "
        "подтверждения PowerShell!). Используй `run_powershell` только когда действительно нужно запустить тесты, сборку или git."
    )

    api_messages: list[dict[str, Any]] = [{"role": "system", "content": full_sys_prompt}]
    api_messages.extend(conversation_messages)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    endpoint = active_base_url.rstrip("/") + "/chat/completions"
    final_answer_parts: list[str] = []
    executed_tools_log: list[str] = []
    use_native_tools = True

    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)) as client:
        for step in range(1, max_steps + 1):
            _compact_context_messages(api_messages, max_chars_budget)
            await on_event("status", {"detail": f"Qwen ({chosen_model}) · шаг {step}/{max_steps}..."})
            payload: dict[str, Any] = {
                "model": chosen_model,
                "messages": api_messages,
                "stream": True,
            }
            if use_native_tools:
                payload["tools"] = QWEN_TOOLS
                payload["tool_choice"] = "auto"

            content_buf: list[str] = []
            reasoning_buf: list[str] = []
            tool_calls_acc: dict[int, dict[str, str]] = {}

            try:
                async with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        if _is_context_overflow_error(resp.status_code, err_body):
                            await on_event(
                                "status",
                                {"detail": "Достигнут предел контекста 32K — сжатие буфера и формирование отчёта..."},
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
                                "\nДля вызова инструмента используй формат:\n"
                                '<tool_call>{"name": "list_files", "arguments": {"path": "."}}</tool_call>'
                            )
                            continue

                        raise RuntimeError(f"Ошибка Qwen API (HTTP {resp.status_code}): {err_body[:500]}")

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
            except httpx.ConnectError as exc:
                raise RuntimeError(f"Не удалось подключиться к серверу Qwen ({active_base_url}): {exc}") from exc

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
            final_answer_parts.append(f"\n\n*(Итоговый отчёт сформирован после {max_steps} инструментальных шагов.)*")

    return ("\n\n".join(p for p in final_answer_parts if p).strip() or "Задача выполнена.", executed_tools_log)
