"""Browser-language translations. Source strings in the program are English."""

from __future__ import annotations

import json
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Optional

from .config import STATIC_DIR
from .presets import DEFAULT_AGENTS, DEFAULT_SKILLS

SUPPORTED = ("en", "uk", "ru", "es", "pt")
current_lang: ContextVar[str] = ContextVar("aicc_lang", default="en")



def resolve_lang(accept_language: str = "", explicit: str = "") -> str:
    """Pick en, uk, ru, es, or pt. Anything else stays English."""
    for raw in (explicit,):
        code = _code(raw)
        if code:
            return code
    for part in (accept_language or "").split(","):
        code = _code(part.split(";", 1)[0])
        if code:
            return code
    return "en"


def _code(raw: str) -> str:
    token = (raw or "").strip().lower().replace("_", "-")
    if not token:
        return ""
    primary = token.split("-", 1)[0]
    if primary == "ua":
        primary = "uk"
    return primary if primary in SUPPORTED else ""


@lru_cache(maxsize=8)
def load_pack(lang: str) -> dict[str, Any]:
    if lang not in SUPPORTED or lang == "en":
        return {}
    path = STATIC_DIR / "locales" / f"{lang}.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def translate_descriptions(value: Any) -> Any:
    """Translate description fields in a tool schema. Other strings stay as written."""
    if isinstance(value, list):
        return [translate_descriptions(item) for item in value]
    if isinstance(value, dict):
        copied: dict[str, Any] = {}
        for key, item in value.items():
            if key == "description" and isinstance(item, str):
                copied[key] = tr(item)
            else:
                copied[key] = translate_descriptions(item)
        return copied
    return value


def tr(message: str, **kwargs: Any) -> str:
    """Translate an English source string for the active request language."""
    lang = current_lang.get()
    text = message
    if lang != "en":
        text = str(load_pack(lang).get("messages", {}).get(message, message))
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return message.format(**kwargs)
    return text


def reply_directive(lang: Optional[str] = None) -> str:
    code = lang or current_lang.get()
    if code == "en":
        return "Reply in English."
    return str(load_pack(code).get("reply_in") or "Reply in English.")


def _norm(value: str) -> str:
    return " ".join((value or "").split())


def _skill_by_id() -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in DEFAULT_SKILLS}


def _agent_by_id() -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in DEFAULT_AGENTS}


def localize_skill(skill: dict[str, Any], lang: Optional[str] = None) -> dict[str, Any]:
    code = lang or current_lang.get()
    pack = load_pack(code).get("skills", {}).get(skill.get("id", ""))
    canon = _skill_by_id().get(skill.get("id", ""))
    if code == "en" or not pack or not canon:
        return skill
    if _norm(skill.get("instructions", "")) != _norm(canon.get("instructions", "")):
        return skill
    copied = dict(skill)
    for key in ("name", "category", "description", "instructions"):
        if pack.get(key):
            copied[key] = pack[key]
    return copied


def localize_agent(agent: dict[str, Any], lang: Optional[str] = None) -> dict[str, Any]:
    code = lang or current_lang.get()
    pack = load_pack(code).get("agents", {}).get(agent.get("id", ""))
    canon = _agent_by_id().get(agent.get("id", ""))
    if code == "en" or not pack or not canon:
        return agent
    copied = dict(agent)
    if pack.get("name") and _norm(agent.get("name", "")) == _norm(canon.get("name", "")):
        copied["name"] = pack["name"]
    if pack.get("system_prompt") and _norm(agent.get("system_prompt", "")) == _norm(canon.get("system_prompt", "")):
        copied["system_prompt"] = pack["system_prompt"]
    return copied


def overlay_for_client(skills: list[dict[str, Any]], agents: list[dict[str, Any]], lang: str) -> dict[str, Any]:
    """Fields the UI may show instead of the English rows. Custom edits are omitted."""
    if lang == "en":
        return {"lang": "en", "messages": {}, "skills": {}, "agents": {}}
    pack = load_pack(lang)
    skill_out: dict[str, Any] = {}
    for skill in skills:
        localized = localize_skill(skill, lang)
        if localized is not skill:
            skill_out[skill["id"]] = {
                "name": localized["name"],
                "category": localized["category"],
                "description": localized["description"],
                "instructions": localized["instructions"],
            }
    agent_out: dict[str, Any] = {}
    for agent in agents:
        localized = localize_agent(agent, lang)
        changed = {}
        if localized.get("name") != agent.get("name"):
            changed["name"] = localized["name"]
        if localized.get("system_prompt") != agent.get("system_prompt"):
            changed["system_prompt"] = localized["system_prompt"]
        if changed:
            agent_out[agent["id"]] = changed
    return {
        "lang": lang,
        "messages": pack.get("messages", {}),
        "skills": skill_out,
        "agents": agent_out,
    }
