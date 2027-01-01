"""ECMWF IFS Open Data adapter using .index files and HTTP range requests.

ECMWF Open Data publishes one global GRIB2 file and a JSON-lines ``.index``
file per forecast step. Each index line gives the byte offset and length of a
single GRIB message. NWI fetches only the five surface messages it needs per
step (2t, 2d, 10u, 10v, tp), avoiding multi-hundred-megabyte global files.

Licence: Creative Commons CC BY 4.0, with required ECMWF attribution recorded
in the run metadata and displayed in the UI.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from nwi_core.config import Settings
from nwi_core.storage import ObjectStorage
from nwi_core.timeutil import ensure_utc, format_cycle_id

from .base import DownloadedStep, ForecastProviderError
from .http import HttpClient

ECMWF_PARAMS = ["2t", "2d", "10u", "10v", "tp"]
ECMWF_STEP_HOURS = 3
ECMWF_THREE_HOURLY_LIMIT_HOURS = 144
ECMWF_EXTENDED_STEP_HOURS = 6
ECMWF_MAX_LEAD_HOURS = 360
ECMWF_REQUIRED_PARAMS_BY_STEP = {
    "instant": {"2t", "2d", "10u", "10v"},
}


def ecmwf_planned_steps(lead_hours: int) -> list[int]:
    """Return native ECMWF IFS Open Data 0.25 steps for the requested horizon.

    Open Data files are 3-hourly through 144 h, then 6-hourly (150, 156, ...).
    The 06/18 UTC cycles end at 144 h; 00/12 UTC cycles extend further, so a
    168 h horizon is only discoverable on 00/12 UTC cycles.
    """
    lead = int(lead_hours)
    if lead < 0:
        raise ValueError("lead_hours must be non-negative")
    if lead > ECMWF_MAX_LEAD_HOURS:
        raise ValueError(
            f"ECMWF IFS Open Data steps are supported only through {ECMWF_MAX_LEAD_HOURS} h"
        )
    if lead <= ECMWF_THREE_HOURLY_LIMIT_HOURS:
        if lead % ECMWF_STEP_HOURS != 0:
            raise ValueError(
                "ECMWF horizons through 144 h must end on a 3-hourly step (multiple of 3 h); "
                f"got {lead} h"
            )
        return list(range(0, lead + 1, ECMWF_STEP_HOURS))
    if lead % ECMWF_EXTENDED_STEP_HOURS != 0:
        raise ValueError(
            "ECMWF horizons above 144 h must end on a 6-hourly step (multiple of 6 h); "
            f"got {lead} h"
        )
    return list(range(0, ECMWF_THREE_HOURLY_LIMIT_HOURS + 1, ECMWF_STEP_HOURS)) + list(
        range(
            ECMWF_THREE_HOURLY_LIMIT_HOURS + ECMWF_EXTENDED_STEP_HOURS,
            lead + 1,
            ECMWF_EXTENDED_STEP_HOURS,
        )
    )


class EcmwfProvider:
    model_id = "ecmwf"

    def __init__(self, settings: Settings, http: HttpClient):
        self.settings = settings
        self.http = http

    def planned_steps(self, lead_hours: int) -> list[int]:
        return ecmwf_planned_steps(lead_hours)

    def _oper_dir(self, init_time: datetime) -> str:
        return (
            f"{self.settings.ecmwf_base_url.rstrip('/')}/{init_time:%Y%m%d}/"
            f"{init_time:%H}z/ifs/0p25/oper"
        )

    def _file_stamp(self, init_time: datetime) -> str:
        return f"{init_time:%Y%m%d%H}0000"

    def _step_urls(self, init_time: datetime, step_hours: int) -> tuple[str, str]:
        base = self._oper_dir(init_time)
        stem = f"{self._file_stamp(init_time)}-{step_hours}h-oper-fc"
        return f"{base}/{stem}.grib2", f"{base}/{stem}.index"

    def _index_available(self, init_time: datetime, step_hours: int) -> bool:
        _, index_url = self._step_urls(init_time, step_hours)
        response = self.http.get(index_url, allow_404=True)
        return response is not None and len(response.text) > 0

    def discover_latest_cycle(self, lead_hours: int, *, now: datetime | None = None) -> datetime:
        now = ensure_utc(now or datetime.now(timezone.utc))
        anchor = now.replace(minute=0, second=0, microsecond=0)
        anchor = anchor.replace(hour=(anchor.hour // 6) * 6)
        for back in range(0, 13):
            candidate = anchor - timedelta(hours=6 * back)
            if not self._index_available(candidate, 0):
                continue
            if not self._index_available(candidate, lead_hours):
                continue
            # Confirm every intermediate step index exists as well.
            if all(self._index_available(candidate, s) for s in self.planned_steps(lead_hours)):
                return candidate
        raise ForecastProviderError(
            f"No complete ECMWF IFS Open Data cycle found with native steps through {lead_hours} h "
            "(06/18 UTC cycles end at 144 h; 00/12 UTC cycles extend beyond it)"
        )

    def _fetch_index(self, index_url: str) -> list[dict]:
        response = self.http.get(index_url)
        assert response is not None
        entries: list[dict] = []
        for line in response.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ForecastProviderError(f"Malformed ECMWF index line in {index_url}: {exc}") from exc
        return entries

    def _select_messages(self, entries: list[dict], step_hours: int, index_url: str) -> list[dict]:
        wanted = {"2t", "2d", "10u", "10v", "tp"}
        selected: dict[str, dict] = {}
        for entry in entries:
            param = entry.get("param")
            if param not in wanted:
                continue
            if entry.get("levtype") != "sfc":
                continue
            if entry.get("type") not in (None, "fc"):
                continue
            if entry.get("step") is not None and str(entry.get("step")) != str(step_hours):
                continue
            if param in selected:
                # Duplicate messages for the same parameter are unexpected;
                # keep the first deterministically and let validation warn.
                continue
            if "_offset" not in entry or "_length" not in entry:
                raise ForecastProviderError(f"ECMWF index entry missing byte range for {param}: {index_url}")
            selected[param] = entry

        required = {"2t", "2d", "10u", "10v"}
        if step_hours >= ECMWF_STEP_HOURS:
            required.add("tp")
        missing = required - set(selected)
        if missing:
            raise ForecastProviderError(
                f"ECMWF step {step_hours} h index is missing required parameters: {sorted(missing)}"
            )
        # Deterministic order: requested order first, then any extra.
        ordered = [selected[p] for p in ECMWF_PARAMS if p in selected]
        return ordered

    def fetch_cycle(
        self,
        init_time: datetime,
        lead_hours: int,
        storage: ObjectStorage,
        *,
        log=print,
    ) -> list[DownloadedStep]:
        init_time = ensure_utc(init_time)
        run_id = format_cycle_id(self.model_id, init_time)
        artifacts: list[DownloadedStep] = []
        steps = self.planned_steps(lead_hours)
        for step in steps:
            grib_url, index_url = self._step_urls(init_time, step)
            entries = self._fetch_index(index_url)
            messages = self._select_messages(entries, step, index_url)
            chunks: list[bytes] = []
            source_urls: list[str] = []
            for entry in messages:
                offset = int(entry["_offset"])
                length = int(entry["_length"])
                if offset < 0 or length <= 0:
                    raise ForecastProviderError(f"Invalid byte range in ECMWF index for step {step}")
                range_header = {"Range": f"bytes={offset}-{offset + length - 1}"}
                response = self.http.get(grib_url, headers=range_header)
                assert response is not None
                if response.status_code not in (200, 206):  # defensive; HttpClient accepts 2xx
                    raise ForecastProviderError(
                        f"ECMWF range request failed for step {step} {entry.get('param')}: HTTP {response.status_code}"
                    )
                if len(response.content) != length:
                    raise ForecastProviderError(
                        f"ECMWF range length mismatch for step {step} {entry.get('param')}: "
                        f"expected {length}, got {len(response.content)}"
                    )
                chunks.append(response.content)
                source_urls.append(grib_url)
            content = b"".join(chunks)
            if not content.startswith(b"GRIB"):
                raise ForecastProviderError(f"ECMWF selected messages for step {step} do not start with GRIB")
            filename = f"ecmwf-{init_time:%Y%m%dT%HZ}-{step:03d}h-selected.grib2"
            key = f"raw/ecmwf/{run_id}/{filename}"
            storage.write_bytes(key, content)
            artifacts.append(
                DownloadedStep(
                    step_hours=step,
                    storage_key=key,
                    local_path=None,
                    source_urls=sorted(set(source_urls)),
                    size_bytes=len(content),
                )
            )
            if step == 0 or step == steps[-1] or step % 12 == 0:
                log(
                    f"[ecmwf {run_id}] fetched step {step:03d} h "
                    f"({len(messages)} messages, {len(content):,} bytes)"
                )
        return artifacts
