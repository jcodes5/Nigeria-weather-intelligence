"""National and state-level summary statistics from processed grids.

Statistics are unweighted means/min/max over model grid points that fall
inside each state polygon (Natural Earth, simplified). They are derived from
the forecast grid and are not observations. A state with no grid point inside
its boundary is reported with null values rather than interpolated.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
import shapely
from shapely.geometry import shape

from nwi_core.geography import load_states_geojson
from nwi_core.timeutil import ensure_utc, iso_utc


def _round_or_none(value: float | None, digits: int) -> float | None:
    if value is None or not np.isfinite(value):
        return None
    return round(float(value), digits)


def _masked_stats(values: np.ndarray, mask: np.ndarray) -> dict:
    selected = values[mask]
    finite = selected[np.isfinite(selected)]
    if finite.size == 0:
        return {"count": 0, "mean": None, "min": None, "max": None}
    return {
        "count": int(finite.size),
        "mean": float(np.mean(finite)),
        "min": float(np.min(finite)),
        "max": float(np.max(finite)),
    }


def build_state_masks(lats: np.ndarray, lons: np.ndarray, states_geojson: dict) -> dict[str, np.ndarray]:
    lon2d, lat2d = np.meshgrid(lons, lats)
    masks: dict[str, np.ndarray] = {}
    for feature in states_geojson["features"]:
        code = feature["properties"]["code"]
        geom = shape(feature["geometry"])
        shapely.prepare(geom)
        mask = np.asarray(shapely.contains_xy(geom, lon2d, lat2d), dtype=bool)
        masks[code] = mask
    return masks


def build_overview(
    *,
    model_id: str,
    run_id: str,
    init_time: datetime,
    lats: np.ndarray,
    lons: np.ndarray,
    frame_lead_hours: list[int],
    temperature_c: np.ndarray,
    wind_speed_ms: np.ndarray,
    rh_pct: np.ndarray,
    precipitation_3h_mm: np.ndarray,
    states_geojson: dict,
) -> dict[str, Any]:
    """Compute national and per-state series for every 3-hourly frame."""
    init_time = ensure_utc(init_time)
    masks = build_state_masks(lats, lons, states_geojson)
    state_props = {f["properties"]["code"]: f["properties"] for f in states_geojson["features"]}
    national_mask = np.zeros_like(next(iter(masks.values())), dtype=bool)
    for m in masks.values():
        national_mask |= m

    national_series: list[dict] = []
    state_series: dict[str, list[dict]] = {code: [] for code in masks}

    for fi, lead in enumerate(frame_lead_hours):
        valid_time = iso_utc(init_time + timedelta(hours=lead))
        t2 = _masked_stats(temperature_c[fi], national_mask)
        rh = _masked_stats(rh_pct[fi], national_mask)
        ws = _masked_stats(wind_speed_ms[fi], national_mask)
        p3 = _masked_stats(precipitation_3h_mm[fi], national_mask)
        national_series.append(
            {
                "lead_hours": lead,
                "valid_time": valid_time,
                "total_points": int(national_mask.sum()),
                "valid_points": t2["count"],
                "temperature_mean": _round_or_none(t2["mean"], 1),
                "temperature_min": _round_or_none(t2["min"], 1),
                "temperature_max": _round_or_none(t2["max"], 1),
                "relative_humidity_mean": _round_or_none(rh["mean"], 1),
                "wind_speed_mean": _round_or_none(ws["mean"], 2),
                "precipitation_3h_max": _round_or_none(p3["max"], 2),
                "precipitation_3h_mean": _round_or_none(p3["mean"], 2),
            }
        )
        for code, mask in masks.items():
            st_t = _masked_stats(temperature_c[fi], mask)
            st_rh = _masked_stats(rh_pct[fi], mask)
            st_ws = _masked_stats(wind_speed_ms[fi], mask)
            st_p = _masked_stats(precipitation_3h_mm[fi], mask)
            state_series[code].append(
                {
                    "lead_hours": lead,
                    "valid_time": valid_time,
                    "valid_points": int(mask.sum()),
                    "temperature_mean": _round_or_none(st_t["mean"], 1),
                    "temperature_min": _round_or_none(st_t["min"], 1),
                    "temperature_max": _round_or_none(st_t["max"], 1),
                    "relative_humidity_mean": _round_or_none(st_rh["mean"], 1),
                    "wind_speed_mean": _round_or_none(st_ws["mean"], 2),
                    "precipitation_3h_max": _round_or_none(st_p["max"], 2),
                }
            )

    zero_point_states = []
    states_out: dict[str, dict] = {}
    for code, series in state_series.items():
        props = state_props[code]
        if int(masks[code].sum()) == 0:
            zero_point_states.append(code)
        states_out[code] = {
            "code": code,
            "name": props["name"],
            "land_grid_points": int(masks[code].sum()),
            "series": series,
        }

    return {
        "run_id": run_id,
        "model_id": model_id,
        "init_time": iso_utc(init_time),
        "frame_step_hours": 3,
        "units": {
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "wind_speed_10m": "m/s",
            "precipitation_3h": "mm / 3 h",
        },
        "methodology": {
            "geometry": "Natural Earth v5.1.2 admin-1 states/FCT, simplified to 0.003 degrees (public domain)",
            "aggregation": "Unweighted mean/min/max over 0.25-degree model grid points located inside each polygon; not area-weighted.",
            "note": "Forecast-grid statistics, not observations. States with no grid point inside their boundary report null values.",
            "total_national_grid_points": int(national_mask.sum()),
            "zero_point_states": zero_point_states,
        },
        "national_series": national_series,
        "states": states_out,
    }
