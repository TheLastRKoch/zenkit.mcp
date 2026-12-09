# Spec Delta

## MODIFIED Requirements

### Requirement: Category values resolve by name

For a categories column, the server SHALL accept a single category name or a list of category names and SHALL resolve each to its category identifier. It SHALL discover options from `elementData.predefinedCategories`, then `businessData.categories_sort`, then `businessData.categories`; dedupe by identifier; and preserve declared order. Archived or deprecated options SHALL be excluded from name resolution and descriptions while explicit identifiers remain accepted.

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

#### Scenario: Element data is preferred for category options
- **WHEN** an element carries both `elementData.predefinedCategories` and `businessData.categories`
- **THEN** the options, names, identifiers, and archived state come from `elementData.predefinedCategories`

#### Scenario: Category sort data is used when element data is missing
- **WHEN** an element has no `elementData.predefinedCategories` but has `businessData.categories_sort`
- **THEN** the options are read from that object list and ordered by `sortOrder`

#### Scenario: Archived and deprecated options are excluded
- **WHEN** a category is marked archived or carries a deprecation timestamp
- **THEN** it is omitted from descriptions and from the valid-name list, and resolving its name fails

#### Scenario: Explicit identifiers remain accepted
- **WHEN** a caller supplies a category identifier directly, including an archived one
- **THEN** the identifier is accepted and sent unchanged

#### Scenario: Duplicate identifiers are collapsed
- **WHEN** the same category identifier appears in more than one source or position
- **THEN** it appears once, in its first declared sort position

## ADDED Requirements

### Requirement: Date conditions can honor a range end

Date conditions SHALL match the entry start date by default. When a query requests spread attribution, date conditions SHALL also match an entry whose start is before the query range but whose end overlaps it.

#### Scenario: Overlapping range is included when spreading
- **WHEN** a spread query covers 2026-12-01 through 2026-12-02 and an entry starts 2026-11-28 and ends 2026-12-02
- **THEN** the entry is included and attributed only to the overlapping days

#### Scenario: Start date rules by default
- **WHEN** the same entry is queried without spread
- **THEN** it is excluded from a range that begins after its start date

#### Scenario: Missing end behaves as a point date
- **WHEN** an entry has a start date and no end date
- **THEN** range matching uses the start date in both policies

### Requirement: Category identifiers are list-scoped

Category identifiers SHALL be treated as list-specific values. The server SHALL NOT reuse a category identifier or category option set across lists, and any cached schema SHALL be keyed by list id.

#### Scenario: Identical names resolve per list
- **WHEN** two lists declare a category with the same name but different identifiers
- **THEN** each list resolves that name to its own identifier

#### Scenario: Cache does not leak categories
- **WHEN** a schema for one list is cached and another list is described
- **THEN** the second list reports only its own category options
