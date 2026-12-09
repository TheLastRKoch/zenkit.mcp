"""Runtime configuration for the Zenkit MCP server."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

DEFAULT_API_BASE_URL = "https://zenkit.com/api/v1"
API_KEY_ENV_VAR = "ZENKIT_API_KEY"
API_BASE_URL_ENV_VAR = "ZENKIT_API_BASE_URL"
AUTH_TOKEN_ENV_VAR = "ZENKIT_MCP_AUTH_TOKEN"
TIMEZONE_ENV_VAR = "ZENKIT_TIMEZONE"
SCHEMA_TTL_ENV_VAR = "ZENKIT_SCHEMA_TTL_SECONDS"
ENTRIES_TTL_ENV_VAR = "ZENKIT_ENTRIES_TTL_SECONDS"
CACHE_MAX_LISTS_ENV_VAR = "ZENKIT_CACHE_MAX_LISTS"
MAX_CONCURRENCY_ENV_VAR = "ZENKIT_MAX_CONCURRENCY"
DEFAULT_SCHEMA_TTL_SECONDS = 300
DEFAULT_ENTRIES_TTL_SECONDS = 30
DEFAULT_CACHE_MAX_LISTS = 100
DEFAULT_MAX_CONCURRENCY = 4


class SettingsError(ValueError):
    """Raised when the environment configuration is invalid."""


@dataclass(frozen=True)
class Settings:
    """Zenkit connection settings resolved from the process environment."""

    api_key: str | None
    api_base_url: str
    timezone: str | None = None
    schema_ttl_seconds: int = DEFAULT_SCHEMA_TTL_SECONDS
    entries_ttl_seconds: int = DEFAULT_ENTRIES_TTL_SECONDS
    cache_max_lists: int = DEFAULT_CACHE_MAX_LISTS
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY

    @property
    def configured(self) -> bool:
        """Whether an API key is available for future API calls."""
        return self.api_key is not None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Build settings from environment variables, applying defaults and validation."""
        env = os.environ if environ is None else environ
        api_key = env.get(API_KEY_ENV_VAR, "").strip() or None
        api_base_url = env.get(API_BASE_URL_ENV_VAR, "").strip() or DEFAULT_API_BASE_URL
        timezone = env.get(TIMEZONE_ENV_VAR, "").strip() or None
        return cls(
            api_key=api_key,
            api_base_url=validate_api_base_url(api_base_url),
            timezone=timezone,
            schema_ttl_seconds=_non_negative_int(
                env, SCHEMA_TTL_ENV_VAR, DEFAULT_SCHEMA_TTL_SECONDS
            ),
            entries_ttl_seconds=_non_negative_int(
                env, ENTRIES_TTL_ENV_VAR, DEFAULT_ENTRIES_TTL_SECONDS
            ),
            cache_max_lists=_positive_int(env, CACHE_MAX_LISTS_ENV_VAR, DEFAULT_CACHE_MAX_LISTS),
            max_concurrency=_positive_int(env, MAX_CONCURRENCY_ENV_VAR, DEFAULT_MAX_CONCURRENCY),
        )


@dataclass(frozen=True)
class HttpAuthSettings:
    """Client authentication settings for the Streamable HTTP transport.

    The token is excluded from the representation so that logging a settings object never
    reveals it.
    """

    token: str | None = field(default=None, repr=False)

    @property
    def configured(self) -> bool:
        """Whether clients must present a bearer token."""
        return self.token is not None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> HttpAuthSettings:
        """Build settings from ``ZENKIT_MCP_AUTH_TOKEN``, treating blank values as absent."""
        env = os.environ if environ is None else environ
        token = env.get(AUTH_TOKEN_ENV_VAR, "").strip() or None
        return cls(token=token)


def validate_api_base_url(value: str) -> str:
    """Return ``value`` unchanged when it is an absolute HTTPS URL, else raise.

    Only ``https`` is accepted so the ``Zenkit-API-Key`` header is never sent over a plaintext
    connection. The rejected value is not included in the error.
    """
    parts = urlsplit(value)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise SettingsError(
            f"{API_BASE_URL_ENV_VAR} must be an absolute HTTPS URL "
            f"(for example {DEFAULT_API_BASE_URL})."
        )
    return value


def _non_negative_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a non-negative integer.") from None
    if value < 0:
        raise SettingsError(f"{name} must be a non-negative integer.")
    return value


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a positive integer.") from None
    if value < 1:
        raise SettingsError(f"{name} must be a positive integer.")
    return value
