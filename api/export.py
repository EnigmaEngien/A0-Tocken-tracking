from __future__ import annotations

from flask import Request, Response
from helpers.api import ApiHandler
from usr.plugins.token_tracking.helpers import store


class Export(ApiHandler):
    async def process(self, input: dict, request: Request) -> Response | dict:
        try:
            if not isinstance(input, dict):
                raise ValueError("A JSON object is required")
            filters = input.get("filters") if isinstance(input.get("filters"), dict) else input
            output_format = str(input.get("format") or "csv").lower()
            payload, mimetype, filename = store.export_events(filters, output_format)
            return Response(payload, mimetype=mimetype, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
        except (TypeError, ValueError) as error:
            return {"ok": False, "error": str(error)}
        except Exception as error:
            print(f"[token_tracking] Export failed: {type(error).__name__}: {error}")
            return {"ok": False, "error": "Token usage could not be exported"}
