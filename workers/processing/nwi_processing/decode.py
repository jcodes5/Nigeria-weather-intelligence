"""Decode provider GRIB2 files into normalized Nigeria-window arrays.

cfgrib exposes provider variables under different names (GFS TMP at 2 m
becomes ``t2m``; ECMWF 2 m dewpoint becomes ``d2m``). This module centralizes
that mapping, enforces units, subsets to the configured Nigeria window and
preserves missing values as NaN.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from pathlib import Path

import cfgrib
import numpy as np

from nwi_core.config import Settings

# Canonical cfgrib variable names for each provider.
CFGRIB_NAMES = {
    "gfs": {
        "temperature_k": "t2m",
        "rh_pct": "r2",
        "dewpoint_k": None,
        "u10": "u10",
        "v10": "v10",
        "tp": "tp",
    },
    "ecmwf": {
        "temperature_k": "t2m",
        "rh_pct": None,
        "dewpoint_k": "d2m",
        "u10": "u10",
        "v10": "v10",
        "tp": "tp",
    },
}

EXPECTED_UNITS = {
    "gfs": {
        "temperature_k": {"K"},
        "rh_pct": {"%"},
        "u10": {"m s**-1"},
        "v10": {"m s**-1"},
        "tp": {"kg m**-2"},
    },
    "ecmwf": {
        "temperature_k": {"K"},
        "dewpoint_k": {"K"},
        "u10": {"m s**-1"},
        "v10": {"m s**-1"},
        "tp": {"m"},
    },
}


class DecodeError(ValueError):
    """Raised when a GRIB file cannot be decoded into the expected fields."""


@dataclass
class DecodedStep:
    step_hours: int
    lats: np.ndarray
    lons: np.ndarray
    temperature_k: np.ndarray
    u10: np.ndarray
    v10: np.ndarray
    rh_pct: np.ndarray | None = None
    dewpoint_k: np.ndarray | None = None
    tp_mm: np.ndarray | None = None
    tp_window_start: float | None = None
    tp_window_end: float | None = None
    units_seen: dict[str, str] = field(default_factory=dict)


def _units_of(da) -> str | None:
    attrs = da.attrs
    return attrs.get("GRIB_units") or attrs.get("units")


def _clean_missing(da) -> np.ndarray:
    values = np.asarray(da.values, dtype=np.float64)
    missing_attr = da.attrs.get("GRIB_missingValue")
    values = np.where(np.isfinite(values), values, np.nan)
    if missing_attr is not None:
        values = np.where(np.isclose(values, float(missing_attr), rtol=0, atol=0), np.nan, values)
    return values


def _extract(datasets, name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, str | None] | None:
    for ds in datasets:
        if name not in ds.data_vars:
            continue
        da = ds[name]
        if set(da.dims) != {"latitude", "longitude"}:
            raise DecodeError(f"Variable {name} has unexpected dimensions {da.dims}")
        da = da.transpose("latitude", "longitude")
        lats = np.asarray(da["latitude"].values, dtype=np.float64)
        lons = np.asarray(da["longitude"].values, dtype=np.float64)
        return _clean_missing(da), lats, lons, _units_of(da)
    return None


def _subset(arr: np.ndarray, lats: np.ndarray, lons: np.ndarray, settings: Settings):
    west, south, east, north = settings.bbox
    lat_mask = (lats >= south - 1e-6) & (lats <= north + 1e-6)
    lon_mask = (lons >= west - 1e-6) & (lons <= east + 1e-6)
    if not lat_mask.any() or not lon_mask.any():
        raise DecodeError(
            f"Decoded grid lat=[{lats.min()}, {lats.max()}], lon=[{lons.min()}, {lons.max()}] "
            f"does not intersect Nigeria window {settings.bbox}"
        )
    sub = arr[np.ix_(lat_mask, lon_mask)]
    sub_lats = lats[lat_mask]
    sub_lons = lons[lon_mask]
    if sub_lats[0] > sub_lats[-1]:
        sub_lats = sub_lats[::-1]
        sub = sub[::-1, :]
    if sub_lons[0] > sub_lons[-1]:
        sub_lons = sub_lons[::-1]
        sub = sub[:, ::-1]
    if not (
        sub_lats[0] <= south + 0.26
        and sub_lats[-1] >= north - 0.26
        and sub_lons[0] <= west + 0.26
        and sub_lons[-1] >= east - 0.26
    ):
        raise DecodeError(
            f"Subset does not cover the requested Nigeria window: lat={sub_lats[[0, -1]]}, "
            f"lon={sub_lons[[0, -1]]}, requested={settings.bbox}"
        )
    return sub, sub_lats, sub_lons


def decode_step(
    path: Path,
    *,
    model_id: str,
    step_hours: int,
    settings: Settings,
    tp_window: tuple[float, float] | None = None,
) -> DecodedStep:
    if model_id not in CFGRIB_NAMES:
        raise DecodeError(f"Unsupported model: {model_id}")
    names = CFGRIB_NAMES[model_id]
    expected_units = EXPECTED_UNITS[model_id]

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            datasets = cfgrib.open_datasets(str(path), backend_kwargs={"indexpath": ""})
    except Exception as exc:
        raise DecodeError(f"cfgrib failed to decode {Path(path).name}: {exc}") from exc

    if not datasets:
        raise DecodeError(f"cfgrib decoded no datasets from {Path(path).name}")

    raw: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, str | None]] = {}
    units_seen: dict[str, str] = {}
    for key, cfgrib_name in names.items():
        if cfgrib_name is None:
            continue
        found = _extract(datasets, cfgrib_name)
        if found is None:
            if key == "tp" and step_hours == 0:
                continue
            raise DecodeError(f"Variable {cfgrib_name} ({key}) missing from {Path(path).name}")
        arr, lats, lons, units = found
        if units not in expected_units[key]:
            raise DecodeError(
                f"Unexpected units for {key} at step {step_hours} h: {units!r}, "
                f"expected {sorted(expected_units[key])}"
            )
        units_seen[key] = units or ""
        raw[key] = _subset(arr, lats, lons, settings)

    # All variables must share the same subset grid.
    ref_lats, ref_lons = raw["temperature_k"][1], raw["temperature_k"][2]
    for key, (arr, lats, lons) in raw.items():
        if arr.shape != raw["temperature_k"][0].shape or not (
            np.allclose(lats, ref_lats) and np.allclose(lons, ref_lons)
        ):
            raise DecodeError(f"Grid mismatch between variables at step {step_hours} h ({key})")

    tp_mm: np.ndarray | None = None
    tp_start = tp_end = None
    if "tp" in raw:
        tp_arr = raw["tp"][0]
        if model_id == "gfs":
            # kg m**-2 is numerically equal to mm.
            tp_mm = tp_arr.copy()
        else:
            # ECMWF tp is published in metres of water equivalent.
            tp_mm = tp_arr * 1000.0
        if tp_window is not None:
            tp_start, tp_end = tp_window
        else:
            tp_end = float(step_hours)

    return DecodedStep(
        step_hours=step_hours,
        lats=ref_lats,
        lons=ref_lons,
        temperature_k=raw["temperature_k"][0],
        rh_pct=raw["rh_pct"][0] if "rh_pct" in raw else None,
        dewpoint_k=raw["dewpoint_k"][0] if "dewpoint_k" in raw else None,
        u10=raw["u10"][0],
        v10=raw["v10"][0],
        tp_mm=tp_mm,
        tp_window_start=tp_start,
        tp_window_end=tp_end,
        units_seen=units_seen,
    )
