"""Retention/cleanup of raw and processed forecast artefacts.

Policy (documented in docs/RUNBOOK.md):

* The current PUBLISHED run per model is never touched.
* Superseded runs are kept for ``NWI_RETENTION_KEEP_SUPERSEDED_PER_MODEL``
  cycles and are only expired when older than ``NWI_RETENTION_OLDER_THAN_HOURS``.
* FAILED runs and abandoned non-terminal runs older than the cutoff are expired
  (their error message is retained for traceability).
* Expiring removes the run's ``raw/`` and ``processed/`` objects, marks its
  forecast product rows ``EXPIRED`` and sets the run status to ``EXPIRED``.
  Expired runs remain listed for audit but the API returns HTTP 410
  ``run_expired`` for explicit requests.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from nwi_core.config import Settings, get_settings
from nwi_core.db import (
    RUN_DISCOVERED,
    RUN_DOWNLOADING,
    RUN_EXPIRED,
    RUN_FAILED,
    RUN_PROCESSING,
    RUN_SUPERSEDED,
    RUN_VALIDATING,
    Database,
    ForecastProduct,
    ForecastRun,
    init_database,
)
from nwi_core.storage import ObjectStorage, get_storage
from nwi_core.timeutil import ensure_utc, iso_utc, utcnow

INFLIGHT_STATUSES = (
    RUN_DISCOVERED,
    RUN_DOWNLOADING,
    RUN_VALIDATING,
    RUN_PROCESSING,
)


def _run_prefixes(run: ForecastRun) -> list[str]:
    return [
        f"raw/{run.model_id}/{run.id}",
        f"processed/{run.model_id}/{run.id}",
    ]


def run_retention(
    *,
    settings: Settings | None = None,
    db: Database | None = None,
    storage: ObjectStorage | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    log=print,
) -> dict[str, Any]:
    settings = settings or get_settings()
    db = db or init_database(settings)
    storage = storage or get_storage(settings)
    now = ensure_utc(now or utcnow())
    cutoff = now - timedelta(hours=float(settings.retention_older_than_hours))
    keep_superseded = max(0, int(settings.retention_keep_superseded_per_model))

    candidates: list[tuple[ForecastRun, str]] = []
    with db.session() as session:
        model_ids = [
            row[0]
            for row in session.query(ForecastRun.model_id).distinct().order_by(ForecastRun.model_id).all()
        ]
        for model_id in model_ids:
            superseded = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.status == RUN_SUPERSEDED,
                )
                .order_by(ForecastRun.init_time.desc(), ForecastRun.id.desc())
                .all()
            )
            for run in superseded[keep_superseded:]:
                if ensure_utc(run.init_time) < cutoff:
                    candidates.append((run, RUN_SUPERSEDED))

            # Failed runs older than the cutoff.
            failed = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.status == RUN_FAILED,
                    ForecastRun.init_time < cutoff,
                )
                .order_by(ForecastRun.init_time.desc())
                .all()
            )
            for run in failed:
                candidates.append((run, RUN_FAILED))

            # Abandoned non-terminal runs older than the cutoff.
            stale = (
                session.query(ForecastRun)
                .filter(
                    ForecastRun.model_id == model_id,
                    ForecastRun.status.in_(INFLIGHT_STATUSES),
                    ForecastRun.updated_at < cutoff,
                )
                .order_by(ForecastRun.updated_at.desc())
                .all()
            )
            for run in stale:
                candidates.append((run, run.status))

        expired: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for run, previous_status in candidates:
            prefixes = _run_prefixes(run)
            try:
                if dry_run:
                    deleted = 0
                    for prefix in prefixes:
                        deleted += len(storage.list_keys(prefix))
                else:
                    deleted = 0
                    for prefix in prefixes:
                        deleted += storage.delete_prefix(prefix)
            except Exception as exc:  # keep processing other runs
                message = f"{type(exc).__name__}: {exc}"
                log(f"[retention] {run.id} cleanup FAILED: {message}")
                errors.append({"run_id": run.id, "model_id": run.model_id, "error": message})
                continue

            entry = {
                "run_id": run.id,
                "model_id": run.model_id,
                "previous_status": previous_status,
                "deleted_objects": deleted,
            }
            if not dry_run:
                run.status = RUN_EXPIRED
                run.updated_at = now
                meta = dict(run.run_metadata or {})
                meta["expired_at"] = iso_utc(now)
                meta["expired_from_status"] = previous_status
                run.run_metadata = meta
                session.query(ForecastProduct).filter(
                    ForecastProduct.run_id == run.id
                ).update({"status": "EXPIRED"}, synchronize_session=False)
                entry["expired_at"] = iso_utc(now)
            expired.append(entry)
            log(
                f"[retention] {'would expire' if dry_run else 'expired'} {run.id} "
                f"({previous_status}), objects={deleted}"
            )

    return {
        "ran_at": iso_utc(now),
        "dry_run": dry_run,
        "older_than_hours": float(settings.retention_older_than_hours),
        "keep_superseded_per_model": keep_superseded,
        "cutoff": iso_utc(cutoff),
        "expired": expired,
        "count": len(expired),
        "errors": errors,
    }
