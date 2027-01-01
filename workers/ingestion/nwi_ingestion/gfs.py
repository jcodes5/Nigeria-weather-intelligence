"""NOAA/NCEP GFS 0.25 degree adapter using the NOMADS GRIB filter service.

Only a geographic subset around Nigeria and the variables NWI needs are
requested, keeping each forecast step to roughly 20-30 kB and avoiding large
global file downloads. GFS 0.25 pgrb2 steps are hourly through 120 h, then
3-hourly through 384 h. The default 7-day (168 h) horizon therefore uses
hourly steps 0-120 h followed by 3-hourly steps 123-168 h.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from nwi_core.config import Settings
from nwi_core.storage import ObjectStorage
from nwi_core.timeutil import ensure_utc, format_cycle_id

from .base import DownloadedStep, ForecastProviderError
from .http import HttpClient

GFS_VARIABLES = ["TMP", "RH", "UGRD", "VGRD", "APCP"]
GFS_LEVELS = ["lev_2_m_above_ground", "lev_10_m_above_ground", "lev_surface"]
GFS_HOURLY_LIMIT_HOURS = 120
GFS_EXTENDED_STEP_HOURS = 3
GFS_MAX_LEAD_HOURS = 384


def gfs_planned_steps(lead_hours: int) -> list[int]:
    """Return native GFS 0.25 pgrb2 steps for the requested horizon."""
    lead = int(lead_hours)
    if lead < 0:
        raise ValueError("lead_hours must be non-negative")
    if lead > GFS_MAX_LEAD_HOURS:
        raise ValueError(
            f"GFS 0.25 pgrb2 steps are available only through {GFS_MAX_LEAD_HOURS} h"
        )
    if lead <= GFS_HOURLY_LIMIT_HOURS:
        return list(range(0, lead + 1, 1))
    if lead % GFS_EXTENDED_STEP_HOURS != 0:
        raise ValueError(
            "GFS horizons above 120 h must end on a 3-hourly step (multiple of 3 h); "
            f"got {lead} h"
        )
    return list(range(0, GFS_HOURLY_LIMIT_HOURS + 1, 1)) + list(
        range(GFS_HOURLY_LIMIT_HOURS + GFS_EXTENDED_STEP_HOURS, lead + 1, GFS_EXTENDED_STEP_HOURS)
    )


class GfsProvider:
    model_id = "gfs"

    def __init__(self, settings: Settings, http: HttpClient):
        self.settings = settings
        self.http = http

    def planned_steps(self, lead_hours: int) -> list[int]:
        return gfs_planned_steps(lead_hours)

    def _cycle_dir(self, init_time: datetime) -> str:
        return f"{self.settings.gfs_base_url.rstrip('/')}/gfs.{init_time:%Y%m%d}/{init_time:%H}"

    def _cycle_available(self, init_time: datetime, lead_hours: int) -> bool:
        url = self._cycle_dir(init_time) + "/atmos/"
        response = self.http.get(url, allow_404=True)
        if response is None:
            return False
        # Required forecast files must exist in the directory listing.
        files = set(re.findall(r"gfs\.t\d{2}z\.pgrb2\.0p25\.f\d{3}", response.text))
        cc = init_time.strftime("%H")
        last_step = lead_hours
        sample_steps = {0, 1, 3, last_step}
        if lead_hours > GFS_HOURLY_LIMIT_HOURS:
            sample_steps.update({GFS_HOURLY_LIMIT_HOURS, GFS_HOURLY_LIMIT_HOURS + 3})
        required = {f"gfs.t{cc}z.pgrb2.0p25.f{step:03d}" for step in sample_steps}
        return required.issubset(files)

    def discover_latest_cycle(self, lead_hours: int, *, now: datetime | None = None) -> datetime:
        now = ensure_utc(now or datetime.now(timezone.utc))
        # Start from the most recent 6-hourly cycle that could plausibly be complete.
        anchor = now.replace(minute=0, second=0, microsecond=0)
        anchor = anchor.replace(hour=(anchor.hour // 6) * 6)
        for back in range(0, 13):  # check up to ~72 h of cycles
            candidate = anchor - timedelta(hours=6 * back)
            if self._cycle_available(candidate, lead_hours):
                return candidate
        raise ForecastProviderError(
            f"No complete GFS cycle found with native steps through f{lead_hours:03d} in the last 72 hours"
        )

    def _filter_params(self, init_time: datetime, step_hours: int) -> dict[str, str]:
        bbox = self.settings
        params: dict[str, str] = {
            "dir": f"/gfs.{init_time:%Y%m%d}/{init_time:%H}/atmos",
            "file": f"gfs.t{init_time:%H}z.pgrb2.0p25.f{step_hours:03d}",
            "subregion": "",
            "toplat": f"{bbox.bbox_north:g}",
            "leftlon": f"{bbox.bbox_west:g}",
            "rightlon": f"{bbox.bbox_east:g}",
            "bottomlat": f"{bbox.bbox_south:g}",
        }
        for var in GFS_VARIABLES:
            params[f"var_{var}"] = "on"
        for level in GFS_LEVELS:
            params[level] = "on"
        return params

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
            url = self.settings.gfs_filter_url
            response = self.http.get(url, params=self._filter_params(init_time, step))
            assert response is not None
            content = response.content
            if len(content) < 100 or not content.startswith(b"GRIB"):
                raise ForecastProviderError(
                    f"GFS filter returned non-GRIB content for step {step} "
                    f"({len(content)} bytes, content-type={response.headers.get('content-type')})"
                )
            filename = f"gfs.t{init_time:%H}z.pgrb2.0p25.f{step:03d}.grib2"
            key = f"raw/gfs/{run_id}/{filename}"
            storage.write_bytes(key, content)
            artifacts.append(
                DownloadedStep(
                    step_hours=step,
                    storage_key=key,
                    local_path=None,
                    source_urls=[response.url or url],
                    size_bytes=len(content),
                )
            )
            if step == 0 or step == steps[-1] or step % 12 == 0:
                log(f"[gfs {run_id}] downloaded {filename} ({len(content):,} bytes)")
        return artifacts
