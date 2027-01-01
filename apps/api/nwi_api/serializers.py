"""Serialization helpers for consistent API payloads."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from nwi_core.cadence import cadence_segments
from nwi_core.config import Settings
from nwi_core.db import ForecastRun, Location, State
from nwi_core.provenance import (
    ALERTS_STATUS_NOTE,
    FORECAST_DISCLAIMER,
    INDEPENDENCE_DISCLAIMER,
    freshness,
)
from nwi_core.timeutil import ensure_utc, iso_utc, utcnow


def data_age_hours(run: ForecastRun, now: datetime) -> float | None:
    ref = run.last_successful_update or run.published_at
    if ref is None:
        return None
    return round(max(0.0, (ensure_utc(now) - ensure_utc(ref)).total_seconds() / 3600.0), 2)


def serialize_run_summary(
    run: ForecastRun,
    settings: Settings,
    *,
    now: datetime | None = None,
    is_latest: bool | None = None,
) -> dict[str, Any]:
    now = ensure_utc(now or utcnow())
    fresh = freshness(
        run.init_time,
        now=now,
        fresh_after_hours=settings.fresh_after_hours,
        delayed_after_hours=settings.delayed_after_hours,
    )
    fresh["data_age_hours"] = data_age_hours(run, now)
    fresh["is_latest_published"] = is_latest
    meta = run.run_metadata or {}
    steps = run.native_steps or []
    init = ensure_utc(run.init_time)
    summary: dict[str, Any] = {
        "run_id": run.id,
        "model_id": run.model_id,
        "model_name": run.model.name if run.model else None,
        "provider": run.model.provider if run.model else None,
        "init_time": iso_utc(init),
        "status": run.status,
        "published_at": iso_utc(run.published_at),
        "last_successful_update": iso_utc(run.last_successful_update),
        "processing_version": run.processing_version,
        "lead_hours": run.lead_hours,
        "native_step_hours": run.native_steps,
        "native_cadence_segments": cadence_segments(run.native_steps or []),
        "native_interval_hours": meta.get("native_interval_hours"),
        "frame_step_hours": meta.get("frame_step_hours", 3),
        "frame_lead_hours": run.map_steps,
        "frame_cadence_segments": cadence_segments(run.map_steps or []),
        "frame_step_note": meta.get("frame_step_note"),
        "valid_from": iso_utc(init + timedelta(hours=min(steps))) if steps else None,
        "valid_to": iso_utc(init + timedelta(hours=max(steps))) if steps else None,
        "freshness": fresh,
        "forecast_disclaimer": FORECAST_DISCLAIMER,
        "independence_disclaimer": INDEPENDENCE_DISCLAIMER,
    }
    if run.status not in ("PUBLISHED", "SUPERSEDED"):
        summary["error_message"] = run.error_message
    if run.status == "EXPIRED":
        summary["expired_at"] = meta.get("expired_at")
    if is_latest is not None and not is_latest and fresh["status"] == "current":
        # Superseded runs keep their own age label; callers may add context.
        pass
    return summary


def serialize_state(state: State) -> dict[str, Any]:
    display = state.name
    if state.code != "NG-FC":
        display = f"{state.name} State"
    return {
        "id": f"state-{state.code.lower()}",
        "kind": "state",
        "code": state.code,
        "name": state.name,
        "display_name": display,
        "capital": state.capital,
        "state_code": state.code,
        "state_name": state.name,
        "lat": state.centroid_lat,
        "lon": state.centroid_lon,
        "centroid": {"lat": state.centroid_lat, "lon": state.centroid_lon},
        "capital_coordinates": {"lat": state.capital_lat, "lon": state.capital_lon},
        "area_sqkm": state.area_sqkm,
        "aliases": state.aliases or [],
        "point_note": "Representative point at the state centroid (inside the state boundary).",
    }


def serialize_location(loc: Location) -> dict[str, Any]:
    state_label = (
        loc.state_name
        if loc.state_name == "Federal Capital Territory"
        else f"{loc.state_name} State"
    )
    return {
        "id": loc.id,
        "kind": loc.type,
        "name": loc.name,
        "display_name": f"{loc.name}, {state_label}",
        "state_code": loc.state_code,
        "state_name": loc.state_name,
        "type": loc.type,
        "is_state_capital": loc.is_state_capital,
        "lat": loc.lat,
        "lon": loc.lon,
        "population": loc.population,
        "aliases": loc.aliases or [],
    }


def common_meta(run: ForecastRun | None = None, settings: Settings | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "forecast_disclaimer": FORECAST_DISCLAIMER,
        "independence_disclaimer": INDEPENDENCE_DISCLAIMER,
    }
    if run is not None and settings is not None:
        meta["run"] = {
            "run_id": run.id,
            "model_id": run.model_id,
            "init_time": iso_utc(run.init_time),
            "status": run.status,
        }
    return meta


__all__ = [
    "ALERTS_STATUS_NOTE",
    "FORECAST_DISCLAIMER",
    "INDEPENDENCE_DISCLAIMER",
    "serialize_run_summary",
    "serialize_state",
    "serialize_location",
    "common_meta",
]
