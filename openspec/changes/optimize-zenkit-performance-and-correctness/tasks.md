# Tasks

## 1. Cache and configuration foundation

- [x] 1.1 Add `ZENKIT_SCHEMA_TTL_SECONDS`, `ZENKIT_ENTRIES_TTL_SECONDS`, `ZENKIT_CACHE_MAX_LISTS`, and `ZENKIT_MAX_CONCURRENCY` to `src/config.py` with defaults 300, 30, 100, and 4, treating blank values as defaults and rejecting negative values; verify `tests/test_config.py` covers defaults, overrides, blanks, and negatives.
- [x] 1.2 Add `src/cache.py` with an async TTL/LRU cache keyed by `(base_url, kind, list_id)`, per-key locks that coalesce concurrent fetches, age reporting, and `refresh` bypass; verify unit tests cover hit, expiry (monkeypatched clock), LRU eviction, list isolation, and two concurrent gets causing one loader call.
- [x] 1.3 Add cache metadata helpers so tools report `{source, age_seconds, pages_fetched}`; verify tests assert a hit reports `source: "memory"` and `pages_fetched: 0`, while a miss reports fresh pages.

## 2. Cache-aware reads and write invalidation

- [x] 2.1 Route schema loading in `tools/zenkit_support.py` through the cache keyed by list id and base URL, with `refresh` bypass; verify two consecutive `zenkit_describe_list` calls make one list+elements fetch and a refreshed call makes a second.
- [x] 2.2 Cache complete entry scans per list and serve repeated `zenkit_get_entries`, search, duplicates, and workload reads from it; verify a repeated call performs zero filter POSTs and reports a cache hit.
- [x] 2.3 Invalidate entry cache entries after every successful create, update, batch create, and batch update, including dedupe-skipped and dry-run results rules (dry runs and skips do not claim freshness); verify tests assert a post-write scan refetches while another list stays cached.
- [x] 2.4 Add `refresh: bool = False` to read tools and thread it through schema and entry caches; verify a refresh bypasses both caches and replaces the stored values.
- [x] 2.5 Document TTLs, environment variables, `refresh`, process-local/list-scoped caching, and write invalidation in `README.md`; verify each documented value matches the config defaults and a test case.

## 3. Server-side filter contract

- [x] 3.1 Probe a live Zenkit list with a user-provided key to capture the accepted `/lists/{id}/entries/filter` request shape and any updated-since parameter; record the request/response in `tests/fixtures/` and document the exact accepted body. If no key is available, record that server-side filtering is unconfirmed and proceed with the fallback path.
- [x] 3.2 Replace the `{"AND": {"TERMS": ...}}` translation with a `FilterContract` adapter that sends only the confirmed payload and reports `filter_mode`; verify tests pin the exact outgoing body and fail if the old shape returns.
- [x] 3.3 Implement the one-shot fallback: on HTTP 400/422 for a filter request, retry without a filter, evaluate locally, mark the contract unavailable for the process, and never surface the self-inflicted error; verify tests cover the fallback, `filter_mode: "scan"`, and cache reuse on fallback.
- [x] 3.4 Delete or gate the unconfirmed translation path so a released build cannot send a known-rejected body; verify a test asserts no filter key is sent when the contract is unavailable.
- [x] 3.5 Document server-side versus fallback filtering, rejected-filter behavior, and how caching/concurrency change query cost in `README.md`; verify the description matches the tested `filter_mode` cases.

## 4. Concurrent I/O

- [x] 4.1 Fetch subsequent pages in a bounded speculative window (`ZENKIT_MAX_CONCURRENCY`) with ordering by skip and discard pages after the first short page; verify tests use an in-flight counter to prove concurrency, assert the bound, and assert ordered output.
- [x] 4.2 Scan the lists supplied to `zenkit_search_entries` concurrently through one semaphore while preserving the caller's list order; verify a two-list test shows overlapping in-flight calls and ordered results.
- [x] 4.3 Coalesce identical concurrent scans through the cache per-key lock so two simultaneous queries for the same list download once; verify a test with two concurrent calls asserts one page POST.
- [x] 4.4 Document the default concurrency, bounded fan-out, and that the server does not retry rate-limited requests; verify the README numbers match the config and a rate-limit test still surfaces a tool error.

## 5. Incremental reads

- [x] 5.1 Add `updated_since` to `zenkit_get_entries`, `zenkit_search_entries`, and `zenkit_sum_workload_by_day`, resolving relative dates in the query zone and reporting `incremental_mode`; verify tests cover client mode and the missing-timestamp error.
- [x] 5.2 Implement client-side filtering on the first present last-modified field (`updated_at`, `last_modified`, or `modified_at`) and return an actionable error when no timestamp field exists; verify a test asserts only newer entries are returned and the missing-field error names the accepted fields.
- [x] 5.3 Reuse a cached scan only when it was fetched at or after the cutoff, otherwise refresh before filtering; verify tests cover the fresh-cache hit and the stale-cache refresh.
- [x] 5.4 Document `updated_since` semantics and its upstream/client modes in `README.md`; verify the documented behavior matches the tested page metadata.

## 6. Category correctness

- [x] 6.1 Rewrite `_element_categories` to read `elementData.predefinedCategories` first (list or mapping), then `businessData.categories_sort`, then `businessData.categories`, reusing one `_category` parser; verify tests cover each precedence level and both predefined shapes.
- [x] 6.2 Add `sort_order` to categories, carry `isArchived`/`archived`/`deprecated_at`, dedupe by id, and sort by `(sort_order, name)`; verify tests assert stable ordering and single occurrence per id.
- [x] 6.3 Exclude archived/deprecated options from descriptions, example payloads, name resolution, and valid-name error lists while accepting explicit ids; verify tests cover each exclusion and the id pass-through.
- [x] 6.4 Add a recorded real element payload with both `elementData` and `businessData` to `tests/test_resolution.py` and reuse it in `tests/test_tools.py`; verify `zenkit_describe_list` reports Tags 14, Project 7, Priority 4, Stage 2, `create_task(tags=["Security & Compliance"], dry_run=True)` previews `[16195050]`, `stage="Done"` resolves, and an unknown name lists live options.
- [x] 6.5 Verify `batch_update` dry run can preview `Priority: "P2"` against the recorded element; verify the test asserts the resolved option id and no PUT request.
- [x] 6.6 Document category discovery precedence, archived handling, and the list-scoped id caveat in `README.md`; verify the documented example uses a real option name and matches the recorded fixture test.

## 7. Workload correctness

- [x] 7.1 Replace the `_duration`-based record with a Workload-column record: resolve `workload_column` (explicit or the column named Workload), require a number column, convert hours to `int(round(hours * 3600))` seconds, and ignore `_duration`; verify tests cover explicit and discovered columns, unit conversion, and a non-number column error.
- [x] 7.2 Implement `range_policy="start_day"` (default) and `"spread"` for entries whose start differs from their end, spreading inclusive calendar days with the rounding remainder on the last day; verify a 22-hour 31-day task yields 22 hours on the start day versus about 0.71 hours per day.
- [x] 7.3 Separate workload from calendar span in every bucket and total (`workload_seconds`/`workload_hours` and `span_seconds`/`span_hours`), keeping `seconds`/`hours` as workload aliases; verify a timed 0.5-hour task with Workload 0.5 reports 0.5 workload hours and 0.5 span hours without summing them.
- [x] 7.4 Implement null versus zero Workload: null is excluded and listed once in `entries_without_workload` with `{entry_id, title}`, zero contributes zero and is counted in `zero_workload_entries`; verify both cases.
- [x] 7.5 Make date filtering range-aware for `spread`: match entries whose end overlaps the query; retain start-date matching for `start_day`; verify the 2026-11-28 → 2026-12-02 entry is included only by spread and attributed to 1–2 December.
- [x] 7.6 Fall back to timed span only when the list has no Workload column, report `workload_source: "timed_span"` plus a warning, and return missing identities when neither source exists; verify each fallback and no-workload-source case.
- [x] 7.7 Rewrite the old workload tests that asserted `_duration` behavior and add the recorded Life week fixture (23 h, 0.5 h, and 2 h days plus null-Workload entries); verify the tool returns 25.5 total hours, days 0/23/0/0.5/2, and the fixture's missing count.
- [x] 7.8 Verify the DST day test still reports a 23-hour local day for span and that spread preserves the total across the transition.
- [x] 7.9 Document the Workload column, hours/seconds conversion, policies, workload versus span, and missing/zero handling in `README.md`; verify the documented fields match the tested response.

## 8. Contributor guidance

- [x] 8.1 Update `AGENTS.md` for `src/cache.py`, the new environment variables, the filter contract adapter, recorded fixtures, and the workload semantics; verify no stale statement still describes `_duration` or unbounded sequential scans as current behavior.
- [x] 8.2 Add a note to `AGENTS.md` that category ids are list-specific and schema caches/tests must be keyed by list id; verify the guidance matches the cache-key test.

## 9. Integration verification

- [x] 9.1 Run `uv run pytest`, `uv run ruff check`, and `uv run ruff format --check`; verify all pass offline with no credentials or network access.
- [x] 9.2 Add an offline end-to-end test covering cache miss → cache hit → `refresh` → rejected-filter fallback → `updated_since` client mode → recorded category resolution → workload start_day/spread; verify the scenario passes through FastMCP's in-memory client with `httpx.MockTransport`.
- [x] 9.3 Run a live smoke test with a user-provided key: `zenkit_describe_list("Work")` reports Tags 14/Project 7/Priority 4/Stage 2, `zenkit_create_task(dry_run=True, tags=["Security & Compliance"])` previews `[16195050]`, and the Life week aggregation reports 25.5 total workload hours; record the commands and results.
- [x] 9.4 Verify cached payloads and error messages contain no `ZENKIT_API_KEY` fragment and that cache metadata never includes credential-bearing fields; verify with a test that inspects the cache contents and captured logs.

## Workflow follow-up

- Archive the change after implementation and review are complete.
- Verify the archived delta specs were merged into the main specs and the change directory moved under `openspec/changes/archive/`.
