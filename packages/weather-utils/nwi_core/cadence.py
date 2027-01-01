"""Helpers for native forecast step schedules.

Some providers change cadence over the forecast horizon:

* GFS is hourly through 120 h, then 3-hourly (e.g. 0..120, 123..168).
* ECMWF IFS Open Data is 3-hourly through 144 h, then 6-hourly
  (e.g. 0..144, 150..168).

These helpers derive explicit cadence segments from the actual native step
list so metadata, precipitation intervals, daily aggregation and API
responses never pretend the whole horizon has one cadence.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from .timeutil import ensure_utc


def cadence_segments(leads: Iterable[int]) -> list[dict[str, int]]:
    """Group consecutive native leads into contiguous cadence segments.

    Example for GFS to 168 h:
    ``[{"start_lead_hours": 0, "end_lead_hours": 120, "interval_hours": 1},
       {"start_lead_hours": 120, "end_lead_hours": 168, "interval_hours": 3}]``
    """
    ordered = sorted({int(lead) for lead in leads})
    segments: list[dict[str, int]] = []
    for previous, current in zip(ordered, ordered[1:]):
        interval = current - previous
        if (
            segments
            and segments[-1]["interval_hours"] == interval
            and segments[-1]["end_lead_hours"] == previous
        ):
            segments[-1]["end_lead_hours"] = current
        else:
            segments.append(
                {
                    "start_lead_hours": previous,
                    "end_lead_hours": current,
                    "interval_hours": interval,
                }
            )
    return segments


def step_intervals_hours(leads: Iterable[int], *, base_cadence_hours: int) -> list[int]:
    """Return the interval ending at each lead (parallel to ``leads``).

    The first lead has no preceding native step; it is assigned the base
    cadence for client compatibility (its precipitation value is structurally
    null). Every later interval is the exact difference from the previous
    native step.
    """
    ordered = sorted({int(lead) for lead in leads})
    if not ordered:
        return []
    intervals = [int(base_cadence_hours)]
    for previous, current in zip(ordered, ordered[1:]):
        intervals.append(current - previous)
    return intervals


def cadence_for_lead(segments: list[dict[str, int]], lead_hours: float) -> int | None:
    """Cadence applicable at a lead, extrapolating beyond known boundaries."""
    if not segments:
        return None
    for segment in segments:
        if lead_hours <= segment["end_lead_hours"]:
            return int(segment["interval_hours"])
    return int(segments[-1]["interval_hours"])


def expected_steps_for_window(
    leads: Iterable[int],
    init_time: datetime,
    start_utc: datetime,
    end_utc: datetime,
) -> int:
    """Count native steps a complete window would contain at the model schedule.

    The schedule is inferred from ``leads`` and extrapolated with its first
    cadence before the first step and its last cadence beyond the horizon.
    This lets daily aggregation distinguish a partial first/last day from a
    complete interior day without assuming one fixed cadence for the whole run.
    """
    segments = cadence_segments(leads)
    if not segments:
        return 0
    init = ensure_utc(init_time)
    start = ensure_utc(start_utc)
    end = ensure_utc(end_utc)
    start_offset = (start - init).total_seconds() / 3600.0
    end_offset = (end - init).total_seconds() / 3600.0
    first = int(start_offset) - 1
    last = int(end_offset) + 1
    count = 0
    for lead in range(first, last + 1):
        valid = init + timedelta(hours=lead)
        if not (start <= valid < end):
            continue
        cadence = cadence_for_lead(segments, lead)
        if cadence and lead % cadence == 0:
            count += 1
    return count
