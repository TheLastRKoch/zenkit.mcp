"""Tests for environment-driven configuration."""

import pytest

from config import (
    API_BASE_URL_ENV_VAR,
    API_KEY_ENV_VAR,
    AUTH_TOKEN_ENV_VAR,
    CACHE_MAX_LISTS_ENV_VAR,
    DEFAULT_API_BASE_URL,
    DEFAULT_MAX_CONCURRENCY,
    ENTRIES_TTL_ENV_VAR,
    MAX_CONCURRENCY_ENV_VAR,
    SCHEMA_TTL_ENV_VAR,
    TIMEZONE_ENV_VAR,
    HttpAuthSettings,
    Settings,
    SettingsError,
    validate_api_base_url,
)


def test_defaults_apply_without_environment() -> None:
    settings = Settings.from_env({})

    assert settings.api_key is None
    assert settings.configured is False
    assert settings.api_base_url == DEFAULT_API_BASE_URL


def test_api_key_is_read_from_environment() -> None:
    settings = Settings.from_env({API_KEY_ENV_VAR: "test-key"})

    assert settings.api_key == "test-key"
    assert settings.configured is True


def test_blank_api_key_is_treated_as_absent() -> None:
    settings = Settings.from_env({API_KEY_ENV_VAR: "   "})

    assert settings.api_key is None
    assert settings.configured is False


def test_http_auth_defaults_to_disabled() -> None:
    settings = HttpAuthSettings.from_env({})

    assert settings.token is None
    assert settings.configured is False


def test_http_auth_token_is_read_from_environment() -> None:
    settings = HttpAuthSettings.from_env({AUTH_TOKEN_ENV_VAR: "client-token"})

    assert settings.token == "client-token"
    assert settings.configured is True


def test_blank_http_auth_token_is_treated_as_absent() -> None:
    settings = HttpAuthSettings.from_env({AUTH_TOKEN_ENV_VAR: "   "})

    assert settings.token is None
    assert settings.configured is False


def test_http_auth_token_is_absent_from_representation() -> None:
    settings = HttpAuthSettings.from_env({AUTH_TOKEN_ENV_VAR: "super-secret-token"})

    assert "super-secret-token" not in repr(settings)
    assert "super-secret-token" not in str(settings)


def test_base_url_override_is_applied() -> None:
    settings = Settings.from_env({API_BASE_URL_ENV_VAR: "https://example.test/api/v1"})

    assert settings.api_base_url == "https://example.test/api/v1"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "zenkit.com/api/v1",
        "ftp://zenkit.com/api/v1",
        "https://",
        "/relative/path",
        "http://zenkit.com/api/v1",
        "http://127.0.0.1:8080/api/v1",
        "http://localhost:8080/api/v1",
        "HtTp://example.test/api/v1",
    ],
)
def test_invalid_base_url_is_rejected(value: str) -> None:
    with pytest.raises(SettingsError, match=API_BASE_URL_ENV_VAR) as excinfo:
        validate_api_base_url(value)

    assert "https" in str(excinfo.value).lower()


def test_rejected_base_url_is_not_echoed() -> None:
    value = "http://user:secret@plaintext.test/api/v1"

    with pytest.raises(SettingsError) as excinfo:
        validate_api_base_url(value)

    assert value not in str(excinfo.value)
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    "value",
    ["HTTPS://example.test/api/v1", "https://example.test/api/v1"],
)
def test_https_base_url_is_returned_unchanged(value: str) -> None:
    assert validate_api_base_url(value) == value


def test_settings_are_immutable() -> None:
    settings = Settings(api_key=None, api_base_url=DEFAULT_API_BASE_URL)

    with pytest.raises(AttributeError):
        settings.api_key = "other"  # type: ignore[misc]


def test_timezone_defaults_to_absent() -> None:
    assert Settings.from_env({}).timezone is None


def test_timezone_is_read_from_the_environment() -> None:
    settings = Settings.from_env({TIMEZONE_ENV_VAR: " America/Denver "})

    assert settings.timezone == "America/Denver"


def test_blank_timezone_is_treated_as_absent() -> None:
    assert Settings.from_env({TIMEZONE_ENV_VAR: "   "}).timezone is None


def test_invalid_timezone_is_not_rejected_by_settings() -> None:
    settings = Settings.from_env({TIMEZONE_ENV_VAR: "Mars/Olympus"})

    assert settings.timezone == "Mars/Olympus"


def test_cache_and_concurrency_defaults_apply() -> None:
    settings = Settings.from_env({})

    assert settings.schema_ttl_seconds == 300
    assert settings.entries_ttl_seconds == 30
    assert settings.cache_max_lists == 100
    assert settings.max_concurrency == DEFAULT_MAX_CONCURRENCY


def test_cache_and_concurrency_overrides_apply() -> None:
    settings = Settings.from_env(
        {
            SCHEMA_TTL_ENV_VAR: "10",
            ENTRIES_TTL_ENV_VAR: "0",
            CACHE_MAX_LISTS_ENV_VAR: "5",
            MAX_CONCURRENCY_ENV_VAR: "2",
        }
    )

    assert settings.schema_ttl_seconds == 10
    assert settings.entries_ttl_seconds == 0
    assert settings.cache_max_lists == 5
    assert settings.max_concurrency == 2


def test_blank_cache_values_use_defaults() -> None:
    settings = Settings.from_env(
        {
            SCHEMA_TTL_ENV_VAR: " ",
            ENTRIES_TTL_ENV_VAR: " ",
            CACHE_MAX_LISTS_ENV_VAR: " ",
            MAX_CONCURRENCY_ENV_VAR: " ",
        }
    )

    assert settings.schema_ttl_seconds == 300
    assert settings.entries_ttl_seconds == 30


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        (SCHEMA_TTL_ENV_VAR, "-1"),
        (ENTRIES_TTL_ENV_VAR, "soon"),
        (CACHE_MAX_LISTS_ENV_VAR, "0"),
        (MAX_CONCURRENCY_ENV_VAR, "-2"),
    ],
)
def test_invalid_cache_values_are_rejected(variable: str, value: str) -> None:
    with pytest.raises(SettingsError, match=variable):
        Settings.from_env({variable: value})
