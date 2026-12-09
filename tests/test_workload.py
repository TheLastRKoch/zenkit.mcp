"""Unit tests for workload day bucketing."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from workload import WorkloadRecord, bucket_workload

DENVER = ZoneInfo("America/Denver")


def epoch(*args: int, zone: ZoneInfo | None = None) -> int:
    return int(datetime(*args, tzinfo=zone or UTC).timestamp())


def test_range_task_is_split_across_days() -> None:
    record = WorkloadRecord(
        entry_id=1,
        start=epoch(2026, 1, 1, 22),
        end=epoch(2026, 1, 3, 2),
        duration=28 * 3600,
        has_time=True,
    )

    result = bucket_workload([record], UTC)

    assert [(day.date, day.seconds) for day in result.days] == [
        ("2026-01-01", 7200),
        ("2026-01-02", 86400),
        ("2026-01-03", 7200),
    ]
    assert result.total_seconds == 28 * 3600


def test_dst_day_uses_the_local_day_length() -> None:
    start = int(datetime(2026, 3, 8, 0, tzinfo=DENVER).timestamp())
    end = int(datetime(2026, 3, 9, 0, tzinfo=DENVER).timestamp())

    result = bucket_workload(
        [WorkloadRecord(entry_id=1, start=start, end=end, duration=end - start, has_time=True)],
        DENVER,
    )

    assert len(result.days) == 1
    assert result.days[0].date == "2026-03-08"
    assert result.days[0].seconds == 23 * 3600


def test_date_only_entries_use_their_duration_and_count_missing_ones() -> None:
    with_duration = WorkloadRecord(
        entry_id=1, start=epoch(2026, 4, 1, 12), duration=3600, has_time=False
    )
    without_duration = WorkloadRecord(
        entry_id=2, start=epoch(2026, 4, 1, 13), duration=0, has_time=False
    )

    result = bucket_workload([with_duration, without_duration], UTC)

    assert result.days[0].date == "2026-04-01"
    assert result.days[0].seconds == 3600
    assert result.days[0].entry_count == 1
    assert result.entries_without_duration == 1


def test_invalid_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="due_from"):
        bucket_workload([], UTC, due_from=date(2026, 5, 2), due_to=date(2026, 5, 1))


def test_days_outside_the_range_are_omitted() -> None:
    record = WorkloadRecord(
        entry_id=1,
        start=epoch(2026, 6, 1, 22),
        end=epoch(2026, 6, 3, 2),
        duration=28 * 3600,
        has_time=True,
    )

    result = bucket_workload([record], UTC, due_from=date(2026, 6, 2), due_to=date(2026, 6, 2))

    assert [day.date for day in result.days] == ["2026-06-02"]
