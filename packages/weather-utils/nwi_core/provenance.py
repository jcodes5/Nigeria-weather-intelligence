"""Shared provenance constants, freshness policy and response metadata."""

from __future__ import annotations

from datetime import datetime

from .timeutil import ensure_utc, iso_utc, utcnow

FORECAST_DISCLAIMER = (
    "Forecast values are numerical weather prediction model output, not "
    "observations. Model forecasts carry uncertainty and are not official "
    "meteorological warnings."
)

INDEPENDENCE_DISCLAIMER = (
    "Nigeria Weather Intelligence (NWI) is an independent platform. It is not "
    "affiliated with or endorsed by the Nigerian Meteorological Agency (NiMet) "
    "or any data provider. For official warnings, consult NiMet."
)

ALERTS_STATUS_NOTE = (
    "Official advisory feeds are not integrated in this milestone. No official "
    "warnings are issued or redistributed here."
)


def freshness(init_time: datetime, *, now: datetime | None = None,
              fresh_after_hours: float = 8.0, delayed_after_hours: float = 16.0) -> dict:
    """Classify a run's age relative to the model initialisation time.

    Thresholds are configurable and intentionally generous: ECMWF Open Data
    and GFS cycles are not published at identical times. A run remains visible
    when stale, but must be clearly labelled.
    """
    now = ensure_utc(now or utcnow())
    init = ensure_utc(init_time)
    age_hours = max(0.0, (now - init).total_seconds() / 3600.0)
    if age_hours <= fresh_after_hours:
        status, label = "current", "Current"
    elif age_hours <= delayed_after_hours:
        status, label = "delayed", "Delayed"
    else:
        status, label = "stale", "Stale — older than latest expected cycle"
    return {
        "status": status,
        "label": label,
        "age_hours": round(age_hours, 2),
        "fresh_after_hours": fresh_after_hours,
        "delayed_after_hours": delayed_after_hours,
        "evaluated_at": iso_utc(now),
    }


def lead_hours_between(init_time: datetime, valid_time: datetime) -> float:
    return (ensure_utc(valid_time) - ensure_utc(init_time)).total_seconds() / 3600.0
