"""Orchestrator CLI: ingest -> validate -> process -> publish for each model.

Commands:

* ``run`` - one ingest->process pass for the selected models (with bounded
  retries, dead-letter job states and overlap protection).
* ``status`` - recent runs and processing jobs.
* ``retention`` - expire old superseded/failed runs and delete their objects.
* ``tick`` - one scheduler tick (recover, retention, ingest+process).
* ``loop`` - long-running scheduler loop for the container/daemon deployment.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

from nwi_core.config import get_settings
from nwi_core.db import Database, ForecastRun, ProcessingJob, init_database
from nwi_core.logging import configure_logging
from nwi_core.timeutil import iso_utc, parse_utc

from .retention import run_retention
from .scheduler import (
    recover_stale_runs,
    run_pipeline,
    scheduler_loop,
    scheduler_tick,
)

__all__ = [
    "main",
    "recover_stale_runs",
    "run_pipeline",
    "run_retention",
    "scheduler_loop",
    "scheduler_tick",
    "status_snapshot",
]


def status_snapshot(
    *, settings=None, db: Database | None = None, runs_limit: int = 20, jobs_limit: int = 15
) -> dict:
    settings = settings or get_settings()
    db = db or init_database(settings)
    with db.session() as session:
        runs = (
            session.query(ForecastRun)
            .order_by(ForecastRun.init_time.desc())
            .limit(runs_limit)
            .all()
        )
        items = [
            {
                "run_id": r.id,
                "model_id": r.model_id,
                "init_time": iso_utc(r.init_time),
                "status": r.status,
                "lead_hours": r.lead_hours,
                "published_at": iso_utc(r.published_at),
                "error_message": r.error_message,
            }
            for r in runs
        ]
        jobs = (
            session.query(ProcessingJob)
            .order_by(ProcessingJob.started_at.desc())
            .limit(jobs_limit)
            .all()
        )
        job_items = [
            {
                "job_id": j.id,
                "job_type": j.job_type,
                "run_id": j.run_id,
                "model_id": j.model_id,
                "state": j.state,
                "attempts": j.attempts,
                "started_at": iso_utc(j.started_at),
                "finished_at": iso_utc(j.finished_at),
                "error": j.error,
            }
            for j in jobs
        ]
    return {"runs": items, "jobs": job_items}


def _parse_init_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return parse_utc(value)


def _parse_models(value: str) -> list[str]:
    return [m.strip().lower() for m in value.split(",") if m.strip()]


def _add_pipeline_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--models",
        default="gfs,ecmwf",
        help="Comma-separated model ids (default: gfs,ecmwf)",
    )
    parser.add_argument("--lead-hours", type=int, default=None)
    parser.add_argument("--init-time", default=None, help="Explicit cycle init time (ISO 8601 UTC)")
    parser.add_argument("--force", action="store_true", help="Re-ingest already published cycles")
    parser.add_argument("--max-attempts", type=int, default=None)
    parser.add_argument("--retry-backoff-seconds", type=float, default=None)
    parser.add_argument("--json", action="store_true", help="Suppress progress logs")


def _validate_models(models: list[str]) -> bool:
    from nwi_ingestion.pipeline import SUPPORTED_MODELS

    for model in models:
        if model not in SUPPORTED_MODELS:
            print(f"Unsupported model: {model}", file=sys.stderr)
            return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nwi-pipeline",
        description="NWI ingest -> validate -> process -> publish orchestrator",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run the pipeline for one or more models")
    _add_pipeline_args(run_p)

    sub.add_parser("status", help="Show recent forecast runs, jobs and lifecycle status")

    ret_p = sub.add_parser("retention", help="Expire old superseded/failed runs and delete objects")
    ret_p.add_argument("--dry-run", action="store_true", help="Report without deleting or updating")
    ret_p.add_argument("--json", action="store_true", help="Suppress progress logs")

    tick_p = sub.add_parser("tick", help="Run one scheduler tick (recover, retention, pipeline)")
    tick_p.add_argument("--models", default="gfs,ecmwf")
    tick_p.add_argument("--lead-hours", type=int, default=None)
    tick_p.add_argument("--skip-ingest", action="store_true")
    tick_p.add_argument("--skip-retention", action="store_true")
    tick_p.add_argument("--dry-run-retention", action="store_true")
    tick_p.add_argument("--max-attempts", type=int, default=None)
    tick_p.add_argument("--retry-backoff-seconds", type=float, default=None)
    tick_p.add_argument("--json", action="store_true", help="Suppress progress logs")

    loop_p = sub.add_parser("loop", help="Run the scheduler loop until stopped")
    loop_p.add_argument("--models", default="gfs,ecmwf")
    loop_p.add_argument("--lead-hours", type=int, default=None)
    loop_p.add_argument("--once", action="store_true", help="Run one tick and exit")
    loop_p.add_argument("--interval-minutes", type=float, default=None)
    loop_p.add_argument("--max-iterations", type=int, default=None)
    loop_p.add_argument("--skip-ingest", action="store_true")
    loop_p.add_argument("--skip-retention", action="store_true")
    loop_p.add_argument("--max-attempts", type=int, default=None)
    loop_p.add_argument("--retry-backoff-seconds", type=float, default=None)

    args = parser.parse_args(argv)

    if args.command == "status":
        print(json.dumps(status_snapshot(), indent=2, ensure_ascii=False))
        return 0

    if args.command == "retention":
        log = (lambda *_a, **_k: None) if args.json else (lambda msg: print(msg, flush=True))
        result = run_retention(dry_run=args.dry_run, log=log)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if not result.get("errors") else 1

    settings = get_settings()

    if args.command == "run":
        models = _parse_models(args.models)
        if not _validate_models(models):
            return 2
        log = (lambda *_a, **_k: None) if args.json else (lambda msg: print(msg, flush=True))
        summary = run_pipeline(
            models=models,
            lead_hours=args.lead_hours,
            force=args.force,
            init_time=_parse_init_time(args.init_time),
            max_attempts=args.max_attempts,
            retry_backoff_seconds=args.retry_backoff_seconds,
            log=log,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0 if summary["status"] in ("published", "busy") else 1

    if args.command == "tick":
        models = _parse_models(args.models)
        if not _validate_models(models):
            return 2
        log = (lambda *_a, **_k: None) if args.json else (lambda msg: print(msg, flush=True))
        result = scheduler_tick(
            settings=settings,
            models=models,
            lead_hours=args.lead_hours,
            run_ingest=not args.skip_ingest,
            retention=not args.skip_retention,
            dry_run_retention=args.dry_run_retention,
            max_attempts=args.max_attempts,
            retry_backoff_seconds=args.retry_backoff_seconds,
            log=log,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["status"] in ("ok", "busy") else 1

    # loop
    models = _parse_models(args.models)
    if not _validate_models(models):
        return 2
    configure_logging(settings.log_level, json_format=settings.log_json)
    pipeline_logger = logging.getLogger("nwi.pipeline")

    def _log(message: str) -> None:
        pipeline_logger.info(message, extra={"event": "pipeline"})

    summary = scheduler_loop(
        settings=settings,
        once=args.once,
        max_iterations=args.max_iterations,
        interval_minutes=args.interval_minutes,
        log=_log,
        tick_runner=lambda **kwargs: scheduler_tick(
            **kwargs,
            models=models,
            lead_hours=args.lead_hours,
            run_ingest=not args.skip_ingest,
            retention=not args.skip_retention,
            max_attempts=args.max_attempts,
            retry_backoff_seconds=args.retry_backoff_seconds,
        ),
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["status"] in ("ok", "busy") else 1


if __name__ == "__main__":
    raise SystemExit(main())
