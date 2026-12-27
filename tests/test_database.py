from __future__ import annotations

from sqlalchemy import func

from nwi_core.db import DataSource, ForecastRun, Location, State, WeatherModel
from tests.synthetic import SyntheticEnv


def test_database_seeds_reference_data_idempotently(env: SyntheticEnv) -> None:
    with env.db.session() as session:
        assert session.query(func.count(WeatherModel.id)).scalar() == 2
        assert session.query(func.count(DataSource.id)).scalar() == 3
        assert session.query(func.count(State.code)).scalar() == 37
        assert session.query(func.count(Location.id)).scalar() == 72
        assert (
            session.query(func.count(Location.id))
            .filter(Location.is_state_capital.is_(True))
            .scalar()
            == 37
        )
        lagos = session.get(State, "NG-LA")
        fct = session.get(State, "NG-FC")
        assert lagos is not None and lagos.name == "Lagos" and lagos.capital == "Ikeja"
        assert fct is not None and fct.name == "Federal Capital Territory"
        abuja = session.get(Location, "abuja-ng-fc")
        assert abuja is not None and abuja.is_state_capital and abuja.type == "capital"
        assert lagos.search_text == "lagos ikeja ng la state"

    # Seeding is an idempotent upsert, safe to run on every process start.
    env.db.seed(env.settings)
    with env.db.session() as session:
        assert session.query(func.count(State.code)).scalar() == 37
        assert session.query(func.count(Location.id)).scalar() == 72
        assert session.query(func.count(WeatherModel.id)).scalar() == 2
        assert session.query(func.count(DataSource.id)).scalar() == 3


def test_published_runs_were_persisted_with_products(env: SyntheticEnv) -> None:
    with env.db.session() as session:
        runs = session.query(ForecastRun).order_by(ForecastRun.id).all()
        by_id = {run.id: run for run in runs}
        assert set(by_id) == {
            "gfs-20261227T12Z",
            "ecmwf-20261227T06Z",
            "gfs-20261227T06Z",
            "gfs-20261220T00Z",
        }
        assert by_id["gfs-20261227T12Z"].status == "PUBLISHED"
        assert by_id["gfs-20261227T12Z"].lead_hours == 48
        assert len(by_id["gfs-20261227T12Z"].native_steps) == 49
        assert len(by_id["ecmwf-20261227T06Z"].native_steps) == 17
        assert by_id["gfs-20261227T06Z"].status == "SUPERSEDED"
        assert by_id["gfs-20261220T00Z"].status == "FAILED"
        assert "synthetic validation failure" in by_id["gfs-20261220T00Z"].error_message
        # 3 aggregate products + one map_layer product per configured layer.
        assert len(by_id["gfs-20261227T12Z"].products) == 7
