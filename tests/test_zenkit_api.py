"""Tests for the Zenkit HTTP client, driven through a mocked transport."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp.exceptions import ToolError

import zenkit_api
from config import API_BASE_URL_ENV_VAR, API_KEY_ENV_VAR
from zenkit_api import API_KEY_HEADER, DEFAULT_PAGE_SIZE, ZenkitClient

API_KEY = "test-zenkit-api-key"
BASE_URL = "https://example.test/api/v1"

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
    monkeypatch.delenv(API_BASE_URL_ENV_VAR, raising=False)
    yield


def make_client(handler: Handler, environ: Mapping[str, str] | None = None) -> ZenkitClient:
    env = {API_KEY_ENV_VAR: API_KEY, API_BASE_URL_ENV_VAR: BASE_URL} if environ is None else environ
    return ZenkitClient.from_env(env, transport=httpx.MockTransport(handler))


async def test_request_sends_api_key_header_and_resolves_base_url() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": 7})

    async with make_client(handler) as client:
        payload = await client.get("/users/me")

    assert payload == {"id": 7}
    assert len(seen) == 1
    assert seen[0].headers[API_KEY_HEADER] == API_KEY
    assert str(seen[0].url) == f"{BASE_URL}/users/me"


@pytest.mark.parametrize("status", [400, 500, 503])
async def test_error_status_becomes_tool_error(status: int) -> None:
    async with make_client(lambda request: httpx.Response(status, json={})) as client:
        with pytest.raises(ToolError, match=f"HTTP {status}"):
            await client.get("/users/me")


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_credentials_name_the_api_key_variable(status: int) -> None:
    async with make_client(lambda request: httpx.Response(status, json={})) as client:
        with pytest.raises(ToolError, match=API_KEY_ENV_VAR) as excinfo:
            await client.get("/users/me")

    assert f"HTTP {status}" in str(excinfo.value)


async def test_malformed_json_becomes_tool_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    async with make_client(handler) as client:
        with pytest.raises(ToolError, match="not valid JSON"):
            await client.get("/users/me")


async def test_timeout_becomes_tool_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    async with make_client(handler) as client:
        with pytest.raises(ToolError, match="did not respond"):
            await client.get("/users/me")


async def test_unreachable_service_becomes_tool_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with make_client(handler) as client:
        with pytest.raises(ToolError, match="could not be reached"):
            await client.get("/users/me")


async def test_missing_api_key_fails_before_any_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    with pytest.raises(ToolError, match=API_KEY_ENV_VAR):
        async with make_client(handler, environ={}):
            pass

    assert seen == []


async def test_invalid_base_url_becomes_tool_error() -> None:
    with pytest.raises(ToolError, match=API_BASE_URL_ENV_VAR):
        ZenkitClient.from_env({API_KEY_ENV_VAR: API_KEY, API_BASE_URL_ENV_VAR: "not-a-url"})


async def test_api_key_never_appears_in_results_errors_or_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    async with make_client(lambda request: httpx.Response(200, json={"id": 7})) as client:
        result = await client.get("/users/me")
        client_repr = repr(client)

    async with make_client(lambda request: httpx.Response(500, json={})) as client:
        with pytest.raises(ToolError) as excinfo:
            await client.get("/users/me")

    assert API_KEY not in repr(result)
    assert API_KEY not in client_repr
    assert API_KEY not in str(excinfo.value)
    assert API_KEY not in caplog.text


async def test_entries_from_all_pages_are_assembled_in_order() -> None:
    pages = {
        0: [{"id": entry_id} for entry_id in range(1, DEFAULT_PAGE_SIZE + 1)],
        100: [{"id": entry_id} for entry_id in range(101, 105)],
    }
    bodies: list[dict[str, Any]] = []
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        urls.append(str(request.url))
        return httpx.Response(200, json=pages.get(body["skip"], []))

    async with make_client(handler) as client:
        page = await client.list_entries("3639611", limit=250)

    assert [entry["id"] for entry in page.entries] == list(range(1, 105))
    assert page.pages_fetched == 2
    assert page.more is False
    assert page.total == 104
    assert [body["skip"] for body in bodies] == [0, DEFAULT_PAGE_SIZE, DEFAULT_PAGE_SIZE * 2]
    assert all(body["limit"] == DEFAULT_PAGE_SIZE for body in bodies)
    assert urls[0] == f"{BASE_URL}/lists/3639611/entries/filter"


async def test_filter_and_window_are_sent_verbatim() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"id": 1}, {"id": 2}])

    async with make_client(handler) as client:
        page = await client.list_entries(3639611, filter={"AND": {}}, limit=2, skip=40)

    assert [entry["id"] for entry in page.entries] == [1, 2]
    assert len(seen) == 1
    assert json.loads(seen[0].content) == {"limit": 2, "skip": 40, "filter": {"AND": {}}}
    assert str(seen[0].url) == f"{BASE_URL}/lists/3639611/entries/filter"


async def test_pagination_stops_at_the_iteration_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zenkit_api, "MAX_PAGES", 2)
    full_page = [{"id": entry_id} for entry_id in range(DEFAULT_PAGE_SIZE)]

    async with make_client(lambda request: httpx.Response(200, json=full_page)) as client:
        with pytest.raises(ToolError, match="pages of entries"):
            await client.list_entries("1", limit=DEFAULT_PAGE_SIZE * 3)


@pytest.mark.parametrize(("limit", "skip", "fragment"), [(0, 0, "limit"), (10, -1, "skip")])
async def test_invalid_window_parameters_are_rejected(limit: int, skip: int, fragment: str) -> None:
    async with make_client(lambda request: httpx.Response(200, json=[])) as client:
        with pytest.raises(ToolError, match=fragment):
            await client.list_entries("1", limit=limit, skip=skip)


async def test_empty_response_body_returns_none() -> None:
    async with make_client(lambda request: httpx.Response(204)) as client:
        assert await client.get("/users/me") is None


async def test_update_entry_sends_fields_to_the_entry_resource() -> None:
    seen: list[httpx.Request] = []
    updated = {
        "id": 1204,
        "uuid": "entry-uuid",
        "c0148d60-c58a-4e17-89b6-3f5cc0c0785b_text": "Done",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=updated)

    fields = {"c0148d60-c58a-4e17-89b6-3f5cc0c0785b_text": "Done"}

    async with make_client(handler) as client:
        payload = await client.update_entry("3931055", 1204, fields)

    assert payload == updated
    assert len(seen) == 1
    assert seen[0].method == "PUT"
    assert str(seen[0].url) == f"{BASE_URL}/lists/3931055/entries/1204"
    assert json.loads(seen[0].content) == fields


async def test_update_entry_reports_missing_resource() -> None:
    async with make_client(lambda request: httpx.Response(404, json={})) as client:
        with pytest.raises(ToolError, match="does not exist"):
            await client.update_entry(3931055, 999999, {"a_text": "x"})


async def test_update_entry_rejected_credentials_name_the_api_key_variable() -> None:
    async with make_client(lambda request: httpx.Response(401, json={})) as client:
        with pytest.raises(ToolError, match=API_KEY_ENV_VAR) as excinfo:
            await client.update_entry(3931055, 1204, {"a_text": "x"})

    assert "HTTP 401" in str(excinfo.value)
    assert API_KEY not in str(excinfo.value)


async def test_full_page_reports_more_and_no_total() -> None:
    full_page = [{"id": entry_id} for entry_id in range(DEFAULT_PAGE_SIZE)]

    async with make_client(lambda request: httpx.Response(200, json=full_page)) as client:
        page = await client.list_entries("1", limit=DEFAULT_PAGE_SIZE)

    assert page.more is True
    assert page.total is None
    assert page.pages_fetched == 1


async def test_short_page_clears_more_and_reports_total() -> None:
    short_page = [{"id": 1}, {"id": 2}]

    async with make_client(lambda request: httpx.Response(200, json=short_page)) as client:
        page = await client.list_entries("1", limit=10)

    assert page.more is False
    assert page.total == 2


async def test_scan_returns_partial_results_when_capped() -> None:
    full_page = [{"id": entry_id} for entry_id in range(DEFAULT_PAGE_SIZE)]

    async with make_client(lambda request: httpx.Response(200, json=full_page)) as client:
        page = await client.scan_entries("1", max_pages=2)

    assert page.truncated is True
    assert page.pages_fetched == 2
    assert len(page.entries) == DEFAULT_PAGE_SIZE * 2


async def test_scan_is_not_truncated_when_it_ends_early() -> None:
    async with make_client(lambda request: httpx.Response(200, json=[{"id": 1}])) as client:
        page = await client.scan_entries("1")

    assert page.truncated is False
    assert page.pages_fetched == 1
    assert page.total == 1


async def test_get_list_schema_fetches_list_and_elements() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/elements"):
            return httpx.Response(200, json=[{"uuid": "abc", "name": "Title"}])
        return httpx.Response(200, json={"id": 1, "name": "Sprint"})

    async with make_client(handler) as client:
        schema = await client.get_list_schema(1)

    assert schema["list"]["name"] == "Sprint"
    assert schema["elements"][0]["uuid"] == "abc"


async def test_error_names_the_failing_path_and_status() -> None:
    async with make_client(lambda request: httpx.Response(500, json={})) as client:
        with pytest.raises(ToolError) as excinfo:
            await client.get("/lists/1/entries/2")

    message = str(excinfo.value)
    assert "GET /lists/1/entries/2" in message
    assert "HTTP 500" in message


async def test_missing_resource_names_the_path() -> None:
    async with make_client(lambda request: httpx.Response(404, json={})) as client:
        with pytest.raises(ToolError) as excinfo:
            await client.get("/lists/1/entries/2")

    message = str(excinfo.value)
    assert "/lists/1/entries/2" in message
    assert "does not exist" in message


@pytest.mark.parametrize("status", [400, 422, 500])
async def test_update_entry_error_status_becomes_tool_error(status: int) -> None:
    async with make_client(lambda request: httpx.Response(status, json={})) as client:
        with pytest.raises(ToolError, match=f"HTTP {status}"):
            await client.update_entry(3931055, 1204, {"a_text": "x"})


async def test_pages_are_fetched_concurrently_but_returned_in_order() -> None:
    in_flight = 0
    max_in_flight = 0
    pages = {
        0: [{"id": entry_id} for entry_id in range(1, 101)],
        100: [{"id": entry_id} for entry_id in range(101, 201)],
        200: [{"id": entry_id} for entry_id in range(201, 301)],
        300: [{"id": entry_id} for entry_id in range(301, 401)],
        400: [{"id": entry_id} for entry_id in range(401, 451)],
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        skip = json.loads(request.content)["skip"]
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.02)
        in_flight -= 1
        return httpx.Response(200, json=pages.get(skip, []))

    async with make_client(handler) as client:
        page = await client.list_entries("1", limit=450)

    assert [entry["id"] for entry in page.entries] == list(range(1, 451))
    assert max_in_flight >= 2
    assert max_in_flight <= 4
    assert page.pages_fetched == 5


async def test_confirmed_filter_contract_matches_the_recorded_payload() -> None:
    fixture = json.loads((Path(__file__).parent / "fixtures" / "filter_contract.json").read_text())
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert json.loads(request.content) == fixture["body"]
        return httpx.Response(fixture["status"], json=fixture["response"])

    terms = fixture["body"]["filter"]["AND"]["TERMS"]
    async with make_client(handler) as client:
        page = await client.query_entries("3931055", terms=terms, limit=1)

    assert page.filter_mode == "server"
    assert page.entries == fixture["response"]
