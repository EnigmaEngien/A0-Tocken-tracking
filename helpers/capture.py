from __future__ import annotations

import uuid
from typing import Any

from helpers import projects, tokens
from usr.plugins.token_tracking.helpers import notify, store


def capture_modern(agent: Any, data: dict[str, Any]) -> bool:
    if data.get("result") is None:
        return False
    kwargs = data.get("kwargs") if isinstance(data.get("kwargs"), dict) else {}
    result = data.get("result")
    usage = getattr(result, "usage", None)
    if not isinstance(usage, dict):
        usage = {}
    response = getattr(result, "response", "") or ""
    reasoning = getattr(result, "reasoning", "") or ""
    return _record(agent, data, call_type="chat", model=_model(agent, "chat"), messages=kwargs.get("messages") or [], response=response + reasoning, usage=usage)


def capture_legacy(agent: Any, data: dict[str, Any]) -> bool:
    if data.get("exception"):
        return False
    kwargs = data.get("kwargs") if isinstance(data.get("kwargs"), dict) else {}
    result = data.get("result")
    response = result[0] if isinstance(result, (tuple, list)) and result else result
    reasoning = result[1] if isinstance(result, (tuple, list)) and len(result) > 1 else ""
    return _record(agent, data, call_type="legacy_chat", model=_model(agent, "chat"), messages=kwargs.get("messages") or [], response=f"{response or ''}{reasoning or ''}", usage={})


def capture_utility(agent: Any, data: dict[str, Any]) -> bool:
    if data.get("exception"):
        return False
    kwargs = data.get("kwargs") if isinstance(data.get("kwargs"), dict) else {}
    messages = [kwargs.get("system") or "", kwargs.get("message") or ""]
    return _record(agent, data, call_type="utility", model=_model(agent, "utility"), messages=messages, response=data.get("result") or "", usage={})


def capture_safely(callback, agent: Any, data: dict[str, Any] | None) -> None:
    try:
        if agent is not None and isinstance(data, dict):
            callback(agent, data)
    except Exception as error:
        print(f"[token_tracking] Usage capture skipped: {type(error).__name__}: {error}")


def _record(agent: Any, data: dict[str, Any], *, call_type: str, model: Any, messages: Any, response: Any, usage: dict[str, Any]) -> bool:
    event_id = data.get("_token_tracking_event_id")
    if not event_id:
        event_id = uuid.uuid4().hex
        data["_token_tracking_event_id"] = event_id
    input_value, input_exact = _usage_input(usage)
    output_value, output_exact = _usage_output(usage)
    if data.get("exception"):
        if not (input_exact and output_exact):
            return False
        accuracy = "exact"
    else:
        if input_value is None:
            input_value = tokens.approximate_prompt_tokens(_message_text(messages))
        if output_value is None:
            output_value = tokens.approximate_prompt_tokens(_message_text(response))
        accuracy = "exact" if input_exact and output_exact else "estimated"
    context = getattr(agent, "context", None)
    project_name = ""
    project_title = ""
    if context is not None:
        project_name = projects.get_context_project_name(context) or ""
        if project_name:
            try:
                project_title = str(projects.load_basic_project_data(project_name).get("title") or project_name)
            except Exception:
                project_title = project_name
    context_type = getattr(getattr(context, "type", None), "value", "")
    config = getattr(agent, "config", None)
    provider, model_name = _model_names(model)
    recorded = store.record_event({
        "event_id": event_id,
        "context_id": getattr(context, "id", "unknown"),
        "context_name": getattr(context, "name", "") or "",
        "project_name": project_name,
        "project_title": project_title,
        "context_type": context_type,
        "agent_number": getattr(agent, "number", 0),
        "agent_profile": getattr(config, "profile", "") or "",
        "provider": provider,
        "model": model_name,
        "call_type": call_type,
        "accuracy": accuracy,
        "input_tokens": input_value,
        "output_tokens": output_value,
        "cached_tokens": _cached_tokens(usage),
        "input_estimated": not input_exact,
        "output_estimated": not output_exact,
    })
    if recorded:
        notify.changed()
    return recorded


def _usage_input(usage: dict[str, Any]) -> tuple[int | None, bool]:
    return _first_count(usage, "input_tokens", "prompt_tokens")


def _usage_output(usage: dict[str, Any]) -> tuple[int | None, bool]:
    return _first_count(usage, "output_tokens", "completion_tokens")


def _cached_tokens(usage: dict[str, Any]) -> int:
    def as_dict(value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        for method in ("model_dump", "dict"):
            dump = getattr(value, method, None)
            if callable(dump):
                try:
                    dumped = dump()
                    if isinstance(dumped, dict):
                        return dumped
                except Exception:
                    continue
        return {}

    details: dict[str, Any] = {}
    for key in ("prompt_tokens_details", "input_tokens_details"):
        details.update(as_dict(usage.get(key)))
    for source, key in ((details, "cached_tokens"), (details, "cache_read_tokens"), (usage, "cache_read_input_tokens"), (usage, "cached_tokens")):
        value, found = _first_count(source, key)
        if found:
            return value or 0
    return 0


def _first_count(source: dict[str, Any], *keys: str) -> tuple[int | None, bool]:
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return max(int(value), 0), True
        except (TypeError, ValueError):
            continue
    return None, False


def _model(agent: Any, kind: str) -> Any:
    try:
        getter = getattr(agent, f"get_{kind}_model", None)
        return getter() if callable(getter) else None
    except Exception:
        return None


def _model_names(model: Any) -> tuple[str, str]:
    if model is None:
        return "", ""
    provider = str(getattr(model, "provider", "") or "")
    name = str(getattr(model, "model_name", "") or getattr(model, "model", "") or "")
    if not provider and "/" in name:
        provider = name.split("/", 1)[0]
    return provider, name


def _message_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, dict):
        if "content" in value:
            return _message_text(value["content"])
        if value.get("type") in {"text", "input_text", "output_text"} and "text" in value:
            return _message_text(value["text"])
        return " ".join(_message_text(item) for item in value.values() if isinstance(item, (dict, list, tuple)))
    if isinstance(value, (list, tuple)):
        return "\n".join(_message_text(item) for item in value)
    content = getattr(value, "content", None)
    if content is not None:
        return _message_text(content)
    return str(value)
