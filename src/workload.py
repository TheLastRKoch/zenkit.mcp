"""Aggregate entry durations into per-day workload buckets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any


@dataclass(frozen=True)
class WorkloadRecord:
    """One entry's contribution to workload."""

    entry_id: Any
    start: int | None
    end: int | None = None
    duration: int | None = None
    has_time: bool = False


@dataclass(frozen=True)
class WorkloadDay:
    """A single day's summed workload."""

    date: str
    seconds: int
    entry_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "seconds": self.seconds,
            "minutes": round(self.seconds / 60, 2),
            "hours": round(self.seconds / 3600, 2),
            "entry_count": self.entry_count,
        }


@dataclass(frozen=True)
class WorkloadResult:
    """Per-day buckets plus entries that carried no duration."""

    days: tuple[WorkloadDay, ...]
    entries_without_duration: int
    total_seconds: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "days": [day.to_dict() for day in self.days],
            "total_seconds": self.total_seconds,
            "total_hours": round(self.total_seconds / 3600, 2),
            "entries_without_duration": self.entries_without_duration,
        }


def bucket_workload(
    records: list[WorkloadRecord],
    zone: Any,
    *,
    due_from: date | None = None,
    due_to: date | None = None,
) -> WorkloadResult:
    """Sum entry durations per local day, splitting ranges at day boundaries."""
    if due_from and due_to and due_from > due_to:
        raise ValueError("due_from must not be after due_to.")

    seconds_by_day: dict[date, int] = {}
    entries_by_day: dict[date, int] = {}
    entries_without_duration = 0

    for record in records:
        if record.start is None:
            continue

        start = datetime.fromtimestamp(record.start, tz=UTC).astimezone(zone)
        end = (
            datetime.fromtimestamp(record.end, tz=UTC).astimezone(zone)
            if record.end is not None
            else None
        )

        if record.has_time and end is not None and end > start:
            day = start.date()
            while day <= end.date():
                day_start = datetime.combine(day, time.min, tzinfo=zone)
                day_end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
                overlap = min(end.timestamp(), day_end.timestamp()) - max(
                    start.timestamp(), day_start.timestamp()
                )
                if overlap > 0 and _in_range(day, due_from, due_to):
                    seconds_by_day[day] = seconds_by_day.get(day, 0) + int(overlap)
                    entries_by_day[day] = entries_by_day.get(day, 0) + 1
                day += timedelta(days=1)
            continue

        day = start.date()
        if not _in_range(day, due_from, due_to):
            continue
        duration = int(record.duration or 0)
        if duration <= 0:
            entries_without_duration += 1
            continue
        seconds_by_day[day] = seconds_by_day.get(day, 0) + duration
        entries_by_day[day] = entries_by_day.get(day, 0) + 1

    days = tuple(
        WorkloadDay(date=day.isoformat(), seconds=seconds, entry_count=entries_by_day[day])
        for day, seconds in sorted(seconds_by_day.items())
        if seconds > 0
    )
    return WorkloadResult(
        days=days,
        entries_without_duration=entries_without_duration,
        total_seconds=sum(day.seconds for day in days),
    )


def _in_range(day: date, due_from: date | None, due_to: date | None) -> bool:
    if due_from and day < due_from:
        return False
    if due_to and day > due_to:
        return False
    return True
