# Design

## Context

See `proposal.md` for motivation and the delta specs for required behavior.

- `ZenkitClient` owns auth, error mapping, and pagination. `list_entries` posts to
  `/lists/{list_id}/entries/filter`, accumulates pages of 100, returns a bare list, and raises after 100
  pages. The `filter` value is forwarded verbatim.
- Tools are thin: `zenkit_create_entry` posts the caller's mapping unchanged, and entries are projected by
  matching keys against a `<uuid>_<dataType>` regex.
- A date value in the existing fixtures is `{"date": 1700000000, "endDate": null, "hasTime": false,
  "duration": 0}`, so stored values are epoch seconds with companion scheduling keys.
- Each tool builds its own `ZenkitClient` from `Settings.from_env()` and is exercised offline through
  `httpx.MockTransport`. No new runtime dependencies are needed; `zoneinfo`, `base64`, and `json` are
  standard library.

## Goals / Non-Goals

**Goals:**

- Move list/column/category/stage/date knowledge into the server, with validation strictly before writes.
- Keep raw `<uuid>_<dataType>` input working so existing callers migrate at their own pace.
- Make request cost observable: page metadata, truncation, and documented scan budgets.
- Keep every behavior testable offline with recorded Zenkit-shaped payloads.

**Non-Goals:**

- Entry delete/move/copy, list and column management, OAuth, webhooks, and retries with backoff stay out of
  scope.
- No durable idempotency store, no cross-process cache, and no background schema polling.
- No change to authentication, deployment, or stdio stdout rules.

## Decisions

### 1. Pure resolution modules behind the tool layer

Add `src/resolution.py` (list, column, category, stage), `src/dates.py` (zones and relative dates), and
`src/workload.py` (day buckets). They take plain mappings and return typed dataclasses, so they are unit
testable without FastMCP or HTTP. `src/tools/zenkit.py` becomes the facade over `zenkit_lists.py`,
`zenkit_entries.py`, and `zenkit_writes.py`, and re-exports the existing helpers (`_identity_result`) that
tests import. Alternative: keep one growing tool module; rejected because the surface roughly triples and the
facade keeps `server.py` and existing tests unchanged.

### 2. One schema snapshot per tool call

`resolution.ListSchema` is built from `/lists/{id}` plus `/lists/{id}/elements`; each categories element
contributes its `businessData.categories` as `(id, name, isArchived)`. The schema is resolved once per tool
call and reused for every field in that call; no cross-call cache. Alternative: a process-wide cache; rejected
because stale columns and stages would produce wrong writes, and every cached call would hide request cost
from the caller.

Resolution rules:

- **List**: numeric input is an id; otherwise compare shortId exactly, then name case-insensitively after
  trimming. Zero matches lists available names; multiple matches list id, shortId, and workspace.
- **Column**: an exact `<uuid>_<dataType>` key that belongs to the list wins; otherwise match the column name
  case-insensitively after trimming. Two names matching is an error naming both uuids.
- **Category**: accept a single name/id or a list, resolve against the column's categories, preserve input
  order, and reject names that are not in that column.
- **Stage**: the `stage`/`stage_column` input targets the column named `Stage` unless a column is named
  explicitly. Omitting it sends nothing, leaving Zenkit's default.

### 3. Dates resolve to epoch seconds with scheduling companions

`dates.parse_zone` accepts `zoneinfo` names and `UTC±HH:MM`/`GMT±H` fixed offsets; the default is
`ZENKIT_TIMEZONE`, then UTC. Add `ZENKIT_TIMEZONE` to `Settings` as an optional validated zone name so it can
fail at configuration time only when a date is actually resolved (blank means unset).

`dates.resolve` accepts `today`, `tomorrow`, `yesterday`, `now`, `[+-]Nd`/`[+-]Nw`, ISO dates, and ISO
datetimes. Naive datetimes attach the supplied zone; aware datetimes convert to it. A resolved value is:

```
ResolvedDate(date=epoch_seconds, end=epoch_seconds | None, has_time=bool, duration=seconds,
             local_start=iso8601, local_end=iso8601|None, utc_start=iso8601, utc_end=iso8601|None)
```

Date-only values use local midnight, `has_time=false`, and no end. Timed values require `start` and `end`,
must be ordered, set `has_time=true`, and compute `duration = end - start`. The write layer expands a
`ResolvedDate` into the column's companion keys (`_date`, `_endDate`, `_hasTime`, `_duration`), a mapping
pinned by fixtures; if the live API exposes different companion names, only `dates.to_fields` changes.

### 4. Reads keep raw values and add a `dates` map

Entry results keep `fields` exactly as stored and add `dates[<field-key>] = {raw, local, utc, has_time,
duration}` for every date field. This preserves existing callers while satisfying local+UTC reporting. The
same enrichment applies to search results and resolved write results.

### 5. A small documented filter DSL compiled to one predicate

`filter` is a mapping of column name to a single operator object. Supported operators by data type: text
`equals`, `contains`, `starts_with`; categories `in`, `has_any`; date `on`, `after`, `before`, `between`,
`with_time`; number `eq`, `gt`, `gte`, `lt`, `lte`; checked `is`. Conditions are ANDed. First-class
`due_from`/`due_to`/`due_on`/`has_time` compile into the same predicate, so there is one validation path and
one error vocabulary.

The predicate is applied upstream when Zenkit can express it. The exact upstream filter wire shape is not
represented in this repository, so implementation confirms it with one recorded request before wiring the
translator. Any operator Zenkit cannot express falls back to client-side evaluation over a bounded scan, with
`truncated` surfaced when the page cap is reached. Alternative: keep pass-through filters; rejected because
typos and unsupported operators would silently return unfiltered data.

### 6. Page envelopes and cursors

`ZenkitClient.list_entries` returns an `EntryPage(entries, pages_fetched, more, total)`. `total` is known only
when the request completed a bounded scan. The tool envelope is:

```
{"items": [...],
 "page": {"returned": n, "limit": l, "skip": s, "total": n|null,
          "next_cursor": "...", "truncated": bool, "pages_fetched": n}}
```

`next_cursor` is opaque base64url JSON containing the next `skip` and a digest of the effective query
(list, filters, time zone). Reusing a cursor with a different query is rejected with guidance to restart,
which prevents silently skipping or repeating entries. A short page clears `next_cursor`.

### 7. Search, duplicates, and workload share a bounded scanner

`ZenkitClient.scan_entries(list_id, predicate, max_pages)` returns entries plus `truncated` and
`pages_fetched` instead of raising at the cap. `zenkit_search_entries` normalizes titles with casefold plus
whitespace collapsing, supports substring and exact modes, and scans the supplied lists. `zenkit_find_duplicates`
reuses the scan, groups by normalized title (and optional second column), and reports only groups of two or
more. `zenkit_sum_workload_by_day` requires a date column, clips each timed range to day boundaries in the
query zone, sums overlap seconds per day, and reports counts. Date-only entries with a positive `duration`
count on their day; entries without a duration are counted separately so totals are never silently inflated.
Alternative: approximate workload by whole entries; rejected because range tasks would be over-counted.

### 8. Batch writes are sequential with per-item outcomes

Zenkit exposes no batch endpoint, so batches loop over resolved items. A validation pass runs per item before
its write; invalid items fail individually while valid ones proceed (no rollback exists upstream). Results
are indexed and ordered like the input: `created`/`updated`, `skipped`, `failed`, or `not_attempted` under
`stop_on_error`. `dry_run` resolves every item and writes nothing.

### 9. Idempotency and dedupe are best effort per process

Idempotency uses a bounded in-process LRU (`OrderedDict`, 256 entries, 24h TTL) keyed by
`(list_id, idempotency_key)`, guarded by an `asyncio.Lock` per key so concurrent calls in one server do not
double-create. `dedupe_on` scans for entries whose listed columns all match after normalization and returns
the first match as `skipped`. The README states the guarantee covers the running process only; alternative
(persistent store) is deferred until a storage choice exists.

### 10. Errors are structured then rendered once

Resolution raises `ResolutionError(path, value, alternatives, hint)`; the tool layer renders it as
`ToolError` with the path, value, nearest alternatives (`difflib.get_close_matches`), and a short hint, then
scrubs credentials. API errors gain method, API path, and status, and 404 errors name the missing resource.
No raw upstream body or traceback is ever surfaced.

### 11. Documentation lives with the code change

`zenkit_describe_list` is the machine-readable answer; README gains the user-level/HTTP registration
recipes, the page-size and scan-cost table, the data-model caveats, the filter DSL reference, and the
dry-run/idempotency semantics. `AGENTS.md` updates the out-of-scope list (batch and search now exist) and the
project layout for the new modules.

## Risks / Trade-offs

- **Upstream filter shape is unverified** → Confirm with a recorded request during implementation; keep the
  client-side fallback and surface `truncated` so a filter never silently under-matches.
- **Schema reads add requests** → Resolve once per call and expose `zenkit_describe_list` so callers can
  discover once; document the per-call cost.
- **Duplicate list names defeat name resolution** → Error with id/shortId/workspace candidates; every tool
  still accepts a numeric id, and shortId disambiguates.
- **Cursors can go stale as entries change** → Cursors carry a query digest and are documented as
  best-effort; a changed query is rejected rather than guessed.
- **In-memory idempotency is lost on restart** → Documented explicitly; does not promise exactly-once.
- **Batch partial writes have no rollback** → Per-item reporting plus `dry_run` and `stop_on_error`.
- **DST and fixed offsets differ** → `zoneinfo` for IANA zones, explicit fixed offsets for `GMT-6`; tests
  cover a DST boundary and an offset zone.
- **Return-shape and validation changes break callers** → Marked BREAKING in the proposal; README migration
  notes; raw keys and string date pass-through remain accepted where unambiguous.

## Migration Plan

1. Land resolution/date/workload modules with unit tests; no tool behavior changes yet.
2. Land API client page metadata and bounded scan; adapt `zenkit_get_entries` to the envelope.
3. Land write resolution and new tools; update README examples and tests together.
4. Announce the BREAKING envelope and unknown-key rejection in the README's tools section.

Rollback is a code revert: no schema or data migration is involved, and idempotency state is volatile. Zenkit
data written by batch or dedupe remains valid if the change is reverted.

## Open Questions

- The exact upstream filter operators and category payload location are confirmed during implementation with
  a recorded request; both are isolated behind `resolution`/`ZenkitClient` so specs and task breakdown do not
  change.
