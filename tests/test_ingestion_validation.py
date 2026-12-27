from __future__ import annotations

import copy
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import eccodes
import pytest

from nwi_core.config import Settings
from nwi_core.parameters import ParameterRegistry
from nwi_core.storage import LocalStorage
from nwi_core.timeutil import iso_utc
from nwi_ingestion import validation as validation_module
from nwi_ingestion.base import DownloadedStep
from nwi_ingestion.grib_utils import GribValidationError, inspect_grib_file, sha256_file
from nwi_ingestion.validation import (
    ManifestError,
    _grid_covers_window,
    _parse_iso,
    validate_and_build_manifest,
)
from tests.synthetic import GEOGRAPHY_DIR, PARAMETER_CONFIG

INIT = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        database_url=None,
        geography_dir=GEOGRAPHY_DIR,
        parameter_config=PARAMETER_CONFIG,
    )


@pytest.fixture()
def registry() -> ParameterRegistry:
    return ParameterRegistry.from_file(PARAMETER_CONFIG)


def _grid_defaults() -> dict:
    return {
        "grid_type": "regular_ll",
        "nx": 57,
        "ny": 47,
        "lat_first": 15.0,
        "lon_first": 2.0,
        "lat_last": 3.5,
        "lon_last": 16.0,
        "i_scans_negatively": 0,
        "j_scans_positively": 0,
        "di": 0.25,
        "dj": 0.25,
    }


def _message(model_id: str, step: int, short_name: str, **overrides) -> dict:
    defaults = {
        "2t": ("t2", "K", "heightAboveGround", 2, "instant"),
        "2r": ("r2", "%", "heightAboveGround", 2, "instant"),
        "2d": ("d2", "K", "heightAboveGround", 2, "instant"),
        "10u": ("u10", "m s**-1", "heightAboveGround", 10, "instant"),
        "10v": ("v10", "m s**-1", "heightAboveGround", 10, "instant"),
    }
    msg = {
        "name": short_name,
        "init_time": iso_utc(INIT),
        "valid_time": iso_utc(INIT + timedelta(hours=step)),
        "start_step": 0,
        "end_step": step,
        **_grid_defaults(),
    }
    if short_name == "tp":
        units = "kg m**-2" if model_id == "gfs" else "m"
        msg.update(
            {
                "short_name": "tp",
                "units": units,
                "type_of_level": "surface",
                "level": 0,
                "step_type": "accum",
                "step_range": f"0-{step}",
            }
        )
    else:
        short, units, level_type, level, step_type = defaults[short_name]
        msg.update(
            {
                "short_name": short_name,
                "units": units,
                "type_of_level": level_type,
                "level": level,
                "step_type": step_type,
                "step_range": str(step),
            }
        )
    msg.update(overrides)
    return msg


def _step_messages(model_id: str, step: int) -> list[dict]:
    if model_id == "gfs":
        names = ["2t", "2r", "10u", "10v"]
        if step >= 1:
            names.append("tp")
    else:
        names = ["2t", "2d", "10u", "10v"]
        if step >= 3:
            names.append("tp")
    return [_message(model_id, step, n) for n in names]


def _artifact(tmp_path: Path, step: int, content: bytes = b"GRIBdummy7777") -> DownloadedStep:
    path = tmp_path / f"step_{step:03d}.grib2"
    path.write_bytes(content)
    return DownloadedStep(
        step_hours=step,
        storage_key=f"raw/gfs/run/step_{step:03d}.grib2",
        local_path=path,
        source_urls=[f"https://example.invalid/step/{step}"],
        size_bytes=len(content),
        message_metadata=[],
    )


def _run_validation(
    *,
    model_id: str,
    init_time: datetime,
    lead_hours: int,
    native_step_hours: list[int],
    map_step_hours: list[int],
    artifacts: list[DownloadedStep],
    messages_by_step: dict[int, list[dict]],
    settings: Settings,
    registry: ParameterRegistry,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path | None = None,
) -> dict:
    if tmp_path is None:
        tmp_path = artifacts[0].local_path.parent

    def _fake_inspect(path: Path) -> list[dict]:
        for step, msgs in messages_by_step.items():
            if path.name == f"step_{step:03d}.grib2":
                return copy.deepcopy(msgs)
        raise GribValidationError(f"unexpected file {path.name}")

    monkeypatch.setattr(validation_module, "inspect_grib_file", _fake_inspect)
    return validate_and_build_manifest(
        model_id=model_id,
        init_time=init_time,
        lead_hours=lead_hours,
        native_step_hours=native_step_hours,
        map_step_hours=map_step_hours,
        artifacts=artifacts,
        settings=settings,
        registry=registry,
        storage=LocalStorage(tmp_path / "storage"),
    )


def _gfs_success_kwargs(tmp_path: Path) -> dict:
    artifacts = [_artifact(tmp_path, 0), _artifact(tmp_path, 1)]
    messages = {
        0: _step_messages("gfs", 0),
        1: _step_messages("gfs", 1),
    }
    return {
        "model_id": "gfs",
        "init_time": INIT,
        "lead_hours": 1,
        "native_step_hours": [0, 1],
        "map_step_hours": [0],
        "artifacts": artifacts,
        "messages_by_step": messages,
    }


def test_validate_and_build_manifest_success_dedupes_duplicates(
    tmp_path, settings, registry, monkeypatch
) -> None:
    kwargs = _gfs_success_kwargs(tmp_path)
    # GFS publishes APCP twice at some steps with identical metadata; the
    # validator must drop the duplicate and record a warning.
    kwargs["messages_by_step"][1].append(_message("gfs", 1, "tp"))
    manifest = _run_validation(**kwargs, settings=settings, registry=registry, monkeypatch=monkeypatch)
    assert manifest["model_id"] == "gfs"
    assert manifest["run_id"] == "gfs-20261227T12Z"
    assert manifest["init_time"] == "2026-12-27T12:00:00Z"
    assert manifest["lead_hours"] == 1
    assert manifest["native_step_hours"] == [0, 1]
    assert manifest["validation"]["status"] == "passed"
    assert any("ignored 1 duplicate GRIB message" in w for w in manifest["validation"]["warnings"])
    assert len(manifest["steps"]) == 2
    step1 = manifest["steps"][1]
    assert step1["step_hours"] == 1
    assert [m["short_name"] for m in step1["messages"]].count("tp") == 1
    assert step1["sha256"] == hashlib.sha256(b"GRIBdummy7777").hexdigest()
    assert step1["size_bytes"] == len(b"GRIBdummy7777")
    assert step1["source_urls"] == ["https://example.invalid/step/1"]
    # Step 0 has no tp required or present.
    assert "tp" not in {m["short_name"] for m in manifest["steps"][0]["messages"]}
    assert manifest["provider"]["name"] == "NOAA/NCEP"


def test_validate_and_build_manifest_ecmwf_success(
    tmp_path, settings, registry, monkeypatch
) -> None:
    artifacts = [_artifact(tmp_path, 0), _artifact(tmp_path, 3)]
    messages = {
        0: _step_messages("ecmwf", 0),
        3: _step_messages("ecmwf", 3),
    }
    manifest = _run_validation(
        model_id="ecmwf",
        init_time=INIT,
        lead_hours=3,
        native_step_hours=[0, 3],
        map_step_hours=[0, 3],
        artifacts=artifacts,
        messages_by_step=messages,
        settings=settings,
        registry=registry,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    assert manifest["run_id"] == "ecmwf-20261227T12Z"
    assert manifest["validation"]["status"] == "passed"
    assert manifest["validation"]["warnings"] == []
    step3 = manifest["steps"][1]
    tp = next(m for m in step3["messages"] if m["short_name"] == "tp")
    assert tp["units"] == "m"


def test_validate_manifest_materializes_remote_artifacts_without_local_path(
    tmp_path, settings, registry, monkeypatch
) -> None:
    """Validation reads GRIB bytes via ObjectStorage.materialize, not local paths."""
    storage = LocalStorage(tmp_path / "storage")
    artifacts: list[DownloadedStep] = []
    messages: dict[int, list[dict]] = {}
    for step in (0, 1):
        content = f"GRIBremote{step}".encode()
        key = f"raw/gfs/run/step_{step:03d}.grib2"
        storage.write_bytes(key, content)
        artifacts.append(
            DownloadedStep(
                step_hours=step,
                storage_key=key,
                local_path=None,
                source_urls=[f"https://example.invalid/step/{step}"],
                size_bytes=len(content),
            )
        )
        messages[step] = _step_messages("gfs", step)
    monkeypatch.setattr(
        validation_module,
        "inspect_grib_file",
        lambda path: copy.deepcopy(messages[int(path.name[5:8])]),
    )
    manifest = validate_and_build_manifest(
        model_id="gfs",
        init_time=INIT,
        lead_hours=1,
        native_step_hours=[0, 1],
        map_step_hours=[0],
        artifacts=artifacts,
        settings=settings,
        registry=registry,
        storage=storage,
    )
    assert manifest["validation"]["status"] == "passed"
    assert manifest["steps"][1]["sha256"] == hashlib.sha256(b"GRIBremote1").hexdigest()
    assert manifest["steps"][1]["file_name"] == "step_001.grib2"
    assert manifest["steps"][1]["storage_key"] == artifacts[1].storage_key


def test_validation_rejects_unsupported_model(tmp_path, settings, registry, monkeypatch) -> None:
    kwargs = _gfs_success_kwargs(tmp_path)
    kwargs["model_id"] = "icon"
    with pytest.raises(ManifestError, match="Unsupported model"):
        _run_validation(**kwargs, settings=settings, registry=registry, monkeypatch=monkeypatch)


def test_validation_rejects_step_set_mismatch(tmp_path, settings, registry, monkeypatch) -> None:
    kwargs = _gfs_success_kwargs(tmp_path)
    kwargs["artifacts"] = [kwargs["artifacts"][0]]
    with pytest.raises(ManifestError, match="Forecast step set mismatch"):
        _run_validation(**kwargs, settings=settings, registry=registry, monkeypatch=monkeypatch)


def test_validation_wraps_grib_errors_per_step(tmp_path, settings, registry, monkeypatch) -> None:
    kwargs = _gfs_success_kwargs(tmp_path)
    # Remove step 0 messages so the fake inspector raises GribValidationError.
    del kwargs["messages_by_step"][0]
    with pytest.raises(ManifestError, match=r"Step 0 h: unexpected file"):
        _run_validation(**kwargs, settings=settings, registry=registry, monkeypatch=monkeypatch)


def _mutate_step1(mutator) -> list[dict]:
    messages = {0: _step_messages("gfs", 0), 1: _step_messages("gfs", 1)}
    mutator(messages[1])
    return messages[1]


def _replace_msg(messages: list[dict], short_name: str, **changes) -> None:
    for msg in messages:
        if msg["short_name"] == short_name:
            msg.update(changes)
            return
    raise AssertionError(f"{short_name} not found")


def _remove_msg(messages: list[dict], short_name: str) -> None:
    for index, msg in enumerate(messages):
        if msg["short_name"] == short_name:
            del messages[index]
            return
    raise AssertionError(f"{short_name} not found")


@pytest.mark.parametrize(
    ("mutator", "match"),
    [
        (lambda msgs: _remove_msg(msgs, "tp"), "missing required variables"),
        (lambda msgs: _replace_msg(msgs, "2t", units="degC"), "unexpected units"),
        (lambda msgs: _replace_msg(msgs, "2t", level=10), "level"),
        (lambda msgs: _replace_msg(msgs, "10u", type_of_level="surface"), "level"),
        (lambda msgs: _replace_msg(msgs, "2t", valid_time="2026-12-27T14:00:00Z"), "valid time"),
        (lambda msgs: _replace_msg(msgs, "2t", init_time="2026-12-27T06:00:00Z"), "initialisation time"),
        (lambda msgs: _replace_msg(msgs, "2t", end_step=2), "endStep"),
        (lambda msgs: _replace_msg(msgs, "tp", step_type="instant"), "expected accumulation stepType"),
        (lambda msgs: _replace_msg(msgs, "tp", units="mm"), "unexpected units"),
        (lambda msgs: _replace_msg(msgs, "2t", nx=58, lon_last=16.25), "Inconsistent grid geometry"),
        (lambda msgs: [m.update({**_grid_defaults(), "nx": 10, "ny": 10}) for m in msgs], "does not cover requested Nigeria window"),
    ],
)
def test_validation_rejects_bad_messages(
    tmp_path, settings, registry, monkeypatch, mutator, match
) -> None:
    kwargs = _gfs_success_kwargs(tmp_path)
    mutated = _mutate_step1(mutator)
    # Apply the grid mutation to step 0 as well so only the grid check fails.
    if match == "does not cover requested Nigeria window":
        for msg in kwargs["messages_by_step"][0]:
            msg.update({**_grid_defaults(), "nx": 10, "ny": 10})
    kwargs["messages_by_step"][1] = mutated
    with pytest.raises(ManifestError, match=match):
        _run_validation(**kwargs, settings=settings, registry=registry, monkeypatch=monkeypatch)


def test_grid_coverage_helper_supports_0_360_longitudes() -> None:
    bbox = (2.0, 3.5, 16.0, 15.0)
    # NOMADS subset: 2..16 E, 15..3.5 N descending.
    subset = {
        **_grid_defaults(),
        "lat_first": 15.0,
        "lat_last": 3.5,
        "lon_first": 2.0,
        "lon_last": 16.0,
        "nx": 57,
        "ny": 47,
        "di": 0.25,
        "dj": 0.25,
        "j_scans_positively": 0,
        "i_scans_negatively": 0,
    }
    assert _grid_covers_window(subset, bbox) is True
    # ECMWF global grid starting at 180E wraps through 360 to cover Nigeria (2..16E = 362..376).
    global_grid = {
        **_grid_defaults(),
        "nx": 1440,
        "ny": 721,
        "lat_first": 90.0,
        "lat_last": -90.0,
        "lon_first": 180.0,
        "lon_last": 179.75,
        "di": 0.25,
        "dj": 0.25,
        "j_scans_positively": 0,
        "i_scans_negatively": 0,
    }
    assert _grid_covers_window(global_grid, bbox) is True
    # A grid that stops south of Nigeria is rejected.
    too_south = {**subset, "ny": 30, "lat_last": 7.75}
    assert _grid_covers_window(too_south, bbox) is False
    # Missing/non-positive geometry is rejected.
    assert _grid_covers_window({**subset, "nx": 0}, bbox) is False
    assert _grid_covers_window({}, bbox) is False


def test_parse_iso_helper() -> None:
    assert _parse_iso("2026-12-27T12:00:00Z") == INIT
    assert _parse_iso(None) is None


def _write_sample_grib(path: Path) -> None:
    gid = eccodes.codes_grib_new_from_samples("GRIB2")
    try:
        with path.open("wb") as fh:
            eccodes.codes_write(gid, fh)
    finally:
        eccodes.codes_release(gid)


def test_inspect_grib_file_decodes_real_grib2_sample(tmp_path: Path) -> None:
    path = tmp_path / "sample.grib2"
    _write_sample_grib(path)
    messages = inspect_grib_file(path)
    assert len(messages) == 1
    msg = messages[0]
    assert msg["short_name"] == "t"
    assert msg["grid_type"] == "regular_ll"
    assert msg["nx"] == 16 and msg["ny"] == 31
    assert msg["init_time"] is not None and msg["init_time"].endswith("Z")
    assert sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_inspect_grib_file_rejects_invalid_files(tmp_path: Path) -> None:
    with pytest.raises(GribValidationError, match="missing or empty"):
        inspect_grib_file(tmp_path / "does_not_exist.grib2")

    empty = tmp_path / "empty.grib2"
    empty.write_bytes(b"")
    with pytest.raises(GribValidationError, match="missing or empty"):
        inspect_grib_file(empty)

    not_grib = tmp_path / "not.grib2"
    not_grib.write_bytes(b"NOTGRIB7777")
    with pytest.raises(GribValidationError, match="GRIB magic"):
        inspect_grib_file(not_grib)

    truncated = tmp_path / "truncated.grib2"
    truncated.write_bytes(b"GRIB0000")
    with pytest.raises(GribValidationError, match="end-section 7777"):
        inspect_grib_file(truncated)

    garbage = tmp_path / "garbage.grib2"
    garbage.write_bytes(b"GRIBnot-a-real-message-7777")
    with pytest.raises(GribValidationError):
        inspect_grib_file(garbage)
