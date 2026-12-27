"""Health, models, comparison, exports and alerts routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import get_service
from ..errors import ok_body
from ..service import ForecastService

router = APIRouter()


@router.get("/health", summary="Service health")
def health(service: ForecastService = Depends(get_service)):
    return ok_body(service.health())


@router.get("/models", summary="Available forecast models and parameters")
def list_models(service: ForecastService = Depends(get_service)):
    return ok_body(service.list_models())


@router.get("/models/runs", summary="Forecast runs and their lifecycle status")
def list_runs(
    model: str | None = Query(None, description="Filter by model id (gfs or ecmwf)"),
    status: str | None = Query(
        None,
        description="Filter by lifecycle status (PUBLISHED, SUPERSEDED, FAILED, ...)",
    ),
    limit: int = Query(20, ge=1, le=100),
    service: ForecastService = Depends(get_service),
):
    return ok_body(service.list_runs(model=model, status=status, limit=limit))


@router.get("/models/compare", summary="Compare the latest published runs of two models")
def compare_models(
    models: str | None = Query(
        None,
        description="Comma-separated pair of model ids; defaults to gfs,ecmwf",
    ),
    service: ForecastService = Depends(get_service),
):
    return ok_body(service.compare_models(models=models))


@router.get("/models/compare/field", summary="Field values from both models at a common valid time")
def compare_field(
    parameter: str = Query(..., description="Comparable parameter id, e.g. temperature_2m"),
    valid_time: str = Query(..., description="Common valid time (ISO 8601 UTC)"),
    models: str | None = Query(None, description="Comma-separated pair of model ids"),
    service: ForecastService = Depends(get_service),
):
    return ok_body(
        service.compare_field(parameter=parameter, valid_time=valid_time, models=models)
    )


@router.get("/data/sources", summary="Data sources, licences, conventions and disclaimers")
def data_sources(service: ForecastService = Depends(get_service)):
    return ok_body(service.data_sources())


@router.get("/alerts", summary="Official alerts and advisories")
def alerts(service: ForecastService = Depends(get_service)):
    return ok_body(service.alerts())
