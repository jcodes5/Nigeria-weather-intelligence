"""Structured logging helpers shared by the API, workers and scheduler.

Services can emit JSON-lines logs with ``NWI_LOG_JSON=true`` (default) or a
compact human-readable format for local development (``NWI_LOG_JSON=false``).
No secrets or full URLs with tokens are logged by these helpers.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

_EXTRA_FIELDS = (
    "event",
    "request_id",
    "method",
    "path",
    "status_code",
    "duration_ms",
    "run_id",
    "model_id",
    "job_id",
    "attempt",
    "attempts",
    "deleted_objects",
    "status",
)


class JsonFormatter(logging.Formatter):
    """Render log records as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in _EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(
    level: str = "INFO", *, json_format: bool = True, force: bool = False
) -> None:
    """Configure the root logger once (idempotent unless ``force=True``)."""
    root = logging.getLogger()
    if not force and any(getattr(h, "_nwi_handler", False) for h in root.handlers):
        root.setLevel(level.upper())
        return
    if force:
        for handler in list(root.handlers):
            root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler._nwi_handler = True  # type: ignore[attr-defined]
    if json_format:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", "%H:%M:%S")
        )
    root.addHandler(handler)
    root.setLevel(level.upper())
