from __future__ import annotations

from typing import Any

from flask import Request
from helpers.api import ApiHandler
from usr.plugins.token_tracking.helpers import store


class Usage(ApiHandler):
    async def process(self, input: dict, request: Request) -> dict:
        try:
            if not isinstance(input, dict):
                raise ValueError("A JSON object is required")
            action = str(input.get("action") or "today")
            filters = input.get("filters") if isinstance(input.get("filters"), dict) else input
            if action == "today":
                return store.today(str(input.get("timezone") or "UTC"))
            if action == "dashboard":
                return _with_live_names(store.dashboard(filters))
            if action == "heatmap":
                return store.heatmap(int(input.get("year")), str(input.get("timezone") or "UTC"), filters)
            raise ValueError("Unknown usage action")
        except (TypeError, ValueError) as error:
            return {"ok": False, "error": str(error)}
        except Exception as error:
            print(f"[token_tracking] Usage query failed: {type(error).__name__}: {error}")
            return {"ok": False, "error": "Token usage could not be loaded"}


def _with_live_names(data: dict[str, Any]) -> dict[str, Any]:
    try:
        from agent import AgentContext
        contexts = {context.id: context for context in AgentContext.all()}
        for project in data.get("projects", []):
            for chat in project.get("chats", []):
                context = contexts.get(chat.get("context_id"))
                if context is not None and context.name:
                    chat["context_name"] = context.name
    except Exception:
        pass
    return data
