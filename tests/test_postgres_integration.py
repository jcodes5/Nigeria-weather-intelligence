"""PostgreSQL integration tests (env-gated).

Run against a disposable PostgreSQL database by setting
``NWI_TEST_POSTGRES_URL=postgresql+psycopg://...``. CI runs these with the
PostgreSQL service container. The test resets the public schema, so never
point it at a database whose data you care about.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from nwi_core.config import REPO_ROOT, Settings
from nwi_core.db import Base, init_database, normalize_database_url
from nwi_core.locking import pipeline_lock
from nwi_core.parameters import get_registry
from nwi_core.storage import LocalStorage
from tests.synthetic import (
    ECMWF_INIT,
    ECMWF_RUN_ID,
    GFS_INIT,
    GFS_RUN_ID,
    GEOGRAPHY_DIR,
    PARAMETER_CONFIG,
    publish_run,
)

PG_URL = os.environ.get("NWI_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not PG_URL, reason="NWI_TEST_POSTGRES_URL not set (PostgreSQL integration)"
)


def test_postgres_migrations_seed_publish_api_and_lock(tmp_path: Path) -> None:
    assert PG_URL is not None
    url = normalize_database_url(PG_URL)
    engine = create_engine(url, future=True, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True)
    try:
        insp = inspect(engine)
        assert set(Base.metadata.tables) <= set(insp.get_table_names())
        with engine.connect() as conn:
            column_type = conn.execute(
                text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'forecast_runs' AND column_name = 'run_metadata'"
                )
            ).scalar()
            assert column_type == "jsonb"
    finally:
        engine.dispose()

    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=url,
        database_auto_create=False,
        geography_dir=GEOGRAPHY_DIR,
        parameter_config=PARAMETER_CONFIG,
        storage_driver="local",
    )
    db = init_database(settings)
    try:
        assert db.dialect_name == "postgresql"
        storage = LocalStorage(settings.data_path)
        registry = get_registry(settings)
        publish_run(
            db=db,
            storage=storage,
            settings=settings,
            registry=registry,
            model_id="gfs",
            run_id=GFS_RUN_ID,
            init_time=GFS_INIT,
        )
        publish_run(
            db=db,
            storage=storage,
            settings=settings,
            registry=registry,
            model_id="ecmwf",
            run_id=ECMWF_RUN_ID,
            init_time=ECMWF_INIT,
        )
        # Advisory lock prevents concurrent pipeline invocations.
        with pipeline_lock(settings, db) as acquired:
            assert acquired is True
            with pipeline_lock(settings, db) as nested:
                assert nested is False
        with pipeline_lock(settings, db) as reacquired:
            assert reacquired is True

        from fastapi.testclient import TestClient

        from nwi_api.main import create_app

        app = create_app(settings, db=db, storage=storage)
        with TestClient(app) as client:
            health = client.get("/api/v1/health")
            assert health.status_code == 200, health.text
            body = health.json()["data"]
            assert body["checks"]["database"]["dialect"] == "postgresql"
            assert body["published_runs"]["gfs"]["run_id"] == GFS_RUN_ID
            hourly = client.get(
                "/api/v1/weather/hourly",
                params={"model": "gfs", "location_id": "lagos-ng-la"},
            )
            assert hourly.status_code == 200, hourly.text
            compare = client.get("/api/v1/models/compare")
            assert compare.status_code == 200, compare.text
            assert compare.json()["data"]["compatible"] is True
    finally:
        db.dispose()
