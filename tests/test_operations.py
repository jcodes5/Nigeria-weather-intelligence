"""Operations hardening tests: retention, locking, retries/dead-letter,
recovery, scheduler tick/loop, health checks and structured logging."""

from __future__ import annotations

import json
import logging
import time as time_module
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from nwi_core.db import (
    JOB_DEAD_LETTER,
    JOB_RETRYING,
    JOB_SUCCEEDED,
    RUN_EXPIRED,
    RUN_FAILED,
    RUN_PROCESSING,
    RUN_PUBLISHED,
    RUN_SUPERSEDED,
    RUN_VALIDATING,
    ForecastProduct,
    ForecastRun,
    ProcessingJob,
)
from nwi_core.locking import LOCK_FILENAME, pipeline_lock
from nwi_core.logging import JsonFormatter
from nwi_core.timeutil import utcnow
from nwi_scheduling.cli import status_snapshot
from nwi_scheduling.retention import run_retention
from nwi_scheduling.scheduler import (
    recover_stale_runs,
    run_pipeline,
    scheduler_loop,
    scheduler_tick,
)
from tests.synthetic import (
    ECMWF_RUN_ID,
    FAILED_RUN_ID,
    GFS_RUN_ID,
    SUPERSEDED_RUN_ID,
    SyntheticEnv,
)

UTC = timezone.utc
NOOP = lambda *_args, **_kwargs: None  # noqa: E731


def _add_job(
    env: SyntheticEnv,
    *,
    job_type: str,
    model_id: str,
    run_id: str | None,
    attempt: int,
    state: str = "FAILED",
) -> str:
    job_id = uuid.uuid4().hex
    with env.db.session() as session:
        session.add(
            ProcessingJob(
                id=job_id,
                job_type=job_type,
                run_id=run_id,
                model_id=model_id,
                state=state,
                attempts=attempt,
                started_at=utcnow(),
                finished_at=utcnow(),
                error=None if state == JOB_SUCCEEDED else "synthetic failure",
            )
        )
    return job_id


def _job_state(env: SyntheticEnv, job_id: str) -> str:
    with env.db.session() as session:
        return session.get(ProcessingJob, job_id).state


def _add_run_with_dummy_artifacts(
    env: SyntheticEnv,
    *,
    model_id: str,
    run_id: str,
    init_time: datetime,
    status: str,
) -> None:
    raw_key = f"raw/{model_id}/{run_id}/step_000.grib2"
    processed_key = f"processed/{model_id}/{run_id}/forecast.nc"
    env.storage.write_bytes(raw_key, b"GRIBsynthetic")
    env.storage.write_bytes(processed_key, b"netcdf-synthetic")
    with env.db.session() as session:
        session.add(
            ForecastRun(
                id=run_id,
                model_id=model_id,
                init_time=init_time,
                status=status,
                processing_version=env.settings.processing_version,
                created_at=init_time,
                updated_at=init_time,
                run_metadata={
                    "products": {
                        "gridded_dataset": processed_key,
                        "metadata": f"processed/{model_id}/{run_id}/metadata.json",
                        "overview": f"processed/{model_id}/{run_id}/overview.json",
                    }
                },
            )
        )
        session.add(
            ForecastProduct(
                run_id=run_id,
                parameter="all",
                product_type="gridded_dataset",
                status="PUBLISHED",
                storage_uri=processed_key,
                product_metadata={},
            )
        )


def _status(env: SyntheticEnv, run_id: str) -> str | None:
    with env.db.session() as session:
        run = session.get(ForecastRun, run_id)
        return run.status if run else None


# ---------------------------------------------------------------------------
# Retention and EXPIRED API behaviour
# ---------------------------------------------------------------------------


def test_retention_expires_old_runs_keeps_published_and_recent(env: SyntheticEnv) -> None:
    old_superseded_keep = "gfs-20261215T00Z"
    old_superseded_expire_a = "gfs-20261214T00Z"
    old_superseded_expire_b = "gfs-20261213T00Z"
    for run_id, day in (
        (old_superseded_keep, 15),
        (old_superseded_expire_a, 14),
        (old_superseded_expire_b, 13),
    ):
        _add_run_with_dummy_artifacts(
            env,
            model_id="gfs",
            run_id=run_id,
            init_time=datetime(2026, 12, day, 0, tzinfo=UTC),
            status=RUN_SUPERSEDED,
        )
    now = datetime(2026, 12, 27, 18, tzinfo=UTC)
    expected_expired = {old_superseded_expire_a, old_superseded_expire_b, FAILED_RUN_ID}

    dry = run_retention(
        settings=env.settings, db=env.db, storage=env.storage, dry_run=True, now=now, log=NOOP
    )
    assert {e["run_id"] for e in dry["expired"]} == expected_expired
    assert dry["dry_run"] is True
    # Dry run leaves state and objects untouched.
    assert _status(env, old_superseded_expire_a) == RUN_SUPERSEDED
    assert env.storage.exists(f"raw/gfs/{old_superseded_expire_a}/step_000.grib2")
    assert _status(env, FAILED_RUN_ID) == RUN_FAILED

    result = run_retention(
        settings=env.settings, db=env.db, storage=env.storage, now=now, log=NOOP
    )
    assert {e["run_id"] for e in result["expired"]} == expected_expired
    assert result["errors"] == []

    for expired_id in expected_expired:
        assert _status(env, expired_id) == RUN_EXPIRED
        assert env.storage.list_keys(f"raw/gfs/{expired_id}") == []
        assert env.storage.list_keys(f"processed/gfs/{expired_id}") == []
    # Published runs and protected/recent superseded runs keep their artifacts.
    for kept_id, model_id in (
        (GFS_RUN_ID, "gfs"),
        (ECMWF_RUN_ID, "ecmwf"),
        (SUPERSEDED_RUN_ID, "gfs"),
        (old_superseded_keep, "gfs"),
    ):
        assert _status(env, kept_id) in (RUN_PUBLISHED, RUN_SUPERSEDED)
        assert env.storage.list_keys(f"processed/{model_id}/{kept_id}")

    with env.db.session() as session:
        products = session.query(ForecastProduct).filter_by(run_id=old_superseded_expire_a).all()
        assert products and all(p.status == "EXPIRED" for p in products)
        expired_run = session.get(ForecastRun, old_superseded_expire_a)
        assert expired_run.run_metadata["expired_at"] == "2026-12-27T18:00:00Z"
        assert expired_run.run_metadata["expired_from_status"] == RUN_SUPERSEDED
        failed_run = session.get(ForecastRun, FAILED_RUN_ID)
        assert "synthetic validation failure" in (failed_run.error_message or "")

    # Idempotent: nothing left to expire on a second pass.
    again = run_retention(
        settings=env.settings, db=env.db, storage=env.storage, now=now, log=NOOP
    )
    assert again["count"] == 0
    assert again["expired"] == []

    # Explicit API request for an expired run returns 410 run_expired.
    response = env.client.get(
        "/api/v1/weather/hourly",
        params={
            "model": "gfs",
            "location_id": "lagos-ng-la",
            "run_id": old_superseded_expire_a,
        },
    )
    assert response.status_code == 410, response.text
    body = response.json()
    assert body["error"]["code"] == "run_expired"
    assert body["error"]["details"]["run_id"] == old_superseded_expire_a
    # Audit listing shows EXPIRED runs with expired_at.
    listing = env.client.get("/api/v1/models/runs", params={"status": "EXPIRED", "limit": 20})
    assert listing.status_code == 200
    rows = {r["run_id"]: r for r in listing.json()["data"]["runs"]}
    assert old_superseded_expire_a in rows
    assert rows[old_superseded_expire_a]["expired_at"] == "2026-12-27T18:00:00Z"


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------


def test_pipeline_lock_blocks_overlap_and_recovers_stale_file(env: SyntheticEnv) -> None:
    with pipeline_lock(env.settings, env.db) as acquired:
        assert acquired is True
        with pipeline_lock(env.settings, env.db) as nested:
            assert nested is False
        lock_path = env.settings.data_path / LOCK_FILENAME
        assert lock_path.exists()
    assert not (env.settings.data_path / LOCK_FILENAME).exists()

    # Stale lock file (older than threshold) is replaced.
    stale_path = env.settings.data_path / LOCK_FILENAME
    stale_path.write_text("stale")
    old_time = time_module.time() - (env.settings.pipeline_lock_stale_minutes * 60 + 60)
    import os

    os.utime(stale_path, (old_time, old_time))
    with pipeline_lock(env.settings, env.db) as acquired:
        assert acquired is True
    assert not stale_path.exists()

    # A held lock makes run_pipeline return busy without touching providers.
    def _unexpected(*_args, **_kwargs):  # noqa: ANN202
        raise AssertionError("ingest_model must not be called while the lock is held")

    import nwi_scheduling.scheduler as scheduler_module

    original = scheduler_module.ingest_model
    scheduler_module.ingest_model = _unexpected
    try:
        with pipeline_lock(env.settings, env.db):
            summary = run_pipeline(
                models=["gfs"],
                settings=env.settings,
                db=env.db,
                storage=env.storage,
                log=NOOP,
            )
        assert summary["status"] == "busy"
        assert summary["reason"] == "pipeline_lock_held"
    finally:
        scheduler_module.ingest_model = original


# ---------------------------------------------------------------------------
# Retries, dead-letter and ingestion error handling
# ---------------------------------------------------------------------------


def test_run_pipeline_retries_then_succeeds_and_records_job_states(
    env: SyntheticEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nwi_scheduling.scheduler as scheduler_module

    fixed_init = "2026-12-27T12:00:00Z"
    ingest_calls: list[tuple[int, str | None]] = []
    process_calls: list[int] = []

    def fake_ingest(model_id, **kwargs):  # noqa: ANN001, ANN202
        attempt = kwargs["attempt"]
        ingest_calls.append((attempt, kwargs.get("init_time")))
        run_id = "gfs-20261227T12Z"
        if attempt < 3:
            job_id = _add_job(
                env, job_type="ingest", model_id=model_id, run_id=run_id, attempt=attempt
            )
            return {
                "status": "failed",
                "run_id": run_id,
                "model_id": model_id,
                "init_time": fixed_init,
                "job_id": job_id,
                "attempt": attempt,
                "error": "transient",
            }
        job_id = _add_job(
            env,
            job_type="ingest",
            model_id=model_id,
            run_id=run_id,
            attempt=attempt,
            state=JOB_SUCCEEDED,
        )
        return {
            "status": "validated",
            "run_id": run_id,
            "model_id": model_id,
            "init_time": fixed_init,
            "job_id": job_id,
            "attempt": attempt,
        }

    def fake_process(run_id, **kwargs):  # noqa: ANN001, ANN202
        attempt = kwargs["attempt"]
        process_calls.append(attempt)
        if attempt < 2:
            job_id = _add_job(
                env, job_type="process", model_id="gfs", run_id=run_id, attempt=attempt
            )
            return {
                "status": "failed",
                "run_id": run_id,
                "model_id": "gfs",
                "init_time": fixed_init,
                "job_id": job_id,
                "attempt": attempt,
                "error": "transient",
            }
        job_id = _add_job(
            env,
            job_type="process",
            model_id="gfs",
            run_id=run_id,
            attempt=attempt,
            state=JOB_SUCCEEDED,
        )
        return {
            "status": "published",
            "run_id": run_id,
            "model_id": "gfs",
            "job_id": job_id,
            "attempt": attempt,
        }

    monkeypatch.setattr(scheduler_module, "ingest_model", fake_ingest)
    monkeypatch.setattr(scheduler_module, "process_run", fake_process)
    sleeps: list[float] = []

    summary = run_pipeline(
        models=["gfs"],
        settings=env.settings,
        db=env.db,
        storage=env.storage,
        max_attempts=3,
        retry_backoff_seconds=2.0,
        sleep=sleeps.append,
        log=NOOP,
    )
    assert summary["status"] == "published"
    entry = summary["results"]["gfs"]
    assert entry["attempts"] == {"ingest": 3, "process": 2}
    assert sleeps == [2.0, 4.0, 2.0]
    # Cycle init time is pinned across retries after the first failure reports it.
    assert [attempt for attempt, _ in ingest_calls] == [1, 2, 3]
    assert ingest_calls[0][1] is None
    assert all(call[1] is not None for call in ingest_calls[1:])
    assert process_calls == [1, 2]

    ingest_job_ids = entry["job_ids"]["ingest"]
    assert [_job_state(env, j) for j in ingest_job_ids] == [
        JOB_RETRYING,
        JOB_RETRYING,
        JOB_SUCCEEDED,
    ]
    process_job_ids = entry["job_ids"]["process"]
    assert [_job_state(env, j) for j in process_job_ids] == [JOB_RETRYING, JOB_SUCCEEDED]

    with env.db.session() as session:
        ingest_jobs = (
            session.query(ProcessingJob)
            .filter_by(job_type="ingest")
            .order_by(ProcessingJob.attempts)
            .all()
        )
        assert [j.attempts for j in ingest_jobs] == [1, 2, 3]
    snapshot = status_snapshot(settings=env.settings, db=env.db)
    assert snapshot["runs"] and len(snapshot["jobs"]) >= 5


def test_run_pipeline_marks_dead_letter_after_max_attempts(
    env: SyntheticEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nwi_scheduling.scheduler as scheduler_module

    job_ids: list[str] = []

    def fake_ingest(model_id, **kwargs):  # noqa: ANN001, ANN202
        attempt = kwargs["attempt"]
        job_id = _add_job(
            env, job_type="ingest", model_id=model_id, run_id="gfs-x", attempt=attempt
        )
        job_ids.append(job_id)
        return {
            "status": "failed",
            "run_id": "gfs-x",
            "model_id": model_id,
            "init_time": None,
            "job_id": job_id,
            "attempt": attempt,
            "error": "permanent",
        }

    monkeypatch.setattr(scheduler_module, "ingest_model", fake_ingest)
    sleeps: list[float] = []
    summary = run_pipeline(
        models=["gfs"],
        settings=env.settings,
        db=env.db,
        storage=env.storage,
        max_attempts=2,
        retry_backoff_seconds=0.5,
        sleep=sleeps.append,
        log=NOOP,
    )
    assert summary["status"] == "failed"
    assert sleeps == [0.5]
    assert [_job_state(env, j) for j in job_ids] == [JOB_RETRYING, JOB_DEAD_LETTER]
    assert summary["results"]["gfs"]["attempts"] == {"ingest": 2}


def test_ingest_model_discovery_failure_is_recorded_without_crashing(
    env: SyntheticEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nwi_ingestion.pipeline as ingestion_module

    class _FailingProvider:
        def discover_latest_cycle(self, *_args, **_kwargs):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("catalogue down")

        def planned_steps(self, _lead_hours):  # noqa: ANN001, ANN202
            return []

    class _FakeHttp:
        closed = False

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(
        ingestion_module, "make_provider", lambda *_a, **_k: _FailingProvider()
    )
    http = _FakeHttp()
    result = ingestion_module.ingest_model(
        "gfs",
        settings=env.settings,
        db=env.db,
        storage=env.storage,
        http=http,
        log=NOOP,
    )
    assert result["status"] == "failed"
    assert result["run_id"] is None
    assert result["job_id"] is None
    assert "catalogue down" in result["error"]
    # Caller-supplied HTTP clients remain owned by the caller; internal ones are closed.
    assert http.closed is False


# ---------------------------------------------------------------------------
# Recovery, scheduler tick/loop and health
# ---------------------------------------------------------------------------


def test_recover_stale_runs_only_processes_runs_newer_than_published(
    env: SyntheticEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nwi_scheduling.scheduler as scheduler_module

    now = datetime(2026, 12, 27, 20, tzinfo=UTC)
    old_updated = now - timedelta(minutes=90)
    newer_id = "gfs-20261227T18Z"
    older_id = "gfs-20261227T00Z"
    _add_run_with_dummy_artifacts(
        env,
        model_id="gfs",
        run_id=newer_id,
        init_time=datetime(2026, 12, 27, 18, tzinfo=UTC),
        status=RUN_VALIDATING,
    )
    _add_run_with_dummy_artifacts(
        env,
        model_id="gfs",
        run_id=older_id,
        init_time=datetime(2026, 12, 27, 0, tzinfo=UTC),
        status=RUN_PROCESSING,
    )
    with env.db.session() as session:
        for rid in (newer_id, older_id):
            run = session.get(ForecastRun, rid)
            run.updated_at = old_updated

    calls: list[str] = []

    def fake_process(run_id, **kwargs):  # noqa: ANN001, ANN202
        calls.append(run_id)
        return {"status": "published", "run_id": run_id, "job_id": None, "attempt": kwargs.get("attempt", 1)}

    monkeypatch.setattr(scheduler_module, "process_run", fake_process)
    result = recover_stale_runs(
        settings=env.settings,
        db=env.db,
        storage=env.storage,
        now=now,
        sleep=NOOP,
        log=NOOP,
    )
    assert calls == [newer_id]
    assert result["count"] == 1
    assert result["recovered"][0]["run_id"] == newer_id
    assert _status(env, older_id) == RUN_PROCESSING


def test_recover_stale_run_failure_reaches_dead_letter(
    env: SyntheticEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nwi_scheduling.scheduler as scheduler_module

    now = datetime(2026, 12, 27, 20, tzinfo=UTC)
    newer_id = "gfs-20261227T18Z"
    _add_run_with_dummy_artifacts(
        env,
        model_id="gfs",
        run_id=newer_id,
        init_time=datetime(2026, 12, 27, 18, tzinfo=UTC),
        status=RUN_VALIDATING,
    )
    with env.db.session() as session:
        session.get(ForecastRun, newer_id).updated_at = now - timedelta(minutes=90)

    job_ids: list[str] = []

    def failing_process(run_id, **kwargs):  # noqa: ANN001, ANN202
        job_id = _add_job(
            env,
            job_type="process",
            model_id="gfs",
            run_id=run_id,
            attempt=kwargs["attempt"],
        )
        job_ids.append(job_id)
        return {
            "status": "failed",
            "run_id": run_id,
            "model_id": "gfs",
            "job_id": job_id,
            "attempt": kwargs["attempt"],
            "error": "bad manifest",
        }

    monkeypatch.setattr(scheduler_module, "process_run", failing_process)
    settings = env.settings.model_copy(
        update={"pipeline_max_attempts": 2, "pipeline_retry_backoff_seconds": 0.0}
    )
    result = recover_stale_runs(
        settings=settings, db=env.db, storage=env.storage, now=now, sleep=NOOP, log=NOOP
    )
    assert result["count"] == 1
    assert result["recovered"][0]["status"] == "failed"
    assert result["recovered"][0]["attempts"] == 2
    assert [_job_state(env, j) for j in job_ids] == [JOB_RETRYING, JOB_DEAD_LETTER]


def test_scheduler_tick_and_loop(env: SyntheticEnv) -> None:
    now = datetime(2026, 12, 27, 18, tzinfo=UTC)
    calls: list[dict] = []

    def fake_pipeline(**kwargs):  # noqa: ANN003, ANN202
        calls.append(kwargs)
        return {"status": "published", "results": {}}

    result = scheduler_tick(
        settings=env.settings,
        db=env.db,
        storage=env.storage,
        now=now,
        pipeline_runner=fake_pipeline,
        sleep=NOOP,
        log=NOOP,
    )
    assert result["status"] == "ok"
    assert result["pipeline"]["status"] == "published"
    assert result["retention"]["count"] >= 1  # synthetic old failed run expired
    assert calls and calls[0]["respect_lock"] is False
    assert calls[0]["db"] is env.db

    # Lock held externally -> tick is skipped as busy and pipeline is not invoked.
    with pipeline_lock(env.settings, env.db):
        busy = scheduler_tick(
            settings=env.settings,
            db=env.db,
            storage=env.storage,
            now=now,
            pipeline_runner=fake_pipeline,
            log=NOOP,
        )
    assert busy["status"] == "busy"
    assert len(calls) == 1

    # Loop iteration and sleep accounting.
    tick_calls: list[int] = []

    def fake_tick(**kwargs):  # noqa: ANN003, ANN202
        tick_calls.append(1)
        return {"status": "ok"}

    sleeps: list[float] = []
    loop_result = scheduler_loop(
        settings=env.settings,
        max_iterations=2,
        interval_minutes=0.5,
        tick_runner=fake_tick,
        sleep=sleeps.append,
        log=NOOP,
    )
    assert loop_result["iterations"] == 2
    assert len(tick_calls) == 2
    assert sleeps == [30.0]

    once_result = scheduler_loop(
        settings=env.settings,
        once=True,
        tick_runner=fake_tick,
        sleep=sleeps.append,
        log=NOOP,
    )
    assert once_result["iterations"] == 1

    def exploding_tick(**kwargs):  # noqa: ANN003, ANN202
        raise ValueError("tick exploded")

    failed = scheduler_loop(
        settings=env.settings,
        once=True,
        tick_runner=exploding_tick,
        log=NOOP,
    )
    assert failed["status"] == "failed"
    assert "tick exploded" in failed["last_tick"]["error"]


def test_health_checks_degraded_storage_and_request_id(
    env: SyntheticEnv, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="nwi.api.request")
    response = env.client.get("/api/v1/health", headers={"x-request-id": "req-test-123"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-test-123"
    health = response.json()["data"]
    assert health["status"] == "ok"
    assert health["checks"]["database"]["ok"] is True
    assert health["checks"]["storage"]["ok"] is True
    assert health["checks"]["storage"]["driver"] == "local"
    gfs_health = health["published_runs"]["gfs"]
    assert gfs_health["run_id"] == GFS_RUN_ID
    assert "freshness" in gfs_health and "stale" in gfs_health
    assert isinstance(health["warnings"], list)

    request_records = [r for r in caplog.records if r.name == "nwi.api.request"]
    assert request_records
    record = request_records[-1]
    assert record.request_id == "req-test-123"  # type: ignore[attr-defined]
    assert record.status_code == 200  # type: ignore[attr-defined]
    assert record.path == "/api/v1/health"  # type: ignore[attr-defined]
    assert record.duration_ms >= 0  # type: ignore[attr-defined]

    # Generated request id when the client does not supply one.
    auto = env.client.get("/api/v1/health")
    assert len(auto.headers["x-request-id"]) == 32

    # A failing storage check degrades health without taking the API down.
    def _storage_down() -> dict:
        raise RuntimeError("storage backend unreachable")

    monkeypatch.setattr(env.storage, "check", _storage_down)
    degraded = env.client.get("/api/v1/health")
    assert degraded.status_code == 200
    body = degraded.json()["data"]
    assert body["status"] == "degraded"
    assert body["checks"]["storage"]["ok"] is False
    assert "storage_unavailable" in body["warnings"]


def test_json_formatter_outputs_structured_fields() -> None:
    record = logging.LogRecord(
        "nwi.test", logging.WARNING, __file__, 10, "processed %s", ("run-1",), None
    )
    record.event = "test.event"  # type: ignore[attr-defined]
    record.status = "degraded"  # type: ignore[attr-defined]
    record.duration_ms = 12.5  # type: ignore[attr-defined]
    parsed = json.loads(JsonFormatter().format(record))
    assert parsed["logger"] == "nwi.test"
    assert parsed["level"] == "WARNING"
    assert parsed["message"] == "processed run-1"
    assert parsed["event"] == "test.event"
    assert parsed["status"] == "degraded"
    assert parsed["duration_ms"] == 12.5
    assert parsed["timestamp"].endswith("Z")
