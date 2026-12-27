"""Validation of downloaded GRIB2 products before processing.

Implements the architecture document's data gate: file integrity, expected
variables, units, grid geometry, initialisation/valid timestamps and forecast
step completeness. A run that fails validation is never published.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Iterator

from nwi_core.config import Settings
from nwi_core.parameters import ParameterRegistry
from nwi_core.provenance import FORECAST_DISCLAIMER
from nwi_core.storage import ObjectStorage
from nwi_core.timeutil import ensure_utc, iso_utc, utcnow

from .base import DownloadedStep
from .grib_utils import GribValidationError, inspect_grib_file, sha256_file

MODEL_EXPECTATIONS = {
    "gfs": {
        "instant": {"2t", "2r", "10u", "10v"},
        "tp_min_step": 1,
        "units": {
            "2t": {"K"},
            "2r": {"%"},
            "10u": {"m s**-1"},
            "10v": {"m s**-1"},
            "tp": {"kg m**-2"},
        },
        "required_levels": {
            "2t": ("heightAboveGround", 2),
            "2r": ("heightAboveGround", 2),
            "10u": ("heightAboveGround", 10),
            "10v": ("heightAboveGround", 10),
            "tp": ("surface", 0),
        },
    },
    "ecmwf": {
        "instant": {"2t", "2d", "10u", "10v"},
        "tp_min_step": 3,
        "units": {
            "2t": {"K"},
            "2d": {"K"},
            "10u": {"m s**-1"},
            "10v": {"m s**-1"},
            "tp": {"m"},
        },
        "required_levels": {
            "2t": ("heightAboveGround", 2),
            "2d": ("heightAboveGround", 2),
            "10u": ("heightAboveGround", 10),
            "10v": ("heightAboveGround", 10),
            "tp": ("surface", 0),
        },
    },
}


class ManifestError(ValueError):
    """Raised when the downloaded products fail the data gate."""


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _grid_covers_window(msg: dict, bbox: tuple[float, float, float, float]) -> bool:
    """Check that a regular lat/lon grid contains the requested bbox.

    Longitudes are handled modulo 360 degrees so both [-180, 180) and
    [0, 360) provider conventions are supported.
    """
    west, south, east, north = bbox
    try:
        nx = int(msg["nx"])
        ny = int(msg["ny"])
        lat_first = float(msg["lat_first"])
        lon_first = float(msg["lon_first"])
        di = float(msg["di"])
        dj = float(msg["dj"])
        j_pos = bool(msg.get("j_scans_positively"))
        i_neg = bool(msg.get("i_scans_negatively"))
    except (KeyError, TypeError, ValueError):
        return False
    if nx <= 0 or ny <= 0 or di <= 0 or dj <= 0:
        return False
    # Latitude coverage: points span [lat_min, lat_max].
    lat_end = lat_first + (ny - 1) * dj * (1 if j_pos else -1)
    lat_min, lat_max = sorted((lat_first, lat_end))
    if not (lat_min <= south + 1e-6 and lat_max >= north - 1e-6):
        return False
    # Longitude coverage.
    if nx * di >= 360.0 - 1e-6:
        return True
    sign = -1 if i_neg else 1
    lons = sorted(((lon_first + sign * i * di) % 360.0) for i in range(nx))
    target_west = west % 360.0
    target_east = east % 360.0
    if target_west <= target_east:
        in_band = [x for x in lons if target_west - 1e-6 <= x <= target_east + 1e-6]
        if not in_band:
            return False
        edges = [target_west] + in_band + [target_east]
        return max(b - a for a, b in zip(edges, edges[1:])) <= di + 1e-6
    # Crosses the 0/360 meridian (not applicable to Nigeria, handled for completeness).
    band = [x for x in lons if x >= target_west - 1e-6 or x <= target_east + 1e-6]
    return bool(band)


def _grid_signature(msg: dict) -> tuple:
    return (
        msg.get("grid_type"),
        msg.get("nx"),
        msg.get("ny"),
        round(float(msg.get("lat_first")), 4) if msg.get("lat_first") is not None else None,
        round(float(msg.get("lon_first")), 4) if msg.get("lon_first") is not None else None,
        round(float(msg.get("lat_last")), 4) if msg.get("lat_last") is not None else None,
        round(float(msg.get("lon_last")), 4) if msg.get("lon_last") is not None else None,
    )


def validate_and_build_manifest(
    *,
    model_id: str,
    init_time: datetime,
    lead_hours: int,
    native_step_hours: list[int],
    map_step_hours: list[int],
    artifacts: list[DownloadedStep],
    settings: Settings,
    registry: ParameterRegistry,
    storage: ObjectStorage,
) -> dict:
    if model_id not in MODEL_EXPECTATIONS:
        raise ManifestError(f"Unsupported model: {model_id}")
    expectations = MODEL_EXPECTATIONS[model_id]
    init_time = ensure_utc(init_time)
    checks: list[str] = []
    warnings: list[str] = []

    expected_steps = list(native_step_hours)
    got_steps = sorted(a.step_hours for a in artifacts)
    if got_steps != expected_steps:
        missing = sorted(set(expected_steps) - set(got_steps))
        extra = sorted(set(got_steps) - set(expected_steps))
        raise ManifestError(
            f"Forecast step set mismatch: missing={missing}, unexpected={extra}"
        )
    checks.append(f"step_completeness: {len(got_steps)} native steps present")

    grid_signatures: set[tuple] = set()
    grid_meta: dict | None = None
    manifest_steps: list[dict] = []

    @contextmanager
    def _materialize(artifact: DownloadedStep) -> Iterator[Path]:
        """Return a locally readable GRIB path for local or remote storage."""
        if artifact.local_path is not None and Path(artifact.local_path).is_file():
            yield Path(artifact.local_path)
            return
        with storage.materialize(artifact.storage_key) as path:
            yield path

    for artifact in sorted(artifacts, key=lambda a: a.step_hours):
        step = artifact.step_hours
        try:
            with _materialize(artifact) as local_path:
                raw_messages = inspect_grib_file(local_path)
                digest = sha256_file(local_path)
        except GribValidationError as exc:
            raise ManifestError(f"Step {step} h: {exc}") from exc

        # Drop exact duplicate messages (GFS publishes APCP twice with identical metadata).
        deduped: "OrderedDict[tuple, dict]" = OrderedDict()
        duplicate_count = 0
        for msg in raw_messages:
            sig = (
                msg.get("short_name"),
                msg.get("type_of_level"),
                msg.get("level"),
                msg.get("step_type"),
                msg.get("step_range"),
                msg.get("units"),
            )
            if sig in deduped:
                duplicate_count += 1
                continue
            deduped[sig] = msg
        if duplicate_count:
            warnings.append(
                f"step {step} h: ignored {duplicate_count} duplicate GRIB message(s) with identical metadata"
            )
        messages = list(deduped.values())
        if not messages:
            raise ManifestError(f"Step {step} h contains no GRIB messages")

        for msg in messages:
            grid_signatures.add(_grid_signature(msg))
            # Timestamp validation: initialisation and valid time must be
            # consistent with the requested cycle and lead time.
            msg_init = _parse_iso(msg.get("init_time"))
            if msg_init != init_time:
                raise ManifestError(
                    f"Step {step} h {msg.get('short_name')}: initialisation time "
                    f"{msg.get('init_time')} does not match cycle {iso_utc(init_time)}"
                )
            msg_valid = _parse_iso(msg.get("valid_time"))
            expected_valid = init_time + timedelta(hours=step)
            if msg_valid != expected_valid:
                raise ManifestError(
                    f"Step {step} h {msg.get('short_name')}: valid time {msg.get('valid_time')} "
                    f"does not match expected {iso_utc(expected_valid)}"
                )
            end_step = msg.get("end_step")
            if end_step is None or float(end_step) != float(step):
                raise ManifestError(
                    f"Step {step} h {msg.get('short_name')}: GRIB endStep {end_step} != {step}"
                )

        by_short = {m["short_name"]: m for m in messages}
        required = set(expectations["instant"])
        if step >= expectations["tp_min_step"]:
            required.add("tp")
        missing = required - set(by_short)
        if missing:
            raise ManifestError(f"Step {step} h is missing required variables: {sorted(missing)}")

        for short_name in sorted(required):
            msg = by_short[short_name]
            units_allowed = expectations["units"][short_name]
            if msg.get("units") not in units_allowed:
                raise ManifestError(
                    f"Step {step} h {short_name}: unexpected units {msg.get('units')!r}; "
                    f"expected one of {sorted(units_allowed)}"
                )
            level_expected = expectations["required_levels"][short_name]
            if (msg.get("type_of_level"), msg.get("level")) != level_expected:
                raise ManifestError(
                    f"Step {step} h {short_name}: level "
                    f"{msg.get('type_of_level')}:{msg.get('level')} != {level_expected}"
                )
            if short_name == "tp" and msg.get("step_type") != "accum":
                raise ManifestError(f"Step {step} h tp: expected accumulation stepType, got {msg.get('step_type')}")

        if grid_signatures and len(grid_signatures) > 1:
            raise ManifestError(
                "Inconsistent grid geometry across GRIB messages/steps; refusing to publish"
            )
        grid_meta = {
            "type": messages[0].get("grid_type"),
            "nx": messages[0].get("nx"),
            "ny": messages[0].get("ny"),
            "lat_first": messages[0].get("lat_first"),
            "lon_first": messages[0].get("lon_first"),
            "lat_last": messages[0].get("lat_last"),
            "lon_last": messages[0].get("lon_last"),
        }

        file_name = (
            artifact.local_path.name
            if artifact.local_path is not None
            else PurePosixPath(artifact.storage_key).name
        )
        manifest_steps.append(
            {
                "step_hours": step,
                "file_name": file_name,
                "storage_key": artifact.storage_key,
                "size_bytes": artifact.size_bytes,
                "sha256": digest,
                "source_urls": artifact.source_urls,
                "messages": messages,
            }
        )

    # Grid geometry sanity: must be regular lat/lon and cover the Nigeria window.
    # Provider longitude conventions differ (GFS subsets use -180..180, ECMWF
    # global files start at 180E and wrap through 360), so derive the covered
    # extent from the grid definition rather than min/max of the end points.
    assert grid_meta is not None
    if grid_meta["type"] != "regular_ll":
        raise ManifestError(f"Unsupported grid type: {grid_meta['type']}")
    sample = next(iter(manifest_steps[0]["messages"]))
    if not _grid_covers_window(sample, settings.bbox):
        raise ManifestError(
            f"Grid lat=[{grid_meta['lat_first']}, {grid_meta['lat_last']}] lon start={grid_meta['lon_first']} "
            f"Nx={grid_meta['nx']} does not cover requested Nigeria window {settings.bbox}"
        )
    checks.append(f"grid: {grid_meta['type']} {grid_meta['nx']}x{grid_meta['ny']} covers Nigeria window")
    checks.append("variables, levels, units and timestamps validated")

    model_meta = registry.model(model_id)
    return {
        "manifest_version": 1,
        "model_id": model_id,
        "run_id": f"{model_id}-{init_time:%Y%m%dT%HZ}",
        "init_time": iso_utc(init_time),
        "created_at": iso_utc(utcnow()),
        "lead_hours": lead_hours,
        "native_step_hours": native_step_hours,
        "map_step_hours": map_step_hours,
        "grid": grid_meta,
        "bbox_requested": list(settings.bbox),
        "provider": {
            "name": model_meta["provider"],
            "model_name": model_meta["name"],
            "licence": model_meta["licence"],
            "attribution": model_meta["attribution"],
            "terms_url": model_meta["terms_url"],
            "access_url": model_meta["access_url"],
            "source_variables": model_meta["source_variables"],
            "notes": model_meta.get("notes"),
        },
        "processing_version": settings.processing_version,
        "steps": manifest_steps,
        "validation": {
            "status": "passed",
            "checks": checks,
            "warnings": warnings,
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        },
    }
