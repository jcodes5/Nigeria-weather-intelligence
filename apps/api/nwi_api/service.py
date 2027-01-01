"""Forecast query service backing the versioned API.

The service is intentionally independent of FastAPI so it can be unit-tested
and reused by the ingestion/processing verification scripts.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

import numpy as np
import xarray as xr
from sqlalchemy import text

from nwi_core.cadence import (
    cadence_segments,
    expected_steps_for_window,
    step_intervals_hours,
)
from nwi_core.config import Settings
from nwi_core.db import (
    RUN_EXPIRED,
    RUN_FAILED,
    RUN_PUBLISHED,
    RUN_SUPERSEDED,
    DataSource,
    Database,
    ForecastRun,
    Location,
    State,
)
from nwi_core.geography import (
    load_countries_geojson,
    load_places,
    load_states_geojson,
)
from nwi_core.parameters import ParameterRegistry, get_registry
from nwi_core.provenance import (
    ALERTS_STATUS_NOTE,
    FORECAST_DISCLAIMER,
    INDEPENDENCE_DISCLAIMER,
    freshness,
)
from nwi_core.science import (
    sample_point,
    wind_direction_from_components,
    wind_speed_from_components,
)
from nwi_core.storage import ObjectStorage, get_storage
from nwi_core.text import normalize_search_text
from nwi_core.timeutil import (
    LAGOS_TZ,
    ensure_utc,
    iso_utc,
    parse_utc,
    to_lagos,
    utcnow,
)

from .cache import TTLCache
from .errors import ApiError
from .serializers import (
    data_age_hours,
    serialize_location,
    serialize_run_summary,
    serialize_state,
)

GEOMETRY_SOURCE = {
    "name": "Natural Earth",
    "version": "v5.1.2",
    "licence": "Public domain",
    "attribution": "Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.",
    "url": "https://www.naturalearthdata.com/",
    "notes": (
        "Administrative boundaries are simplified for web display and are not authoritative "
        "for legal, survey or navigational use."
    ),
}

INTERPOLATION_METHODS = ("bilinear", "nearest")
SUPPORTED_MODELS = ("gfs", "ecmwf")

LAYER_DATA_VAR = {
    "temperature_2m": "temperature_2m_frame",
    "relative_humidity_2m": "relative_humidity_2m_frame",
    "wind_speed_10m": "wind_speed_10m_frame",
    "precipitation_3h": "precipitation_3h_frame",
}

COMPARE_DATA_VAR = {
    "temperature_2m": ("temperature_2m_frame", None),
    "relative_humidity_2m": ("relative_humidity_2m_frame", None),
    "wind_speed_10m": ("wind_speed_10m_frame", "wind_direction_10m_frame"),
    "precipitation_3h": ("precipitation_3h_frame", None),
}

PRECIPITATION_STEP_ZERO_REASON = (
    "No precipitation accumulation ends at forecast step 0 h (initialisation time). "
    "Precipitation is an accumulation over an interval, so no value exists for this step."
)


def iso_wat(dt: datetime) -> str:
    return to_lagos(dt).isoformat(timespec="seconds")


def _rounded(value: Any, digits: int) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    result = round(numeric, digits)
    if result == 0:
        result = 0.0
    return result


def _mean(values: Iterable[float | None]) -> float | None:
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not finite:
        return None
    return sum(finite) / len(finite)


def _min(values: Iterable[float | None]) -> float | None:
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return min(finite) if finite else None


def _max(values: Iterable[float | None]) -> float | None:
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return max(finite) if finite else None


class ForecastService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        storage: ObjectStorage | None = None,
        registry: ParameterRegistry | None = None,
    ):
        self.settings = settings
        self.db = db
        self.storage = storage or get_storage(settings)
        self.registry = registry or get_registry(settings)
        self.cache = TTLCache(maxsize=256, ttl_seconds=float(max(5, settings.cache_ttl_seconds)))
        self._dataset_cache = TTLCache(
            maxsize=8, ttl_seconds=float(max(300, settings.cache_ttl_seconds * 10))
        )
        self._geometry_cache: TTLCache = TTLCache(maxsize=8, ttl_seconds=3600.0)

    # ------------------------------------------------------------------
    # Health and reference data
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        now = utcnow()
        try:
            with self.db.session() as session:
                session.execute(text("SELECT 1"))
                published = (
                    session.query(ForecastRun)
                    .filter(ForecastRun.status == RUN_PUBLISHED)
                    .all()
                )
        except Exception as exc:  # pragma: no cover - operational failure path
            raise ApiError(
                503,
                "database_unavailable",
                "The database is not reachable.",
                {"error_type": type(exc).__name__},
            ) from exc
        storage_check: dict[str, Any]
        try:
            checked = self.storage.check()
            storage_check = {"ok": True, "driver": self.settings.storage_driver}
            if isinstance(checked, dict):
                storage_check.update({k: v for k, v in checked.items() if k != "ok"})
        except Exception as exc:
            storage_check = {
                "ok": False,
                "driver": self.settings.storage_driver,
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            }
        latest: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        stale_models: list[str] = []
        for run in sorted(published, key=lambda r: ensure_utc(r.init_time)):
            fresh = freshness(
                run.init_time,
                now=now,
                fresh_after_hours=self.settings.fresh_after_hours,
                delayed_after_hours=self.settings.delayed_after_hours,
            )
            is_stale = fresh["status"] == "stale"
            if is_stale:
                stale_models.append(run.model_id)
                warnings.append(f"stale_forecast:{run.model_id}")
            latest[run.model_id] = {
                "run_id": run.id,
                "init_time": iso_utc(run.init_time),
                "published_at": iso_utc(run.published_at),
                "data_age_hours": data_age_hours(run, now),
                "freshness": fresh,
                "stale": is_stale,
            }
        if not latest:
            warnings.append("no_published_runs")
        if not storage_check["ok"]:
            warnings.append("storage_unavailable")
        return {
            "status": "ok" if storage_check["ok"] else "degraded",
            "service": "nwi-api",
            "api_version": "v1",
            "processing_version": self.settings.processing_version,
            "checked_at": iso_utc(now),
            "checks": {
                "database": {"ok": True, "dialect": self.db.dialect_name},
                "storage": storage_check,
            },
            "published_runs": latest,
            "stale": bool(stale_models),
            "stale_models": stale_models,
            "warnings": warnings,
        }

    def list_models(self) -> dict[str, Any]:
        now = utcnow()
        with self.db.session() as session:
            latest_runs: dict[str, ForecastRun] = {}
            for model_id in self.registry.models:
                run = self._latest_published(session, model_id)
                if run is not None:
                    latest_runs[model_id] = run
            models = []
            for model_id in self.registry.models:
                meta = self.registry.model(model_id)
                latest = latest_runs.get(model_id)
                models.append(
                    {
                        "id": model_id,
                        "name": meta["name"],
                        "long_name": meta["long_name"],
                        "provider": meta["provider"],
                        "resolution_deg": meta["resolution_deg"],
                        "cycle_hours_utc": meta["cycle_hours_utc"],
                        "native_step_cadence_minutes": meta.get("native_step_cadence_minutes"),
                        "map_step_cadence_minutes": meta.get("map_step_cadence_minutes"),
                        "licence": meta["licence"],
                        "attribution": meta["attribution"],
                        "terms_url": meta["terms_url"],
                        "access_url": meta["access_url"],
                        "source_variables": meta.get("source_variables"),
                        "notes": meta.get("notes"),
                        "available": latest is not None,
                        "latest_run": (
                            serialize_run_summary(latest, self.settings, now=now, is_latest=True)
                            if latest is not None
                            else None
                        ),
                    }
                )
            parameters = []
            for pid, p in self.registry.parameters.items():
                parameters.append(
                    {
                        "id": pid,
                        "display_name": p["display_name"],
                        "short_name": p["short_name"],
                        "units": p["units"],
                        "kind": p["kind"],
                        "level": p["level"],
                        "description": p["description"],
                        "provenance_note": p["provenance_note"],
                        "display": p.get("display"),
                        "is_map_layer": pid in self.registry.map_layers,
                        "comparable": pid in self.registry.compare_parameters,
                    }
                )
        return {
            "models": models,
            "parameters": parameters,
            "map_layers": self.registry.map_layers,
            "compare_parameters": self.registry.compare_parameters,
            "map_frame_step_hours": self.registry.map_frame_step_hours,
            "config_version": self.registry.version,
            "forecast_disclaimer": FORECAST_DISCLAIMER,
            "independence_disclaimer": INDEPENDENCE_DISCLAIMER,
        }

    def list_runs(
        self, model: str | None = None, status: str | None = None, limit: int = 20
    ) -> dict[str, Any]:
        if model is not None and model not in SUPPORTED_MODELS:
            raise ApiError(
                422,
                "unknown_model",
                f"Unknown model '{model}'.",
                {"available_models": list(SUPPORTED_MODELS)},
            )
        with self.db.session() as session:
            session.expire_all()
            query = session.query(ForecastRun)
            if model is not None:
                query = query.filter(ForecastRun.model_id == model)
            if status is not None:
                query = query.filter(ForecastRun.status == status.upper())
            runs = query.order_by(ForecastRun.init_time.desc()).limit(limit).all()
            latest_ids = {
                m: (r.id if (r := self._latest_published(session, m)) is not None else None)
                for m in SUPPORTED_MODELS
            }
            now = utcnow()
            items = []
            for run in runs:
                summary = serialize_run_summary(
                    run,
                    self.settings,
                    now=now,
                    is_latest=latest_ids.get(run.model_id) == run.id,
                )
                if run.status not in (RUN_PUBLISHED, RUN_SUPERSEDED):
                    summary["error_message"] = run.error_message
                items.append(summary)
        return {"runs": items, "count": len(items)}

    # ------------------------------------------------------------------
    # Run resolution and artefacts
    # ------------------------------------------------------------------

    def _validate_model(self, model_id: str) -> None:
        if model_id not in SUPPORTED_MODELS:
            raise ApiError(
                422,
                "unknown_model",
                f"Unknown model '{model_id}'.",
                {"available_models": list(SUPPORTED_MODELS)},
            )

    def _latest_published(self, session, model_id: str) -> ForecastRun | None:
        return (
            session.query(ForecastRun)
            .filter(ForecastRun.model_id == model_id, ForecastRun.status == RUN_PUBLISHED)
            .order_by(ForecastRun.init_time.desc())
            .first()
        )

    def _resolve_run(self, session, model_id: str, run_id: str | None) -> tuple[ForecastRun, bool]:
        self._validate_model(model_id)
        if run_id:
            run = session.get(ForecastRun, run_id)
            if run is None or run.model_id != model_id:
                raise ApiError(
                    404,
                    "run_not_found",
                    f"Forecast run '{run_id}' was not found for model '{model_id}'.",
                    {"model_id": model_id, "run_id": run_id},
                )
            if run.status == RUN_EXPIRED:
                raise ApiError(
                    410,
                    "run_expired",
                    f"Forecast run '{run_id}' has expired and its data was removed by retention.",
                    {"run_id": run_id, "status": run.status},
                )
            if run.status not in (RUN_PUBLISHED, RUN_SUPERSEDED):
                raise ApiError(
                    409,
                    "run_not_published",
                    f"Forecast run '{run_id}' is not available (status: {run.status}).",
                    {"run_id": run_id, "status": run.status},
                )
            return run, run.status == RUN_PUBLISHED
        run = self._latest_published(session, model_id)
        if run is None:
            raise ApiError(
                404,
                "no_published_run",
                f"No published forecast run is available for model '{model_id}'.",
                {"model_id": model_id},
            )
        return run, True

    def _product_key(self, run: ForecastRun, product: str) -> str:
        products = (run.run_metadata or {}).get("products") or {}
        key = products.get(product)
        if key:
            return key
        defaults = {
            "gridded_dataset": f"processed/{run.model_id}/{run.id}/forecast.nc",
            "metadata": f"processed/{run.model_id}/{run.id}/metadata.json",
            "overview": f"processed/{run.model_id}/{run.id}/overview.json",
        }
        return defaults[product]

    def load_metadata(self, run: ForecastRun) -> dict[str, Any]:
        key = self._product_key(run, "metadata")
        cache_key = f"metadata:{key}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached
        if not self.storage.exists(key):
            raise ApiError(
                503,
                "product_unavailable",
                f"Processed metadata for run '{run.id}' is unavailable.",
                {"run_id": run.id},
            )
        meta = self.storage.read_json(key)
        self.cache.set(cache_key, meta)
        return meta

    def load_overview(self, run: ForecastRun) -> dict[str, Any]:
        key = self._product_key(run, "overview")
        cache_key = f"overview:{key}"
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached
        if not self.storage.exists(key):
            raise ApiError(
                503,
                "product_unavailable",
                f"Processed overview for run '{run.id}' is unavailable.",
                {"run_id": run.id},
            )
        overview = self.storage.read_json(key)
        self.cache.set(cache_key, overview)
        return overview

    def load_dataset(self, run: ForecastRun) -> xr.Dataset:
        key = self._product_key(run, "gridded_dataset")
        cache_key = f"dataset:{key}"
        cached = self._dataset_cache.get(cache_key)
        if cached is not None:
            return cached
        if not self.storage.exists(key):
            raise ApiError(
                503,
                "product_unavailable",
                f"Processed gridded dataset for run '{run.id}' is unavailable.",
                {"run_id": run.id},
            )
        try:
            # ``materialize`` yields a direct file for local storage or a
            # temporary download for remote storage; the loaded xarray dataset
            # is cached in memory afterwards.
            with self.storage.materialize(key) as path:
                with xr.open_dataset(path) as opened:
                    ds = opened.load()
        except Exception as exc:
            raise ApiError(
                503,
                "product_unreadable",
                f"Processed gridded dataset for run '{run.id}' could not be opened.",
                {"run_id": run.id, "error_type": type(exc).__name__},
            ) from exc
        self._dataset_cache.set(cache_key, ds)
        return ds

    def _run_summary(self, run: ForecastRun, is_latest: bool) -> dict[str, Any]:
        return serialize_run_summary(run, self.settings, is_latest=is_latest)

    def _provenance(
        self, run: ForecastRun, meta: dict[str, Any], is_latest: bool
    ) -> dict[str, Any]:
        summary = self._run_summary(run, is_latest)
        model_meta = self.registry.model(run.model_id)
        summary.update(
            {
                "is_latest_published": summary["freshness"].get("is_latest_published"),
                "attribution": model_meta["attribution"],
                "licence": model_meta["licence"],
                "terms_url": model_meta["terms_url"],
                "access_url": model_meta["access_url"],
                "source_variables": model_meta.get("source_variables"),
                "native_interval_hours": meta.get("native_interval_hours"),
                "native_cadence_segments": cadence_segments(
                    meta.get("native_step_hours") or run.native_steps or []
                ),
                "frame_step_hours": meta.get("frame_step_hours"),
                "frame_cadence_segments": cadence_segments(
                    meta.get("frame_lead_hours") or run.map_steps or []
                ),
                "frame_step_note": meta.get("frame_step_note"),
                "processing_version": meta.get("processing_version", run.processing_version),
                "grid": meta.get("grid"),
            }
        )
        return summary

    # ------------------------------------------------------------------
    # Locations
    # ------------------------------------------------------------------

    def list_states(self) -> dict[str, Any]:
        with self.db.session() as session:
            states = session.query(State).order_by(State.name).all()
            items = [serialize_state(s) for s in states]
        return {
            "states": items,
            "count": len(items),
            "note": (
                "36 states and the Federal Capital Territory. State point coordinates are the "
                "state centroid (inside the state boundary); capital coordinates are also provided."
            ),
        }

    def list_places(self) -> dict[str, Any]:
        with self.db.session() as session:
            places = (
                session.query(Location)
                .order_by(Location.state_code, Location.is_state_capital.desc(), Location.name)
                .all()
            )
            items = [serialize_location(p) for p in places]
        return {
            "places": items,
            "count": len(items),
            "note": (
                "37 state/FCT capitals plus a small curated set of major cities and towns. "
                "This gazetteer is a seed subset, not a complete settlement database."
            ),
        }

    def _geo_states(self) -> dict[str, Any]:
        cached = self._geometry_cache.get("states")
        if cached is None:
            cached = load_states_geojson(self.settings)
            self._geometry_cache.set("states", cached)
        return cached

    def _geo_countries(self) -> dict[str, Any]:
        cached = self._geometry_cache.get("countries")
        if cached is None:
            cached = load_countries_geojson(self.settings)
            self._geometry_cache.set("countries", cached)
        return cached

    def geo_states(self) -> dict[str, Any]:
        import copy

        fc = copy.deepcopy(self._geo_states())
        return {
            **fc,
            "attribution": GEOMETRY_SOURCE["attribution"],
            "licence": GEOMETRY_SOURCE["licence"],
            "source": GEOMETRY_SOURCE,
        }

    def geo_countries(self) -> dict[str, Any]:
        import copy

        fc = copy.deepcopy(self._geo_countries())
        return {
            **fc,
            "attribution": GEOMETRY_SOURCE["attribution"],
            "licence": GEOMETRY_SOURCE["licence"],
            "source": GEOMETRY_SOURCE,
        }

    def geo_places(self) -> dict[str, Any]:
        return self.list_places()

    def geo_states_meta(self) -> dict[str, Any]:
        return dict(GEOMETRY_SOURCE)

    def _place_item(self, loc: Location) -> dict[str, Any]:
        item = serialize_location(loc)
        item["coordinates_basis"] = "settlement coordinates (gazetteer)"
        item["point_note"] = (
            "Representative gazetteer coordinates for the settlement; forecast values are "
            "extracted from the nearest model grid."
        )
        return item

    def _state_item(self, state: State) -> dict[str, Any]:
        item = serialize_state(state)
        item["coordinates_basis"] = "state centroid"
        return item

    def search_locations(self, query: str, limit: int = 10) -> dict[str, Any]:
        normalized = normalize_search_text(query)
        if not normalized:
            return {"query": query, "results": [], "count": 0}
        pattern = f"%{normalized}%"
        with self.db.session() as session:
            states = session.query(State).filter(State.search_text.like(pattern)).all()
            places = session.query(Location).filter(Location.search_text.like(pattern)).all()
            candidates: list[tuple[tuple, dict[str, Any]]] = []
            for state in states:
                score = self._rank(state.name, state.aliases or [], state.search_text, normalized)
                item = self._state_item(state)
                candidates.append(
                    (
                        (score, 0, 0, normalize_search_text(state.name)),
                        {**item, "match_type": "state", "score": score},
                    )
                )
            for loc in places:
                score = self._rank(loc.name, loc.aliases or [], loc.search_text, normalized)
                kind_priority = {"capital": 1, "city": 2, "town": 3}.get(loc.type, 4)
                item = self._place_item(loc)
                candidates.append(
                    (
                        (score, kind_priority, -(loc.population or 0), normalize_search_text(loc.name)),
                        {**item, "match_type": loc.type, "score": score},
                    )
                )
            candidates.sort(key=lambda pair: pair[0])
            results = [item for _, item in candidates[:limit]]
        return {
            "query": query,
            "normalized_query": normalized,
            "results": results,
            "count": len(results),
            "note": "Local gazetteer search only; coordinate searches are not geocoded externally.",
        }

    @staticmethod
    def _rank(name: str, aliases: list[str], search_text: str, query: str) -> int:
        norm_name = normalize_search_text(name)
        if norm_name == query or any(normalize_search_text(a) == query for a in aliases):
            return 0
        if norm_name.startswith(query):
            return 1
        tokens = search_text.split()
        if any(token.startswith(query) for token in tokens):
            return 1
        return 2

    def resolve_location_record(self, session, location_id: str) -> tuple[dict[str, Any], float, float]:
        raw = location_id.strip()
        state_code = None
        if raw.lower().startswith("state-"):
            state_code = raw[6:].upper()
        elif raw.upper().startswith("NG-"):
            state_code = raw.upper()
        if state_code:
            state = session.get(State, state_code)
            if state is None:
                raise ApiError(
                    404,
                    "location_not_found",
                    f"State '{state_code}' was not found.",
                    {"location_id": location_id},
                )
            return self._state_item(state), state.centroid_lat, state.centroid_lon
        loc = session.get(Location, raw)
        if loc is None:
            loc = session.get(Location, raw.lower())
        if loc is None:
            raise ApiError(
                404,
                "location_not_found",
                f"Location '{location_id}' was not found.",
                {"location_id": location_id},
            )
        return self._place_item(loc), loc.lat, loc.lon

    def resolve_point(
        self,
        session,
        *,
        location_id: str | None,
        lat: float | None,
        lon: float | None,
        grid: dict[str, Any],
    ) -> dict[str, Any]:
        if location_id and (lat is not None or lon is not None):
            raise ApiError(
                422,
                "invalid_request",
                "Provide either location_id or lat/lon coordinates, not both.",
                {"parameters": ["location_id", "lat", "lon"]},
            )
        if location_id:
            item, plat, plon = self.resolve_location_record(session, location_id)
            return {**item, "lat": plat, "lon": plon}
        if lat is None or lon is None:
            raise ApiError(
                422,
                "location_required",
                "Provide a location_id or both lat and lon query parameters.",
                {"parameters": ["location_id", "lat", "lon"]},
            )
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise ApiError(422, "invalid_coordinates", "lat and lon must be finite numbers.")
        lat_min, lat_max = grid["lat_min"], grid["lat_max"]
        lon_min, lon_max = grid["lon_min"], grid["lon_max"]
        if not (lat_min - 1e-9 <= lat <= lat_max + 1e-9 and lon_min - 1e-9 <= lon <= lon_max + 1e-9):
            raise ApiError(
                422,
                "outside_grid",
                "The requested coordinates lie outside the processed Nigeria model window.",
                {
                    "lat": lat,
                    "lon": lon,
                    "grid_bounds": {
                        "lat_min": lat_min,
                        "lat_max": lat_max,
                        "lon_min": lon_min,
                        "lon_max": lon_max,
                    },
                },
            )
        return {
            "id": None,
            "kind": "coordinates",
            "type": "coordinates",
            "name": "Selected coordinates",
            "display_name": f"{lat:.3f}°, {lon:.3f}°",
            "state_code": None,
            "state_name": None,
            "lat": float(lat),
            "lon": float(lon),
            "coordinates_basis": "user-supplied coordinates",
            "point_note": (
                "Coordinates provided by the caller. Values are extracted from the model grid "
                "at this position."
            ),
        }

    # ------------------------------------------------------------------
    # Point sampling
    # ------------------------------------------------------------------

    def _sampling_rounding(self) -> dict[str, int]:
        return {
            "temperature_2m": int(self.registry.parameter("temperature_2m")["rounding"]),
            "relative_humidity_2m": int(self.registry.parameter("relative_humidity_2m")["rounding"]),
            "wind_speed_10m": int(self.registry.parameter("wind_speed_10m")["rounding"]),
            "wind_direction_10m": int(self.registry.parameter("wind_direction_10m")["rounding"]),
            "precipitation_interval_mm": int(
                self.registry.parameter("precipitation_interval_mm")["rounding"]
            ),
            "precipitation_3h": int(self.registry.parameter("precipitation_3h")["rounding"]),
        }

    def sample_series(
        self,
        *,
        ds: xr.Dataset,
        run: ForecastRun,
        meta: dict[str, Any],
        lat: float,
        lon: float,
        method: str,
    ) -> list[dict[str, Any]]:
        if method not in INTERPOLATION_METHODS:
            raise ApiError(
                422,
                "invalid_interpolation_method",
                f"Unsupported interpolation method '{method}'.",
                {"available": list(INTERPOLATION_METHODS)},
            )
        lats = np.asarray(ds["lat"].values, dtype=np.float64)
        lons = np.asarray(ds["lon"].values, dtype=np.float64)
        leads = [int(x) for x in ds["lead_hour"].values]
        init = ensure_utc(run.init_time)
        rounding = self._sampling_rounding()

        t_arr = ds["temperature_2m"].values
        rh_arr = ds["relative_humidity_2m"].values
        u_arr = ds["wind_u_10m"].values
        v_arr = ds["wind_v_10m"].values
        p_arr = ds["precipitation_interval_mm"].values

        frame_leads = [int(x) for x in ds["frame_lead_hour"].values]
        p3_arr = ds["precipitation_3h_frame"].values
        frame_index = {lead: i for i, lead in enumerate(frame_leads)}

        cadence = int(meta["native_interval_hours"])
        intervals = step_intervals_hours(leads, base_cadence_hours=cadence)
        entries: list[dict[str, Any]] = []
        for i, lead in enumerate(leads):
            valid = init + timedelta(hours=lead)

            t_val = sample_point(lats, lons, t_arr[i], lat, lon, method)
            rh_val = sample_point(lats, lons, rh_arr[i], lat, lon, method)
            u_val = sample_point(lats, lons, u_arr[i], lat, lon, method)
            v_val = sample_point(lats, lons, v_arr[i], lat, lon, method)
            if u_val is None or v_val is None:
                ws_val = None
                wd_val = None
            else:
                ws_val = float(wind_speed_from_components(np.array(u_val), np.array(v_val)))
                wd_val = float(wind_direction_from_components(np.array(u_val), np.array(v_val)))
            p_val = sample_point(lats, lons, p_arr[i], lat, lon, method)

            entry: dict[str, Any] = {
                "lead_hours": lead,
                "valid_time": iso_utc(valid),
                "valid_time_wat": iso_wat(valid),
                "interval_hours": intervals[i],
                "temperature_2m": _rounded(t_val, rounding["temperature_2m"]),
                "relative_humidity_2m": _rounded(rh_val, rounding["relative_humidity_2m"]),
                "wind_speed_10m": _rounded(ws_val, rounding["wind_speed_10m"]),
                "wind_direction_10m": _rounded(wd_val, rounding["wind_direction_10m"]),
                "precipitation_interval_mm": _rounded(
                    p_val, rounding["precipitation_interval_mm"]
                ),
            }
            if entry["wind_direction_10m"] is not None and entry["wind_direction_10m"] >= 360:
                entry["wind_direction_10m"] = 0.0
            if lead in frame_index and lead % 3 == 0:
                p3_val = sample_point(
                    lats, lons, p3_arr[frame_index[lead]], lat, lon, method
                )
                entry["precipitation_3h"] = _rounded(p3_val, rounding["precipitation_3h"])
            entries.append(entry)
        return entries

    def _point_context(
        self,
        *,
        model: str,
        run_id: str | None,
        location_id: str | None,
        lat: float | None,
        lon: float | None,
        method: str,
    ) -> tuple[ForecastRun, bool, dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
        with self.db.session() as session:
            run, is_latest = self._resolve_run(session, model, run_id)
            meta = self.load_metadata(run)
            point = self.resolve_point(
                session, location_id=location_id, lat=lat, lon=lon, grid=meta["grid"]
            )
            ds = self.load_dataset(run)
        series = self.sample_series(
            ds=ds, run=run, meta=meta, lat=point["lat"], lon=point["lon"], method=method
        )
        return run, is_latest, meta, point, self._provenance(run, meta, is_latest), series

    def _point_meta(self, meta: dict[str, Any], method: str) -> dict[str, Any]:
        return {
            "extraction": {
                "method": method,
                "wind": (
                    "10 m wind components (u, v) are interpolated first, then speed and "
                    "meteorological direction (direction FROM) are derived from the interpolated "
                    "components so directional interpolation is circularly consistent."
                ),
                "missing_data": (
                    "Missing model values are returned as null and are never zero-filled. "
                    "Bilinear extraction returns null if any surrounding grid point is missing."
                ),
                "grid": meta["grid"],
            }
        }

    def _point_precipitation_info(self, meta: dict[str, Any]) -> dict[str, Any]:
        info = dict(meta.get("precipitation") or {})
        info.update(
            {
                "point_interval_hours": meta["native_interval_hours"],
                "cadence_segments": cadence_segments(meta.get("native_step_hours") or []),
                "interval_hours_note": (
                    "Base/finest native cadence is shown as point_interval_hours; each "
                    "hourly entry reports its own interval_hours because the native step "
                    "interval changes over the horizon (GFS at 120 h, ECMWF at 144 h)."
                ),
                "step_zero_note": PRECIPITATION_STEP_ZERO_REASON,
                "units": "mm",
            }
        )
        return info

    def point_forecast(
        self,
        *,
        model: str,
        run_id: str | None,
        location_id: str | None,
        lat: float | None,
        lon: float | None,
        method: str,
    ) -> dict[str, Any]:
        run, is_latest, meta, point, provenance, series = self._point_context(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
        first = series[0]
        return {
            "location": point,
            "current": {
                "lead_hours": first["lead_hours"],
                "valid_time": first["valid_time"],
                "valid_time_wat": first["valid_time_wat"],
                "temperature_2m": first["temperature_2m"],
                "relative_humidity_2m": first["relative_humidity_2m"],
                "wind_speed_10m": first["wind_speed_10m"],
                "wind_direction_10m": first["wind_direction_10m"],
                "precipitation_interval_mm": first["precipitation_interval_mm"],
                "precipitation_3h": first.get("precipitation_3h"),
                "interval_hours": first["interval_hours"],
            },
            "is_observation": False,
            "value_note": (
                "Values at forecast step 0 (model initialisation time). These are numerical model "
                "output, not weather station observations."
            ),
            "units": {
                "temperature_2m": "°C",
                "relative_humidity_2m": "%",
                "wind_speed_10m": "m/s",
                "wind_direction_10m": "degrees",
                "precipitation_interval_mm": "mm",
                "precipitation_3h": "mm / 3 h",
            },
            "display_conversions": {
                "wind_speed_10m_kmh": {"factor": 3.6, "unit": "km/h"}
            },
            "precipitation": self._point_precipitation_info(meta),
            "series_summary": {
                "native_steps": len(series),
                "first_valid_time": series[0]["valid_time"],
                "last_valid_time": series[-1]["valid_time"],
                "cadence_hours": int(meta["native_interval_hours"]),
                "cadence_segments": cadence_segments(
                    [entry["lead_hours"] for entry in series]
                ),
            },
            "provenance": provenance,
            "meta": self._point_meta(meta, method),
        }

    def hourly_forecast(
        self,
        *,
        model: str,
        run_id: str | None,
        location_id: str | None,
        lat: float | None,
        lon: float | None,
        method: str,
    ) -> dict[str, Any]:
        run, is_latest, meta, point, provenance, series = self._point_context(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
        cadence = int(meta["native_interval_hours"])
        leads = [int(entry["lead_hours"]) for entry in series]
        segments = cadence_segments(leads)
        hourly_complete = bool(leads) and leads == list(range(0, leads[-1] + 1))
        missing_steps = [
            e["lead_hours"]
            for e in series
            if e["temperature_2m"] is None
            or e["relative_humidity_2m"] is None
            or e["wind_speed_10m"] is None
        ]
        if len(segments) <= 1:
            cadence_note = (
                "One-hour native steps: every hour from 0 to the horizon is present."
                if hourly_complete
                else (
                    f"This dataset contains {cadence}-hourly native model steps only. Values between "
                    "the listed valid times are not provided and no hourly values are implied."
                )
            )
        else:
            parts = []
            for segment in segments:
                interval = int(segment["interval_hours"])
                label = "hourly" if interval == 1 else f"{interval}-hourly"
                parts.append(
                    f"{label} from {segment['start_lead_hours']} to {segment['end_lead_hours']} h"
                )
            cadence_note = (
                "Native model steps are " + ", then ".join(parts) + ". Values between the "
                "listed valid times are not provided and no hourly values are implied."
            )
        return {
            "location": point,
            "cadence_hours": cadence,
            "cadence_minutes": cadence * 60,
            "cadence_segments": segments,
            "hourly_complete": hourly_complete,
            "step_count": len(series),
            "series": series,
            "missing_steps": missing_steps,
            "missing_steps_note": (
                "Lead hours where at least one instantaneous variable is null (missing model data)."
            ),
            "cadence_note": cadence_note,
            "timezone": "UTC timestamps with West Africa Time (WAT, UTC+1) equivalents",
            "units": {
                "temperature_2m": "°C",
                "relative_humidity_2m": "%",
                "wind_speed_10m": "m/s",
                "wind_direction_10m": "degrees FROM",
                "precipitation_interval_mm": "mm",
                "precipitation_3h": "mm / 3 h",
            },
            "display_conversions": {
                "wind_speed_10m_kmh": {"factor": 3.6, "unit": "km/h"}
            },
            "precipitation": self._point_precipitation_info(meta),
            "provenance": provenance,
            "meta": self._point_meta(meta, method),
        }

    def daily_forecast(
        self,
        *,
        model: str,
        run_id: str | None,
        location_id: str | None,
        lat: float | None,
        lon: float | None,
        method: str,
    ) -> dict[str, Any]:
        run, is_latest, meta, point, provenance, series = self._point_context(
            model=model,
            run_id=run_id,
            location_id=location_id,
            lat=lat,
            lon=lon,
            method=method,
        )
        cadence = int(meta["native_interval_hours"])
        segments = cadence_segments([int(entry["lead_hours"]) for entry in series])
        days = self.build_daily(
            series=series,
            cadence_hours=cadence,
            init_time=ensure_utc(run.init_time),
        )
        if len(segments) <= 1:
            sampling_note = (
                "Daily summaries group native model steps by West Africa Time (WAT) calendar day. "
                f"Instantaneous summaries use {cadence}-hourly model output."
                + (
                    " True daily extremes may occur between 3-hourly samples."
                    if cadence > 1
                    else ""
                )
            )
        else:
            segment_parts: list[str] = []
            for segment in segments:
                interval = int(segment["interval_hours"])
                label = "hourly" if interval == 1 else f"{interval}-hourly"
                segment_parts.append(
                    f"{label} from {segment['start_lead_hours']} to {segment['end_lead_hours']} h"
                )
            segment_text = ", then ".join(segment_parts)
            sampling_note = (
                "Daily summaries group native model steps by West Africa Time (WAT) calendar day. "
                f"Native cadence changes over the horizon ({segment_text}); instantaneous "
                "summaries use the native samples listed for each day. True daily extremes may "
                "occur between native samples."
            )
        return {
            "location": point,
            "timezone": "Africa/Lagos (WAT, UTC+1, no daylight saving)",
            "days": days,
            "day_count": len(days),
            "sampling_cadence_hours": cadence,
            "sampling_cadence_segments": segments,
            "sampling_note": sampling_note,
            "precipitation_note": (
                "Daily precipitation totals are only reported when native accumulation intervals "
                "completely and exactly cover the WAT calendar day (00:00–24:00 WAT = 23:00–23:00 UTC). "
                "Otherwise the total is null with a reason rather than being approximated or zero-filled."
            ),
            "units": {
                "temperature_min": "°C",
                "temperature_max": "°C",
                "temperature_mean": "°C",
                "relative_humidity_mean": "%",
                "wind_speed_mean": "m/s",
                "wind_speed_max": "m/s",
                "precipitation_total_mm": "mm / day",
            },
            "provenance": provenance,
            "meta": self._point_meta(meta, method),
        }

    def build_daily(
        self,
        *,
        series: list[dict[str, Any]],
        cadence_hours: int,
        init_time: datetime | None = None,
    ) -> list[dict[str, Any]]:
        if not series:
            return []
        leads = [int(entry["lead_hours"]) for entry in series]
        if init_time is None:
            first = series[0]
            init = parse_utc(first["valid_time"]) - timedelta(hours=int(first["lead_hours"]))
        else:
            init = ensure_utc(init_time)
        by_date: dict[date, list[tuple[datetime, dict[str, Any]]]] = {}
        for entry in series:
            valid = parse_utc(entry["valid_time"])
            local_date = to_lagos(valid).date()
            by_date.setdefault(local_date, []).append((valid, entry))

        days: list[dict[str, Any]] = []
        for day in sorted(by_date):
            items = sorted(by_date[day], key=lambda pair: pair[0])
            entries = [e for _, e in items]
            temps = [e["temperature_2m"] for e in entries]
            rhs = [e["relative_humidity_2m"] for e in entries]
            winds = [e["wind_speed_10m"] for e in entries]

            day_start_utc = datetime.combine(day, time(0, 0), tzinfo=LAGOS_TZ).astimezone(timezone.utc)
            day_end_utc = day_start_utc + timedelta(hours=24)
            expected_steps = expected_steps_for_window(leads, init, day_start_utc, day_end_utc)
            if expected_steps <= 0:
                expected_steps = 24 // cadence_hours

            # Precipitation intervals are attributed to the WAT calendar day
            # they cover, not the WAT date of their end timestamp. An hourly
            # accumulation ending at 23:00 UTC (00:00 WAT next day) covers
            # 23:00-24:00 WAT of the previous day and belongs to that day.
            # Intervals crossing a WAT day boundary (e.g. a 3-hourly step from
            # 22:00-01:00 WAT) belong to no day and are never split or
            # approximated.
            covered_hours = 0.0
            missing_interval = False
            total_precip = 0.0
            intervals_inside = 0
            for entry in series:
                # Step 0 is the model initialisation time; no accumulation
                # interval ends there (its value is structurally null). It must
                # not be counted as forecast coverage or as a missing interval.
                if int(entry["lead_hours"]) <= 0:
                    continue
                end = parse_utc(entry["valid_time"])
                interval_hours = float(entry.get("interval_hours") or cadence_hours)
                start = end - timedelta(hours=interval_hours)
                start_local = to_lagos(start)
                end_local = to_lagos(end)
                if start_local.date() == day and end_local.date() == day:
                    pass
                elif (
                    start_local.date() == day
                    and end_local.date() == day + timedelta(days=1)
                    and end_local.time() == time(0, 0)
                ):
                    pass
                else:
                    continue
                covered_hours += interval_hours
                intervals_inside += 1
                p = entry["precipitation_interval_mm"]
                if p is None:
                    missing_interval = True
                else:
                    total_precip += float(p)

            if abs(covered_hours - 24.0) < 1e-6 and not missing_interval:
                precip_total: float | None = _rounded(total_precip, 2)
                precip_complete = True
                if precip_total is not None and precip_total < 0:
                    precip_total = 0.0
                precip_reason = None
            else:
                precip_total = None
                precip_complete = False
                if covered_hours <= 0:
                    precip_reason = (
                        "Daily total not derivable: no native accumulation interval lies wholly "
                        "inside this WAT calendar day (intervals do not align with the 00:00 WAT / "
                        "23:00 UTC day boundary, or this is the first/last partial day)."
                    )
                elif covered_hours < 24.0:
                    precip_reason = (
                        f"Daily total not derivable exactly: accumulation intervals cover "
                        f"{covered_hours:g} of 24 hours inside this WAT calendar day "
                        "(partial forecast day or cadence not aligned to the WAT day boundary)."
                    )
                else:
                    precip_reason = (
                        "One or more precipitation intervals are missing; the daily total was not computed."
                    )

            first_valid = items[0][0]
            last_valid = items[-1][0]
            partial = len(entries) < expected_steps
            days.append(
                {
                    "date": day.isoformat(),
                    "timezone": "Africa/Lagos",
                    "partial": partial,
                    "steps_included": len(entries),
                    "steps_expected": expected_steps,
                    "sampling_cadence_hours": cadence_hours,
                    "first_valid_time": iso_utc(first_valid),
                    "last_valid_time": iso_utc(last_valid),
                    "first_valid_time_wat": iso_wat(first_valid),
                    "last_valid_time_wat": iso_wat(last_valid),
                    "lead_hours": [e["lead_hours"] for e in entries],
                    "temperature_min": _rounded(_min(temps), 1),
                    "temperature_max": _rounded(_max(temps), 1),
                    "temperature_mean": _rounded(_mean(temps), 1),
                    "relative_humidity_mean": _rounded(_mean(rhs), 1),
                    "wind_speed_mean": _rounded(_mean(winds), 2),
                    "wind_speed_max": _rounded(_max(winds), 2),
                    "precipitation_total_mm": precip_total,
                    "precipitation_complete": precip_complete,
                    "precipitation_covered_hours": covered_hours,
                    "precipitation_intervals_inside": intervals_inside,
                    "precipitation_note": precip_reason,
                }
            )
        return days

    # ------------------------------------------------------------------
    # Overview
    # ------------------------------------------------------------------

    def overview(
        self, *, model: str, run_id: str | None, state: str | None = None
    ) -> dict[str, Any]:
        with self.db.session() as session:
            run, is_latest = self._resolve_run(session, model, run_id)
        meta = self.load_metadata(run)
        overview = self.load_overview(run)
        provenance = self._provenance(run, meta, is_latest)

        states = overview.get("states") or {}
        if state:
            code = state.upper()
            if code not in states:
                raise ApiError(
                    404,
                    "state_not_found",
                    f"State '{state}' is not recognised. Use ISO 3166-2:NG codes such as NG-LA.",
                    {"state": state, "available_examples": ["NG-LA", "NG-KN", "NG-FC"]},
                )
            states = {code: states[code]}

        return {
            "national_series": overview.get("national_series") or [],
            "states": states,
            "state_count": len(overview.get("states") or {}),
            "methodology": overview.get("methodology"),
            "units": overview.get("units"),
            "layers": meta.get("layers"),
            "grid": meta.get("grid"),
            "frame_lead_hours": meta.get("frame_lead_hours"),
            "frame_step_hours": meta.get("frame_step_hours"),
            "frame_cadence_segments": cadence_segments(meta.get("frame_lead_hours") or []),
            "frame_step_note": meta.get("frame_step_note"),
            "provenance": provenance,
        }

    # ------------------------------------------------------------------
    # Maps
    # ------------------------------------------------------------------

    def map_layers(self) -> dict[str, Any]:
        with self.db.session() as session:
            latest = {}
            for m in SUPPORTED_MODELS:
                run = self._latest_published(session, m)
                if run is not None:
                    latest[m] = serialize_run_summary(run, self.settings, is_latest=True)
        return {
            "layers": self.registry.all_layer_metadata(),
            "layers_note": (
                "Layer definitions are the single source of truth for units, legends and color "
                "scales. Missing grid values (null) are rendered transparent, never as zero."
            ),
            "models": {
                "gfs": {
                    "id": "gfs",
                    "name": self.registry.model("gfs")["name"],
                    "available": "gfs" in latest,
                    "latest_run": latest.get("gfs"),
                },
                "ecmwf": {
                    "id": "ecmwf",
                    "name": self.registry.model("ecmwf")["name"],
                    "available": "ecmwf" in latest,
                    "latest_run": latest.get("ecmwf"),
                },
            },
            "frame_step_hours": self.registry.map_frame_step_hours,
            "attribution": {
                "gfs": self.registry.model("gfs")["attribution"],
                "ecmwf": self.registry.model("ecmwf")["attribution"],
                "geography": GEOMETRY_SOURCE["attribution"],
            },
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        }

    def map_frames(self, *, model: str, run_id: str | None) -> dict[str, Any]:
        with self.db.session() as session:
            run, is_latest = self._resolve_run(session, model, run_id)
        meta = self.load_metadata(run)
        provenance = self._provenance(run, meta, is_latest)
        init = ensure_utc(run.init_time)
        frame_leads = [int(x) for x in meta["frame_lead_hours"]]
        layers_meta = meta["layers"]
        frames = []
        for index, lead in enumerate(frame_leads):
            valid = init + timedelta(hours=lead)
            available = [
                layer_id
                for layer_id in self.registry.map_layers
                if lead in layers_meta[layer_id]["available_frame_lead_hours"]
            ]
            missing = [layer_id for layer_id in self.registry.map_layers if layer_id not in available]
            frames.append(
                {
                    "index": index,
                    "lead_hours": lead,
                    "valid_time": iso_utc(valid),
                    "valid_time_wat": iso_wat(valid),
                    "available_layers": available,
                    "missing_layers": missing,
                }
            )
        return {
            "frames": frames,
            "frame_count": len(frames),
            "frame_step_hours": meta["frame_step_hours"],
            "frame_cadence_segments": cadence_segments(frame_leads),
            "frame_step_note": meta.get("frame_step_note"),
            "native_interval_hours": meta["native_interval_hours"],
            "native_cadence_segments": cadence_segments(meta["native_step_hours"]),
            "native_step_hours": meta["native_step_hours"],
            "grid": meta["grid"],
            "layers": self.registry.all_layer_metadata(),
            "layer_availability": layers_meta,
            "provenance": provenance,
        }

    def _serialize_grid(self, arr: np.ndarray, *, digits: int, lat_ascending: bool) -> tuple[list, int]:
        values = np.asarray(arr, dtype=np.float64)
        # API contract: rows run north-to-south, columns west-to-east.
        if lat_ascending:
            values = values[::-1, :]
        flat = values.reshape(-1, order="C")
        missing = 0
        out: list[float | None] = []
        for v in flat:
            if not np.isfinite(v):
                missing += 1
                out.append(None)
            else:
                r = round(float(v), digits)
                if r == 0:
                    r = 0.0
                out.append(r)
        return out, missing

    def _layer_missing_reason(
        self, layer_id: str, lead: int, meta: dict[str, Any] | None = None
    ) -> str:
        if layer_id == "precipitation_3h":
            if lead == 0:
                return PRECIPITATION_STEP_ZERO_REASON
            native_steps = [
                int(value) for value in (meta or {}).get("native_step_hours") or []
            ]
            interval: int | None = None
            if lead in native_steps:
                index = native_steps.index(lead)
                if index > 0:
                    interval = lead - native_steps[index - 1]
            if interval is not None and interval != 3:
                return (
                    f"3-hour accumulation is not available at lead {lead} h because the "
                    f"native model step interval is {interval} h. A coarser accumulation is "
                    "not split into 3-hour values; missing values are preserved as null."
                )
        return (
            f"No finite values are available for layer '{layer_id}' at forecast step {lead} h. "
            "Missing values are preserved as null."
        )

    def _field_payload(
        self,
        *,
        run: ForecastRun,
        meta: dict[str, Any],
        ds: xr.Dataset,
        layer_id: str,
        frame_index: int,
        lead: int,
        provenance: dict[str, Any],
    ) -> dict[str, Any]:
        parameter = self.registry.layer_metadata(layer_id)
        var_name = LAYER_DATA_VAR[layer_id]
        lats = np.asarray(ds["lat"].values, dtype=np.float64)
        lat_ascending = bool(lats[0] < lats[-1])
        digits = int(parameter["rounding"])
        arr = ds[var_name].isel(frame=frame_index).values
        values, missing_count = self._serialize_grid(arr, digits=digits, lat_ascending=lat_ascending)
        total = len(values)
        available = missing_count < total
        init = ensure_utc(run.init_time)
        valid = init + timedelta(hours=lead)
        payload: dict[str, Any] = {
            "layer": parameter,
            "lead_hours": lead,
            "frame_index": frame_index,
            "valid_time": iso_utc(valid),
            "valid_time_wat": iso_wat(valid),
            "grid": meta["grid"],
            "ny": meta["grid"]["ny"],
            "nx": meta["grid"]["nx"],
            "row_order": "north_to_south",
            "col_order": "west_to_east",
            "values": values,
            "available": available,
            "missing_point_count": missing_count,
            "total_point_count": total,
            "missing_reason": None
            if available
            else self._layer_missing_reason(layer_id, lead, meta),
            "units": parameter["units"],
            "provenance": provenance,
        }
        companion_id = (parameter.get("companion") or {}).get("id")
        if companion_id:
            companion_array = ds[COMPARE_DATA_VAR[layer_id][1]].isel(frame=frame_index).values
            comp_digits = int(self.registry.parameter(companion_id)["rounding"])
            comp_values, comp_missing = self._serialize_grid(
                companion_array, digits=comp_digits, lat_ascending=lat_ascending
            )
            payload["companion"] = {
                "parameter": companion_id,
                "units": self.registry.parameter(companion_id)["units"],
                "meaning": "direction_from",
                "display_note": parameter.get("companion_label"),
                "values": comp_values,
                "missing_point_count": comp_missing,
                "note": (
                    "Wind direction is the direction the wind blows FROM (meteorological "
                    "convention). Map flow arrows point toward (direction + 180) mod 360."
                ),
            }
        return payload

    def map_field(
        self,
        *,
        model: str,
        run_id: str | None,
        layer: str,
        lead_hours: int | None,
        valid_time: str | None,
    ) -> dict[str, Any]:
        if layer not in self.registry.map_layers:
            raise ApiError(
                422,
                "unknown_layer",
                f"Unknown map layer '{layer}'.",
                {"available_layers": self.registry.map_layers},
            )
        if lead_hours is None and valid_time is None:
            raise ApiError(
                422,
                "frame_required",
                "Provide lead_hours or valid_time to select a forecast frame.",
                {"parameters": ["lead_hours", "valid_time"]},
            )
        with self.db.session() as session:
            run, is_latest = self._resolve_run(session, model, run_id)
        meta = self.load_metadata(run)
        init = ensure_utc(run.init_time)
        frame_leads = [int(x) for x in meta["frame_lead_hours"]]
        resolved_lead: int | None = None
        if lead_hours is not None:
            if lead_hours not in frame_leads:
                raise ApiError(
                    422,
                    "frame_not_available",
                    f"Lead hour {lead_hours} is not a map frame for run '{run.id}'.",
                    {
                        "lead_hours": lead_hours,
                        "available_frame_lead_hours": frame_leads,
                        "frame_step_hours": meta["frame_step_hours"],
                    },
                )
            resolved_lead = lead_hours
        if valid_time is not None:
            try:
                parsed = parse_utc(valid_time)
            except ValueError as exc:
                raise ApiError(
                    422,
                    "invalid_valid_time",
                    "valid_time must be an ISO 8601 timestamp, e.g. 2026-12-27T15:00:00Z.",
                    {"valid_time": valid_time},
                ) from exc
            matching = [
                lead for lead in frame_leads if init + timedelta(hours=lead) == parsed
            ]
            if not matching:
                raise ApiError(
                    422,
                    "frame_not_available",
                    f"valid_time {valid_time} is not a map frame for run '{run.id}'.",
                    {
                        "valid_time": iso_utc(parsed),
                        "available_valid_times": [
                            iso_utc(init + timedelta(hours=lead)) for lead in frame_leads
                        ],
                        "frame_step_hours": meta["frame_step_hours"],
                    },
                )
            if resolved_lead is not None and matching[0] != resolved_lead:
                raise ApiError(
                    422,
                    "conflicting_parameters",
                    "lead_hours and valid_time refer to different forecast frames.",
                    {"lead_hours": resolved_lead, "valid_time": iso_utc(parsed)},
                )
            resolved_lead = matching[0]
        assert resolved_lead is not None
        frame_index = frame_leads.index(resolved_lead)
        ds = self.load_dataset(run)
        provenance = self._provenance(run, meta, is_latest)
        layer_meta = self.registry.layer_metadata(layer)
        scope = "frame" if layer in LAYER_DATA_VAR else "native"
        payload = self._field_payload(
            run=run,
            meta=meta,
            ds=ds,
            layer_id=layer,
            frame_index=frame_index,
            lead=resolved_lead,
            provenance=provenance,
        )
        payload["model_id"] = run.model_id
        payload["run_id"] = run.id
        payload["scope"] = scope
        payload["available_layers"] = list(self.registry.map_layers)
        payload["layer_meta"] = layer_meta
        return payload

    # ------------------------------------------------------------------
    # Model comparison
    # ------------------------------------------------------------------

    def _parse_compare_models(self, models: str | None) -> list[str]:
        if models is None:
            selected = list(SUPPORTED_MODELS)
        else:
            selected = [m.strip().lower() for m in models.split(",") if m.strip()]
        if len(selected) != 2 or len(set(selected)) != 2:
            raise ApiError(
                422,
                "invalid_compare_models",
                "Model comparison requires exactly two distinct models, e.g. models=gfs,ecmwf.",
                {"models": selected, "supported_models": list(SUPPORTED_MODELS)},
            )
        for model_id in selected:
            if model_id not in SUPPORTED_MODELS:
                raise ApiError(
                    422,
                    "unknown_model",
                    f"Unknown model '{model_id}'.",
                    {"available_models": list(SUPPORTED_MODELS)},
                )
        return selected

    def _compare_context(self, models: str | None) -> dict[str, Any]:
        selected = self._parse_compare_models(models)
        runs: dict[str, ForecastRun] = {}
        is_latest: dict[str, bool] = {}
        with self.db.session() as session:
            for model_id in selected:
                run = self._latest_published(session, model_id)
                if run is None:
                    raise ApiError(
                        422,
                        "models_not_comparable",
                        f"Model '{model_id}' has no published forecast run to compare.",
                        {"reason": "no_published_run", "model_id": model_id},
                    )
                runs[model_id] = run
                is_latest[model_id] = True
        metas = {m: self.load_metadata(runs[m]) for m in selected}
        grids = [metas[m]["grid"] for m in selected]
        grid_keys = [
            (g["nx"], g["ny"], g["lat_min"], g["lat_max"], g["lon_min"], g["lon_max"]) for g in grids
        ]
        if grid_keys[0] != grid_keys[1]:
            raise ApiError(
                422,
                "models_not_comparable",
                "The selected runs do not share an identical model grid and cannot be compared cell-by-cell.",
                {"reason": "grid_mismatch", "grids": {m: metas[m]["grid"] for m in selected}},
            )

        native_sets: dict[str, set[datetime]] = {}
        frame_sets: dict[str, set[datetime]] = {}
        frame_by_valid: dict[str, dict[datetime, int]] = {}
        for model_id in selected:
            init = ensure_utc(runs[model_id].init_time)
            native_sets[model_id] = {
                init + timedelta(hours=int(h)) for h in metas[model_id]["native_step_hours"]
            }
            frame_map = {
                init + timedelta(hours=int(h)): int(h) for h in metas[model_id]["frame_lead_hours"]
            }
            frame_by_valid[model_id] = frame_map
            frame_sets[model_id] = set(frame_map.keys())

        common_native = sorted(set.intersection(*native_sets.values()))
        common_frames = sorted(set.intersection(*frame_sets.values()))
        if not common_frames:
            raise ApiError(
                422,
                "models_not_comparable",
                "The selected runs share no common native map-frame valid times.",
                {
                    "reason": "no_common_valid_times",
                    "runs": {
                        m: {
                            "run_id": runs[m].id,
                            "init_time": iso_utc(runs[m].init_time),
                            "first_valid_time": iso_utc(min(frame_sets[m])),
                            "last_valid_time": iso_utc(max(frame_sets[m])),
                        }
                        for m in selected
                    },
                },
            )
        provenance = {m: self._provenance(runs[m], metas[m], True) for m in selected}
        return {
            "selected": selected,
            "runs": runs,
            "metas": metas,
            "provenance": provenance,
            "common_native_valid_times": common_native,
            "common_frame_valid_times": common_frames,
            "frame_by_valid": frame_by_valid,
        }

    def compare_models(self, models: str | None = None) -> dict[str, Any]:
        ctx = self._compare_context(models)
        selected = ctx["selected"]
        metas = ctx["metas"]
        runs = ctx["runs"]
        common_native = ctx["common_native_valid_times"]
        common_frames = ctx["common_frame_valid_times"]
        return {
            "compatible": True,
            "models": [
                {
                    "model_id": m,
                    "name": self.registry.model(m)["name"],
                    "run_id": runs[m].id,
                    "init_time": iso_utc(runs[m].init_time),
                    "native_interval_hours": metas[m]["native_interval_hours"],
                    "native_cadence_segments": cadence_segments(metas[m]["native_step_hours"]),
                    "native_step_hours": metas[m]["native_step_hours"],
                    "frame_step_hours": metas[m]["frame_step_hours"],
                    "frame_cadence_segments": cadence_segments(metas[m]["frame_lead_hours"]),
                    "frame_lead_hours": metas[m]["frame_lead_hours"],
                    "freshness": ctx["provenance"][m]["freshness"],
                }
                for m in selected
            ],
            "common_valid_times": [iso_utc(dt) for dt in common_native],
            "common_frame_valid_times": [iso_utc(dt) for dt in common_frames],
            "common_valid_time_count": len(common_native),
            "common_frame_valid_time_count": len(common_frames),
            "lead_hours_by_common_frame": {
                iso_utc(dt): {m: ctx["frame_by_valid"][m][dt] for m in selected}
                for dt in common_frames
            },
            "compare_parameters": self.registry.compare_parameters,
            "parameters": {
                pid: {
                    "display_name": self.registry.parameter(pid)["display_name"],
                    "units": self.registry.parameter(pid)["units"],
                    "description": self.registry.parameter(pid)["description"],
                    "provenance_note": self.registry.parameter(pid)["provenance_note"],
                    "display": self.registry.parameter(pid)["display"],
                }
                for pid in self.registry.compare_parameters
            },
            "grid": metas[selected[0]]["grid"],
            "comparison_note": (
                "Both models are compared at identical valid times (UTC) on their common 0.25° "
                "Nigeria grid. Native step cadence differs and can change over the horizon "
                "(GFS hourly then 3-hourly; ECMWF 3-hourly then 6-hourly); cell-by-cell maps "
                "are offered only on common native map frames. 3-hour precipitation is "
                "unavailable at 6-hourly ECMWF frames and is left null."
            ),
            "forecast_disclaimer": FORECAST_DISCLAIMER,
            "provenance": ctx["provenance"],
        }

    def compare_field(
        self, *, parameter: str, valid_time: str, models: str | None = None
    ) -> dict[str, Any]:
        if parameter not in self.registry.compare_parameters:
            raise ApiError(
                422,
                "unsupported_compare_parameter",
                f"Parameter '{parameter}' is not comparable.",
                {"available_parameters": self.registry.compare_parameters},
            )
        try:
            parsed = parse_utc(valid_time)
        except ValueError as exc:
            raise ApiError(
                422,
                "invalid_valid_time",
                "valid_time must be an ISO 8601 timestamp, e.g. 2026-12-27T15:00:00Z.",
                {"valid_time": valid_time},
            ) from exc
        ctx = self._compare_context(models)
        selected = ctx["selected"]
        common_frames = ctx["common_frame_valid_times"]
        if parsed not in common_frames:
            raise ApiError(
                422,
                "valid_time_not_comparable",
                f"valid_time {iso_utc(parsed)} is not a common native map frame for the selected runs.",
                {
                    "valid_time": iso_utc(parsed),
                    "common_frame_valid_times": [iso_utc(dt) for dt in common_frames],
                },
            )
        param_meta = self.registry.parameter(parameter)
        layer_meta = self.registry.layer_metadata(parameter) if parameter in self.registry.map_layers else {
            "id": param_meta["id"],
            "display_name": param_meta["display_name"],
            "short_name": param_meta["short_name"],
            "units": param_meta["units"],
            "kind": param_meta["kind"],
            "level": param_meta["level"],
            "description": param_meta["description"],
            "provenance_note": param_meta["provenance_note"],
            "display": param_meta["display"],
            "rounding": param_meta.get("rounding", 1),
            "scale": param_meta.get("scale"),
        }
        var_name, companion_var = COMPARE_DATA_VAR[parameter]
        digits = int(layer_meta["rounding"])
        model_fields: dict[str, Any] = {}
        reference_coords: tuple[np.ndarray, np.ndarray] | None = None
        for model_id in selected:
            run = ctx["runs"][model_id]
            meta = ctx["metas"][model_id]
            ds = self.load_dataset(run)
            lats = np.asarray(ds["lat"].values, dtype=np.float64)
            lons = np.asarray(ds["lon"].values, dtype=np.float64)
            if reference_coords is None:
                reference_coords = (lats, lons)
            elif lats.shape != reference_coords[0].shape or not (
                np.allclose(lats, reference_coords[0]) and np.allclose(lons, reference_coords[1])
            ):
                raise ApiError(
                    422,
                    "models_not_comparable",
                    "Model latitude/longitude coordinates differ; cell-by-cell comparison refused.",
                    {"reason": "coordinate_mismatch", "model_id": model_id},
                )
            lead = ctx["frame_by_valid"][model_id][parsed]
            frame_leads = [int(x) for x in meta["frame_lead_hours"]]
            frame_index = frame_leads.index(int(lead))
            lat_ascending = bool(lats[0] < lats[-1])
            arr = ds[var_name].isel(frame=frame_index).values
            values, missing = self._serialize_grid(arr, digits=digits, lat_ascending=lat_ascending)
            available = missing < len(values)
            entry: dict[str, Any] = {
                "run_id": run.id,
                "model_id": model_id,
                "name": self.registry.model(model_id)["name"],
                "init_time": iso_utc(run.init_time),
                "lead_hours": int(lead),
                "valid_time": iso_utc(parsed),
                "valid_time_wat": iso_wat(parsed),
                "values": values,
                "available": available,
                "missing_point_count": missing,
                "total_point_count": len(values),
                "missing_reason": (
                    None
                    if available
                    else self._layer_missing_reason(parameter, int(lead), meta)
                ),
                "provenance": ctx["provenance"][model_id],
            }
            if companion_var:
                comp_param = self.registry.parameter("wind_direction_10m")
                comp_arr = ds[companion_var].isel(frame=frame_index).values
                comp_values, comp_missing = self._serialize_grid(
                    comp_arr, digits=int(comp_param["rounding"]), lat_ascending=lat_ascending
                )
                entry["companion"] = {
                    "parameter": "wind_direction_10m",
                    "units": comp_param["units"],
                    "meaning": "direction_from",
                    "values": comp_values,
                    "missing_point_count": comp_missing,
                }
            model_fields[model_id] = entry

        grid = ctx["metas"][selected[0]]["grid"]
        return {
            "parameter": layer_meta,
            "valid_time": iso_utc(parsed),
            "valid_time_wat": iso_wat(parsed),
            "grid": grid,
            "ny": grid["ny"],
            "nx": grid["nx"],
            "row_order": "north_to_south",
            "col_order": "west_to_east",
            "models": model_fields,
            "comparison_note": (
                "Grid values from each model at the same valid time. Missing values are null and "
                "never zero-filled. Differences between models are not model errors; no verification "
                "against observations is performed in this milestone."
            ),
            "forecast_disclaimer": FORECAST_DISCLAIMER,
        }

    # ------------------------------------------------------------------
    # Alerts and transparency
    # ------------------------------------------------------------------

    def alerts(self) -> dict[str, Any]:
        from nwi_core.db import Alert

        with self.db.session() as session:
            rows = (
                session.query(Alert)
                .filter(Alert.status == "ACTIVE")
                .order_by(Alert.issued_at.desc())
                .all()
            )
            items = [
                {
                    "id": a.id,
                    "source": a.source,
                    "kind": a.kind,
                    "title": a.title,
                    "body": a.body,
                    "geography": a.geography,
                    "issued_at": iso_utc(a.issued_at),
                    "expires_at": iso_utc(a.expires_at),
                    "status": a.status,
                }
                for a in rows
            ]
        return {
            "alerts": items,
            "count": len(items),
            "official_feeds_integrated": False,
            "status_note": ALERTS_STATUS_NOTE,
            "disclaimer": (
                "NWI does not issue official weather warnings. For official warnings and "
                "advisories in Nigeria, consult the Nigerian Meteorological Agency (NiMet)."
            ),
        }

    def data_sources(self) -> dict[str, Any]:
        with self.db.session() as session:
            rows = session.query(DataSource).order_by(DataSource.id).all()
            sources = [
                {
                    "id": s.id,
                    "provider": s.provider,
                    "product": s.product,
                    "licence": s.licence,
                    "attribution": s.attribution,
                    "access_url": s.access_url,
                    "notes": s.notes,
                }
                for s in rows
            ]
        return {
            "sources": sources,
            "geography": GEOMETRY_SOURCE,
            "parameter_config": {
                "version": self.registry.version,
                "path": "datasets/parameter-config/parameters.json",
            },
            "processing_version": self.settings.processing_version,
            "freshness_policy": {
                "current_max_age_hours_from_init": self.settings.fresh_after_hours,
                "delayed_max_age_hours_from_init": self.settings.delayed_after_hours,
                "note": (
                    "Freshness is measured from the model cycle initialisation time; older runs "
                    "remain visible but are labelled delayed or stale."
                ),
            },
            "time_conventions": {
                "storage": "UTC",
                "display_default": "West Africa Time (WAT, UTC+1, no daylight saving)",
                "precipitation": (
                    "Accumulations, not rates or probabilities. Point series use each model's native "
                    "step interval (GFS 1 h, ECMWF 3 h); map frames use 3-hour totals."
                ),
            },
            "disclaimers": {
                "forecast": FORECAST_DISCLAIMER,
                "independence": INDEPENDENCE_DISCLAIMER,
                "alerts": ALERTS_STATUS_NOTE,
            },
        }

    def lga_unavailable(self) -> None:
        raise ApiError(
            501,
            "lga_dataset_unavailable",
            (
                "Local Government Area (LGA) boundaries are not available in this release. "
                "No validated, licensed LGA boundary dataset has been integrated and NWI does not "
                "fabricate administrative boundaries."
            ),
            {
                "available": False,
                "reason": "no_validated_licensed_lga_dataset",
                "alternatives": ["/api/v1/locations/states", "/api/v1/geo/states"],
            },
        )
