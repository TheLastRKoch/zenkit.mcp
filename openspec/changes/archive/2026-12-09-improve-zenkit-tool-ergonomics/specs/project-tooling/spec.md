# Spec Delta

## ADDED Requirements

### Requirement: Documented registration outside the project directory

The README SHALL document how to register the server so it works from clients whose working directory is not the repository — both through user-level MCP configuration and through the HTTP transport with a bearer token — including any launcher that resolves `ZENKIT_API_KEY` from the environment.

#### Scenario: User-level registration is documented
- **WHEN** a contributor follows the README from a checkout but configures a client whose working directory is elsewhere
- **THEN** the documented user-level configuration starts the server and lists its tools without referencing a project-relative path

#### Scenario: HTTP registration is documented
- **WHEN** a contributor follows the README's HTTP registration example
- **THEN** the example includes the endpoint path and the `Authorization: Bearer` header required by `ZENKIT_MCP_AUTH_TOKEN`

### Requirement: Documented API limits and request cost

The README SHALL document the 100-entry page size, that paged tools fetch pages sequentially, the request count a large scan implies (for example, 5000 entries is about 50 requests), and how the server surfaces upstream rate limiting.

#### Scenario: Page size and cost are documented
- **WHEN** a reader looks up entry paging in the README
- **THEN** it states the 100-entry page size and gives the approximate request count for a multi-thousand-entry scan

#### Scenario: Rate-limiting behavior is documented
- **WHEN** a reader looks up rate limits
- **THEN** the README states how a rate-limited request is reported and that the server does not retry automatically

### Requirement: Documented data-model caveats

The README SHALL document the Zenkit data-model caveats that affect tool use: duplicate list names, ids that are not globally unique, the inconsistent use of Project and Tags categories across lists, workload aggregation for entries whose date range spans days, and the namespaced entry identity.

#### Scenario: Reader learns the caveats before writing
- **WHEN** a reader consults the README before creating or updating entries
- **THEN** it explains duplicate list names, non-global ids, Project-versus-Tags differences, workload splitting across days, and that entries are identified by list id plus entry id
