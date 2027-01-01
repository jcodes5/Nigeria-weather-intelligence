"""Seven-day horizon, variable native cadence and honest missing-data semantics."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from nwi_core.cadence import (
    cadence_for_lead,
    cadence_segments,
    expected_steps_for_window,
    step_intervals_hours,
)
from nwi_core.config import REPO_ROOT, Settings
from nwi_core.db import ForecastRun, init_database
from nwi_core.provenance import FORECAST_DISCLAIMER
from nwi_core.storage import LocalStorage
from nwi_ingestion.ecmwf import ECMWF_STEP_HOURS, ecmwf_planned_steps
from nwi_ingestion.gfs import gfs_planned_steps
from nwi_ingestion.pipeline import map_steps_for_model, native_steps_for_model
from nwi_processing.decode import DecodedStep
from nwi_processing.pipeline import (
    _three_hour_accumulation,
    _tp_window_from_manifest,
    build_dataset,
    process_run,
)
from tests.synthetic import (
    LATS,
    LONS,
    NX,
    NY,
    SyntheticEnv,
    build_env,
)

UTC = timezone.utc
PREFIX = "/api/v1"


def _ok(response, status: int = 200):  # noqa: ANN001, ANN202
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"data", "meta"}
    return body["data"]


def test_gfs_and_ecmwf_native_steps_for_seven_days() -> None:
    gfs = gfs_planned_steps(168)
    assert len(gfs) == 137
    assert gfs[:121] == list(range(0, 121))
    assert gfs[121:] == list(range(123, 169, 3))
    assert 121 not in gfs and 122 not in gfs
    assert gfs_planned_steps(48) == list(range(0, 49))
    with pytest.raises(ValueError):
        gfs_planned_steps(121)
    with pytest.raises(ValueError):
        gfs_planned_steps(385)

    ecmwf = ecmwf_planned_steps(168)
    assert len(ecmwf) == 53
    assert ecmwf[:49] == list(range(0, 145, 3))
    assert ecmwf[49:] == [150, 156, 162, 168]
    assert 147 not in ecmwf and 153 not in ecmwf
    assert ecmwf_planned_steps(48) == list(range(0, 49, 3))
    assert ECMWF_STEP_HOURS == 3
    with pytest.raises(ValueError):
        ecmwf_planned_steps(145)
    with pytest.raises(ValueError):
        ecmwf_planned_steps(169)


def test_map_frames_use_native_transition_steps() -> None:
    assert map_steps_for_model("gfs", 168) == list(range(0, 169, 3))
    assert len(map_steps_for_model("gfs", 168)) == 57
    ecmwf_frames = map_steps_for_model("ecmwf", 168)
    assert len(ecmwf_frames) == 53
    assert ecmwf_frames[:49] == list(range(0, 145, 3))
    assert ecmwf_frames[49:] == [150, 156, 162, 168]
    assert native_steps_for_model("gfs", 168)[-1] == 168
    assert native_steps_for_model("ecmwf", 168)[-1] == 168


def test_cadence_helpers_describe_mixed_schedules() -> None:
    gfs = gfs_planned_steps(168)
    ecmwf = ecmwf_planned_steps(168)
    assert cadence_segments(gfs) == [
        {"start_lead_hours": 0, "end_lead_hours": 120, "interval_hours": 1},
        {"start_lead_hours": 120, "end_lead_hours": 168, "interval_hours": 3},
    ]
    assert cadence_segments(ecmwf) == [
        {"start_lead_hours": 0, "end_lead_hours": 144, "interval_hours": 3},
        {"start_lead_hours": 144, "end_lead_hours": 168, "interval_hours": 6},
    ]
    gfs_segments = cadence_segments(gfs)
    assert cadence_for_lead(gfs_segments, 120) == 1
    assert cadence_for_lead(gfs_segments, 121) == 3
    assert cadence_for_lead(gfs_segments, 250) == 3

    intervals = step_intervals_hours(gfs, base_cadence_hours=1)
    assert len(intervals) == len(gfs)
    assert intervals[gfs.index(120)] == 1
    assert intervals[gfs.index(123)] == 3
    assert intervals[gfs.index(168)] == 3

    init = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    # A full winter WAT day (00:00-24:00 WAT = 23:00-23:00 UTC).
    day_start = datetime(2026, 12, 27, 23, 0, tzinfo=UTC)
    day_end = day_start + timedelta(hours=24)
    assert expected_steps_for_window(gfs[:121], init, day_start, day_end) == 24
    assert expected_steps_for_window(gfs, init, day_start, day_end) == 24
    # 3-hourly day after the GFS transition has 8 expected samples.
    later_start = init + timedelta(hours=144)
    # Window aligned to the model 3-hourly grid: 24 h contains 8 3-hourly samples.
    assert expected_steps_for_window(gfs, init, later_start, later_start + timedelta(hours=24)) == 8
    # ECMWF 3-hourly full day has 8 samples; 6-hourly late day has 4.
    init06 = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
    assert expected_steps_for_window(ecmwf, init06, day_start, day_end) == 8
    late_start = init06 + timedelta(hours=150)
    assert expected_steps_for_window(ecmwf, init06, late_start, late_start + timedelta(hours=24)) == 4


def test_three_hour_accumulation_is_exact_or_missing() -> None:
    # GFS: hourly to 120 h, then 3-hourly.
    gfs_steps = [117, 118, 119, 120, 123, 126, 129]
    gfs_index = {s: i for i, s in enumerate(gfs_steps)}
    gfs_intervals = np.array(
        [1.0, 1.0, 1.0, 1.0, 3.0, 3.0, 3.0], dtype=np.float64
    ).reshape(7, 1, 1)
    assert _three_hour_accumulation(0, gfs_steps, gfs_index, gfs_intervals) is None
    assert float(_three_hour_accumulation(120, gfs_steps, gfs_index, gfs_intervals)[0, 0]) == pytest.approx(3.0)
    assert float(_three_hour_accumulation(123, gfs_steps, gfs_index, gfs_intervals)[0, 0]) == pytest.approx(3.0)
    assert float(_three_hour_accumulation(126, gfs_steps, gfs_index, gfs_intervals)[0, 0]) == pytest.approx(3.0)

    # ECMWF: 3-hourly through 144 h, then 6-hourly; 6 h steps cannot become 3 h.
    ecmwf_steps = [138, 141, 144, 150, 156]
    ecmwf_index = {s: i for i, s in enumerate(ecmwf_steps)}
    ecmwf_intervals = np.array(
        [3.0, 3.0, 3.0, 6.0, 6.0], dtype=np.float64
    ).reshape(5, 1, 1)
    assert float(_three_hour_accumulation(144, ecmwf_steps, ecmwf_index, ecmwf_intervals)[0, 0]) == pytest.approx(3.0)
    assert _three_hour_accumulation(150, ecmwf_steps, ecmwf_index, ecmwf_intervals) is None
    assert _three_hour_accumulation(156, ecmwf_steps, ecmwf_index, ecmwf_intervals) is None

    # Missing point values propagate rather than becoming zero.
    missing = gfs_intervals.copy()
    missing[gfs_index[126], 0, 0] = np.nan
    assert np.isnan(_three_hour_accumulation(126, gfs_steps, gfs_index, missing)[0, 0])


def test_tp_window_prefers_shortest_provider_window() -> None:
    step = {
        "step_hours": 126,
        "messages": [
            {"short_name": "tp", "start_step": 0, "end_step": 126},
            {"short_name": "tp", "start_step": 120, "end_step": 126},
        ],
    }
    assert _tp_window_from_manifest(step) == (120.0, 126.0)


def test_build_dataset_derives_ecmwf_five_and_six_hour_intervals() -> None:
    lats = np.array([6.0, 7.0])
    lons = np.array([4.0, 5.0])
    steps = [138, 141, 144, 150, 156]
    decoded: list[DecodedStep] = []
    for step in steps:
        ones = np.ones((2, 2), dtype=np.float64)
        # Cumulatives grow by 0.1 mm/h; differences should equal interval length * 0.1.
        decoded.append(
            DecodedStep(
                step_hours=step,
                lats=lats,
                lons=lons,
                temperature_k=np.full((2, 2), 300.0),
                dewpoint_k=np.full((2, 2), 295.0),
                u10=ones * 2.0,
                v10=ones * 2.0,
                tp_mm=np.full((2, 2), 0.1 * step),
                tp_window_start=0.0,
                tp_window_end=float(step),
            )
        )
    ds, grids = build_dataset(
        model_id="ecmwf",
        run_id="ecmwf-20261227T06Z",
        init_time=datetime(2026, 12, 27, 6, 0, tzinfo=UTC),
        decoded=decoded,
        settings=Settings(processing_version="0.1.0"),
        frame_lead_hours=[141, 144, 150, 156],
    )
    p = ds["precipitation_interval_mm"].values
    assert np.isnan(p[0]).all()  # first supplied step has no previous native step
    assert float(p[1][0, 0]) == pytest.approx(0.3)  # 138 -> 141 h (3 h)
    assert float(p[2][0, 0]) == pytest.approx(0.3)  # 141 -> 144 h (3 h)
    assert float(p[3][0, 0]) == pytest.approx(0.6)  # 144 -> 150 h (6 h)
    assert float(p[4][0, 0]) == pytest.approx(0.6)  # 150 -> 156 h (6 h)
    p3 = grids["frames"]["precipitation_3h"]
    assert float(p3[1][0, 0]) == pytest.approx(0.3)  # lead 144 exact 3 h
    assert np.isnan(p3[2]).all()  # lead 150 is 6 h, no exact 3 h total
    assert np.isnan(p3[3]).all()  # lead 156 is 6 h, no exact 3 h total


def test_process_run_publishes_cadence_metadata(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Exercise process_run (not only build_dataset) to publish metadata with cadence segments."""
    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=None,
        geography_dir=REPO_ROOT / "datasets" / "geography",
        parameter_config=REPO_ROOT / "datasets" / "parameter-config" / "parameters.json",
        processing_version="0.1.0",
    )
    db = init_database(settings)
    storage = LocalStorage(settings.data_path)
    run_id = "gfs-20270101T12Z"
    init_time = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    steps = [
        (120, 114, 120),
        (123, 120, 123),
        (126, 120, 126),
    ]
    manifest_steps = []
    for step, start, end in steps:
        key = f"raw/gfs/{run_id}/step-{step}.grib2"
        storage.write_bytes(key, b"dummy")
        manifest_steps.append(
            {
                "step_hours": step,
                "storage_key": key,
                "size_bytes": 5,
                "messages": [
                    {"short_name": "tp", "start_step": start, "end_step": end}
                ],
            }
        )
    manifest_uri = f"raw/gfs/{run_id}/manifest.json"
    storage.write_json(
        manifest_uri,
        {
            "map_step_hours": [123, 126],
            "steps": manifest_steps,
            "provider": {"name": "NOAA/NCEP", "licence": "Public domain"},
            "validation": {"status": "passed", "checks": [], "warnings": []},
        },
    )
    with db.session() as session:
        session.add(
            ForecastRun(
                id=run_id,
                model_id="gfs",
                init_time=init_time,
                status="VALIDATING",
                processing_version="0.1.0",
                run_metadata={"manifest_uri": manifest_uri},
            )
        )

    def fake_decode(path, *, model_id, step_hours, settings, tp_window=None):  # noqa: ANN001
        ones = np.ones((NY, NX), dtype=np.float64)
        cumulative = {
            120: 12.0,
            123: 12.3,
            126: 12.6,
        }.get(step_hours)
        return DecodedStep(
            step_hours=step_hours,
            lats=LATS.copy(),
            lons=LONS.copy(),
            temperature_k=np.full((NY, NX), 300.0),
            rh_pct=np.full((NY, NX), 60.0),
            u10=ones * 2.0,
            v10=ones * 2.0,
            tp_mm=np.full((NY, NX), cumulative),
            tp_window_start=float(tp_window[0]) if tp_window else None,
            tp_window_end=float(tp_window[1]) if tp_window else None,
        )

    monkeypatch.setattr("nwi_processing.pipeline.decode_step", fake_decode)
    result = process_run(
        run_id,
        settings=settings,
        db=db,
        storage=storage,
        log=lambda *_a, **_k: None,
    )
    assert result["status"] == "published", result.get("error")
    assert result["native_steps"] == 3
    assert result["frames"] == 2
    metadata = storage.read_json(f"processed/gfs/{run_id}/metadata.json")
    assert metadata["native_cadence_segments"] == [
        {"start_lead_hours": 120, "end_lead_hours": 126, "interval_hours": 3}
    ]
    assert metadata["frame_cadence_segments"] == [
        {"start_lead_hours": 123, "end_lead_hours": 126, "interval_hours": 3}
    ]
    assert metadata["precipitation"]["cadence_segments"][0]["interval_hours"] == 3
    assert metadata["forecast_disclaimer"] == FORECAST_DISCLAIMER
    # The run row is updated with the published step schedule.
    with db.session() as session:
        run = session.get(ForecastRun, run_id)
        assert run is not None
        assert run.status == "PUBLISHED"
        assert run.lead_hours == 126
        assert run.native_steps == [120, 123, 126]
        assert run.map_steps == [123, 126]
    db.dispose()


def test_seven_day_api_and_map_semantics(tmp_path) -> None:  # noqa: ANN001
    env: SyntheticEnv = build_env(tmp_path, horizon_hours=168)
    try:
        client = env.client

        gfs = _ok(client.get(f"{PREFIX}/weather/hourly", params={"model": "gfs", "location_id": "lagos-ng-la"}))
        assert gfs["step_count"] == 137
        assert gfs["hourly_complete"] is False
        assert gfs["cadence_segments"] == [
            {"start_lead_hours": 0, "end_lead_hours": 120, "interval_hours": 1},
            {"start_lead_hours": 120, "end_lead_hours": 168, "interval_hours": 3},
        ]
        assert "hourly from 0 to 120 h" in gfs["cadence_note"]
        assert "3-hourly from 120 to 168 h" in gfs["cadence_note"]
        by_lead = {entry["lead_hours"]: entry for entry in gfs["series"]}
        assert by_lead[120]["interval_hours"] == 1
        assert by_lead[123]["interval_hours"] == 3
        assert by_lead[123]["precipitation_3h"] == pytest.approx(1.5)
        assert by_lead[126]["precipitation_3h"] == pytest.approx(1.5)
        assert by_lead[0]["precipitation_interval_mm"] is None

        ecmwf = _ok(client.get(f"{PREFIX}/weather/hourly", params={"model": "ecmwf", "location_id": "lagos-ng-la"}))
        assert ecmwf["step_count"] == 53
        assert ecmwf["hourly_complete"] is False
        assert ecmwf["cadence_segments"] == [
            {"start_lead_hours": 0, "end_lead_hours": 144, "interval_hours": 3},
            {"start_lead_hours": 144, "end_lead_hours": 168, "interval_hours": 6},
        ]
        e_by_lead = {entry["lead_hours"]: entry for entry in ecmwf["series"]}
        assert e_by_lead[144]["interval_hours"] == 3
        assert e_by_lead[144]["precipitation_3h"] == pytest.approx(1.2)
        assert e_by_lead[150]["interval_hours"] == 6
        assert e_by_lead[150]["precipitation_3h"] is None
        assert e_by_lead[168]["precipitation_3h"] is None
        # 6 h native accumulation is still available as the interval total.
        assert e_by_lead[150]["precipitation_interval_mm"] == pytest.approx(2.4)

        point = _ok(client.get(f"{PREFIX}/weather/point", params={"model": "gfs", "location_id": "lagos-ng-la"}))
        assert point["series_summary"]["native_steps"] == 137
        assert point["series_summary"]["last_valid_time"] == "2027-01-03T12:00:00Z"
        assert point["series_summary"]["cadence_segments"][1]["interval_hours"] == 3
        assert point["series_summary"]["cadence_hours"] == 1

        frames = _ok(client.get(f"{PREFIX}/maps/frames", params={"model": "ecmwf"}))
        assert frames["frame_count"] == 53
        assert frames["frame_cadence_segments"] == [
            {"start_lead_hours": 0, "end_lead_hours": 144, "interval_hours": 3},
            {"start_lead_hours": 144, "end_lead_hours": 168, "interval_hours": 6},
        ]
        by_frame_lead = {frame["lead_hours"]: frame for frame in frames["frames"]}
        assert by_frame_lead[144]["missing_layers"] == []
        assert "precipitation_3h" in by_frame_lead[150]["missing_layers"]
        assert "precipitation_3h" not in by_frame_lead[150]["available_layers"]
        assert frames["layer_availability"]["precipitation_3h"]["missing_frame_lead_hours"] == [
            0,
            150,
            156,
            162,
            168,
        ]

        missing_field = _ok(
            client.get(
                f"{PREFIX}/maps/field",
                params={"model": "ecmwf", "layer": "precipitation_3h", "lead_hours": 150},
            )
        )
        assert missing_field["available"] is False
        assert missing_field["missing_point_count"] == missing_field["total_point_count"]
        assert all(value is None for value in missing_field["values"])
        assert "native model step interval is 6 h" in missing_field["missing_reason"]

        gfs_frames = _ok(client.get(f"{PREFIX}/maps/frames", params={"model": "gfs"}))
        assert gfs_frames["frame_count"] == 57
        assert [frame["lead_hours"] for frame in gfs_frames["frames"]][-4:] == [159, 162, 165, 168]

        daily = _ok(client.get(f"{PREFIX}/weather/daily", params={"model": "gfs", "location_id": "lagos-ng-la"}))
        assert daily["day_count"] == 8
        days = {day["date"]: day for day in daily["days"]}
        assert list(days) == [
            "2026-12-27",
            "2026-12-28",
            "2026-12-29",
            "2026-12-30",
            "2026-12-31",
            "2027-01-01",
            "2027-01-02",
            "2027-01-03",
        ]
        assert days["2026-12-27"]["partial"] is True
        assert days["2026-12-28"]["partial"] is False
        assert days["2026-12-28"]["steps_included"] == 24
        assert days["2027-01-01"]["partial"] is False
        assert days["2027-01-01"]["steps_included"] == days["2027-01-01"]["steps_expected"]
        assert days["2027-01-03"]["partial"] is True
        assert len(daily["sampling_cadence_segments"]) == 2
        assert "Native cadence changes over the horizon" in daily["sampling_note"]
        # GFS 3-hourly intervals after 120 h still cross WAT midnight at some steps,
        # so later daily rainfall totals must not be fabricated.
        assert days["2027-01-01"]["precipitation_total_mm"] is None

        ecmwf_daily = _ok(client.get(f"{PREFIX}/weather/daily", params={"model": "ecmwf", "location_id": "lagos-ng-la"}))
        assert ecmwf_daily["day_count"] == 8
        assert all(day["precipitation_total_mm"] is None for day in ecmwf_daily["days"])

        compare = _ok(client.get(f"{PREFIX}/models/compare", params={"models": "gfs,ecmwf"}))
        assert compare["compatible"] is True
        assert compare["common_frame_valid_time_count"] == 51
        assert compare["common_frame_valid_times"][-1] == "2027-01-03T06:00:00Z"
        assert "common native map frames" in compare["comparison_note"]

        # ECMWF lead 150 h is a common frame (GFS lead 144 h) where 3 h precipitation
        # cannot be derived from ECMWF's 6 h native interval.
        ecmwf_valid_150 = "2027-01-02T12:00:00Z"
        compare_field = _ok(
            client.get(
                f"{PREFIX}/models/compare/field",
                params={
                    "models": "gfs,ecmwf",
                    "parameter": "precipitation_3h",
                    "valid_time": ecmwf_valid_150,
                },
            )
        )
        assert compare_field["models"]["ecmwf"]["lead_hours"] == 150
        assert compare_field["models"]["ecmwf"]["available"] is False
        assert "native model step interval is 6 h" in compare_field["models"]["ecmwf"]["missing_reason"]
        assert compare_field["models"]["gfs"]["lead_hours"] == 144
        assert compare_field["models"]["gfs"]["available"] is True

        runs = _ok(client.get(f"{PREFIX}/models/runs", params={"model": "gfs"}))
        latest = next(run for run in runs["runs"] if run["run_id"] == "gfs-20261227T12Z")
        assert latest["lead_hours"] == 168
        assert latest["valid_to"] == "2027-01-03T12:00:00Z"
        assert latest["native_cadence_segments"][1]["interval_hours"] == 3
    finally:
        env.client.close()
        env.db.dispose()
