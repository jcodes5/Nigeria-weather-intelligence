"""FastAPI dependency helpers."""

from __future__ import annotations

from fastapi import Request

from .service import ForecastService


def get_service(request: Request) -> ForecastService:
    return request.app.state.service
