"""Application settings shared by API, ingestion and processing workers.

All values can be overridden with environment variables or a ``.env`` file at
the repository root (see ``.env.example``). No secrets are hard-coded.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NWI_",
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "development"
    data_dir: Path = Field(default=Path("data"))
    database_url: str | None = None
    # Dev/test convenience: create missing tables on startup. Production should
    # run `alembic upgrade head` and set this to false.
    database_auto_create: bool = True
    geography_dir: Path = Field(default=Path("datasets/geography"))
    parameter_config: Path = Field(default=Path("datasets/parameter-config/parameters.json"))

    # Object storage: local filesystem (default) or Azure Blob Storage.
    storage_driver: str = "local"
    azure_storage_connection_string: SecretStr | None = None
    azure_storage_account_url: str | None = None
    azure_storage_container: str = "nwi-data"
    azure_storage_prefix: str = ""

    # Ingestion (default 7-day horizon where provider steps permit)
    ingest_lead_hours: int = 168
    bbox_west: float = 2.0
    bbox_south: float = 3.5
    bbox_east: float = 16.0
    bbox_north: float = 15.0
    http_timeout_seconds: float = 60.0
    http_max_retries: int = 3
    http_backoff_seconds: float = 2.0
    gfs_base_url: str = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod"
    gfs_filter_url: str = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
    ecmwf_base_url: str = "https://data.ecmwf.int/forecasts"

    # Provenance
    processing_version: str = "0.1.0"

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    cache_ttl_seconds: int = 60
    fresh_after_hours: float = 8.0
    delayed_after_hours: float = 16.0

    # In-process fixed-window rate limit for /api/v1 (health/docs exempt).
    # Disabled for plain local development; enable in production/Azure via
    # NWI_RATE_LIMIT_ENABLED=true. Trust X-Forwarded-For only behind a trusted
    # edge proxy (the rightmost entry is used).
    rate_limit_enabled: bool = False
    rate_limit_requests: int = Field(default=300, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    rate_limit_trust_forwarded_for: bool = False

    # Scheduler, retries and retention.
    pipeline_loop_interval_minutes: int = 30
    pipeline_max_attempts: int = 3
    pipeline_retry_backoff_seconds: float = 15.0
    pipeline_lock_stale_minutes: float = 240.0
    pipeline_stale_run_minutes: float = 45.0
    retention_older_than_hours: float = 120.0
    retention_keep_superseded_per_model: int = 2

    # Structured logging.
    log_level: str = "INFO"
    log_json: bool = True

    def _resolve(self, path: Path) -> Path:
        return path if path.is_absolute() else (REPO_ROOT / path).resolve()

    @property
    def data_path(self) -> Path:
        return self._resolve(self.data_dir)

    @property
    def geography_path(self) -> Path:
        return self._resolve(self.geography_dir)

    @property
    def parameter_config_path(self) -> Path:
        return self._resolve(self.parameter_config)

    @property
    def resolved_database_url(self) -> str:
        if not self.database_url:
            return f"sqlite:///{(self.data_path / 'nwi.db').as_posix()}"
        url = self.database_url
        # Resolve relative sqlite paths against the repository root, not the CWD.
        prefix = "sqlite:///"
        if url.startswith(prefix) and not url.startswith("sqlite:////"):
            rel = url[len(prefix):]
            if not Path(rel).is_absolute():
                return f"sqlite:///{(REPO_ROOT / rel).resolve().as_posix()}"
        # Accept plain postgres:// URLs while using the installed psycopg 3 driver.
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://"):]
        if url.startswith("postgresql+psycopg2://"):
            return "postgresql+psycopg://" + url[len("postgresql+psycopg2://"):]
        return url

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """(west, south, east, north) in degrees."""
        return (self.bbox_west, self.bbox_south, self.bbox_east, self.bbox_north)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
