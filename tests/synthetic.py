"""Synthetic fixtures for deterministic offline tests.

Builds small xarray datasets, metadata and overview documents that follow the
exact contract produced by ``nwi_processing`` and consumed by ``nwi_api``.
No network calls and no dependency on the live ``data/`` directory.
"""

from __future__ import annotations

import copy
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr
from fastapi.testclient import TestClient

from nwi_core.cadence import cadence_segments, step_intervals_hours
from nwi_core.config import REPO_ROOT, Settings
from nwi_core.db import (
    RUN_FAILED,
    RUN_PUBLISHED,
    RUN_SUPERSEDED,
    Database,
    ForecastProduct,
    ForecastRun,
    init_database,
)
from nwi_core.parameters import ParameterRegistry, get_registry
from nwi_core.provenance import FORECAST_DISCLAIMER
from nwi_core.science import (
    wind_direction_from_components,
    wind_speed_from_components,
)
from nwi_core.storage import LocalStorage
from nwi_core.timeutil import iso_utc

UTC = timezone.utc

GEOGRAPHY_DIR = REPO_ROOT / "datasets" / "geography"
PARAMETER_CONFIG = REPO_ROOT / "datasets" / "parameter-config" / "parameters.json"

# Synthetic regular grid covering all of Nigeria at 1 degree spacing. Coordinates
# are stored ascending (south-to-north, west-to-east) like the processed files.
LATS = np.arange(4.0, 15.0, 1.0)  # 11 points: 4..14 N
LONS = np.arange(3.0, 16.0, 1.0)  # 13 points: 3..15 E
NY, NX = len(LATS), len(LONS)
LAT2D, LON2D = np.meshgrid(LATS, LONS, indexing="ij")

GRID: dict[str, Any] = {
    "type": "regular_latlon",
    "nx": NX,
    "ny": NY,
    "lat_min": float(LATS[0]),
    "lat_max": float(LATS[-1]),
    "lon_min": float(LONS[0]),
    "lon_max": float(LONS[-1]),
    "dlat": 1.0,
    "dlon": 1.0,
    "bbox_centers": [float(LONS[0]), float(LATS[0]), float(LONS[-1]), float(LATS[-1])],
    "extent": [
        float(LONS[0]) - 0.5,
        float(LATS[0]) - 0.5,
        float(LONS[-1]) + 0.5,
        float(LATS[-1]) + 0.5,
    ],
    "resolution_deg": 0.25,
    "orientation": "values rows run north-to-south in API responses",
}

GFS_RUN_ID = "gfs-20261227T12Z"
GFS_INIT = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
ECMWF_RUN_ID = "ecmwf-20261227T06Z"
ECMWF_INIT = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
SUPERSEDED_RUN_ID = "gfs-20261227T06Z"
SUPERSEDED_INIT = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
FAILED_RUN_ID = "gfs-20261220T00Z"
FAILED_INIT = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)

def synthetic_native_steps(model_id: str, horizon_hours: int = 48) -> list[int]:
    """Native step schedule matching providers (48 h legacy default or 168 h)."""
    if horizon_hours <= 0:
        raise ValueError("horizon_hours must be positive")
    if model_id == "gfs":
        if horizon_hours <= 120:
            return list(range(0, horizon_hours + 1, 1))
        return list(range(0, 121, 1)) + list(range(123, horizon_hours + 1, 3))
    if model_id == "ecmwf":
        if horizon_hours <= 144:
            return list(range(0, horizon_hours + 1, 3))
        return list(range(0, 145, 3)) + list(range(150, horizon_hours + 1, 6))
    raise ValueError(f"Unsupported model: {model_id}")


def synthetic_frame_steps(native_steps: list[int]) -> list[int]:
    return [step for step in native_steps if step % 3 == 0]


NATIVE_STEPS: dict[str, list[int]] = {
    "gfs": synthetic_native_steps("gfs", 48),
    "ecmwf": synthetic_native_steps("ecmwf", 48),
}
FRAME_STEPS: list[int] = list(range(0, 49, 3))
CADENCE: dict[str, int] = {"gfs": 1, "ecmwf": 3}
BASE_T: dict[str, float] = {"gfs": 25.0, "ecmwf": 24.0}
PRECIP_PER_INTERVAL: dict[str, float] = {"gfs": 0.5, "ecmwf": 1.2}
PRECIP_PER_HOUR: dict[str, float] = {"gfs": 0.5, "ecmwf": 0.4}
WIND_UV: dict[str, tuple[float, float]] = {"gfs": (3.0, 4.0), "ecmwf": (0.0, 5.0)}

LAYER_VARS = {
    "temperature_2m": "temperature_2m_frame",
    "precipitation_3h": "precipitation_3h_frame",
    "wind_speed_10m": "wind_speed_10m_frame",
    "relative_humidity_2m": "relative_humidity_2m_frame",
}


def _round(value: float, digits: int) -> float:
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def build_artifacts(
    *,
    model_id: str,
    run_id: str,
    init_time: datetime,
    registry: ParameterRegistry,
    processing_version: str,
    add_missing_corner: bool,
    horizon_hours: int = 48,
) -> dict[str, Any]:
    native_steps = synthetic_native_steps(model_id, horizon_hours)
    frames = synthetic_frame_steps(native_steps)
    cadence = CADENCE[model_id]
    intervals = step_intervals_hours(native_steps, base_cadence_hours=cadence)
    n = len(native_steps)
    nf = len(frames)
    u_val, v_val = WIND_UV[model_id]

    u_arr = np.full((n, NY, NX), u_val, dtype=np.float64)
    v_arr = np.full((n, NY, NX), v_val, dtype=np.float64)
    temp = np.empty((n, NY, NX), dtype=np.float64)
    rh = np.empty((n, NY, NX), dtype=np.float64)
    for i, lead in enumerate(native_steps):
        # Linear in latitude and longitude so bilinear interpolation is exact.
        temp[i] = BASE_T[model_id] + (LAT2D - 9.0) + (LON2D - 9.0) + 0.1 * lead
        rh[i] = 60.0 + 2.0 * (LAT2D - 9.0) + 1.0 * (LON2D - 9.0) + 0.2 * lead
    if add_missing_corner:
        # Missing grid cell at lead 3 h, north-east corner (lat 14, lon 15).
        temp[native_steps.index(3), -1, -1] = np.nan

    ws = wind_speed_from_components(u_arr, v_arr)
    wd = wind_direction_from_components(u_arr, v_arr)

    p_int = np.full((n, NY, NX), np.nan, dtype=np.float64)
    for i, lead in enumerate(native_steps):
        if lead == 0:
            continue  # Step 0 has no accumulation interval (missing, not zero).
        p_int[i] = PRECIP_PER_HOUR[model_id] * intervals[i]

    step_index = {step: i for i, step in enumerate(native_steps)}
    temp_f = np.stack([temp[step_index[s]] for s in frames])
    rh_f = np.stack([rh[step_index[s]] for s in frames])
    ws_f = np.stack([ws[step_index[s]] for s in frames])
    wd_f = np.stack([wd[step_index[s]] for s in frames])

    p3_f = np.full((nf, NY, NX), np.nan, dtype=np.float64)
    for fi, lead in enumerate(frames):
        if lead <= 0:
            continue
        window_start = lead - 3
        indices = [
            step_index[step]
            for step in native_steps
            if window_start < step <= lead
        ]
        if not indices:
            continue
        first_index = indices[0]
        if first_index == 0:
            continue
        if (
            native_steps[first_index - 1] != window_start
            or native_steps[indices[-1]] != lead
        ):
            continue  # e.g. ECMWF 6-hourly late frame: no exact 3 h total.
        p3_f[fi] = np.sum(np.stack([p_int[index] for index in indices]), axis=0)

    ds = xr.Dataset(
        data_vars={
            "temperature_2m": (("lead_hour", "lat", "lon"), temp),
            "relative_humidity_2m": (("lead_hour", "lat", "lon"), rh),
            "wind_speed_10m": (("lead_hour", "lat", "lon"), ws),
            "wind_direction_10m": (("lead_hour", "lat", "lon"), wd),
            "wind_u_10m": (("lead_hour", "lat", "lon"), u_arr),
            "wind_v_10m": (("lead_hour", "lat", "lon"), v_arr),
            "precipitation_interval_mm": (("lead_hour", "lat", "lon"), p_int),
            "temperature_2m_frame": (("frame", "lat", "lon"), temp_f),
            "relative_humidity_2m_frame": (("frame", "lat", "lon"), rh_f),
            "wind_speed_10m_frame": (("frame", "lat", "lon"), ws_f),
            "wind_direction_10m_frame": (("frame", "lat", "lon"), wd_f),
            "precipitation_3h_frame": (("frame", "lat", "lon"), p3_f),
        },
        coords={
            "lead_hour": ("lead_hour", np.asarray(native_steps, dtype=np.int64)),
            "frame_lead_hour": ("frame", np.asarray(frames, dtype=np.int64)),
            "lat": ("lat", LATS.copy()),
            "lon": ("lon", LONS.copy()),
        },
        attrs={
            "model_id": model_id,
            "run_id": run_id,
            "init_time": iso_utc(init_time),
            "processing_version": processing_version,
        },
    )

    layer_arrays = {
        "temperature_2m": temp_f,
        "precipitation_3h": p3_f,
        "wind_speed_10m": ws_f,
        "relative_humidity_2m": rh_f,
    }
    layers_meta: dict[str, Any] = {}
    for layer_id in registry.map_layers:
        arr = layer_arrays[layer_id]
        any_mask = np.any(np.isfinite(arr), axis=(1, 2))
        layers_meta[layer_id] = {
            "available_frame_lead_hours": [int(frames[i]) for i in np.flatnonzero(any_mask)],
            "missing_frame_lead_hours": [int(frames[i]) for i in np.flatnonzero(~any_mask)],
            "units": registry.parameter(layer_id)["units"],
        }

    model_meta = registry.model(model_id)
    published_at = init_time + timedelta(hours=3)
    metadata: dict[str, Any] = {
        "run_id": run_id,
        "model_id": model_id,
        "model_name": model_meta["name"],
        "init_time": iso_utc(init_time),
        "published_at": iso_utc(published_at),
        "processing_version": processing_version,
        "provider": {
            "name": model_meta["provider"],
            "licence": model_meta["licence"],
            "attribution": model_meta["attribution"],
        },
        "grid": copy.deepcopy(GRID),
        "native_step_hours": native_steps,
        "native_cadence_segments": cadence_segments(native_steps),
        "frame_step_hours": 3,
        "frame_step_note": (
            "Synthetic fixture frames follow the native 3-hourly-grid schedule; "
            "ECMWF 6-hourly late steps have no exact 3 h precipitation total."
            if model_id == "ecmwf" and horizon_hours > 144
            else "Synthetic fixture frames follow the native 3-hourly-grid schedule."
        ),
        "frame_lead_hours": frames,
        "frame_cadence_segments": cadence_segments(frames),
        "native_interval_hours": cadence,
        "variable_lead_hours": {
            "temperature_2m": native_steps,
            "relative_humidity_2m": native_steps,
            "wind_speed_10m": native_steps,
            "wind_direction_10m": native_steps,
            "precipitation_interval_mm": [s for s in native_steps if s != 0],
            "precipitation_3h": layers_meta["precipitation_3h"]["available_frame_lead_hours"],
        },
        "layers": layers_meta,
        "missing": {
            "temperature_2m": int(np.isnan(temp_f).sum()),
            "relative_humidity_2m": int(np.isnan(rh_f).sum()),
            "wind_speed_10m": int(np.isnan(ws_f).sum()),
            "wind_direction_10m": int(np.isnan(wd_f).sum()),
            "precipitation_3h": int(np.isnan(p3_f).sum()),
            "precipitation_interval_mm": int(np.isnan(p_int).sum()),
            "grid_cells_per_frame": NY * NX,
            "frames": nf,
        },
        "precipitation": {
            "canonical_point_variable": "precipitation_interval_mm",
            "point_interval_hours": cadence,
            "cadence_segments": cadence_segments(native_steps),
            "map_layer_variable": "precipitation_3h",
            "map_interval_hours": 3,
            "step_zero_available": False,
            "note": (
                "Synthetic fixture: precipitation is accumulation over each native step "
                "interval; 3-hour totals are only present where native intervals tile 3 hours."
            ),
        },
        "units": {
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "wind_speed_10m": "m/s",
            "wind_direction_10m": "degrees",
            "precipitation_interval_mm": "mm",
            "precipitation_3h": "mm / 3 h",
        },
        "derived_fields": {
            "wind_speed_10m": "sqrt(u10^2 + v10^2)",
            "wind_direction_10m": "Meteorological direction FROM",
        },
        "default_extraction": {"method": "bilinear"},
        "manifest_uri": f"raw/{model_id}/{run_id}/manifest.json",
        "validation": {
            "status": "passed",
            "checks": ["synthetic fixture"],
            "warnings": [],
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        },
        "forecast_disclaimer": FORECAST_DISCLAIMER,
    }

    national_series: list[dict[str, Any]] = []
    for fi, lead in enumerate(frames):
        valid = init_time + timedelta(hours=lead)
        tvals = temp_f[fi][np.isfinite(temp_f[fi])]
        rhvals = rh_f[fi][np.isfinite(rh_f[fi])]
        wsvals = ws_f[fi][np.isfinite(ws_f[fi])]
        pvals = p3_f[fi][np.isfinite(p3_f[fi])]
        national_series.append(
            {
                "lead_hours": lead,
                "valid_time": iso_utc(valid),
                "total_points": NY * NX,
                "valid_points": int(tvals.size),
                "temperature_mean": _round(tvals.mean(), 1) if tvals.size else None,
                "temperature_min": _round(tvals.min(), 1) if tvals.size else None,
                "temperature_max": _round(tvals.max(), 1) if tvals.size else None,
                "relative_humidity_mean": _round(rhvals.mean(), 1) if rhvals.size else None,
                "wind_speed_mean": _round(wsvals.mean(), 2) if wsvals.size else None,
                "precipitation_3h_max": _round(pvals.max(), 2) if pvals.size else None,
                "precipitation_3h_mean": _round(pvals.mean(), 2) if pvals.size else None,
            }
        )

    states_out: dict[str, Any] = {}
    for code, name, pts in (
        ("NG-LA", "Lagos", 4),
        ("NG-FC", "Federal Capital Territory", 1),
    ):
        series = [
            {
                "lead_hours": entry["lead_hours"],
                "valid_time": entry["valid_time"],
                "valid_points": pts,
                "temperature_mean": entry["temperature_mean"],
                "temperature_min": entry["temperature_min"],
                "temperature_max": entry["temperature_max"],
                "relative_humidity_mean": entry["relative_humidity_mean"],
                "wind_speed_mean": entry["wind_speed_mean"],
                "precipitation_3h_max": entry["precipitation_3h_max"],
            }
            for entry in national_series
        ]
        states_out[code] = {
            "code": code,
            "name": name,
            "land_grid_points": pts,
            "series": series,
        }

    overview = {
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
            "geometry": "Synthetic fixture",
            "aggregation": "Unweighted mean/min/max over synthetic grid points",
            "note": "Forecast-grid statistics, not observations.",
            "total_national_grid_points": NY * NX,
            "zero_point_states": [],
        },
        "national_series": national_series,
        "states": states_out,
    }

    return {
        "dataset": ds,
        "metadata": metadata,
        "overview": overview,
        "native_steps": native_steps,
        "frame_steps": frames,
        "published_at": published_at,
        "layers_meta": layers_meta,
    }


def publish_run(
    *,
    db: Database,
    storage: LocalStorage,
    settings: Settings,
    registry: ParameterRegistry,
    model_id: str,
    run_id: str,
    init_time: datetime,
    status: str = RUN_PUBLISHED,
    add_missing_corner: bool = False,
    horizon_hours: int = 48,
) -> dict[str, Any]:
    artifacts = build_artifacts(
        model_id=model_id,
        run_id=run_id,
        init_time=init_time,
        registry=registry,
        processing_version=settings.processing_version,
        add_missing_corner=add_missing_corner,
        horizon_hours=horizon_hours,
    )
    prefix = f"processed/{model_id}/{run_id}"
    nc_key = f"{prefix}/forecast.nc"
    meta_key = f"{prefix}/metadata.json"
    overview_key = f"{prefix}/overview.json"

    with tempfile.TemporaryDirectory(prefix="nwi-synth-") as tmp_dir:
        nc_path = Path(tmp_dir) / "forecast.nc"
        artifacts["dataset"].to_netcdf(nc_path, engine="scipy", format="NETCDF3_64BIT")
        storage.write_file(nc_key, nc_path)
    storage.write_json(meta_key, artifacts["metadata"])
    storage.write_json(overview_key, artifacts["overview"])

    published_at = artifacts["published_at"]
    with db.session() as session:
        run = ForecastRun(
            id=run_id,
            model_id=model_id,
            init_time=init_time,
            status=status,
            processing_version=settings.processing_version,
            created_at=init_time,
            updated_at=published_at,
            published_at=published_at,
            last_successful_update=published_at,
            lead_hours=max(artifacts["native_steps"]),
            native_steps=artifacts["native_steps"],
            map_steps=artifacts["frame_steps"],
            run_metadata={
                "grid": copy.deepcopy(GRID),
                "native_step_hours": artifacts["native_steps"],
                "native_cadence_segments": cadence_segments(artifacts["native_steps"]),
                "map_step_hours": artifacts["frame_steps"],
                "frame_cadence_segments": cadence_segments(artifacts["frame_steps"]),
                "frame_step_hours": 3,
                "frame_step_note": artifacts["metadata"].get("frame_step_note"),
                "products": {
                    "gridded_dataset": nc_key,
                    "metadata": meta_key,
                    "overview": overview_key,
                },
                "layers": artifacts["layers_meta"],
                "published_at": iso_utc(published_at),
                "processing_version": settings.processing_version,
                "total_raw_bytes": 0,
                "step_count": len(artifacts["native_steps"]),
            },
        )
        session.add(run)
        session.flush()
        for parameter, product_type, key in (
            ("all", "gridded_dataset", nc_key),
            ("run", "metadata", meta_key),
            ("national_states", "overview", overview_key),
        ):
            session.add(
                ForecastProduct(
                    run_id=run_id,
                    parameter=parameter,
                    product_type=product_type,
                    status="PUBLISHED",
                    storage_uri=key,
                    product_metadata={},
                )
            )
        for layer_id in registry.map_layers:
            session.add(
                ForecastProduct(
                    run_id=run_id,
                    parameter=layer_id,
                    product_type="map_layer",
                    status="PUBLISHED",
                    storage_uri=nc_key,
                    units=registry.parameter(layer_id)["units"],
                    product_metadata=artifacts["layers_meta"][layer_id],
                )
            )
    return {
        "artifacts": artifacts,
        "nc_key": nc_key,
        "meta_key": meta_key,
        "overview_key": overview_key,
    }


def add_failed_run(db: Database, settings: Settings) -> None:
    with db.session() as session:
        session.add(
            ForecastRun(
                id=FAILED_RUN_ID,
                model_id="gfs",
                init_time=FAILED_INIT,
                status=RUN_FAILED,
                processing_version=settings.processing_version,
                created_at=FAILED_INIT,
                updated_at=FAILED_INIT,
                error_message="ManifestError: synthetic validation failure",
            )
        )


@dataclass
class SyntheticEnv:
    settings: Settings
    db: Database
    storage: LocalStorage
    registry: ParameterRegistry
    app: Any
    client: TestClient


def build_env(tmp_path, *, horizon_hours: int = 48) -> SyntheticEnv:  # noqa: ANN001 - pytest tmp_path
    from nwi_api.main import create_app

    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=None,
        geography_dir=GEOGRAPHY_DIR,
        parameter_config=PARAMETER_CONFIG,
        processing_version="0.1.0",
        cache_ttl_seconds=60,
    )
    db = init_database(settings)
    storage = LocalStorage(settings.data_path)
    registry = get_registry(settings)

    publish_run(
        db=db,
        storage=storage,
        settings=settings,
        registry=registry,
        model_id="gfs",
        run_id=GFS_RUN_ID,
        init_time=GFS_INIT,
        status=RUN_PUBLISHED,
        add_missing_corner=True,
        horizon_hours=horizon_hours,
    )
    publish_run(
        db=db,
        storage=storage,
        settings=settings,
        registry=registry,
        model_id="ecmwf",
        run_id=ECMWF_RUN_ID,
        init_time=ECMWF_INIT,
        status=RUN_PUBLISHED,
        horizon_hours=horizon_hours,
    )
    publish_run(
        db=db,
        storage=storage,
        settings=settings,
        registry=registry,
        model_id="gfs",
        run_id=SUPERSEDED_RUN_ID,
        init_time=SUPERSEDED_INIT,
        status=RUN_SUPERSEDED,
        horizon_hours=horizon_hours,
    )
    add_failed_run(db, settings)

    app = create_app(settings, db=db, storage=storage)
    client = TestClient(app)
    return SyntheticEnv(
        settings=settings,
        db=db,
        storage=storage,
        registry=registry,
        app=app,
        client=client,
    )
