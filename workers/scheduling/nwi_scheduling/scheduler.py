"""Scheduler tick/loop, bounded retries, dead-letter marking and recovery.

``run_pipeline`` is the single-shot orchestrator; ``scheduler_tick`` adds
overlap-safe recovery of abandoned runs, retention and the ingest->process
pipeline; ``scheduler_loop`` repeats ticks at a fixed interval for the
container/daemon entry point.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from nwi_core.config import Settings, get_settings
from nwi_core.db import (
    JOB_DEAD_LETTER,
    JOB_RETRYING,
    RUN_FAILED,
    RUN_PROCESSING,
    RUN_PUBLISHED,
    RUN_VALIDATING,
    Database,
    ForecastRun,
    ProcessingJob,
    init_database,
)
from nwi_core.locking import pipeline_lock
from nwi_core.storage import ObjectStorage, get_storage
from nwi_core.timeutil import ensure_utc, iso_utc, utcnow
from nwi_ingestion.pipeline import SUPPORTED_MODELS, ingest_model
from nwi_processing.pipeline import process_run

from .retention import run_retention

logger = logging.getLogger("nwi.scheduler")


def _set_job_state(db: Database, job_id: str, state: str, *, finished: bool) -> None:
    with db.session() as session:
        job = session.get(ProcessingJob, job_id)
        if job is None:
            return
        job.state = state
        if finished:
            job.finished_at = utcnow()
        else:
            job.finished_at = None


def _run_stage_with_retries(
    *,
    stage_fn: Callable[[int], dict[str, Any]],
    success_statuses: set[str],
    max_attempts: int,
    backoff_seconds: float,
    sleep: Callable[[float], None],
    db: Database,
    model_id: str,
    stage: str,
    log: Callable[[str], None],
) -> tuple[dict[str, Any], int, list[str]]:
    """Run one stage with bounded attempts and exponential backoff.

    Each attempt already records a ProcessingJob row inside the worker. When
    an attempt fails and retries remain, the job is marked RETRYING; when the
    final attempt fails it is marked DEAD_LETTER.
    """
    attempts = max(1, int(max_attempts))
    result: dict[str, Any] = {}
    job_ids: list[str] = []
    for attempt in range(1, attempts + 1):
        result = stage_fn(attempt)
        job_id = result.get("job_id")
        if job_id:
            job_ids.append(job_id)
        status = result.get("status")
        if status in success_statuses:
            return result, attempt, job_ids
        if attempt < attempts:
            if job_id:
                _set_job_state(db, job_id, JOB_RETRYING, finished=False)
            delay = max(0.0, float(backoff_seconds)) * (2 ** (attempt - 1))
            log(
                f"[{model_id}] {stage} attempt {attempt}/{attempts} failed "
                f"({status}); retrying in {delay:.1f}s"
            )
            if delay > 0:
                sleep(delay)
            continue
        if job_id:
            _set_job_state(db, job_id, JOB_DEAD_LETTER, finished=True)
        log(f"[{model_id}] {stage} attempt {attempt}/{attempts} failed; marked DEAD_LETTER")
    return result, attempts, job_ids


def run_pipeline(
    *,
    models: list[str],
    lead_hours: int | None = None,
    force: bool = False,
    init_time: datetime | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    max_attempts: int | None = None,
    retry_backoff_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    respect_lock: bool = True,
    log=print,
) -> dict:
    settings = settings or get_settings()
    lead_hours = int(lead_hours or settings.ingest_lead_hours)
    db = db or init_database(settings)
    storage = storage or get_storage(settings)
    started_at = utcnow()
    attempts = int(max_attempts if max_attempts is not None else settings.pipeline_max_attempts)
    backoff = float(
        retry_backoff_seconds
        if retry_backoff_seconds is not None
        else settings.pipeline_retry_backoff_seconds
    )

    def _execute() -> dict:
        results: dict[str, dict] = {}
        all_ok = True

        for model_id in models:
            log(f"\n=== {model_id}: ingest + validate (lead {lead_hours} h) ===")
            pinned_init_time: datetime | None = init_time

            def _ingest(attempt_no: int) -> dict[str, Any]:
                nonlocal pinned_init_time
                outcome = ingest_model(
                    model_id,
                    settings=settings,
                    db=db,
                    storage=storage,
                    init_time=pinned_init_time,
                    lead_hours=lead_hours,
                    now=now,
                    force=force,
                    attempt=attempt_no,
                    log=log,
                )
                if pinned_init_time is None and outcome.get("init_time"):
                    try:
                        pinned_init_time = datetime.fromisoformat(
                            str(outcome["init_time"]).replace("Z", "+00:00")
                        )
                    except ValueError:
                        pass
                return outcome

            ingest, ingest_attempts, ingest_jobs = _run_stage_with_retries(
                stage_fn=_ingest,
                success_statuses={"validated", "skipped"},
                max_attempts=attempts,
                backoff_seconds=backoff,
                sleep=sleep,
                db=db,
                model_id=model_id,
                stage="ingest",
                log=log,
            )
            entry: dict = {
                "ingest": ingest,
                "attempts": {"ingest": ingest_attempts},
                "job_ids": {"ingest": ingest_jobs},
            }
            if ingest["status"] == "validated":
                log(f"\n=== {model_id}: process + publish ({ingest['run_id']}) ===")
                run_id = ingest["run_id"]

                def _process(attempt_no: int) -> dict[str, Any]:
                    return process_run(
                        run_id,
                        settings=settings,
                        db=db,
                        storage=storage,
                        attempt=attempt_no,
                        log=log,
                    )

                processed, process_attempts, process_jobs = _run_stage_with_retries(
                    stage_fn=_process,
                    success_statuses={"published"},
                    max_attempts=attempts,
                    backoff_seconds=backoff,
                    sleep=sleep,
                    db=db,
                    model_id=model_id,
                    stage="process",
                    log=log,
                )
                entry["process"] = processed
                entry["attempts"]["process"] = process_attempts
                entry["job_ids"]["process"] = process_jobs
                if processed["status"] != "published":
                    all_ok = False
            elif ingest["status"] == "skipped":
                entry["process"] = {
                    "status": "skipped",
                    "reason": "already published for this horizon",
                    "run_id": ingest.get("run_id"),
                }
            else:
                all_ok = False
            results[model_id] = entry

        return {
            "status": "published" if all_ok else "failed",
            "started_at": iso_utc(started_at),
            "finished_at": iso_utc(utcnow()),
            "lead_hours": lead_hours,
            "results": results,
        }

    if not respect_lock:
        return _execute()
    with pipeline_lock(settings, db) as acquired:
        if not acquired:
            return {
                "status": "busy",
                "reason": "pipeline_lock_held",
                "started_at": iso_utc(started_at),
                "finished_at": iso_utc(utcnow()),
                "lead_hours": lead_hours,
                "results": {},
            }
        return _execute()


def recover_stale_runs(
    *,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log=print,
) -> dict[str, Any]:
    """Process recently validated/processing runs abandoned by a crashed worker.

    Only runs newer than the current published run (or any run when nothing is
    published) and older than ``NWI_PIPELINE_STALE_RUN_MINUTES`` are recovered,
    so an old cycle can never supersede a newer published one. The caller must
    already hold the pipeline lock.
    """
    settings = settings or get_settings()
    db = db or init_database(settings)
    storage = storage or get_storage(settings)
    now = ensure_utc(now or utcnow())
    threshold = now - timedelta(minutes=float(settings.pipeline_stale_run_minutes))
    recovered: list[dict[str, Any]] = []

    with db.session() as session:
        pending: list[tuple[str, str]] = []
        for model_id in SUPPORTED_MODELS:
            latest_pub = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.status == RUN_PUBLISHED,
                )
                .order_by(ForecastRun.init_time.desc())
                .first()
            )
            stale = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.status.in_([RUN_VALIDATING, RUN_PROCESSING]),
                    ForecastRun.updated_at < threshold,
                )
                .order_by(ForecastRun.init_time.desc())
                .all()
            )
            for run in stale:
                if latest_pub is not None and ensure_utc(run.init_time) <= ensure_utc(latest_pub.init_time):
                    continue
                pending.append((model_id, run.id))
                break

    for model_id, run_id in pending:
        log(f"[{model_id}] recovering stale run {run_id}")

        def _process(attempt_no: int) -> dict[str, Any]:
            return process_run(
                run_id,
                settings=settings,
                db=db,
                storage=storage,
                attempt=attempt_no,
                log=log,
            )

        processed, attempts, job_ids = _run_stage_with_retries(
            stage_fn=_process,
            success_statuses={"published"},
            max_attempts=settings.pipeline_max_attempts,
            backoff_seconds=settings.pipeline_retry_backoff_seconds,
            sleep=sleep,
            db=db,
            model_id=model_id,
            stage="recover",
            log=log,
        )
        recovered.append(
            {
                "run_id": run_id,
                "model_id": model_id,
                "status": processed.get("status"),
                "attempts": attempts,
                "job_ids": job_ids,
            }
        )
    return {"recovered": recovered, "count": len(recovered)}


def scheduler_tick(
    *,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    now: datetime | None = None,
    models: list[str] | None = None,
    lead_hours: int | None = None,
    force: bool = False,
    run_ingest: bool = True,
    retention: bool = True,
    dry_run_retention: bool = False,
    max_attempts: int | None = None,
    retry_backoff_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    pipeline_runner: Callable[..., dict] | None = None,
    log=print,
) -> dict[str, Any]:
    """Run one overlap-safe scheduler tick: recover, retain, ingest+process."""
    settings = settings or get_settings()
    db = db or init_database(settings)
    storage = storage or get_storage(settings)
    pipeline_runner = pipeline_runner or run_pipeline
    started_at = utcnow()
    models = list(models or SUPPORTED_MODELS)
    errors: list[str] = []

    with pipeline_lock(settings, db) as acquired:
        if not acquired:
            return {
                "status": "busy",
                "reason": "pipeline_lock_held",
                "started_at": iso_utc(started_at),
                "finished_at": iso_utc(utcnow()),
            }

        recovery: dict[str, Any] = {"recovered": [], "count": 0}
        try:
            recovery = recover_stale_runs(
                settings=settings,
                db=db,
                storage=storage,
                now=now,
                sleep=sleep,
                log=log,
            )
        except Exception as exc:
            message = f"recovery failed: {type(exc).__name__}: {exc}"
            errors.append(message)
            log(f"[scheduler] {message}")

        retention_result: dict[str, Any] | None = None
        if retention:
            try:
                retention_result = run_retention(
                    settings=settings,
                    db=db,
                    storage=storage,
                    dry_run=dry_run_retention,
                    now=now,
                    log=log,
                )
                if retention_result.get("errors"):
                    errors.extend(
                        f"retention {e['run_id']}: {e['error']}"
                        for e in retention_result["errors"]
                    )
            except Exception as exc:
                message = f"retention failed: {type(exc).__name__}: {exc}"
                errors.append(message)
                log(f"[scheduler] {message}")

        pipeline_result: dict[str, Any] | None = None
        if run_ingest:
            try:
                pipeline_result = pipeline_runner(
                    models=models,
                    lead_hours=lead_hours,
                    force=force,
                    now=now,
                    settings=settings,
                    db=db,
                    storage=storage,
                    max_attempts=max_attempts,
                    retry_backoff_seconds=retry_backoff_seconds,
                    sleep=sleep,
                    respect_lock=False,
                    log=log,
                )
            except Exception as exc:
                message = f"pipeline failed: {type(exc).__name__}: {exc}"
                errors.append(message)
                log(f"[scheduler] {message}")
                pipeline_result = {"status": "failed", "error": message}

    pipeline_status = (pipeline_result or {}).get("status")
    if pipeline_status == "failed":
        status = "failed"
    elif errors:
        status = "degraded"
    else:
        status = "ok"
    return {
        "status": status,
        "started_at": iso_utc(started_at),
        "finished_at": iso_utc(utcnow()),
        "recovery": recovery,
        "retention": retention_result,
        "pipeline": pipeline_result,
        "errors": errors,
    }


def scheduler_loop(
    *,
    settings: Settings | None = None,
    once: bool = False,
    max_iterations: int | None = None,
    interval_minutes: float | None = None,
    tick_runner: Callable[..., dict[str, Any]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log=print,
) -> dict[str, Any]:
    """Repeat ``scheduler_tick`` until stopped, ``once`` or ``max_iterations``."""
    settings = settings or get_settings()
    tick_runner = tick_runner or scheduler_tick
    interval_seconds = float(
        (interval_minutes if interval_minutes is not None else settings.pipeline_loop_interval_minutes)
        * 60
    )
    iterations = 0
    last: dict[str, Any] = {}
    while True:
        iterations += 1
        started = time.monotonic()
        try:
            last = tick_runner(settings=settings, log=log)
        except Exception as exc:  # never let one bad tick kill the loop
            last = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "finished_at": iso_utc(utcnow()),
            }
        duration_ms = round((time.monotonic() - started) * 1000.0, 1)
        logger.info(
            "scheduler tick complete",
            extra={
                "event": "scheduler.tick",
                "status": last.get("status"),
                "duration_ms": duration_ms,
                "attempt": iterations,
            },
        )
        if once or (max_iterations is not None and iterations >= int(max_iterations)):
            break
        if interval_seconds > 0:
            sleep(interval_seconds)
    return {
        "status": last.get("status", "ok"),
        "iterations": iterations,
        "last_tick": last,
    }
