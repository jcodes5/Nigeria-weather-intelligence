"""Loading and querying parameter / model / map-layer configuration."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import Settings, get_settings


class ParameterConfigError(RuntimeError):
    pass


class ParameterRegistry:
    """Read-only wrapper around datasets/parameter-config/parameters.json."""

    def __init__(self, config: dict[str, Any]):
        self._config = config
        self.version: str = config.get("version", "0.0.0")
        self.models: dict[str, dict[str, Any]] = config["models"]
        self.parameters: dict[str, dict[str, Any]] = config["parameters"]
        self.map_layers: list[str] = list(config.get("map_layers", []))
        self.compare_parameters: list[str] = list(config.get("compare_parameters", []))
        self.map_frame_step_hours: int = int(config.get("map_frame_step_hours", 3))

    @classmethod
    def from_file(cls, path: Path) -> "ParameterRegistry":
        if not path.exists():
            raise ParameterConfigError(f"Parameter configuration not found: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise ParameterConfigError(f"Invalid parameter configuration: {exc}") from exc
        return cls(data)

    def parameter(self, parameter_id: str) -> dict[str, Any]:
        try:
            return self.parameters[parameter_id]
        except KeyError as exc:
            raise KeyError(f"Unknown parameter: {parameter_id}") from exc

    def model(self, model_id: str) -> dict[str, Any]:
        try:
            return self.models[model_id]
        except KeyError as exc:
            raise KeyError(f"Unknown model: {model_id}") from exc

    def layer_metadata(self, layer_id: str) -> dict[str, Any]:
        """Metadata returned to clients for map rendering and legends."""
        if layer_id not in self.map_layers:
            raise KeyError(f"Unknown map layer: {layer_id}")
        p = self.parameter(layer_id)
        meta: dict[str, Any] = {
            "id": p["id"],
            "display_name": p["display_name"],
            "short_name": p["short_name"],
            "units": p["units"],
            "kind": p["kind"],
            "level": p["level"],
            "description": p["description"],
            "provenance_note": p["provenance_note"],
            "display": p["display"],
            "rounding": p.get("rounding", 1),
            "scale": p["scale"],
            "accumulation_hours": p.get("accumulation_hours"),
            "missing_legend": "No data (transparent on map, grey in legend)",
        }
        if "companion" in p:
            companion = self.parameter(p["companion"])
            meta["companion"] = {
                "id": companion["id"],
                "display_name": companion["display_name"],
                "units": companion["units"],
                "description": companion["description"],
            }
            meta["companion_label"] = p.get("companion_label")
        return meta

    def all_layer_metadata(self) -> list[dict[str, Any]]:
        return [self.layer_metadata(layer_id) for layer_id in self.map_layers]


@lru_cache(maxsize=4)
def _registry_cached(path_str: str) -> ParameterRegistry:
    return ParameterRegistry.from_file(Path(path_str))


def get_registry(settings: Settings | None = None) -> ParameterRegistry:
    settings = settings or get_settings()
    return _registry_cached(str(settings.parameter_config_path))
