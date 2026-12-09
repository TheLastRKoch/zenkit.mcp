"""Tests for Zenkit tools, exercised through FastMCP's in-memory client."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from cache import reset_caches
from config import API_BASE_URL_ENV_VAR, API_KEY_ENV_VAR, DEFAULT_API_BASE_URL
from tools.zenkit import _identity_result, register
from tools.zenkit_writes import _reset_idempotency_for_tests
from zenkit_api import ZenkitClient, reset_filter_contract

TEST_API_KEY = "test-api-key"
TEST_BASE_URL = "https://example.test/api/v1"
LIST_ID = 3639611
TITLE_ELEMENT_UUID = "c0148d60-c58a-4e17-89b6-3f5cc0c0785b"
DUE_ELEMENT_UUID = "d0148d60-c58a-4e17-89b6-3f5cc0c0785b"
STAGE_ELEMENT_UUID = "e0148d60-c58a-4e17-89b6-3f5cc0c0785b"
TAGS_ELEMENT_UUID = "f0148d60-c58a-4e17-89b6-3f5cc0c0785b"
TITLE_FIELD_KEY = f"{TITLE_ELEMENT_UUID}_text"
DUE_FIELD_KEY = f"{DUE_ELEMENT_UUID}_date"
STAGE_FIELD_KEY = f"{STAGE_ELEMENT_UUID}_categories"
TAGS_FIELD_KEY = f"{TAGS_ELEMENT_UUID}_categories"

NEW_TOOL_NAMES = (
    "zenkit_get_current_user",
    "zenkit_list_lists",
    "zenkit_get_list",
    "zenkit_describe_list",
    "zenkit_list_columns",
    "zenkit_get_entries",
    "zenkit_get_entry",
    "zenkit_search_entries",
    "zenkit_find_duplicates",
    "zenkit_sum_workload_by_day",
    "zenkit_create_task",
    "zenkit_create_entry",
    "zenkit_update_entry",
    "zenkit_batch_create_entries",
    "zenkit_batch_update_entries",
)


class StubZenkit:
    """Records requests made through the client and replies from a configured table."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._responses: dict[tuple[str, str], tuple[int, Any]] = {}
        self._dynamic: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}

    def reply(self, method: str, path: str, payload: Any, status: int = 200) -> None:
        self._responses[(method, path)] = (status, payload)

    def reply_dynamic(
        self, method: str, path: str, handler: Callable[[httpx.Request], httpx.Response]
    ) -> None:
        self._dynamic[(method, path)] = handler

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, self._path(request))
        if key in self._dynamic:
            return self._dynamic[key](request)
        status, payload = self._responses.get(key, (404, {"error": "not found"}))
        return httpx.Response(status, json=payload)

    def bodies(self, method: str, path: str) -> list[Any]:
        return [
            json.loads(request.content)
            for request in self.requests
            if request.method == method and self._path(request) == path
        ]

    def count(self, method: str, path: str) -> int:
        return sum(
            1
            for request in self.requests
            if request.method == method and self._path(request) == path
        )

    @staticmethod
    def _path(request: httpx.Request) -> str:
        return request.url.path.removeprefix("/api/v1")


def make_element(
    uuid: str,
    name: str,
    data_type: str,
    *,
    element_id: int,
    role: str | None = None,
    categories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    business: dict[str, Any] = {data_type: []}
    if categories is not None:
        business["categories"] = categories
    return {
        "id": element_id,
        "uuid": uuid,
        "name": name,
        "dataType": data_type,
        "resourceRole": role,
        "businessData": business,
    }


TITLE_ELEMENT = make_element(TITLE_ELEMENT_UUID, "Title", "text", element_id=41102987, role="title")
DUE_ELEMENT = make_element(DUE_ELEMENT_UUID, "Due", "date", element_id=41102988)
STAGE_ELEMENT = make_element(
    STAGE_ELEMENT_UUID,
    "Stage",
    "categories",
    element_id=41102989,
    categories=[
        {"id": 1, "name": "Todo"},
        {"id": 2, "name": "Doing"},
        {"id": 3, "name": "Done"},
    ],
)
TAGS_ELEMENT = make_element(
    TAGS_ELEMENT_UUID,
    "Tags",
    "categories",
    element_id=41102990,
    categories=[
        {"id": 10, "name": "Security & Compliance"},
        {"id": 11, "name": "Backend"},
    ],
)
DEFAULT_ELEMENTS = [TITLE_ELEMENT, DUE_ELEMENT, STAGE_ELEMENT, TAGS_ELEMENT]


def stub_schema(
    zenkit: StubZenkit,
    list_id: int | str = LIST_ID,
    *,
    elements: list[dict[str, Any]] | None = None,
    name: str = "Sprint",
    short_id: str = "sprint-1",
    lists: list[dict[str, Any]] | None = None,
) -> None:
    zenkit.reply("GET", f"/lists/{list_id}", {"id": list_id, "name": name, "shortId": short_id})
    zenkit.reply("GET", f"/lists/{list_id}/elements", elements or DEFAULT_ELEMENTS)
    zenkit.reply(
        "GET",
        "/users/me/workspacesWithLists",
        lists
        or [
            {
                "id": 1,
                "name": "Work",
                "lists": [{"id": list_id, "name": name, "shortId": short_id}],
            }
        ],
    )


@pytest.fixture(autouse=True)
def clean_zenkit_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
    monkeypatch.delenv(API_BASE_URL_ENV_VAR, raising=False)
    monkeypatch.delenv("ZENKIT_TIMEZONE", raising=False)
    _reset_idempotency_for_tests()
    reset_caches()
    reset_filter_contract()
    yield
    _reset_idempotency_for_tests()
    reset_caches()
    reset_filter_contract()


@pytest.fixture
def server() -> FastMCP:
    server = FastMCP("test")
    register(server)
    return server


@pytest.fixture
def zenkit(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubZenkit]:
    """Route every tool call through a stubbed transport with a configured test key."""
    stub = StubZenkit()
    transport = httpx.MockTransport(stub.handler)
    original_from_env = ZenkitClient.from_env.__func__

    def from_env(
        cls: type[ZenkitClient],
        environ: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> ZenkitClient:
        kwargs.setdefault("transport", transport)
        return original_from_env(cls, environ, **kwargs)

    monkeypatch.setattr(ZenkitClient, "from_env", classmethod(from_env))
    monkeypatch.setenv(API_KEY_ENV_VAR, TEST_API_KEY)
    monkeypatch.setenv(API_BASE_URL_ENV_VAR, TEST_BASE_URL)
    yield stub


async def test_status_reports_unconfigured_without_credentials(server: FastMCP) -> None:
    async with Client(server) as client:
        result = await client.call_tool("zenkit_connection_status", {})

    assert result.data["configured"] is False
    assert result.data["api_base_url"] == DEFAULT_API_BASE_URL


async def test_status_reports_configured_with_credentials(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV_VAR, "test-api-key")

    async with Client(server) as client:
        result = await client.call_tool("zenkit_connection_status", {})

    assert result.data["configured"] is True


async def test_status_reports_overridden_base_url(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_BASE_URL_ENV_VAR, "https://example.test/api/v1")

    async with Client(server) as client:
        result = await client.call_tool("zenkit_connection_status", {})

    assert result.data["api_base_url"] == "https://example.test/api/v1"


async def test_malformed_base_url_raises_tool_error(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_BASE_URL_ENV_VAR, "not-a-url")

    async with Client(server) as client:
        with pytest.raises(ToolError, match=API_BASE_URL_ENV_VAR):
            await client.call_tool("zenkit_connection_status", {})


async def test_plaintext_base_url_raises_tool_error(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_BASE_URL_ENV_VAR, "http://example.test/api/v1")

    async with Client(server) as client:
        with pytest.raises(ToolError, match=API_BASE_URL_ENV_VAR) as excinfo:
            await client.call_tool("zenkit_connection_status", {})

    assert "https" in str(excinfo.value).lower()


async def test_api_key_is_never_exposed(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "super-secret-zenkit-key"
    monkeypatch.setenv(API_KEY_ENV_VAR, secret)
    caplog.set_level(logging.DEBUG)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_connection_status", {})

    assert secret not in repr(result)
    assert secret not in str(result)
    assert secret not in caplog.text


async def test_status_makes_no_network_connections(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("zenkit_connection_status must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", fail_connect)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_connection_status", {})

    assert result.data["configured"] is False


async def test_get_current_user_returns_authenticated_user(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    zenkit.reply("GET", "/users/me", {"id": 7, "displayname": "Ada Lovelace"})

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_current_user", {})

    assert result.data["id"] == 7
    assert result.data["displayname"] == "Ada Lovelace"
    assert str(zenkit.requests[0].url) == f"{TEST_BASE_URL}/users/me"
    assert zenkit.requests[0].headers["Zenkit-API-Key"] == TEST_API_KEY


async def test_get_current_user_rejects_invalid_credentials(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    zenkit.reply("GET", "/users/me", {"error": "unauthorized"}, status=401)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="credentials"):
            await client.call_tool("zenkit_get_current_user", {})


def test_identity_result_drops_credential_keys() -> None:
    user = {
        "id": 7,
        "displayname": "Ada Lovelace",
        "api_key": "leaked-key-value",
        "session": {"refreshToken": "leaked-refresh", "token": "leaked-token"},
        "unmapped": "dropped",
    }

    result = _identity_result(user)
    rendered = repr(result)

    assert result["id"] == 7
    assert result["displayname"] == "Ada Lovelace"
    assert set(result) == {"id", "displayname"}
    assert "leaked-key-value" not in rendered
    assert "leaked-refresh" not in rendered
    assert "leaked-token" not in rendered


async def test_get_current_user_omits_credentials_from_the_payload(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    zenkit.reply(
        "GET",
        "/users/me",
        {
            "id": 7,
            "displayname": "Ada Lovelace",
            "username": "ada",
            "emails": [{"email": "ada@example.test", "verified": True}],
            "api_key": "leaked-key-value",
            "refreshToken": "leaked-refresh",
        },
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_current_user", {})

    assert result.data["id"] == 7
    assert result.data["displayname"] == "Ada Lovelace"
    assert result.data["emails"] == [{"email": "ada@example.test", "verified": True}]
    assert "api_key" not in result.data
    assert "refreshToken" not in result.data


async def test_list_lists_returns_lists_with_workspace_context(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    zenkit.reply(
        "GET",
        "/users/me/workspacesWithLists",
        [
            {
                "id": 1,
                "name": "Work",
                "lists": [
                    {"id": "Hb6sAdzINt", "name": "Sprint", "shortId": "hb6s"},
                    {"id": 3639611, "name": "Backlog"},
                ],
            },
            {"id": 2, "name": "Home", "lists": []},
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_list_lists", {})

    assert result.data == [
        {
            "id": "Hb6sAdzINt",
            "name": "Sprint",
            "short_id": "hb6s",
            "workspace_id": 1,
            "workspace_name": "Work",
        },
        {
            "id": 3639611,
            "name": "Backlog",
            "short_id": None,
            "workspace_id": 1,
            "workspace_name": "Work",
        },
    ]


async def test_get_list_returns_the_requested_list(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_list", {"list_id": LIST_ID})

    assert result.data["id"] == LIST_ID
    assert result.data["name"] == "Sprint"
    assert result.data["short_id"] == "sprint-1"


async def test_get_list_resolves_a_unique_name(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_list", {"list_id": "Sprint"})

    assert result.data["id"] == LIST_ID


async def test_duplicate_list_names_are_rejected(server: FastMCP, zenkit: StubZenkit) -> None:
    zenkit.reply(
        "GET",
        "/users/me/workspacesWithLists",
        [
            {
                "id": 1,
                "name": "Work",
                "lists": [
                    {"id": 1, "name": "Sprint", "shortId": "one"},
                    {"id": 2, "name": "Sprint", "shortId": "two"},
                ],
            }
        ],
    )

    async with Client(server) as client:
        with pytest.raises(ToolError) as excinfo:
            await client.call_tool("zenkit_get_list", {"list_id": "Sprint"})

    message = str(excinfo.value)
    assert "shortId=one" in message and "shortId=two" in message


async def test_get_list_unknown_list_raises_tool_error(server: FastMCP, zenkit: StubZenkit) -> None:
    async with Client(server) as client:
        with pytest.raises(ToolError, match="404"):
            await client.call_tool("zenkit_get_list", {"list_id": "missing"})


async def test_describe_list_reports_columns_categories_and_stage(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_describe_list", {"list_id": LIST_ID})

    columns = {column["name"]: column for column in result.data["columns"]}
    assert columns["Title"]["field_key"] == TITLE_FIELD_KEY
    assert columns["Tags"]["categories"][0] == {
        "id": 10,
        "name": "Security & Compliance",
        "archived": False,
    }
    assert result.data["stage"]["stages"] == [
        {"id": 1, "name": "Todo"},
        {"id": 2, "name": "Doing"},
        {"id": 3, "name": "Done"},
    ]
    assert set(result.data["example_fields"]) >= {TITLE_FIELD_KEY, DUE_FIELD_KEY}


async def test_list_columns_carry_identifier_name_and_type(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit, elements=[TITLE_ELEMENT])

    async with Client(server) as client:
        result = await client.call_tool("zenkit_list_columns", {"list_id": LIST_ID})

    column = result.data[0]
    assert column["id"] == 41102987
    assert column["name"] == "Title"
    assert column["data_type"] == "text"
    assert column["categories"] == []


DERIVED_COLUMN_CASES = (
    ("Text", {"text": "x", "searchText": "x", "textType": "plain"}, "text"),
    ("Notes", {"text": "x", "searchText": "x", "textType": "html"}, "text"),
    ("Due", {"date": 1700000000, "endDate": None, "hasTime": False, "duration": 0}, "date"),
    ("Stage", {"categories": [], "categories_sort": []}, "categories"),
    ("Assignee", {"persons": [], "persons_sort": []}, "persons"),
    ("Attachment", {"files": [], "filesData": {}}, "files"),
    ("Points", {"number": 4, "numberText": "4"}, "number"),
    (
        "Parent",
        {"connected": [], "references": [], "parents": [], "path": "", "sortOrder": 1},
        "references",
    ),
)


def _element(index: int, name: str, business_data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": 5000 + index,
        "uuid": f"{index:08x}-0000-4000-8000-000000000000",
        "name": name,
        "dataType": None,
        "resourceRole": None,
        "businessData": business_data,
    }


async def test_list_columns_derives_data_type_from_business_data(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    elements = [
        _element(index, name, business_data)
        for index, (name, business_data, _) in enumerate(DERIVED_COLUMN_CASES)
    ]
    elements.append(_element(len(elements), "Created", {}))
    stub_schema(zenkit, elements=elements)

    async with Client(server) as client:
        result = await client.call_tool("zenkit_list_columns", {"list_id": LIST_ID})

    assert [column["data_type"] for column in result.data] == [
        expected for _, _, expected in DERIVED_COLUMN_CASES
    ] + [None]
    assert result.data[0]["id"] == 5000
    assert result.data[0]["uuid"] == "00000000-0000-4000-8000-000000000000"
    assert result.data[0]["name"] == "Text"


async def test_column_data_type_matches_entry_field_key_suffix(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    elements = [
        _element(index, name, business_data)
        for index, (name, business_data, _) in enumerate(DERIVED_COLUMN_CASES)
    ]
    stub_schema(zenkit, elements=elements)
    entry_fields = {
        f"{element['uuid']}_{expected}": None
        for element, (_, _, expected) in zip(elements, DERIVED_COLUMN_CASES, strict=True)
    }
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, "uuid": "entry-1", **entry_fields}],
    )

    async with Client(server) as client:
        columns = (await client.call_tool("zenkit_list_columns", {"list_id": LIST_ID})).data
        entries = (await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})).data

    types_by_uuid = {column["uuid"]: column["data_type"] for column in columns}
    field_keys = entries["items"][0]["fields"]
    assert field_keys
    for field_key in field_keys:
        element_uuid, _, suffix = field_key.rpartition("_")
        assert types_by_uuid[element_uuid] == suffix


async def test_get_entries_returns_a_page_envelope(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, "uuid": "entry-1", TITLE_FIELD_KEY: "First"}],
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    assert result.data["items"][0]["entry_id"] == 1
    assert result.data["items"][0]["list_id"] == LIST_ID
    assert result.data["items"][0]["fields"] == {TITLE_FIELD_KEY: "First"}
    assert result.data["page"]["returned"] == 1
    assert result.data["page"]["next_cursor"] is None
    assert result.data["page"]["total"] == 1


async def test_get_entries_for_empty_list_returns_empty_collection(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply("POST", f"/lists/{LIST_ID}/entries/filter", [])

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    assert result.data["items"] == []
    assert result.data["page"]["total"] == 0


async def test_get_entries_validates_and_applies_filters(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {"id": 1, "uuid": "entry-1", TITLE_FIELD_KEY: "API docs"},
            {"id": 2, "uuid": "entry-2", TITLE_FIELD_KEY: "Other"},
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "filter": {"Title": {"contains": "api"}}},
        )

    assert [item["entry_id"] for item in result.data["items"]] == [1]
    body = zenkit.bodies("POST", f"/lists/{LIST_ID}/entries/filter")[0]
    assert body["filter"] == {
        "AND": {"TERMS": [{"elementId": 41102987, "modus": "contains", "text": "api"}]}
    }
    assert result.data["page"]["filter_mode"] == "server"


async def test_get_entries_rejects_an_unknown_filter_column(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Tiitle") as excinfo:
            await client.call_tool(
                "zenkit_get_entries",
                {"list_id": LIST_ID, "filter": {"Tiitle": {"contains": "x"}}},
            )

    assert "Title" in str(excinfo.value)
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 0


async def test_due_on_and_has_time_filters(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    day = int(datetime(2026, 12, 9, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {
                "id": 1,
                "uuid": "entry-1",
                DUE_FIELD_KEY: day,
                f"{DUE_ELEMENT_UUID}_hasTime": False,
            },
            {
                "id": 2,
                "uuid": "entry-2",
                DUE_FIELD_KEY: day + 3600,
                f"{DUE_ELEMENT_UUID}_hasTime": True,
            },
            {
                "id": 3,
                "uuid": "entry-3",
                DUE_FIELD_KEY: day + 86400,
                f"{DUE_ELEMENT_UUID}_hasTime": False,
            },
        ],
    )

    async with Client(server) as client:
        on_today = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "due_on": "2026-12-09", "timezone": "UTC"},
        )
        timed = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "due_on": "2026-12-09", "has_time": True, "timezone": "UTC"},
        )

    assert [item["entry_id"] for item in on_today.data["items"]] == [1, 2]
    assert [item["entry_id"] for item in timed.data["items"]] == [2]


async def test_get_entries_reports_dates_in_local_and_utc(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    epoch = int(datetime(2026, 12, 9, 13, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {
                "id": 1,
                "uuid": "entry-1",
                DUE_FIELD_KEY: epoch,
                f"{DUE_ELEMENT_UUID}_hasTime": True,
                f"{DUE_ELEMENT_UUID}_endDate": epoch + 3600,
                f"{DUE_ELEMENT_UUID}_duration": 3600,
            }
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_get_entries", {"list_id": LIST_ID, "timezone": "GMT-6"}
        )

    dates = result.data["items"][0]["dates"][DUE_FIELD_KEY]
    assert dates["raw"] == epoch
    assert dates["local"]["start"] == "2026-12-09T07:00:00-06:00"
    assert dates["utc"]["start"] == "2026-12-09T13:00:00+00:00"
    assert dates["has_time"] is True


async def test_pagination_cursor_resumes_without_duplicates(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    def page_handler(request: httpx.Request) -> httpx.Response:
        skip = json.loads(request.content)["skip"]
        payload = [
            {"id": skip + 1, "uuid": f"entry-{skip + 1}", TITLE_FIELD_KEY: "First"},
            {"id": skip + 2, "uuid": f"entry-{skip + 2}", TITLE_FIELD_KEY: "Second"},
        ]
        return httpx.Response(200, json=payload)

    zenkit.reply_dynamic("POST", f"/lists/{LIST_ID}/entries/filter", page_handler)

    async with Client(server) as client:
        first = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID, "limit": 2})
        cursor = first.data["page"]["next_cursor"]
        second = await client.call_tool(
            "zenkit_get_entries", {"list_id": LIST_ID, "limit": 2, "cursor": cursor}
        )

    assert first.data["page"]["next_cursor"] is not None
    assert first.data["page"]["total"] is None
    assert [item["entry_id"] for item in first.data["items"]] == [1, 2]
    assert [item["entry_id"] for item in second.data["items"]] == [3, 4]


async def test_cursor_from_a_different_query_is_rejected(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "One"}, {"id": 2, TITLE_FIELD_KEY: "Two"}],
    )

    async with Client(server) as client:
        first = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID, "limit": 2})
        with pytest.raises(ToolError, match="different query"):
            await client.call_tool(
                "zenkit_get_entries",
                {
                    "list_id": LIST_ID,
                    "limit": 1,
                    "cursor": first.data["page"]["next_cursor"],
                },
            )


async def test_get_entry_returns_single_entry_with_namespace(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "GET",
        f"/lists/{LIST_ID}/entries/161",
        {"id": 161, "uuid": "entry-uuid", TITLE_FIELD_KEY: "Task"},
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_entry", {"list_id": LIST_ID, "entry_id": 161})

    assert result.data["id"] == 161
    assert result.data["list_id"] == LIST_ID
    assert result.data["entry_id"] == 161
    assert result.data["fields"] == {TITLE_FIELD_KEY: "Task"}


async def test_create_entry_accepts_column_names_and_categories(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    due = int(datetime(2026, 12, 9, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {
            "id": 999,
            "uuid": "new-entry-uuid",
            TITLE_FIELD_KEY: "Testing API",
            DUE_FIELD_KEY: due,
            STAGE_FIELD_KEY: [2],
            TAGS_FIELD_KEY: [10],
        },
        status=201,
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_entry",
            {
                "list_id": LIST_ID,
                "fields": {
                    "Title": "Testing API",
                    "Due": "2026-12-09",
                    "Tags": ["Security & Compliance"],
                },
                "stage": "Doing",
                "timezone": "UTC",
            },
        )

    body = zenkit.bodies("POST", f"/lists/{LIST_ID}/entries")[0]
    assert body[TITLE_FIELD_KEY] == "Testing API"
    assert body[DUE_FIELD_KEY] == due
    assert body[STAGE_FIELD_KEY] == [2]
    assert body[TAGS_FIELD_KEY] == [10]
    assert result.data["id"] == 999
    assert result.data["status"] == "created"
    assert result.data["resolved"]["fields"]["Title"]["field_key"] == TITLE_FIELD_KEY
    assert result.data["resolved"]["stage"]["resolved"] == [2]


async def test_create_entry_rejects_an_unknown_field_before_posting(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Tiitle") as excinfo:
            await client.call_tool(
                "zenkit_create_entry",
                {"list_id": LIST_ID, "fields": {"Tiitle": "Oops"}},
            )

    assert "Title" in str(excinfo.value)
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_create_entry_rejects_an_unknown_category(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Backend") as excinfo:
            await client.call_tool(
                "zenkit_create_entry",
                {"list_id": LIST_ID, "fields": {"Tags": ["Missing"]}},
            )

    assert "Security & Compliance" in str(excinfo.value)
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_create_task_resolves_everything_in_one_call(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    start = int(datetime(2026, 12, 9, 7, tzinfo=UTC).timestamp()) + 6 * 3600
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 501, "uuid": "task-uuid", TITLE_FIELD_KEY: "Security review"},
        status=201,
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Security review",
                "list": "Sprint",
                "due_date": "2026-12-09",
                "timezone": "GMT-6",
                "tags": ["Security & Compliance"],
                "start": "07:00",
                "end": "08:00",
                "stage": "Todo",
            },
        )

    body = zenkit.bodies("POST", f"/lists/{LIST_ID}/entries")[0]
    assert body[TITLE_FIELD_KEY] == "Security review"
    assert body[DUE_FIELD_KEY] == start
    assert body[f"{DUE_ELEMENT_UUID}_endDate"] == start + 3600
    assert body[f"{DUE_ELEMENT_UUID}_hasTime"] is True
    assert body[f"{DUE_ELEMENT_UUID}_duration"] == 3600
    assert body[TAGS_FIELD_KEY] == [10]
    assert body[STAGE_FIELD_KEY] == [1]
    assert result.data["id"] == 501


async def test_create_task_defaults_to_today(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 502, "uuid": "task-uuid", TITLE_FIELD_KEY: "Today"},
        status=201,
    )

    async with Client(server) as client:
        await client.call_tool(
            "zenkit_create_task",
            {"title": "Today", "list": LIST_ID, "timezone": "UTC"},
        )

    body = zenkit.bodies("POST", f"/lists/{LIST_ID}/entries")[0]
    assert DUE_FIELD_KEY in body
    assert body[f"{DUE_ELEMENT_UUID}_hasTime"] is False


async def test_create_task_rejects_an_unknown_tag(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Backend") as excinfo:
            await client.call_tool(
                "zenkit_create_task",
                {"title": "Task", "list": LIST_ID, "tags": ["Missing"]},
            )

    assert "Security & Compliance" in str(excinfo.value)
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_update_entry_accepts_names_and_reports_resolution(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "PUT",
        f"/lists/{LIST_ID}/entries/42",
        {"id": 42, "uuid": "entry-uuid", TITLE_FIELD_KEY: "Renamed"},
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_update_entry",
            {"list_id": LIST_ID, "entry_id": 42, "fields": {"Title": "Renamed"}},
        )

    assert zenkit.bodies("PUT", f"/lists/{LIST_ID}/entries/42") == [{TITLE_FIELD_KEY: "Renamed"}]
    assert result.data["id"] == 42
    assert result.data["entry_id"] == 42
    assert result.data["status"] == "updated"
    assert result.data["resolved"]["fields"]["Title"]["resolved"] == "Renamed"


async def test_update_entry_rejects_an_empty_field_mapping(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    async with Client(server) as client:
        with pytest.raises(ToolError, match="at least one"):
            await client.call_tool(
                "zenkit_update_entry", {"list_id": LIST_ID, "entry_id": 42, "fields": {}}
            )

    assert zenkit.requests == []


async def test_update_entry_requires_a_configured_api_key(
    server: FastMCP, zenkit: StubZenkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)

    async with Client(server) as client:
        with pytest.raises(ToolError, match=API_KEY_ENV_VAR):
            await client.call_tool(
                "zenkit_update_entry",
                {"list_id": LIST_ID, "entry_id": 42, "fields": {TITLE_FIELD_KEY: "x"}},
            )

    assert zenkit.requests == []


async def test_dry_run_previews_without_writing(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Preview",
                "list": LIST_ID,
                "due_date": "2026-12-09",
                "timezone": "UTC",
                "tags": ["Backend"],
                "dry_run": True,
            },
        )

    assert result.data["dry_run"] is True
    assert result.data["status"] == "preview"
    assert result.data["fields"][TAGS_FIELD_KEY] == [11]
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_dry_run_still_validates(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Tiitle"):
            await client.call_tool(
                "zenkit_create_entry",
                {"list_id": LIST_ID, "fields": {"Tiitle": "x"}, "dry_run": True},
            )


async def test_dedupe_skips_an_existing_match(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 77, "uuid": "existing", TITLE_FIELD_KEY: "Duplicate"}],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_entry",
            {
                "list_id": LIST_ID,
                "fields": {"Title": "Duplicate"},
                "dedupe_on": ["Title"],
            },
        )

    assert result.data["status"] == "skipped"
    assert result.data["entry_id"] == 77
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_idempotency_key_returns_the_original_result(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 900, "uuid": "created", TITLE_FIELD_KEY: "Once"},
        status=201,
    )

    async with Client(server) as client:
        first = await client.call_tool(
            "zenkit_create_entry",
            {"list_id": LIST_ID, "fields": {"Title": "Once"}, "idempotency_key": "key-1"},
        )
        second = await client.call_tool(
            "zenkit_create_entry",
            {"list_id": LIST_ID, "fields": {"Title": "Once"}, "idempotency_key": "key-1"},
        )

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 1
    assert first.data["id"] == second.data["id"] == 900
    assert second.data["idempotent_replay"] is True


async def test_concurrent_idempotent_creates_run_once(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 901, "uuid": "created", TITLE_FIELD_KEY: "Once"},
        status=201,
    )

    async with Client(server) as client:
        first, second = await asyncio.gather(
            client.call_tool(
                "zenkit_create_entry",
                {"list_id": LIST_ID, "fields": {"Title": "Once"}, "idempotency_key": "key-2"},
            ),
            client.call_tool(
                "zenkit_create_entry",
                {"list_id": LIST_ID, "fields": {"Title": "Once"}, "idempotency_key": "key-2"},
            ),
        )

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 1
    assert first.data["id"] == second.data["id"] == 901


async def test_batch_create_reports_partial_failure_per_item(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    counter = {"value": 0}

    def create_handler(request: httpx.Request) -> httpx.Response:
        counter["value"] += 1
        return httpx.Response(
            201,
            json={
                "id": 100 + counter["value"],
                "uuid": f"entry-{counter['value']}",
                TITLE_FIELD_KEY: "Created",
            },
        )

    zenkit.reply_dynamic("POST", f"/lists/{LIST_ID}/entries", create_handler)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_create_entries",
            {
                "list_id": LIST_ID,
                "items": [
                    {"Title": "First"},
                    {"Tiitle": "Broken"},
                    {"Title": "Third"},
                ],
            },
        )

    statuses = [item["status"] for item in result.data["items"]]
    assert statuses == ["created", "failed", "created"]
    assert result.data["items"][1]["index"] == 1
    assert "Tiitle" in result.data["items"][1]["error"]
    assert counter["value"] == 2


async def test_batch_create_stops_after_failure(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 1, "uuid": "entry", TITLE_FIELD_KEY: "Created"},
        status=201,
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_create_entries",
            {
                "list_id": LIST_ID,
                "items": [{"Tiitle": "Broken"}, {"Title": "Skipped"}],
                "stop_on_error": True,
            },
        )

    assert [item["status"] for item in result.data["items"]] == ["failed", "not_attempted"]
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_batch_create_dry_run_writes_nothing(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_create_entries",
            {"list_id": LIST_ID, "items": [{"Title": "A"}, {"Title": "B"}], "dry_run": True},
        )

    assert [item["status"] for item in result.data["items"]] == ["preview", "preview"]
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 0


async def test_batch_update_reports_missing_entry_id(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "PUT",
        f"/lists/{LIST_ID}/entries/1",
        {"id": 1, "uuid": "entry", TITLE_FIELD_KEY: "Updated"},
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_update_entries",
            {
                "list_id": LIST_ID,
                "updates": [
                    {"entry_id": 1, "fields": {"Title": "Updated"}},
                    {"fields": {"Title": "No id"}},
                ],
            },
        )

    assert [item["status"] for item in result.data["items"]] == ["updated", "failed"]
    assert "entry_id" in result.data["items"][1]["error"]


async def test_search_matches_substring_exact_and_multiple_lists(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {"id": 1, "uuid": "a", TITLE_FIELD_KEY: "Fix API"},
            {"id": 2, "uuid": "b", TITLE_FIELD_KEY: "api docs"},
            {"id": 3, "uuid": "c", TITLE_FIELD_KEY: "Other"},
        ],
    )

    async with Client(server) as client:
        substring = await client.call_tool(
            "zenkit_search_entries", {"query": "api", "list_id": LIST_ID}
        )
        exact = await client.call_tool(
            "zenkit_search_entries",
            {"query": "API DOCS", "list_id": LIST_ID, "mode": "exact"},
        )

    assert {item["entry_id"] for item in substring.data["items"]} == {1, 2}
    assert [item["entry_id"] for item in exact.data["items"]] == [2]
    assert substring.data["items"][0]["list_name"] == "Sprint"


async def test_search_rejects_an_empty_query(server: FastMCP, zenkit: StubZenkit) -> None:
    async with Client(server) as client:
        with pytest.raises(ToolError, match="query"):
            await client.call_tool("zenkit_search_entries", {"query": "   "})


async def test_find_duplicates_groups_only_collisions(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {"id": 1, "uuid": "a", TITLE_FIELD_KEY: "Task A"},
            {"id": 2, "uuid": "b", TITLE_FIELD_KEY: " task   a "},
            {"id": 3, "uuid": "c", TITLE_FIELD_KEY: "Task B"},
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_find_duplicates", {"list_id": LIST_ID})

    assert len(result.data["groups"]) == 1
    assert {entry["entry_id"] for entry in result.data["groups"][0]["entries"]} == {1, 2}


async def test_workload_by_day_sums_durations(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    day = int(datetime(2026, 12, 9, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {
                "id": 1,
                "uuid": "a",
                DUE_FIELD_KEY: day,
                f"{DUE_ELEMENT_UUID}_hasTime": True,
                f"{DUE_ELEMENT_UUID}_endDate": day + 3600,
                f"{DUE_ELEMENT_UUID}_duration": 3600,
            },
            {
                "id": 2,
                "uuid": "b",
                DUE_FIELD_KEY: day + 3600,
                f"{DUE_ELEMENT_UUID}_hasTime": True,
                f"{DUE_ELEMENT_UUID}_endDate": day + 9000,
                f"{DUE_ELEMENT_UUID}_duration": 5400,
            },
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {"list_id": LIST_ID, "due_on": "2026-12-09", "timezone": "UTC"},
        )

    assert result.data["days"][0]["date"] == "2026-12-09"
    assert result.data["days"][0]["seconds"] == 9000
    assert result.data["days"][0]["entry_count"] == 2
    assert result.data["date_column"] == "Due"


async def test_tool_results_and_logs_never_expose_the_api_key(
    server: FastMCP, zenkit: StubZenkit, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    zenkit.reply("GET", "/users/me", {"id": 7, "displayname": "Ada Lovelace"})

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_current_user", {})

    assert TEST_API_KEY not in repr(result)
    assert TEST_API_KEY not in str(result)
    assert TEST_API_KEY not in caplog.text


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("zenkit_get_current_user", {}),
        ("zenkit_list_lists", {}),
        ("zenkit_get_list", {"list_id": 1}),
        ("zenkit_describe_list", {"list_id": 1}),
        ("zenkit_list_columns", {"list_id": 1}),
        ("zenkit_get_entries", {"list_id": 1}),
        ("zenkit_get_entry", {"list_id": 1, "entry_id": 2}),
        ("zenkit_search_entries", {"query": "x", "list_id": 1}),
        ("zenkit_find_duplicates", {"list_id": 1}),
        ("zenkit_sum_workload_by_day", {"list_id": 1}),
        ("zenkit_create_task", {"title": "x", "list": 1}),
        ("zenkit_create_entry", {"list_id": 1, "fields": {}}),
        ("zenkit_update_entry", {"list_id": 1, "entry_id": 2, "fields": {"Title": "x"}}),
        ("zenkit_batch_create_entries", {"list_id": 1, "items": []}),
        ("zenkit_batch_update_entries", {"list_id": 1, "updates": []}),
    ],
)
async def test_api_tools_require_a_configured_api_key(
    server: FastMCP, tool_name: str, arguments: dict[str, Any]
) -> None:
    async with Client(server) as client:
        with pytest.raises(ToolError, match=API_KEY_ENV_VAR):
            await client.call_tool(tool_name, arguments)


async def test_api_tools_are_discoverable(server: FastMCP) -> None:
    async with Client(server) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}

    for name in NEW_TOOL_NAMES:
        assert name in tools, f"{name} is not registered"
        assert tools[name].description
        assert tools[name].input_schema["type"] == "object"

    assert tools["zenkit_get_current_user"].input_schema.get("properties", {}) == {}
    assert set(tools["zenkit_get_list"].input_schema["properties"]) == {"list_id", "refresh"}
    assert set(tools["zenkit_get_entries"].input_schema["properties"]) >= {
        "list_id",
        "filter",
        "limit",
        "skip",
        "cursor",
        "timezone",
        "due_from",
        "due_to",
        "due_on",
        "has_time",
    }
    assert set(tools["zenkit_create_entry"].input_schema["properties"]) >= {
        "list_id",
        "fields",
        "timezone",
        "stage",
        "dry_run",
        "dedupe_on",
        "idempotency_key",
    }
    assert tools["zenkit_get_entry"].input_schema["required"] == ["list_id", "entry_id"]
    assert tools["zenkit_update_entry"].input_schema["required"] == [
        "list_id",
        "entry_id",
        "fields",
    ]


async def test_search_scans_multiple_lists(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit, list_id=1, name="Sprint", short_id="one")
    stub_schema(zenkit, list_id=2, name="Backlog", short_id="two")
    zenkit.reply(
        "POST",
        "/lists/1/entries/filter",
        [{"id": 1, "uuid": "a", TITLE_FIELD_KEY: "Shared title"}],
    )
    zenkit.reply(
        "POST",
        "/lists/2/entries/filter",
        [{"id": 2, "uuid": "b", TITLE_FIELD_KEY: "Shared title"}],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_search_entries", {"query": "shared", "lists": [1, 2]}
        )

    assert {(item["list_id"], item["entry_id"]) for item in result.data["items"]} == {
        (1, 1),
        (2, 2),
    }
    assert result.data["lists_scanned"] == 2


async def test_resolution_errors_name_input_and_alternatives(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    cases = (
        ({"list_id": "Missing"}, "list"),
        ({"list_id": LIST_ID, "fields": {"Tiitle": "x"}}, 'fields["Tiitle"]'),
        ({"list_id": LIST_ID, "fields": {"Tags": ["Nope"]}}, "Tags"),
        ({"list_id": LIST_ID, "fields": {"Title": "x"}, "stage": "Blocked"}, "stage"),
        ({"list_id": LIST_ID, "fields": {"Due": "never"}}, 'fields["Due"]'),
        ({"list_id": LIST_ID, "filter": {"Due": {"during": "today"}}}, "filter"),
    )

    async with Client(server) as client:
        for arguments, fragment in cases:
            with pytest.raises(ToolError) as excinfo:
                await client.call_tool("zenkit_create_entry", arguments)

            message = str(excinfo.value)
            assert fragment in message
            assert "Traceback" not in message
            assert TEST_API_KEY not in message


async def test_end_to_end_offline_scenario(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    due = int(datetime(2026, 12, 9, 7, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 700, "uuid": "created", TITLE_FIELD_KEY: "Security review"},
        status=201,
    )
    entry = {
        "listId": LIST_ID,
        DUE_FIELD_KEY: due,
        f"{DUE_ELEMENT_UUID}_hasTime": True,
        f"{DUE_ELEMENT_UUID}_endDate": due + 3600,
        f"{DUE_ELEMENT_UUID}_duration": 3600,
    }
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {"id": 700, "uuid": "created", TITLE_FIELD_KEY: "Security review", **entry},
            {"id": 701, "uuid": "other", TITLE_FIELD_KEY: "security review", **entry},
        ],
    )

    async with Client(server) as client:
        described = await client.call_tool("zenkit_describe_list", {"list_id": LIST_ID})
        preview = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Security review",
                "list": "Sprint",
                "due_date": "2026-12-09",
                "start": "07:00",
                "end": "08:00",
                "timezone": "UTC",
                "tags": ["Security & Compliance"],
                "stage": "Todo",
                "dry_run": True,
            },
        )
        created = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Security review",
                "list": "Sprint",
                "due_date": "2026-12-09",
                "start": "07:00",
                "end": "08:00",
                "timezone": "UTC",
                "tags": ["Security & Compliance"],
                "stage": "Todo",
            },
        )
        entries = await client.call_tool(
            "zenkit_get_entries",
            {
                "list_id": LIST_ID,
                "due_on": "2026-12-09",
                "timezone": "UTC",
            },
        )
        workload = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {"list_id": LIST_ID, "due_on": "2026-12-09", "timezone": "UTC"},
        )
        duplicates = await client.call_tool("zenkit_find_duplicates", {"list_id": LIST_ID})

    assert described.data["stage"]["stages"][0]["name"] == "Todo"
    assert preview.data["dry_run"] is True
    assert created.data["id"] == 700
    assert len(entries.data["items"]) == 2
    assert entries.data["items"][0]["dates"][DUE_FIELD_KEY]["utc"]["start"] == (
        "2026-12-09T07:00:00+00:00"
    )
    assert workload.data["days"][0]["seconds"] == 7200
    assert len(duplicates.data["groups"]) == 1


async def test_due_filters_require_a_date_column(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit, elements=[TITLE_ELEMENT])

    async with Client(server) as client:
        with pytest.raises(ToolError, match="date column") as excinfo:
            await client.call_tool(
                "zenkit_get_entries", {"list_id": LIST_ID, "due_on": "2026-12-09"}
            )

    assert "Title" in str(excinfo.value)


async def test_search_reports_a_truncated_scan(
    server: FastMCP, zenkit: StubZenkit, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zenkit_api

    monkeypatch.setattr(zenkit_api, "MAX_SCAN_PAGES", 1)
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": index, "uuid": f"entry-{index}", TITLE_FIELD_KEY: "Match"} for index in range(100)],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_search_entries", {"query": "match", "list_id": LIST_ID, "limit": 2}
        )

    assert result.data["page"]["truncated"] is True
    assert result.data["page"]["pages_fetched"] == 1
    assert result.data["page"]["total"] is None


async def test_dedupe_creates_when_a_supplied_column_differs(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {
                "id": 77,
                "uuid": "existing",
                TITLE_FIELD_KEY: "Duplicate",
                TAGS_FIELD_KEY: [10],
            }
        ],
    )
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 78, "uuid": "created", TITLE_FIELD_KEY: "Duplicate"},
        status=201,
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_entry",
            {
                "list_id": LIST_ID,
                "fields": {"Title": "Duplicate", "Tags": ["Backend"]},
                "dedupe_on": ["Title", "Tags"],
            },
        )

    assert result.data["status"] == "created"
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries") == 1


async def test_batch_update_stop_on_error_skips_the_rest(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_update_entries",
            {
                "list_id": LIST_ID,
                "updates": [
                    {"fields": {"Title": "No id"}},
                    {"entry_id": 2, "fields": {"Title": "Skipped"}},
                ],
                "stop_on_error": True,
            },
        )

    assert [item["status"] for item in result.data["items"]] == ["failed", "not_attempted"]
    assert zenkit.count("PUT", f"/lists/{LIST_ID}/entries/2") == 0


WORK_TAGS_UUID = "cec11385-820c-49ad-bf11-811743af22a7"
WORK_STAGE_UUID = "a5f75337-7ab3-4982-b96e-e3c5e23a7090"
WORK_PROJECT_UUID = "0e097c24-a56b-4cee-b15a-3fbbf336f50a"
WORK_PRIORITY_UUID = "4b32f4d7-c210-4cc9-ba10-83459fda25b4"
WORK_WORKLOAD_UUID = "7255938a-0658-4f88-9af2-54f42402d425"
LIFE_WORKLOAD_UUID = "b5fae5ba-d864-442a-9886-fe163a81292e"


def recorded_category(
    identifier: int, name: str, sort_order: int, *, archived: bool = False
) -> dict[str, Any]:
    return {
        "id": identifier,
        "name": name,
        "sortOrder": sort_order,
        "deprecated_at": "2026-01-01T00:00:00Z" if archived else None,
        "isArchived": archived,
    }


def recorded_element(
    uuid: str,
    name: str,
    *,
    element_id: int,
    role: str | None,
    data_type: str,
    categories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    element = make_element(uuid, name, data_type, element_id=element_id, role=role)
    if categories is not None:
        element["elementData"] = {"predefinedCategories": categories}
        element["businessData"] = {
            "categories": [item["id"] for item in categories if not item["isArchived"]],
            "categories_sort": [],
        }
    return element


def work_category_elements() -> list[dict[str, Any]]:
    tags = [recorded_category(16195050, "Security & Compliance", 0)]
    tags += [recorded_category(16195110 + index, f"Tag {index}", index + 1) for index in range(13)]
    tags.append(recorded_category(16195099, "Archived Tag", 20, archived=True))
    return [
        TITLE_ELEMENT,
        DUE_ELEMENT,
        recorded_element(
            WORK_STAGE_UUID,
            "Stage",
            element_id=44805843,
            role="stage",
            data_type="categories",
            categories=[
                recorded_category(16195024, "To-Do", 0),
                recorded_category(16195025, "Done", 1),
            ],
        ),
        recorded_element(
            WORK_TAGS_UUID,
            "Tags",
            element_id=44805857,
            role="tags",
            data_type="categories",
            categories=tags,
        ),
        recorded_element(
            WORK_PROJECT_UUID,
            "Project",
            element_id=44805954,
            role=None,
            data_type="categories",
            categories=[recorded_category(16195101 + i, f"Project {i}", i) for i in range(7)],
        ),
        recorded_element(
            WORK_PRIORITY_UUID,
            "Priority",
            element_id=44806048,
            role=None,
            data_type="categories",
            categories=[
                recorded_category(16195098, "P1", 0),
                recorded_category(16195099, "P2", 1),
                recorded_category(16195100, "P3", 2),
                recorded_category(16195101, "P4", 3),
            ],
        ),
        recorded_element(
            WORK_WORKLOAD_UUID,
            "Workload",
            element_id=44837236,
            role="workload",
            data_type="number",
        ),
    ]


async def test_describe_list_reports_recorded_work_category_counts(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit, list_id=3931055, elements=work_category_elements(), name="Work")
    zenkit.reply("GET", "/lists/3931055", {"id": 3931055, "name": "Work", "shortId": "sRZ2MfnK146"})

    async with Client(server) as client:
        result = await client.call_tool("zenkit_describe_list", {"list_id": 3931055})

    columns = {column["name"]: column for column in result.data["columns"]}
    assert len(columns["Tags"]["categories"]) == 14
    assert len(columns["Project"]["categories"]) == 7
    assert len(columns["Priority"]["categories"]) == 4
    assert len(columns["Stage"]["categories"]) == 2
    assert result.data["stage"]["stages"] == [
        {"id": 16195024, "name": "To-Do"},
        {"id": 16195025, "name": "Done"},
    ]
    assert all(category["name"] != "Archived Tag" for category in columns["Tags"]["categories"])


async def test_create_task_previews_recorded_tag_and_stage(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit, list_id=3931055, elements=work_category_elements(), name="Work")

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Review",
                "list": 3931055,
                "due_date": "2026-12-09",
                "timezone": "UTC",
                "tags": ["Security & Compliance"],
                "stage": "Done",
                "dry_run": True,
            },
        )

    tags_key = f"{WORK_TAGS_UUID}_categories"
    stage_key = f"{WORK_STAGE_UUID}_categories"
    assert result.data["fields"][tags_key] == [16195050]
    assert result.data["fields"][stage_key] == [16195025]
    assert zenkit.count("POST", "/lists/3931055/entries") == 0


async def test_batch_update_previews_recorded_priority(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit, list_id=3931055, elements=work_category_elements(), name="Work")

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_batch_update_entries",
            {
                "list_id": 3931055,
                "updates": [{"entry_id": 1, "fields": {"Priority": "P2"}}],
                "dry_run": True,
            },
        )

    priority_key = f"{WORK_PRIORITY_UUID}_categories"
    assert result.data["items"][0]["fields"][priority_key] == [16195099]
    assert zenkit.count("PUT", "/lists/3931055/entries/1") == 0


async def test_unknown_recorded_category_lists_live_options(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit, list_id=3931055, elements=work_category_elements(), name="Work")

    async with Client(server) as client:
        with pytest.raises(ToolError, match="Security & Compliance") as excinfo:
            await client.call_tool(
                "zenkit_create_task",
                {"title": "Review", "list": 3931055, "tags": ["Missing"]},
            )

    assert "Archived Tag" not in str(excinfo.value)


def workload_element(uuid: str, *, element_id: int = 500) -> dict[str, Any]:
    return make_element(uuid, "Workload", "number", element_id=element_id, role="workload")


def workload_entry(
    entry_id: int,
    *,
    title: str,
    due: str,
    workload: float | None,
    end: str | None = None,
    has_time: bool = False,
    updated_at: str = "2026-12-09T12:00:00.000Z",
) -> dict[str, Any]:
    due_element = f"{DUE_ELEMENT_UUID}"
    return {
        "id": entry_id,
        TITLE_FIELD_KEY: title,
        DUE_FIELD_KEY: due,
        f"{due_element}_endDate": end,
        f"{due_element}_hasTime": has_time,
        f"{LIFE_WORKLOAD_UUID}_number": workload,
        "updated_at": updated_at,
    }


async def test_workload_uses_the_workload_column_and_start_day(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    elements = [TITLE_ELEMENT, DUE_ELEMENT, workload_element(LIFE_WORKLOAD_UUID)]
    stub_schema(zenkit, list_id=3639611, elements=elements, name="Life")
    entries = [
        workload_entry(32, title="Training", due="2026-12-01", end="2026-12-31", workload=22),
        workload_entry(1133, title="Feedback", due="2026-12-01", workload=1),
        workload_entry(1127, title="Marchamo", due="2026-12-04", workload=0.5),
        workload_entry(1089, title="Define month", due="2026-12-06", workload=1),
        workload_entry(1132, title="Clean sandbox", due="2026-12-06", workload=1),
        workload_entry(
            1128,
            title="Backup",
            due="2026-11-30T14:00:00.000Z",
            end="2026-11-30T14:30:00.000Z",
            workload=None,
            has_time=True,
        ),
        workload_entry(875, title="Book", due="2026-12-02", workload=None),
        workload_entry(1130, title="Recycle", due="2026-12-01", workload=None),
        workload_entry(1119, title="Azure", due="2026-12-02", workload=0),
    ]
    zenkit.reply("POST", "/lists/3639611/entries/filter", entries)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {
                "list_id": 3639611,
                "due_from": "2026-11-30",
                "due_to": "2026-12-06",
                "timezone": "America/Costa_Rica",
            },
        )

    hours = {day["date"]: day["workload_hours"] for day in result.data["days"]}
    assert hours == {
        "2026-11-30": 0.0,
        "2026-12-01": 23.0,
        "2026-12-02": 0.0,
        "2026-12-04": 0.5,
        "2026-12-06": 2.0,
    }
    assert result.data["total_hours"] == 25.5
    assert result.data["entries_without_workload"] == 3
    assert result.data["zero_workload_entries"] == 1
    assert result.data["workload_column"] == "Workload"
    assert result.data["range_policy"] == "start_day"
    assert result.data["cache"]["source"] == "api"


async def test_workload_spread_divides_across_the_range(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    elements = [TITLE_ELEMENT, DUE_ELEMENT, workload_element(LIFE_WORKLOAD_UUID)]
    stub_schema(zenkit, list_id=3639611, elements=elements, name="Life")
    entries = [
        workload_entry(32, title="Training", due="2026-12-01", end="2026-12-31", workload=22)
    ]
    zenkit.reply("POST", "/lists/3639611/entries/filter", entries)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {
                "list_id": 3639611,
                "range_policy": "spread",
                "due_from": "2026-12-01",
                "due_to": "2026-12-31",
                "timezone": "UTC",
            },
        )

    assert len(result.data["days"]) == 31
    assert result.data["total_hours"] == 22.0
    assert result.data["days"][0]["workload_hours"] == 0.71


async def test_workload_falls_back_to_span_without_a_workload_column(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit, list_id=3639611, name="Life")
    day = int(datetime(2026, 12, 9, tzinfo=UTC).timestamp())
    zenkit.reply(
        "POST",
        "/lists/3639611/entries/filter",
        [
            {
                "id": 1,
                DUE_FIELD_KEY: day,
                f"{DUE_ELEMENT_UUID}_endDate": day + 3600,
                f"{DUE_ELEMENT_UUID}_hasTime": True,
            }
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {"list_id": 3639611, "due_on": "2026-12-09", "timezone": "UTC"},
        )

    assert result.data["workload_source"] == "timed_span"
    assert result.data["total_hours"] == 1.0
    assert "No Workload column" in result.data["warning"]


async def test_get_entries_filters_by_updated_since(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {"id": 1, TITLE_FIELD_KEY: "Old", "updated_at": "2026-12-01T00:00:00.000Z"},
            {"id": 2, TITLE_FIELD_KEY: "New", "updated_at": "2026-12-09T00:00:00.000Z"},
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_get_entries",
            {
                "list_id": LIST_ID,
                "updated_since": "2026-12-05",
                "timezone": "UTC",
            },
        )

    assert [item["entry_id"] for item in result.data["items"]] == [2]
    assert result.data["page"]["incremental_mode"] == "client"


async def test_updated_since_without_a_timestamp_fails_loudly(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "No timestamp"}],
    )

    async with Client(server) as client:
        with pytest.raises(ToolError, match="updated_at"):
            await client.call_tool(
                "zenkit_get_entries",
                {"list_id": LIST_ID, "updated_since": "2026-12-05", "timezone": "UTC"},
            )


async def test_schema_and_entry_cache_avoid_repeat_requests(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Cached"}],
    )

    async with Client(server) as client:
        first = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})
        second = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})
        refreshed = await client.call_tool(
            "zenkit_get_entries", {"list_id": LIST_ID, "refresh": True}
        )

    assert first.data["page"]["cache"]["source"] == "api"
    assert second.data["page"]["cache"]["source"] == "memory"
    assert second.data["page"]["cache"]["pages_fetched"] == 0
    assert refreshed.data["page"]["cache"]["source"] == "api"
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 2
    assert zenkit.count("GET", f"/lists/{LIST_ID}/elements") == 2


async def test_successful_write_invalidates_the_entry_cache(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Before"}],
    )
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 2, TITLE_FIELD_KEY: "After"},
        status=201,
    )

    async with Client(server) as client:
        await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})
        await client.call_tool(
            "zenkit_create_entry", {"list_id": LIST_ID, "fields": {"Title": "After"}}
        )
        await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 2


async def test_rejected_filter_falls_back_to_a_scan(server: FastMCP, zenkit: StubZenkit) -> None:
    stub_schema(zenkit)
    calls = {"filtered": 0, "plain": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "filter" in body:
            calls["filtered"] += 1
            return httpx.Response(400, json={"error": {"message": "Invalid parameters"}})
        calls["plain"] += 1
        return httpx.Response(200, json=[{"id": 1, TITLE_FIELD_KEY: "API docs"}])

    zenkit.reply_dynamic("POST", f"/lists/{LIST_ID}/entries/filter", handler)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "filter": {"Title": {"contains": "api"}}},
        )
        second = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "filter": {"Title": {"contains": "api"}}, "refresh": True},
        )

    assert [item["entry_id"] for item in result.data["items"]] == [1]
    assert result.data["page"]["filter_mode"] == "scan"
    assert calls == {"filtered": 1, "plain": 2}
    assert second.data["page"]["filter_mode"] == "scan"


async def test_search_scans_lists_concurrently_and_keeps_order(
    server: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        path = request.url.path.removeprefix("/api/v1")
        if path == "/lists/1":
            return httpx.Response(200, json={"id": 1, "name": "One"})
        if path == "/lists/2":
            return httpx.Response(200, json={"id": 2, "name": "Two"})
        if path.endswith("/elements"):
            return httpx.Response(200, json=[TITLE_ELEMENT])
        if path.endswith("/entries/filter"):
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            await asyncio.sleep(0.05)
            in_flight -= 1
            list_id = 1 if "/lists/1/" in path else 2
            return httpx.Response(
                200,
                json=[
                    {"id": list_id, "uuid": f"entry-{list_id}", TITLE_FIELD_KEY: f"match {list_id}"}
                ],
            )
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    original_from_env = ZenkitClient.from_env.__func__

    def from_env(
        cls: type[ZenkitClient], environ: Mapping[str, str] | None = None, **kwargs: Any
    ) -> ZenkitClient:
        kwargs.setdefault("transport", transport)
        return original_from_env(cls, environ, **kwargs)

    monkeypatch.setattr(ZenkitClient, "from_env", classmethod(from_env))
    monkeypatch.setenv(API_KEY_ENV_VAR, TEST_API_KEY)
    monkeypatch.setenv(API_BASE_URL_ENV_VAR, TEST_BASE_URL)

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_search_entries", {"query": "match", "lists": [1, 2]}
        )

    assert max_in_flight >= 2
    assert [(item["list_id"], item["entry_id"]) for item in result.data["items"]] == [
        (1, 1),
        (2, 2),
    ]


async def test_describe_list_uses_schema_cache_and_refresh(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)

    async with Client(server) as client:
        first = await client.call_tool("zenkit_describe_list", {"list_id": LIST_ID})
        second = await client.call_tool("zenkit_describe_list", {"list_id": LIST_ID})
        refreshed = await client.call_tool(
            "zenkit_describe_list", {"list_id": LIST_ID, "refresh": True}
        )

    assert first.data["cache"]["source"] == "api"
    assert second.data["cache"]["source"] == "memory"
    assert refreshed.data["cache"]["source"] == "api"
    assert zenkit.count("GET", f"/lists/{LIST_ID}") == 2
    assert zenkit.count("GET", f"/lists/{LIST_ID}/elements") == 2


async def test_incremental_query_reuses_a_fresh_cache_and_refreshes_stale_data(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Recent", "updated_at": "2026-12-09T00:00:00.000Z"}],
    )

    async with Client(server) as client:
        await client.call_tool("zenkit_find_duplicates", {"list_id": LIST_ID})
        cached = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "updated_since": "2026-12-01", "timezone": "UTC"},
        )
        after = zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter")
        refreshed = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": LIST_ID, "updated_since": "tomorrow", "timezone": "UTC"},
        )

    assert cached.data["page"]["cache"]["source"] == "memory"
    assert after == 1
    assert refreshed.data["page"]["cache"]["source"] == "api"
    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 2


async def test_end_to_end_cache_filter_fallback_incremental_category_and_workload(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    elements = work_category_elements() + [workload_element(WORK_WORKLOAD_UUID)]
    stub_schema(zenkit, list_id=3931055, elements=elements, name="Work")
    entry = {
        "id": 1,
        "uuid": "recorded-entry",
        TITLE_FIELD_KEY: "Review security findings",
        DUE_FIELD_KEY: "2026-12-09",
        None: None,
        f"{WORK_WORKLOAD_UUID}_number": 2,
        "updated_at": "2026-12-09T12:00:00.000Z",
    }
    entry.pop(None)
    calls = {"filtered": 0, "plain": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "filter" in body:
            calls["filtered"] += 1
            return httpx.Response(400, json={"error": {"message": "Invalid parameters"}})
        calls["plain"] += 1
        return httpx.Response(200, json=[entry])

    zenkit.reply_dynamic("POST", "/lists/3931055/entries/filter", handler)

    async with Client(server) as client:
        first = await client.call_tool("zenkit_describe_list", {"list_id": 3931055})
        second = await client.call_tool("zenkit_describe_list", {"list_id": 3931055})
        refreshed = await client.call_tool(
            "zenkit_describe_list", {"list_id": 3931055, "refresh": True}
        )
        fallback = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": 3931055, "filter": {"Title": {"contains": "security"}}},
        )
        incremental = await client.call_tool(
            "zenkit_get_entries",
            {"list_id": 3931055, "updated_since": "2026-12-01", "timezone": "UTC"},
        )
        preview = await client.call_tool(
            "zenkit_create_task",
            {
                "title": "Review",
                "list": 3931055,
                "due_date": "2026-12-09",
                "timezone": "UTC",
                "tags": ["Security & Compliance"],
                "stage": "Done",
                "dry_run": True,
            },
        )
        workload = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {"list_id": 3931055, "due_on": "2026-12-09", "timezone": "UTC"},
        )
        spread = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {
                "list_id": 3931055,
                "range_policy": "spread",
                "due_from": "2026-12-09",
                "due_to": "2026-12-09",
                "timezone": "UTC",
            },
        )

    assert first.data["cache"]["source"] == "api"
    assert second.data["cache"]["source"] == "memory"
    assert refreshed.data["cache"]["source"] == "api"
    assert fallback.data["page"]["filter_mode"] == "scan"
    assert incremental.data["page"]["incremental_mode"] == "client"
    assert preview.data["fields"][f"{WORK_TAGS_UUID}_categories"] == [16195050]
    assert preview.data["fields"][f"{WORK_STAGE_UUID}_categories"] == [16195025]
    assert workload.data["total_hours"] == 2.0
    assert workload.data["workload_column"] == "Workload"
    assert spread.data["range_policy"] == "spread"
    assert spread.data["total_hours"] == 2.0


async def test_cache_contents_never_include_the_api_key(
    server: FastMCP, zenkit: StubZenkit, caplog: pytest.LogCaptureFixture
) -> None:
    from cache import caches_for
    from config import Settings

    caplog.set_level(logging.DEBUG)

    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Cached"}],
    )

    async with Client(server) as client:
        result = await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    schema_cache, entries_cache = caches_for(Settings.from_env())
    assert TEST_API_KEY not in repr(schema_cache._values)
    assert TEST_API_KEY not in repr(entries_cache._values)
    assert TEST_API_KEY not in repr(result)
    assert TEST_API_KEY not in caplog.text


async def test_batch_create_invalidates_the_entry_cache(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Before"}],
    )
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries",
        {"id": 2, TITLE_FIELD_KEY: "After"},
        status=201,
    )

    async with Client(server) as client:
        await client.call_tool("zenkit_find_duplicates", {"list_id": LIST_ID})
        await client.call_tool(
            "zenkit_batch_create_entries",
            {"list_id": LIST_ID, "items": [{"Title": "After"}]},
        )
        await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 2


async def test_concurrent_identical_queries_load_the_page_once(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Once"}],
    )

    async with Client(server) as client:
        await asyncio.gather(
            client.call_tool("zenkit_get_entries", {"list_id": LIST_ID}),
            client.call_tool("zenkit_get_entries", {"list_id": LIST_ID}),
        )

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 1


async def test_workload_column_override_and_type_error(server: FastMCP, zenkit: StubZenkit) -> None:
    effort = make_element(
        "aaaaaaaa-0000-4000-8000-000000000001", "Effort", "number", element_id=600
    )
    stub_schema(zenkit, elements=[TITLE_ELEMENT, DUE_ELEMENT, effort], name="Life")
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [
            {
                "id": 1,
                DUE_FIELD_KEY: "2026-12-09",
                "aaaaaaaa-0000-4000-8000-000000000001_number": 1.5,
            }
        ],
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "zenkit_sum_workload_by_day",
            {"list_id": LIST_ID, "workload_column": "Effort", "due_on": "2026-12-09"},
        )
        with pytest.raises(ToolError, match="not a number"):
            await client.call_tool(
                "zenkit_sum_workload_by_day",
                {"list_id": LIST_ID, "workload_column": "Title"},
            )

    assert result.data["total_hours"] == 1.5
    assert result.data["workload_column"] == "Effort"


async def test_batch_update_invalidates_the_entry_cache(
    server: FastMCP, zenkit: StubZenkit
) -> None:
    stub_schema(zenkit)
    zenkit.reply(
        "POST",
        f"/lists/{LIST_ID}/entries/filter",
        [{"id": 1, TITLE_FIELD_KEY: "Before"}],
    )
    zenkit.reply(
        "PUT",
        f"/lists/{LIST_ID}/entries/1",
        {"id": 1, TITLE_FIELD_KEY: "After"},
    )

    async with Client(server) as client:
        await client.call_tool("zenkit_find_duplicates", {"list_id": LIST_ID})
        await client.call_tool(
            "zenkit_batch_update_entries",
            {"list_id": LIST_ID, "updates": [{"entry_id": 1, "fields": {"Title": "After"}}]},
        )
        await client.call_tool("zenkit_get_entries", {"list_id": LIST_ID})

    assert zenkit.count("POST", f"/lists/{LIST_ID}/entries/filter") == 2
