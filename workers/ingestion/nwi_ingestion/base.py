"""Shared provider types and the provider protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class DownloadedStep:
    step_hours: int
    storage_key: str
    local_path: Path | None
    source_urls: list[str]
    size_bytes: int
    message_metadata: list[dict] = field(default_factory=list)


class ForecastProviderError(RuntimeError):
    pass
