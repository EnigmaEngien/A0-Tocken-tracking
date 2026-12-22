# Token Tracking 1.0.1

Local Agent Zero plugin for metadata-only model token usage.

## Features

- Compact 42 px sidebar card with today's new tokens (subtle gray gradient);
  values up to 999,999 count normally, from 1 million they shorten to e.g.
  "1.23M" (card only).
- Today, 7-day, 30-day, month, custom and selected-day filters.
- Yearly heatmap as the dashboard header with day drill-down, even week widths,
  auto-scroll to the current week, an outlined today marker and hidden scrollbar.
- Model share donut chart next to the heatmap, following the selected period
  and provider/model filters; top 5 models plus "Others" in a color palette.
- Expandable project/chat breakdown, including agent/subagent events.
- Provider/model filters and breakdown.
- Filtered CSV and JSON event export.
- Explicit exact, estimated and unavailable accounting.

## Accounting

Two metrics are tracked:

- **New tokens** (primary): uncached input + output. The sidebar card,
  dashboard metrics, project/chat aggregates and heatmap use this value.
- **Processed tokens** (secondary): full provider input including cache hits
  + output. Cache hits are shown but never added twice.

The modern `Agent.call_chat_model_turn` path records provider-reported usage.
Legacy chat and utility calls return text without usage metadata, so their
values are estimated with Agent Zero's tokenizer and marked accordingly.
Failed calls are only recorded when the provider reported complete usage.

Provider caveat: NVIDIA NIM reports `prompt_tokens_details` only for
non-streaming requests. Agent Zero's chat turns are streamed, so NIM calls
come without cache details and their full reported input counts as new
tokens (verified live: the identical non-streaming call reports
`cached_tokens` correctly). Cache numbers are therefore provider-reported;
the plugin never estimates them.

Schema v2 stores `uncached_input_tokens` and `cache_included` per event;
existing v1 events are migrated in place without altering raw values.
Cache-aware providers (`openai`, `azure`, `azure_openai`, `openrouter`,
`nvidia_nim`) split cached from uncached input; only NVIDIA NIM semantics
were verified live so far.

Tracking starts after plugin activation. Existing chat history is not imported.
The project and chat identity are captured at call time. A later chat move does
not rewrite historic usage. Subagent events inherit their originating chat and
project and retain the subagent number. Metrics describe token processing, not
automatically provider billing; there is no historical backfill.

## Storage and privacy

Usage events are stored in `/a0/usr/token_tracking/usage.sqlite3`. No prompt,
response, reasoning or tool content is persisted. Uninstall preserves this
database for a later reinstall; delete that directory manually only if you also
want to erase the usage history.

## API

Authenticated and CSRF-protected POST endpoints:

- `/api/plugins/token_tracking/usage` (`today`, `dashboard`, `heatmap`)
- `/api/plugins/token_tracking/export` (`csv`, `json`)

## Verified for 1.0.1

- 13 dependency-free `unittest` regression tests pass, including the
  v1 → v2 store migration and wrapper-shaped usage details.
- Python compilation and JavaScript syntax checks pass.
- Authenticated/CSRF-protected live APIs, assets and CSV/JSON responses pass.
- Browser verification covers the sidebar card (42 px, subtle gray gradient),
  heatmap-first dashboard, model share donut (period-following, multi-color),
  expandable projects/chats, heatmap day drill-down, provider filtering and
  both downloads.
- At a 520 px viewport, the dashboard and shell have no horizontal overflow.

## Tests

Run with the framework runtime from `/a0`:

```sh
/opt/venv-a0/bin/python -m unittest discover -s usr/plugins/token_tracking/tests -v
```

![Token Tracking logo](logo.svg)