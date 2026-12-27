"""Point, hourly, daily and national overview forecast routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query

from ..deps import get_service
from ..errors import ok_body
from ..service import ForecastService

router = APIRouter()

MODEL_QUERY = Query("gfs", description="Model id: gfs or ecmwf (default gfs)")
RUN_QUERY = Query(None, description="Explicit run id; defaults to the latest published run")
LOCATION_QUERY = Query(None, description="Location id from /locations/search or /locations/states")
LAT_QUERY = Query(None, description="Latitude in degrees (with lon), inside the Nigeria grid")
LON_QUERY = Query(None, description="Longitude in degrees (with lat), inside the Nigeria grid")
METHOD_QUERY = Query("bilinear", description="Grid extraction method: bilinear or nearest")


@router.get("/weather/overview", summary="National and state forecast summary statistics")
def overview(
    model: str = MODEL_QUERY,
    run_id: str | None = RUN_QUERY,
    state: str | None = Query(
        None, description="Optional ISO 3166-2:NG code to return a single state's series"
    ),
    service: ForecastService = Depends(get_service),
):
    return ok_body(service.overview(model=model, run_id=run_id, state=state))


@router.get("/weather/point", summary="Point forecast snapshot at model initialisation")
def point_forecast(
    model: str = MODEL_QUERY,
    run_id: str | None = RUN_QUERY,
    location_id: str | None = LOCATION_QUERY,
    lat: float | None = LAT_QUERY,
    lon: float | None = LON_QUERY,
    method: Literal["bilinear", "nearest"] = METHOD_QUERY,
    service: ForecastService = Depends(get_service),
):
    return ok_body(
        service.point_forecast(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
    )


@router.get("/weather/hourly", summary="Point forecast time series at native model steps")
def hourly_forecast(
    model: str = MODEL_QUERY,
    run_id: str | None = RUN_QUERY,
    location_id: str | None = LOCATION_QUERY,
    lat: float | None = LAT_QUERY,
    lon: float | None = LON_QUERY,
    method: Literal["bilinear", "nearest"] = METHOD_QUERY,
    service: ForecastService = Depends(get_service),
):
    return ok_body(
        service.hourly_forecast(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
    )


@router.get("/weather/daily", summary="Point forecast daily summaries in West Africa Time")
def daily_forecast(
    model: str = MODEL_QUERY,
    run_id: str | None = RUN_QUERY,
    location_id: str | None = LOCATION_QUERY,
    lat: float | None = LAT_QUERY,
    lon: float | None = LON_QUERY,
    method: Literal["bilinear", "nearest"] = METHOD_QUERY,
    service: ForecastService = Depends(get_service),
):
    return ok_body(
        service.daily_forecast(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
    )
