"""Tools for Zenkit users, lists, and columns."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from fastmcp.exceptions import ToolError

from config import Settings, SettingsError
from tools.common import expect
from tools.zenkit_support import list_summary, load_schema
from zenkit_api import ZenkitClient

_IDENTITY_FIELDS = (
    "id",
    "uuid",
    "username",
    "displayname",
    "fullname",
    "emails",
    "imageLink",
    "created_at",
    "last_login",
    "last_seen",
    "organizationId",
)

_CREDENTIAL_KEY_NAMES = frozenset({"key", "apikey", "api_key", "token", "secret", "password"})


def _normalized_key_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _is_credential_key(name: str) -> bool:
    return (
        name.lower() in _CREDENTIAL_KEY_NAMES or _normalized_key_name(name) in _CREDENTIAL_KEY_NAMES
    )


def _redact_credentials(value: Any) -> Any:
    """Recursively drop mapping keys whose name denotes a credential."""
    if isinstance(value, Mapping):
        return {
            key: _redact_credentials(item)
            for key, item in value.items()
            if not isinstance(key, str) or not _is_credential_key(key)
        }
    if isinstance(value, list):
        return [_redact_credentials(item) for item in value]
    return value


def _identity_result(user: Mapping[str, Any]) -> dict[str, Any]:
    """Project a Zenkit user payload onto the documented identity fields."""
    projected = {name: user[name] for name in _IDENTITY_FIELDS if name in user}
    return _redact_credentials(projected)


def zenkit_connection_status() -> dict[str, Any]:
    """Report whether Zenkit credentials are configured, without calling the Zenkit API."""
    try:
        settings = Settings.from_env()
    except SettingsError as exc:
        raise ToolError(str(exc)) from exc

    if settings.configured:
        message = (
            "Zenkit API key is configured. API-backed tools are available; run "
            "zenkit_get_current_user to validate the key."
        )
    else:
        message = (
            "Zenkit API key is not configured. Set ZENKIT_API_KEY to use the API-backed "
            "Zenkit tools."
        )

    return {
        "configured": settings.configured,
        "api_base_url": settings.api_base_url,
        "message": message,
    }


async def zenkit_get_current_user() -> dict[str, Any]:
    """Return the authenticated Zenkit user, validating the configured API key."""
    async with ZenkitClient.from_env() as client:
        payload = await client.get("/users/me")
    user = expect(payload, dict, "the authenticated user")
    return _identity_result(user)


async def zenkit_list_lists() -> list[dict[str, Any]]:
    """List the Zenkit lists the authenticated user can access, with workspace context."""
    async with ZenkitClient.from_env() as client:
        payload = await client.get("/users/me/workspacesWithLists")

    workspaces = expect(payload, list, "the accessible workspaces")
    lists: list[dict[str, Any]] = []
    for workspace in workspaces:
        if not isinstance(workspace, dict):
            continue
        for zenkit_list in workspace.get("lists") or []:
            if not isinstance(zenkit_list, dict):
                continue
            lists.append(
                {
                    "id": zenkit_list.get("id"),
                    "name": zenkit_list.get("name"),
                    "short_id": zenkit_list.get("shortId") or zenkit_list.get("short_id"),
                    "workspace_id": workspace.get("id"),
                    "workspace_name": workspace.get("name"),
                }
            )
    return lists


async def zenkit_get_list(list_id: int | str, refresh: bool = False) -> dict[str, Any]:
    """Return a single Zenkit list by id, shortId, or unique name."""
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id, refresh=refresh)
    return {**list_summary(schema), "cache": schema.cache_meta}


async def zenkit_describe_list(list_id: int | str, refresh: bool = False) -> dict[str, Any]:
    """Describe a list's columns, categories, stage options, and example field payloads.

    Use this before writing with column names. Every column reports its uuid, data type, and
    the `<uuid>_<dataType>` key it stores; categories columns report their valid names and
    ids, and the Stage column reports its ordered stages.
    """
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id, refresh=refresh)

    columns = []
    for column in schema.columns:
        columns.append(
            {
                "id": column.id,
                "uuid": column.uuid,
                "name": column.name,
                "data_type": column.data_type,
                "field_key": column.field_key,
                "resource_role": column.resource_role,
                "categories": [
                    {
                        "id": category.id,
                        "name": category.name,
                        "archived": category.is_archived,
                    }
                    for category in column.categories
                    if not category.is_archived
                ],
            }
        )

    stages = next((column for column in schema.columns if column.is_stage), None)
    return {
        "list": list_summary(schema),
        "columns": columns,
        "stage": (
            {
                "column": stages.name,
                "stages": [
                    {"id": category.id, "name": category.name}
                    for category in stages.categories
                    if not category.is_archived
                ],
            }
            if stages is not None
            else None
        ),
        "example_fields": schema.example_fields(),
        "cache": schema.cache_meta,
    }


async def zenkit_list_columns(list_id: int | str, refresh: bool = False) -> list[dict[str, Any]]:
    """Return a list's columns (Zenkit elements), each with its id, name, and data type."""
    async with ZenkitClient.from_env() as client:
        schema = await load_schema(client, list_id, refresh=refresh)

    return [
        {
            "id": column.id,
            "uuid": column.uuid,
            "name": column.name,
            "data_type": column.data_type,
            "resource_role": column.resource_role,
            "categories": [
                {"id": category.id, "name": category.name}
                for category in column.categories
                if not category.is_archived
            ],
        }
        for column in schema.columns
    ]
