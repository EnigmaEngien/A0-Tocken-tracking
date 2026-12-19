from __future__ import annotations

import csv
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from usr.plugins.token_tracking.helpers import store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = str(Path(self.temp.name) / "usage.sqlite3")
        store.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def event(self, event_id, **changes):
        value = {
            "event_id": event_id,
            "occurred_at": "2026-12-18T01:30:00+00:00",
            "context_id": "chat-a",
            "context_name": "Chat A",
            "project_name": "alpha",
            "project_title": "Alpha",
            "context_type": "user",
            "agent_number": 0,
            "agent_profile": "agent0",
            "provider": "openai",
            "model": "openai/test",
            "call_type": "chat",
            "accuracy": "exact",
            "input_tokens": 100,
            "output_tokens": 25,
            "cached_tokens": 40,
        }
        value.update(changes)
        return value

    def test_deduplication_and_hierarchy(self):
        self.assertTrue(store.record_event(self.event("one"), self.database))
        self.assertFalse(store.record_event(self.event("one"), self.database))
        store.record_event(self.event("two", context_id="chat-b", project_name="", project_title="", provider="other", model="other/test", accuracy="estimated", input_tokens=50, output_tokens=10, occurred_at="2026-12-18T12:00:00+00:00"), self.database)
        data = store.dashboard({"period": "custom", "timezone": "America/New_York", "start": "2026-12-17", "end": "2026-12-18"}, self.database)
        self.assertEqual(data["summary"], {"calls": 2, "input_tokens": 110, "output_tokens": 35, "cached_tokens": 80, "total_tokens": 145, "processed_tokens": 185, "exact_calls": 1, "estimated_calls": 1, "unavailable_calls": 0})
        self.assertEqual(len(data["projects"]), 2)
        self.assertEqual(data["projects"][0]["chats"][0]["context_id"], "chat-a")
        self.assertEqual(data["projects"][0]["chat_count"], 1)

    def test_heatmap_uses_local_days_and_intensity(self):
        store.record_event(self.event("early"), self.database)
        store.record_event(self.event("late", input_tokens=400, output_tokens=0, occurred_at="2026-12-18T23:00:00+00:00"), self.database)
        result = store.heatmap(2026, "America/New_York", {}, self.database)
        self.assertEqual([day["date"] for day in result["days"]], ["2026-12-17", "2026-12-18"])
        self.assertEqual([day["level"] for day in result["days"]], [1, 4])
        self.assertEqual(result["maximum"], 360)
        self.assertEqual(result["models"], [{"model": "openai/test", "calls": 2, "total_tokens": 445}])
        self.assertEqual(result["days"][0]["processed_tokens"], 125)
        self.assertEqual(result["days"][1]["processed_tokens"], 400)
        self.assertEqual(store.intensity(100, 400), 1)
        self.assertEqual(store.intensity(101, 400), 2)
        self.assertEqual(store.intensity(200, 400), 2)
        self.assertEqual(store.intensity(201, 400), 3)
        self.assertEqual(store.intensity(300, 400), 3)
        self.assertEqual(store.intensity(301, 400), 4)

    def test_all_range_filters_and_unavailable_events(self):
        store.record_event(self.event("one"), self.database)
        store.record_event(self.event("old", occurred_at="2010-01-01T00:00:00+00:00", provider="other", model="other/test", accuracy="unavailable", input_tokens=None, output_tokens=None), self.database)
        result = store.dashboard({"period": "all", "provider": "other", "model": "other/test"}, self.database)
        self.assertEqual(result["summary"]["calls"], 1)
        self.assertEqual(result["summary"]["unavailable_calls"], 1)
        self.assertEqual(result["summary"]["total_tokens"], 0)
        self.assertEqual(result["filters"]["providers"], ["openai", "other"])

    def test_day_drilldown_overrides_period(self):
        store.record_event(self.event("one"), self.database)
        store.record_event(self.event("next", occurred_at="2026-12-19T12:00:00+00:00"), self.database)
        result = store.dashboard({"period": "30d", "timezone": "UTC", "selected_date": "2026-12-18"}, self.database)
        self.assertEqual(result["summary"]["calls"], 1)
        self.assertEqual(result["range"]["period"], "day")

    def test_exports_and_csv_formula_protection(self):
        store.record_event(self.event("one", context_name="=FORMULA()"), self.database)
        payload, mimetype, filename = store.export_events({"period": "all"}, "csv", self.database)
        rows = list(csv.DictReader(io.StringIO(payload)))
        self.assertTrue(mimetype.startswith("text/csv"))
        self.assertTrue(filename.endswith(".csv"))
        self.assertTrue(rows[0]["context_name"].startswith("'="))
        self.assertNotIn("messages", rows[0])
        payload, mimetype, filename = store.export_events({"period": "all"}, "json", self.database)
        exported = json.loads(payload)
        self.assertEqual(exported["schema_version"], 2)
        self.assertEqual(exported["events"][0]["uncached_input_tokens"], 60)
        self.assertEqual(exported["events"][0]["cache_included"], 1)
        self.assertEqual(exported["events"][0]["event_id"], "one")
        self.assertNotIn("prompt", exported["events"][0])
        self.assertNotIn("response", exported["events"][0])

    def test_v1_database_is_migrated_without_losing_raw_usage(self):
        legacy = str(Path(self.temp.name) / "legacy.sqlite3")
        with sqlite3.connect(legacy) as connection:
            connection.executescript(
                """
                CREATE TABLE usage_events (
                    event_id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL,
                    context_id TEXT NOT NULL, context_name TEXT NOT NULL DEFAULT '',
                    project_name TEXT NOT NULL DEFAULT '', project_title TEXT NOT NULL DEFAULT '',
                    context_type TEXT NOT NULL DEFAULT '', agent_number INTEGER NOT NULL DEFAULT 0,
                    agent_profile TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '', call_type TEXT NOT NULL,
                    accuracy TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    input_estimated INTEGER NOT NULL DEFAULT 0,
                    output_estimated INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
                );
                CREATE INDEX idx_usage_occurred ON usage_events(occurred_at);
                CREATE INDEX idx_usage_context ON usage_events(context_id, occurred_at);
                CREATE INDEX idx_usage_project ON usage_events(project_name, occurred_at);
                CREATE INDEX idx_usage_provider_model ON usage_events(provider, model);
                INSERT INTO usage_events VALUES (
                    'legacy', '2026-12-18T01:30:00+00:00', 'chat-a', 'Chat A',
                    'alpha', 'Alpha', 'user', 0, 'agent0', 'nvidia_nim',
                    'nvidia_nim/test', 'chat', 'exact', 1000, 50, 800, 0, 0,
                    '2026-12-18T01:30:00+00:00'
                );
                """
            )
        with store.connect(legacy) as connection:
            row = connection.execute("SELECT input_tokens, cached_tokens, cache_included, uncached_input_tokens FROM usage_events WHERE event_id = 'legacy'").fetchone()
            self.assertEqual(tuple(row), (1000, 800, 1, 200))
            self.assertEqual(connection.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()[0], "2")
        summary = store.dashboard({"period": "all"}, legacy)["summary"]
        self.assertEqual(summary["total_tokens"], 250)
        self.assertEqual(summary["processed_tokens"], 1050)

    def test_invalid_dates_and_export_format(self):
        with self.assertRaises(ValueError):
            store.dashboard({"period": "custom", "start": "2026-01-02", "end": "2026-01-01"}, self.database)
        with self.assertRaises(ValueError):
            store.export_events({"period": "all"}, "xml", self.database)
        with self.assertRaises(ValueError):
            store.record_event(self.event("bad", accuracy="unknown"), self.database)


if __name__ == "__main__":
    unittest.main()
