# Spec Delta

## ADDED Requirements

### Requirement: Documented cache and freshness controls

The README SHALL document the schema and entry cache TTLs, the environment variables that configure them, the `refresh` flag, write invalidation, and the fact that caches are process-local and list-scoped.

#### Scenario: Reader can control freshness
- **WHEN** a reader needs fresher data than the default TTL
- **THEN** the README explains `refresh` and the TTL environment variables

#### Scenario: Reader understands cache scope
- **WHEN** a reader looks up caching behavior
- **THEN** the README states that caches are per process and per list, and that writes invalidate that list's entries

### Requirement: Documented server-filter and request-cost behavior

The README SHALL document which filtering runs server-side, what happens when no confirmed server-side filter is available, how rejected filters fall back, and how caching and concurrency change the request count of scans and multi-list searches.

#### Scenario: Reader can predict query cost
- **WHEN** a reader plans a filtered scan or a multi-list search
- **THEN** the README explains server-side versus fallback filtering, the page size, the concurrency limit, and the effect of a cache hit

#### Scenario: Rejected filters are explained
- **WHEN** a reader sees a filter fall back to a scan
- **THEN** the README states that the server does not send unconfirmed filter payloads and never surfaces a self-inflicted rejection as the query result

### Requirement: Documented workload semantics

The README SHALL document that `zenkit_sum_workload_by_day` totals the Workload column in hours, supports `start_day` and `spread`, reports workload and calendar span separately, identifies entries without workload, and falls back to timed span only when no Workload column exists.

#### Scenario: Reader can reproduce a workload total
- **WHEN** a reader follows the workload documentation with a list whose tasks have Workload values
- **THEN** the documented fields and policies explain the per-day and total hours shown by the tool

#### Scenario: Reader understands missing workload
- **WHEN** an entry has no Workload value
- **THEN** the README explains that it is excluded and listed in `entries_without_workload`
