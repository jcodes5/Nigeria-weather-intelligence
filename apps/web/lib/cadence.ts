// Human-readable formatting for native model cadence and forecast horizons.
// Providers change cadence over the horizon (GFS hourly then 3-hourly;
// ECMWF 3-hourly then 6-hourly), so UI labels must come from the API's
// cadence segments instead of assuming one fixed step length.

import type { CadenceSegment } from "./types";

function intervalWord(intervalHours: number): string {
  if (intervalHours === 1) return "hourly";
  return `${intervalHours}-hourly`;
}

function stepLabel(intervalHours: number): string {
  if (intervalHours === 1) return "1-hour";
  return `${intervalHours}-hour`;
}

/** Compact cadence label, e.g. "3-hour native steps" or "hourly then 3-hourly". */
export function cadenceSegmentsLabel(
  segments: CadenceSegment[] | null | undefined,
  fallbackHours: number | null | undefined,
): string {
  const valid = (segments ?? []).filter(
    (s) => s.interval_hours > 0 && s.end_lead_hours > s.start_lead_hours,
  );
  if (valid.length === 0) {
    if (!fallbackHours) return "—";
    return `${stepLabel(fallbackHours)} native steps`;
  }
  if (valid.length === 1) {
    return `${stepLabel(valid[0].interval_hours)} native steps`;
  }
  const head = valid
    .slice(0, -1)
    .map((s) => `${stepLabel(s.interval_hours)} to ${s.end_lead_hours} h`)
    .join(", then ");
  const last = valid[valid.length - 1];
  return `${head}, then ${stepLabel(last.interval_hours)} native steps`;
}

/** Short marker for tags/pills, e.g. "3-hourly" or "hourly then 3-hourly". */
export function cadenceShortLabel(
  segments: CadenceSegment[] | null | undefined,
  fallbackHours: number | null | undefined,
): string {
  const valid = (segments ?? []).filter(
    (s) => s.interval_hours > 0 && s.end_lead_hours > s.start_lead_hours,
  );
  if (valid.length === 0) {
    if (!fallbackHours) return "—";
    return intervalWord(fallbackHours);
  }
  if (valid.length === 1) return intervalWord(valid[0].interval_hours);
  return valid.map((s) => intervalWord(s.interval_hours)).join(" then ");
}

/** Descriptive phrase for timeline notes, e.g. "every 3 hours through 144 h, then every 6 hours through 168 h". */
export function cadenceDescription(
  segments: CadenceSegment[] | null | undefined,
  fallbackHours: number | null | undefined,
): string {
  const valid = (segments ?? []).filter(
    (s) => s.interval_hours > 0 && s.end_lead_hours > s.start_lead_hours,
  );
  if (valid.length === 0) {
    if (!fallbackHours) return "at the model's native steps";
    return fallbackHours === 1 ? "every hour" : `every ${fallbackHours} hours`;
  }
  const phrase = (interval: number) =>
    interval === 1 ? "every hour" : `every ${interval} hours`;
  if (valid.length === 1) {
    return `${phrase(valid[0].interval_hours)} through ${valid[0].end_lead_hours} h`;
  }
  return valid
    .map((s, index) => {
      const prefix = index === 0 ? "" : "then ";
      return `${prefix}${phrase(s.interval_hours)} through ${s.end_lead_hours} h`;
    })
    .join(", ");
}

/** "48 hours" / "7 days" for titles and labels. */
export function horizonLabel(leadHours: number | null | undefined): string {
  if (leadHours === null || leadHours === undefined || !Number.isFinite(leadHours)) {
    return "—";
  }
  if (leadHours > 0 && leadHours % 24 === 0 && leadHours >= 72) {
    const days = leadHours / 24;
    return `${days} ${days === 1 ? "day" : "days"}`;
  }
  return `${leadHours} hours`;
}

/** "48-hour" / "7-day" for badges such as "7-day horizon". */
export function horizonAdjective(leadHours: number | null | undefined): string {
  if (leadHours === null || leadHours === undefined || !Number.isFinite(leadHours)) {
    return "forecast";
  }
  if (leadHours > 0 && leadHours % 24 === 0 && leadHours >= 72) {
    const days = leadHours / 24;
    return `${days}-day`;
  }
  return `${leadHours}-hour`;
}
