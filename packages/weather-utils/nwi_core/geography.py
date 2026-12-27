"""Loading the validated geography datasets from ``datasets/geography``."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import Settings, get_settings


class GeographyError(RuntimeError):
    pass


def _read_json(path: Path) -> Any:
    if not path.exists():
        raise GeographyError(f"Geography dataset not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=8)
def _load_cached(path_str: str) -> Any:
    return _read_json(Path(path_str))


def load_states_geojson(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    path = settings.geography_path / "nigeria_states.geojson"
    data = _load_cached(str(path))
    # Return a copy so callers cannot mutate cached objects.
    return json.loads(json.dumps(data))


def load_countries_geojson(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    path = settings.geography_path / "west_africa_countries.geojson"
    return json.loads(json.dumps(_load_cached(str(path))))


def load_places(settings: Settings | None = None) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    path = settings.geography_path / "nigeria_places.json"
    return json.loads(json.dumps(_load_cached(str(path))))


def load_state_records(settings: Settings | None = None) -> list[dict[str, Any]]:
    fc = load_states_geojson(settings)
    return [f["properties"] for f in fc["features"]]
