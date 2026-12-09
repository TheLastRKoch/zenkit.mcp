"""Aggregate planned Workload effort into per-day buckets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

START_DAY = "start_day"
SPREAD = "spread"
RANGE_POLICIES = (START_DAY, SPREAD)


@dataclass(frozen=True)
class WorkloadRecord:
    """One entry's workload and calendar span."""

    entry_id: Any
    title: str
    start: int | None
    end: int | None = None
    has_time: bool = False
    workload_seconds: int | None = None


@dataclass(frozen=True)
class WorkloadDay:
    """One local day's workload and span."""

    date: str
    workload_seconds: int
    span_seconds: int
    entry_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "workload_seconds": self.workload_seconds,
            "workload_hours": round(self.workload_seconds / 3600, 2),
            "span_seconds": self.span_seconds,
            "span_hours": round(self.span_seconds / 3600, 2),
            "entry_count": self.entry_count,
            "seconds": self.workload_seconds,
            "hours": round(self.workload_seconds / 3600, 2),
        }


@dataclass(frozen=True)
class WorkloadResult:
    """Per-day buckets plus missing and zero-workload entries."""

    days: tuple[WorkloadDay, ...]
    total_workload_seconds: int
    total_span_seconds: int
    missing: tuple[dict[str, Any], ...]
    zero_workload_entries: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "days": [day.to_dict() for day in self.days],
            "total_workload_seconds": self.total_workload_seconds,
            "total_workload_hours": round(self.total_workload_seconds / 3600, 2),
            "total_span_seconds": self.total_span_seconds,
            "total_span_hours": round(self.total_span_seconds / 3600, 2),
            "total_seconds": self.total_workload_seconds,
            "total_hours": round(self.total_workload_seconds / 3600, 2),
            "entries_without_workload": len(self.missing),
            "missing_workload_entries": list(self.missing),
            "zero_workload_entries": self.zero_workload_entries,
        }


def bucket_workload(
    records: list[WorkloadRecord],
    zone: Any,
    *,
    policy: str = START_DAY,
    due_from: date | None = None,
    due_to: date | None = None,
    workload_source: str = "column",
) -> WorkloadResult:
    """Attribute workload to local days using ``start_day`` or ``spread``."""
    if policy not in RANGE_POLICIES:
        raise ValueError(f"range_policy must be one of {', '.join(RANGE_POLICIES)}.")
    if due_from and due_to and due_from > due_to:
        raise ValueError("due_from must not be after due_to.")

    workload_by_day: dict[date, int] = {}
    span_by_day: dict[date, int] = {}
    entries_by_day: dict[date, int] = {}
    touched_days: set[date] = set()
    missing: list[dict[str, Any]] = []
    zero_workload = 0

    for record in records:
        if record.start is None:
            continue

        start = datetime.fromtimestamp(record.start, tz=UTC).astimezone(zone)
        end = (
            datetime.fromtimestamp(record.end, tz=UTC).astimezone(zone)
            if record.end is not None and record.end >= record.start
            else None
        )
        start_day = start.date()
        end_day = end.date() if end is not None else start_day

        if not _overlaps(start_day, end_day, due_from, due_to, policy):
            continue

        if record.has_time:
            _add_span(span_by_day, start, end, zone, due_from, due_to)

        seconds = record.workload_seconds
        if seconds is None and workload_source == "timed_span" and end is not None:
            seconds = int(end.timestamp() - start.timestamp())
        if seconds is None:
            missing.append({"entry_id": record.entry_id, "title": record.title})
            continue
        if seconds == 0:
            zero_workload += 1
            if policy == START_DAY:
                touched_days.add(start_day)
            else:
                day = start_day
                while day <= end_day:
                    touched_days.add(day)
                    day += timedelta(days=1)
            continue

        for day, share in _attribute(seconds, start_day, end_day, policy):
            if not _day_in_range(day, due_from, due_to):
                continue
            workload_by_day[day] = workload_by_day.get(day, 0) + share
            entries_by_day[day] = entries_by_day.get(day, 0) + 1

    all_days = sorted(set(workload_by_day) | set(span_by_day) | touched_days)
    days = tuple(
        WorkloadDay(
            date=day.isoformat(),
            workload_seconds=workload_by_day.get(day, 0),
            span_seconds=span_by_day.get(day, 0),
            entry_count=entries_by_day.get(day, 0),
        )
        for day in all_days
        if _day_in_range(day, due_from, due_to)
    )
    return WorkloadResult(
        days=days,
        total_workload_seconds=sum(day.workload_seconds for day in days),
        total_span_seconds=sum(day.span_seconds for day in days),
        missing=tuple(missing),
        zero_workload_entries=zero_workload,
    )


def _attribute(seconds: int, start_day: date, end_day: date, policy: str) -> list[tuple[date, int]]:
    if policy == START_DAY or end_day <= start_day:
        return [(start_day, seconds)]
    day_count = (end_day - start_day).days + 1
    share, remainder = divmod(seconds, day_count)
    return [
        (start_day + timedelta(days=index), share + (remainder if index == day_count - 1 else 0))
        for index in range(day_count)
    ]


def _add_span(
    span_by_day: dict[date, int],
    start: datetime,
    end: datetime | None,
    zone: Any,
    due_from: date | None,
    due_to: date | None,
) -> None:
    if end is None or end <= start:
        return
    day = start.date()
    while day <= end.date():
        day_start = datetime.combine(day, time.min, tzinfo=zone)
        day_end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
        overlap = min(end.timestamp(), day_end.timestamp()) - max(
            start.timestamp(), day_start.timestamp()
        )
        if overlap > 0 and _day_in_range(day, due_from, due_to):
            span_by_day[day] = span_by_day.get(day, 0) + int(overlap)
        day += timedelta(days=1)


def _overlaps(
    start_day: date,
    end_day: date,
    due_from: date | None,
    due_to: date | None,
    policy: str,
) -> bool:
    if policy == START_DAY:
        return _day_in_range(start_day, due_from, due_to)
    if due_from and end_day < due_from:
        return False
    if due_to and start_day > due_to:
        return False
    return True


def _day_in_range(day: date, due_from: date | None, due_to: date | None) -> bool:
    if due_from and day < due_from:
        return False
    if due_to and day > due_to:
        return False
    return True
