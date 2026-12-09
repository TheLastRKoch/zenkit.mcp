"""Tools that read and query Zenkit entries."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastmcp.exceptions import ToolError

from dates import DateResolutionError, epoch_seconds, resolve_date
from resolution import FilterPredicate, ListSchema, ResolutionError
from tools.zenkit_support import (
    accessible_lists,
    apply_resolution,
    enrich_item,
    entry_identity,
    filter_conditions,
    list_summary,
    load_schema,
    page_metadata,
    query_cursor,
    read_cursor,
    resolution_zone,
    select_date_column,
)
from workload import WorkloadRecord, bucket_workload
from zenkit_api import DEFAULT_PAGE_SIZE, ZenkitClient


async def zenkit_get_entries(
    list_id: int | str,
    filter: dict[str, Any] | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    skip: int = 0,
    cursor: str | None = None,
    timezone: str | None = None,
    due_from: str | None = None,
    due_to: str | None = None,
    due_on: str | None = None,
    has_time: bool | None = None,
    date_column: str | None = None,
) -> dict[str, Any]:
    """Return a page of entries with page metadata, validated filters, and date forms.

    ``filter`` maps a column name to one operator object, for example
    ``{"Title": {"contains": "API"}, "Due": {"on": "today"}}``. ``due_from``/``due_to`` are
    inclusive local days; ``due_on`` selects one local day; ``has_time`` selects timed or
    date-only entries. ``cursor`` resumes from a previous ``page.next_cursor``.
    """
    if limit < 1:
        raise ToolError("limit must be at least 1.")
    if skip < 0:
        raise ToolError("skip must be zero or greater.")
    zone = resolution_zone(timezone)

    async with ZenkitClient.from_env() as client:
        try:
            schema = await load_schema(client, list_id)
            predicate = FilterPredicate.parse(schema, filter, zone=zone)
            extra = filter_conditions(
                schema,
                due_from=due_from,
                due_to=due_to,
                due_on=due_on,
                has_time=has_time,
                date_column=date_column,
                zone=zone,
            )
        except ResolutionError as exc:
            apply_resolution(exc)

        predicate = FilterPredicate(conditions=predicate.conditions + tuple(extra), zone=zone)
        query = _query(list_id, filter, due_from, due_to, due_on, has_time, timezone, limit)
        offset = read_cursor(cursor, query) if cursor else skip

        if not predicate.conditions:
            fetched = await client.list_entries(schema.id, limit=limit, skip=offset)
            items = [
                enrich_item(entry_identity(item, schema.id), schema, zone)
                for item in fetched.entries
            ]
            next_cursor = query_cursor(offset + len(items), query) if fetched.more else None
            page = page_metadata(
                returned=len(items),
                limit=limit,
                skip=offset,
                total=None if fetched.more else fetched.total,
                next_cursor=next_cursor,
                truncated=False,
                pages_fetched=fetched.pages_fetched,
            )
            return {"items": items, "page": page}

        upstream = predicate.to_upstream()
        scanned = await client.scan_entries(schema.id, filter=upstream)
        matches = [item for item in scanned.entries if predicate.matches(_fields(item))]
        window = matches[offset : offset + limit]
        more = len(matches) > offset + limit
        items = [enrich_item(entry_identity(item, schema.id), schema, zone) for item in window]
        page = page_metadata(
            returned=len(items),
            limit=limit,
            skip=offset,
            total=None if scanned.truncated else len(matches),
            next_cursor=query_cursor(offset + len(items), query) if more else None,
            truncated=scanned.truncated,
            pages_fetched=scanned.pages_fetched,
        )
        return {"items": items, "page": page}


async def zenkit_get_entry(
    list_id: int | str,
    entry_id: int | str,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Return a single entry with its namespaced identity and local/UTC date forms."""
    zone = resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id)
        payload = await client.get(f"/lists/{schema.id}/entries/{entry_id}")

    if not isinstance(payload, dict):
        raise ToolError(f"Zenkit returned an unexpected payload for entry {entry_id}.")
    return enrich_item(entry_identity(payload, schema.id), schema, zone)


async def zenkit_search_entries(
    query: str,
    lists: list[int | str] | None = None,
    list_id: int | str | None = None,
    mode: str = "contains",
    limit: int = 50,
    cursor: str | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Search entry titles across one or more lists and return namespaced matches."""
    term = query.strip()
    if not term:
        raise ToolError("query must contain at least one non-whitespace character.")
    if mode not in {"contains", "exact"}:
        raise ToolError("mode must be 'contains' or 'exact'.")
    if limit < 1:
        raise ToolError("limit must be at least 1.")
    zone = resolution_zone(timezone)
    query_spec = {
        "query": term,
        "lists": lists,
        "list_id": list_id,
        "mode": mode,
        "timezone": timezone,
    }
    offset = read_cursor(cursor, query_spec) if cursor else 0

    async with ZenkitClient.from_env() as client:
        if list_id is not None:
            references: list[Any] = [list_id]
        elif lists:
            references = list(lists)
        else:
            references = [item["id"] for item in await accessible_lists(client)]

        matches: list[dict[str, Any]] = []
        truncated = False
        pages_fetched = 0
        for reference in references:
            schema = await load_schema(client, reference)
            title = _title_column(schema)
            scanned = await client.scan_entries(schema.id)
            truncated = truncated or scanned.truncated
            pages_fetched += scanned.pages_fetched
            for entry in scanned.entries:
                value = _fields(entry).get(title.field_key or "")
                title_text = "" if value is None else str(value)
                normalized = " ".join(title_text.split()).casefold()
                wanted = " ".join(term.split()).casefold()
                hit = normalized == wanted if mode == "exact" else wanted in normalized
                if hit:
                    item = entry_identity(entry, schema.id)
                    item.update(
                        {
                            "list_name": schema.name,
                            "title": title_text,
                            "match": mode,
                        }
                    )
                    matches.append(enrich_item(item, schema, zone))

    window = matches[offset : offset + limit]
    more = len(matches) > offset + limit
    return {
        "items": window,
        "page": page_metadata(
            returned=len(window),
            limit=limit,
            skip=offset,
            total=None if truncated else len(matches),
            next_cursor=query_cursor(offset + len(window), query_spec) if more else None,
            truncated=truncated,
            pages_fetched=pages_fetched,
        ),
        "lists_scanned": len(references),
    }


async def zenkit_find_duplicates(
    list_id: int | str,
    column: str | None = None,
    limit: int = 100,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Group entries by normalized title, optionally combined with another column."""
    resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id)
        title = _title_column(schema)
        comparison = None
        if column is not None:
            try:
                comparison = schema.resolve_column(column)
            except ResolutionError as exc:
                apply_resolution(exc)
        scanned = await client.scan_entries(schema.id)

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    labels: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in scanned.entries:
        fields = _fields(entry)
        title_text = str(fields.get(title.field_key or "") or "")
        title_key = " ".join(title_text.split()).casefold()
        comparison_text = ""
        if comparison is not None:
            comparison_text = _comparison_value(fields.get(comparison.field_key or ""))
        key = (title_key, comparison_text)
        labels[key] = {"title": title_text, "comparison": comparison_text or None}
        groups.setdefault(key, []).append(entry_identity(entry, schema.id))

    duplicates = [
        {
            "title": labels[key]["title"],
            "comparison": labels[key]["comparison"],
            "entries": entries,
        }
        for key, entries in groups.items()
        if len(entries) > 1
    ]
    duplicates.sort(key=lambda group: group["title"].casefold())
    return {
        "list": list_summary(schema),
        "groups": duplicates[:limit],
        "page": page_metadata(
            returned=len(duplicates[:limit]),
            limit=limit,
            skip=0,
            total=None if scanned.truncated else len(duplicates),
            next_cursor=None,
            truncated=scanned.truncated,
            pages_fetched=scanned.pages_fetched,
        ),
    }


async def zenkit_sum_workload_by_day(
    list_id: int | str,
    date_column: str | None = None,
    due_from: str | None = None,
    due_to: str | None = None,
    due_on: str | None = None,
    has_time: bool | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Sum workload per local day for a list, splitting timed ranges across days."""
    zone = resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        try:
            schema = await load_schema(client, list_id)
            column = select_date_column(schema, date_column)
            conditions = filter_conditions(
                schema,
                due_from=due_from,
                due_to=due_to,
                due_on=due_on,
                has_time=has_time,
                date_column=date_column,
                zone=zone,
            )
        except ResolutionError as exc:
            apply_resolution(exc)
        predicate = FilterPredicate(conditions=tuple(conditions), zone=zone)
        scanned = await client.scan_entries(schema.id)

    range_start, range_end = _range_bounds(due_from, due_to, due_on, zone)
    records: list[WorkloadRecord] = []
    for entry in scanned.entries:
        fields = _fields(entry)
        if predicate.conditions and not predicate.matches(fields):
            continue
        start = epoch_seconds(fields.get(column.field_key or ""))
        records.append(
            WorkloadRecord(
                entry_id=entry.get("id"),
                start=start,
                end=epoch_seconds(fields.get(f"{column.uuid}_endDate")),
                duration=_duration(fields.get(f"{column.uuid}_duration")),
                has_time=bool(fields.get(f"{column.uuid}_hasTime")),
            )
        )

    result = bucket_workload(records, zone, due_from=range_start, due_to=range_end).to_dict()
    result.update(
        {
            "list": list_summary(schema),
            "date_column": column.name,
            "truncated": scanned.truncated,
            "pages_fetched": scanned.pages_fetched,
        }
    )
    return result


def _query(
    list_id: Any,
    filter: Any,
    due_from: Any,
    due_to: Any,
    due_on: Any,
    has_time: Any,
    timezone: Any,
    limit: int,
) -> dict[str, Any]:
    return {
        "list": str(list_id),
        "filter": filter,
        "due_from": due_from,
        "due_to": due_to,
        "due_on": due_on,
        "has_time": has_time,
        "timezone": timezone,
        "limit": limit,
    }


def _fields(entry: dict[str, Any]) -> dict[str, Any]:
    from tools.common import ENTRY_FIELD_KEY

    return {
        key: value
        for key, value in entry.items()
        if isinstance(key, str) and ENTRY_FIELD_KEY.match(key)
    }


def _title_column(schema: ListSchema):
    try:
        return schema.title_column()
    except ResolutionError as exc:
        apply_resolution(exc)


def _comparison_value(raw: Any) -> str:
    if isinstance(raw, list):
        return ",".join(sorted(str(item) for item in raw))
    return "" if raw is None else str(raw).strip().casefold()


def _duration(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    try:
        return int(str(raw))
    except ValueError:
        return None


def _range_bounds(
    due_from: Any, due_to: Any, due_on: Any, zone: Any
) -> tuple[date | None, date | None]:
    try:
        start = (
            date.fromisoformat(resolve_date(due_from, zone).local_start[:10])
            if due_from is not None
            else None
        )
        end = (
            date.fromisoformat(resolve_date(due_to, zone).local_start[:10])
            if due_to is not None
            else None
        )
        if due_on is not None:
            day = date.fromisoformat(resolve_date(due_on, zone).local_start[:10])
            start = day
            end = day
    except DateResolutionError as exc:
        raise ToolError(str(exc)) from exc
    return start, end
