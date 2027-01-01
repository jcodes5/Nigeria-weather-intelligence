"""FastAPI application factory for the Nigeria Weather Intelligence API."""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from nwi_core.config import Settings, get_settings
from nwi_core.db import Database, init_database
from nwi_core.storage import ObjectStorage, get_storage

request_logger = logging.getLogger("nwi.api.request")

from . import __version__
from .errors import install_error_handlers
from .rate_limit import install_rate_limit
from .routers import locations, maps, system, weather
from .service import ForecastService

API_PREFIX = "/api/v1"

DESCRIPTION = """
Nigeria Weather Intelligence (NWI) versioned public API.

* Independent platform: not affiliated with NiMet or any data provider.
* All timestamps are stored and returned in UTC unless a field name ends in `_wat`
  (West Africa Time, UTC+1).
* Forecast values are numerical weather prediction model output, not observations.
* Missing values are `null`; they are never zero-filled.
* Successful responses use `{"data": ..., "meta": ...}`; errors use
  `{"error": {"code", "message", "details"}, "meta": ...}`.
""".strip()


def create_app(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    db = db or init_database(settings)
    storage = storage or get_storage(settings)
    service = ForecastService(settings, db, storage)

    app = FastAPI(
        title="Nigeria Weather Intelligence API",
        description=DESCRIPTION,
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.db = db
    app.state.storage = storage
    app.state.service = service

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    # Ordering (last added = outermost for Starlette): request logging ->
    # CORS -> rate limit -> GZip -> routes, so 429 responses still receive CORS,
    # request-ID and security headers and are logged.
    install_rate_limit(app, settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["*"],
    )
    install_error_handlers(app)

    @app.middleware("http")
    async def request_logging(request: Request, call_next):  # noqa: ANN001
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            request_logger.info(
                "http request",
                extra={
                    "event": "http.request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=(), payment=()"
        )
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    for router in (system.router, locations.router, weather.router, maps.router):
        app.include_router(router, prefix=API_PREFIX)

    @app.get("/", include_in_schema=False)
    def root():
        return {
            "service": "nwi-api",
            "api": API_PREFIX,
            "docs": "/api/docs",
            "health": f"{API_PREFIX}/health",
        }

    return app


app = create_app()
