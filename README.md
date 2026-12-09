# zenkit.mcp

MCP server exposing Zenkit project management tools to AI agents, built with [FastMCP](https://gofastmcp.com) and managed with [uv](https://docs.astral.sh/uv/).

## Requirements

- Python 3.12 or newer (`.python-version` pins 3.12)
- [uv](https://docs.astral.sh/uv/getting-started/installation/)

## Installation

```bash
uv sync
```

## Running the server

The default transport is stdio, which is what local MCP clients use when they launch the server as a subprocess:

```bash
uv run zenkit-mcp
# equivalent:
uv run python src/server.py
```

To serve Streamable HTTP instead (useful for inspecting with `curl` or a browser-based client):

```bash
uv run zenkit-mcp --transport http --host 127.0.0.1 --port 8000
```

HTTP mode binds `127.0.0.1:8000` by default and serves the MCP endpoint at `/mcp`. Binding a non-loopback
address without `ZENKIT_MCP_AUTH_TOKEN` is refused, because anyone who can reach the port would otherwise be
able to read and modify your Zenkit data. Generate a token and require it:

```bash
export ZENKIT_MCP_AUTH_TOKEN="$(openssl rand -hex 32)"
uv run zenkit-mcp --transport http --host 0.0.0.0 --port 9010
```

Clients then send `Authorization: Bearer <token>` with every request.

Use `uv run zenkit-mcp --help` to see all options. In stdio mode, logs go to stderr and stdout carries only MCP protocol messages, so the server can be safely launched by a client.

### MCP client configuration

Register the server in your MCP client (for example GitHub Copilot CLI or Claude Desktop) with an absolute path to this repository:

```json
{
  "mcpServers": {
    "zenkit": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/absolute/path/to/zenkit.mcp",
        "zenkit-mcp"
      ],
      "env": {
        "ZENKIT_API_KEY": "your-api-key"
      }
    }
  }
}
```

Omit the `env` block if you have no key yet; `zenkit_connection_status` reports the configuration state either way, and API-backed tools explain that `ZENKIT_API_KEY` is missing until you set it.

#### Project-scoped configuration

The repository ships `.mcp.json`, so clients that read project-level MCP configuration pick the server up with no setup:

- **GitHub Copilot CLI** reads `.mcp.json` (or `.github/mcp.json`) from the session workspace. No per-session flags are needed; `copilot mcp list` shows `zenkit` as a workspace server.
- **Antigravity CLI (`agy`)** only reads user-level configuration, so register the launcher once per machine:

  ```bash
  agy mcp add zenkit -- bash /absolute/path/to/zenkit.mcp/scripts/zenkit-mcp.sh
  ```

Both entries launch `scripts/zenkit-mcp.sh`, which runs `uv run zenkit-mcp` from the repository root and resolves the API key without storing it in the repository: it uses `ZENKIT_API_KEY` when exported, otherwise the key recorded for the `zenkit` server in `~/.copilot/mcp-config.json`. The key only enters the server's environment and is never printed.

Because a project-level entry shadows a same-named user-level entry, the launcher performs that key lookup itself. Clients that only read user-level configuration can keep using the JSON above with an explicit `env` block.

#### User-level configuration for any working directory

Project-level configuration only applies when the client's workspace contains this repository. To use the server from any directory, register the launcher at user scope. It resolves the repository path itself, so the client's working directory does not matter:

```bash
copilot mcp add zenkit -- bash /absolute/path/to/zenkit.mcp/scripts/zenkit-mcp.sh
```

For JSON-based clients, use the same absolute launcher path:

```json
{
  "mcpServers": {
    "zenkit": {
      "command": "bash",
      "args": ["/absolute/path/to/zenkit.mcp/scripts/zenkit-mcp.sh"]
    }
  }
}
```

Alternatively, run the server over HTTP and register the endpoint with its bearer token:

```bash
export ZENKIT_MCP_AUTH_TOKEN="$(openssl rand -hex 32)"
uv run zenkit-mcp --transport http --host 127.0.0.1 --port 9010
copilot mcp add --transport http --header "Authorization: Bearer $ZENKIT_MCP_AUTH_TOKEN" zenkit http://127.0.0.1:9010/mcp
```

The launcher never stores the key in the repository: it uses `ZENKIT_API_KEY` when exported and otherwise the key in the user's `~/.copilot/mcp-config.json`.

## Running in Docker

Build the image from the repository root:

```bash
docker build -t zenkit-mcp .
```

Run it with both credentials and publish the HTTP port:

```bash
export ZENKIT_API_KEY="your-api-key"
export ZENKIT_MCP_AUTH_TOKEN="$(openssl rand -hex 32)"
docker run -d --name zenkit-mcp -p 9010:9010 \
  -e ZENKIT_API_KEY -e ZENKIT_MCP_AUTH_TOKEN zenkit-mcp
```

The container listens on `0.0.0.0:9010` and serves MCP at `http://<docker-host>:9010/mcp`; clients must send `Authorization: Bearer <token>`. The image runs as an unprivileged user and stores no credentials — both values are read from the environment at runtime.

`-p 9010:9010` publishes the port on every host interface, and on Linux published ports bypass host firewall rules such as `ufw`. Publish to loopback instead (`-p 127.0.0.1:9010:9010`) when only local clients need access, or restrict the port at the firewall. The bearer token is the only thing separating a reachable port from your Zenkit data.

`docker-compose.yml` wraps the same container with the required variables, a healthcheck, and a restart policy; see [Docker Compose](#docker-compose).

### Docker Compose

`docker-compose.yml` runs the image with the required credentials, a healthcheck, and a restart policy. Provide the variables in the shell or in a `.env` file beside the compose file — Compose loads `.env` automatically, the server itself does not, and the file is git-ignored:

```bash
ZENKIT_API_KEY=your-api-key
ZENKIT_MCP_AUTH_TOKEN=<output of: openssl rand -hex 32>
```

```bash
docker compose up -d
docker compose ps
docker compose down
```

Compose refuses to create the container when either variable is missing, so an anonymous deployment cannot happen by accident. Because the service publishes `9010:9010`, the port is reachable from your network: restrict it at the firewall, or change the mapping to `127.0.0.1:9010:9010` when the client runs on the same host.

#### MCP clients over HTTP

n8n's **MCP Client Tool** node: set the endpoint to `http://<docker-host>:9010/mcp`, select Bearer (or header) authentication, and use the value of `ZENKIT_MCP_AUTH_TOKEN`. When n8n also runs in Docker, put both containers on one network and reach the server by its container or service name (`http://zenkit-mcp:9010/mcp`); `host.docker.internal` only resolves on Docker Desktop, or on Linux when the n8n container declares `extra_hosts: ["host.docker.internal:host-gateway"]`.

VS Code (`.vscode/mcp.json`):

```json
{
  "servers": {
    "zenkit": {
      "type": "http",
      "url": "http://127.0.0.1:9010/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

## Tools

All tools use the `zenkit_` prefix. API-backed tools read `ZENKIT_API_KEY`, `ZENKIT_API_BASE_URL`, the optional `ZENKIT_TIMEZONE`, and the cache/concurrency settings from the environment on every call, attach the key as the `Zenkit-API-Key` header, and fail with an error naming `ZENKIT_API_KEY` when no key is configured.

| Tool | Parameters | Returns |
| --- | --- | --- |
| `zenkit_connection_status` | — | Configuration state and the effective base URL; makes no network calls. |
| `zenkit_get_current_user` | — | The authenticated user's identity; validates the configured key. |
| `zenkit_list_lists` | — | Accessible lists with `id`, `name`, `short_id`, and workspace context. |
| `zenkit_get_list` | `list_id`, `refresh=False` | A list summary resolved from an id, shortId, or unique name. |
| `zenkit_describe_list` | `list_id`, `refresh=False` | Columns with uuid/name/type/field key, category ids and names, Stage options, and an example payload. |
| `zenkit_list_columns` | `list_id`, `refresh=False` | Columns with `id`, `uuid`, `name`, `data_type`, `resource_role`, and categories. |
| `zenkit_get_entries` | `list_id`, `filter=None`, `limit=100`, `skip=0`, `cursor=None`, `timezone=None`, `due_from`, `due_to`, `due_on`, `has_time`, `date_column`, `updated_since=None`, `refresh=False` | `items` plus `page` and `cache` metadata; entries carry `list_id`, `entry_id`, `fields`, and `dates`. |
| `zenkit_get_entry` | `list_id`, `entry_id`, `timezone=None`, `refresh=False` | One namespaced entry with local and UTC date forms. |
| `zenkit_search_entries` | `query`, `lists=None`, `list_id=None`, `mode="contains"`, `limit=50`, `cursor=None`, `timezone=None`, `updated_since=None`, `refresh=False` | Title matches with list name, namespaced identity, and page metadata. |
| `zenkit_find_duplicates` | `list_id`, `column=None`, `limit=100`, `timezone=None`, `refresh=False` | Groups of entries sharing a normalized title (and optional column value). |
| `zenkit_sum_workload_by_day` | `list_id`, `workload_column=None`, `date_column=None`, `range_policy="start_day"`, `due_from`, `due_to`, `due_on`, `has_time`, `timezone=None`, `updated_since=None`, `refresh=False` | Per-day workload and span seconds/hours, entry counts, missing/zero workload entries, and `truncated`. |
| `zenkit_create_task` | `title`, `list`, `due_date="today"`, `start=None`, `end=None`, `timezone=None`, `tags=None`, `stage=None`, `fields=None`, `dry_run=False`, `dedupe_on=None`, `idempotency_key=None` | The created entry and every resolved value, in one call. |
| `zenkit_create_entry` | `list_id`, `fields`, `timezone=None`, `stage=None`, `stage_column=None`, `dry_run=False`, `dedupe_on=None`, `idempotency_key=None` | The created entry with resolved fields and namespaced identity. |
| `zenkit_update_entry` | `list_id`, `entry_id`, `fields`, `timezone=None`, `stage=None`, `stage_column=None`, `dry_run=False` | The updated entry with resolved fields. |
| `zenkit_batch_create_entries` | `list_id`, `items`, `dry_run=False`, `stop_on_error=False`, `dedupe_on=None`, `timezone=None`, `idempotency_key=None` | One result per item plus a summary. |
| `zenkit_batch_update_entries` | `list_id`, `updates`, `dry_run=False`, `stop_on_error=False`, `timezone=None`, `idempotency_key=None` | One result per update plus a summary. |

`list_id` and every `list` parameter accept Zenkit's numeric id, a list shortId, or a unique case-insensitive name. Duplicate names are rejected with each candidate's id, shortId, and workspace, so use the id or shortId to disambiguate. `entry_id` is always namespaced with `list_id`: Zenkit entry ids are only unique inside their list.

`zenkit_get_current_user` projects Zenkit's user payload onto these identity fields: `id`, `uuid`, `username`, `displayname`, `fullname`, `emails`, `imageLink`, `created_at`, `last_login`, `last_seen`, and `organizationId`. Every other upstream field is dropped, and any field whose name denotes a credential (`key`, `apiKey`/`api_key`, `token`, `secret`, or `password`) is removed recursively, so the configured API key never appears in a tool result.

### Column names, categories, and stages

Zenkit stores custom values under `<element-uuid>_<dataType>`, for example `c0148d60-c58a-4e17-89b6-3f5cc0c0785b_text`. Raw keys still work, but create and update tools also accept column names, and categories columns accept category names:

```json
{
  "list_id": "Sprint",
  "fields": {"Title": "Testing API", "Due": "today", "Tags": ["Security & Compliance"]},
  "stage": "Doing"
}
```

Resolution happens before any request. An unknown column, category, stage, list, date, or filter value fails with an error that names the offending input and lists valid alternatives, so a typo can no longer create an empty field. `zenkit_describe_list` is the fastest way to discover valid names, field keys, and Stage options.

`stage` targets the column named `Stage` by default; use `stage_column` for another categories column. Omitting `stage` leaves Zenkit's default stage untouched.

### Dates and time zones

Date inputs accept relative tokens (`today`, `tomorrow`, `yesterday`, `now`), signed day/week offsets (`+3d`, `-2w`), ISO dates, and ISO datetimes. `timezone` accepts IANA names (`America/Denver`) and fixed offsets (`UTC-06:00`, `GMT-6`); when omitted, `ZENKIT_TIMEZONE` is used, then UTC.

Writes convert a date into Zenkit's epoch representation with its `hasTime`, `endDate`, and `duration` companions; `start`/`end` (`HH:MM`) schedule a timed slot. Read results keep the raw value in `fields` and add `dates` with local and UTC forms, so the same entry can be read in the caller's zone without losing the stored value.

### Filters

`filter` maps a column name to exactly one operator object:

```json
{"filter": {"Title": {"contains": "api"}, "Tags": {"has_any": ["Backend"]}, "Due": {"on": "today"}}}
```

| Data type | Operators |
| --- | --- |
| text | `equals`, `contains`, `starts_with` |
| categories | `in`, `has_any` (category names or ids) |
| date | `on`, `after`, `before`, `between` (`[from, to]`), `with_time` |
| number | `eq`, `gt`, `gte`, `lt`, `lte` |
| checked | `is` |

Conditions are ANDed. Text matching is case-insensitive, and date operators compare local calendar days in the query zone. Unknown columns, unsupported operators, and wrong-shaped values are rejected before the request. The first-class `due_from`, `due_to`, `due_on`, and `has_time` parameters compile into the same predicate; `due_on` and `due_to` are inclusive local days.

Only text `contains` conditions are sent to Zenkit's filter endpoint, using its confirmed `AND.TERMS` shape with `elementId`, `modus`, and `text`. Live probing shows that category, date, number, and checked terms are accepted but ignored, so those conditions are evaluated over a cached scan. If no text term exists, the server sends no filter body. A rejected filter request falls back once to a scan and never surfaces the server's own rejection as the tool result. The page reports `filter_mode` as `server`, `scan`, or `none`; check `truncated` when the fallback scan hits its cap.

### Pagination

Paged tools return an envelope rather than a bare list:

```json
{"items": [...], "page": {"returned": 100, "limit": 100, "skip": 0, "total": null, "next_cursor": "…", "truncated": false, "pages_fetched": 1}}
```

Zenkit returns at most 100 entries per request, so a 5000-entry scan is about 50 requests; after the first page, pages are fetched in a bounded concurrent window (default 4) and returned in order. The server does not retry automatically; a rate-limited or failed request is surfaced as a tool error so the caller can narrow the query or retry later. This envelope replaced the earlier bare-list result, so a client that indexed straight into the response must read `items` instead. `total` is reported only when the requested window completed a scan; `next_cursor` resumes from the last returned entry and is refused if reused with a different query. `truncated` marks a bounded search or aggregation that stopped at its page cap.

### Caching and freshness

List schemas (list + elements) and entry pages/scans are cached in-process per base URL and list id. Schemas use `ZENKIT_SCHEMA_TTL_SECONDS` (default 300); entries use `ZENKIT_ENTRIES_TTL_SECONDS` (default 30). A successful create or update invalidates that list's entry cache; schemas stay until their TTL because writes cannot change columns. Every read tool accepts `refresh=True` to bypass and replace cached values. Results report `cache.source` (`memory` or `api`), `cache.age_seconds`, and `cache.pages_fetched`, so a repeat call costs zero requests and a refresh is explicit.

Caches are process-local: restarting the server clears them, and another process does not share them. Category ids are list-specific, so schemas are never shared across lists.

### Dashboard writes

`zenkit_create_task` collapses list lookup, column discovery, category lookup, and date math into one call. Example, with `ZENKIT_TIMEZONE=GMT-6`:

```json
{
  "title": "Review security findings",
  "list": "Security",
  "due_date": "today",
  "start": "07:00",
  "end": "08:00",
  "tags": ["Security & Compliance"],
  "stage": "Todo"
}
```

### Workload

`zenkit_sum_workload_by_day` reads the column named `Workload` (or `workload_column`), treats its value as hours, and converts it to seconds. Null Workload entries are excluded and returned in `missing_workload_entries`; explicit zero values contribute zero and are counted in `zero_workload_entries`. A timed entry's calendar span is reported separately as `span_seconds`/`span_hours` and is never added to planned workload unless the list has no Workload column, in which case the tool falls back to timed span with a warning. `range_policy="start_day"` attributes a range task's hours to its start day; `"spread"` divides them evenly across inclusive calendar days, with the remainder on the last day. Both per-day and totals report `workload_*`, `span_*`, and the legacy `seconds`/`hours` workload aliases. Use `updated_since` to restrict entries to those changed after a cutoff; Zenkit exposes no upstream parameter, so this filters on `updated_at` client-side and reports `incremental_mode: "client"`.

Every write accepts `dry_run`, which resolves and validates the payload and returns the values it would store without sending a create or update. `dedupe_on` skips a create when an existing entry matches every named column and returns it with `status: "skipped"`. `idempotency_key` returns the original result for a repeated key; this guarantee is best effort and lasts only for the running server process. Batch tools report one result per item (`created`, `updated`, `skipped`, `failed`, or `not_attempted`), continue past failures unless `stop_on_error` is set, and have no rollback — Zenkit has no batch endpoint.

### Data-model caveats

- **Duplicate list names are common.** Resolution refuses an ambiguous name and lists candidates; keep a list's id or shortId when automating.
- **Ids are not global.** A list id only identifies a list, and an entry id only identifies an entry within its list; always pass both.
- **Project and Tags are inconsistent across lists.** Some lists call the categories column `Project`, others `Tags`, and some have neither. Use `zenkit_describe_list` rather than assuming a name.
- **Workload is planned effort, not calendar occupancy.** It comes from the Workload number column in hours; timed span is reported separately. Null Workload entries are listed explicitly, and range attribution depends on `range_policy`.
- **A full scan costs requests.** 100 entries per request means a broad search, duplicate check, or workload report can take many calls; check `page.truncated` and `pages_fetched`.

## Configuration

The server reads Zenkit configuration from environment variables:

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `ZENKIT_API_KEY` | Yes, for API-backed tools | — | Zenkit API key. It is sent only as the `Zenkit-API-Key` header and is never returned or logged. |
| `ZENKIT_API_BASE_URL` | No | `https://zenkit.com/api/v1` | Base URL for the Zenkit API. Must be an absolute HTTPS URL; plaintext URLs are rejected so the API key is never sent unencrypted. |
| `ZENKIT_MCP_AUTH_TOKEN` | Yes, for HTTP on a non-loopback host | — | Bearer token that clients must send to the Streamable HTTP endpoint. It is never logged or returned. |
| `ZENKIT_TIMEZONE` | No | `UTC` | Default zone for relative dates and local/UTC date reporting. Accepts an IANA name, `UTC±HH:MM`, or `GMT±H`. |
| `ZENKIT_SCHEMA_TTL_SECONDS` | No | `300` | Seconds a list schema is cached; `0` disables schema caching. |
| `ZENKIT_ENTRIES_TTL_SECONDS` | No | `30` | Seconds an entry page or scan is cached; `0` disables entry caching. |
| `ZENKIT_CACHE_MAX_LISTS` | No | `100` | Maximum lists held in each cache; least-recently-used lists are evicted. |
| `ZENKIT_MAX_CONCURRENCY` | No | `4` | Maximum simultaneous page fetches or list scans. |

The `zenkit_connection_status` tool reports whether a key is configured and which base URL is in effect, without contacting Zenkit:

```bash
export ZENKIT_API_KEY="your-api-key"
uv run python -c "from tools.zenkit import zenkit_connection_status; print(zenkit_connection_status())"
```

Every other API-backed tool sends requests to the configured base URL. A missing key, a rejected key, an unreachable service, a timeout, or a malformed response becomes a tool error with guidance instead of a traceback.

> `.env` files are git-ignored but are not loaded automatically; export the variables in your shell or pass them through your MCP client's `env` block.

## Project layout

```
src/server.py         create_server(), module-level mcp, CLI + transports
src/config.py         environment settings and URL validation
src/zenkit_api.py     ZenkitClient: auth header, error mapping, pagination, bounded scans
src/cache.py         async TTL/LRU schema and entry caches
src/resolution.py     list/column/category/stage resolution and the validated filter DSL
src/dates.py          relative dates, time zones, and local/UTC date forms
src/workload.py       per-day workload bucketing
src/tools/zenkit.py   tool facade and registration
src/tools/zenkit_lists.py   users, lists, columns, and zenkit_describe_list
src/tools/zenkit_entries.py entries, search, duplicates, and workload tools
src/tools/zenkit_writes.py  create/update/task/batch tools, dry run, dedupe, idempotency
src/tools/zenkit_support.py shared schema loading, field preparation, and paging helpers
tests/                           pytest suite (in-memory MCP client, mocked HTTP)
scripts/zenkit-mcp.sh            stdio launcher used by project-level MCP config
.mcp.json                        project-scoped MCP server configuration
openspec/                        specs and in-flight changes
```

## Development

```bash
uv run pytest                        # test suite
uv run ruff check                    # lint
uv run ruff format --check           # formatting check
uv run ruff format                   # apply formatting
uv lock --check                      # verify lock file is current
```

Tests run offline and do not require Zenkit credentials: the Zenkit HTTP client is exercised through `httpx.MockTransport` and tools through the in-memory client. Add a tool by following `AGENTS.md`.

The project version lives in `VERSION`, which `pyproject.toml` reads dynamically. Before opening a pull request, use the `version-bump` skill in `.github/skills/version-bump/` to classify and commit the bump.

## Troubleshooting

- **`zenkit-mcp: command not found`** — run commands through `uv` (for example `uv run zenkit-mcp`) and make sure `uv sync` has completed.
- **The MCP client cannot start the server** — use an absolute repository path in the client's `--directory` argument. Check the client's server logs (stderr) for startup errors.
- **`ZENKIT_API_KEY` is not configured** — API-backed tools refuse to send unauthenticated requests; set the key in the environment or your MCP client's `env` block.
- **Zenkit rejected the credentials** — the key is invalid or lacks access to the requested list; verify it in Zenkit and restart the client session.
- **Zenkit did not respond within 30 seconds** — check network connectivity and that `ZENKIT_API_BASE_URL` points at the Zenkit API.
- **`ZENKIT_API_BASE_URL` error** — the value must be an absolute HTTPS URL; correct it and restart the server or client.
- **Port already in use** — choose another port with `--port`, for example `uv run zenkit-mcp --transport http --port 9000`.
- **Environment changes are not picked up** — configuration is read per tool call, but clients launch the server with their own environment; restart the client session after changing variables in its `env` block.
- **Streamable HTTP does not respond** — confirm the server is bound to the expected host/port and start it with `--transport http`; the default transport is stdio.
- **HTTP requests return `401`** — the client is not sending the configured bearer token; send `Authorization: Bearer <token>` using the same value as `ZENKIT_MCP_AUTH_TOKEN`.
- **A list name is rejected as ambiguous** — duplicate list names are common; pass the numeric id or shortId from the error candidates.
- **A scan reports `truncated: true`** — the bounded scan hit its page cap; narrow the filter or query a smaller range and check `pages_fetched` for the request cost.
- **Writes fail with an unknown column or category** — run `zenkit_describe_list` and use one of the reported names, or the raw `<uuid>_<dataType>` key.
- **A repeat read returns stale data** — entry caches live for `ZENKIT_ENTRIES_TTL_SECONDS`; pass `refresh=True` or lower the TTL. Writes invalidate the list immediately.
- **`updated_since` fails** — the list must expose `updated_at` (or `last_modified`); Zenkit has no upstream updated-since filter, so this is a client-side filter over a scan.
- **`Refusing to serve HTTP` on startup** — a non-loopback host was selected without `ZENKIT_MCP_AUTH_TOKEN`; set the token or bind `127.0.0.1`.

## Scope

The server covers reading Zenkit users, lists, columns, and entries; resolving names, categories, stages, and relative dates; filtered and paged queries; title search and duplicate detection; workload aggregation; and single or batch creates and updates (including dry run, dedupe, and best-effort idempotency). The following remain out of scope until later changes:

- Deleting, moving, or copying entries
- Creating, renaming, or deleting lists and columns
- OAuth flows, webhooks, retries with backoff, and response caching
- CI pipelines and registry publishing (building and running the container is covered in [Running in Docker](#running-in-docker))

Today it provides the server runtime with optional bearer-token authentication for HTTP, a container deployment, the credential-safe `zenkit_connection_status` tool, sixteen API-backed tools for users, lists, columns, entries, queries, writes, and workload, an offline test suite, linting, and documentation.
