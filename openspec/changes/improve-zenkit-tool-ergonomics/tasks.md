# Tasks

## 1. Module layout

- [x] 1.1 Split `src/tools/zenkit.py` into `zenkit_lists.py`, `zenkit_entries.py`, and `zenkit_writes.py`, keeping `zenkit.py` as the facade that re-exports existing helpers and `register()`; verify `uv run pytest` still passes with no edits to `src/server.py`.

## 2. Resolution foundation

- [x] 2.1 Add `src/resolution.py` with a `ListSchema` built from a list and its elements, resolving list references by numeric id, shortId, and case-insensitive trimmed name; verify unit tests in `tests/test_resolution.py` cover a successful name, a successful shortId, a duplicate name listing id/shortId/workspace, and an unknown name listing available lists.
- [x] 2.2 Add column resolution that accepts an exact `<uuid>_<dataType>` key or a case-insensitive column name and rejects duplicate names and unknown keys; verify tests assert the mapped key, the raw-key pass-through, the duplicate-name error naming both uuids, and the unknown-name error listing valid columns.
- [x] 2.3 Add category and stage resolution that accepts names or ids, preserves order, rejects unknown categories/stages with the valid alternatives, and rejects category names on non-categories columns; verify tests cover single and multiple names, unknown names, wrong column type, and an omitted stage sending nothing.
- [x] 2.4 Add a `ResolutionError` carrying path, value, and alternatives plus the shared renderer that adds nearest-match suggestions and fails closed on credential-like values; verify tests assert the rendered message names `fields["Tiitle"]`, lists columns, and contains no traceback or API key.

## 3. Date and time zone engine

- [x] 3.1 Add optional `ZENKIT_TIMEZONE` parsing to `src/config.py`, treating blank as unset without failing configuration; verify `tests/test_config.py` covers set, unset, and whitespace values and that the value never appears in error text.
- [x] 3.2 Add `src/dates.py` zone parsing for IANA names and `UTC±HH:MM`/`GMT±H` offsets, defaulting to `ZENKIT_TIMEZONE` then UTC; verify tests cover `America/Denver` across a DST transition, `GMT-6`, `UTC-06:00`, the default, and an invalid zone naming `ZENKIT_TIMEZONE`.
- [x] 3.3 Implement relative and ISO date resolution for `today`, `tomorrow`, `yesterday`, `now`, `±Nd`/`±Nw`, ISO dates, and ISO datetimes; verify tests assert local-day boundaries, offset math, aware-datetime conversion, and an invalid value error listing accepted forms.
- [x] 3.4 Add resolution to epoch seconds with `hasTime`/`endDate`/`duration` companion keys and matching local/UTC representations; verify tests pin the companion key names against the existing date fixture, reject an end before start, and assert the local form equals the UTC form when interpreted in the supplied zone.

## 4. API client pagination and scanning

- [x] 4.1 Refactor `ZenkitClient.list_entries` to return accumulated entries with `pages_fetched`, `more`, and `total` (null unless the scan completed); verify `tests/test_zenkit_api.py` covers one short page, several full pages followed by a short page, and the page metadata values.
- [x] 4.2 Add `ZenkitClient.scan_entries` with a page cap that returns partial results plus `truncated` and `pages_fetched` instead of raising; verify tests assert a complete scan is not truncated, a capped scan is truncated with the fetched entries, and the cap is honored.
- [x] 4.3 Enrich HTTP error messages with method, API path, status, and the missing resource for 404 while keeping the key out of the text; verify tests assert the path/status text, the 404 resource wording, and absence of the API key.
- [x] 4.4 Add a schema reader that returns list metadata plus elements and category definitions in one call path; verify a `MockTransport` test returns columns with derived types and categories in declaration order.

## 5. Query filters and read-side dates

- [x] 5.1 Implement the documented column-keyed filter DSL with per-type operator validation, rejecting unknown columns, unknown operators, and malformed values before the request; verify unit tests cover each operator, an unknown column, an unsupported operator, and a wrong-shaped value.
- [x] 5.2 Compile the predicate to Zenkit's filter payload after confirming the wire shape with a recorded request; fall back to client-side evaluation over a bounded scan when upstream cannot express an operator, surfacing `truncated`; verify tests assert the outgoing payload for a supported filter and the fallback plus truncation for an unsupported one.
- [x] 5.3 Add `due_from`, `due_to`, `due_on`, and `has_time` to `zenkit_get_entries`, resolving relative values in the query zone, treating `due_on`/`due_to` as inclusive local days, and rejecting due filters when the list has no date column; verify tests assert inclusive boundaries, timed versus date-only selection, and the missing-column error listing date columns.
- [x] 5.4 Add `timezone` to `zenkit_get_entries` and `zenkit_get_entry` and enrich date fields with a `dates` map holding raw, local, UTC, timed, and duration values while leaving `fields` unchanged; verify tests assert both forms, the default zone, and that a non-date field is not enriched.
- [x] 5.5 Document the filter DSL and first-class date filters in `README.md`; verify each documented operator example matches an accepted test case.

## 6. List description and name-based reference resolution

- [x] 6.1 Implement `zenkit_describe_list` returning id, shortId, name, workspace, columns with uuid/name/type, each categories column's names and ids, ordered Stage names, and example field payloads; verify through FastMCP's `Client` that columns and stages appear and the example payload validates against the list.
- [x] 6.2 Route list-scoped tools through list resolution so names and shortIds work anywhere an id does, rejecting duplicate names with candidates; verify tests cover name, shortId, id, duplicate-name, and unknown-name cases through `Client`.
- [x] 6.3 Add `zenkit_describe_list` and list-resolution notes to the `README.md` tool reference; verify the documented name-based example runs as written against a stubbed transport.

## 7. Pagination envelope and entry identity

- [x] 7.1 Return `{"items": [...], "page": {...}}` from `zenkit_get_entries` with `returned`, `limit`, `skip`, `total`, `next_cursor`, `truncated`, and `pages_fetched`; verify tests cover a short page with a null cursor, a full page with a cursor, and a completed scan with a total.
- [x] 7.2 Encode `next_cursor` as opaque base64url JSON carrying the next skip and a digest of the effective query, accept it as `cursor`, and reject reuse with a different query; verify tests resume without duplicates and assert the mismatch error.
- [x] 7.3 Add `list_id` and `entry_id` to every entry result (get, list, create, update, search) and document the namespaced identity; verify tests assert the namespace on each tool and the README states it.
- [x] 7.4 Update the `zenkit_get_entries` README example for the envelope and cursor, including a migration note for the BREAKING shape; verify the example matches the tested response shape.

## 8. Task creation and name-based writes

- [x] 8.1 Implement `zenkit_create_task(title, list, due_date="today", start=None, end=None, timezone=None, tags=None, stage=None, fields=None, dry_run=False)` resolving every input and creating in one call; verify tests cover a full call with relative date/time zone/tags/timed slot, the default due date, and an unknown tag listing valid categories.
- [x] 8.2 Accept column names and category names in `zenkit_create_entry`/`zenkit_update_entry` fields, mapping them to keys and ids, and reject unknown keys before any request; verify tests assert the outgoing payload for name-based input and that an unknown key produces no POST.
- [x] 8.3 Add stage support on create and update, targeting the Stage column by default or an explicitly named categories column, and leaving the default when omitted; verify tests cover a named stage, an explicit column, an unknown stage listing stages, and omission sending no stage.
- [x] 8.4 Return resolved values (list, field names/keys, dates, categories, stage) on every write and update result, keeping unchanged stored fields; verify tests assert the resolved data is present and that no verification GET is required.
- [x] 8.5 Document `zenkit_create_task`, name-based fields, stage, and resolved results in `README.md`; verify the documented one-call example matches a passing test.

## 9. Dry run, idempotency, and deduplication

- [x] 9.1 Add `dry_run` to every write tool so it resolves and validates all inputs, reports resolved values and warnings, and sends no write request; verify tests assert unchanged request logs and that a dry run with an unknown column still fails with the resolution error.
- [x] 9.2 Implement the in-process idempotency cache keyed by `(list_id, idempotency_key)` with a bounded LRU, TTL, and per-key `asyncio.Lock`; verify tests assert a repeated key returns the original identity with one POST and that two concurrent calls create one entry.
- [x] 9.3 Implement `dedupe_on` create matching that normalizes candidate columns, returns an existing match as `skipped`, and creates when nothing matches; verify tests cover a match, a non-match, and a match that differs in one supplied column.
- [x] 9.4 Document dry-run, dedupe, and best-effort idempotency semantics in `README.md`; verify the README states the process-scoped guarantee and matches the tested behavior.

## 10. Batch writes

- [x] 10.1 Implement `zenkit_batch_create_entries` with ordered per-item results, `created`/`skipped`/`failed`/`not_attempted` statuses, partial-failure continuation, `stop_on_error`, and dry run; verify tests cover all-success, partial failure with correct indices, stop-on-error, and a dry run sending no POST.
- [x] 10.2 Implement `zenkit_batch_update_entries` with ordered per-item results, validation of each entry reference before its write, continuation past failures, and dry run; verify tests cover all-success, a missing entry id, a malformed item, and stop-on-error.
- [x] 10.3 Document batch semantics, absence of rollback, and partial-failure reporting in `README.md`; verify the documented result shape matches a tested batch response.

## 11. Search and duplicate detection

- [x] 11.1 Implement `zenkit_search_entries` across one or more lists with case-insensitive normalized substring and exact modes, returning namespaced identity, list name, title, and truncated/paging info; verify tests cover substring hits, exact narrowing, multiple lists, an empty query error, and a truncated scan.
- [x] 11.2 Implement `zenkit_find_duplicates` grouping by normalized title and an optional second column, returning only groups with two or more members; verify tests cover duplicates, unique-only results, and comparison-column filtering.
- [x] 11.3 Document search, duplicate detection, and scan truncation in `README.md`; verify the examples match tested responses, including the truncated case.

## 12. Workload aggregation

- [x] 12.1 Add `src/workload.py` day bucketing that clips timed ranges to day boundaries in the query zone, sums overlap seconds, counts entries per day, and reports entries without a duration separately; verify unit tests cover a multi-day range, a DST day, a date-only entry with duration, an entry without duration, and `due_from` after `due_to`.
- [x] 12.2 Implement `zenkit_sum_workload_by_day` with list resolution, first-class date filters, time zone, and the shared predicate; verify through `Client` that per-day buckets sum correctly and an invalid range fails with a descriptive error.
- [x] 12.3 Document `zenkit_sum_workload_by_day` and the range-splitting caveat in `README.md`; verify the documented example totals match the tested fixture.

## 13. Errors and documentation completion

- [x] 13.1 Audit every tool's invalid-input paths and route them through the shared resolution renderer so each error names the input path/value and lists alternatives; verify a table-driven test covers list, column, category, stage, date, filter, and entry-id failures with no traceback or key leakage.
- [x] 13.2 Document user-level MCP registration (including the launcher resolving `ZENKIT_API_KEY`) and HTTP registration with the bearer token for clients whose cwd is not the repository; verify the commands and config snippets as written against the built server.
- [x] 13.3 Document the 100-entry page size, sequential page fetching, the roughly 50-request cost of a 5000-entry scan, and that rate-limited requests surface as errors without automatic retry; verify each number matches the constants and error handling in the code.
- [x] 13.4 Document the data-model caveats: duplicate list names, non-global ids, Project-versus-Tags inconsistency, range-task workload splitting, and `(list_id, entry_id)` identity; verify each caveat matches a tested behavior.
- [x] 13.5 Update `AGENTS.md` for the new modules, the expanded tool surface, and the narrowed out-of-scope list; verify no stale statement claims batch, search, or name resolution is out of scope.

## 14. Integration verification

- [x] 14.1 Run `uv run pytest`, `uv run ruff check`, and `uv run ruff format --check`; verify all three pass with no credentials and no network access.
- [x] 14.2 Add an offline end-to-end test through FastMCP's `Client` covering `zenkit_describe_list` → `zenkit_create_task` dry run → create → dated `zenkit_get_entries` envelope → workload aggregation → duplicate check; verify the scenario passes against `httpx.MockTransport` and needs no live Zenkit access.

## Workflow follow-up

- Archive the change after review and after every tracked task is complete.
- Verify the archived delta specs were merged into the main specs and the change directory moved under `openspec/changes/archive/`.
