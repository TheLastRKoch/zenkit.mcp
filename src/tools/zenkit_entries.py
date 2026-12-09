"""Tools that read and query Zenkit entries."""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime
from typing import Any

from fastmcp.exceptions import ToolError

from cache import CacheResult
from config import Settings
from dates import DateResolutionError, epoch_seconds, resolve_date
from resolution import Column, FilterPredicate, ListSchema, ResolutionError
from tools.common import ENTRY_FIELD_KEY
from tools.zenkit_support import (
    accessible_lists,
    apply_resolution,
    cached_filtered_scan,
    cached_page,
    cached_query,
    cached_scan,
    enrich_item,
    entry_identity,
    filter_conditions,
    list_summary,
    load_schema,
    page_metadata,
    query_cursor,
    query_digest,
    read_cursor,
    resolution_zone,
    select_date_column,
)
from workload import SPREAD, START_DAY, WorkloadRecord, bucket_workload
from zenkit_api import DEFAULT_PAGE_SIZE, EntryPage, ZenkitClient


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
    updated_since: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return a page of entries with page, cache, and filter metadata.

    ``filter`` maps a column name to one operator object. ``due_from``/``due_to`` are
    inclusive local days; ``due_on`` selects one day; ``has_time`` selects timed or date-only
    entries. ``updated_since`` keeps entries changed at or after that cutoff. ``refresh``
    bypasses the cache.
    """
    if limit < 1:
        raise ToolError("limit must be at least 1.")
    if skip < 0:
        raise ToolError("skip must be zero or greater.")
    zone = resolution_zone(timezone)
    cutoff = _cutoff(updated_since, zone)

    async with ZenkitClient.from_env() as client:
        try:
            schema = await load_schema(client, list_id, refresh=refresh)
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
        terms = predicate.upstream_terms()
        client_only = any(condition.to_upstream() is None for condition in predicate.conditions)

        if not predicate.conditions and cutoff is None:
            fetched, cache_result = await cached_page(
                client, schema.id, limit=limit, skip=offset, refresh=refresh
            )
            return _envelope(schema, fetched, zone, cache_result, offset, limit, query, terms=[])

        if terms and not client_only and cutoff is None:
            digest = query_digest({"terms": terms, "due": extra, "timezone": timezone})
            fetched, cache_result = await cached_query(
                client,
                schema.id,
                terms=terms,
                digest=digest,
                limit=limit,
                skip=offset,
                refresh=refresh,
            )
            matches = [item for item in fetched.entries if predicate.matches(_fields(item))]
            fetched = _window(fetched, matches, offset, limit)
            return _envelope(schema, fetched, zone, cache_result, offset, limit, query, terms=terms)

        if terms:
            digest = query_digest({"terms": terms, "due": extra, "timezone": timezone})
            scanned, cache_result = await cached_filtered_scan(
                client, schema.id, terms=terms, digest=digest, refresh=refresh
            )
        else:
            scanned, cache_result = await cached_scan(client, schema.id, refresh=refresh)
        scanned, cache_result = await _refresh_for_cutoff(
            client, schema.id, scanned, cache_result, cutoff, terms, refresh
        )
        matches = [item for item in scanned.entries if predicate.matches(_fields(item))]
        if cutoff is not None:
            matches = _after_cutoff(matches, cutoff)
        fetched = _window(scanned, matches, offset, limit)
        return _envelope(
            schema,
            fetched,
            zone,
            cache_result,
            offset,
            limit,
            query,
            terms=terms,
            incremental_mode="client" if cutoff is not None else None,
        )


async def zenkit_get_entry(
    list_id: int | str,
    entry_id: int | str,
    timezone: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return a single entry with its namespaced identity and local/UTC date forms."""
    zone = resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id, refresh=refresh)
        payload = await client.get(f"/lists/{schema.id}/entries/{entry_id}")

    if not isinstance(payload, dict):
        raise ToolError(f"Zenkit returned an unexpected payload for entry {entry_id}.")
    result = enrich_item(entry_identity(payload, schema.id), schema, zone)
    result["cache"] = schema.cache_meta
    return result


async def zenkit_search_entries(
    query: str,
    lists: list[int | str] | None = None,
    list_id: int | str | None = None,
    mode: str = "contains",
    limit: int = 50,
    cursor: str | None = None,
    timezone: str | None = None,
    updated_since: str | None = None,
    refresh: bool = False,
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
    cutoff = _cutoff(updated_since, zone)
    query_spec = {
        "query": term,
        "lists": lists,
        "list_id": list_id,
        "mode": mode,
        "timezone": timezone,
    }
    offset = read_cursor(cursor, query_spec) if cursor else 0
    settings = Settings.from_env()
    semaphore = asyncio.Semaphore(settings.max_concurrency)

    async with ZenkitClient.from_env() as client:
        if list_id is not None:
            references: list[Any] = [list_id]
        elif lists:
            references = list(lists)
        else:
            references = [item["id"] for item in await accessible_lists(client)]

        async def scan_one(reference: Any) -> tuple[list[dict[str, Any]], EntryPage, CacheResult]:
            async with semaphore:
                schema = await load_schema(client, reference, refresh=refresh)
                title = _title_column(schema)
                terms = []
                if title.field_key and title.id is not None:
                    terms = [
                        {
                            "elementId": title.id,
                            "modus": "contains",
                            "text": term,
                        }
                    ]
                if terms:
                    digest = query_digest({"terms": terms, "mode": mode})
                    scanned, cache_result = await cached_filtered_scan(
                        client, schema.id, terms=terms, digest=digest, refresh=refresh
                    )
                else:
                    scanned, cache_result = await cached_scan(client, schema.id, refresh=refresh)
                scanned, cache_result = await _refresh_for_cutoff(
                    client, schema.id, scanned, cache_result, cutoff, terms, refresh
                )
                entries = scanned.entries
                if cutoff is not None:
                    entries = _after_cutoff(entries, cutoff)
                matches = []
                wanted = " ".join(term.split()).casefold()
                for entry in entries:
                    value = _fields(entry).get(title.field_key or "")
                    text = "" if value is None else str(value)
                    normalized = " ".join(text.split()).casefold()
                    hit = normalized == wanted if mode == "exact" else wanted in normalized
                    if hit:
                        item = entry_identity(entry, schema.id)
                        item.update({"list_name": schema.name, "title": text, "match": mode})
                        matches.append(enrich_item(item, schema, zone))
                return matches, scanned, cache_result

        results = await asyncio.gather(*(scan_one(reference) for reference in references))

    matches: list[dict[str, Any]] = []
    truncated = False
    pages_fetched = 0
    cache_hits = 0
    cache_age = 0.0
    for items, scanned, cache_result in results:
        matches.extend(items)
        truncated = truncated or scanned.truncated
        pages_fetched += scanned.pages_fetched
        cache_hits += int(cache_result.hit)
        cache_age = max(cache_age, cache_result.age_seconds)

    window = matches[offset : offset + limit]
    more = len(matches) > offset + limit
    cache_meta = {
        "source": "memory" if cache_hits == len(results) else "api",
        "age_seconds": round(cache_age, 2),
        "pages_fetched": 0 if cache_hits == len(results) else pages_fetched,
    }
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
            cache=cache_meta,
            filter_mode="server"
            if any(result[1].filter_mode == "server" for result in results)
            else "scan",
            incremental_mode="client" if cutoff is not None else None,
        ),
        "lists_scanned": len(references),
    }


async def zenkit_find_duplicates(
    list_id: int | str,
    column: str | None = None,
    limit: int = 100,
    timezone: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Group entries by normalized title, optionally combined with another column."""
    resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id, refresh=refresh)
        title = _title_column(schema)
        comparison = None
        if column is not None:
            try:
                comparison = schema.resolve_column(column)
            except ResolutionError as exc:
                apply_resolution(exc)
        scanned, cache_result = await cached_scan(client, schema.id, refresh=refresh)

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
            cache=cache_result.metadata(pages_fetched=scanned.pages_fetched),
        ),
    }


async def zenkit_sum_workload_by_day(
    list_id: int | str,
    workload_column: str | None = None,
    date_column: str | None = None,
    range_policy: str = START_DAY,
    due_from: str | None = None,
    due_to: str | None = None,
    due_on: str | None = None,
    has_time: bool | None = None,
    timezone: str | None = None,
    updated_since: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Sum planned Workload hours per local day and report calendar span separately."""
    if range_policy not in {START_DAY, SPREAD}:
        raise ToolError("range_policy must be 'start_day' or 'spread'.")
    zone = resolution_zone(timezone)
    cutoff = _cutoff(updated_since, zone)

    async with ZenkitClient.from_env() as client:
        try:
            schema = await load_schema(client, list_id, refresh=refresh)
            column = select_date_column(schema, date_column)
            workload = _workload_column(schema, workload_column)
            conditions = filter_conditions(
                schema,
                due_from=due_from,
                due_to=due_to,
                due_on=due_on,
                has_time=has_time,
                date_column=date_column,
                zone=zone,
                range_aware=range_policy == SPREAD,
            )
        except ResolutionError as exc:
            apply_resolution(exc)

        predicate = FilterPredicate(conditions=tuple(conditions), zone=zone)
        scanned, cache_result = await cached_scan(client, schema.id, refresh=refresh)
        scanned, cache_result = await _refresh_for_cutoff(
            client, schema.id, scanned, cache_result, cutoff, [], refresh
        )

    records: list[WorkloadRecord] = []
    title = _title_column(schema)
    for entry in scanned.entries:
        fields = _fields(entry)
        if predicate.conditions and not predicate.matches(fields):
            continue
        if cutoff is not None and not _entry_after_cutoff(entry, cutoff):
            continue
        workload_seconds = None
        if workload is not None:
            workload_seconds = _hours_to_seconds(fields.get(workload.field_key or ""))
        records.append(
            WorkloadRecord(
                entry_id=entry.get("id"),
                title=str(fields.get(title.field_key or "") or ""),
                start=epoch_seconds(fields.get(column.field_key or "")),
                end=epoch_seconds(fields.get(f"{column.uuid}_endDate")),
                has_time=bool(fields.get(f"{column.uuid}_hasTime")),
                workload_seconds=workload_seconds,
            )
        )

    range_start, range_end = _range_bounds(due_from, due_to, due_on, zone)
    source = "column" if workload is not None else "timed_span"
    result = bucket_workload(
        records,
        zone,
        policy=range_policy,
        due_from=range_start,
        due_to=range_end,
        workload_source=source,
    ).to_dict()
    result.update(
        {
            "list": list_summary(schema),
            "date_column": column.name,
            "workload_column": workload.name if workload is not None else None,
            "workload_source": source,
            "range_policy": range_policy,
            "warning": (
                None
                if workload is not None
                else "No Workload column was found; timed entries use their calendar span."
            ),
            "truncated": scanned.truncated,
            "pages_fetched": scanned.pages_fetched,
            "cache": cache_result.metadata(pages_fetched=scanned.pages_fetched),
            "incremental_mode": "client" if cutoff is not None else None,
        }
    )
    return result


def _envelope(
    schema: ListSchema,
    page: EntryPage,
    zone: Any,
    cache_result: CacheResult,
    offset: int,
    limit: int,
    query: dict[str, Any],
    *,
    terms: list[dict[str, Any]],
    incremental_mode: str | None = None,
) -> dict[str, Any]:
    matches = page.entries
    more = page.more
    items = [enrich_item(entry_identity(item, schema.id), schema, zone) for item in matches]
    next_cursor = query_cursor(offset + len(items), query) if more else None
    return {
        "items": items,
        "page": page_metadata(
            returned=len(items),
            limit=limit,
            skip=offset,
            total=page.total,
            next_cursor=next_cursor,
            truncated=page.truncated,
            pages_fetched=page.pages_fetched,
            cache=cache_result.metadata(pages_fetched=page.pages_fetched),
            filter_mode=page.filter_mode,
            incremental_mode=incremental_mode,
        ),
    }


def _window(
    scanned: EntryPage,
    matches: list[dict[str, Any]],
    offset: int,
    limit: int,
) -> EntryPage:
    window = matches[offset : offset + limit]
    more = len(matches) > offset + limit
    total = None if scanned.truncated else len(matches)
    from dataclasses import replace

    return replace(
        scanned,
        entries=window,
        more=more,
        total=total,
        pages_fetched=scanned.pages_fetched,
    )


async def _refresh_for_cutoff(
    client: ZenkitClient,
    list_id: Any,
    scanned: EntryPage,
    cache_result: CacheResult,
    cutoff: float | None,
    terms: list[dict[str, Any]],
    refresh: bool,
) -> tuple[EntryPage, CacheResult]:
    if cutoff is None or not cache_result.hit or refresh:
        return scanned, cache_result
    if cutoff <= time.time() - cache_result.age_seconds:
        return scanned, cache_result
    if terms:
        digest = query_digest(terms)
        return await cached_filtered_scan(client, list_id, terms=terms, digest=digest, refresh=True)
    return await cached_scan(client, list_id, refresh=True)


def _cutoff(updated_since: str | None, zone: Any) -> float | None:
    if updated_since is None:
        return None
    try:
        resolved = resolve_date(updated_since, zone)
    except DateResolutionError as exc:
        raise ToolError(str(exc)) from exc
    return datetime.fromisoformat(resolved.utc_start).timestamp()


def _entry_after_cutoff(entry: dict[str, Any], cutoff: float) -> bool:
    timestamp = None
    for name in ("updated_at", "last_modified", "modified_at"):
        timestamp = epoch_seconds(entry.get(name))
        if timestamp is not None:
            break
    return timestamp is not None and timestamp >= cutoff


def _after_cutoff(entries: list[dict[str, Any]], cutoff: float) -> list[dict[str, Any]]:
    if not entries:
        return entries
    if not any(
        epoch_seconds(entry.get(name)) is not None
        for entry in entries
        for name in ("updated_at", "last_modified", "modified_at")
    ):
        raise ToolError(
            "updated_since is not supported for this list: entries expose no "
            "updated_at, last_modified, or modified_at field."
        )
    return [entry for entry in entries if _entry_after_cutoff(entry, cutoff)]


def _workload_column(schema: ListSchema, reference: str | None) -> Column | None:
    if reference is not None:
        try:
            column = schema.resolve_column(reference)
        except ResolutionError as exc:
            apply_resolution(exc)
        if column.data_type != "number":
            raise ToolError(
                f"Workload column {column.name!r} is {column.data_type!r}, not a number column."
            )
        return column
    for column in schema.columns_for("number"):
        if column.resource_role == "workload" or "workload" in column.name.casefold():
            return column
    return None


def _hours_to_seconds(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        hours = float(raw)
    except (TypeError, ValueError):
        return None
    return int(round(hours * 3600))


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
    return {
        key: value
        for key, value in entry.items()
        if isinstance(key, str) and ENTRY_FIELD_KEY.match(key)
    }


def _title_column(schema: ListSchema) -> Column:
    try:
        return schema.title_column()
    except ResolutionError as exc:
        apply_resolution(exc)


def _comparison_value(raw: Any) -> str:
    if isinstance(raw, list):
        return ",".join(sorted(str(item) for item in raw))
    return "" if raw is None else str(raw).strip().casefold()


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
            start = start or day
            end = end or day
    except DateResolutionError as exc:
        raise ToolError(str(exc)) from exc
    if start and end and start > end:
        raise ToolError("due_from must not be after due_to.")
    return start, end
