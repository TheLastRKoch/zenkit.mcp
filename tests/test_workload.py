"""Unit tests for the rewritten workload bucketing."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from workload import SPREAD, START_DAY, WorkloadRecord, bucket_workload

DENVER = ZoneInfo("America/Denver")


def epoch(*args: int, zone: ZoneInfo | None = None) -> int:
    return int(datetime(*args, tzinfo=zone or UTC).timestamp())


def record(**overrides: object) -> WorkloadRecord:
    values: dict[str, object] = {
        "entry_id": 1,
        "title": "Task",
        "start": epoch(2026, 1, 1, 12),
        "end": None,
        "has_time": False,
        "workload_seconds": 3600,
    }
    values.update(overrides)
    return WorkloadRecord(**values)  # type: ignore[arg-type]


def test_start_day_attributes_a_range_to_its_first_day() -> None:
    item = record(
        start=epoch(2026, 12, 1, 9),
        end=epoch(2026, 12, 31, 9),
        workload_seconds=22 * 3600,
    )

    result = bucket_workload([item], UTC, policy=START_DAY)

    assert result.days[0].date == "2026-12-01"
    assert result.days[0].workload_seconds == 22 * 3600
    assert result.total_workload_seconds == 22 * 3600


def test_spread_divides_a_range_across_inclusive_days() -> None:
    item = record(
        start=epoch(2026, 12, 1, 9),
        end=epoch(2026, 12, 31, 9),
        workload_seconds=22 * 3600,
    )

    result = bucket_workload([item], UTC, policy=SPREAD)

    assert len(result.days) == 31
    assert result.total_workload_seconds == 22 * 3600
    assert result.days[0].workload_seconds == pytest.approx(2554, abs=2)
    assert result.days[-1].workload_seconds >= result.days[0].workload_seconds


def test_span_is_reported_separately_from_workload() -> None:
    item = record(
        start=epoch(2026, 12, 9, 22, 30),
        end=epoch(2026, 12, 9, 23, 0),
        has_time=True,
        workload_seconds=1800,
    )

    result = bucket_workload([item], UTC)

    assert result.days[0].workload_seconds == 1800
    assert result.days[0].span_seconds == 1800
    assert result.total_workload_seconds == 1800
    assert result.total_span_seconds == 1800


def test_span_is_split_across_days() -> None:
    item = record(
        start=epoch(2026, 1, 1, 22),
        end=epoch(2026, 1, 3, 2),
        has_time=True,
        workload_seconds=4 * 3600,
    )

    result = bucket_workload([item], UTC, policy=SPREAD)

    spans = {day.date: day.span_seconds for day in result.days}
    assert spans["2026-01-01"] == 7200
    assert spans["2026-01-02"] == 86400
    assert spans["2026-01-03"] == 7200


def test_null_workload_is_excluded_and_identified() -> None:
    item = record(workload_seconds=None, title="Missing")

    result = bucket_workload([item], UTC)

    assert result.days == ()
    assert result.missing == ({"entry_id": 1, "title": "Missing"},)


def test_zero_workload_contributes_nothing_and_is_counted_separately() -> None:
    item = record(workload_seconds=0)

    result = bucket_workload([item], UTC)

    assert result.days[0].workload_seconds == 0
    assert result.zero_workload_entries == 1
    assert result.missing == ()


def test_timed_span_fallback_is_opt_in() -> None:
    item = record(
        start=epoch(2026, 12, 9, 22),
        end=epoch(2026, 12, 9, 23),
        has_time=True,
        workload_seconds=None,
    )

    assert bucket_workload([item], UTC).missing
    fallback = bucket_workload([item], UTC, workload_source="timed_span")
    assert fallback.days[0].workload_seconds == 3600


def test_dst_day_span_uses_the_real_local_length() -> None:
    start = int(datetime(2026, 3, 8, 0, tzinfo=DENVER).timestamp())
    end = int(datetime(2026, 3, 9, 0, tzinfo=DENVER).timestamp())
    item = record(start=start, end=end, has_time=True, workload_seconds=None)

    result = bucket_workload([item], DENVER)

    assert result.days[0].date == "2026-03-08"
    assert result.days[0].span_seconds == 23 * 3600


def test_invalid_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="due_from"):
        bucket_workload([], UTC, due_from=date(2026, 5, 2), due_to=date(2026, 5, 1))


def test_spread_range_includes_overlapping_entries() -> None:
    item = record(
        start=epoch(2026, 11, 28, 9),
        end=epoch(2026, 12, 2, 9),
        workload_seconds=5 * 3600,
    )

    result = bucket_workload(
        [item], UTC, policy=SPREAD, due_from=date(2026, 12, 1), due_to=date(2026, 12, 2)
    )

    assert [day.date for day in result.days] == ["2026-12-01", "2026-12-02"]
    start_only = bucket_workload(
        [item], UTC, policy=START_DAY, due_from=date(2026, 12, 1), due_to=date(2026, 12, 2)
    )
    assert start_only.days == ()
