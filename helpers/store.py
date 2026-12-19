from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from helpers import files

DB_PATH = files.get_abs_path("usr", "token_tracking", "usage.sqlite3")
SCHEMA_VERSION = 2
METRICS = "COUNT(*) AS calls, COALESCE(SUM(uncached_input_tokens), 0) AS input_tokens, COALESCE(SUM(output_tokens), 0) AS output_tokens, COALESCE(SUM(cached_tokens), 0) AS cached_tokens, COALESCE(SUM(COALESCE(uncached_input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS total_tokens, COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS processed_tokens, COALESCE(SUM(accuracy = 'exact'), 0) AS exact_calls, COALESCE(SUM(accuracy = 'estimated'), 0) AS estimated_calls, COALESCE(SUM(accuracy = 'unavailable'), 0) AS unavailable_calls"

CACHE_INCLUDED_PROVIDERS = {"openai", "azure", "azure_openai", "openrouter", "nvidia_nim"}
_lock = threading.RLock()


def connect(path: str | None = None) -> sqlite3.Connection:
    db_path = path or DB_PATH
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS usage_events (
            event_id TEXT PRIMARY KEY,
            occurred_at TEXT NOT NULL,
            context_id TEXT NOT NULL,
            context_name TEXT NOT NULL DEFAULT '',
            project_name TEXT NOT NULL DEFAULT '',
            project_title TEXT NOT NULL DEFAULT '',
            context_type TEXT NOT NULL DEFAULT '',
            agent_number INTEGER NOT NULL DEFAULT 0,
            agent_profile TEXT NOT NULL DEFAULT '',
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            call_type TEXT NOT NULL,
            accuracy TEXT NOT NULL CHECK(accuracy IN ('exact', 'estimated', 'unavailable')),
            input_tokens INTEGER,
            output_tokens INTEGER,
            cached_tokens INTEGER NOT NULL DEFAULT 0,
            cache_included INTEGER NOT NULL DEFAULT 0,
            uncached_input_tokens INTEGER,
            input_estimated INTEGER NOT NULL DEFAULT 0,
            output_estimated INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_usage_occurred ON usage_events(occurred_at);
        CREATE INDEX IF NOT EXISTS idx_usage_context ON usage_events(context_id, occurred_at);
        CREATE INDEX IF NOT EXISTS idx_usage_project ON usage_events(project_name, occurred_at);
        CREATE INDEX IF NOT EXISTS idx_usage_provider_model ON usage_events(provider, model);
        INSERT OR IGNORE INTO schema_meta(key, value) VALUES ('version', '1');
        """
    )
    with _lock:
        _migrate(connection)
    return connection


def _migrate(connection: sqlite3.Connection) -> None:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(usage_events)")}
    if "cache_included" not in columns:
        connection.execute("ALTER TABLE usage_events ADD COLUMN cache_included INTEGER NOT NULL DEFAULT 0")
        connection.execute(
            "UPDATE usage_events SET cache_included = 1 WHERE cached_tokens > 0 AND provider IN ('openai', 'azure', 'azure_openai', 'openrouter', 'nvidia_nim')"
        )
    if "uncached_input_tokens" not in columns:
        connection.execute("ALTER TABLE usage_events ADD COLUMN uncached_input_tokens INTEGER")
    connection.execute(
        """UPDATE usage_events SET uncached_input_tokens =
            CASE
                WHEN input_tokens IS NULL THEN NULL
                WHEN cache_included = 1 THEN MAX(input_tokens - cached_tokens, 0)
                ELSE input_tokens
            END
        WHERE uncached_input_tokens IS NULL AND input_tokens IS NOT NULL"""
    )
    connection.execute(
        "INSERT INTO schema_meta(key, value) VALUES ('version', '2') ON CONFLICT(key) DO UPDATE SET value = excluded.value"
    )


def initialize(path: str | None = None) -> None:
    with _lock, connect(path) as connection:
        connection.execute("PRAGMA user_version = 2")


def record_event(event: dict[str, Any], path: str | None = None) -> bool:
    accuracy = event.get("accuracy")
    if accuracy not in {"exact", "estimated", "unavailable"}:
        raise ValueError("Invalid usage accuracy")
    input_tokens = _optional_count(event.get("input_tokens"))
    output_tokens = _optional_count(event.get("output_tokens"))
    if accuracy == "unavailable":
        input_tokens = output_tokens = None
    provider = _text(event.get("provider"))
    cached_tokens = _count(event.get("cached_tokens"))
    cache_included = bool(event.get(
        "cache_included",
        provider in CACHE_INCLUDED_PROVIDERS and cached_tokens > 0,
    ))
    uncached_input = (
        None
        if input_tokens is None
        else max(input_tokens - cached_tokens, 0)
        if cache_included
        else input_tokens
    )
    occurred_at = _utc_iso(event.get("occurred_at"))
    values = (
        str(event.get("event_id") or uuid.uuid4()),
        occurred_at,
        _text(event.get("context_id")) or "unknown",
        _text(event.get("context_name")),
        _text(event.get("project_name")),
        _text(event.get("project_title")),
        _text(event.get("context_type")),
        max(_integer(event.get("agent_number")), 0),
        _text(event.get("agent_profile")),
        provider,
        _text(event.get("model")),
        _text(event.get("call_type")) or "chat",
        accuracy,
        input_tokens,
        output_tokens,
        cached_tokens,
        int(cache_included),
        uncached_input,
        int(bool(event.get("input_estimated"))),
        int(bool(event.get("output_estimated"))),
        datetime.now(timezone.utc).isoformat(),
    )
    with _lock, connect(path) as connection:
        cursor = connection.execute(
            """INSERT OR IGNORE INTO usage_events(
                event_id, occurred_at, context_id, context_name, project_name,
                project_title, context_type, agent_number, agent_profile,
                provider, model, call_type, accuracy, input_tokens, output_tokens,
                cached_tokens, cache_included, uncached_input_tokens,
                input_estimated, output_estimated, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            values,
        )
        return cursor.rowcount == 1


def resolve_timezone(value: str | None):
    candidate = str(value or "UTC").strip()
    try:
        return ZoneInfo(candidate), candidate
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc, "UTC"


def range_bounds(
    period: str = "today",
    timezone_name: str = "UTC",
    start: str | None = None,
    end: str | None = None,
    selected_date: str | None = None,
) -> tuple[datetime, datetime, dict[str, Any]]:
    tz, resolved_timezone = resolve_timezone(timezone_name)
    now = datetime.now(tz)
    today = now.date()
    if selected_date:
        selected = _parse_date(selected_date, "selected_date")
        start_date = end_date = selected
        period = "day"
    elif period == "custom":
        start_date = _parse_date(start, "start")
        end_date = _parse_date(end, "end")
    elif period == "7d":
        start_date, end_date = today - timedelta(days=6), today
    elif period == "30d":
        start_date, end_date = today - timedelta(days=29), today
    elif period == "month":
        start_date, end_date = today.replace(day=1), today
    elif period == "all":
        start_date, end_date = date(1970, 1, 1), today
    else:
        period = "today"
        start_date = end_date = today
    if start_date > end_date:
        raise ValueError("start must not be after end")
    if period != "all" and (end_date - start_date).days > 3660:
        raise ValueError("Date range is limited to ten years")
    start_local = datetime.combine(start_date, time.min, tzinfo=tz)
    end_local = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), {
        "period": period,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "timezone": resolved_timezone,
        "today": today.isoformat(),
    }


def dashboard(filters: dict[str, Any], path: str | None = None) -> dict[str, Any]:
    start, end, normalized = _bounds_from_filters(filters)
    where, parameters = _where(start, end, filters)
    with connect(path) as connection:
        summary = _row_dict(
            connection.execute(f"SELECT {METRICS} FROM usage_events {where}", parameters).fetchone()
        )
        previous_start = start - (end - start)
        previous_where, previous_parameters = _where(previous_start, start, filters)
        previous = _row_dict(
            connection.execute(f"SELECT {METRICS} FROM usage_events {previous_where}", previous_parameters).fetchone()
        )
        projects = [
            _project_row(row, connection, where, parameters)
            for row in connection.execute(
                f"""SELECT project_name, MAX(project_title) AS project_title, {METRICS},
                    COUNT(DISTINCT context_id) AS chat_count, MAX(occurred_at) AS last_activity
                    FROM usage_events {where} GROUP BY project_name
                    ORDER BY total_tokens DESC, project_name""",
                parameters,
            )
        ]
        providers = [_row_dict(row) for row in connection.execute(
            f"SELECT provider, model, {METRICS} FROM usage_events {where} GROUP BY provider, model ORDER BY total_tokens DESC",
            parameters,
        )]
        available_filters = {
            "providers": [row[0] for row in connection.execute("SELECT DISTINCT provider FROM usage_events ORDER BY provider")],
            "models": [row[0] for row in connection.execute("SELECT DISTINCT model FROM usage_events ORDER BY MODEL")],
        }
        years = [row[0] for row in connection.execute("SELECT DISTINCT substr(occurred_at, 1, 4) FROM usage_events ORDER BY 1 DESC")]
    return {
        "ok": True,
        "range": normalized,
        "summary": summary,
        "previous_summary": previous,
        "projects": projects,
        "breakdown": providers,
        "filters": available_filters,
        "years": years,
        "database": {"events_persisted": True, "content_stored": False},
    }


def today(timezone_name: str = "UTC", path: str | None = None) -> dict[str, Any]:
    data = dashboard({"period": "today", "timezone": timezone_name}, path)
    yesterday = dashboard({"period": "custom", "timezone": timezone_name, "start": _shift_date(data["range"]["today"], -1), "end": _shift_date(data["range"]["today"], -1)}, path)
    return {"ok": True, "range": data["range"], "summary": data["summary"], "yesterday": yesterday["summary"]}


def heatmap(year: int, timezone_name: str, filters: dict[str, Any], path: str | None = None) -> dict[str, Any]:
    if year < 1970 or year > 9998:
        raise ValueError("Invalid year")
    tz, resolved_timezone = resolve_timezone(timezone_name)
    start = datetime(year, 1, 1, tzinfo=tz).astimezone(timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=tz).astimezone(timezone.utc)
    query_filters = dict(filters)
    query_filters.pop("selected_date", None)
    where, parameters = _where(start, end, query_filters)
    with connect(path) as connection:
        rows = connection.execute(
            f"SELECT occurred_at, input_tokens, uncached_input_tokens, output_tokens, accuracy, model FROM usage_events {where}",
            parameters,
        )
        days: dict[str, dict[str, int]] = {}
        models_acc: dict[str, dict[str, int]] = {}
        for row in rows:
            local_day = datetime.fromisoformat(row["occurred_at"]).astimezone(tz).date().isoformat()
            item = days.setdefault(local_day, {"date": local_day, "calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "processed_tokens": 0, "exact_calls": 0, "estimated_calls": 0, "unavailable_calls": 0})
            item["calls"] += 1
            item[f"{row['accuracy']}_calls"] += 1
            processed_input = row["input_tokens"] or 0
            uncached_input = row["uncached_input_tokens"] or 0
            output_tokens = row["output_tokens"] or 0
            item["input_tokens"] += uncached_input
            item["output_tokens"] += output_tokens
            item["total_tokens"] += uncached_input + output_tokens
            item["processed_tokens"] += processed_input + output_tokens
            model_name = row["model"] or ""
            model_acc = models_acc.setdefault(model_name, {"model": model_name, "calls": 0, "total_tokens": 0})
            model_acc["calls"] += 1
            model_acc["total_tokens"] += uncached_input + output_tokens
    maximum = max((item["total_tokens"] for item in days.values()), default=0)
    for item in days.values():
        item["level"] = intensity(item["total_tokens"], maximum)
    models = sorted(models_acc.values(), key=lambda entry: (-entry["total_tokens"], entry["model"]))
    return {"ok": True, "year": year, "timezone": resolved_timezone, "days": sorted(days.values(), key=lambda item: item["date"]), "maximum": maximum, "models": models}


def export_events(filters: dict[str, Any], output_format: str, path: str | None = None) -> tuple[str, str, str]:
    start, end, normalized = _bounds_from_filters(filters)
    where, parameters = _where(start, end, filters)
    with connect(path) as connection:
        rows = [_row_dict(row) for row in connection.execute(
            f"SELECT * FROM usage_events {where} ORDER BY occurred_at, event_id", parameters
        )]
    safe_start = normalized["start"]
    safe_end = normalized["end"]
    if output_format == "json":
        payload = json.dumps({"plugin": "token_tracking", "schema_version": SCHEMA_VERSION, "range": normalized, "events": rows}, ensure_ascii=False, indent=2)
        return payload, "application/json; charset=utf-8", f"token-usage-{safe_start}-to-{safe_end}.json"
    if output_format != "csv":
        raise ValueError("Export format must be csv or json")
    output = io.StringIO()
    fieldnames = list(rows[0].keys()) if rows else [
        "event_id", "occurred_at", "context_id", "context_name", "project_name",
        "project_title", "context_type", "agent_number", "agent_profile", "provider",
        "model", "call_type", "accuracy", "input_tokens", "output_tokens",
        "cached_tokens", "cache_included", "uncached_input_tokens", "input_estimated", "output_estimated", "created_at",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows([{key: _csv_safe(value) for key, value in row.items()} for row in rows])
    return output.getvalue(), "text/csv; charset=utf-8", f"token-usage-{safe_start}-to-{safe_end}.csv"


def intensity(value: int, maximum: int) -> int:
    if value <= 0 or maximum <= 0:
        return 0
    if value <= maximum * 0.25:
        return 1
    if value <= maximum * 0.50:
        return 2
    if value <= maximum * 0.75:
        return 3
    return 4


def _project_row(row: sqlite3.Row, connection: sqlite3.Connection, where: str, parameters: list[Any]) -> dict[str, Any]:
    result = _row_dict(row)
    chat_where = where + (" AND " if where else "WHERE ") + "project_name = ?"
    result["chats"] = [_row_dict(chat) for chat in connection.execute(
        f"""SELECT context_id, MAX(context_name) AS context_name, MAX(context_type) AS context_type,
            {METRICS}, MAX(occurred_at) AS last_activity FROM usage_events {chat_where}
            GROUP BY context_id ORDER BY total_tokens DESC, context_id""",
        [*parameters, result["project_name"]],
    )]
    return result


def _bounds_from_filters(filters: dict[str, Any]) -> tuple[datetime, datetime, dict[str, Any]]:
    return range_bounds(
        period=str(filters.get("period") or "today"),
        timezone_name=str(filters.get("timezone") or "UTC"),
        start=filters.get("start"),
        end=filters.get("end"),
        selected_date=filters.get("selected_date"),
    )


def _where(start: datetime, end: datetime, filters: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses = ["occurred_at >= ?", "occurred_at < ?"]
    parameters: list[Any] = [start.isoformat(), end.isoformat()]
    if filters.get("provider"):
        clauses.append("provider = ?")
        parameters.append(str(filters["provider"]))
    if filters.get("model"):
        clauses.append("model = ?")
        parameters.append(str(filters["model"]))
    if filters.get("include_background") is False:
        clauses.append("context_type != 'background'")
    return "WHERE " + " AND ".join(clauses), parameters


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def _parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value or ""))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO date") from error


def _shift_date(value: str, days: int) -> str:
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def _utc_iso(value: Any) -> str:
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _count(value: Any) -> int:
    return max(_integer(value), 0)


def _integer(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _optional_count(value: Any) -> int | None:
    if value is None:
        return None
    return _count(value)


def _text(value: Any) -> str:
    return str(value or "").strip()[:512]


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
