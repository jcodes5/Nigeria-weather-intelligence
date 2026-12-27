from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from nwi_core.provenance import freshness
from nwi_core.science import (
    PointOutsideGridError,
    bilinear_point,
    flow_toward_from_direction,
    interval_precipitation,
    kelvin_to_celsius,
    nearest_point,
    relative_humidity_from_dewpoint,
    sample_point,
    sum_intervals,
    wind_direction_from_components,
    wind_speed_from_components,
)
from nwi_core.timeutil import (
    ensure_utc,
    format_cycle_id,
    iso_utc,
    lagos_date,
    parse_cycle_id,
    parse_utc,
    to_lagos,
)


def test_kelvin_to_celsius() -> None:
    assert kelvin_to_celsius(273.15) == pytest.approx(0.0)
    assert kelvin_to_celsius(300.15) == pytest.approx(27.0)
    arr = kelvin_to_celsius(np.array([273.15, np.nan]))
    assert arr[0] == pytest.approx(0.0)
    assert np.isnan(arr[1])


def test_relative_humidity_from_dewpoint_magnus() -> None:
    assert relative_humidity_from_dewpoint(300.0, 300.0) == pytest.approx(100.0, abs=1e-9)
    # Saturated when dewpoint exceeds temperature, clipped to 100.
    assert relative_humidity_from_dewpoint(290.0, 295.0) == pytest.approx(100.0, abs=1e-9)
    # 30 C air with 20 C dewpoint is about 55 % RH.
    rh = float(relative_humidity_from_dewpoint(303.15, 293.15))
    assert 54.0 <= rh <= 56.0
    # Missing values propagate and are never coerced to zero.
    result = relative_humidity_from_dewpoint(
        np.array([303.15, np.nan]), np.array([293.15, 293.15])
    )
    assert result[0] == pytest.approx(rh)
    assert np.isnan(result[1])


def test_wind_speed_and_direction_from_components() -> None:
    speed = wind_speed_from_components(np.array([3.0, np.nan]), np.array([4.0, 1.0]))
    assert speed[0] == pytest.approx(5.0)
    assert np.isnan(speed[1])

    # u=3, v=4 blows toward the north-east, i.e. comes FROM ~216.87 degrees.
    direction = wind_direction_from_components(
        np.array([3.0, 1.0, 0.0, -1.0, 0.0, 0.0, np.nan]),
        np.array([4.0, 0.0, 1.0, 0.0, -1.0, 0.0, 1.0]),
    )
    assert direction[0] == pytest.approx(216.86989764584402)
    assert direction[1] == pytest.approx(270.0)  # westerly: from the west
    assert direction[2] == pytest.approx(180.0)  # southerly: from the south
    assert direction[3] == pytest.approx(90.0)  # easterly: from the east
    assert direction[4] == pytest.approx(0.0)  # northerly: from the north
    assert np.isnan(direction[5])  # calm: direction undefined
    assert np.isnan(direction[6])  # missing stays missing


def test_flow_toward_is_opposite_of_direction_from() -> None:
    assert flow_toward_from_direction(270.0) == pytest.approx(90.0)
    assert flow_toward_from_direction(0.0) == pytest.approx(180.0)
    assert flow_toward_from_direction(200.0) == pytest.approx(20.0)


def test_interval_precipitation_window_aligned_returns_current() -> None:
    # GFS-style window starting exactly at the target interval start.
    current = np.array([0.4, 0.0])
    result = interval_precipitation(
        current,
        current_window_start_step=0.0,
        current_step=1.0,
        previous=None,
        previous_window_start_step=None,
        previous_step=None,
        cadence_hours=1.0,
    )
    np.testing.assert_allclose(result, current)
    # Returned array is a copy, not a view of the input.
    result[0] = 99.0
    assert current[0] == pytest.approx(0.4)


def test_interval_precipitation_cumulative_window_uses_previous() -> None:
    # GFS window 0-6 h with step 5 (same window): interval (5, 6] = 1.2 - 1.0.
    result = interval_precipitation(
        np.array([1.2, np.nan]),
        current_window_start_step=0.0,
        current_step=6.0,
        previous=np.array([1.0, 1.0]),
        previous_window_start_step=0.0,
        previous_step=5.0,
        cadence_hours=1.0,
    )
    assert result[0] == pytest.approx(0.2)
    assert np.isnan(result[1])

    # ECMWF cumulative from step 0: (3, 6] = tp(6) - tp(3).
    ecmwf = interval_precipitation(
        np.array([2.5]),
        current_window_start_step=0.0,
        current_step=6.0,
        previous=np.array([1.0]),
        previous_window_start_step=0.0,
        previous_step=3.0,
        cadence_hours=3.0,
    )
    assert ecmwf[0] == pytest.approx(1.5)


def test_interval_precipitation_missing_previous_or_mismatch_is_nan() -> None:
    current = np.array([2.0, 2.0])
    # No previous step at all.
    r1 = interval_precipitation(
        current, 0.0, 6.0, None, None, None, cadence_hours=1.0
    )
    assert np.isnan(r1).all()
    # Previous step is not the interval start (gap).
    r2 = interval_precipitation(
        current, 0.0, 6.0, np.array([1.5, 1.5]), 0.0, 4.0, cadence_hours=1.0
    )
    assert np.isnan(r2).all()
    # Previous window started at a different step (provider window reset).
    r3 = interval_precipitation(
        current, 0.0, 6.0, np.array([1.5, 1.5]), 3.0, 5.0, cadence_hours=1.0
    )
    assert np.isnan(r3).all()


def test_interval_precipitation_short_window_and_negative_diff() -> None:
    # Window covers only 0.5 h of a requested 1 h interval.
    short = interval_precipitation(
        np.array([0.3]),
        current_window_start_step=5.5,
        current_step=6.0,
        previous=np.array([0.2]),
        previous_window_start_step=5.5,
        previous_step=5.5,
        cadence_hours=1.0,
    )
    assert np.isnan(short).all()

    # Tiny negative differences from floating-point noise clamp to 0; missing stays NaN.
    clamped = interval_precipitation(
        np.array([0.9999999, np.nan]),
        current_window_start_step=0.0,
        current_step=6.0,
        previous=np.array([1.0, 1.0]),
        previous_window_start_step=0.0,
        previous_step=5.0,
        cadence_hours=1.0,
    )
    assert clamped[0] == pytest.approx(0.0)
    assert np.isnan(clamped[1])


def test_sum_intervals_requires_complete_coverage() -> None:
    a = np.array([1.0, 2.0])
    b = np.array([0.5, 0.25])
    total = sum_intervals([a, b], expected=2)
    np.testing.assert_allclose(total, [1.5, 2.25])
    # Any missing required interval yields NaN totals, not a partial sum.
    assert np.isnan(sum_intervals([a, None], expected=2)).all()
    assert np.isnan(sum_intervals([a], expected=2)).all()
    # NaN inside an interval propagates.
    c = np.array([1.0, np.nan])
    assert np.isnan(sum_intervals([a, c], expected=2)[1])
    with pytest.raises(ValueError):
        sum_intervals([None, None], expected=2)


GRID_LATS = np.array([4.0, 5.0, 6.0])
GRID_LONS = np.array([3.0, 4.0, 5.0])
GRID_VALUES = np.array(
    [
        [10.0, 20.0, 30.0],
        [40.0, 50.0, 60.0],
        [70.0, 80.0, 90.0],
    ]
)


def test_bilinear_and_nearest_sampling() -> None:
    assert bilinear_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.5, 3.5) == pytest.approx(30.0)
    assert bilinear_point(GRID_LATS, GRID_LONS, GRID_VALUES, 5.0, 4.0) == pytest.approx(50.0)
    assert bilinear_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.0, 4.5) == pytest.approx(25.0)
    assert nearest_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.2, 3.1) == pytest.approx(10.0)
    assert nearest_point(GRID_LATS, GRID_LONS, GRID_VALUES, 5.9, 4.8) == pytest.approx(90.0)
    assert sample_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.5, 3.5, "bilinear") == pytest.approx(30.0)
    assert sample_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.2, 3.1, "nearest") == pytest.approx(10.0)


def test_sampling_handles_descending_latitude_and_longitude() -> None:
    lats_desc = GRID_LATS[::-1]
    lons_desc = GRID_LONS[::-1]
    values_desc = GRID_VALUES[::-1, ::-1]
    assert bilinear_point(lats_desc, lons_desc, values_desc, 4.5, 3.5) == pytest.approx(30.0)
    assert nearest_point(lats_desc, lons_desc, values_desc, 4.2, 3.1) == pytest.approx(10.0)


def test_sampling_preserves_missing_values() -> None:
    values = GRID_VALUES.copy()
    values[0, 0] = np.nan
    # Bilinear refuses partial-corner substitution when a surrounding point is missing.
    assert bilinear_point(GRID_LATS, GRID_LONS, values, 4.5, 3.5) is None
    # A quadrant that does not touch the missing cell is unaffected.
    assert bilinear_point(GRID_LATS, GRID_LONS, values, 5.5, 4.5) == pytest.approx(70.0)
    assert nearest_point(GRID_LATS, GRID_LONS, values, 4.2, 3.1) is None


def test_sampling_errors() -> None:
    with pytest.raises(PointOutsideGridError):
        bilinear_point(GRID_LATS, GRID_LONS, GRID_VALUES, 3.0, 4.0)
    with pytest.raises(PointOutsideGridError):
        nearest_point(GRID_LATS, GRID_LONS, GRID_VALUES, 5.0, 9.0)
    with pytest.raises(ValueError):
        bilinear_point(GRID_LATS, GRID_LONS, GRID_VALUES[:2, :], 4.5, 3.5)
    with pytest.raises(ValueError):
        sample_point(GRID_LATS, GRID_LONS, GRID_VALUES, 4.5, 3.5, "cubic")


def test_time_utilities_utc_and_wat() -> None:
    dt = parse_utc("2026-12-27T23:30:00Z")
    assert dt == datetime(2026, 12, 27, 23, 30, tzinfo=timezone.utc)
    assert iso_utc(dt) == "2026-12-27T23:30:00Z"
    assert ensure_utc(datetime(2026, 12, 27, 12, 0)).tzinfo == timezone.utc
    local = to_lagos(dt)
    assert (local.year, local.month, local.day, local.hour, local.minute) == (2026, 12, 28, 0, 30)
    assert local.utcoffset().total_seconds() == 3600
    assert lagos_date(dt).isoformat() == "2026-12-28"
    # WAT midnight (23:00 UTC) belongs to the next local calendar day.
    assert lagos_date(parse_utc("2026-12-27T22:59:59Z")).isoformat() == "2026-12-27"
    assert lagos_date(parse_utc("2026-12-27T23:00:00Z")).isoformat() == "2026-12-28"


def test_cycle_identifiers_round_trip() -> None:
    init = datetime(2026, 12, 27, 6, 0, tzinfo=timezone.utc)
    run_id = format_cycle_id("ecmwf", init)
    assert run_id == "ecmwf-20261227T06Z"
    model_id, parsed = parse_cycle_id(run_id)
    assert model_id == "ecmwf"
    assert parsed == init


def test_freshness_policy_thresholds() -> None:
    init = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
    at = lambda hours: freshness(init, now=init + timedelta(hours=hours))  # noqa: E731
    assert at(0.0)["status"] == "current"
    assert at(8.0)["status"] == "current"
    assert at(8.01)["status"] == "delayed"
    assert at(16.0)["status"] == "delayed"
    stale = at(16.01)
    assert stale["status"] == "stale"
    assert "Stale" in stale["label"]
    assert stale["age_hours"] == 16.01
    assert stale["evaluated_at"].endswith("Z")
