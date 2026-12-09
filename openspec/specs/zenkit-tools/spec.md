# zenkit-tools Specification

## Purpose

Defines the tool surface the server exposes to MCP clients, starting with a credential-safe Zenkit connection status tool that works before real API integration exists.

## Requirements

### Requirement: Connection status tool

The server SHALL expose a tool named `zenkit_connection_status` that accepts no arguments and reports whether Zenkit credentials are configured, along with the effective Zenkit API base URL.

#### Scenario: No credentials configured
- **WHEN** a client calls `zenkit_connection_status` while no Zenkit API key is present
- **THEN** the result reports `configured` as `false` and includes the effective API base URL, without failing

#### Scenario: Credentials configured
- **WHEN** a client calls `zenkit_connection_status` while a Zenkit API key is present
- **THEN** the result reports `configured` as `true` and includes the effective API base URL

### Requirement: Credential configuration sources

The server SHALL read the Zenkit API key from the `ZENKIT_API_KEY` environment variable and the API base URL from `ZENKIT_API_BASE_URL`, using `https://zenkit.com/api/v1` when the base URL is not set.

#### Scenario: Default base URL is applied
- **WHEN** no base URL is configured and `zenkit_connection_status` is called
- **THEN** the reported API base URL is `https://zenkit.com/api/v1`

#### Scenario: Overridden base URL is applied
- **WHEN** `ZENKIT_API_BASE_URL` is set to a valid HTTPS URL and `zenkit_connection_status` is called
- **THEN** the reported API base URL matches the configured value

### Requirement: Credentials are never exposed

The server SHALL NOT return, log, or otherwise expose the Zenkit API key value in tool results, error messages, or standard error output.

#### Scenario: API key is not echoed
- **WHEN** `zenkit_connection_status` is called while a Zenkit API key is set
- **THEN** the tool result and captured server logs contain no occurrence of that key value

### Requirement: Malformed base URL is reported as a tool error

The server SHALL reject a configured API base URL that is not an absolute HTTP or HTTPS URL by returning a tool error with an actionable message instead of returning a normal result.

#### Scenario: Invalid base URL produces a tool error
- **WHEN** `ZENKIT_API_BASE_URL` is set to a value without a host or with a non-HTTP scheme and the tool is called
- **THEN** the call fails as a tool error whose message explains that the base URL must be an absolute HTTP or HTTPS URL

### Requirement: Tool discovery metadata

Every exposed tool SHALL be discoverable through MCP tool listing with a short snake_case name, a description of its purpose, and an input schema generated from its typed parameters.

#### Scenario: Clients can discover the tool
- **WHEN** a client lists the server's tools
- **THEN** `zenkit_connection_status` appears with a non-empty description and an input schema that declares no required properties

### Requirement: No network access during scaffold operations

The scaffold SHALL NOT perform outbound network requests when starting or when serving `zenkit_connection_status`, leaving real Zenkit API calls to a later change.

#### Scenario: Status check performs no HTTP calls
- **WHEN** `zenkit_connection_status` is called with any credential configuration
- **THEN** no outbound HTTP request is made

### Requirement: Tool error contract

Tools that cannot complete SHALL surface an MCP tool error with a user-actionable message and SHALL NOT return stack traces, internal file paths, or raw exception text to clients. When the failure is rejected input, the message SHALL identify the offending field or value and list the valid alternatives.

#### Scenario: Tool failure is client-safe
- **WHEN** any exposed tool encounters a failure it cannot resolve
- **THEN** the client receives a tool error containing guidance to fix the problem and no traceback or internal path

#### Scenario: Rejected input names the offending value
- **WHEN** a tool rejects a list, column, category, stage, date, or filter value
- **THEN** the error names that input and lists the valid alternatives

### Requirement: Current user tool

The server SHALL expose a `zenkit_get_current_user` tool that returns the authenticated Zenkit user's identity, validating the configured API key against Zenkit. The result SHALL exclude the API key and any other credential-bearing field present in the upstream payload.

#### Scenario: Valid credentials return the user
- **WHEN** a client calls `zenkit_get_current_user` with a valid API key
- **THEN** the result contains the authenticated user's id and display name

#### Scenario: API key is never returned
- **WHEN** a client calls `zenkit_get_current_user` and Zenkit includes the caller's API key in its user payload
- **THEN** the result contains no field carrying that key value and no fragment of it

#### Scenario: Invalid credentials fail as a tool error
- **WHEN** a client calls `zenkit_get_current_user` with an invalid API key
- **THEN** the call fails with a tool error indicating the credentials were rejected

### Requirement: List discovery tool
The server SHALL expose a `zenkit_list_lists` tool that returns the lists the authenticated user can access, including each list's id and name.

#### Scenario: Accessible lists are returned
- **WHEN** a client calls `zenkit_list_lists`
- **THEN** the result is a collection of lists, each carrying an id and a name

### Requirement: Single list tool
The server SHALL expose a `zenkit_get_list` tool that returns a single list by id.

#### Scenario: Existing list is returned
- **WHEN** a client calls `zenkit_get_list` with a valid list id
- **THEN** the result contains that list's id and name

#### Scenario: Unknown list fails as a tool error
- **WHEN** a client calls `zenkit_get_list` with a list id that does not exist
- **THEN** the call fails with a tool error

### Requirement: Custom column tool

The server SHALL expose a `zenkit_list_columns` tool that returns a list's custom columns, each with an identifier, a name, and a data type. When Zenkit omits or nulls its own type field, the reported data type SHALL be derived from the column definition.

#### Scenario: Columns are returned
- **WHEN** a client calls `zenkit_list_columns` with a valid list id
- **THEN** the result is a collection of columns, each carrying an identifier and a name, and a non-empty data type whenever the definition exposes a value type

#### Scenario: Data type is derived when Zenkit omits it
- **WHEN** a column's upstream type field is null and the column definition carries its values under a typed key
- **THEN** the reported data type is that key, so text, date, label, person, file, number, and reference columns are distinguishable

#### Scenario: Columns without a value type do not guess
- **WHEN** a column's definition carries no value payload, such as a created-at or last-updated system column
- **THEN** the reported data type is null rather than an invented value

#### Scenario: Data type matches the entry field-key suffix
- **WHEN** a client reads a column and then reads entries from the same list
- **THEN** the reported data type equals the suffix of the entry field key built from that column

### Requirement: Entries tool

The server SHALL expose a `zenkit_get_entries` tool that returns a pagination envelope containing `items` and `page` metadata rather than a bare list. It SHALL honor `limit`/`skip`, and each entry SHALL carry `list_id`, `entry_id`, `id`, `uuid`, and `fields`.

#### Scenario: Entries are returned
- **WHEN** a client calls `zenkit_get_entries` with a valid list id
- **THEN** the result contains an `items` collection whose entries each carry `list_id`, `entry_id`, `id`, `uuid`, and custom column values

#### Scenario: Pagination parameters are honored
- **WHEN** a client calls `zenkit_get_entries` with a `limit` and `skip`
- **THEN** the returned entries respect the requested window and the page metadata reports that limit and skip

#### Scenario: Empty list returns no entries
- **WHEN** a client calls `zenkit_get_entries` for a list with no entries
- **THEN** the result is an empty `items` collection rather than an error

### Requirement: Single entry tool

The server SHALL expose a `zenkit_get_entry` tool that returns a single entry by list id and entry id, with the entry carrying `list_id`, `entry_id`, `id`, `uuid`, and `fields`.

#### Scenario: Existing entry is returned
- **WHEN** a client calls `zenkit_get_entry` with a valid list id and entry id
- **THEN** the result contains that entry's id, namespaced identity, and custom column values

### Requirement: Create entry tool

The server SHALL expose a `zenkit_create_entry` tool that creates an entry from `fields` keyed by column name or raw `<uuid>_<dataType>` key, resolving category names and rejecting unknown keys before any request. It SHALL return the created entry with its namespaced identity and the values actually stored.

#### Scenario: Entry is created
- **WHEN** a client calls `zenkit_create_entry` with a valid list id and column values
- **THEN** a new entry is created and the result contains the new entry's identifier

#### Scenario: Column names are accepted
- **WHEN** a client supplies `fields` keyed by column name instead of raw keys
- **THEN** the entry is created with the values mapped to each column's field key

#### Scenario: Unknown field key is rejected before the request
- **WHEN** a client supplies a field key or column name that the list does not define
- **THEN** no create request is sent and the call fails naming the offending key and listing valid columns

### Requirement: API-backed tools require configuration
API-backed tools SHALL fail with a tool error instructing the user to configure `ZENKIT_API_KEY` when no key is configured, rather than performing an unauthenticated request.

#### Scenario: Unconfigured API tool fails with guidance
- **WHEN** a client calls any API-backed tool while no API key is configured
- **THEN** the call fails with a tool error referencing `ZENKIT_API_KEY`

### Requirement: API-backed tool discovery

The new API-backed tools SHALL be discoverable through MCP tool listing with a `zenkit_`-prefixed snake_case name, a description, and an input schema generated from typed parameters.

#### Scenario: New tools are discoverable
- **WHEN** a client lists the server's tools
- **THEN** `zenkit_get_current_user`, `zenkit_list_lists`, `zenkit_get_list`, `zenkit_describe_list`, `zenkit_list_columns`, `zenkit_get_entries`, `zenkit_get_entry`, `zenkit_search_entries`, `zenkit_find_duplicates`, `zenkit_sum_workload_by_day`, `zenkit_create_task`, `zenkit_create_entry`, `zenkit_update_entry`, `zenkit_batch_create_entries`, and `zenkit_batch_update_entries` all appear with a description and an input schema

### Requirement: Secrets never appear in tool results
No API-backed tool SHALL include the configured API key in its results, error messages, or logs.

#### Scenario: Key is absent from results
- **WHEN** any API-backed tool runs while a key is configured
- **THEN** the key value does not appear in the tool result or captured logs

### Requirement: Update entry tool

The server SHALL expose a `zenkit_update_entry` tool that applies `fields` keyed by column name or raw key to an existing entry, resolving category names, rejecting unknown keys, and supporting `dry_run`. It SHALL return the updated entry with its namespaced identity and the values actually stored.

#### Scenario: Entry is updated
- **WHEN** a client calls `zenkit_update_entry` with a valid list id, a valid entry id, and column values
- **THEN** the entry's custom column values are updated and the result contains the entry's id, uuid, and updated fields

#### Scenario: Date and time are scheduled in one call
- **WHEN** a client supplies a date value together with the scheduling metadata that marks the date as timed and sets its end
- **THEN** the entry is stored as a timed entry with that start and end, and the result reflects the new values

#### Scenario: Unknown entry fails as a tool error
- **WHEN** a client calls `zenkit_update_entry` with an entry id that does not exist in the list
- **THEN** the call fails with a tool error identifying the missing resource

#### Scenario: Empty update is rejected
- **WHEN** a client calls `zenkit_update_entry` without any column values
- **THEN** the call fails with a tool error before any request is sent

#### Scenario: Unconfigured API tool fails with guidance
- **WHEN** a client calls `zenkit_update_entry` while no API key is configured
- **THEN** the call fails with a tool error referencing `ZENKIT_API_KEY`

### Requirement: Update tool is discoverable
The update tool SHALL be discoverable through MCP tool listing with a `zenkit_`-prefixed snake_case name, a description derived from its docstring, and an input schema generated from typed parameters.

#### Scenario: Update tool appears in the tool list
- **WHEN** a client lists the server's tools
- **THEN** `zenkit_update_entry` is present with a description and a schema accepting a list id, an entry id, and a mapping of column values

#### Scenario: Failure messages stay actionable
- **WHEN** an update request fails because Zenkit rejects the credentials or the payload
- **THEN** the client receives a tool error describing the failure without stack traces or internal paths

### Requirement: List description tool

The server SHALL expose a `zenkit_describe_list` tool that accepts a list reference (id, shortId, or unique name) and returns the list's identity, its columns with name, uuid, and data type, each categories column's category names and ids, the Stage column with its stage names, and example field payloads.

#### Scenario: Description is returned
- **WHEN** a client calls `zenkit_describe_list` for an existing list
- **THEN** the result contains the list's id, shortId, name, columns with uuids and types, and each categories column's category names

#### Scenario: Stage options are included
- **WHEN** the list has a Stage column
- **THEN** the description reports the Stage column and its ordered stage names

#### Scenario: Ambiguous list is rejected
- **WHEN** the supplied list name matches more than one list
- **THEN** the call fails listing each candidate with its id, shortId, and workspace

### Requirement: Task creation tool

The server SHALL expose a `zenkit_create_task` tool accepting `title`, `list`, `due_date="today"`, optional `start`/`end`, `timezone`, `tags`, `stage`, `fields`, and `dry_run`, which resolves every input and creates the entry in one call.

#### Scenario: Task is created in one call
- **WHEN** a client calls `zenkit_create_task` with a title, list name, relative due date, time zone, tags, and a start and end time
- **THEN** one entry is created with the resolved title, list, date, timed slot, and category values, and the result reports the resolved values

#### Scenario: Due date defaults to today
- **WHEN** a client omits `due_date`
- **THEN** the task's due date is the current local day in the effective time zone

#### Scenario: Invalid tag is rejected
- **WHEN** a client supplies a tag that the tags column does not define
- **THEN** the call fails before any request, names the tag, and lists the valid category names

#### Scenario: Dry run creates nothing
- **WHEN** a client calls `zenkit_create_task` with `dry_run` enabled
- **THEN** the resolved values are returned and no create request is sent

### Requirement: First-class date filters

The server SHALL support `due_from`, `due_to`, `due_on`, and `has_time` on entry queries and workload aggregation, resolving relative dates with the query time zone and treating `due_on` and `due_to` as inclusive local days.

#### Scenario: Due on today matches today only
- **WHEN** a client queries with `due_on="today"`
- **THEN** entries whose due date falls on the current local day are returned and entries on adjacent days are not

#### Scenario: Range is inclusive at both ends
- **WHEN** a client queries with `due_from` and `due_to`
- **THEN** entries due on either boundary day are included

#### Scenario: Timed filter selects timed or date-only entries
- **WHEN** a client queries with `has_time` set to true or false
- **THEN** only entries whose due value has the matching timed flag are returned

#### Scenario: Missing date column is rejected
- **WHEN** a client supplies a due filter for a list with no date column
- **THEN** the call fails naming the supplied filter and listing the list's date columns

### Requirement: Validated filter object

The server SHALL accept a documented `filter` object keyed by column name and mapping to a single operator object, SHALL apply it together with the first-class date filters, and SHALL reject an unknown column, unknown operator, or malformed value with an actionable error.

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

### Requirement: Pagination metadata

Every paginated tool SHALL report `returned`, `limit`, `skip`, `total` when known, and `next_cursor` when more results may exist, and SHALL accept a `cursor` that resumes from a previously returned `next_cursor`.

#### Scenario: Short page ends pagination
- **WHEN** a request returns fewer entries than requested
- **THEN** `next_cursor` is null

#### Scenario: Full page yields a cursor
- **WHEN** a request fills the requested limit and more entries may exist
- **THEN** the page metadata contains a non-null `next_cursor`

#### Scenario: Cursor resumes the sequence
- **WHEN** a client passes a returned `next_cursor` as `cursor`
- **THEN** the next call continues after the last returned entry without duplicates

#### Scenario: Total is reported when known
- **WHEN** a request completes a bounded scan of the list
- **THEN** the page metadata reports the total number of matching entries

### Requirement: Workload aggregation tool

The server SHALL expose a `zenkit_sum_workload_by_day` tool that totals date-column workload per day for a list, date range, and time zone, splitting entries whose timed range spans several days across those days.

#### Scenario: Durations are summed per day
- **WHEN** a client aggregates a week of timed entries
- **THEN** the result reports one bucket per day with the summed duration and entry count for that day

#### Scenario: Range task is split across days
- **WHEN** an entry's timed range covers parts of several days
- **THEN** only the overlapping duration is counted in each day's bucket

#### Scenario: Entries without a date are excluded
- **WHEN** an entry has no value in the workload date column
- **THEN** it contributes nothing to any day bucket

#### Scenario: Invalid range is rejected
- **WHEN** `due_from` is after `due_to`
- **THEN** the call fails describing the invalid range

### Requirement: Entry search tool

The server SHALL expose a `zenkit_search_entries` tool that searches entry titles across one or more lists, matching case-insensitively and supporting exact and substring modes, and returns each match with its `list_id`, `entry_id`, list name, title, and match mode.

#### Scenario: Title substring matches
- **WHEN** a client searches for part of a title
- **THEN** entries whose title contains that text are returned with namespaced identity

#### Scenario: Exact mode narrows results
- **WHEN** a client requests exact matching
- **THEN** only entries whose normalized title equals the query are returned

#### Scenario: Multiple lists are searched
- **WHEN** a client supplies several lists
- **THEN** results from each list are returned and identified by list id and entry id

#### Scenario: Blank query is rejected
- **WHEN** a client supplies an empty search term
- **THEN** the call fails with an error describing a non-empty term

### Requirement: Duplicate detection tool

The server SHALL expose a `zenkit_find_duplicates` tool that groups entries of a list by normalized title, optionally combined with another column, and reports every group with more than one entry and its namespaced identities.

#### Scenario: Duplicate titles are grouped
- **WHEN** several entries share a normalized title
- **THEN** the result reports one group per duplicated title with each entry's identity

#### Scenario: Unique titles are omitted
- **WHEN** no normalized title repeats
- **THEN** the result is an empty group collection rather than an error

#### Scenario: Comparison column is honored
- **WHEN** a client supplies an additional column for comparison
- **THEN** entries are grouped only when both the normalized title and that column's value match

### Requirement: Batch create tool

The server SHALL expose a `zenkit_batch_create_entries` tool that accepts a list of items and returns one result per item in input order, reporting success, skipped, or failure with the item index and entry identity, and continuing past failures unless `stop_on_error` is set.

#### Scenario: Every item succeeds
- **WHEN** a client submits several valid items
- **THEN** each item reports `created` with its namespaced entry identity

#### Scenario: Partial failure is reported per item
- **WHEN** some items fail validation or the API rejects them
- **THEN** successful items are reported as created, failing items report their index and error, and the overall call still returns results

#### Scenario: Stop on error halts the batch
- **WHEN** a client enables `stop_on_error`
- **THEN** processing stops after the first failing item and the remaining items report `not_attempted`

#### Scenario: Batch is dry-run
- **WHEN** a batch is submitted with `dry_run`
- **THEN** every item reports its resolved preview and no request is sent

### Requirement: Batch update tool

The server SHALL expose a `zenkit_batch_update_entries` tool that accepts list ids and entry references with fields, returning one result per update in input order with per-item success or failure and continuing past failures unless `stop_on_error` is set.

#### Scenario: Every update succeeds
- **WHEN** a client submits several valid updates
- **THEN** each update reports `updated` with its namespaced entry identity

#### Scenario: Partial failure is reported per update
- **WHEN** one entry id does not exist
- **THEN** that item reports its index and error while the other updates are applied and reported

#### Scenario: Missing entry identity is rejected before the request
- **WHEN** an update item omits both `entry_id` and a resolvable title or key
- **THEN** that item fails validation before any request and the error names the item index

### Requirement: Dry-run mode

Every tool that writes SHALL accept a `dry_run` flag; when enabled it SHALL resolve and validate all inputs, report the values and identifiers it would use, and SHALL NOT send any write request.

#### Scenario: Dry run reports resolved values
- **WHEN** a client calls a write tool with `dry_run` enabled
- **THEN** the result contains the resolved fields, list, date values, category ids, and warnings, and no create or update request is sent

#### Scenario: Dry run still validates
- **WHEN** a client calls a write tool with `dry_run` enabled and an unknown column
- **THEN** the call fails with the same resolution error it would raise without dry run

### Requirement: Idempotent and deduplicated creates

Create tools SHALL accept an optional `idempotency_key` and an optional `dedupe_on` column set. A repeated key SHALL return the original result instead of creating a second entry, and when `dedupe_on` matches an existing entry the create SHALL report the existing entry as `skipped`.

#### Scenario: Repeated idempotency key does not duplicate
- **WHEN** a client repeats a create with the same `idempotency_key`
- **THEN** the original entry identity is returned and no second entry is created

#### Scenario: Dedupe matches an existing entry
- **WHEN** a client creates with `dedupe_on` and an existing entry matches every supplied column
- **THEN** the result reports `skipped` with the existing entry's namespaced identity

#### Scenario: Dedupe does not match
- **WHEN** no entry matches every `dedupe_on` column
- **THEN** the entry is created normally

#### Scenario: Idempotency scope is documented
- **WHEN** the server cannot guarantee idempotency across restarts or processes
- **THEN** the documentation states that the guarantee is best effort within the running server

### Requirement: Resolved write results

Create and update results SHALL include the resolved list identity, column keys, field names, date forms, category and stage identifiers, and the stored values, so a verification read is not required.

#### Scenario: Write reports resolved fields
- **WHEN** a write succeeds
- **THEN** the result contains both the submitted names and the resolved Zenkit keys and identifiers

#### Scenario: Existing fields are reported unchanged
- **WHEN** an update changes only some columns
- **THEN** the result reports the updated values without omitting the entry's other stored values

### Requirement: Time zone on read tools

Read tools that return date values SHALL accept a `timezone` parameter and SHALL report each date value in both local and UTC form while preserving the raw stored value.

#### Scenario: Dates are returned in both forms
- **WHEN** a client reads entries with a time zone
- **THEN** every date value carries its local and UTC representations alongside the raw value

#### Scenario: Default zone is applied
- **WHEN** a client omits the time zone
- **THEN** `ZENKIT_TIMEZONE` is used when set and UTC otherwise
