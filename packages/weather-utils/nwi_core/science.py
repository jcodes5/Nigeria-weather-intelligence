"""Meteorological conversions, derived fields and grid interpolation.

Every conversion here is documented in ``docs/DATA_SOURCES.md`` and covered by
unit tests in ``tests/test_science.py``. Functions preserve NaN/missing values:
they never fill missing inputs with zero.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


class PointOutsideGridError(ValueError):
    """Raised when a requested coordinate lies outside the model grid."""


# ---------------------------------------------------------------------------
# Unit conversions and derived fields
# ---------------------------------------------------------------------------

def kelvin_to_celsius(value: np.ndarray | float) -> np.ndarray | float:
    return value - 273.15


def saturation_vapour_pressure_hpa(temp_c: np.ndarray | float) -> np.ndarray | float:
    """Magnus formula over water (hPa). Valid for typical tropospheric temperatures."""
    return 6.112 * np.exp(17.67 * temp_c / (temp_c + 243.5))


def relative_humidity_from_dewpoint(
    temperature_k: np.ndarray | float, dewpoint_k: np.ndarray | float
) -> np.ndarray:
    """Relative humidity (%) from temperature and dewpoint (both K).

    Magnus formula. Result is clipped to [0, 100] for physical validity; NaN
    inputs propagate to NaN outputs.
    """
    t_c = np.asarray(temperature_k, dtype=np.float64) - 273.15
    td_c = np.asarray(dewpoint_k, dtype=np.float64) - 273.15
    with np.errstate(invalid="ignore", over="ignore"):
        es = saturation_vapour_pressure_hpa(t_c)
        e = saturation_vapour_pressure_hpa(td_c)
        rh = 100.0 * e / es
    rh = np.where(np.isnan(rh), np.nan, np.clip(rh, 0.0, 100.0))
    return rh


def wind_speed_from_components(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    return np.sqrt(u * u + v * v)


def wind_direction_from_components(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Meteorological wind direction (degrees, 0..360): direction wind comes FROM.

    Vector (u, v) points TOWARD where the air is moving. Calm winds (u=v=0)
    have no defined direction and return NaN; NaN inputs also propagate to NaN.
    """
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    direction = (270.0 - np.degrees(np.arctan2(v, u))) % 360.0
    calm = (u == 0) & (v == 0)
    return np.where(np.isnan(u) | np.isnan(v) | calm, np.nan, direction)


def flow_toward_from_direction(direction: np.ndarray | float) -> np.ndarray:
    return (np.asarray(direction, dtype=np.float64) + 180.0) % 360.0


# ---------------------------------------------------------------------------
# Precipitation accumulation semantics
# ---------------------------------------------------------------------------

def interval_precipitation(
    current: np.ndarray,
    current_window_start_step: float,
    current_step: float,
    previous: np.ndarray | None,
    previous_window_start_step: float | None,
    previous_step: float | None,
    cadence_hours: float,
) -> np.ndarray:
    """Derive the accumulation over (current_step - cadence, current_step].

    Providers publish running accumulations with different window semantics:

    * GFS APCP resets at window boundaries (e.g. stepRange 0-3, 0-6, 6-9).
    * ECMWF tp accumulates from step 0 (stepRange 0-3, 0-6, 0-9, ...).

    Given the current cumulative array, its provider window [a, s], and the
    previous step's cumulative array and window (used only when the current
    window starts before the target interval), this returns either the exact
    interval total, or NaN where the interval cannot be derived. Missing
    inputs are never replaced with zero. Small negative differences caused by
    floating-point noise are clamped to 0.
    """
    current = np.asarray(current, dtype=np.float64)
    target_start = current_step - cadence_hours
    if current_window_start_step > target_start + 1e-9:
        # Window is shorter than the requested interval.
        return np.full_like(current, np.nan)
    if abs(current_window_start_step - target_start) <= 1e-9:
        return current.copy()
    # Window starts before the target interval: subtract the accumulation that
    # ended exactly at the target interval start.
    usable_previous = (
        previous is not None
        and previous_step is not None
        and previous_window_start_step is not None
        and abs(previous_step - target_start) <= 1e-9
        and abs(previous_window_start_step - current_window_start_step) <= 1e-9
    )
    if not usable_previous:
        return np.full_like(current, np.nan)
    prev = np.asarray(previous, dtype=np.float64)
    diff = current - prev
    return np.where(np.isnan(diff), np.nan, np.maximum(diff, 0.0))


def sum_intervals(intervals: list[np.ndarray | None], expected: int) -> np.ndarray:
    """Sum required interval arrays; NaN if any required interval is missing."""
    if len(intervals) != expected or any(i is None for i in intervals):
        shape = next((i.shape for i in intervals if i is not None), None)
        if shape is None:
            raise ValueError("Cannot determine output shape without any interval arrays")
        return np.full(shape, np.nan)
    total = np.zeros_like(np.asarray(intervals[0], dtype=np.float64))
    for item in intervals:
        total = total + np.asarray(item, dtype=np.float64)
    return total


# ---------------------------------------------------------------------------
# Point extraction / interpolation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PointSample:
    value: float | None
    method: str
    grid: dict


def _normalize_grid(lats: np.ndarray, lons: np.ndarray):
    lats = np.asarray(lats, dtype=np.float64)
    lons = np.asarray(lons, dtype=np.float64)
    if lats.ndim != 1 or lons.ndim != 1:
        raise ValueError("lat/lon coordinates must be one-dimensional")
    # Ensure ascending order; values must be reordered accordingly by caller helper.
    if lats[0] > lats[-1]:
        lats = lats[::-1]
        lat_flipped = True
    else:
        lat_flipped = False
    if lons[0] > lons[-1]:
        lons = lons[::-1]
        lon_flipped = True
    else:
        lon_flipped = False
    return lats, lons, lat_flipped, lon_flipped


def _check_bounds(lats, lons, lat, lon):
    if not (lats[0] - 1e-9 <= lat <= lats[-1] + 1e-9):
        raise PointOutsideGridError(
            f"Latitude {lat} outside grid range [{lats[0]}, {lats[-1]}]"
        )
    if not (lons[0] - 1e-9 <= lon <= lons[-1] + 1e-9):
        raise PointOutsideGridError(
            f"Longitude {lon} outside grid range [{lons[0]}, {lons[-1]}]"
        )


def nearest_point(
    lats: np.ndarray, lons: np.ndarray, values: np.ndarray, lat: float, lon: float
) -> float | None:
    """Nearest-neighbour sample from a regular lat/lon grid.

    ``values`` must have shape (n_lat, n_lon) aligned with the input lat/lon
    arrays (any latitude orientation is handled).
    """
    raw_lats = np.asarray(lats, dtype=np.float64)
    raw_lons = np.asarray(lons, dtype=np.float64)
    arr = np.asarray(values, dtype=np.float64)
    if arr.shape != (len(raw_lats), len(raw_lons)):
        raise ValueError("values shape must be (len(lats), len(lons))")
    lats_s, lons_s, lat_flip, lon_flip = _normalize_grid(raw_lats, raw_lons)
    if lat_flip:
        arr = arr[::-1, :]
    if lon_flip:
        arr = arr[:, ::-1]
    _check_bounds(lats_s, lons_s, lat, lon)
    i = int(np.argmin(np.abs(lats_s - lat)))
    j = int(np.argmin(np.abs(lons_s - lon)))
    v = float(arr[i, j])
    return None if np.isnan(v) else v


def bilinear_point(
    lats: np.ndarray, lons: np.ndarray, values: np.ndarray, lat: float, lon: float
) -> float | None:
    """Bilinear sample from a regular lat/lon grid.

    Returns None when any of the four surrounding grid points is missing or
    when the point is outside the grid. Partial-corner substitution is never
    used. ``values`` must be shape (len(lats), len(lons)).
    """
    raw_lats = np.asarray(lats, dtype=np.float64)
    raw_lons = np.asarray(lons, dtype=np.float64)
    arr = np.asarray(values, dtype=np.float64)
    if arr.shape != (len(raw_lats), len(raw_lons)):
        raise ValueError("values shape must be (len(lats), len(lons))")
    lats_s, lons_s, lat_flip, lon_flip = _normalize_grid(raw_lats, raw_lons)
    if lat_flip:
        arr = arr[::-1, :]
    if lon_flip:
        arr = arr[:, ::-1]
    _check_bounds(lats_s, lons_s, lat, lon)

    # Clamp to grid extent for exact edge values.
    lat = min(max(lat, lats_s[0]), lats_s[-1])
    lon = min(max(lon, lons_s[0]), lons_s[-1])

    i1 = int(np.searchsorted(lats_s, lat, side="right"))
    i0 = max(i1 - 1, 0)
    i1 = min(i1, len(lats_s) - 1)
    j1 = int(np.searchsorted(lons_s, lon, side="right"))
    j0 = max(j1 - 1, 0)
    j1 = min(j1, len(lons_s) - 1)

    if i0 == i1:
        ty = 0.0
    else:
        ty = (lat - lats_s[i0]) / (lats_s[i1] - lats_s[i0])
    if j0 == j1:
        tx = 0.0
    else:
        tx = (lon - lons_s[j0]) / (lons_s[j1] - lons_s[j0])

    corners = np.array(
        [arr[i0, j0], arr[i0, j1], arr[i1, j0], arr[i1, j1]], dtype=np.float64
    )
    if np.isnan(corners).any():
        return None
    v00, v01, v10, v11 = corners
    top = v00 * (1 - tx) + v01 * tx
    bottom = v10 * (1 - tx) + v11 * tx
    value = top * (1 - ty) + bottom * ty
    return float(value)


def sample_point(
    lats: np.ndarray,
    lons: np.ndarray,
    values: np.ndarray,
    lat: float,
    lon: float,
    method: str,
) -> float | None:
    if method == "nearest":
        return nearest_point(lats, lons, values, lat, lon)
    if method == "bilinear":
        return bilinear_point(lats, lons, values, lat, lon)
    raise ValueError(f"Unsupported interpolation method: {method}")
