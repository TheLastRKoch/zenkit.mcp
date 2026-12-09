"""Tools that create and update Zenkit entries."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from fastmcp.exceptions import ToolError

from dates import DateResolutionError, epoch_seconds, resolve_date
from resolution import ListSchema, ResolutionError
from tools.common import ENTRY_FIELD_KEY, expect
from tools.zenkit_support import (
    PreparedFields,
    apply_resolution,
    enrich_item,
    entry_identity,
    invalidate_entries,
    list_summary,
    load_schema,
    prepare_fields,
    resolution_zone,
    select_date_column,
)
from zenkit_api import ZenkitClient

_IDEMPOTENCY_MAX = 256
_IDEMPOTENCY_TTL = 24 * 60 * 60
_idempotency: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = OrderedDict()
_idempotency_locks: dict[tuple[str, str], asyncio.Lock] = {}


async def zenkit_create_entry(
    list_id: int | str,
    fields: dict[str, Any],
    timezone: str | None = None,
    stage: str | None = None,
    stage_column: str | None = None,
    dry_run: bool = False,
    dedupe_on: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Create an entry from column names or raw keys, validating before the request.

    ``fields`` may be keyed by column name (for example ``{"Title": "Task", "Due": "today"}``)
    or by ``<element-uuid>_<dataType>``. Category names are resolved to ids. ``stage`` sets a
    categories column (the Stage column by default), ``dry_run`` previews without writing,
    ``dedupe_on`` skips a create when an entry matches every named column, and
    ``idempotency_key`` makes a repeated call return the original result in this process.
    """
    fields = dict(fields)
    return await _with_idempotency(
        list_id,
        idempotency_key,
        lambda: _create(
            list_id,
            fields,
            timezone=timezone,
            stage=stage,
            stage_column=stage_column,
            dry_run=dry_run,
            dedupe_on=dedupe_on,
        ),
    )


async def zenkit_create_task(
    title: str,
    list: int | str,
    due_date: str = "today",
    start: str | None = None,
    end: str | None = None,
    timezone: str | None = None,
    tags: list[str] | None = None,
    stage: str | None = None,
    stage_column: str | None = None,
    fields: dict[str, Any] | None = None,
    dry_run: bool = False,
    dedupe_on: list[str] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Create a task in one call from a list reference, due date, tags, and stage.

    ``list`` accepts a list id, shortId, or unique name. ``due_date`` accepts relative dates
    (``today``, ``+3d``) and ISO values; ``start``/``end`` (``HH:MM``) schedule a timed slot.
    ``tags`` are category names for a categories column named Tags. ``dry_run`` previews the
    resolved write without creating anything.
    """
    if not title.strip():
        raise ToolError("title must contain at least one non-whitespace character.")

    async def factory() -> dict[str, Any]:
        zone = resolution_zone(timezone)
        async with ZenkitClient.from_env() as client:
            schema = await load_schema(client, list)
            raw_fields = _task_fields(schema, title, due_date, start, end, tags, zone, fields)
            return await _create_prepared(
                client,
                schema,
                raw_fields,
                zone=zone,
                stage=stage,
                stage_column=stage_column,
                dry_run=dry_run,
                dedupe_on=dedupe_on,
                status="created",
            )

    return await _with_idempotency(list, idempotency_key, factory)


async def zenkit_update_entry(
    list_id: int | str,
    entry_id: int | str,
    fields: dict[str, Any],
    timezone: str | None = None,
    stage: str | None = None,
    stage_column: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Update an entry from column names or raw keys, rejecting unknown keys first.

    Only the supplied values are sent. ``stage`` updates a categories column, and
    ``dry_run`` resolves and validates the update without sending it.
    """
    if not fields and stage is None:
        raise ToolError("fields must contain at least one custom column value.")

    zone = resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id)
        try:
            prepared = prepare_fields(
                schema,
                fields,
                zone,
                stage=stage,
                stage_column=stage_column,
            )
        except ResolutionError as exc:
            apply_resolution(exc)

        if dry_run:
            return _preview(schema, prepared)

        payload = await client.update_entry(schema.id, entry_id, prepared.fields)

    invalidate_entries(client, schema.id)
    entry = expect(payload, dict, f"entry {entry_id} in list {schema.id}")
    result = enrich_item(entry_identity(entry, schema.id), schema, zone)
    result.update({"status": "updated", "resolved": _resolution_report(schema, prepared)})
    return result


async def zenkit_batch_create_entries(
    list_id: int | str,
    items: list[dict[str, Any]],
    dry_run: bool = False,
    stop_on_error: bool = False,
    dedupe_on: list[str] | None = None,
    timezone: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Create several entries, reporting success or failure per item in input order.

    Validation or request failures are reported per item; later items still run unless
    ``stop_on_error`` is set. ``dry_run`` resolves every item and writes nothing.
    """
    zone = resolution_zone(timezone)

    async def factory() -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        stopped = False
        async with ZenkitClient.from_env() as client:
            schema = await load_schema(client, list_id)
            for index, item in enumerate(items):
                if stopped:
                    results.append({"index": index, "status": "not_attempted"})
                    continue
                try:
                    if not isinstance(item, Mapping):
                        raise ToolError("Every batch item must be a field mapping.")
                    result = await _create_prepared(
                        client,
                        schema,
                        dict(item),
                        zone=zone,
                        dry_run=dry_run,
                        dedupe_on=dedupe_on,
                        status="created",
                    )
                    results.append({"index": index, **result})
                except (ResolutionError, ToolError) as exc:
                    results.append({"index": index, "status": "failed", "error": str(exc)})
                    if stop_on_error:
                        stopped = True
        return {"items": results, "summary": _summary(results, items), "dry_run": dry_run}

    return await _with_idempotency(list_id, idempotency_key, factory)


async def zenkit_batch_update_entries(
    list_id: int | str,
    updates: list[dict[str, Any]],
    dry_run: bool = False,
    stop_on_error: bool = False,
    timezone: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Update several entries, reporting success or failure per item in input order.

    Each item is ``{"entry_id": ..., "fields": {...}}``; a missing or malformed entry
    reference fails that item before any request.
    """
    zone = resolution_zone(timezone)

    async def factory() -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        stopped = False
        async with ZenkitClient.from_env() as client:
            schema = await load_schema(client, list_id)
            for index, update in enumerate(updates):
                if stopped:
                    results.append({"index": index, "status": "not_attempted"})
                    continue
                try:
                    if not isinstance(update, Mapping):
                        raise ToolError("Every batch update item must be a mapping.")
                    entry_id = update.get("entry_id")
                    if entry_id in (None, ""):
                        raise ToolError("entry_id is required for every batch update item.")
                    fields = update.get("fields") or {}
                    prepared = prepare_fields(
                        schema,
                        fields,
                        zone,
                        stage=update.get("stage"),
                        stage_column=update.get("stage_column"),
                    )
                    if dry_run:
                        results.append({"index": index, **_preview(schema, prepared)})
                        continue
                    payload = await client.update_entry(schema.id, entry_id, prepared.fields)
                    invalidate_entries(client, schema.id)
                    entry = expect(payload, dict, f"entry {entry_id} in list {schema.id}")
                    result = enrich_item(entry_identity(entry, schema.id), schema, zone)
                    result.update(
                        {"status": "updated", "resolved": _resolution_report(schema, prepared)}
                    )
                    results.append({"index": index, **result})
                except (ResolutionError, ToolError) as exc:
                    results.append({"index": index, "status": "failed", "error": str(exc)})
                    if stop_on_error:
                        stopped = True
        return {"items": results, "summary": _summary(results, updates), "dry_run": dry_run}

    return await _with_idempotency(list_id, idempotency_key, factory)


def _task_fields(
    schema: ListSchema,
    title: str,
    due_date: str,
    start: str | None,
    end: str | None,
    tags: list[str] | None,
    zone: Any,
    extra: Mapping[str, Any] | None,
) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    try:
        title_column = schema.title_column()
    except ResolutionError as exc:
        apply_resolution(exc)
    raw[title_column.name] = title

    try:
        due = select_date_column(schema, None)
        raw[due.name] = resolve_date(due_date, zone, start=start, end=end)
    except (ResolutionError, DateResolutionError) as exc:
        raise ToolError(str(exc)) from exc

    if tags is not None:
        tag_columns = [
            column
            for column in schema.categories_columns
            if column.name.casefold().strip() == "tags"
        ]
        if not tag_columns:
            raise ToolError(
                "The list has no categories column named 'Tags'. Available categories columns: "
                + (", ".join(column.name for column in schema.categories_columns) or "none")
            )
        raw[tag_columns[0].name] = tags

    for key in extra or {}:
        if key in raw:
            raise ToolError(
                f"fields[{key!r}] duplicates a value already supplied by the task arguments."
            )
    raw.update(extra or {})
    return raw


async def _create(
    list_id: Any,
    fields: Mapping[str, Any],
    *,
    timezone: str | None,
    stage: str | None,
    stage_column: str | None,
    dry_run: bool,
    dedupe_on: list[str] | None,
) -> dict[str, Any]:
    zone = resolution_zone(timezone)
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id)
        return await _create_prepared(
            client,
            schema,
            fields,
            zone=zone,
            stage=stage,
            stage_column=stage_column,
            dry_run=dry_run,
            dedupe_on=dedupe_on,
            status="created",
        )


async def _create_prepared(
    client: ZenkitClient,
    schema: ListSchema,
    fields: Mapping[str, Any],
    *,
    zone: Any,
    stage: str | None = None,
    stage_column: str | None = None,
    dry_run: bool = False,
    dedupe_on: list[str] | None = None,
    status: str,
) -> dict[str, Any]:
    try:
        prepared = prepare_fields(schema, fields, zone, stage=stage, stage_column=stage_column)
    except ResolutionError as exc:
        raise ToolError(exc.render()) from exc

    if dedupe_on:
        duplicate = await _find_duplicate(client, schema, prepared, dedupe_on)
        if duplicate is not None:
            entry, truncated = duplicate
            result = enrich_item(entry_identity(entry, schema.id), schema, zone)
            result.update(
                {
                    "status": "skipped",
                    "dedupe": True,
                    "dedupe_truncated": truncated,
                    "resolved": prepared.resolved,
                }
            )
            return result

    if dry_run:
        return _preview(schema, prepared)

    payload = await client.post(f"/lists/{schema.id}/entries", json=prepared.fields)
    invalidate_entries(client, schema.id)
    entry = expect(payload, dict, f"the entry created in list {schema.id}")
    result = enrich_item(entry_identity(entry, schema.id), schema, zone)
    result.update({"status": status, "resolved": _resolution_report(schema, prepared)})
    return result


async def _find_duplicate(
    client: ZenkitClient,
    schema: ListSchema,
    prepared: PreparedFields,
    dedupe_on: list[str],
) -> tuple[dict[str, Any], bool] | None:
    columns = []
    for reference in dedupe_on:
        try:
            column = schema.resolve_column(reference)
        except ResolutionError as exc:
            apply_resolution(exc)
        columns.append(column)

    expected = {column.field_key: prepared.fields.get(column.field_key or "") for column in columns}
    scanned = await client.scan_entries(schema.id)
    for entry in scanned.entries:
        fields = {
            key: value
            for key, value in entry.items()
            if isinstance(key, str) and ENTRY_FIELD_KEY.match(key)
        }
        if all(
            _values_equal(fields.get(key), expected[key], column.data_type)
            for key, column in zip(expected, columns, strict=True)
        ):
            return entry, scanned.truncated
    return None


def _values_equal(left: Any, right: Any, data_type: str | None) -> bool:
    if data_type == "date":
        return epoch_seconds(left) == epoch_seconds(right)
    if data_type == "categories":
        return _id_set(left) == _id_set(right)
    if data_type == "number":
        return _as_number(left) == _as_number(right)
    return _text(left) == _text(right)


def _id_set(value: Any) -> set[str]:
    if value is None:
        return set()
    items = value if isinstance(value, list) else [value]
    ids = set()
    for item in items:
        if isinstance(item, Mapping):
            if "id" in item:
                ids.add(str(item["id"]))
        else:
            ids.add(str(item))
    return ids


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return "" if value is None else " ".join(str(value).split()).casefold()


def _preview(schema: ListSchema, prepared: PreparedFields) -> dict[str, Any]:
    return {
        "dry_run": True,
        "status": "preview",
        "list": list_summary(schema),
        "fields": prepared.fields,
        "resolved": _resolution_report(schema, prepared),
        "dates": prepared.dates,
    }


def _resolution_report(schema: ListSchema, prepared: PreparedFields) -> dict[str, Any]:
    fields = {key: value for key, value in prepared.resolved.items() if key != "stage"}
    return {
        "list": list_summary(schema),
        "fields": fields,
        "stage": prepared.resolved.get("stage"),
        "dates": prepared.dates,
    }


def _summary(results: list[dict[str, Any]], items: list[Any]) -> dict[str, int]:
    counts = {
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "preview": 0,
        "failed": 0,
        "not_attempted": 0,
    }
    for result in results:
        status = result.get("status", "failed")
        counts[status] = counts.get(status, 0) + 1
    return {"total": len(items), **counts}


async def _with_idempotency(
    list_id: Any,
    key: str | None,
    factory: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    if not key:
        return await factory()

    cache_key = (str(list_id), str(key))
    lock = _idempotency_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        cached = _idempotency_get(cache_key)
        if cached is not None:
            return {**cached, "idempotent_replay": True}
        result = await factory()
        if not result.get("dry_run"):
            _idempotency_put(cache_key, result)
        return result


def _idempotency_get(key: tuple[str, str]) -> dict[str, Any] | None:
    entry = _idempotency.get(key)
    if entry is None:
        return None
    stored_at, result = entry
    if time.monotonic() - stored_at > _IDEMPOTENCY_TTL:
        _idempotency.pop(key, None)
        return None
    _idempotency.move_to_end(key)
    return result


def _idempotency_put(key: tuple[str, str], result: dict[str, Any]) -> None:
    _idempotency[key] = (time.monotonic(), result)
    _idempotency.move_to_end(key)
    while len(_idempotency) > _IDEMPOTENCY_MAX:
        _idempotency.popitem(last=False)


def _reset_idempotency_for_tests() -> None:
    _idempotency.clear()
    _idempotency_locks.clear()
