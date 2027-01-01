"""Ingestion orchestration with idempotent run/state tracking."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from nwi_core.config import Settings, get_settings
from nwi_core.db import (
    JOB_FAILED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    RUN_DISCOVERED,
    RUN_DOWNLOADING,
    RUN_FAILED,
    RUN_PUBLISHED,
    RUN_VALIDATING,
    Database,
    ForecastProduct,
    ForecastRun,
    ProcessingJob,
    init_database,
)
from nwi_core.parameters import get_registry
from nwi_core.storage import ObjectStorage, get_storage
from nwi_core.timeutil import ensure_utc, format_cycle_id, iso_utc, utcnow

from .base import ForecastProviderError
from .ecmwf import EcmwfProvider, ecmwf_planned_steps
from .gfs import GfsProvider, gfs_planned_steps
from .http import HttpClient
from .validation import ManifestError, validate_and_build_manifest

SUPPORTED_MODELS = ("gfs", "ecmwf")


def make_provider(model_id: str, settings: Settings, http: HttpClient):
    if model_id == "gfs":
        return GfsProvider(settings, http)
    if model_id == "ecmwf":
        return EcmwfProvider(settings, http)
    raise ValueError(f"Unsupported model: {model_id}")


def native_steps_for_model(model_id: str, lead_hours: int) -> list[int]:
    if model_id == "gfs":
        return gfs_planned_steps(lead_hours)
    if model_id == "ecmwf":
        return ecmwf_planned_steps(lead_hours)
    raise ValueError(f"Unsupported model: {model_id}")


def map_steps_for_model(model_id: str, lead_hours: int) -> list[int]:
    """Map frames are every native step that falls on the 3-hourly grid.

    GFS 0..120 hourly -> 3-hourly frames; GFS 123..168 3-hourly -> every frame.
    ECMWF 0..144 3-hourly -> every native step; ECMWF 150..168 6-hourly steps
    are kept as native frames (weather layers available, 3 h precipitation
    unavailable) rather than inventing missing 3-hourly steps.
    """
    steps = native_steps_for_model(model_id, lead_hours)
    frame_step = 3
    return [s for s in steps if s % frame_step == 0]


def ingest_model(
    model_id: str,
    *,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    http: HttpClient | None = None,
    init_time: datetime | None = None,
    lead_hours: int | None = None,
    now: datetime | None = None,
    force: bool = False,
    attempt: int = 1,
    log=print,
) -> dict[str, Any]:
    """Discover, download and validate one model cycle.

    Returns a summary dict with ``status`` in {validated, skipped, failed}.
    Failures are recorded on the run and job rows; the last previously
    published cycle is never modified by a failed newer run. ``attempt`` is
    recorded on the processing job so retries are traceable.
    """
    if model_id not in SUPPORTED_MODELS:
        raise ValueError(f"Unsupported model: {model_id}")
    settings = settings or get_settings()
    lead_hours = int(lead_hours or settings.ingest_lead_hours)
    storage = storage or get_storage(settings)
    db = db or init_database(settings)
    registry = get_registry(settings)
    own_http = http is None
    http = http or HttpClient(
        timeout=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
        backoff_seconds=settings.http_backoff_seconds,
    )
    provider = make_provider(model_id, settings, http)
    run_id: str | None = None
    job_id: str | None = None
    resolved_init_time: datetime | None = None
    previous_published_snapshot: dict | None = None

    def _record_failure(exc: Exception) -> dict[str, Any]:
        error_text = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, (ForecastProviderError, ManifestError, OSError, ValueError)):
            log(f"[{model_id}] {run_id} FAILED: {error_text}")
        else:
            log(f"[{model_id}] {run_id} FAILED (unexpected): {error_text}")
        with db.session() as session:
            if run_id is not None:
                run = session.get(ForecastRun, run_id)
                if run is not None:
                    if previous_published_snapshot is not None:
                        # Preserve the last good published run on forced re-ingest failure.
                        for key, value in previous_published_snapshot.items():
                            setattr(run, key, value)
                    else:
                        run.status = RUN_FAILED
                        run.error_message = error_text[:2000]
                    run.updated_at = utcnow()
            if job_id is not None:
                job = session.get(ProcessingJob, job_id)
                if job:
                    job.state = JOB_FAILED
                    job.finished_at = utcnow()
                    job.error = error_text[:2000]
        return {
            "status": "failed",
            "run_id": run_id,
            "model_id": model_id,
            "init_time": iso_utc(resolved_init_time) if resolved_init_time else None,
            "job_id": job_id,
            "attempt": attempt,
            "error": error_text,
        }

    try:
        if init_time is None:
            init_time = provider.discover_latest_cycle(lead_hours, now=now)
        init_time = ensure_utc(init_time)
        resolved_init_time = init_time
        run_id = format_cycle_id(model_id, init_time)
        native_steps = provider.planned_steps(lead_hours)

        # Idempotency: a published run covering the requested horizon is not
        # re-ingested unless forced. If the published run has a shorter
        # horizon than requested (e.g. an earlier smoke-test run), it is
        # re-ingested and the previous snapshot restored on failure.
        with db.session() as session:
            run = session.get(ForecastRun, run_id)
            if (
                run is not None
                and run.status == RUN_PUBLISHED
                and not force
                and run.lead_hours == lead_hours
                and len(run.native_steps or []) == len(native_steps)
            ):
                return {
                    "status": "skipped",
                    "run_id": run_id,
                    "model_id": model_id,
                    "init_time": iso_utc(init_time),
                    "job_id": None,
                    "attempt": attempt,
                    "reason": "run already published for this horizon (use --force to re-ingest)",
                }
            if run is not None and run.status == RUN_PUBLISHED:
                previous_published_snapshot = {
                    "status": run.status,
                    "published_at": run.published_at,
                    "last_successful_update": run.last_successful_update,
                    "error_message": run.error_message,
                    "lead_hours": run.lead_hours,
                    "native_steps": run.native_steps,
                    "map_steps": run.map_steps,
                    "run_metadata": run.run_metadata,
                }
            if run is None:
                run = ForecastRun(
                    id=run_id,
                    model_id=model_id,
                    init_time=init_time,
                    status=RUN_DISCOVERED,
                    processing_version=settings.processing_version,
                )
                session.add(run)
            run.status = RUN_DOWNLOADING
            run.error_message = None
            run.processing_version = settings.processing_version
            run.updated_at = utcnow()
            job = ProcessingJob(
                id=uuid.uuid4().hex,
                job_type="ingest",
                run_id=run_id,
                model_id=model_id,
                state=JOB_RUNNING,
                attempts=attempt,
                started_at=utcnow(),
                input_json={
                    "init_time": iso_utc(init_time),
                    "lead_hours": lead_hours,
                    "force": force,
                    "provider": model_id,
                    "attempt": attempt,
                },
            )
            session.add(job)
            job_id = job.id

        log(
            f"[{model_id}] ingesting {run_id} (lead {lead_hours} h, "
            f"{len(native_steps)} native steps, {len(map_steps_for_model(model_id, lead_hours))} map frames)"
        )
        try:
            artifacts = provider.fetch_cycle(init_time, lead_hours, storage, log=log)

            with db.session() as session:
                run = session.get(ForecastRun, run_id)
                assert run is not None
                run.status = RUN_VALIDATING
                run.updated_at = utcnow()

            manifest = validate_and_build_manifest(
                model_id=model_id,
                init_time=init_time,
                lead_hours=lead_hours,
                native_step_hours=native_steps,
                map_step_hours=map_steps_for_model(model_id, lead_hours),
                artifacts=artifacts,
                settings=settings,
                registry=registry,
                storage=storage,
            )
            manifest_key = storage.write_json(f"raw/{model_id}/{run_id}/manifest.json", manifest)

            with db.session() as session:
                run = session.get(ForecastRun, run_id)
                assert run is not None
                run.status = RUN_VALIDATING  # validated, awaiting processing worker
                run.updated_at = utcnow()
                run.lead_hours = lead_hours
                run.native_steps = manifest["native_step_hours"]
                run.map_steps = manifest["map_step_hours"]
                run.run_metadata = {
                    "grid": manifest["grid"],
                    "provider": manifest["provider"],
                    "manifest_uri": manifest_key,
                    "validation": manifest["validation"],
                    "native_step_hours": manifest["native_step_hours"],
                    "map_step_hours": manifest["map_step_hours"],
                    "total_raw_bytes": sum(s["size_bytes"] for s in manifest["steps"]),
                    "step_count": len(manifest["steps"]),
                }
                existing = (
                    session.query(ForecastProduct)
                    .filter_by(run_id=run_id, product_type="manifest")
                    .one_or_none()
                )
                if existing is None:
                    session.add(
                        ForecastProduct(
                            run_id=run_id,
                            parameter="raw_manifest",
                            product_type="manifest",
                            status="PUBLISHED",
                            storage_uri=manifest_key,
                            units=None,
                            product_metadata={"steps": len(manifest["steps"])},
                        )
                    )
                else:
                    existing.storage_uri = manifest_key
                    existing.status = "PUBLISHED"
                job = session.get(ProcessingJob, job_id)
                if job:
                    job.state = JOB_SUCCEEDED
                    job.finished_at = utcnow()
                    job.error = None

            log(
                f"[{model_id}] {run_id} validated: {len(manifest['steps'])} steps, "
                f"{sum(s['size_bytes'] for s in manifest['steps']):,} raw bytes"
            )
            return {
                "status": "validated",
                "run_id": run_id,
                "model_id": model_id,
                "init_time": iso_utc(init_time),
                "job_id": job_id,
                "attempt": attempt,
                "steps": len(manifest["steps"]),
                "raw_bytes": sum(s["size_bytes"] for s in manifest["steps"]),
                "warnings": manifest["validation"]["warnings"],
                "manifest_uri": manifest_key,
            }
        except Exception as exc:
            return _record_failure(exc)

    except Exception as exc:
        # Failures before a run/job row exists (e.g. cycle discovery outage).
        return _record_failure(exc)
    finally:
        if own_http:
            http.close()


def discover_cycle(model_id: str, settings: Settings | None = None, lead_hours: int | None = None) -> dict:
    settings = settings or get_settings()
    lead_hours = int(lead_hours or settings.ingest_lead_hours)
    http = HttpClient(
        timeout=settings.http_timeout_seconds,
        max_retries=settings.http_max_retries,
        backoff_seconds=settings.http_backoff_seconds,
    )
    try:
        provider = make_provider(model_id, settings, http)
        init_time = provider.discover_latest_cycle(lead_hours)
        return {
            "model_id": model_id,
            "init_time": iso_utc(init_time),
            "run_id": format_cycle_id(model_id, init_time),
            "lead_hours": lead_hours,
            "native_steps": len(provider.planned_steps(lead_hours)),
        }
    finally:
        http.close()
