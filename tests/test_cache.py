"""Tests for the async TTL cache."""

from __future__ import annotations

import asyncio

from cache import AsyncTTLCache, CacheResult


class Clock:
    def __init__(self) -> None:
        self.value = 100.0

    def __call__(self) -> float:
        return self.value


async def test_hit_and_expiry_use_the_injected_clock() -> None:
    clock = Clock()
    cache = AsyncTTLCache(10, 4, clock=clock)
    calls = 0

    async def loader() -> str:
        nonlocal calls
        calls += 1
        return "value"

    first = await cache.get_or_load("k", loader)
    second = await cache.get_or_load("k", loader)

    assert first.hit is False and second.hit is True
    assert second.value == "value"
    assert calls == 1

    clock.value += 11
    third = await cache.get_or_load("k", loader)
    assert third.hit is False
    assert calls == 2


async def test_refresh_bypasses_the_value() -> None:
    cache = AsyncTTLCache(60, 4)
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        return calls

    await cache.get_or_load("k", loader)
    refreshed = await cache.get_or_load("k", loader, refresh=True)

    assert refreshed.value == 2
    assert refreshed.hit is False


async def test_least_recently_used_entry_is_evicted() -> None:
    cache = AsyncTTLCache(60, 2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.peek("a")
    cache.set("c", 3)

    assert cache.peek("b") is None
    assert cache.peek("a") is not None
    assert cache.peek("c") is not None


async def test_keys_are_isolated_and_invalidation_is_scoped() -> None:
    cache = AsyncTTLCache(60, 10)
    cache.set(("base", "schema", 1), "one")
    cache.set(("base", "schema", 2), "two")

    cache.invalidate_where(lambda key: key[1] == "schema" and key[2] == 1)

    assert cache.peek(("base", "schema", 1)) is None
    assert cache.peek(("base", "schema", 2)) is not None


async def test_concurrent_loads_coalesce() -> None:
    cache = AsyncTTLCache(60, 4)
    calls = 0

    async def loader() -> str:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return "value"

    results = await asyncio.gather(
        cache.get_or_load("same", loader),
        cache.get_or_load("same", loader),
    )

    assert calls == 1
    assert results[0].value == results[1].value


async def test_disabled_cache_never_stores() -> None:
    cache = AsyncTTLCache(0, 4)
    cache.set("k", "value")

    assert cache.peek("k") is None
    assert len(cache) == 0


def test_cache_metadata_reports_hit_and_pages() -> None:
    hit = CacheResult(value="x", hit=True, age_seconds=1.234)
    miss = CacheResult(value="x", hit=False, age_seconds=0.0)

    assert hit.metadata(pages_fetched=3) == {
        "source": "memory",
        "age_seconds": 1.23,
        "pages_fetched": 0,
    }
    assert miss.metadata(pages_fetched=3)["pages_fetched"] == 3
