"""GRIB2 inspection helpers built on ecCodes."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import eccodes


class GribValidationError(ValueError):
    """Raised when a downloaded file is not a valid, complete GRIB2 file."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_datetime(date_value: int | None, time_value: int | None) -> datetime | None:
    if date_value is None or time_value is None:
        return None
    year = date_value // 10000
    month = (date_value // 100) % 100
    day = date_value % 100
    hour = time_value // 100
    minute = time_value % 100
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def _safe_get(gid, key: str):
    try:
        return eccodes.codes_get(gid, key)
    except Exception:
        return None


def inspect_grib_file(path: Path) -> list[dict]:
    """Return one metadata dict per GRIB message, in file order.

    Raises GribValidationError when the file has invalid magic/trailer bytes or
    contains no decodable GRIB messages.
    """
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        raise GribValidationError(f"GRIB file is missing or empty: {path.name}")
    with path.open("rb") as fh:
        head = fh.read(4)
        fh.seek(0)
        if head != b"GRIB":
            raise GribValidationError(f"File does not start with GRIB magic bytes: {path.name}")
        fh.seek(-4, 2)
        tail = fh.read(4)
    if tail != b"7777":
        raise GribValidationError(f"File does not end with GRIB end-section 7777: {path.name}")

    messages: list[dict] = []
    with path.open("rb") as fh:
        while True:
            try:
                gid = eccodes.codes_grib_new_from_file(fh)
            except Exception as exc:
                raise GribValidationError(f"ecCodes failed to decode {path.name}: {exc}") from exc
            if gid is None:
                break
            try:
                data_date = _safe_get(gid, "dataDate")
                data_time = _safe_get(gid, "dataTime")
                validity_date = _safe_get(gid, "validityDate")
                validity_time = _safe_get(gid, "validityTime")
                init_dt = _parse_datetime(data_date, data_time)
                valid_dt = _parse_datetime(validity_date, validity_time)
                step_range = _safe_get(gid, "stepRange")
                msg = {
                    "short_name": _safe_get(gid, "shortName"),
                    "name": _safe_get(gid, "name"),
                    "units": _safe_get(gid, "units"),
                    "param_id": _safe_get(gid, "paramId"),
                    "type_of_level": _safe_get(gid, "typeOfLevel"),
                    "level": _safe_get(gid, "level"),
                    "step_type": _safe_get(gid, "stepType"),
                    "step_range": step_range,
                    "start_step": _safe_get(gid, "startStep"),
                    "end_step": _safe_get(gid, "endStep"),
                    "data_date": data_date,
                    "data_time": data_time,
                    "validity_date": validity_date,
                    "validity_time": validity_time,
                    "init_time": init_dt.isoformat().replace("+00:00", "Z") if init_dt else None,
                    "valid_time": valid_dt.isoformat().replace("+00:00", "Z") if valid_dt else None,
                    "grid_type": _safe_get(gid, "gridType"),
                    "nx": _safe_get(gid, "Nx"),
                    "ny": _safe_get(gid, "Ny"),
                    "number_of_points": _safe_get(gid, "numberOfPoints"),
                    "centre": _safe_get(gid, "centre"),
                    "lat_first": _safe_get(gid, "latitudeOfFirstGridPointInDegrees"),
                    "lon_first": _safe_get(gid, "longitudeOfFirstGridPointInDegrees"),
                    "lat_last": _safe_get(gid, "latitudeOfLastGridPointInDegrees"),
                    "lon_last": _safe_get(gid, "longitudeOfLastGridPointInDegrees"),
                    "i_scans_negatively": _safe_get(gid, "iScansNegatively"),
                    "j_scans_positively": _safe_get(gid, "jScansPositively"),
                    "di": _safe_get(gid, "iDirectionIncrementInDegrees"),
                    "dj": _safe_get(gid, "jDirectionIncrementInDegrees"),
                }
                messages.append(msg)
            finally:
                eccodes.codes_release(gid)
    if not messages:
        raise GribValidationError(f"No GRIB messages decoded from {path.name}")
    return messages
