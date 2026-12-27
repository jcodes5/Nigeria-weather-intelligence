"""Locations, gazetteer search and geography routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import get_service
from ..errors import ok_body
from ..service import ForecastService

router = APIRouter()


@router.get("/locations/states", summary="36 states and the FCT")
def list_states(service: ForecastService = Depends(get_service)):
    return ok_body(service.list_states())


@router.get("/locations/places", summary="Curated capitals, cities and towns")
def list_places(service: ForecastService = Depends(get_service)):
    return ok_body(service.list_places())


@router.get("/locations/search", summary="Search states, capitals, cities and towns")
def search_locations(
    q: str = Query(..., min_length=1, max_length=80, description="Place or state name"),
    limit: int = Query(10, ge=1, le=25),
    service: ForecastService = Depends(get_service),
):
    return ok_body(service.search_locations(q, limit=limit))


@router.get("/locations/lgas", summary="Local Government Area boundaries (not yet available)")
def list_lgas(service: ForecastService = Depends(get_service)):
    service.lga_unavailable()


@router.get("/geo/states", summary="Nigeria states/FCT boundary GeoJSON")
def geo_states(service: ForecastService = Depends(get_service)):
    return ok_body(service.geo_states())


@router.get("/geo/countries", summary="West Africa country boundary GeoJSON")
def geo_countries(service: ForecastService = Depends(get_service)):
    return ok_body(service.geo_countries())


@router.get("/geo/places", summary="Gazetteer places")
def geo_places(service: ForecastService = Depends(get_service)):
    return ok_body(service.geo_places())
