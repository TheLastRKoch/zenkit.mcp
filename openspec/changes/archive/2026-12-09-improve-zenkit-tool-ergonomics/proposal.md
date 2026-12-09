# Proposal

## Why

Using the current tool surface for ordinary Zenkit work is a multi-step manual procedure: list the lists to
find an id, list columns to find element uuids, list entries to learn the raw `<uuid>_<dataType>` keys and
category ids, then hand-assemble date epochs and post. That flow is undocumented knowledge, and it fails
silently: a mistyped field key creates empty columns instead of an error, the 100-entry page boundary is
invisible, and the `filter` object is passed through without validation. Callers then spend extra reads
verifying writes and re-implementing date math, workload aggregation, and duplicate detection themselves.

This change moves that knowledge into the server so a single call can resolve a list name, a column name, a
category name, and a relative date, then report exactly what it will write before it writes anything.

## What Changes

- Add `zenkit_describe_list`, which returns a list's identity, columns (uuid, name, type), category and stage
  options, ambiguity warnings, and example payloads; resolve lists by numeric id, shortId, or unique name.
- Add `zenkit_create_task(title, list, due_date="today", timezone=..., tags=[...], start=..., end=...,
  stage=...)`, collapsing list/column/category/date discovery plus create into one call.
- Let `zenkit_create_entry`, `zenkit_update_entry`, and the new task/batch tools accept human column names and
  category names in `fields`; raw `<uuid>_<dataType>` keys remain accepted. Unknown keys, columns, categories,
  stages, and list names are rejected before any request is sent.
- Allow setting the Stage (or any categories column) on create, with an explicit value instead of an
  implicit default.
- Add first-class query filters `due_from`, `due_to`, `due_on="today"`, and `has_time`, and validate the
  pass-through `filter` object to reject malformed shapes before the request.
- Add `zenkit_sum_workload_by_day`, which aggregates date-column workload per day, splitting range tasks
  across day boundaries.
- Add `zenkit_search_entries` (title search) and `zenkit_find_duplicates` (normalized-title collisions), and
  namespace every entry identity as `(list_id, entry_id)`.
- Return pagination metadata (`returned`, `total` when known, `next_cursor`) instead of silently fetching
  pages of 100.
- Add batch create and batch update with per-item results and partial-failure reporting, plus `dry_run` and
  `stop_on_error`.
- Add `dry_run`/validate mode to every write tool so callers can preview resolved values and conflicts
  without writing.
- Add optional idempotency keys and `dedupe_on` deduplication to create paths.
- Return resolved values (list, column, date, category, stage) on writes so a verification read is not
  needed.
- Rework resolution and API errors so they name the offending field/value and list valid alternatives.
- Document user-level (non-project-cwd) server registration, rate limits and the 100-per-page behavior, and
  the Zenkit data-model footguns.

**BREAKING**: `zenkit_get_entries` and `zenkit_search_entries` return a pagination envelope
(`{"items": [...], "page": {...}}`) instead of a bare list. `zenkit_create_entry` and
`zenkit_update_entry` reject unknown field keys instead of silently forwarding them. Human date strings in
date columns are now interpreted and converted to Zenkit epochs instead of being passed through.

## Capabilities

### New Capabilities

- `zenkit-field-resolution`: resolves human-readable list, column, category, and stage names, and relative
  dates plus time zones, into Zenkit identifiers and stored values; validates them before any write; reports
  ambiguous or unknown inputs with the valid alternatives.

### Modified Capabilities

- `zenkit-tools`: the exposed tool surface gains `zenkit_describe_list`, `zenkit_create_task`, first-class
  date filters, workload aggregation, title search and duplicate detection, pagination metadata, batch
  writes, dry-run, idempotency/dedupe, resolved write results, and the richer error contract.
- `zenkit-api-client`: the access layer reports pagination progress and structure to callers, validates
  filtered/paged entry requests, and supports bounded scans used by search and aggregation.
- `project-tooling`: documentation requirements expand to cover non-project-cwd registration, API rate
  limits and page-size behavior, and Zenkit data-model caveats.

## Impact

- New modules: `src/resolution.py` (list/column/category/stage resolution), `src/dates.py` (relative dates
  and time zones), and `src/workload.py` (day buckets and range splitting).
- `src/tools/zenkit.py`: new and modified tools, name-based field normalization, pagination envelopes,
  batch/dry-run orchestration, namespaced entry results.
- `src/zenkit_api.py`: page metadata through `list_entries`, schema reads for description, bounded scan
  support, contextual error messages.
- `src/config.py`: optional `ZENKIT_TIMEZONE` default for date resolution.
- `tests/`: offline coverage for resolution, date math, filters, aggregation, batch partial failure,
  dry-run, dedupe, and pagination metadata, all with `httpx.MockTransport`.
- `README.md`, `AGENTS.md`: tool reference, operational limits, data-model footguns, and registration for
  non-project working directories.
- No new runtime dependency: `zoneinfo` is standard library; existing `httpx`/`fastmcp` versions are
  sufficient. Zenkit API calls remain read/create/update only; entry delete/move/copy stays out of scope.
