"""Alembic migration tests (SQLite offline/online, PostgreSQL offline SQL)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from nwi_core.config import REPO_ROOT, Settings
from nwi_core.db import Base, Database, init_database, normalize_database_url
from nwi_core.parameters import get_registry
from nwi_core.storage import LocalStorage
from tests.synthetic import (
    GFS_INIT,
    GFS_RUN_ID,
    GEOGRAPHY_DIR,
    PARAMETER_CONFIG,
    publish_run,
)


def _alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_database_url_normalization() -> None:
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert (
        normalize_database_url("postgresql+psycopg2://u:p@h/db")
        == "postgresql+psycopg://u:p@h/db"
    )
    assert normalize_database_url("sqlite:///data/nwi.db") == "sqlite:///data/nwi.db"
    settings = Settings(database_url="postgresql://u:p@h:5432/nwi")
    assert settings.resolved_database_url == "postgresql+psycopg://u:p@h:5432/nwi"


def test_alembic_upgrade_head_sqlite_matches_models_and_seeds(tmp_path: Path) -> None:
    db_path = tmp_path / "migrated.db"
    url = f"sqlite:///{db_path.as_posix()}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True)
    try:
        insp = inspect(engine)
        table_names = set(insp.get_table_names()) - {"alembic_version"}
        assert table_names == set(Base.metadata.tables)
        for name, table in Base.metadata.tables.items():
            db_cols = {c["name"] for c in insp.get_columns(name)}
            assert db_cols == set(table.columns.keys()), f"column mismatch in {name}"
            db_indexes = {i["name"] for i in insp.get_indexes(name)}
            model_indexes = {i.name for i in table.indexes}
            assert db_indexes == model_indexes, f"index mismatch in {name}"
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        engine.dispose()

    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=url,
        database_auto_create=False,
        geography_dir=GEOGRAPHY_DIR,
        parameter_config=PARAMETER_CONFIG,
    )
    db = init_database(settings)
    try:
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
        with db.session() as session:
            from nwi_core.db import ForecastRun, Location, State

            assert session.query(ForecastRun).filter_by(id=GFS_RUN_ID).one().status == "PUBLISHED"
            assert session.query(State).count() == 37
            assert session.query(Location).count() == 72
    finally:
        db.dispose()

    # Downgrade removes application tables.
    command.downgrade(cfg, "base")
    engine = create_engine(url, future=True)
    try:
        assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    finally:
        engine.dispose()


def test_alembic_postgresql_offline_sql_uses_jsonb() -> None:
    cfg = _alembic_config("postgresql+psycopg://nwi:secret@localhost:5432/nwi")
    buffer = io.StringIO()
    cfg.output_buffer = buffer
    command.upgrade(cfg, "head", sql=True)
    sql = buffer.getvalue()
    assert "CREATE TABLE forecast_runs" in sql
    assert "run_metadata JSONB" in sql
    assert "cycle_hours_utc JSONB" in sql
    assert "TIMESTAMP WITHOUT TIME ZONE" in sql
    assert "uq_run_model_init" in sql


def test_sqlite_database_ping_and_auto_create(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        database_url=None,
        database_auto_create=True,
        geography_dir=GEOGRAPHY_DIR,
        parameter_config=PARAMETER_CONFIG,
    )
    db: Database = init_database(settings)
    try:
        assert db.dialect_name == "sqlite"
        with db.session() as session:
            assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        db.dispose()
