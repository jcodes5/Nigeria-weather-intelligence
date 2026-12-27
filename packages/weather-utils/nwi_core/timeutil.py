"""UTC and local-time helpers.

All internal timestamps are timezone-aware UTC. Nigeria uses West Africa Time
(Africa/Lagos): UTC+1 all year, no daylight saving.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

UTC = timezone.utc
LAGOS_TZ = timezone(timedelta(hours=1), name="WAT")


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_utc(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return ensure_utc(value)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return ensure_utc(datetime.fromisoformat(text))


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return ensure_utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def to_lagos(dt: datetime) -> datetime:
    return ensure_utc(dt).astimezone(LAGOS_TZ)


def lagos_date(dt: datetime) -> date:
    return to_lagos(dt).date()


def format_cycle_id(model_id: str, init_time: datetime) -> str:
    """Stable run identifier, e.g. ``gfs-20261227T06Z``."""
    return f"{model_id}-{ensure_utc(init_time).strftime('%Y%m%dT%HZ')}"


def parse_cycle_id(run_id: str) -> tuple[str, datetime]:
    model_id, stamp = run_id.rsplit("-", 1)
    init = datetime.strptime(stamp, "%Y%m%dT%HZ").replace(tzinfo=UTC)
    return model_id, init
