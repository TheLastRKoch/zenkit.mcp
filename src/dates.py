"""Relative date parsing and time-zone handling for Zenkit date values."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from config import TIMEZONE_ENV_VAR

_FIXED_OFFSET = re.compile(
    r"^(?:UTC|GMT)(?P<sign>[+-])(?P<hours>\d{1,2})(?::?(?P<minutes>\d{2}))?$"
)
_RELATIVE_DATE = re.compile(r"^(?P<sign>[+-])(?P<count>\d+)(?P<unit>[dw])$")
_TIME_OF_DAY = re.compile(r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?$")

RELATIVE_TOKENS = frozenset({"today", "tomorrow", "yesterday", "now"})
ACCEPTED_DATE_FORMS = (
    "'today', 'tomorrow', 'yesterday', 'now', '+3d', '-2w', an ISO date "
    "('2026-12-09'), or an ISO datetime ('2026-12-09T07:00:00')"
)


class DateResolutionError(ValueError):
    """Raised when a date or time zone cannot be resolved."""


@dataclass(frozen=True)
class ResolvedDate:
    """A date resolved to the instants Zenkit stores and to readable forms."""

    date: int
    end: int | None
    has_time: bool
    duration: int
    local_start: str
    local_end: str | None
    utc_start: str
    utc_end: str | None

    def to_dict(self) -> dict[str, Any]:
        """Return the resolved value as a JSON-friendly mapping."""
        return {
            "date": self.date,
            "end": self.end,
            "has_time": self.has_time,
            "duration": self.duration,
            "local": {"start": self.local_start, "end": self.local_end},
            "utc": {"start": self.utc_start, "end": self.utc_end},
        }

    def to_fields(self, column_uuid: str) -> dict[str, Any]:
        """Expand the resolved value into Zenkit's date field keys."""
        return {
            f"{column_uuid}_date": self.date,
            f"{column_uuid}_endDate": self.end,
            f"{column_uuid}_hasTime": self.has_time,
            f"{column_uuid}_duration": self.duration,
        }


def parse_zone(value: str | None, *, default: str | None = None) -> tzinfo:
    """Parse an IANA zone name or a fixed ``UTC±HH:MM``/``GMT±H`` offset."""
    candidate = (value or "").strip() or (default or "").strip() or "UTC"

    fixed = _FIXED_OFFSET.match(candidate)
    if fixed:
        hours = int(fixed.group("hours"))
        minutes = int(fixed.group("minutes") or 0)
        if hours > 14 or minutes > 59:
            raise DateResolutionError(
                f"time zone {candidate!r} is out of range. Use an IANA name such as "
                "'America/Denver' or an offset such as 'UTC-06:00' or 'GMT-6'."
            )
        delta = timedelta(hours=hours, minutes=minutes)
        if fixed.group("sign") == "-":
            delta = -delta
        return timezone(delta, name=candidate)

    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        raise DateResolutionError(
            f"time zone {candidate!r} is not recognized. Use an IANA name such as "
            "'America/Denver' or an offset such as 'UTC-06:00' or 'GMT-6'; set "
            f"{TIMEZONE_ENV_VAR} to choose the default."
        ) from None


def resolve_date(
    value: Any,
    zone: tzinfo,
    *,
    start: Any = None,
    end: Any = None,
    now: datetime | None = None,
) -> ResolvedDate:
    """Resolve a relative token, ISO value, or date into Zenkit's stored shape."""
    current = (now or datetime.now(zone)).astimezone(zone)
    base_date, base_datetime = _base_value(value, zone, current)

    if (start is None) != (end is None):
        raise DateResolutionError("start and end must be supplied together for a timed value.")

    if start is not None and end is not None:
        start_time = _time_of_day(start)
        end_time = _time_of_day(end)
        start_dt = datetime.combine(base_date, start_time, tzinfo=zone)
        end_dt = datetime.combine(base_date, end_time, tzinfo=zone)
        if end_dt <= start_dt:
            raise DateResolutionError(
                f"end ({end!r}) must be after start ({start!r}) for a timed value."
            )
        return _resolved(start_dt, end_dt, zone)

    if base_datetime is not None:
        return _resolved(base_datetime, base_datetime, zone)

    start_dt = datetime.combine(base_date, time.min, tzinfo=zone)
    return _resolved(start_dt, None, zone)


def _base_value(value: Any, zone: tzinfo, current: datetime) -> tuple[date, datetime | None]:
    if isinstance(value, datetime):
        resolved = value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)
        return resolved.date(), resolved
    if isinstance(value, date):
        return value, None
    if not isinstance(value, str):
        raise DateResolutionError(
            f"date value {value!r} is not supported. Use {ACCEPTED_DATE_FORMS}."
        )

    text = value.strip()
    token = text.casefold()
    if token in {"today", "now"}:
        return current.date(), None
    if token == "tomorrow":
        return current.date() + timedelta(days=1), None
    if token == "yesterday":
        return current.date() - timedelta(days=1), None

    relative = _RELATIVE_DATE.match(token)
    if relative:
        count = int(relative.group("count"))
        if relative.group("sign") == "-":
            count = -count
        days = count * 7 if relative.group("unit") == "w" else count
        return current.date() + timedelta(days=days), None

    try:
        if "T" in text or " " in text:
            candidate = text.replace("Z", "+00:00")
            parsed = datetime.fromisoformat(candidate)
            resolved = (
                parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)
            )
            return resolved.date(), resolved
        return date.fromisoformat(text), None
    except ValueError:
        raise DateResolutionError(
            f"date value {value!r} is not recognized. Use {ACCEPTED_DATE_FORMS}."
        ) from None


def _time_of_day(value: Any) -> time:
    if isinstance(value, time):
        return value.replace(tzinfo=None)
    match = _TIME_OF_DAY.match(str(value).strip())
    if not match:
        raise DateResolutionError(
            f"time value {value!r} is not recognized. Use 'HH:MM' or 'HH:MM:SS'."
        )
    return time(
        int(match.group("hour")),
        int(match.group("minute")),
        int(match.group("second") or 0),
    )


def _resolved(start: datetime, end: datetime | None, zone: tzinfo) -> ResolvedDate:
    start = start.replace(microsecond=0)
    if end is None:
        return ResolvedDate(
            date=int(start.timestamp()),
            end=None,
            has_time=False,
            duration=0,
            local_start=start.isoformat(),
            local_end=None,
            utc_start=start.astimezone(UTC).isoformat(),
            utc_end=None,
        )

    end = end.replace(microsecond=0)
    return ResolvedDate(
        date=int(start.timestamp()),
        end=int(end.timestamp()),
        has_time=True,
        duration=max(0, int(end.timestamp() - start.timestamp())),
        local_start=start.isoformat(),
        local_end=end.isoformat(),
        utc_start=start.astimezone(UTC).isoformat(),
        utc_end=end.astimezone(UTC).isoformat(),
    )


def epoch_seconds(value: Any) -> int | None:
    """Return epoch seconds from a raw Zenkit date value, or ``None`` when absent."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, dict):
        return epoch_seconds(value.get("date"))
    if isinstance(value, datetime):
        return int(value.timestamp())
    if isinstance(value, date):
        return int(datetime.combine(value, time.min, tzinfo=UTC).timestamp())
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            pass
        try:
            return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def enrich_date_field(
    raw: Any,
    *,
    zone: tzinfo,
    has_time: Any = None,
    end_raw: Any = None,
    duration_raw: Any = None,
) -> dict[str, Any]:
    """Describe a raw epoch value in local and UTC form without changing it."""
    start_epoch = epoch_seconds(raw)
    if start_epoch is None:
        return {"raw": raw, "local": None, "utc": None, "has_time": None, "duration": None}

    start = datetime.fromtimestamp(start_epoch, tz=UTC).astimezone(zone)
    end_epoch = epoch_seconds(end_raw)
    if end_epoch is None and isinstance(duration_raw, (int, float)) and duration_raw:
        end_epoch = start_epoch + int(duration_raw)

    end = (
        datetime.fromtimestamp(end_epoch, tz=UTC).astimezone(zone)
        if end_epoch is not None
        else None
    )
    flagged = has_time if isinstance(has_time, bool) else end_epoch is not None
    duration = (
        int(duration_raw)
        if isinstance(duration_raw, (int, float))
        else (end_epoch - start_epoch if end_epoch is not None else 0)
    )
    return {
        "raw": start_epoch,
        "local": {
            "start": start.replace(microsecond=0).isoformat(),
            "end": end.isoformat() if end else None,
        },
        "utc": {
            "start": start.astimezone(UTC).replace(microsecond=0).isoformat(),
            "end": end.astimezone(UTC).isoformat() if end else None,
        },
        "has_time": flagged,
        "duration": duration,
    }
