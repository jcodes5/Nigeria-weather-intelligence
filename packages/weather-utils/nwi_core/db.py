"""SQLAlchemy models, database session management and dataset seeding.

SQLite is the zero-setup local database; PostgreSQL (with JSONB; PostGIS
available for future geometry tables) is supported by the same models and
Alembic migrations (``migrations/``). ``init_database`` bootstraps tables for
development/tests; production and integration environments should apply
migrations with ``alembic upgrade head`` and may set
``NWI_DATABASE_AUTO_CREATE=false``.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .config import Settings
from .geography import load_places, load_state_records
from .parameters import get_registry
from .text import normalize_search_text
from .timeutil import ensure_utc, utcnow


class UTCDateTime(TypeDecorator):
    """Store naive UTC in the database and return timezone-aware UTC values."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return ensure_utc(value).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return ensure_utc(value)


class Base(DeclarativeBase):
    pass


def JSONColumn():
    """Portable JSON column: JSON on SQLite, JSONB on PostgreSQL."""
    return JSON().with_variant(JSONB(), "postgresql")


def normalize_database_url(url: str) -> str:
    """Use the installed psycopg 3 driver for PostgreSQL URLs."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + url[len("postgresql+psycopg2://"):]
    return url


# Run lifecycle states (architecture section 6).
RUN_DISCOVERED = "DISCOVERED"
RUN_DOWNLOADING = "DOWNLOADING"
RUN_VALIDATING = "VALIDATING"
RUN_PROCESSING = "PROCESSING"
RUN_PUBLISHED = "PUBLISHED"
RUN_FAILED = "FAILED"
RUN_EXPIRED = "EXPIRED"
RUN_SUPERSEDED = "SUPERSEDED"

# Processing job states (ingest/process attempts, retries and dead-letter).
JOB_PENDING = "PENDING"
JOB_RUNNING = "RUNNING"
JOB_SUCCEEDED = "SUCCEEDED"
JOB_FAILED = "FAILED"
JOB_RETRYING = "RETRYING"
JOB_DEAD_LETTER = "DEAD_LETTER"


class WeatherModel(Base):
    __tablename__ = "weather_models"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    long_name: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(80))
    resolution_deg: Mapped[float] = mapped_column(Float)
    cycle_hours_utc: Mapped[list] = mapped_column(JSONColumn())
    licence: Mapped[str] = mapped_column(String(160))
    attribution: Mapped[str] = mapped_column(Text)
    terms_url: Mapped[str] = mapped_column(String(300))
    access_url: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(80))
    product: Mapped[str] = mapped_column(String(160))
    licence: Mapped[str] = mapped_column(String(200))
    attribution: Mapped[str] = mapped_column(Text)
    access_url: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ForecastRun(Base):
    __tablename__ = "forecast_runs"
    __table_args__ = (UniqueConstraint("model_id", "init_time", name="uq_run_model_init"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("weather_models.id"), index=True)
    init_time: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    status: Mapped[str] = mapped_column(String(24), default=RUN_DISCOVERED, index=True)
    processing_version: Mapped[str] = mapped_column(String(32), default="0.1.0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_successful_update: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    native_steps: Mapped[list | None] = mapped_column(JSONColumn(), nullable=True)
    map_steps: Mapped[list | None] = mapped_column(JSONColumn(), nullable=True)
    run_metadata: Mapped[dict | None] = mapped_column(JSONColumn(), nullable=True)

    model: Mapped[WeatherModel] = relationship(lazy="joined")
    products: Mapped[list["ForecastProduct"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )


class ForecastProduct(Base):
    __tablename__ = "forecast_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("forecast_runs.id"), index=True)
    parameter: Mapped[str] = mapped_column(String(80))
    product_type: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(24), default="PUBLISHED")
    storage_uri: Mapped[str] = mapped_column(String(300))
    units: Mapped[str | None] = mapped_column(String(48), nullable=True)
    product_metadata: Mapped[dict | None] = mapped_column(JSONColumn(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    run: Mapped[ForecastRun] = relationship(back_populates="products")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(48), index=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    model_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state: Mapped[str] = mapped_column(String(24), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_json: Mapped[dict | None] = mapped_column(JSONColumn(), nullable=True)


class State(Base):
    __tablename__ = "states"

    code: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    slug: Mapped[str] = mapped_column(String(80), index=True)
    capital: Mapped[str] = mapped_column(String(80))
    capital_lat: Mapped[float] = mapped_column(Float)
    capital_lon: Mapped[float] = mapped_column(Float)
    centroid_lat: Mapped[float] = mapped_column(Float)
    centroid_lon: Mapped[float] = mapped_column(Float)
    area_sqkm: Mapped[float | None] = mapped_column(Float, nullable=True)
    aliases: Mapped[list] = mapped_column(JSONColumn(), default=list)
    search_text: Mapped[str] = mapped_column(String(240), index=True)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    state_code: Mapped[str] = mapped_column(ForeignKey("states.code"), index=True)
    state_name: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(24))  # capital | city | town
    is_state_capital: Mapped[bool] = mapped_column(Boolean, default=False)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    population: Mapped[int | None] = mapped_column(Integer, nullable=True)
    aliases: Mapped[list] = mapped_column(JSONColumn(), default=list)
    search_text: Mapped[str] = mapped_column(String(240), index=True)
    source: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(32))  # official | platform_notice
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    geography: Mapped[dict | None] = mapped_column(JSONColumn(), nullable=True)
    issued_at: Mapped[datetime] = mapped_column(UTCDateTime)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE")


class Database:
    """Small wrapper around an Engine + session factory."""

    def __init__(self, url: str):
        url = normalize_database_url(url)
        connect_args: dict[str, Any] = {}
        engine_kwargs: dict[str, Any] = {"future": True}
        if url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
        else:
            # Detect dropped PostgreSQL connections (e.g. managed restarts).
            engine_kwargs["pool_pre_ping"] = True
        self.url = url
        self.engine: Engine = create_engine(
            url, connect_args=connect_args, **engine_kwargs
        )

        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragma(dbapi_connection, _record):  # pragma: no cover - simple pragma
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.SessionLocal = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False, class_=Session
        )

    @property
    def dialect_name(self) -> str:
        return self.engine.dialect.name

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        self.engine.dispose()

    def seed(self, settings: Settings) -> None:
        """Upsert models, data sources, states and gazetteer locations."""
        registry = get_registry(settings)
        states = load_state_records(settings)
        places = load_places(settings)
        with self.session() as db:
            for model_id, m in registry.models.items():
                db.merge(
                    WeatherModel(
                        id=model_id,
                        name=m["name"],
                        long_name=m["long_name"],
                        provider=m["provider"],
                        resolution_deg=m["resolution_deg"],
                        cycle_hours_utc=m["cycle_hours_utc"],
                        licence=m["licence"],
                        attribution=m["attribution"],
                        terms_url=m["terms_url"],
                        access_url=m["access_url"],
                        notes=m.get("notes"),
                    )
                )
            db.merge(
                DataSource(
                    id="noaa_gfs_nomads",
                    provider="NOAA/NCEP",
                    product="Global Forecast System (GFS) 0.25 degree",
                    licence="Public domain (U.S. Government work)",
                    attribution=registry.model("gfs")["attribution"],
                    access_url=registry.model("gfs")["access_url"],
                    notes="GRIB2 subset retrieved through the NOMADS filter service.",
                )
            )
            db.merge(
                DataSource(
                    id="ecmwf_open_data",
                    provider="ECMWF",
                    product="IFS Open Data 0.25 degree",
                    licence="CC BY 4.0",
                    attribution=registry.model("ecmwf")["attribution"],
                    access_url=registry.model("ecmwf")["access_url"],
                    notes="Selected surface GRIB2 messages fetched with HTTP range requests.",
                )
            )
            db.merge(
                DataSource(
                    id="natural_earth",
                    provider="Natural Earth",
                    product="Admin-0 countries, Admin-1 states/provinces, populated places (v5.1.2)",
                    licence="Public domain",
                    attribution="Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.",
                    access_url="https://www.naturalearthdata.com/",
                    notes="Boundaries simplified for web display; not for legal/survey use.",
                )
            )
            for s in states:
                aliases = s.get("aliases") or []
                search_text = normalize_search_text(
                    " ".join([s["name"], s["capital"], *aliases, s["code"], "state"])
                )
                db.merge(
                    State(
                        code=s["code"],
                        name=s["name"],
                        slug=normalize_search_text(s["name"]).replace(" ", "-"),
                        capital=s["capital"],
                        capital_lat=s["capital_lat"],
                        capital_lon=s["capital_lon"],
                        centroid_lat=s["centroid_lat"],
                        centroid_lon=s["centroid_lon"],
                        area_sqkm=s.get("area_sqkm"),
                        aliases=aliases,
                        search_text=search_text,
                    )
                )
            # Ensure parent rows exist before FK-referencing locations are flushed.
            db.flush()
            for p in places:
                aliases = p.get("aliases") or []
                search_text = normalize_search_text(
                    " ".join([p["name"], p["state_name"], p["state_code"], *aliases])
                )
                db.merge(
                    Location(
                        id=p["id"],
                        name=p["name"],
                        state_code=p["state_code"],
                        state_name=p["state_name"],
                        type=p["type"],
                        is_state_capital=bool(p.get("is_state_capital")),
                        lat=p["lat"],
                        lon=p["lon"],
                        population=p.get("population"),
                        aliases=aliases,
                        search_text=search_text,
                        source=p.get("source"),
                    )
                )


def init_database(settings: Settings) -> Database:
    """Open the database, create tables if enabled, and seed reference data.

    Seeding is an idempotent upsert. In production set
    ``NWI_DATABASE_AUTO_CREATE=false`` and run ``alembic upgrade head`` first.
    """
    url = settings.resolved_database_url
    if url.startswith("sqlite"):
        settings.data_path.mkdir(parents=True, exist_ok=True)
    db = Database(url)
    if settings.database_auto_create:
        db.create_all()
    db.seed(settings)
    return db
