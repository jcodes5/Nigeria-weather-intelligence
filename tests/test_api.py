"""API tests against a deterministic synthetic published-run fixture.

No network access and no dependency on the live ``data/`` directory are used.
"""

from __future__ import annotations

from typing import Any

from tests.synthetic import SyntheticEnv

PREFIX = "/api/v1"


def _ok(response, status: int = 200) -> Any:  # noqa: ANN001
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"data", "meta"}
    assert body["meta"]["generated_at"].endswith("Z")
    return body["data"]


def _err(response, status: int, code: str):  # noqa: ANN001
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error", "meta"}
    assert body["error"]["code"] == code, body
    assert body["error"]["message"]
    assert body["meta"]["generated_at"].endswith("Z")
    return body["error"]


# ---------------------------------------------------------------------------
# Envelope, health, models and runs
# ---------------------------------------------------------------------------


def test_error_envelope_for_unknown_route_wrong_method_and_bad_query(client) -> None:  # noqa: ANN001
    _err(client.get(f"{PREFIX}/does-not-exist"), 404, "not_found")
    _err(client.post(f"{PREFIX}/health"), 405, "method_not_allowed")
    _err(client.get(f"{PREFIX}/weather/point"), 422, "location_required")
    _err(client.get(f"{PREFIX}/models/runs", params={"limit": 0}), 422, "invalid_request")


def test_health_models_and_runs(client) -> None:  # noqa: ANN001
    health = _ok(client.get(f"{PREFIX}/health"))
    assert health["status"] == "ok"
    assert health["api_version"] == "v1"
    assert health["processing_version"] == "0.1.0"
    assert health["published_runs"]["gfs"]["run_id"] == "gfs-20261227T12Z"
    assert health["published_runs"]["ecmwf"]["run_id"] == "ecmwf-20261227T06Z"

    models = _ok(client.get(f"{PREFIX}/models"))
    by_id = {m["id"]: m for m in models["models"]}
    assert set(by_id) == {"gfs", "ecmwf"}
    assert by_id["gfs"]["name"] == "NOAA GFS"
    assert by_id["gfs"]["available"] is True
    assert by_id["gfs"]["latest_run"]["run_id"] == "gfs-20261227T12Z"
    assert by_id["ecmwf"]["name"] == "ECMWF IFS"
    assert "European Centre for Medium-Range Weather Forecasts (ECMWF)" in by_id["ecmwf"]["attribution"]
    assert by_id["gfs"]["native_step_cadence_minutes"] == 60
    assert by_id["ecmwf"]["native_step_cadence_minutes"] == 180
    params = {p["id"]: p for p in models["parameters"]}
    assert params["temperature_2m"]["units"] == "°C"
    assert params["temperature_2m"]["is_map_layer"] is True
    assert params["wind_direction_10m"]["is_map_layer"] is False
    assert params["precipitation_interval_mm"]["kind"] == "accumulation"
    assert models["map_layers"] == [
        "temperature_2m",
        "precipitation_3h",
        "wind_speed_10m",
        "relative_humidity_2m",
    ]
    assert models["compare_parameters"] == [
        "temperature_2m",
        "relative_humidity_2m",
        "wind_speed_10m",
        "precipitation_3h",
    ]
    assert models["map_frame_step_hours"] == 3
    assert "not observations" in models["forecast_disclaimer"]
    assert "not affiliated" in models["independence_disclaimer"]

    runs = _ok(client.get(f"{PREFIX}/models/runs"))
    assert runs["count"] == 4
    by_run = {r["run_id"]: r for r in runs["runs"]}
    assert by_run["gfs-20261227T12Z"]["status"] == "PUBLISHED"
    assert by_run["gfs-20261227T12Z"]["freshness"]["is_latest_published"] is True
    assert by_run["gfs-20261227T06Z"]["status"] == "SUPERSEDED"
    assert by_run["gfs-20261227T06Z"]["freshness"]["is_latest_published"] is False
    assert by_run["gfs-20261220T00Z"]["status"] == "FAILED"
    assert "synthetic validation failure" in by_run["gfs-20261220T00Z"]["error_message"]
    assert "error_message" not in by_run["gfs-20261227T12Z"]
    assert by_run["gfs-20261227T12Z"]["valid_from"] == "2026-12-27T12:00:00Z"
    assert by_run["gfs-20261227T12Z"]["valid_to"] == "2026-12-29T12:00:00Z"

    failed_only = _ok(
        client.get(f"{PREFIX}/models/runs", params={"model": "gfs", "status": "FAILED"})
    )
    assert failed_only["count"] == 1
    assert failed_only["runs"][0]["run_id"] == "gfs-20261220T00Z"
    ecmwf_only = _ok(client.get(f"{PREFIX}/models/runs", params={"model": "ecmwf"}))
    assert [r["run_id"] for r in ecmwf_only["runs"]] == ["ecmwf-20261227T06Z"]
    _err(client.get(f"{PREFIX}/models/runs", params={"model": "icon"}), 422, "unknown_model")


# ---------------------------------------------------------------------------
# Locations and geography
# ---------------------------------------------------------------------------


def test_locations_search_geo_and_lga_response(client) -> None:  # noqa: ANN001
    states = _ok(client.get(f"{PREFIX}/locations/states"))
    assert states["count"] == 37
    by_code = {s["code"]: s for s in states["states"]}
    assert by_code["NG-LA"]["display_name"] == "Lagos State"
    assert by_code["NG-LA"]["id"] == "state-ng-la"
    assert by_code["NG-LA"]["capital"] == "Ikeja"
    assert by_code["NG-FC"]["display_name"] == "Federal Capital Territory"
    assert by_code["NG-FC"]["capital"] == "Abuja"

    places = _ok(client.get(f"{PREFIX}/locations/places"))
    assert places["count"] == 72
    by_place = {p["id"]: p for p in places["places"]}
    assert by_place["lagos-ng-la"]["display_name"] == "Lagos, Lagos State"
    assert by_place["abuja-ng-fc"]["display_name"] == "Abuja, Federal Capital Territory"
    assert by_place["abuja-ng-fc"]["is_state_capital"] is True
    assert sum(1 for p in places["places"] if p["is_state_capital"]) == 37

    search = _ok(client.get(f"{PREFIX}/locations/search", params={"q": "lagos"}))
    assert search["normalized_query"] == "lagos"
    assert search["count"] >= 2
    ids = [r["id"] for r in search["results"]]
    assert "lagos-ng-la" in ids
    assert "state-ng-la" in ids
    assert any(r.get("match_type") == "state" for r in search["results"])

    abuja = _ok(client.get(f"{PREFIX}/locations/search", params={"q": "abuja"}))
    abuja_ids = [r["id"] for r in abuja["results"]]
    assert "abuja-ng-fc" in abuja_ids
    assert "state-ng-fc" in abuja_ids
    abuja_place = next(r for r in abuja["results"] if r["id"] == "abuja-ng-fc")
    assert abuja_place["match_type"] == "capital"
    assert "coordinates_basis" in abuja_place
    limited = _ok(
        client.get(f"{PREFIX}/locations/search", params={"q": "a", "limit": 1})
    )
    assert limited["count"] == 1
    _err(client.get(f"{PREFIX}/locations/search", params={"q": ""}), 422, "invalid_request")

    geo_states = _ok(client.get(f"{PREFIX}/geo/states"))
    assert geo_states["type"] == "FeatureCollection"
    assert len(geo_states["features"]) == 37
    assert geo_states["licence"] == "Public domain"
    assert "Natural Earth" in geo_states["attribution"]
    geo_countries = _ok(client.get(f"{PREFIX}/geo/countries"))
    assert len(geo_countries["features"]) == 22
    geo_places = _ok(client.get(f"{PREFIX}/geo/places"))
    assert geo_places["count"] == 72

    err = _err(client.get(f"{PREFIX}/locations/lgas"), 501, "lga_dataset_unavailable")
    assert err["details"]["available"] is False
    assert err["details"]["reason"] == "no_validated_licensed_lga_dataset"
    assert "/api/v1/locations/states" in err["details"]["alternatives"]


# ---------------------------------------------------------------------------
# Point, hourly and daily forecasts
# ---------------------------------------------------------------------------


def test_point_forecast_gfs_and_ecmwf(client) -> None:  # noqa: ANN001
    gfs = _ok(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "location_id": "lagos-ng-la"},
        )
    )
    assert gfs["is_observation"] is False
    assert "not weather station observations" in gfs["value_note"]
    assert gfs["location"]["display_name"] == "Lagos, Lagos State"
    assert gfs["location"]["lat"] == 6.4452 and gfs["location"]["lon"] == 3.3896
    current = gfs["current"]
    assert current["lead_hours"] == 0
    assert current["valid_time"] == "2026-12-27T12:00:00Z"
    assert current["valid_time_wat"] == "2026-12-27T13:00:00+01:00"
    assert current["temperature_2m"] == 16.8
    assert current["relative_humidity_2m"] == 49.3
    assert current["wind_speed_10m"] == 5.0
    assert current["wind_direction_10m"] == 217.0
    # Step 0 precipitation is structurally absent, not zero.
    assert current["precipitation_interval_mm"] is None
    assert current["precipitation_3h"] is None
    assert gfs["units"]["wind_speed_10m"] == "m/s"
    assert gfs["display_conversions"]["wind_speed_10m_kmh"] == {"factor": 3.6, "unit": "km/h"}
    assert gfs["precipitation"]["point_interval_hours"] == 1
    assert "No precipitation accumulation ends at forecast step 0" in (
        gfs["precipitation"]["step_zero_note"]
    )
    assert gfs["series_summary"] == {
        "native_steps": 49,
        "first_valid_time": "2026-12-27T12:00:00Z",
        "last_valid_time": "2026-12-29T12:00:00Z",
        "cadence_hours": 1,
        "cadence_segments": [
            {"start_lead_hours": 0, "end_lead_hours": 48, "interval_hours": 1}
        ],
    }
    prov = gfs["provenance"]
    assert prov["run_id"] == "gfs-20261227T12Z"
    assert prov["model_id"] == "gfs"
    assert prov["is_latest_published"] is True
    assert prov["status"] == "PUBLISHED"
    assert prov["processing_version"] == "0.1.0"
    assert prov["native_interval_hours"] == 1
    assert prov["grid"]["nx"] == 13 and prov["grid"]["ny"] == 11
    assert "freshness" in prov and prov["freshness"]["status"] in {"current", "delayed", "stale"}
    assert "CC BY" not in prov["licence"]
    assert "NOAA/NCEP" in prov["attribution"]

    ecmwf = _ok(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "ecmwf", "location_id": "abuja-ng-fc"},
        )
    )
    # Synthetic ECMWF t2m = 24 + (lat-9) + (lon-9) + 0.1*lead at Abuja (9.0579, 7.4951)
    assert ecmwf["current"]["temperature_2m"] == 22.6
    assert ecmwf["current"]["wind_direction_10m"] == 180.0  # (u=0, v=5): from south
    assert ecmwf["current"]["precipitation_interval_mm"] is None
    assert ecmwf["provenance"]["run_id"] == "ecmwf-20261227T06Z"
    assert "European Centre for Medium-Range Weather Forecasts (ECMWF)" in (
        ecmwf["provenance"]["attribution"]
    )
    assert ecmwf["provenance"]["licence"].startswith("Creative Commons Attribution 4.0")

    # Explicit persisted runs: superseded remains readable, failed is refused.
    superseded = _ok(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "run_id": "gfs-20261227T06Z", "location_id": "lagos-ng-la"},
        )
    )
    assert superseded["provenance"]["run_id"] == "gfs-20261227T06Z"
    assert superseded["provenance"]["status"] == "SUPERSEDED"
    assert superseded["provenance"]["is_latest_published"] is False
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "run_id": "gfs-20261220T00Z", "location_id": "lagos-ng-la"},
        ),
        409,
        "run_not_published",
    )
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "ecmwf", "run_id": "gfs-20261227T12Z", "location_id": "lagos-ng-la"},
        ),
        404,
        "run_not_found",
    )
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "run_id": "gfs-20990101T00Z", "location_id": "lagos-ng-la"},
        ),
        404,
        "run_not_found",
    )


def test_point_location_and_coordinate_validation(client) -> None:  # noqa: ANN001
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "lat": 9.0, "lon": 8.0, "location_id": "abuja-ng-fc"},
        ),
        422,
        "invalid_request",
    )
    _err(client.get(f"{PREFIX}/weather/point", params={"model": "gfs", "lat": 9.0}), 422, "location_required")
    _err(
        client.get(f"{PREFIX}/weather/point", params={"model": "gfs", "location_id": "atlantis"}),
        404,
        "location_not_found",
    )
    _err(
        client.get(f"{PREFIX}/weather/point", params={"model": "icon", "location_id": "abuja-ng-fc"}),
        422,
        "unknown_model",
    )
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "lat": 20.0, "lon": 8.0},
        ),
        422,
        "outside_grid",
    )
    _err(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "lat": 9.0, "lon": 8.0, "method": "cubic"},
        ),
        422,
        "invalid_request",
    )

    # Coordinate extraction is allowed inside the grid and reports its own basis.
    coord = _ok(
        client.get(f"{PREFIX}/weather/point", params={"model": "gfs", "lat": 9.0, "lon": 8.0})
    )
    assert coord["location"]["kind"] == "coordinates"
    assert coord["location"]["id"] is None
    assert coord["location"]["display_name"] == "9.000°, 8.000°"
    # Synthetic temperature = 25 + (lat-9) + (lon-9) + 0.1*lead: at (9, 8) = 24.0.
    assert coord["current"]["temperature_2m"] == 24.0
    assert coord["current"]["wind_speed_10m"] == 5.0

    nearest = _ok(
        client.get(
            f"{PREFIX}/weather/point",
            params={"model": "gfs", "lat": 8.6, "lon": 7.6, "method": "nearest"},
        )
    )
    # Nearest grid point is (9, 8): 25 + 0 - 1 + 0 = 24.0
    assert nearest["current"]["temperature_2m"] == 24.0
    assert nearest["meta"]["extraction"]["method"] == "nearest"
    assert "u, v" in nearest["meta"]["extraction"]["wind"]


def test_hourly_forecast_cadence_and_missing_values(client) -> None:  # noqa: ANN001
    gfs = _ok(
        client.get(
            f"{PREFIX}/weather/hourly",
            params={"model": "gfs", "location_id": "lagos-ng-la"},
        )
    )
    assert gfs["cadence_hours"] == 1
    assert gfs["cadence_minutes"] == 60
    assert gfs["hourly_complete"] is True
    assert gfs["step_count"] == 49
    assert len(gfs["series"]) == 49
    assert gfs["missing_steps"] == []
    assert "One-hour native steps" in gfs["cadence_note"]
    assert [e["lead_hours"] for e in gfs["series"][:4]] == [0, 1, 2, 3]
    assert gfs["series"][0]["precipitation_interval_mm"] is None
    assert gfs["series"][0]["precipitation_3h"] is None
    assert gfs["series"][1]["precipitation_interval_mm"] == 0.5
    assert gfs["series"][2]["precipitation_interval_mm"] == 0.5
    assert gfs["series"][3]["precipitation_interval_mm"] == 0.5
    assert gfs["series"][3]["precipitation_3h"] == 1.5
    assert gfs["series"][3]["temperature_2m"] == 17.1
    assert gfs["series"][3]["valid_time"] == "2026-12-27T15:00:00Z"
    assert gfs["series"][3]["valid_time_wat"] == "2026-12-27T16:00:00+01:00"
    assert "precipitation_3h" not in gfs["series"][1]  # 3-hourly companion only on 3-hour frames
    assert gfs["series"][3]["wind_speed_10m"] == 5.0
    assert gfs["series"][3]["wind_direction_10m"] == 217.0

    ecmwf = _ok(
        client.get(
            f"{PREFIX}/weather/hourly",
            params={"model": "ecmwf", "location_id": "lagos-ng-la"},
        )
    )
    assert ecmwf["cadence_hours"] == 3
    assert ecmwf["hourly_complete"] is False
    assert ecmwf["step_count"] == 17
    leads = [e["lead_hours"] for e in ecmwf["series"]]
    assert leads == list(range(0, 49, 3))
    assert 1 not in leads and 2 not in leads
    assert "3-hourly native model steps only" in ecmwf["cadence_note"]
    assert "no hourly values are implied" in ecmwf["cadence_note"]
    assert ecmwf["series"][0]["precipitation_interval_mm"] is None
    assert ecmwf["series"][1]["precipitation_interval_mm"] == 1.2
    assert ecmwf["series"][1]["precipitation_3h"] == 1.2
    assert ecmwf["series"][1]["interval_hours"] == 3
    assert ecmwf["series"][1]["temperature_2m"] == 16.1

    # Missing grid cell at lead 3 h / NE corner (lat 14, lon 15).
    # Bilinear at (13.5, 14.5) touches the missing corner and must return null.
    bilinear = _ok(
        client.get(
            f"{PREFIX}/weather/hourly",
            params={"model": "gfs", "lat": 13.5, "lon": 14.5, "method": "bilinear"},
        )
    )
    by_lead = {e["lead_hours"]: e for e in bilinear["series"]}
    assert by_lead[0]["temperature_2m"] == 35.0
    assert by_lead[3]["temperature_2m"] is None
    assert bilinear["missing_steps"] == [3]
    # A missing temperature does not null other variables computed from their own fields.
    assert by_lead[3]["wind_speed_10m"] == 5.0

    # Nearest picks (13, 14), which is not missing at lead 3 h: 25+4+5+0.3 = 34.3.
    nearest = _ok(
        client.get(
            f"{PREFIX}/weather/hourly",
            params={"model": "gfs", "lat": 13.4, "lon": 14.4, "method": "nearest"},
        )
    )
    nearest_by_lead = {e["lead_hours"]: e for e in nearest["series"]}
    assert nearest_by_lead[3]["temperature_2m"] == 34.3
    assert nearest["missing_steps"] == []


def test_daily_forecast_wat_semantics_via_api(client) -> None:  # noqa: ANN001
    gfs = _ok(
        client.get(
            f"{PREFIX}/weather/daily",
            params={"model": "gfs", "location_id": "lagos-ng-la"},
        )
    )
    assert gfs["timezone"] == "Africa/Lagos (WAT, UTC+1, no daylight saving)"
    assert gfs["sampling_cadence_hours"] == 1
    assert gfs["day_count"] == 3
    days = {d["date"]: d for d in gfs["days"]}
    assert list(days) == ["2026-12-27", "2026-12-28", "2026-12-29"]

    first = days["2026-12-27"]
    assert first["partial"] is True
    assert first["steps_included"] == 11 and first["steps_expected"] == 24
    assert first["precipitation_total_mm"] is None
    assert first["precipitation_complete"] is False
    assert first["precipitation_covered_hours"] == 11.0
    assert "11 of 24 hours" in first["precipitation_note"]
    assert first["first_valid_time_wat"] == "2026-12-27T13:00:00+01:00"

    full = days["2026-12-28"]
    assert full["partial"] is False
    assert full["steps_included"] == 24 and full["steps_expected"] == 24
    assert full["precipitation_complete"] is True
    assert full["precipitation_total_mm"] == 12.0
    assert full["precipitation_covered_hours"] == 24.0
    assert full["precipitation_intervals_inside"] == 24
    assert full["precipitation_note"] is None
    assert full["first_valid_time"] == "2026-12-27T23:00:00Z"
    assert full["first_valid_time_wat"] == "2026-12-28T00:00:00+01:00"
    assert full["last_valid_time_wat"] == "2026-12-28T23:00:00+01:00"
    assert full["temperature_min"] is not None and full["temperature_min"] < full["temperature_max"]

    last = days["2026-12-29"]
    assert last["partial"] is True
    assert last["steps_included"] == 14
    assert last["precipitation_total_mm"] is None
    assert last["precipitation_covered_hours"] == 13.0

    ecmwf = _ok(
        client.get(
            f"{PREFIX}/weather/daily",
            params={"model": "ecmwf", "location_id": "lagos-ng-la"},
        )
    )
    assert ecmwf["sampling_cadence_hours"] == 3
    assert "3-hourly model output" in ecmwf["sampling_note"]
    assert "True daily extremes may occur between 3-hourly samples." in ecmwf["sampling_note"]
    assert "completely and exactly cover" in ecmwf["precipitation_note"]
    assert "rather than being approximated or zero-filled" in ecmwf["precipitation_note"]
    edays = {d["date"]: d for d in ecmwf["days"]}
    assert list(edays) == ["2026-12-27", "2026-12-28", "2026-12-29"]
    assert [(d["steps_included"], d["steps_expected"], d["partial"]) for d in ecmwf["days"]] == [
        (6, 8, True),
        (8, 8, False),
        (3, 8, True),
    ]
    assert [d["precipitation_covered_hours"] for d in ecmwf["days"]] == [15.0, 21.0, 6.0]
    assert [d["precipitation_intervals_inside"] for d in ecmwf["days"]] == [5, 7, 2]
    for day in ecmwf["days"]:
        assert day["precipitation_total_mm"] is None
        assert day["precipitation_complete"] is False
        assert day["precipitation_note"]
    assert edays["2026-12-27"]["first_valid_time_wat"] == "2026-12-27T07:00:00+01:00"


# ---------------------------------------------------------------------------
# Maps
# ---------------------------------------------------------------------------


def test_map_layers_and_frames(client) -> None:  # noqa: ANN001
    layers = _ok(client.get(f"{PREFIX}/maps/layers"))
    by_id = {layer["id"]: layer for layer in layers["layers"]}
    assert set(by_id) == {
        "temperature_2m",
        "precipitation_3h",
        "wind_speed_10m",
        "relative_humidity_2m",
    }
    assert by_id["temperature_2m"]["units"] == "°C"
    assert by_id["temperature_2m"]["scale"]["type"] == "linear"
    assert by_id["precipitation_3h"]["units"] == "mm / 3 h"
    assert by_id["precipitation_3h"]["scale"]["type"] == "thresholds"
    assert by_id["wind_speed_10m"]["companion"]["id"] == "wind_direction_10m"
    assert all(layer.get("scale") for layer in layers["layers"])
    assert layers["frame_step_hours"] == 3
    assert layers["models"]["gfs"]["available"] is True
    assert layers["models"]["ecmwf"]["available"] is True
    assert "null" in layers["layers_note"]
    assert "European Centre for Medium-Range Weather Forecasts (ECMWF)" in (
        layers["attribution"]["ecmwf"]
    )
    assert "Natural Earth" in layers["attribution"]["geography"]

    gfs = _ok(client.get(f"{PREFIX}/maps/frames", params={"model": "gfs"}))
    assert gfs["frame_count"] == 17
    assert len(gfs["frames"]) == 17
    assert gfs["frame_step_hours"] == 3
    assert gfs["native_interval_hours"] == 1
    assert len(gfs["native_step_hours"]) == 49
    assert [f["lead_hours"] for f in gfs["frames"]] == list(range(0, 49, 3))
    frame0, frame1 = gfs["frames"][0], gfs["frames"][1]
    assert frame0["lead_hours"] == 0
    assert frame0["valid_time"] == "2026-12-27T12:00:00Z"
    assert frame0["valid_time_wat"] == "2026-12-27T13:00:00+01:00"
    assert "precipitation_3h" in frame0["missing_layers"]
    assert "precipitation_3h" not in frame0["available_layers"]
    assert frame1["lead_hours"] == 3
    assert frame1["missing_layers"] == []
    assert set(frame1["available_layers"]) == set(by_id)
    assert gfs["provenance"]["run_id"] == "gfs-20261227T12Z"
    assert gfs["layer_availability"]["precipitation_3h"]["missing_frame_lead_hours"] == [0]

    ecmwf = _ok(client.get(f"{PREFIX}/maps/frames", params={"model": "ecmwf"}))
    assert ecmwf["frame_count"] == 17
    assert ecmwf["native_interval_hours"] == 3
    assert len(ecmwf["native_step_hours"]) == 17
    assert ecmwf["provenance"]["run_id"] == "ecmwf-20261227T06Z"
    _err(client.get(f"{PREFIX}/maps/frames", params={"model": "icon"}), 422, "unknown_model")
    _err(
        client.get(f"{PREFIX}/maps/frames", params={"model": "gfs", "run_id": "gfs-20261220T00Z"}),
        409,
        "run_not_published",
    )


def test_map_field_temperature_missing_cells_and_provenance(client) -> None:  # noqa: ANN001
    field = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "temperature_2m", "lead_hours": 3},
        )
    )
    assert field["model_id"] == "gfs"
    assert field["run_id"] == "gfs-20261227T12Z"
    assert field["layer"]["id"] == "temperature_2m"
    assert field["layer"]["units"] == "°C"
    assert field["lead_hours"] == 3
    assert field["frame_index"] == 1
    assert field["valid_time"] == "2026-12-27T15:00:00Z"
    assert field["valid_time_wat"] == "2026-12-27T16:00:00+01:00"
    assert field["ny"] == 11 and field["nx"] == 13
    assert field["row_order"] == "north_to_south"
    assert field["col_order"] == "west_to_east"
    assert field["units"] == "°C"
    assert field["available"] is True
    assert field["missing_point_count"] == 1
    assert field["total_point_count"] == 143
    assert field["missing_reason"] is None
    assert len(field["values"]) == 143
    # Row 0 is northernmost (lat 14), columns west-to-east from lon 3.
    assert field["values"][:3] == [24.3, 25.3, 26.3]
    # Missing NE corner cell (lat 14, lon 15) is null at lead 3.
    assert field["values"][12] is None
    # Last row is southernmost (lat 4); last column is lon 15.
    assert field["values"][-1] == 26.3
    prov = field["provenance"]
    assert prov["run_id"] == "gfs-20261227T12Z"
    assert prov["is_latest_published"] is True
    assert prov["processing_version"] == "0.1.0"
    assert prov["native_interval_hours"] == 1
    assert prov["frame_step_hours"] == 3
    assert prov["grid"]["nx"] == 13
    assert "freshness" in prov

    # Selecting the same frame by valid_time returns the same grid.
    by_valid = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={
                "model": "gfs",
                "layer": "temperature_2m",
                "valid_time": "2026-12-27T15:00:00Z",
            },
        )
    )
    assert by_valid["lead_hours"] == 3
    assert by_valid["values"] == field["values"]
    assert by_valid["missing_point_count"] == 1

    # Lead 0 frame has no missing temperature cells.
    lead0 = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "temperature_2m", "lead_hours": 0},
        )
    )
    assert lead0["missing_point_count"] == 0
    assert lead0["values"][0] == 24.0
    assert None not in lead0["values"]


def test_map_field_precipitation_wind_and_validation(client) -> None:  # noqa: ANN001
    precip0 = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "precipitation_3h", "lead_hours": 0},
        )
    )
    assert precip0["available"] is False
    assert precip0["missing_point_count"] == 143
    assert precip0["total_point_count"] == 143
    assert len(precip0["values"]) == 143
    assert all(v is None for v in precip0["values"])
    assert "No precipitation accumulation ends at forecast step 0" in precip0["missing_reason"]
    assert precip0["units"] == "mm / 3 h"
    assert precip0["layer"]["kind"] == "accumulation"

    precip3_gfs = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "precipitation_3h", "lead_hours": 3},
        )
    )
    assert precip3_gfs["available"] is True
    assert precip3_gfs["missing_point_count"] == 0
    assert precip3_gfs["values"][0] == 1.5  # 3 hourly 0.5 mm intervals
    assert precip3_gfs["values"][-1] == 1.5

    precip3_ecmwf = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "ecmwf", "layer": "precipitation_3h", "lead_hours": 3},
        )
    )
    assert precip3_ecmwf["values"][0] == 1.2
    assert precip3_ecmwf["provenance"]["run_id"] == "ecmwf-20261227T06Z"

    wind = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "wind_speed_10m", "lead_hours": 3},
        )
    )
    assert wind["units"] == "m/s"
    assert wind["values"][0] == 5.0
    companion = wind["companion"]
    assert companion["parameter"] == "wind_direction_10m"
    assert companion["units"] == "degrees"
    assert companion["meaning"] == "direction_from"
    assert companion["values"][0] == 217.0
    assert companion["missing_point_count"] == 0
    assert "direction the wind blows FROM" in companion["note"]
    assert "direction + 180" in companion["note"]

    humidity = _ok(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "relative_humidity_2m", "lead_hours": 3},
        )
    )
    assert humidity["units"] == "%"
    assert humidity["values"][0] == 64.6  # 60 + 2*(14-9) + 1*(3-9) + 0.2*3

    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "wind_direction_10m", "lead_hours": 3},
        ),
        422,
        "unknown_layer",
    )
    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "temperature_2m"},
        ),
        422,
        "frame_required",
    )
    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={"model": "gfs", "layer": "temperature_2m", "lead_hours": 1},
        ),
        422,
        "frame_not_available",
    )
    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={
                "model": "gfs",
                "layer": "temperature_2m",
                "valid_time": "2026-12-27T16:00:00Z",
            },
        ),
        422,
        "frame_not_available",
    )
    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={
                "model": "gfs",
                "layer": "temperature_2m",
                "valid_time": "not-a-timestamp",
            },
        ),
        422,
        "invalid_valid_time",
    )
    _err(
        client.get(
            f"{PREFIX}/maps/field",
            params={
                "model": "gfs",
                "layer": "temperature_2m",
                "lead_hours": 3,
                "valid_time": "2026-12-27T18:00:00Z",
            },
        ),
        422,
        "conflicting_parameters",
    )


def test_overview_states_and_data_transparency(client) -> None:  # noqa: ANN001
    overview = _ok(client.get(f"{PREFIX}/weather/overview", params={"model": "gfs"}))
    assert len(overview["national_series"]) == 17
    assert overview["state_count"] == 2
    assert set(overview["states"]) == {"NG-LA", "NG-FC"}
    assert overview["states"]["NG-LA"]["series"][0]["lead_hours"] == 0
    assert overview["national_series"][0]["valid_time"] == "2026-12-27T12:00:00Z"
    assert overview["provenance"]["run_id"] == "gfs-20261227T12Z"
    assert "not observations" in overview["methodology"]["note"]
    assert overview["units"]["precipitation_3h"] == "mm / 3 h"

    single = _ok(
        client.get(
            f"{PREFIX}/weather/overview",
            params={"model": "gfs", "state": "ng-la"},
        )
    )
    assert list(single["states"]) == ["NG-LA"]
    assert single["national_series"]
    _err(
        client.get(
            f"{PREFIX}/weather/overview",
            params={"model": "gfs", "state": "NG-XX"},
        ),
        404,
        "state_not_found",
    )
    _err(
        client.get(f"{PREFIX}/weather/overview", params={"model": "icon"}),
        422,
        "unknown_model",
    )

    sources = _ok(client.get(f"{PREFIX}/data/sources"))
    by_source = {s["id"]: s for s in sources["sources"]}
    assert set(by_source) == {"noaa_gfs_nomads", "ecmwf_open_data", "natural_earth"}
    assert by_source["noaa_gfs_nomads"]["licence"] == "Public domain (U.S. Government work)"
    assert by_source["ecmwf_open_data"]["licence"] == "CC BY 4.0"
    assert "European Centre for Medium-Range Weather Forecasts (ECMWF)" in (
        by_source["ecmwf_open_data"]["attribution"]
    )
    assert sources["geography"]["name"] == "Natural Earth"
    assert sources["geography"]["version"] == "v5.1.2"
    assert sources["parameter_config"]["version"] == "0.1.0"
    assert sources["processing_version"] == "0.1.0"
    assert sources["freshness_policy"]["current_max_age_hours_from_init"] == 8.0
    assert sources["time_conventions"]["storage"] == "UTC"
    assert "WAT" in sources["time_conventions"]["display_default"]
    assert "not observations" in sources["disclaimers"]["forecast"]
    assert "not affiliated" in sources["disclaimers"]["independence"]
    assert "not integrated in this milestone" in sources["disclaimers"]["alerts"]

    alerts = _ok(client.get(f"{PREFIX}/alerts"))
    assert alerts["alerts"] == []
    assert alerts["count"] == 0
    assert alerts["official_feeds_integrated"] is False
    assert "not integrated" in alerts["status_note"]
    assert "NiMet" in alerts["disclaimer"]


# ---------------------------------------------------------------------------
# Model comparison
# ---------------------------------------------------------------------------


def test_compare_models_common_valid_times_and_lead_offsets(client) -> None:  # noqa: ANN001
    comparison = _ok(client.get(f"{PREFIX}/models/compare"))
    assert comparison["compatible"] is True
    assert [m["model_id"] for m in comparison["models"]] == ["gfs", "ecmwf"]
    by_model = {m["model_id"]: m for m in comparison["models"]}
    assert by_model["gfs"]["run_id"] == "gfs-20261227T12Z"
    assert by_model["ecmwf"]["run_id"] == "ecmwf-20261227T06Z"
    assert by_model["gfs"]["native_interval_hours"] == 1
    assert by_model["ecmwf"]["native_interval_hours"] == 3
    assert comparison["common_valid_time_count"] == 15
    assert comparison["common_frame_valid_time_count"] == 15
    assert comparison["common_valid_times"][0] == "2026-12-27T12:00:00Z"
    assert comparison["common_valid_times"][-1] == "2026-12-29T06:00:00Z"
    # ECMWF init 06Z vs GFS init 12Z: the same valid time has a 6 h lead offset.
    offsets = comparison["lead_hours_by_common_frame"]
    assert offsets["2026-12-27T12:00:00Z"] == {"gfs": 0, "ecmwf": 6}
    assert offsets["2026-12-29T06:00:00Z"] == {"gfs": 42, "ecmwf": 48}
    assert comparison["compare_parameters"] == [
        "temperature_2m",
        "relative_humidity_2m",
        "wind_speed_10m",
        "precipitation_3h",
    ]
    assert set(comparison["parameters"]) == set(comparison["compare_parameters"])
    assert comparison["grid"]["nx"] == 13 and comparison["grid"]["ny"] == 11
    assert set(comparison["provenance"]) == {"gfs", "ecmwf"}
    assert comparison["provenance"]["gfs"]["run_id"] == "gfs-20261227T12Z"
    assert "Native step cadence differs and can change over the horizon" in comparison["comparison_note"]
    assert "common native map frames" in comparison["comparison_note"]
    assert "6-hourly ECMWF frames" in comparison["comparison_note"]
    assert "not observations" in comparison["forecast_disclaimer"]

    # Reversed order is accepted and uses the same shared runs.
    reversed_pair = _ok(client.get(f"{PREFIX}/models/compare", params={"models": "ecmwf,gfs"}))
    assert [m["model_id"] for m in reversed_pair["models"]] == ["ecmwf", "gfs"]
    assert reversed_pair["common_valid_time_count"] == 15


def test_compare_models_rejects_bad_arguments(client) -> None:  # noqa: ANN001
    _err(client.get(f"{PREFIX}/models/compare", params={"models": "gfs"}), 422, "invalid_compare_models")
    _err(client.get(f"{PREFIX}/models/compare", params={"models": "gfs,gfs"}), 422, "invalid_compare_models")
    _err(client.get(f"{PREFIX}/models/compare", params={"models": "gfs,icon"}), 422, "unknown_model")
    _err(
        client.get(f"{PREFIX}/models/compare", params={"models": "gfs,ecmwf,icon"}),
        422,
        "invalid_compare_models",
    )


def test_compare_field_values_common_times_and_errors(client) -> None:  # noqa: ANN001
    field = _ok(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "temperature_2m", "valid_time": "2026-12-27T12:00:00Z"},
        )
    )
    assert field["parameter"]["id"] == "temperature_2m"
    assert field["valid_time"] == "2026-12-27T12:00:00Z"
    assert field["valid_time_wat"] == "2026-12-27T13:00:00+01:00"
    assert field["ny"] == 11 and field["nx"] == 13
    assert field["row_order"] == "north_to_south"
    models = field["models"]
    assert models["gfs"]["lead_hours"] == 0
    assert models["ecmwf"]["lead_hours"] == 6
    assert models["gfs"]["run_id"] == "gfs-20261227T12Z"
    assert models["ecmwf"]["run_id"] == "ecmwf-20261227T06Z"
    assert models["gfs"]["values"][0] == 24.0
    assert models["ecmwf"]["values"][0] == 23.6
    assert models["gfs"]["missing_point_count"] == 0
    assert models["gfs"]["available"] is True
    assert "not model errors" in field["comparison_note"]
    assert "no verification against observations" in field["comparison_note"]

    # At 15Z GFS lead 3 has the injected missing NE cell; values stay null in compare too.
    at_15 = _ok(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "temperature_2m", "valid_time": "2026-12-27T15:00:00Z"},
        )
    )
    assert at_15["models"]["gfs"]["lead_hours"] == 3
    assert at_15["models"]["ecmwf"]["lead_hours"] == 9
    assert at_15["models"]["gfs"]["missing_point_count"] == 1
    assert at_15["models"]["gfs"]["values"][12] is None
    assert at_15["models"]["ecmwf"]["missing_point_count"] == 0

    # Wind comparison includes the direction companion for both models.
    wind = _ok(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "wind_speed_10m", "valid_time": "2026-12-27T12:00:00Z"},
        )
    )
    assert wind["models"]["gfs"]["values"][0] == 5.0
    assert wind["models"]["ecmwf"]["values"][0] == 5.0
    assert wind["models"]["gfs"]["companion"]["parameter"] == "wind_direction_10m"
    assert wind["models"]["gfs"]["companion"]["values"][0] == 217.0
    assert wind["models"]["ecmwf"]["companion"]["values"][0] == 180.0

    # Precipitation at GFS lead 0 is unavailable/null, while ECMWF lead 6 has a value.
    precip = _ok(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "precipitation_3h", "valid_time": "2026-12-27T12:00:00Z"},
        )
    )
    assert precip["models"]["gfs"]["available"] is False
    assert all(v is None for v in precip["models"]["gfs"]["values"])
    assert "No precipitation accumulation ends at forecast step 0" in (
        precip["models"]["gfs"]["missing_reason"]
    )
    assert precip["models"]["ecmwf"]["available"] is True
    assert precip["models"]["ecmwf"]["values"][0] == 1.2

    _err(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "wind_direction_10m", "valid_time": "2026-12-27T12:00:00Z"},
        ),
        422,
        "unsupported_compare_parameter",
    )
    _err(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "temperature_2m", "valid_time": "not-a-time"},
        ),
        422,
        "invalid_valid_time",
    )
    # 13Z is a GFS native step but not a common 3-hourly frame with ECMWF.
    _err(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "temperature_2m", "valid_time": "2026-12-27T13:00:00Z"},
        ),
        422,
        "valid_time_not_comparable",
    )
    _err(
        client.get(
            f"{PREFIX}/models/compare/field",
            params={
                "parameter": "temperature_2m",
                "valid_time": "2026-12-27T12:00:00Z",
                "models": "gfs,gfs",
            },
        ),
        422,
        "invalid_compare_models",
    )


def test_compare_refuses_non_identical_grids(env: SyntheticEnv) -> None:
    # Mutate the stored ECMWF metadata before any request caches it; the API must
    # refuse cell-by-cell comparison rather than interpolating or misaligning grids.
    key = "processed/ecmwf/ecmwf-20261227T06Z/metadata.json"
    meta = env.storage.read_json(key)
    meta["grid"]["nx"] = 14
    env.storage.write_json(key, meta)
    err = _err(env.client.get(f"{PREFIX}/models/compare"), 422, "models_not_comparable")
    assert err["details"]["reason"] == "grid_mismatch"
    err_field = _err(
        env.client.get(
            f"{PREFIX}/models/compare/field",
            params={"parameter": "temperature_2m", "valid_time": "2026-12-27T12:00:00Z"},
        ),
        422,
        "models_not_comparable",
    )
    assert err_field["details"]["reason"] == "grid_mismatch"


def test_openapi_and_root_endpoints(client) -> None:  # noqa: ANN001
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["api"] == "/api/v1"
    schema = client.get("/api/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    for path in (
        "/api/v1/health",
        "/api/v1/weather/hourly",
        "/api/v1/weather/daily",
        "/api/v1/maps/field",
        "/api/v1/models/compare/field",
        "/api/v1/locations/lgas",
    ):
        assert path in paths
    docs = client.get("/api/docs")
    assert docs.status_code == 200
    assert "Swagger UI" in docs.text
