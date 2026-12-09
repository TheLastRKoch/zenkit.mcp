# Design

## Context

See `proposal.md` for motivation and the delta specs for required behavior.

- Every filtered read currently builds `{"AND": {"TERMS": [...]}}` and posts it to `/lists/{id}/entries/filter`; Zenkit answers HTTP 400, so the tool either fails or falls into a page-by-page scan. Live calls take about 5 s per list and 8.5 s for a two-list search.
- Every write calls `get_list_schema`, which fetches `/lists/{id}` and `/lists/{id}/elements`; a create therefore pays the schema cost twice when the caller also describes the list.
- Real category data is richer than the v3 reader assumes: `elementData.predefinedCategories` is authoritative, `businessData.categories_sort` holds ordered option objects, and `businessData.categories` may hold only ids/strings. Counts on a real list are Tags 14, Project 7, Priority 4, Stage 2.
- Real entries leave `_duration` null. Workload is a separate number column in hours (for example 22 for a 22-hour training task); timed entries still have a start/end span. v3 sums `_duration` or wall-clock span, so it reported 0.5 h instead of 25.5 h and dropped 9 entries.
- The HTTP layer is `httpx.AsyncClient`; the tool layer is `asyncio`, tests use `httpx.MockTransport`, and no new dependency is needed.

## Goals / Non-Goals

**Goals:**

- Make repeated reads cache-only and keep filtered reads fast without ever sending a payload Zenkit rejects.
- Preserve deterministic ordering while overlapping I/O.
- Make workload mean planned effort, with calendar span reported separately.
- Use recorded real payloads as regression fixtures for categories and filters.

**Non-Goals:**

- No persistent/distributed cache, no cross-user cache, and no background refresh.
- No new write surface; batch semantics and idempotency stay as they are.
- No `business_days` workload policy in this change (documented as a future option).
- No automatic retries; concurrency is bounded, not a retry mechanism.

## Decisions

### 1. A small async TTL cache keyed by base URL and list id

Add `src/cache.py` with a generic `TTLCache`:

- Keys are `(base_url, kind, list_id)` where `kind` is `schema` or `entries`; category ids are never global.
- Values are `(fetched_at, payload)`; reads return the payload plus age when within TTL.
- Two TTLs: `ZENKIT_SCHEMA_TTL_SECONDS` (default 300) and `ZENKIT_ENTRIES_TTL_SECONDS` (default 30). `0` disables that cache.
- `ZENKIT_CACHE_MAX_LISTS` (default 100) bounds total lists; eviction is LRU.
- One `asyncio.Lock` per key so concurrent callers fetch once and share the result.
- `refresh=True` bypasses and replaces the value.
- Only successful, complete payloads are cached; truncated scans are stored with `truncated` and reused only as truncated results.
- Cached schema stores the raw list payload plus elements, so `ListSchema.from_payload` remains the single parser.
- Successful writes invalidate only `entries` for that list. Schemas keep their TTL because writes cannot change columns.

Alternative: cache filtered result sets. Rejected because the key space explodes and invalidation becomes error-prone; caching complete scans serves every filter.

### 2. Server-side filters behind a capability adapter

`src/zenkit_api.py` gains a `FilterContract` adapter with the confirmed request shape captured from a live list:

```
{"AND": {"TERMS": [{"elementId": 44805842, "modus": "contains", "text": "api"}]}}
```

The value key is `text`, not `value`; `value` is rejected. Accepted modi are `isEmpty`, `contains`, `equals`, `startsWith`, `endsWith`, `inRange`, `greaterOrEqual`, `lessOrEqual`, and `containsCurrentUser`. Live probes showed that only text conditions actually filter: category/date/number terms are accepted but ignored, so the adapter sends text terms only and evaluates every other condition locally.

- `ZenkitClient.query_entries(..., predicate)` uses the confirmed shape only when available.
- If the server answers 400/422 for a filter request, the client retries once without a filter, evaluates locally, and marks the filter contract unavailable for the rest of the process.
- The result reports `filter_mode: "server" | "scan"`; toolcallers never see a 400 that the server caused itself.
- The client-side fallback evaluates over the entry cache when it is fresh; otherwise it scans once and caches the result.

Alternative: always filter client-side. Rejected because it cannot meet the latency target for large lists; the fallback remains for correctness.

### 3. Bounded concurrent page windows and list fan-out

- A first page establishes whether more pages exist. When more do, the client issues the next `N` page requests concurrently (`ZENKIT_MAX_CONCURRENCY`, default 4), sorted by skip.
- If a short page appears inside the window, later pages in that window are discarded; the extra requests are a deliberate latency trade-off. The window never exceeds the remaining requested pages or the scan cap.
- Multi-list search and workload scans use `asyncio.gather` with one shared semaphore and preserve the caller's list order by indexing results, not by completion order.
- A per-key cache lock coalesces identical concurrent scans.

Alternative: strictly sequential paging. Rejected because page latency dominates; alternative: unbounded gather. Rejected because it can trip rate limits and over-fetch.

### 4. Incremental reads use a cutoff with reported mode

- `updated_since` is resolved through `dates.resolve_date` with the query zone, then converted to the comparison unit Zenkit needs.
- Zenkit exposes no upstream updated-since parameter (query and body probes return 400), so the server filters raw entries by the top-level `updated_at` field and reports `incremental_mode: "client"`. If no timestamp field exists, the tool fails with an actionable message rather than silently returning everything.
- Cache reuse: a cached scan fetched at or after the cutoff is sufficient; otherwise the scan refreshes first.
- `updated_since` is available on `zenkit_get_entries`, `zenkit_search_entries`, and `zenkit_sum_workload_by_day`.

### 5. Category extraction with a strict precedence and stable order

`_element_categories` becomes:

1. `elementData.predefinedCategories` — accept a list of objects or a mapping of id to object/name.
2. `businessData.categories_sort` — ordered objects.
3. `businessData.categories` — ids or strings.

`_category` handles every shape, sets `sort_order` from `sortOrder` when present, and marks archived when `isArchived`, `archived`, or `deprecated_at` indicates it. Categories are deduped by id, sorted by `(sort_order, name)`, and archived/deprecated options are removed from name resolution and descriptions. An explicit id is still accepted so legacy values can be written. The schema cache is keyed by list id, so category ids never leak across lists.

Recorded fixtures: one real element with both `elementData` and `businessData` is stored in `tests/test_resolution.py` and reused by `tests/test_tools.py`; assertions cover counts, `create_task` previewing `[16195050]`, `stage="Done"`, archived exclusion, and unknown-name alternatives.

### 6. Workload reads the Workload column, not `_duration`

`src/workload.py` is rebuilt around:

```
WorkloadRecord(entry_id, title, start, end, has_time, workload_seconds, workload_missing, workload_zero)
```

- Resolve `workload_column`: explicit name, else the column named `Workload`; it must be a number column. Values are hours, converted with `int(round(hours * 3600))`.
- Null Workload: excluded from buckets, listed in `entries_without_workload` with `{entry_id, title}`.
- Zero Workload: contributes zero, is not listed as missing, and is counted in `zero_workload_entries`.
- `range_policy`:
  - `start_day` (default): attribute the full workload to the entry's start local day, matching rescheduling.
  - `spread`: divide the workload across inclusive calendar days from start to end (or the start day when no end), putting any rounding remainder on the last day so totals are preserved.
- `span_seconds` is computed from start/end timestamps for every entry (zero for point dates) and reported separately; it is never added to workload unless the list has no Workload column, in which case timed entries fall back to span with `workload_source: "timed_span"` and a warning.
- Range filtering: `start_day` matches the start date; `spread` matches intervals overlapping the requested range. `_matches_date` gains an optional `range_end` lookup.
- Output: days carry `workload_seconds`, `workload_hours`, `span_seconds`, `span_hours`, `entry_count`; totals carry the same plus `entries_without_workload`, `missing_workload_entries`, `zero_workload_entries`, `workload_source`, `range_policy`, `date_column`, `workload_column`, `truncated`, `pages_fetched`, `cache`. `seconds`/`hours` remain aliases of workload for compatibility.
- DST: day boundaries are built from local midnight per date and span uses timestamps, so a 23-hour local day stays 23 hours.

Alternative: keep `_duration` as fallback. Rejected because Zenkit leaves it null in practice and its unit is unverified.

### 7. Configuration and observability

`Settings` gains `schema_ttl`, `entries_ttl`, `cache_max_lists`, and `max_concurrency` parsed from the environment with non-negative validation. Cache hits report `cache: {source: "memory", age_seconds, pages_fetched: 0}`; misses report pages. No secrets enter the cache; only list and entry payloads already returned to clients are stored.

## Risks / Trade-offs

- **Upstream filter contract remains unknown** → The adapter is isolated; without a confirmed shape it never sends a filter, so behavior degrades to cached scans rather than errors. A live probe is an explicit task.
- **Cached reads can be stale within the TTL** → Short entries TTL, explicit `refresh`, write invalidation, and reported cache age; documented as BREAKING for freshness-sensitive callers.
- **Concurrent windows can over-fetch** → Window size bounded by remaining pages and scan cap; extra pages are discarded after the first short page.
- **Rate limiting** → Default concurrency 4 and no retries; a rate-limited call surfaces as a tool error, as before.
- **Workload semantics change is breaking** → Clearly labeled in the proposal/README; `seconds`/`hours` stay workload aliases and span is additive.
- **Missing Workload column** → Falls back to timed span with an explicit source/warning instead of silently returning empty buckets.
- **Category ids are list-specific** → Cache keys include list id, and recorded fixtures assert per-list resolution.
- **`updated_since` unsupported upstream** → Client mode still filters correctly with a reported mode and cache reuse; an absent timestamp field fails loudly.

## Migration Plan

1. Land `src/cache.py`, config, and cache-aware schema reads; no visible behavior change except speed.
2. Add concurrent page windows and multi-list fan-out; verify order and bounds.
3. Replace the filter adapter with the confirmed contract and the one-shot fallback.
4. Add `updated_since` plumbing and reporting.
5. Fix category extraction with recorded fixtures.
6. Rewrite workload and update tests/docs; this is the only breaking step.
7. Run the full offline suite, Ruff, and a live smoke query against the Work and Life lists using a user-provided key.

Rollback is a revert per layer; caches are in-memory only, so no state migration is required.

## Confirmed API Behavior

- Entry date fields are ISO strings (`2026-12-01` or `2026-12-01T14:00:00.000Z`), not epoch numbers; readers already normalize both.
- Entries expose a top-level `updated_at`, used for client-side incremental reads.
- `elementData.predefinedCategories` is the authoritative category list; `businessData.categories` holds ids and `businessData.categories_sort` may hold ordered objects.
- The filter endpoint applies text conditions only; category/date/number terms are accepted but ignored, so those conditions must fall back to local evaluation.
