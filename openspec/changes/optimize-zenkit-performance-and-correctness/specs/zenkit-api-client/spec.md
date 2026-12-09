# Spec Delta

## MODIFIED Requirements

### Requirement: Result lists are paginated

The API access layer SHALL paginate entry lists using the Zenkit `limit` and `skip` parameters, continue fetching until a short or empty page indicates completion, report how many pages were fetched, and fetch pages in a bounded concurrent window while returning them in order.

#### Scenario: All pages are collected
- **WHEN** a list endpoint returns more results than a single page
- **THEN** the caller receives all results across pages, in order

#### Scenario: Page progress is reported
- **WHEN** a caller requests more entries than one page holds
- **THEN** the caller receives the accumulated entries together with the number of pages fetched and whether more results may exist

#### Scenario: Short page ends pagination
- **WHEN** a page returns fewer entries than the page size
- **THEN** pagination stops and the caller is told no further page is expected

#### Scenario: Pages are fetched concurrently
- **WHEN** a caller requests several pages
- **THEN** the access layer issues them in a bounded concurrent window instead of one at a time

#### Scenario: Concurrent pages stay ordered
- **WHEN** pages arrive out of issue order
- **THEN** the accumulated entries are returned in list order, not completion order

### Requirement: Bounded scans report truncation

The API access layer SHALL support a bounded scan that stops at a configured page cap and returns the partial results with a truncation flag instead of failing the whole request, so search and aggregation can report partial data. A complete cached scan MAY satisfy the request without new page calls.

#### Scenario: Scan within the cap is complete
- **WHEN** a scan finishes before reaching the page cap
- **THEN** the caller receives every matching entry and a false truncation flag

#### Scenario: Scan beyond the cap is truncated
- **WHEN** a scan would need more pages than the cap allows
- **THEN** the caller receives the entries fetched so far with a true truncation flag rather than a tool error

#### Scenario: Truncated scan reports its cost
- **WHEN** a scan is truncated
- **THEN** the caller receives the number of pages fetched so it can narrow the query or report partial coverage

#### Scenario: Cached scan serves repeats
- **WHEN** a complete scan for the same list is still within its TTL
- **THEN** the caller receives the cached entries and the call reports that no pages were fetched

## ADDED Requirements

### Requirement: List schemas and entry scans are cached per list

The access layer SHALL cache a list's schema and complete entry scan in-process, keyed by base URL and list id, for configurable TTLs with a bounded entry count. Cached results SHALL report their age or source, SHALL never include credentials, and SHALL be bypassed by an explicit refresh.

#### Scenario: Repeated schema reads make no request
- **WHEN** two consecutive calls describe the same list within the schema TTL
- **THEN** only the first call fetches the list and its elements

#### Scenario: Repeated scans make no request
- **WHEN** a complete entry scan is repeated for the same list within the entries TTL
- **THEN** the second call returns the cached entries with zero pages fetched

#### Scenario: Expired entries are refetched
- **WHEN** the entries TTL has elapsed
- **THEN** the next scan fetches fresh pages

#### Scenario: Refresh bypasses the cache
- **WHEN** a caller requests a refresh
- **THEN** the server fetches fresh data and replaces the cached value

#### Scenario: Cache is bounded and list-scoped
- **WHEN** more lists are cached than the configured maximum
- **THEN** the least recently used cache entry is evicted without affecting other lists

### Requirement: Successful writes invalidate cached entries

A successful create or update SHALL invalidate the cached entry scan for that list. Cached schemas SHALL remain valid until their TTL, because writes do not change columns.

#### Scenario: Create clears the entry cache
- **WHEN** a create succeeds for a list with a cached scan
- **THEN** the next scan for that list fetches fresh entries

#### Scenario: Other lists stay cached
- **WHEN** a write succeeds for one list
- **THEN** cached entries for other lists remain available

#### Scenario: Failed writes do not claim freshness
- **WHEN** a write fails before changing data
- **THEN** the cache is not treated as refreshed by that attempt

### Requirement: Server-side filters use a confirmed payload

The access layer SHALL send a server-side filter only in a payload confirmed accepted by Zenkit. The confirmed payload is `{"AND": {"TERMS": [{"elementId": id, "modus": "equals|contains|startsWith|endsWith|isEmpty", "text": value}]}}` and applies to text conditions; other conditions are evaluated locally. When no supported term exists, or when a filter request is rejected, it SHALL fall back to a client-side evaluation over a scan and report which mode was used.

#### Scenario: Confirmed filter is sent
- **WHEN** a text filter is queried
- **THEN** the request carries `AND.TERMS` with `elementId`, `modus`, and `text`, and the result reports server-side filtering

#### Scenario: No supported term falls back to a scan
- **WHEN** a filter has only category, date, number, or checked conditions
- **THEN** the server sends no filter body, evaluates the filter locally, and reports scan mode

#### Scenario: Rejected filter falls back once
- **WHEN** a filter request is rejected with a client error
- **THEN** the server retries the query without a filter, evaluates locally, and does not surface the self-inflicted error as the tool result

#### Scenario: Fallback uses cache
- **WHEN** a filter falls back to a scan and a fresh cached scan exists
- **THEN** the fallback uses the cache rather than downloading the list again

### Requirement: Incremental reads accept updated_since

The access layer SHALL accept an `updated_since` cutoff, filter entries by their last-modified value, and report client mode because Zenkit exposes no upstream updated-since parameter.

#### Scenario: Client-side incremental filter is used
- **WHEN** a caller supplies `updated_since`
- **THEN** entries are filtered by their last-modified value and the result reports client mode

#### Scenario: Fresh-enough cache is reused
- **WHEN** the cached scan was fetched at or after the cutoff
- **THEN** the cache can satisfy the incremental query without new page calls

#### Scenario: Stale cache is refreshed
- **WHEN** the cutoff is later than the cached scan's fetch time
- **THEN** the server refreshes before filtering

### Requirement: Multi-list scans are bounded and deterministic

The access layer SHALL scan multiple lists concurrently under one configured concurrency limit and SHALL return results grouped by list in the caller's list order regardless of completion order.

#### Scenario: Lists scan in parallel
- **WHEN** a query supplies several lists
- **THEN** their scans run concurrently up to the configured limit

#### Scenario: Output order is deterministic
- **WHEN** lists finish in a different order than supplied
- **THEN** the results are returned in the supplied list order

#### Scenario: Concurrency limit is respected
- **WHEN** more lists are supplied than the configured limit
- **THEN** no more than the limit are scanned at once
