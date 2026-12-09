"""Shared schema loading, field preparation, and resolution helpers for tools."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from fastmcp.exceptions import ToolError

from cache import CacheResult, caches_for
from config import Settings
from dates import DateResolutionError, ResolvedDate, parse_zone, resolve_date
from resolution import ListRef, ListSchema, ResolutionError, resolve_list_reference
from zenkit_api import EntryPage, ZenkitClient


async def accessible_lists(client: ZenkitClient) -> list[dict[str, Any]]:
    """Flatten the workspace payload into lists with workspace and shortId context."""
    payload = await client.get("/users/me/workspacesWithLists")
    if not isinstance(payload, list):
        raise ToolError("Zenkit returned an unexpected payload for the accessible workspaces.")

    lists: list[dict[str, Any]] = []
    for workspace in payload:
        if not isinstance(workspace, Mapping):
            continue
        for item in workspace.get("lists") or []:
            if not isinstance(item, Mapping):
                continue
            lists.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "shortId": item.get("shortId") or item.get("short_id"),
                    "workspace_id": workspace.get("id"),
                    "workspace_name": workspace.get("name"),
                }
            )
    return lists


async def load_schema(client: ZenkitClient, reference: Any, *, refresh: bool = False) -> ListSchema:
    """Resolve a list reference and load its columns and categories through the cache."""
    list_ref: ListRef | None = None
    list_id = reference
    text = str(reference).strip() if isinstance(reference, (str, int)) else ""
    if not (isinstance(reference, int) or text.isdigit()):
        list_ref = resolve_list_reference(reference, await accessible_lists(client))
        list_id = list_ref.id

    schema_cache, _ = caches_for(Settings.from_env())
    key = (client.base_url, "schema", str(list_id))

    async def loader() -> ListSchema:
        payload = await client.get_list_schema(list_id)
        list_payload = payload.get("list")
        elements = payload.get("elements")
        if not isinstance(list_payload, Mapping) or not isinstance(elements, list):
            raise ToolError(f"Zenkit returned an unexpected schema for list {list_id}.")

        merged = dict(list_payload)
        if list_ref is not None:
            merged.setdefault("name", list_ref.name)
            merged.setdefault("shortId", list_ref.short_id)
            merged.setdefault("workspaceId", list_ref.workspace_id)
            merged.setdefault("workspaceName", list_ref.workspace_name)
        return ListSchema.from_payload(merged, elements)

    result = await schema_cache.get_or_load(key, loader, refresh=refresh)
    return replace(result.value, cache_meta=result.metadata(pages_fetched=2))


def invalidate_entries(client: ZenkitClient, list_id: Any) -> None:
    """Drop cached entry pages and scans for one list after a successful write."""
    _, entries_cache = caches_for(Settings.from_env())
    base = client.base_url
    target = str(list_id)
    entries_cache.invalidate_where(
        lambda key: key[0] == base and key[1] in {"entries", "page", "query"} and key[2] == target
    )


async def cached_page(
    client: ZenkitClient,
    list_id: Any,
    *,
    limit: int,
    skip: int,
    refresh: bool = False,
) -> tuple[EntryPage, CacheResult]:
    """Return one page of entries, reusing the page cache when fresh."""
    _, entries_cache = caches_for(Settings.from_env())
    key = (client.base_url, "page", str(list_id), limit, skip)
    result = await entries_cache.get_or_load(
        key,
        lambda: client.query_entries(list_id, limit=limit, skip=skip),
        refresh=refresh,
    )
    return result.value, result


async def cached_scan(
    client: ZenkitClient,
    list_id: Any,
    *,
    refresh: bool = False,
) -> tuple[EntryPage, CacheResult]:
    """Return a complete entry scan, reusing the scan cache when fresh."""
    _, entries_cache = caches_for(Settings.from_env())
    key = (client.base_url, "entries", str(list_id))
    result = await entries_cache.get_or_load(
        key,
        lambda: client.query_entries(list_id, scan=True),
        refresh=refresh,
    )
    return result.value, result


async def cached_query(
    client: ZenkitClient,
    list_id: Any,
    *,
    terms: list[dict[str, Any]],
    digest: str,
    limit: int,
    skip: int,
    refresh: bool = False,
) -> tuple[EntryPage, CacheResult]:
    """Return a server-filtered page, cached by list and filter digest."""
    _, entries_cache = caches_for(Settings.from_env())
    key = (client.base_url, "query", str(list_id), digest, limit, skip)
    result = await entries_cache.get_or_load(
        key,
        lambda: client.query_entries(list_id, terms=terms, limit=limit, skip=skip),
        refresh=refresh,
    )
    return result.value, result


async def cached_filtered_scan(
    client: ZenkitClient,
    list_id: Any,
    *,
    terms: list[dict[str, Any]],
    digest: str,
    refresh: bool = False,
) -> tuple[EntryPage, CacheResult]:
    """Return a server-narrowed full scan, cached by list and filter digest."""
    _, entries_cache = caches_for(Settings.from_env())
    key = (client.base_url, "query", str(list_id), digest, "scan")
    result = await entries_cache.get_or_load(
        key,
        lambda: client.query_entries(list_id, terms=terms, scan=True),
        refresh=refresh,
    )
    return result.value, result


def query_digest(value: Any) -> str:
    """Return a short stable digest for a query payload."""
    raw = json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def list_summary(schema: ListSchema) -> dict[str, Any]:
    """Return the stable identity block used in results."""
    return {
        "id": schema.id,
        "name": schema.name,
        "short_id": schema.short_id,
        "workspace_id": schema.workspace_id,
        "workspace_name": schema.workspace_name,
    }


def resolution_zone(timezone: str | None) -> Any:
    """Resolve the effective time zone, preferring the call over ``ZENKIT_TIMEZONE``."""
    try:
        return parse_zone(timezone, default=Settings.from_env().timezone)
    except DateResolutionError as exc:
        raise ToolError(str(exc)) from exc


def apply_resolution(error: ResolutionError) -> None:
    """Render a resolution failure as a tool error."""
    raise ToolError(error.render())


@dataclass
class PreparedFields:
    """Resolved outgoing fields plus the resolution report."""

    fields: dict[str, Any] = field(default_factory=dict)
    resolved: dict[str, Any] = field(default_factory=dict)
    dates: dict[str, Any] = field(default_factory=dict)


def prepare_fields(
    schema: ListSchema,
    fields: Mapping[str, Any] | None,
    zone: Any,
    *,
    stage: Any = None,
    stage_column: str | None = None,
) -> PreparedFields:
    """Resolve column names, category names, and dates into Zenkit field keys."""
    prepared = PreparedFields()

    for reference, value in (fields or {}).items():
        try:
            column = schema.resolve_column(str(reference), path="fields")
        except ResolutionError:
            raise

        key = column.field_key
        if key is None:
            raise ResolutionError(
                f'fields["{reference}"]',
                reference,
                [candidate.name for candidate in schema.columns if candidate.field_key],
                hint=f"Column '{column.name}' has no value type and cannot store a value.",
            )

        try:
            if column.data_type == "date":
                prepared.fields.update(_date_fields(column, value, zone))
                if isinstance(value, ResolvedDate):
                    resolved_value = value.to_dict()
                elif isinstance(value, Mapping) or isinstance(value, (int, float)):
                    resolved_value = value
                else:
                    resolved_value = resolve_date(value, zone).to_dict()
                prepared.dates[key] = resolved_value
            elif column.data_type == "categories":
                resolved = schema.resolve_categories(column, value, path=f'fields["{reference}"]')
                prepared.fields[key] = resolved
                resolved_value = resolved
            else:
                prepared.fields[key] = value
                resolved_value = value
        except DateResolutionError as exc:
            raise ResolutionError(f'fields["{reference}"]', value, hint=str(exc)) from exc

        prepared.resolved[str(reference)] = {
            "column": column.name,
            "field_key": key,
            "data_type": column.data_type,
            "submitted": value,
            "resolved": resolved_value,
        }

    if stage is not None:
        try:
            column, resolved_stage = schema.resolve_stage(stage, column_name=stage_column)
        except ResolutionError:
            raise
        assert column is not None and column.field_key
        prepared.fields[column.field_key] = resolved_stage
        prepared.resolved["stage"] = {
            "column": column.name,
            "field_key": column.field_key,
            "submitted": stage,
            "resolved": resolved_stage,
        }

    return prepared


def _date_fields(column: Any, value: Any, zone: Any) -> dict[str, Any]:
    if value is None:
        return {
            f"{column.uuid}_date": None,
            f"{column.uuid}_endDate": None,
            f"{column.uuid}_hasTime": None,
            f"{column.uuid}_duration": None,
        }
    if isinstance(value, ResolvedDate):
        return value.to_fields(column.uuid)
    if isinstance(value, Mapping) and "date" in value:
        return {
            f"{column.uuid}_date": value.get("date"),
            f"{column.uuid}_endDate": value.get("endDate"),
            f"{column.uuid}_hasTime": value.get("hasTime"),
            f"{column.uuid}_duration": value.get("duration"),
        }
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {f"{column.uuid}_date": int(value)}
    return resolve_date(value, zone).to_fields(column.uuid)


def entry_identity(entry: Mapping[str, Any], list_id: Any) -> dict[str, Any]:
    """Project an entry onto its namespaced identity and custom fields."""
    from tools.common import ENTRY_FIELD_KEY

    fields = {
        key: value
        for key, value in entry.items()
        if isinstance(key, str) and ENTRY_FIELD_KEY.match(key)
    }
    return {
        "list_id": list_id,
        "entry_id": entry.get("id"),
        "id": entry.get("id"),
        "uuid": entry.get("uuid"),
        "fields": fields,
    }


def enrich_item(item: dict[str, Any], schema: ListSchema, zone: Any) -> dict[str, Any]:
    """Add local and UTC date representations to an entry result."""
    from resolution import enrich_entry_dates

    item["dates"] = enrich_entry_dates(item["fields"], schema, zone)
    return item


def query_cursor(skip: int, query: Any) -> str:
    """Encode an opaque cursor carrying the next offset and a query digest."""
    payload = {"skip": skip, "q": _digest(query)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_cursor(cursor: str, query: Any) -> int:
    """Decode a cursor, refusing one issued for a different query."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        skip = int(payload["skip"])
    except (ValueError, KeyError, TypeError):
        raise ToolError(
            "cursor is not a valid pagination cursor. Start again without cursor."
        ) from None
    if payload.get("q") != _digest(query):
        raise ToolError(
            "cursor belongs to a different query. Use the same list, filters, and time zone, "
            "or start again without cursor."
        )
    return skip


def _digest(query: Any) -> str:
    raw = json.dumps(query, sort_keys=True, default=str, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def page_metadata(
    *,
    returned: int,
    limit: int,
    skip: int,
    total: int | None,
    next_cursor: str | None,
    truncated: bool,
    pages_fetched: int,
    cache: dict[str, Any] | None = None,
    filter_mode: str = "none",
    incremental_mode: str | None = None,
) -> dict[str, Any]:
    """Build the shared page metadata block."""
    return {
        "returned": returned,
        "limit": limit,
        "skip": skip,
        "total": total,
        "next_cursor": next_cursor,
        "truncated": truncated,
        "pages_fetched": pages_fetched,
        "cache": cache or {"source": "api", "age_seconds": 0.0, "pages_fetched": pages_fetched},
        "filter_mode": filter_mode,
        "incremental_mode": incremental_mode,
    }


def filter_conditions(
    schema: ListSchema,
    *,
    due_from: Any = None,
    due_to: Any = None,
    due_on: Any = None,
    has_time: Any = None,
    date_column: str | None = None,
    zone: Any,
    range_aware: bool = False,
) -> list[Any]:
    """Build the first-class date filter conditions for a query."""
    if due_from is None and due_to is None and due_on is None and has_time is None:
        return []

    column = select_date_column(schema, date_column)
    conditions: list[Any] = []
    from resolution import Condition

    try:
        if due_on is not None:
            day = date.fromisoformat(resolve_date(due_on, zone).local_start[:10])
            conditions.append(
                Condition(column=column, operator="on", value=day, range_aware=range_aware)
            )
        start: date | None = None
        end: date | None = None
        if due_from is not None:
            start = date.fromisoformat(resolve_date(due_from, zone).local_start[:10])
        if due_to is not None:
            end = date.fromisoformat(resolve_date(due_to, zone).local_start[:10])
    except DateResolutionError as exc:
        raise ToolError(str(exc)) from exc

    if start and end and start > end:
        raise ToolError("due_from must not be after due_to.")
    if due_from is not None or due_to is not None:
        conditions.append(
            Condition(
                column=column,
                operator="between",
                value=(start or date.min, end or date.max),
                range_aware=range_aware,
            )
        )
    if has_time is not None:
        if not isinstance(has_time, bool):
            raise ToolError("has_time must be true or false.")
        conditions.append(Condition(column=column, operator="with_time", value=has_time))
    return conditions


def select_date_column(schema: ListSchema, date_column: str | None) -> Any:
    if date_column is not None:
        try:
            column = schema.resolve_column(date_column)
        except ResolutionError as exc:
            raise ToolError(exc.render()) from exc
        if column.data_type != "date":
            raise ToolError(
                f"Column {column.name!r} is {column.data_type!r}, not a date column. "
                f"Date columns: {', '.join(c.name for c in schema.date_columns) or 'none'}."
            )
        return column
    for column in schema.date_columns:
        if column.name.casefold().strip() == "due":
            return column
    for column in schema.date_columns:
        return column
    raise ToolError(
        "The list has no date column. Date filters need a date column; available columns: "
        + ", ".join(column.name for column in schema.columns)
    )


__all__ = [
    "PreparedFields",
    "accessible_lists",
    "cached_page",
    "cached_filtered_scan",
    "cached_query",
    "cached_scan",
    "select_date_column",
    "apply_resolution",
    "enrich_item",
    "entry_identity",
    "filter_conditions",
    "invalidate_entries",
    "list_summary",
    "load_schema",
    "page_metadata",
    "prepare_fields",
    "query_digest",
    "query_cursor",
    "read_cursor",
    "resolution_zone",
]
