# Spec Delta

## MODIFIED Requirements

### Requirement: Entries tool

The server SHALL expose a `zenkit_get_entries` tool that returns a pagination envelope with `items` and `page` metadata, honoring `limit`/`skip` and `updated_since`, serving repeat reads from a TTL cache unless refreshed. Each entry SHALL carry `list_id`, `entry_id`, `id`, `uuid`, and `fields`.

#### Scenario: Entries are returned
- **WHEN** a client calls `zenkit_get_entries` with a valid list id
- **THEN** the result contains an `items` collection whose entries each carry `list_id`, `entry_id`, `id`, `uuid`, and custom column values

#### Scenario: Pagination parameters are honored
- **WHEN** a client calls `zenkit_get_entries` with a `limit` and `skip`
- **THEN** the returned entries respect the requested window and the page metadata reports that limit and skip

#### Scenario: Empty list returns no entries
- **WHEN** a client calls `zenkit_get_entries` for a list with no entries
- **THEN** the result is an empty `items` collection rather than an error

#### Scenario: Incremental reads return only changes
- **WHEN** a client supplies `updated_since`
- **THEN** only entries modified at or after that cutoff are returned and the page reports the incremental mode

#### Scenario: Cached repeat is reported
- **WHEN** a client repeats a query within the cache TTL
- **THEN** the page metadata reports a cache hit and zero pages fetched

### Requirement: List description tool

The server SHALL expose a `zenkit_describe_list` tool that returns the list's identity, every column with name, uuid, data type, and field key, every categories column's complete option set with ids, names, and archived state, the Stage options, and example field payloads. Archived and deprecated options SHALL be excluded from the option lists.

#### Scenario: Description is returned
- **WHEN** a client calls `zenkit_describe_list` for an existing list
- **THEN** the result contains the list's id, shortId, name, columns with uuids and types, and each categories column's category names

#### Scenario: Stage options are included
- **WHEN** the list has a Stage column
- **THEN** the description reports the Stage column and its ordered stage names

#### Scenario: Ambiguous list is rejected
- **WHEN** the supplied list name matches more than one list
- **THEN** the call fails listing each candidate with its id, shortId, and workspace

#### Scenario: Real categories are all reported
- **WHEN** the element carries categories in `elementData.predefinedCategories` and `businessData.categories_sort`
- **THEN** the description reports every live option with its id, in sort order, including options that were previously missed

#### Scenario: Archived options are excluded
- **WHEN** an option is archived or deprecated
- **THEN** it does not appear in the description's option list or example payload

#### Scenario: Regression counts match the recorded payload
- **WHEN** the recorded Work list element payload is described
- **THEN** Tags reports 14 options, Project 7, Priority 4, and Stage 2

### Requirement: Validated filter object

The server SHALL accept a documented `filter` object keyed by column name and mapping to a single operator object, SHALL apply it together with first-class date filters, and SHALL reject an unknown column, unknown operator, or malformed value with an actionable error. A validated filter SHALL be sent upstream only in a confirmed payload; otherwise it SHALL be evaluated locally over the cache or a scan.

#### Scenario: Supported filter is applied
- **WHEN** a client supplies a filter for a column with a supported operator and value
- **THEN** the returned entries satisfy that filter

#### Scenario: Unknown filter column is rejected
- **WHEN** a client supplies a filter keyed by a column the list does not define
- **THEN** the call fails before any request and lists the valid column names

#### Scenario: Unknown filter operator is rejected
- **WHEN** a client supplies an operator not supported for that column's data type
- **THEN** the call fails naming the operator and listing the supported operators

#### Scenario: Malformed filter value is rejected
- **WHEN** a client supplies a filter value of the wrong shape for its operator
- **THEN** the call fails describing the expected shape

#### Scenario: Rejected upstream filter does not fail the query
- **WHEN** Zenkit rejects a filter payload with a client error
- **THEN** the query is retried without a filter and evaluated locally

#### Scenario: Only confirmed operators are sent
- **WHEN** a filter contains a category, date, number, or checked condition
- **THEN** that condition is evaluated locally instead of being sent in a server filter

### Requirement: Workload aggregation tool

The server SHALL expose a `zenkit_sum_workload_by_day` tool accepting `list_id`, `workload_column`, `date_column`, `range_policy`, `due_from`, `due_to`, `due_on`, `has_time`, `timezone`, `updated_since`, and `refresh`. It SHALL total the Workload column, treating its value as hours, and report workload separately from calendar span.

#### Scenario: Durations are summed per day
- **WHEN** a client aggregates a week of entries with Workload values
- **THEN** the result reports one bucket per day with the summed workload hours and entry count for that day

#### Scenario: Range task is split across days
- **WHEN** an entry uses `range_policy="spread"` and covers parts of several days
- **THEN** only its share for each overlapping day is counted in that day's workload bucket

#### Scenario: Entries without a date are excluded
- **WHEN** an entry has no value in the workload date column
- **THEN** it contributes nothing to any day bucket

#### Scenario: Workload hours are summed per day
- **WHEN** a date-only task has Workload 2 on 2026-12-06
- **THEN** that day reports 2 workload hours and the entry is not counted as missing workload

#### Scenario: Null workload is excluded and identified
- **WHEN** an entry's Workload is null
- **THEN** it contributes nothing to the buckets and appears once in `entries_without_workload` with its identity

#### Scenario: Zero workload contributes zero
- **WHEN** an entry's Workload is explicitly 0
- **THEN** it contributes zero hours, is not reported as missing workload, and is counted separately in `zero_workload_entries`

#### Scenario: Start-day policy attributes a range to its first day
- **WHEN** a 22-hour task spans 2026-12-01 through 2026-12-31 and the policy is `start_day`
- **THEN** the whole 22 hours appear on 2026-12-01

#### Scenario: Spread policy divides a range across its days
- **WHEN** the same task uses `range_policy="spread"`
- **THEN** its hours are divided across the inclusive days of its range, approximately 0.71 hours per day

#### Scenario: Timed entries do not double count
- **WHEN** a timed entry has Workload 0.5 and a 30-minute calendar span
- **THEN** only 0.5 workload hours are counted and the span is reported separately

#### Scenario: Workload column is discovered by name
- **WHEN** `workload_column` is omitted and the list has a column named Workload
- **THEN** that column is used and reported as the source

#### Scenario: Explicit workload column is honored
- **WHEN** a client supplies `workload_column`
- **THEN** that column supplies the hours even if its name is not Workload

#### Scenario: Timed span is a fallback only without a workload column
- **WHEN** the list has no Workload column and a timed entry has no workload value
- **THEN** its calendar span is used with `workload_source: "timed_span"` and the result warns about the fallback

#### Scenario: Spread queries include overlapping ranges
- **WHEN** a spread query covers 2026-12-01 through 2026-12-02 and an entry starts 2026-11-28 and ends 2026-12-02
- **THEN** the entry contributes to 2026-12-01 and 2026-12-02 only

#### Scenario: Invalid range is rejected
- **WHEN** `due_from` is after `due_to`
- **THEN** the call fails describing the invalid range

#### Scenario: Workload and span are both reported
- **WHEN** any aggregation completes
- **THEN** each day and the total expose workload seconds/hours and span seconds/hours, plus the entry count

#### Scenario: Recorded live range check
- **WHEN** the Life list is aggregated for 2026-11-30 through 2026-12-06 in America/Costa_Rica with `start_day`
- **THEN** the result reports 25.5 total workload hours, days 0, 23, 0, 0.5, and 2 hours, and the number of null-Workload entries

#### Scenario: DST day length is respected
- **WHEN** a span crosses a daylight-saving transition
- **THEN** span seconds follow the real local day length

### Requirement: Entry search tool

The server SHALL expose a `zenkit_search_entries` tool that searches titles across one or more lists with a bounded concurrent scan, supports `updated_since` and `refresh`, and returns each match with list identity, namespaced entry identity, title, and match mode.

#### Scenario: Title substring matches
- **WHEN** a client searches for part of a title
- **THEN** entries whose title contains that text are returned with namespaced identity

#### Scenario: Exact mode narrows results
- **WHEN** a client requests exact matching
- **THEN** only entries whose normalized title equals the query are returned

#### Scenario: Multiple lists are searched
- **WHEN** a client supplies several lists
- **THEN** results from each list are returned and identified by list id and entry id

#### Scenario: Multiple lists are searched concurrently
- **WHEN** a client supplies several lists
- **THEN** their scans run concurrently, results remain grouped in the supplied list order, and entries carry list id plus entry id

#### Scenario: Blank query is rejected
- **WHEN** a client supplies an empty search term
- **THEN** the call fails with an error describing a non-empty term

#### Scenario: Incremental search filters changes
- **WHEN** a client supplies `updated_since`
- **THEN** only entries changed at or after that cutoff are returned and the result reports client mode

## ADDED Requirements

### Requirement: Read tools expose cache freshness

Read tools SHALL accept a `refresh` flag and report whether results came from cache, including the cache age or pages fetched. A refresh SHALL bypass and replace cached values.

#### Scenario: Refresh bypasses cache
- **WHEN** a client reads the same list twice with `refresh` on the second call
- **THEN** the second call fetches fresh data and reports a miss

#### Scenario: Cache metadata is reported
- **WHEN** a read is served from cache
- **THEN** the result reports the cache source and its age

#### Scenario: Cache respects list scope
- **WHEN** two lists are read
- **THEN** each reports its own cache state without sharing entries

### Requirement: Category regression uses recorded payloads

The test suite SHALL include recorded element payloads containing both `elementData` and `businessData`, and the category, description, and write-preview behaviors SHALL be verified against them.

#### Scenario: Recorded payload drives resolution
- **WHEN** the recorded element is loaded in tests
- **THEN** `zenkit_describe_list` reports its live option counts and `zenkit_create_task` previews the recorded category identifier

#### Scenario: Unknown name lists live options
- **WHEN** a caller supplies an unknown category name for the recorded element
- **THEN** the error lists the live, non-archived option names
