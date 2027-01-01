"""Processing pipeline: manifest -> normalized dataset -> overview -> publish."""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from nwi_core.cadence import cadence_segments
from nwi_core.config import Settings, get_settings
from nwi_core.db import (
    JOB_FAILED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    RUN_FAILED,
    RUN_PROCESSING,
    RUN_PUBLISHED,
    RUN_SUPERSEDED,
    Database,
    ForecastProduct,
    ForecastRun,
    ProcessingJob,
    init_database,
)
from nwi_core.geography import load_states_geojson
from nwi_core.parameters import get_registry
from nwi_core.provenance import FORECAST_DISCLAIMER
from nwi_core.science import (
    interval_precipitation,
    kelvin_to_celsius,
    relative_humidity_from_dewpoint,
    wind_direction_from_components,
    wind_speed_from_components,
)
from nwi_core.storage import ObjectStorage, get_storage
from nwi_core.timeutil import ensure_utc, iso_utc, utcnow

from .decode import DecodeError, DecodedStep, decode_step
from .overview import build_overview

NATIVE_INTERVAL_HOURS = {"gfs": 1, "ecmwf": 3}
FRAME_INTERVAL_HOURS = 3


class ProcessingError(RuntimeError):
    pass


def _tp_window_from_manifest(step: dict) -> tuple[float, float] | None:
    """Choose the shortest provider precipitation window for a GFS step.

    GFS files can contain both a short running-window APCP message (e.g.
    120-126 h) and a full-run 0-N h message. The shortest window gives the
    local accumulation that can be differenced against the previous native
    step; picking it deterministically avoids depending on GRIB message order.
    """
    windows: list[tuple[float, float]] = []
    for msg in step.get("messages", []):
        if msg.get("short_name") == "tp":
            start = msg.get("start_step")
            end = msg.get("end_step")
            if start is None or end is None:
                raise ProcessingError(
                    f"Step {step['step_hours']} h tp message lacks startStep/endStep in manifest"
                )
            windows.append((float(start), float(end)))
    if not windows:
        return None
    return min(windows, key=lambda window: (window[1] - window[0], window[0], window[1]))


def _three_hour_accumulation(
    lead: int,
    native_steps: list[int],
    step_to_index: dict[int, int],
    precipitation_interval: np.ndarray,
) -> np.ndarray | None:
    """Return the exact 3 h accumulation ending at ``lead`` when derivable.

    The native accumulation intervals ending in ``(lead - 3, lead]`` must
    exactly tile that 3-hour window. ECMWF 6-hourly native steps after 144 h
    (e.g. 150 h, interval 144-150 h) cannot be split into a 3 h total, so
    ``None`` is returned and the map layer stays missing rather than being
    approximated. Missing point values propagate as NaN.
    """
    if lead <= 0:
        return None
    window_start = lead - 3
    indices = [
        step_to_index[step]
        for step in native_steps
        if window_start < step <= lead
    ]
    if not indices:
        return None
    first_index = indices[0]
    if first_index == 0:
        return None
    if native_steps[first_index - 1] != window_start or native_steps[indices[-1]] != lead:
        return None
    parts = [precipitation_interval[index] for index in indices]
    return np.sum(np.stack(parts, axis=0), axis=0)


def _round_array(arr: np.ndarray, digits: int) -> np.ndarray:
    # Used only for summary metadata; gridded data retains full precision.
    return np.round(arr, digits)


def build_dataset(
    *,
    model_id: str,
    run_id: str,
    init_time: datetime,
    decoded: list[DecodedStep],
    settings: Settings,
    frame_lead_hours: list[int],
) -> tuple[xr.Dataset, dict[str, Any]]:
    """Combine decoded native steps into canonical arrays and one dataset."""
    if not decoded:
        raise ProcessingError("No decoded steps available")
    decoded = sorted(decoded, key=lambda d: d.step_hours)
    ref_lats, ref_lons = decoded[0].lats, decoded[0].lons
    for d in decoded:
        if d.lats.shape != ref_lats.shape or not (
            np.allclose(d.lats, ref_lats) and np.allclose(d.lons, ref_lons)
        ):
            raise ProcessingError(f"Grid mismatch at step {d.step_hours} h")

    native_steps = [d.step_hours for d in decoded]
    cadence = NATIVE_INTERVAL_HOURS[model_id]
    native_segments = cadence_segments(native_steps)
    frame_segments = cadence_segments(frame_lead_hours)
    ny, nx = len(ref_lats), len(ref_lons)
    n_native = len(decoded)

    temperature_c = np.empty((n_native, ny, nx), dtype=np.float64)
    rh_pct = np.empty((n_native, ny, nx), dtype=np.float64)
    u10 = np.empty((n_native, ny, nx), dtype=np.float64)
    v10 = np.empty((n_native, ny, nx), dtype=np.float64)
    precipitation_interval = np.full((n_native, ny, nx), np.nan, dtype=np.float64)

    for i, d in enumerate(decoded):
        temperature_c[i] = kelvin_to_celsius(d.temperature_k)
        if model_id == "gfs":
            if d.rh_pct is None:
                raise ProcessingError(f"GFS step {d.step_hours} h missing 2 m relative humidity")
            rh_pct[i] = d.rh_pct
        else:
            if d.dewpoint_k is None:
                raise ProcessingError(f"ECMWF step {d.step_hours} h missing 2 m dewpoint")
            rh_pct[i] = relative_humidity_from_dewpoint(d.temperature_k, d.dewpoint_k)
        u10[i] = d.u10
        v10[i] = d.v10

        if i > 0 and d.tp_mm is not None:
            # Each native interval uses the actual lead difference to the
            # previous native step (1 h then 3 h for GFS; 3 h then 6 h for
            # ECMWF), never a single cadence for the whole horizon.
            interval_hours = float(native_steps[i] - native_steps[i - 1])
            cur_start = d.tp_window_start if d.tp_window_start is not None else 0.0
            cur_end = d.tp_window_end if d.tp_window_end is not None else float(d.step_hours)
            prev = decoded[i - 1] if decoded[i - 1].tp_mm is not None else None
            precipitation_interval[i] = interval_precipitation(
                d.tp_mm,
                current_window_start_step=cur_start,
                current_step=cur_end,
                previous=prev.tp_mm if prev is not None else None,
                previous_window_start_step=prev.tp_window_start if prev is not None else None,
                previous_step=prev.tp_window_end if prev is not None else None,
                cadence_hours=interval_hours,
            )

    wind_speed = wind_speed_from_components(u10, v10)
    wind_direction = wind_direction_from_components(u10, v10)

    step_to_index = {step: i for i, step in enumerate(native_steps)}
    frame_leads = frame_lead_hours
    n_frames = len(frame_leads)
    p3_frames = np.full((n_frames, ny, nx), np.nan, dtype=np.float64)
    temp_frames = np.empty((n_frames, ny, nx), dtype=np.float64)
    rh_frames = np.empty((n_frames, ny, nx), dtype=np.float64)
    ws_frames = np.empty((n_frames, ny, nx), dtype=np.float64)
    wd_frames = np.empty((n_frames, ny, nx), dtype=np.float64)

    for fi, lead in enumerate(frame_leads):
        if lead not in step_to_index:
            raise ProcessingError(f"Map frame lead {lead} h is not a native step")
        idx = step_to_index[lead]
        temp_frames[fi] = temperature_c[idx]
        rh_frames[fi] = rh_pct[idx]
        ws_frames[fi] = wind_speed[idx]
        wd_frames[fi] = wind_direction[idx]

        p3 = _three_hour_accumulation(
            lead,
            native_steps,
            step_to_index,
            precipitation_interval,
        )
        if p3 is not None:
            p3_frames[fi] = p3

    missing_counts = {
        "temperature_2m": int(np.isnan(temp_frames).sum()),
        "relative_humidity_2m": int(np.isnan(rh_frames).sum()),
        "wind_speed_10m": int(np.isnan(ws_frames).sum()),
        "wind_direction_10m": int(np.isnan(wd_frames).sum()),
        "precipitation_3h": int(np.isnan(p3_frames).sum()),
        "precipitation_interval_mm": int(np.isnan(precipitation_interval).sum()),
        "grid_cells_per_frame": int(ny * nx),
        "frames": int(n_frames),
        "note": "NaN counts in canonical arrays; missing values are preserved, never zero-filled.",
    }

    ds = xr.Dataset(
        data_vars={
            "temperature_2m": (("lead_hour", "lat", "lon"), temperature_c.astype(np.float64)),
            "relative_humidity_2m": (("lead_hour", "lat", "lon"), rh_pct.astype(np.float64)),
            "wind_speed_10m": (("lead_hour", "lat", "lon"), wind_speed.astype(np.float64)),
            "wind_direction_10m": (("lead_hour", "lat", "lon"), wind_direction.astype(np.float64)),
            "wind_u_10m": (("lead_hour", "lat", "lon"), u10.astype(np.float64)),
            "wind_v_10m": (("lead_hour", "lat", "lon"), v10.astype(np.float64)),
            "precipitation_interval_mm": (("lead_hour", "lat", "lon"), precipitation_interval.astype(np.float64)),
            "temperature_2m_frame": (("frame", "lat", "lon"), temp_frames),
            "relative_humidity_2m_frame": (("frame", "lat", "lon"), rh_frames),
            "wind_speed_10m_frame": (("frame", "lat", "lon"), ws_frames),
            "wind_direction_10m_frame": (("frame", "lat", "lon"), wd_frames),
            "precipitation_3h_frame": (("frame", "lat", "lon"), p3_frames),
        },
        coords={
            "lead_hour": ("lead_hour", np.asarray(native_steps, dtype=np.int64)),
            "frame_lead_hour": ("frame", np.asarray(frame_leads, dtype=np.int64)),
            "lat": ("lat", ref_lats.astype(np.float64)),
            "lon": ("lon", ref_lons.astype(np.float64)),
        },
        attrs={
            "model_id": model_id,
            "run_id": run_id,
            "init_time": iso_utc(init_time),
            "processing_version": settings.processing_version,
            "units": json.dumps(
                {
                    "temperature_2m": "°C",
                    "relative_humidity_2m": "%",
                    "wind_speed_10m": "m/s",
                    "wind_direction_10m": "degrees",
                    "precipitation_interval_mm": "mm",
                    "precipitation_3h_frame": "mm / 3 h",
                },
                ensure_ascii=False,
            ),
            "native_interval_hours": str(cadence),
            "native_cadence_segments": json.dumps(native_segments),
            "map_interval_hours": str(FRAME_INTERVAL_HOURS),
            "frame_cadence_segments": json.dumps(frame_segments),
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        },
    )
    ds = ds.assign_coords(frame_valid_hour=("frame", np.asarray(frame_leads, dtype=np.int64)))

    grids = {
        "lat": ref_lats,
        "lon": ref_lons,
        "ny": ny,
        "nx": nx,
        "frames": {
            "lead_hours": frame_leads,
            "temperature_2m": temp_frames,
            "relative_humidity_2m": rh_frames,
            "wind_speed_10m": ws_frames,
            "wind_direction_10m": wd_frames,
            "precipitation_3h": p3_frames,
        },
        "missing_counts": missing_counts,
        "native_steps": native_steps,
    }
    return ds, grids


def _availability(frames_arr: np.ndarray) -> tuple[list[int], list[int]]:
    """Return frame indices with any finite value vs entirely missing."""
    has_any = np.any(np.isfinite(frames_arr), axis=(1, 2))
    return (
        [int(i) for i in np.flatnonzero(has_any)],
        [int(i) for i in np.flatnonzero(~has_any)],
    )


def process_run(
    run_id: str,
    *,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    attempt: int = 1,
    log=print,
) -> dict[str, Any]:
    settings = settings or get_settings()
    storage = storage or get_storage(settings)
    db = db or init_database(settings)
    registry = get_registry(settings)

    with db.session() as session:
        run = session.get(ForecastRun, run_id)
        if run is None:
            raise ProcessingError(f"Forecast run not found: {run_id}")
        model_id = run.model_id
        init_time = ensure_utc(run.init_time)
        manifest_uri = (run.run_metadata or {}).get("manifest_uri") or f"raw/{model_id}/{run_id}/manifest.json"
        if run.status == RUN_PUBLISHED:
            snapshot = {
                "status": run.status,
                "published_at": run.published_at,
                "last_successful_update": run.last_successful_update,
                "error_message": run.error_message,
                "lead_hours": run.lead_hours,
                "native_steps": run.native_steps,
                "map_steps": run.map_steps,
                "run_metadata": run.run_metadata,
            }
        else:
            snapshot = None
        job = ProcessingJob(
            id=uuid.uuid4().hex,
            job_type="process",
            run_id=run_id,
            model_id=model_id,
            state=JOB_RUNNING,
            attempts=attempt,
            started_at=utcnow(),
            input_json={
                "run_id": run_id,
                "processing_version": settings.processing_version,
                "attempt": attempt,
            },
        )
        session.add(job)
        job_id = job.id
        run.status = RUN_PROCESSING
        run.updated_at = utcnow()
        run.error_message = None

    try:
        manifest = storage.read_json(manifest_uri)
        model_meta = registry.model(model_id)
        steps_manifest = sorted(manifest["steps"], key=lambda s: s["step_hours"])
        native_steps = [int(s["step_hours"]) for s in steps_manifest]
        frame_leads = [int(s) for s in manifest["map_step_hours"]]
        native_segments = cadence_segments(native_steps)
        frame_segments = cadence_segments(frame_leads)

        decoded: list[DecodedStep] = []
        for entry in steps_manifest:
            step = int(entry["step_hours"])
            window = _tp_window_from_manifest(entry)
            with storage.materialize(entry["storage_key"]) as grib_path:
                decoded.append(
                    decode_step(
                        grib_path,
                        model_id=model_id,
                        step_hours=step,
                        settings=settings,
                        tp_window=window,
                    )
                )
            if step == 0 or step == native_steps[-1] or step % 12 == 0:
                log(f"[{model_id} {run_id}] decoded step {step:03d} h")

        ds, grids = build_dataset(
            model_id=model_id,
            run_id=run_id,
            init_time=init_time,
            decoded=decoded,
            settings=settings,
            frame_lead_hours=frame_leads,
        )

        # Build overview from the 3-hourly frames.
        states_geojson = load_states_geojson(settings)
        frames = grids["frames"]
        overview = build_overview(
            model_id=model_id,
            run_id=run_id,
            init_time=init_time,
            lats=grids["lat"],
            lons=grids["lon"],
            frame_lead_hours=frame_leads,
            temperature_c=frames["temperature_2m"],
            wind_speed_ms=frames["wind_speed_10m"],
            rh_pct=frames["relative_humidity_2m"],
            precipitation_3h_mm=frames["precipitation_3h"],
            states_geojson=states_geojson,
        )

        # Layer availability metadata.
        layer_arrays = {
            "temperature_2m": frames["temperature_2m"],
            "precipitation_3h": frames["precipitation_3h"],
            "wind_speed_10m": frames["wind_speed_10m"],
            "relative_humidity_2m": frames["relative_humidity_2m"],
        }
        layers_meta: dict[str, Any] = {}
        for layer_id in registry.map_layers:
            arr = layer_arrays[layer_id]
            any_idx, none_idx = _availability(arr)
            layers_meta[layer_id] = {
                "available_frame_lead_hours": [frame_leads[i] for i in any_idx],
                "missing_frame_lead_hours": [frame_leads[i] for i in none_idx],
                "units": registry.parameter(layer_id)["units"],
            }

        lat = grids["lat"]
        lon = grids["lon"]
        dlat = float(lat[1] - lat[0])
        dlon = float(lon[1] - lon[0])
        published_at = utcnow()

        metadata = {
            "run_id": run_id,
            "model_id": model_id,
            "model_name": model_meta["name"],
            "init_time": iso_utc(init_time),
            "published_at": iso_utc(published_at),
            "processing_version": settings.processing_version,
            "provider": manifest["provider"],
            "grid": {
                "type": "regular_latlon",
                "nx": grids["nx"],
                "ny": grids["ny"],
                "lat_min": float(lat[0]),
                "lat_max": float(lat[-1]),
                "lon_min": float(lon[0]),
                "lon_max": float(lon[-1]),
                "dlat": dlat,
                "dlon": dlon,
                "bbox_centers": [float(lon[0]), float(lat[0]), float(lon[-1]), float(lat[-1])],
                # Image overlay extent expanded by half a grid cell so pixel
                # centres align with grid-point coordinates.
                "extent": [float(lon[0] - dlon / 2), float(lat[0] - dlat / 2), float(lon[-1] + dlon / 2), float(lat[-1] + dlat / 2)],
                "resolution_deg": float(model_meta["resolution_deg"]),
                "orientation": "values rows run north-to-south in API responses",
            },
            "native_step_hours": native_steps,
            "frame_step_hours": FRAME_INTERVAL_HOURS,
            "frame_step_note": (
                "Map frames are the native steps on the 3-hourly grid. "
                + (
                    "ECMWF steps after 144 h are 6-hourly and remain frames, but "
                    "precipitation_3h is unavailable there because a 6-hour accumulation "
                    "cannot be split into an exact 3-hour total."
                    if model_id == "ecmwf"
                    else "GFS frames are 3-hourly map frames through the requested horizon."
                )
            ),
            "frame_lead_hours": frame_leads,
            "frame_cadence_segments": frame_segments,
            "native_interval_hours": NATIVE_INTERVAL_HOURS[model_id],
            "native_cadence_segments": native_segments,
            "variable_lead_hours": {
                "temperature_2m": native_steps,
                "relative_humidity_2m": native_steps,
                "wind_speed_10m": native_steps,
                "wind_direction_10m": native_steps,
                "precipitation_interval_mm": [
                    s for s, d in zip(native_steps, decoded) if d.tp_mm is not None
                ],
                "precipitation_3h": layers_meta["precipitation_3h"]["available_frame_lead_hours"],
            },
            "layers": layers_meta,
            "missing": grids["missing_counts"],
            "precipitation": {
                "canonical_point_variable": "precipitation_interval_mm",
                "point_interval_hours": NATIVE_INTERVAL_HOURS[model_id],
                "point_interval_hours_note": (
                    "Base/finest native cadence. Each hourly entry carries its own "
                    "interval_hours; cadence changes over the horizon (GFS at 120 h, "
                    "ECMWF at 144 h)."
                ),
                "cadence_segments": native_segments,
                "map_layer_variable": "precipitation_3h",
                "map_interval_hours": FRAME_INTERVAL_HOURS,
                "step_zero_available": False,
                "note": (
                    "ECMWF tp accumulates from forecast step 0; interval totals are derived by "
                    "subtracting consecutive cumulative values over the native step interval "
                    "(3 h through 144 h, then 6 h). GFS APCP is accumulated over provider "
                    "windows; interval totals are derived by subtracting consecutive running "
                    "accumulations where needed over the native step interval (1 h through "
                    "120 h, then 3 h). 3-hour map totals are shown only where native intervals "
                    "tile a 3-hour window exactly; ECMWF 6-hourly steps after 144 h have no "
                    "3-hour total and are left missing, never approximated. Precipitation is "
                    "accumulation, not rate or probability."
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
                "relative_humidity_2m": (
                    "GFS: direct 2r field. ECMWF: derived from 2t and 2d via Magnus formula."
                ),
                "wind_speed_10m": "sqrt(u10^2 + v10^2)",
                "wind_direction_10m": "Meteorological direction FROM: (270 - atan2(v, u) * 180/pi) mod 360",
            },
            "default_extraction": {"method": "bilinear", "note": "Nearest or bilinear point extraction; method recorded per response."},
            "manifest_uri": manifest_uri,
            "validation": manifest.get("validation"),
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        }

        processed_prefix = f"processed/{model_id}/{run_id}"
        nc_key = f"{processed_prefix}/forecast.nc"
        metadata_key = f"{processed_prefix}/metadata.json"
        overview_key = f"{processed_prefix}/overview.json"

        # Write files: NetCDF is produced in a local temporary file and then
        # uploaded through the storage abstraction (atomic local replace, or
        # Blob overwrite-on-complete) so this works for local and Azure backends.
        with tempfile.TemporaryDirectory(prefix="nwi-nc-") as tmp_dir:
            tmp_path = Path(tmp_dir) / "forecast.nc"
            ds.to_netcdf(tmp_path, engine="scipy", format="NETCDF3_64BIT")
            storage.write_file(nc_key, tmp_path)
        storage.write_json(metadata_key, metadata)
        storage.write_json(overview_key, overview)

        with db.session() as session:
            run = session.get(ForecastRun, run_id)
            assert run is not None
            run.status = RUN_PUBLISHED
            run.published_at = published_at
            run.last_successful_update = published_at
            run.updated_at = published_at
            run.error_message = None
            run.lead_hours = max(native_steps)
            run.native_steps = native_steps
            run.map_steps = frame_leads
            run.run_metadata = {
                "grid": metadata["grid"],
                "provider": manifest["provider"],
                "manifest_uri": manifest_uri,
                "validation": manifest.get("validation"),
                "native_step_hours": native_steps,
                "map_step_hours": frame_leads,
                "total_raw_bytes": sum(s["size_bytes"] for s in manifest["steps"]),
                "step_count": len(manifest["steps"]),
                "products": {
                    "gridded_dataset": nc_key,
                    "metadata": metadata_key,
                    "overview": overview_key,
                },
                "layers": layers_meta,
                "missing": grids["missing_counts"],
                "published_at": iso_utc(published_at),
                "processing_version": settings.processing_version,
            }

            # Per-product tracking (idempotent upsert by run/type/parameter).
            def upsert_product(parameter: str, product_type: str, uri: str, units: str | None,
                               meta: dict | None = None) -> None:
                existing = (
                    session.query(ForecastProduct)
                    .filter_by(run_id=run_id, product_type=product_type, parameter=parameter)
                    .one_or_none()
                )
                if existing is None:
                    session.add(
                        ForecastProduct(
                            run_id=run_id,
                            parameter=parameter,
                            product_type=product_type,
                            status="PUBLISHED",
                            storage_uri=uri,
                            units=units,
                            product_metadata=meta or {},
                        )
                    )
                else:
                    existing.status = "PUBLISHED"
                    existing.storage_uri = uri
                    existing.units = units
                    existing.product_metadata = meta or {}

            upsert_product(
                "all", "gridded_dataset", nc_key, None,
                {"variables": list(ds.data_vars), "native_steps": native_steps, "frame_steps": frame_leads},
            )
            upsert_product("run", "metadata", metadata_key, None, {"processing_version": settings.processing_version})
            upsert_product("national_states", "overview", overview_key, None, {"frames": frame_leads})
            for layer_id in registry.map_layers:
                upsert_product(
                    layer_id, "map_layer", nc_key, registry.parameter(layer_id)["units"],
                    layers_meta[layer_id],
                )

            # Supersede older published cycles for this model.
            older = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.id != run_id,
                    ForecastRun.status == RUN_PUBLISHED,
                )
                .all()
            )
            for old in older:
                old.status = RUN_SUPERSEDED
                old.updated_at = published_at

            job = session.get(ProcessingJob, job_id)
            if job:
                job.state = JOB_SUCCEEDED
                job.finished_at = published_at
                job.error = None

        log(
            f"[{model_id} {run_id}] published: {grids['nx']}x{grids['ny']} grid, "
            f"{len(native_steps)} native steps, {len(frame_leads)} frames"
        )
        return {
            "status": "published",
            "run_id": run_id,
            "model_id": model_id,
            "init_time": iso_utc(init_time),
            "job_id": job_id,
            "attempt": attempt,
            "grid": {"nx": grids["nx"], "ny": grids["ny"]},
            "native_steps": len(native_steps),
            "frames": len(frame_leads),
            "missing": grids["missing_counts"],
            "products": {"gridded_dataset": nc_key, "metadata": metadata_key, "overview": overview_key},
        }
    except Exception as exc:
        error_text = f"{type(exc).__name__}: {exc}"
        log(f"[{run_id}] processing FAILED: {error_text}")
        with db.session() as session:
            run = session.get(ForecastRun, run_id)
            if run is not None:
                if snapshot is not None:
                    for key, value in snapshot.items():
                        setattr(run, key, value)
                else:
                    run.status = RUN_FAILED
                    run.error_message = error_text[:2000]
                run.updated_at = utcnow()
            job = session.get(ProcessingJob, job_id)
            if job:
                job.state = JOB_FAILED
                job.finished_at = utcnow()
                job.error = error_text[:2000]
        return {
            "status": "failed",
            "run_id": run_id,
            "model_id": model_id,
            "init_time": iso_utc(init_time),
            "job_id": job_id,
            "attempt": attempt,
            "error": error_text,
        }
