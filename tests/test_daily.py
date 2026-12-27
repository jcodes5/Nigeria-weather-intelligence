"""Daily aggregation semantics in West Africa Time (WAT, UTC+1).

These tests exercise the service's pure aggregation method directly so the
boundary rules are pinned independently of HTTP serialization.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from tests.synthetic import SyntheticEnv

UTC = timezone.utc


def _series(
    *,
    init: datetime,
    leads: list[int],
    precip: float | dict[int, float | None] | None,
    temp_base: float = 20.0,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for lead in leads:
        valid = init + timedelta(hours=lead)
        if isinstance(precip, dict):
            p_value = precip.get(lead)
        elif lead == 0:
            p_value = None
        else:
            p_value = precip
        entries.append(
            {
                "lead_hours": lead,
                "valid_time": valid.isoformat().replace("+00:00", "Z"),
                "temperature_2m": temp_base + 0.1 * lead,
                "relative_humidity_2m": 60.0,
                "wind_speed_10m": 5.0,
                "wind_direction_10m": 217.0,
                "precipitation_interval_mm": p_value,
            }
        )
    return entries


def test_gfs_style_daily_totals_use_wat_days_and_exclude_step_zero(env: SyntheticEnv) -> None:
    service = env.app.state.service
    init = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    series = _series(init=init, leads=list(range(0, 49)), precip=0.5)
    days = service.build_daily(series=series, cadence_hours=1)
    by_date = {day["date"]: day for day in days}

    assert list(by_date) == ["2026-12-27", "2026-12-28", "2026-12-29"]

    # First partial day: 13:00-23:00 WAT gives 11 instantaneous samples.
    # Step 0 has no accumulation interval and must not be counted as coverage.
    first = by_date["2026-12-27"]
    assert first["partial"] is True
    assert first["steps_included"] == 11 and first["steps_expected"] == 24
    assert first["lead_hours"] == list(range(0, 11))
    assert first["first_valid_time"] == "2026-12-27T12:00:00Z"
    assert first["first_valid_time_wat"] == "2026-12-27T13:00:00+01:00"
    assert first["last_valid_time_wat"] == "2026-12-27T23:00:00+01:00"
    assert first["precipitation_complete"] is False
    assert first["precipitation_total_mm"] is None
    assert first["precipitation_covered_hours"] == 11.0
    assert first["precipitation_intervals_inside"] == 11
    assert "11 of 24 hours" in first["precipitation_note"]

    # Full interior WAT day: 00:00-24:00 WAT == 23:00 UTC previous day to 23:00 UTC.
    # The hourly interval ending at 00:00 WAT next day (23:00 UTC) covers 23:00-24:00 WAT
    # of this day and is attributed here, not to the next calendar day.
    full = by_date["2026-12-28"]
    assert full["partial"] is False
    assert full["steps_included"] == 24 and full["steps_expected"] == 24
    assert full["lead_hours"] == list(range(11, 35))
    assert full["first_valid_time"] == "2026-12-27T23:00:00Z"
    assert full["last_valid_time"] == "2026-12-28T22:00:00Z"
    assert full["first_valid_time_wat"] == "2026-12-28T00:00:00+01:00"
    assert full["last_valid_time_wat"] == "2026-12-28T23:00:00+01:00"
    assert full["precipitation_complete"] is True
    assert full["precipitation_total_mm"] == pytest.approx(12.0)  # 24 intervals x 0.5 mm
    assert full["precipitation_covered_hours"] == 24.0
    assert full["precipitation_intervals_inside"] == 24
    assert full["precipitation_note"] is None

    # Last partial day carries the 13 complete hourly intervals inside it.
    last = by_date["2026-12-29"]
    assert last["partial"] is True
    assert last["steps_included"] == 14 and last["steps_expected"] == 24
    assert last["lead_hours"] == list(range(35, 49))
    assert last["precipitation_complete"] is False
    assert last["precipitation_total_mm"] is None
    assert last["precipitation_covered_hours"] == 13.0
    assert last["precipitation_intervals_inside"] == 13
    assert "13 of 24 hours" in last["precipitation_note"]


def test_ecmwf_style_3_hourly_intervals_crossing_wat_midnight_are_never_split(
    env: SyntheticEnv,
) -> None:
    service = env.app.state.service
    init = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
    series = _series(init=init, leads=list(range(0, 49, 3)), precip=1.2)
    days = service.build_daily(series=series, cadence_hours=3)
    by_date = {day["date"]: day for day in days}

    assert list(by_date) == ["2026-12-27", "2026-12-28", "2026-12-29"]
    # Instantaneous sampling: 8 expected 3-hourly steps per day.
    assert [(d["steps_included"], d["steps_expected"], d["partial"]) for d in days] == [
        (6, 8, True),
        (8, 8, False),
        (3, 8, True),
    ]
    assert by_date["2026-12-27"]["lead_hours"] == [0, 3, 6, 9, 12, 15]
    assert by_date["2026-12-28"]["lead_hours"] == [18, 21, 24, 27, 30, 33, 36, 39]
    assert by_date["2026-12-29"]["lead_hours"] == [42, 45, 48]

    # Precipitation intervals are 3 hours long and none can tile a 24 h WAT day when
    # the run's 3-hourly steps straddle midnight WAT (e.g. 22:00 WAT -> 01:00 WAT).
    # Intervals crossing midnight are excluded, never split or approximated.
    # Dec 27: intervals ending 10:00, 13:00, 16:00, 19:00, 22:00 WAT = 5 intervals = 15 h.
    # Dec 28: 7 intervals (leads 21..39) = 21 h. Dec 29: 2 intervals = 6 h.
    assert [d["precipitation_covered_hours"] for d in days] == [15.0, 21.0, 6.0]
    assert [d["precipitation_intervals_inside"] for d in days] == [5, 7, 2]
    for day in days:
        assert day["precipitation_total_mm"] is None
        assert day["precipitation_complete"] is False
        assert day["precipitation_note"] is not None
        assert "not derivable" in day["precipitation_note"] or "cover" in day["precipitation_note"]
    # Crossing intervals (leads 18 and 42) are not attributed to either adjacent day.
    assert by_date["2026-12-27"]["precipitation_intervals_inside"] == 5
    assert by_date["2026-12-27"]["precipitation_covered_hours"] == 15.0


def test_missing_interval_inside_full_day_prevents_total(env: SyntheticEnv) -> None:
    service = env.app.state.service
    init = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    # Leads 11..35 cover the full 2026-12-28 WAT day for both instantaneous steps
    # (leads 11..34 = 24 samples) and accumulation intervals (leads 12..35 = 24 hours).
    precip: dict[int, float | None] = {lead: 1.0 for lead in range(11, 36)}
    precip[20] = None
    precip[11] = None  # Ends at 00:00 WAT Dec 28, so belongs to Dec 27 WAT.
    series = _series(init=init, leads=list(range(11, 36)), precip=precip)
    days = service.build_daily(series=series, cadence_hours=1)
    by_date = {day["date"]: day for day in days}

    day = by_date["2026-12-28"]
    assert day["partial"] is False
    assert day["steps_included"] == 24
    assert day["precipitation_covered_hours"] == 24.0
    assert day["precipitation_intervals_inside"] == 24
    assert day["precipitation_complete"] is False
    assert day["precipitation_total_mm"] is None
    assert "missing" in day["precipitation_note"]

    # The subset has no instantaneous sample on 2026-12-27 WAT, so that date is not
    # emitted at all. Lead 35 (00:00 WAT Dec 29) starts the next partial day.
    assert "2026-12-27" not in by_date
    trailing = by_date["2026-12-29"]
    assert trailing["partial"] is True
    assert trailing["steps_included"] == 1
    assert trailing["precipitation_total_mm"] is None


def test_single_wat_day_with_all_missing_instantaneous_values_returns_null(env: SyntheticEnv) -> None:
    service = env.app.state.service
    init = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    series = _series(init=init, leads=[0, 1], precip={0: None, 1: 0.4})
    for entry in series:
        entry["temperature_2m"] = None
        entry["relative_humidity_2m"] = None
        entry["wind_speed_10m"] = None
    days = service.build_daily(series=series, cadence_hours=1)
    assert len(days) == 1
    day = days[0]
    assert day["temperature_min"] is None
    assert day["temperature_max"] is None
    assert day["temperature_mean"] is None
    assert day["relative_humidity_mean"] is None
    assert day["wind_speed_mean"] is None
    assert day["wind_speed_max"] is None
    assert day["precipitation_total_mm"] is None
    assert day["precipitation_covered_hours"] == 1.0
