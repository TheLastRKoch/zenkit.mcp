# Spec Delta

## MODIFIED Requirements

### Requirement: Non-success responses become tool errors

The API access layer SHALL translate HTTP error statuses and malformed JSON responses into a tool error with an actionable message that names the failing method, API path, and status, without exposing stack traces or internal file paths.

#### Scenario: HTTP error status is surfaced as a tool error
- **WHEN** Zenkit responds with a 4xx or 5xx status
- **THEN** the caller receives a tool error that includes the failing status and a message describing how to recover

#### Scenario: Error names the failing resource
- **WHEN** a request fails against a specific list or entry
- **THEN** the tool error names the requested API path and, for a 404, the missing resource

### Requirement: Result lists are paginated

The API access layer SHALL paginate entry lists using the Zenkit `limit` and `skip` parameters, SHALL continue fetching pages until a short or empty page indicates completion, and SHALL report how many pages were fetched alongside the accumulated results.

#### Scenario: All pages are collected
- **WHEN** a list endpoint returns more results than a single page
- **THEN** the caller receives all results across pages, in order

#### Scenario: Page progress is reported
- **WHEN** a caller requests more entries than one page holds
- **THEN** the caller receives the accumulated entries together with the number of pages fetched and whether more results may exist

#### Scenario: Short page ends pagination
- **WHEN** a page returns fewer entries than the page size
- **THEN** pagination stops and the caller is told no further page is expected

## ADDED Requirements

### Requirement: Bounded scans report truncation

The API access layer SHALL support a bounded scan that stops at a configured page cap and returns the partial results with a truncation flag instead of failing the whole request, so search and aggregation can report partial data.

#### Scenario: Scan within the cap is complete
- **WHEN** a scan finishes before reaching the page cap
- **THEN** the caller receives every matching entry and a false truncation flag

#### Scenario: Scan beyond the cap is truncated
- **WHEN** a scan would need more pages than the cap allows
- **THEN** the caller receives the entries fetched so far with a true truncation flag rather than a tool error

#### Scenario: Truncated scan reports its cost
- **WHEN** a scan is truncated
- **THEN** the caller receives the number of pages fetched so it can narrow the query or report partial coverage
