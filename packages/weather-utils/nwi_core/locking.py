"""Cross-process pipeline lock with local-file and PostgreSQL backends.

The scheduler and the manual ``nwi-pipeline run`` command share one lock so two
pipelines cannot ingest/process/supersede runs concurrently. SQLite/local
deployments use an atomic lock file under ``NWI_DATA_DIR``; PostgreSQL
deployments use a session-level advisory lock that is automatically released
if the database connection drops.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text

from .config import Settings
from .db import Database
from .timeutil import iso_utc, utcnow

# Stable 32-bit key for pg_try_advisory_lock (ASCII "NWIP").
PG_LOCK_KEY = 0x4E574950

LOCK_FILENAME = ".pipeline.lock"


@contextmanager
def pipeline_lock(
    settings: Settings,
    db: Database,
    *,
    stale_minutes: float | None = None,
) -> Iterator[bool]:
    """Yield True when the pipeline lock was acquired, False when already held."""
    stale = float(
        stale_minutes
        if stale_minutes is not None
        else settings.pipeline_lock_stale_minutes
    )
    if db.dialect_name == "postgresql":
        conn = db.engine.connect()
        acquired = False
        try:
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": PG_LOCK_KEY}
                ).scalar()
            )
            if acquired:
                conn.commit()
            yield acquired
        finally:
            if acquired:
                try:
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:key)"), {"key": PG_LOCK_KEY}
                    )
                    conn.commit()
                except Exception:  # pragma: no cover - connection drop releases lock
                    pass
            conn.close()
        return

    lock_path = settings.data_path / LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.exists():
        try:
            age_seconds = time.time() - lock_path.stat().st_mtime
            if age_seconds > max(1.0, stale * 60.0):
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    acquired = False
    fd: int | None = None
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        payload = json.dumps(
            {"pid": os.getpid(), "acquired_at": iso_utc(utcnow())}
        ).encode("utf-8")
        os.write(fd, payload)
        os.close(fd)
        fd = None
        acquired = True
        yield True
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if acquired:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:  # pragma: no cover - best effort cleanup
                pass
