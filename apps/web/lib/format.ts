// Formatting helpers. All local time display uses West Africa Time (UTC+1,
// no daylight saving) rather than the visitor's device timezone.

import type { LayerMeta } from "./types";

const WAT_OFFSET_MS = 60 * 60 * 1000;

export function parseUtc(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Shift a UTC instant into WAT (UTC+1) and read UTC getters to avoid device timezone. */
export function watParts(iso: string | null | undefined): {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  weekday: string;
} | null {
  const d = parseUtc(iso);
  if (!d) return null;
  const shifted = new Date(d.getTime() + WAT_OFFSET_MS);
  const weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth(),
    day: shifted.getUTCDate(),
    hour: shifted.getUTCHours(),
    minute: shifted.getUTCMinutes(),
    weekday: weekdays[shifted.getUTCDay()],
  };
}

export function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** e.g. "27 Dec, 13:00 WAT" */
export function formatWat(iso: string | null | undefined, opts?: { withYear?: boolean; seconds?: boolean }): string {
  const p = watParts(iso);
  if (!p) return "—";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const year = opts?.withYear ? ` ${p.year}` : "";
  const sec = opts?.seconds ? ":00" : "";
  return `${p.day} ${months[p.month]}${year}, ${pad2(p.hour)}:${pad2(p.minute)}${sec} WAT`;
}

/** e.g. "13:00 WAT" */
export function formatWatTime(iso: string | null | undefined): string {
  const p = watParts(iso);
  if (!p) return "—";
  return `${pad2(p.hour)}:${pad2(p.minute)} WAT`;
}

/** e.g. "Sun 27 Dec" */
export function formatWatDay(iso: string | null | undefined): string {
  const p = watParts(iso);
  if (!p) return "—";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${p.weekday} ${p.day} ${months[p.month]}`;
}

/** e.g. "2026-12-27" in WAT */
export function watIsoDate(iso: string | null | undefined): string {
  const p = watParts(iso);
  if (!p) return "";
  return `${p.year}-${pad2(p.month + 1)}-${pad2(p.day)}`;
}

/** e.g. "27 Dec 2026, 12:00 UTC" */
export function formatUtc(iso: string | null | undefined, opts?: { withYear?: boolean }): string {
  const d = parseUtc(iso);
  if (!d) return "—";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const day = d.getUTCDate();
  const month = months[d.getUTCMonth()];
  const year = opts?.withYear === false ? "" : ` ${d.getUTCFullYear()}`;
  return `${day} ${month}${year}, ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())} UTC`;
}

export function formatDateTime(iso: string | null | undefined): string {
  const d = parseUtc(iso);
  if (!d) return "—";
  return `${formatWat(iso, { withYear: true })} (${formatUtc(iso)})`;
}

export function formatNumber(value: number | null | undefined, decimals = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value.toFixed(decimals);
}

export function windKmh(ms: number | null | undefined): number | null {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return null;
  return ms * 3.6;
}

const COMPASS_16 = [
  "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
];

export function compassPoint(degrees: number | null | undefined): string | null {
  if (degrees === null || degrees === undefined || !Number.isFinite(degrees)) return null;
  const idx = Math.round(((degrees % 360) + 360) % 360 / 22.5) % 16;
  return COMPASS_16[idx];
}

/** "SW (225°) — blowing from SW" for meteorological direction FROM. */
export function describeWindDirection(degrees: number | null | undefined): string {
  if (degrees === null || degrees === undefined || !Number.isFinite(degrees)) return "No data";
  const dir = Math.round(((degrees % 360) + 360) % 360) % 360;
  const point = compassPoint(dir);
  return `${point} (${dir}° from)`;
}

/** Convert a canonical (API) value into the layer's display unit. */
export function toDisplayValue(layer: Pick<LayerMeta, "display">, value: number | null | undefined): number | null {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  const factor = layer.display?.factor ?? 1;
  const decimals = layer.display?.decimals ?? 1;
  const converted = value * factor;
  const rounded = Number(converted.toFixed(decimals));
  return Object.is(rounded, -0) ? 0 : rounded;
}

/** Format a canonical value in the layer's display unit, e.g. wind m/s -> km/h. */
export function formatLayerValue(
  layer: Pick<LayerMeta, "display" | "units">,
  value: number | null | undefined,
): string {
  const displayed = toDisplayValue(layer, value);
  if (displayed === null) return "No data";
  const decimals = layer.display?.decimals ?? 1;
  const unit = layer.display?.unit ?? layer.units;
  return `${displayed.toFixed(decimals)} ${unit}`;
}

export function formatUnitValue(value: number | null | undefined, decimals: number, unit: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "No data";
  return `${value.toFixed(decimals)} ${unit}`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function latLonLabel(lat: number, lon: number): string {
  const ns = lat >= 0 ? "N" : "S";
  const ew = lon >= 0 ? "E" : "W";
  return `${Math.abs(lat).toFixed(3)}°${ns}, ${Math.abs(lon).toFixed(3)}°${ew}`;
}
