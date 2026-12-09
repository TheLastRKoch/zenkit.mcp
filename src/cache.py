"""Small in-process TTL caches used by the Zenkit tool layer."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Any

from config import Settings


@dataclass(frozen=True)
class CacheResult:
    """A cached value with its freshness metadata."""

    value: Any
    hit: bool
    age_seconds: float

    def metadata(self, *, pages_fetched: int) -> dict[str, Any]:
        """Return the shared cache block exposed through tool results."""
        return {
            "source": "memory" if self.hit else "api",
            "age_seconds": round(self.age_seconds, 2),
            "pages_fetched": 0 if self.hit else pages_fetched,
        }


class AsyncTTLCache:
    """Async TTL/LRU cache with per-key locks that coalesce concurrent loads."""

    def __init__(
        self,
        ttl_seconds: int,
        max_entries: int,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max(1, max_entries)
        self._clock = clock
        self._values: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._locks: dict[Hashable, asyncio.Lock] = {}

    @property
    def enabled(self) -> bool:
        """Whether entries are stored; a zero TTL disables caching."""
        return self.ttl_seconds > 0

    def peek(self, key: Hashable) -> CacheResult | None:
        """Return a fresh cached value, or ``None`` when absent or expired."""
        stored = self._values.get(key)
        if stored is None:
            return None
        stored_at, value = stored
        age = self._clock() - stored_at
        if age > self.ttl_seconds:
            self._values.pop(key, None)
            return None
        self._values.move_to_end(key)
        return CacheResult(value=value, hit=True, age_seconds=age)

    async def get_or_load(
        self,
        key: Hashable,
        loader: Callable[[], Awaitable[Any]],
        *,
        refresh: bool = False,
    ) -> CacheResult:
        """Return a cached value or load and store it, coalescing concurrent loads."""
        if not self.enabled:
            return CacheResult(value=await loader(), hit=False, age_seconds=0.0)

        if not refresh:
            found = self.peek(key)
            if found is not None:
                return found

        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if not refresh:
                found = self.peek(key)
                if found is not None:
                    return found
            value = await loader()
            self.set(key, value)
            return CacheResult(value=value, hit=False, age_seconds=0.0)

    def set(self, key: Hashable, value: Any) -> None:
        """Store a value, evicting the least recently used entry when full."""
        if not self.enabled:
            return
        self._values[key] = (self._clock(), value)
        self._values.move_to_end(key)
        while len(self._values) > self.max_entries:
            self._values.popitem(last=False)

    def invalidate(self, key: Hashable) -> None:
        """Remove one key."""
        self._values.pop(key, None)
        self._locks.pop(key, None)

    def invalidate_where(self, predicate: Callable[[Hashable], bool]) -> None:
        """Remove every key matching ``predicate``."""
        for key in [candidate for candidate in self._values if predicate(candidate)]:
            self.invalidate(key)

    def clear(self) -> None:
        """Remove every cached value and lock."""
        self._values.clear()
        self._locks.clear()

    def __len__(self) -> int:
        return len(self._values)


_schema_cache: AsyncTTLCache | None = None
_entries_cache: AsyncTTLCache | None = None
_cache_key: tuple[int, int, int] | None = None


def caches_for(settings: Settings) -> tuple[AsyncTTLCache, AsyncTTLCache]:
    """Return process caches matching the current TTL and size configuration."""
    global _schema_cache, _entries_cache, _cache_key
    key = (settings.schema_ttl_seconds, settings.entries_ttl_seconds, settings.cache_max_lists)
    if _cache_key != key or _schema_cache is None or _entries_cache is None:
        max_entries = max(1, settings.cache_max_lists * 4)
        _schema_cache = AsyncTTLCache(settings.schema_ttl_seconds, settings.cache_max_lists)
        _entries_cache = AsyncTTLCache(settings.entries_ttl_seconds, max_entries)
        _cache_key = key
    return _schema_cache, _entries_cache


def reset_caches() -> None:
    """Clear both process caches and their configuration identity."""
    global _schema_cache, _entries_cache, _cache_key
    if _schema_cache is not None:
        _schema_cache.clear()
    if _entries_cache is not None:
        _entries_cache.clear()
    _schema_cache = None
    _entries_cache = None
    _cache_key = None
