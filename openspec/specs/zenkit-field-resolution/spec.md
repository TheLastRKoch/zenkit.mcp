# zenkit-field-resolution Specification

## Purpose
Resolves human-readable list, column, category, stage, and date input into the Zenkit identifiers and stored
values a request needs, so callers can work with names while the server rejects ambiguous or unknown input
before any write occurs.

## Requirements

### Requirement: Lists resolve by id, shortId, or unique name

The server SHALL resolve a list reference given as a numeric id, a list shortId, or a full list name, and SHALL reject an ambiguous name with an error that lists every matching list with its id, shortId, and workspace.

#### Scenario: List name resolves
- **WHEN** a caller supplies a list name that matches exactly one accessible list
- **THEN** the request targets that list's id

#### Scenario: List shortId resolves
- **WHEN** a caller supplies a shortId that matches exactly one accessible list
- **THEN** the request targets that list's id

#### Scenario: Duplicate list name is rejected
- **WHEN** a caller supplies a list name shared by more than one accessible list
- **THEN** the call fails with an error naming the duplicate name and listing each candidate's id, shortId, and workspace

#### Scenario: Unknown list is rejected
- **WHEN** a caller supplies a list name or shortId that matches no accessible list
- **THEN** the call fails with an error naming the supplied value and listing the available list names

### Requirement: Columns resolve by name

The server SHALL map a column reference given as a column name to that column's `<uuid>_<dataType>` field key, matching case-insensitively and ignoring surrounding whitespace, and SHALL continue to accept an already-valid field key that matches a column of the list.

#### Scenario: Column name maps to its field key
- **WHEN** a caller supplies `Due` for a list with a date column named `Due`
- **THEN** the value is sent under that column's `<uuid>_date` key

#### Scenario: Raw field key is still accepted
- **WHEN** a caller supplies a `<uuid>_<dataType>` key that matches a column of the list
- **THEN** the value is sent under that same key

#### Scenario: Duplicate column name is rejected
- **WHEN** two columns of the same list share the supplied name
- **THEN** the call fails with an error naming the column and listing both candidate uuids

#### Scenario: Unknown column is rejected
- **WHEN** a caller supplies a column name or key that matches no column of the list
- **THEN** the call fails before any request and lists the valid column names

### Requirement: Category values resolve by name

For a categories column, the server SHALL accept a single category name or a list of category names and SHALL resolve each to its category identifier, rejecting any name that is not a category of that column.

#### Scenario: Category names resolve to identifiers
- **WHEN** a caller supplies `["Security & Compliance"]` for a categories column containing that category
- **THEN** the value is sent as the matching category identifier

#### Scenario: Multiple category names resolve
- **WHEN** a caller supplies several category names for one categories column
- **THEN** every name is resolved and sent in the caller's order

#### Scenario: Unknown category is rejected
- **WHEN** a caller supplies a category name not declared by that column
- **THEN** the call fails before any request, names the offending category, and lists the column's valid category names

#### Scenario: Category names are rejected on a non-category column
- **WHEN** a caller supplies category names for a column whose data type is not `categories`
- **THEN** the call fails with an error naming the column, its data type, and the columns that accept category names

### Requirement: Stage is settable on create and update

The server SHALL accept a stage name or stage id for a list's Stage column, or for an explicitly named categories column, and SHALL apply it on create and update. When no stage is supplied, the server SHALL leave Zenkit's default stage untouched.

#### Scenario: Stage is set on create
- **WHEN** a caller creates an entry with `stage` set to a valid stage name
- **THEN** the created entry carries that stage's identifier

#### Scenario: Stage targets an explicitly named categories column
- **WHEN** a caller supplies a stage together with an explicit categories column name
- **THEN** the stage is resolved against that column's categories

#### Scenario: Unknown stage is rejected
- **WHEN** a caller supplies a stage name that the Stage column does not define
- **THEN** the call fails before any request and lists the valid stage names

#### Scenario: Omitted stage keeps the default
- **WHEN** a caller omits `stage` while creating an entry
- **THEN** no stage value is sent and Zenkit's default applies

### Requirement: Relative dates resolve in a time zone

The server SHALL accept ISO 8601 dates and datetimes plus the relative tokens `today`, `tomorrow`, `yesterday`, `now`, and signed day or week offsets such as `+3d` and `-2w`, resolving each against the supplied time zone rather than the host clock's zone.

#### Scenario: Today resolves to the local current day
- **WHEN** a caller supplies `due_date="today"` with a time zone
- **THEN** the resolved date is the current calendar day in that time zone

#### Scenario: Offset resolves against the local date
- **WHEN** a caller supplies `+3d` with a time zone
- **THEN** the resolved date is three local days after the current day in that time zone

#### Scenario: ISO datetime is accepted
- **WHEN** a caller supplies an ISO 8601 date or datetime
- **THEN** the value is resolved to that instant or local day without reinterpretation in another zone

#### Scenario: Invalid date is rejected with guidance
- **WHEN** a caller supplies a date string the server cannot parse
- **THEN** the call fails naming the supplied value and listing the accepted forms

### Requirement: Time zones accept IANA names and fixed offsets

The server SHALL accept IANA time zone names and fixed-offset forms such as `UTC-06:00` and `GMT-6`, SHALL default to `ZENKIT_TIMEZONE` when set and to UTC otherwise, and SHALL reject an unrecognized zone with an actionable error naming `ZENKIT_TIMEZONE` and the accepted forms.

#### Scenario: IANA time zone is applied
- **WHEN** a caller supplies `America/Denver`
- **THEN** local dates and times are resolved with that zone's rules, including daylight saving changes

#### Scenario: Fixed offset is applied
- **WHEN** a caller supplies `GMT-6` or `UTC-06:00`
- **THEN** local dates and times are resolved with a fixed six-hour offset behind UTC

#### Scenario: Configured default is used
- **WHEN** a caller omits the time zone and `ZENKIT_TIMEZONE` is set
- **THEN** the configured zone is used

#### Scenario: Unrecognized zone is rejected
- **WHEN** a caller supplies a time zone name or offset the server cannot parse
- **THEN** the call fails naming the supplied value and the accepted forms, and references `ZENKIT_TIMEZONE`

### Requirement: Date values are stored with local and UTC forms

The server SHALL convert a resolved date into Zenkit's stored date representation using the supplied time zone, SHALL set the end and timed flag for timed values, and SHALL report the resolved value in both local and UTC form in the tool result.

#### Scenario: Date-only value is stored at local start of day
- **WHEN** a caller supplies a date without times
- **THEN** the stored value is that day's start in the supplied zone, the timed flag is false, and the result reports local and UTC forms

#### Scenario: Timed value stores start, end, and duration
- **WHEN** a caller supplies a date with a start and end time
- **THEN** the stored value carries both instants, the timed flag is true, and the result reports the duration

#### Scenario: Local and UTC forms agree
- **WHEN** any date value is resolved
- **THEN** its local form interpreted in the supplied zone equals its UTC form

### Requirement: Invalid input never reaches a write

Before sending any create or update request, the server SHALL validate every list, column, category, stage, and date reference and SHALL fail without performing the request when any reference is unknown or ambiguous.

#### Scenario: Unknown field blocks the write
- **WHEN** a caller supplies one unknown column among otherwise valid fields
- **THEN** no create or update request is sent and the call fails naming the unknown column

#### Scenario: Valid input proceeds
- **WHEN** every supplied reference resolves
- **THEN** the write is performed with the resolved identifiers and values

### Requirement: Resolution errors name the input and its alternatives

A resolution failure SHALL identify the offending input path and value, such as `fields["Due"]` or `list`, and SHALL list the valid alternatives, without stack traces, internal file paths, or raw exception text.

#### Scenario: Typo lists valid columns
- **WHEN** a caller supplies `fields["Tiitle"]`
- **THEN** the error names that path and value and lists the list's column names

#### Scenario: Ambiguity lists candidates
- **WHEN** a list name matches several lists
- **THEN** the error lists each candidate's id, shortId, and workspace
