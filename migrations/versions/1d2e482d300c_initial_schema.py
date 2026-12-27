"""initial schema

Revision ID: 1d2e482d300c
Revises:
Create Date: 2026-12-27 20:58:27.567005

Creates the milestone 1 / phase 2 core schema: weather models, data sources,
forecast runs and products, processing jobs, states, locations and alerts.
JSON columns are stored as JSONB on PostgreSQL and JSON on SQLite.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "1d2e482d300c"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("geography", _json_type(), nullable=True),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "data_sources",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("product", sa.String(length=160), nullable=False),
        sa.Column("licence", sa.String(length=200), nullable=False),
        sa.Column("attribution", sa.Text(), nullable=False),
        sa.Column("access_url", sa.String(length=300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("model_id", sa.String(length=32), nullable=True),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input_json", _json_type(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_processing_jobs_job_type"), "processing_jobs", ["job_type"], unique=False)
    op.create_index(op.f("ix_processing_jobs_run_id"), "processing_jobs", ["run_id"], unique=False)
    op.create_table(
        "states",
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("capital", sa.String(length=80), nullable=False),
        sa.Column("capital_lat", sa.Float(), nullable=False),
        sa.Column("capital_lon", sa.Float(), nullable=False),
        sa.Column("centroid_lat", sa.Float(), nullable=False),
        sa.Column("centroid_lon", sa.Float(), nullable=False),
        sa.Column("area_sqkm", sa.Float(), nullable=True),
        sa.Column("aliases", _json_type(), nullable=False),
        sa.Column("search_text", sa.String(length=240), nullable=False),
        sa.PrimaryKeyConstraint("code"),
    )
    op.create_index(op.f("ix_states_name"), "states", ["name"], unique=False)
    op.create_index(op.f("ix_states_search_text"), "states", ["search_text"], unique=False)
    op.create_index(op.f("ix_states_slug"), "states", ["slug"], unique=False)
    op.create_table(
        "weather_models",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("long_name", sa.String(length=160), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("resolution_deg", sa.Float(), nullable=False),
        sa.Column("cycle_hours_utc", _json_type(), nullable=False),
        sa.Column("licence", sa.String(length=160), nullable=False),
        sa.Column("attribution", sa.Text(), nullable=False),
        sa.Column("terms_url", sa.String(length=300), nullable=False),
        sa.Column("access_url", sa.String(length=300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "forecast_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=32), nullable=False),
        sa.Column("init_time", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("processing_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("last_successful_update", sa.DateTime(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("lead_hours", sa.Integer(), nullable=True),
        sa.Column("native_steps", _json_type(), nullable=True),
        sa.Column("map_steps", _json_type(), nullable=True),
        sa.Column("run_metadata", _json_type(), nullable=True),
        sa.ForeignKeyConstraint(["model_id"], ["weather_models.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_id", "init_time", name="uq_run_model_init"),
    )
    op.create_index(op.f("ix_forecast_runs_init_time"), "forecast_runs", ["init_time"], unique=False)
    op.create_index(op.f("ix_forecast_runs_model_id"), "forecast_runs", ["model_id"], unique=False)
    op.create_index(op.f("ix_forecast_runs_status"), "forecast_runs", ["status"], unique=False)
    op.create_table(
        "locations",
        sa.Column("id", sa.String(length=96), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("state_code", sa.String(length=8), nullable=False),
        sa.Column("state_name", sa.String(length=80), nullable=False),
        sa.Column("type", sa.String(length=24), nullable=False),
        sa.Column("is_state_capital", sa.Boolean(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
        sa.Column("population", sa.Integer(), nullable=True),
        sa.Column("aliases", _json_type(), nullable=False),
        sa.Column("search_text", sa.String(length=240), nullable=False),
        sa.Column("source", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(["state_code"], ["states.code"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_locations_name"), "locations", ["name"], unique=False)
    op.create_index(op.f("ix_locations_search_text"), "locations", ["search_text"], unique=False)
    op.create_index(op.f("ix_locations_state_code"), "locations", ["state_code"], unique=False)
    op.create_table(
        "forecast_products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("parameter", sa.String(length=80), nullable=False),
        sa.Column("product_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("storage_uri", sa.String(length=300), nullable=False),
        sa.Column("units", sa.String(length=48), nullable=True),
        sa.Column("product_metadata", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["forecast_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_forecast_products_run_id"), "forecast_products", ["run_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_forecast_products_run_id"), table_name="forecast_products")
    op.drop_table("forecast_products")
    op.drop_index(op.f("ix_locations_state_code"), table_name="locations")
    op.drop_index(op.f("ix_locations_search_text"), table_name="locations")
    op.drop_index(op.f("ix_locations_name"), table_name="locations")
    op.drop_table("locations")
    op.drop_index(op.f("ix_forecast_runs_status"), table_name="forecast_runs")
    op.drop_index(op.f("ix_forecast_runs_model_id"), table_name="forecast_runs")
    op.drop_index(op.f("ix_forecast_runs_init_time"), table_name="forecast_runs")
    op.drop_table("forecast_runs")
    op.drop_table("weather_models")
    op.drop_index(op.f("ix_states_slug"), table_name="states")
    op.drop_index(op.f("ix_states_search_text"), table_name="states")
    op.drop_index(op.f("ix_states_name"), table_name="states")
    op.drop_table("states")
    op.drop_index(op.f("ix_processing_jobs_run_id"), table_name="processing_jobs")
    op.drop_index(op.f("ix_processing_jobs_job_type"), table_name="processing_jobs")
    op.drop_table("processing_jobs")
    op.drop_table("data_sources")
    op.drop_table("alerts")
