"""Map layers, frames and gridded field routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import get_service
from ..errors import ok_body
from ..service import ForecastService

router = APIRouter()


@router.get("/maps/layers", summary="Map layer metadata, legends and color scales")
def map_layers(service: ForecastService = Depends(get_service)):
    return ok_body(service.map_layers())


@router.get("/maps/frames", summary="Timeline frames and layer availability for a run")
def map_frames(
    model: str = Query("gfs", description="Model id: gfs or ecmwf"),
    run_id: str | None = Query(None, description="Explicit run id; defaults to latest published"),
    service: ForecastService = Depends(get_service),
):
    return ok_body(service.map_frames(model=model, run_id=run_id))


@router.get("/maps/field", summary="Gridded values for one layer and forecast frame")
def map_field(
    layer: str = Query(..., description="Layer id: temperature_2m, precipitation_3h, wind_speed_10m, relative_humidity_2m"),
    model: str = Query("gfs", description="Model id: gfs or ecmwf"),
    run_id: str | None = Query(None, description="Explicit run id; defaults to latest published"),
    lead_hours: int | None = Query(None, description="Forecast lead hour of a 3-hourly frame"),
    valid_time: str | None = Query(None, description="Valid time (ISO 8601 UTC) of a 3-hourly frame"),
    service: ForecastService = Depends(get_service),
):
    return ok_body(
        service.map_field(
            model=model,
            run_id=run_id,
            layer=layer,
            lead_hours=lead_hours,
            valid_time=valid_time,
        )
    )
