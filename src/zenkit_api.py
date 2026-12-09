"""Authenticated HTTP access layer for the Zenkit REST API."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import httpx
from fastmcp.exceptions import ToolError

from config import API_KEY_ENV_VAR, Settings, SettingsError

API_KEY_HEADER = "Zenkit-API-Key"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_PAGE_SIZE = 100
MAX_PAGES = 100
MAX_SCAN_PAGES = 50

logger = logging.getLogger(__name__)

# Confirmed from a live list: AND.TERMS with elementId/modus/text filters text fields.
FILTER_TERM_MODES = {
    "equals": "equals",
    "contains": "contains",
    "starts_with": "startsWith",
    "ends_with": "endsWith",
    "is_empty": "isEmpty",
}
_filter_contract_available = True


class ZenkitHTTPError(ToolError):
    """A Zenkit HTTP status surfaced as a tool error with the status attached."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def filter_contract_available() -> bool:
    """Whether the confirmed server-side filter contract may still be sent."""
    return _filter_contract_available


def disable_filter_contract() -> None:
    """Stop sending server-side filters after an upstream rejection."""
    global _filter_contract_available
    _filter_contract_available = False


def reset_filter_contract() -> None:
    """Restore the confirmed filter contract (used by tests)."""
    global _filter_contract_available
    _filter_contract_available = True


def missing_api_key_message() -> str:
    """Return the guidance shown when an API-backed call has no key configured."""
    return (
        f"{API_KEY_ENV_VAR} is not configured. Set {API_KEY_ENV_VAR} to a Zenkit API key "
        "before using Zenkit tools that contact the Zenkit API."
    )


@dataclass(frozen=True)
class EntryPage:
    """Entries accumulated from one or more pages, with page progress."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    pages_fetched: int = 0
    more: bool = False
    total: int | None = None
    truncated: bool = False
    filter_mode: str = "none"


class ZenkitClient:
    """Async client that owns Zenkit authentication, error mapping, and pagination."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if settings.api_key is None:
            raise ToolError(missing_api_key_message())
        self._api_key = settings.api_key
        self._base_url = settings.api_base_url
        self._transport = transport
        self._timeout = timeout
        self._max_concurrency = max(1, settings.max_concurrency)
        self._http: httpx.AsyncClient | None = None

    @property
    def base_url(self) -> str:
        """The configured API base URL, used as a cache namespace."""
        return self._base_url

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> ZenkitClient:
        """Build a client from the environment, refusing to start without an API key."""
        try:
            settings = Settings.from_env(environ)
        except SettingsError as exc:
            raise ToolError(str(exc)) from exc
        return cls(settings, transport=transport, timeout=timeout)

    async def __aenter__(self) -> ZenkitClient:
        self._http = httpx.AsyncClient(
            headers={API_KEY_HEADER: self._api_key, "Accept": "application/json"},
            timeout=httpx.Timeout(self._timeout),
            transport=self._transport,
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def get(self, path: str, *, params: Mapping[str, Any] | None = None) -> Any:
        """Send a GET request and return the decoded JSON payload."""
        return await self._request("GET", path, params=params)

    async def post(self, path: str, *, json: Any = None) -> Any:
        """Send a POST request with a JSON body and return the decoded JSON payload."""
        return await self._request("POST", path, json=json)

    async def update_entry(
        self,
        list_id: int | str,
        entry_id: int | str,
        fields: Mapping[str, Any],
    ) -> Any:
        """Send the supplied column values to an entry and return the updated payload."""
        return await self._request("PUT", f"/lists/{list_id}/entries/{entry_id}", json=dict(fields))

    async def get_list_schema(self, list_id: int | str) -> dict[str, Any]:
        """Fetch a list and its element definitions in one call path."""
        list_payload = await self.get(f"/lists/{list_id}")
        elements = await self.get(f"/lists/{list_id}/elements")
        return {"list": list_payload, "elements": elements}

    async def list_entries(
        self,
        list_id: int | str,
        *,
        filter: Mapping[str, Any] | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        skip: int = 0,
        max_pages: int | None = None,
        truncated_ok: bool = False,
    ) -> EntryPage:
        """Fetch up to ``limit`` entries, accumulating pages in bounded windows."""
        if limit < 1:
            raise ToolError("limit must be at least 1.")
        if skip < 0:
            raise ToolError("skip must be zero or greater.")

        pages_limit = MAX_PAGES if max_pages is None else max_pages
        page_size = min(limit, DEFAULT_PAGE_SIZE)
        entries: list[dict[str, Any]] = []
        next_skip = skip
        pages_fetched = 0
        first = True

        while pages_fetched < pages_limit:
            remaining_pages = pages_limit - pages_fetched
            remaining_entries = max(1, limit - len(entries))
            window = max(
                1,
                min(
                    self._max_concurrency if not first else 1,
                    remaining_pages,
                    (remaining_entries + page_size - 1) // page_size,
                ),
            )
            skips = [next_skip + index * page_size for index in range(window)]
            pages = await asyncio.gather(
                *(self._fetch_page(list_id, filter, page_size, item) for item in skips)
            )
            first = False
            finished = False
            for item_skip, page in zip(skips, pages, strict=True):
                pages_fetched += 1
                entries.extend(page)
                next_skip = item_skip + page_size
                if len(page) < page_size:
                    finished = True
                    break
                if len(entries) >= limit:
                    break
            if finished:
                return EntryPage(
                    entries=entries[:limit],
                    pages_fetched=pages_fetched,
                    more=False,
                    total=skip + len(entries),
                )
            if len(entries) >= limit:
                return EntryPage(
                    entries=entries[:limit],
                    pages_fetched=pages_fetched,
                    more=True,
                    total=None,
                )

        if truncated_ok:
            return EntryPage(
                entries=entries[:limit],
                pages_fetched=pages_fetched,
                more=True,
                total=None,
                truncated=True,
            )
        raise ToolError(
            f"Zenkit returned more than {pages_limit} pages of entries for list {list_id}. "
            "Narrow the request with a filter or a smaller limit."
        )

    async def scan_entries(
        self,
        list_id: int | str,
        *,
        filter: Mapping[str, Any] | None = None,
        max_pages: int | None = None,
    ) -> EntryPage:
        """Scan up to ``max_pages`` pages concurrently, returning partial results when capped."""
        pages_limit = MAX_SCAN_PAGES if max_pages is None else max_pages
        entries: list[dict[str, Any]] = []
        next_skip = 0
        pages_fetched = 0
        first = True

        while pages_fetched < pages_limit:
            remaining_pages = pages_limit - pages_fetched
            window = max(1, min(self._max_concurrency if not first else 1, remaining_pages))
            skips = [next_skip + index * DEFAULT_PAGE_SIZE for index in range(window)]
            pages = await asyncio.gather(
                *(self._fetch_page(list_id, filter, DEFAULT_PAGE_SIZE, item) for item in skips)
            )
            first = False
            finished = False
            for item_skip, page in zip(skips, pages, strict=True):
                pages_fetched += 1
                entries.extend(page)
                next_skip = item_skip + DEFAULT_PAGE_SIZE
                if len(page) < DEFAULT_PAGE_SIZE:
                    finished = True
                    break
            if finished:
                return EntryPage(
                    entries=entries,
                    pages_fetched=pages_fetched,
                    more=False,
                    total=len(entries),
                )

        return EntryPage(
            entries=entries,
            pages_fetched=pages_limit,
            more=True,
            total=None,
            truncated=True,
        )

    async def query_entries(
        self,
        list_id: int | str,
        *,
        terms: Sequence[Mapping[str, Any]] | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        skip: int = 0,
        max_pages: int | None = None,
        truncated_ok: bool = False,
        scan: bool = False,
    ) -> EntryPage:
        """Run an entry query, using the confirmed text filter when possible."""
        payload = {"AND": {"TERMS": list(terms)}} if terms and filter_contract_available() else None
        try:
            page = (
                await self.scan_entries(list_id, filter=payload, max_pages=max_pages)
                if scan
                else await self.list_entries(
                    list_id,
                    filter=payload,
                    limit=limit,
                    skip=skip,
                    max_pages=max_pages,
                    truncated_ok=truncated_ok,
                )
            )
        except ZenkitHTTPError as exc:
            if payload is None or exc.status not in {400, 422}:
                raise
            disable_filter_contract()
            logger.info("Zenkit rejected a filter payload; falling back to a client-side scan.")
            page = (
                await self.scan_entries(list_id, max_pages=max_pages)
                if scan
                else await self.list_entries(
                    list_id, limit=limit, skip=skip, max_pages=max_pages, truncated_ok=truncated_ok
                )
            )
            return replace(page, filter_mode="scan")
        if payload is not None:
            return replace(page, filter_mode="server")
        return replace(page, filter_mode="scan" if terms else "none")

    async def _fetch_page(
        self,
        list_id: int | str,
        filter: Mapping[str, Any] | None,
        page_size: int,
        skip: int,
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"limit": page_size, "skip": skip}
        if filter is not None:
            payload["filter"] = filter

        page = await self.post(f"/lists/{list_id}/entries/filter", json=payload)
        if not isinstance(page, list) or not all(isinstance(item, dict) for item in page):
            raise ToolError(
                f"Zenkit returned an unexpected payload for the entries of list {list_id}."
            )
        return page

    def _url(self, path: str) -> str:
        return f"{self._base_url.rstrip('/')}/{path.lstrip('/')}"

    def _require_http(self) -> httpx.AsyncClient:
        if self._http is None:
            raise RuntimeError("ZenkitClient must be used as an async context manager.")
        return self._http

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        http = self._require_http()
        logger.debug("Zenkit request: %s %s", method, path)

        try:
            response = await http.request(method, self._url(path), params=params, json=json)
        except httpx.TimeoutException:
            raise ToolError(
                f"Zenkit did not respond within {self._timeout:g} seconds for {method} {path}. "
                "Check network connectivity and try again."
            ) from None
        except httpx.HTTPError:
            raise ToolError(
                f"Zenkit could not be reached for {method} {path}. Check network connectivity "
                "and the configured base URL, then try again."
            ) from None

        status = response.status_code
        if status in {401, 403}:
            raise ZenkitHTTPError(
                f"Zenkit rejected the credentials for {method} {path} (HTTP {status}). "
                f"Check that {API_KEY_ENV_VAR} is valid and has access to this resource.",
                status,
            )
        if status == 404:
            raise ZenkitHTTPError(
                f"Zenkit returned HTTP 404 for {method} {path}: the requested resource does "
                "not exist. Check the list or entry id and try again.",
                status,
            )
        if response.is_error:
            raise ZenkitHTTPError(
                f"Zenkit returned HTTP {status} for {method} {path}. Retry later or check the "
                "request parameters.",
                status,
            )
        if not response.content:
            return None

        try:
            return response.json()
        except ValueError:
            raise ToolError(
                f"Zenkit returned a response that is not valid JSON for {method} {path} "
                f"(HTTP {status})."
            ) from None
