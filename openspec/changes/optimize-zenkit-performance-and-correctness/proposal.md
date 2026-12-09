# Proposal

## Why

Version 3 works but makes the common read path expensive and reports the wrong quantity for workload. Live use shows 5-second single-list queries and an 8.5-second two-list search because every filtered read downloads pages of 100 with a filter body that Zenkit rejects with HTTP 400; every write also re-fetches the list schema twice. Worse, live category definitions live in `elementData.predefinedCategories` and `businessData.categories_sort` (not only `businessData.categories`), so names miss archived/current options, and `zenkit_sum_workload_by_day` sums calendar span from a null `_duration` field instead of the Workload column: on real data it returned 0.5 h and 9 dropped entries where the Workload total was 25.5 h.

Performance work without the two correctness fixes would just make wrong answers faster, so this change does both.

## What Changes

- **Server-side filtering**: stop sending the rejected `{"AND": {"TERMS": ...}}` body. Confirm Zenkit's accepted filter/search contract with a recorded request, send only that shape, and fall back to a client-side evaluation over cache when no server-side contract is available. A rejected filter request must not fail the tool call.
- **List-scoped caching**: cache list schemas (list + elements) and full entry scans per `list_id` with TTL, bounded size, and invalidation on writes; add `refresh=True` to bypass. Configurable through environment variables. Schema caching fixes both latency and the current double schema fetch per write.
- **Concurrent I/O**: fetch pages in a bounded speculative window and scan multiple lists in parallel with a shared concurrency limit; results stay deterministic and ordered.
- **Incremental reads**: add `updated_since` to entry queries, search, and workload. Use a confirmed upstream timestamp filter when Zenkit exposes one; otherwise filter on the entry's last-modified value over a cached scan and report which mode was used.
- **Category correctness**: resolve categories from `elementData.predefinedCategories`, then `businessData.categories_sort`, then `businessData.categories`; preserve `sortOrder`, dedupe by id, carry `isArchived`/`archived`/`deprecated_at`, and exclude archived/deprecated options from name resolution and descriptions.
- **Workload correctness**: aggregate the Workload column (hours → seconds) instead of the null `_duration`; add `workload_column`, `range_policy` (`start_day` default, `spread`), range-overlap filtering, `entries_without_workload` with identities, and separate `workload_hours` and `span_hours`. Fall back to timed span only when the list has no Workload column.
- Document cache TTLs, `refresh`, `updated_since`, server-filter availability, and the new workload semantics.

**BREAKING**: `zenkit_sum_workload_by_day` changes meaning and output (`entries_without_workload`, workload vs span, `range_policy`, calendar-span fallback conditions). Paged reads may return data up to the entries TTL unless `refresh=True` is passed, so callers that require freshness must opt in to a refresh.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `zenkit-api-client`: request caching, bounded concurrent page fetches, confirmed server-side filter payloads with a safe fallback, and incremental-read support.
- `zenkit-tools`: `updated_since`, `refresh`, cache-aware query results, corrected category options, and the rewritten workload tool contract.
- `zenkit-field-resolution`: category discovery precedence, archived/deprecated handling, stable ordering, and range-aware date filtering for workload spread.
- `project-tooling`: documentation of TTLs, freshness controls, server-filter limitations, and workload semantics.

## Impact

- New module: `src/cache.py` (async TTL cache and invalidation).
- `src/zenkit_api.py`: confirmed filter payload, concurrent page windows, cache hooks, incremental query plumbing.
- `src/resolution.py`: category extraction and range-aware date conditions.
- `src/workload.py`: workload source, range policies, workload/span separation.
- `src/tools/zenkit_support.py`, `zenkit_entries.py`, `zenkit_lists.py`, `zenkit_writes.py`: cache-aware schema/entry access, `refresh`/`updated_since`, workload parameters, write invalidation.
- `src/config.py`: cache TTL, cache size, and concurrency settings.
- `tests/`: recorded real payload fixtures for categories and filters, TTL/invalidation, concurrency, incremental reads, and rewritten workload cases.
- `README.md`, `AGENTS.md`: cache/freshness, server-filter behavior, workload definition.
- No new runtime dependency: `asyncio`, `base64`, and `hashlib` are standard library; `uv`/`ruff`/`pytest` stay as configured.
