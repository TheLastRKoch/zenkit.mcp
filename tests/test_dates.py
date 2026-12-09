"""Unit tests for relative date parsing and time-zone handling."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dates import (
    DateResolutionError,
    enrich_date_field,
    epoch_seconds,
    parse_zone,
    resolve_date,
)

DENVER = parse_zone("America/Denver")


def test_iana_zone_applies_daylight_saving_rules() -> None:
    winter = datetime(2026, 1, 15, 12, tzinfo=UTC).astimezone(DENVER)
    summer = datetime(2026, 7, 15, 12, tzinfo=UTC).astimezone(DENVER)

    assert winter.utcoffset().total_seconds() == -7 * 3600
    assert summer.utcoffset().total_seconds() == -6 * 3600


def test_fixed_offsets_are_parsed() -> None:
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)

    gmt = parse_zone("GMT-6")
    utc = parse_zone("UTC-06:00")

    assert now.astimezone(gmt).hour == 6
    assert now.astimezone(utc).hour == 6
    assert now.astimezone(gmt).utcoffset() == now.astimezone(utc).utcoffset()


def test_invalid_zone_names_the_configured_variable() -> None:
    with pytest.raises(DateResolutionError, match="ZENKIT_TIMEZONE"):
        parse_zone("Mars/Olympus")


def test_today_uses_the_supplied_zone_not_the_host_zone() -> None:
    now = datetime(2026, 12, 9, 2, tzinfo=UTC)

    resolved = resolve_date("today", parse_zone("GMT-6"), now=now)

    assert resolved.local_start == "2026-12-08T00:00:00-06:00"
    assert resolved.has_time is False
    assert resolved.end is None


def test_relative_offsets_resolve_against_the_local_day() -> None:
    now = datetime(2026, 12, 9, 20, tzinfo=UTC)

    assert resolve_date("+3d", DENVER, now=now).local_start.startswith("2026-12-12")
    assert resolve_date("-2w", DENVER, now=now).local_start.startswith("2026-11-25")
    assert resolve_date("tomorrow", DENVER, now=now).local_start.startswith("2026-12-10")
    assert resolve_date("yesterday", DENVER, now=now).local_start.startswith("2026-12-08")


def test_iso_date_and_aware_datetime_are_accepted() -> None:
    assert resolve_date("2026-12-09", DENVER).local_start.startswith("2026-12-09T00:00:00")
    aware = resolve_date("2026-12-09T07:00:00Z", DENVER)
    assert aware.has_time is True
    assert aware.local_start == "2026-12-09T00:00:00-07:00"
    assert aware.utc_start == "2026-12-09T07:00:00+00:00"


def test_timed_value_sets_end_and_duration() -> None:
    resolved = resolve_date("today", parse_zone("GMT-6"), start="07:00", end="08:30")
    assert resolved.has_time is True
    assert resolved.duration == 5400
    assert resolved.end == resolved.date + 5400


def test_end_before_start_is_rejected() -> None:
    with pytest.raises(DateResolutionError, match="after start"):
        resolve_date("today", DENVER, start="08:00", end="07:00")


def test_invalid_date_lists_accepted_forms() -> None:
    with pytest.raises(DateResolutionError, match="ISO date") as excinfo:
        resolve_date("next fortnight", DENVER)

    assert "today" in str(excinfo.value)


def test_date_fields_use_companion_keys_and_agree_in_both_forms() -> None:
    resolved = resolve_date("2026-12-09", DENVER, start="07:00", end="08:00")
    fields = resolved.to_fields("abc")

    assert set(fields) == {"abc_date", "abc_endDate", "abc_hasTime", "abc_duration"}
    assert fields["abc_hasTime"] is True
    assert datetime.fromisoformat(resolved.local_start).timestamp() == resolved.date
    assert datetime.fromisoformat(resolved.utc_start).timestamp() == resolved.date


def test_epoch_and_enrichment_preserve_the_raw_value() -> None:
    raw = 1796800000
    enriched = enrich_date_field(raw, zone=DENVER, has_time=False, end_raw=None, duration_raw=0)

    assert enriched["raw"] == raw
    assert enriched["has_time"] is False
    assert epoch_seconds({"date": raw}) == raw
    assert enriched["local"]["start"].endswith("-07:00")
    assert enriched["utc"]["start"].endswith("+00:00")
