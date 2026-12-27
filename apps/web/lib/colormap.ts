// Color mapping and rasterization for map layers.
// Pure functions are unit-tested; the canvas helpers are browser-only.

import type {
  FieldCompanion,
  GridMeta,
  LayerMeta,
  LayerScale,
  LinearScale,
  MapFieldResponse,
  ThresholdScale,
} from "./types";

export type RGBA = [number, number, number, number];

export function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  const full =
    clean.length === 3
      ? clean.split("").map((c) => c + c).join("")
      : clean.padEnd(6, "0").slice(0, 6);
  const num = Number.parseInt(full, 16);
  if (Number.isNaN(num)) return [128, 128, 128];
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

export function interpolateLinear(scale: LinearScale, value: number): RGBA {
  const [min, max] = scale.domain;
  const stops = [...scale.stops].sort((a, b) => a[0] - b[0]);
  if (stops.length === 0) return [128, 128, 128, 220];
  const clamped = Math.min(max, Math.max(min, value));
  if (clamped <= stops[0][0]) {
    const [r, g, b] = hexToRgb(stops[0][1]);
    return [r, g, b, 225];
  }
  const last = stops[stops.length - 1];
  if (clamped >= last[0]) {
    const [r, g, b] = hexToRgb(last[1]);
    return [r, g, b, 225];
  }
  for (let i = 0; i < stops.length - 1; i += 1) {
    const [v0, c0] = stops[i];
    const [v1, c1] = stops[i + 1];
    if (clamped >= v0 && clamped <= v1) {
      const t = v1 === v0 ? 0 : (clamped - v0) / (v1 - v0);
      const [r0, g0, b0] = hexToRgb(c0);
      const [r1, g1, b1] = hexToRgb(c1);
      return [
        Math.round(r0 + (r1 - r0) * t),
        Math.round(g0 + (g1 - g0) * t),
        Math.round(b0 + (b1 - b0) * t),
        225,
      ];
    }
  }
  const [r, g, b] = hexToRgb(last[1]);
  return [r, g, b, 225];
}

export function colorForThreshold(scale: ThresholdScale, value: number): RGBA | null {
  if (!Number.isFinite(value)) return null;
  if (value < scale.zero.max) return null; // dry: transparent, never zero-filled colour
  for (const band of scale.bands) {
    const inBand = value >= band.min && (band.max === null || value < band.max);
    if (inBand) {
      const [r, g, b] = hexToRgb(band.color);
      return [r, g, b, 235];
    }
  }
  const lastBand = scale.bands[scale.bands.length - 1];
  if (lastBand) {
    const [r, g, b] = hexToRgb(lastBand.color);
    return [r, g, b, 235];
  }
  return null;
}

/** RGBA for a canonical value, or null when the value should be transparent. */
export function colorForValue(scale: LayerScale | null | undefined, value: number | null | undefined): RGBA | null {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  if (!scale) return null;
  if (scale.type === "thresholds") return colorForThreshold(scale, value);
  return interpolateLinear(scale, value);
}

/** CSS gradient string built from the scale stops for the legend. */
export function linearGradientCss(scale: LinearScale): string {
  const [min, max] = scale.domain;
  const span = max - min || 1;
  const stops = [...scale.stops]
    .sort((a, b) => a[0] - b[0])
    .map(([value, color]) => {
      const pct = Math.min(100, Math.max(0, ((value - min) / span) * 100));
      return `${color} ${pct.toFixed(1)}%`;
    });
  return `linear-gradient(to right, ${stops.join(", ")})`;
}

/** Image bounds for a grid of cell centres, expanded by half a cell. */
export function gridImageBounds(grid: GridMeta): { west: number; south: number; east: number; north: number } {
  const dlat = grid.dlat || (grid.lat_max - grid.lat_min) / Math.max(1, grid.ny - 1);
  const dlon = grid.dlon || (grid.lon_max - grid.lon_min) / Math.max(1, grid.nx - 1);
  return {
    west: grid.lon_min - dlon / 2,
    east: grid.lon_max + dlon / 2,
    south: grid.lat_min - dlat / 2,
    north: grid.lat_max + dlat / 2,
  };
}

/** Build an image data URL for a field: row 0 = north, column 0 = west. */
export function rasterizeField(
  field: Pick<MapFieldResponse, "nx" | "ny" | "values">,
  layer: LayerMeta,
): string {
  const { nx, ny, values } = field;
  const canvas = document.createElement("canvas");
  canvas.width = nx;
  canvas.height = ny;
  const ctx = canvas.getContext("2d");
  if (!ctx) return "";
  const image = ctx.createImageData(nx, ny);
  for (let row = 0; row < ny; row += 1) {
    for (let col = 0; col < nx; col += 1) {
      const idx = row * nx + col;
      const value = values[idx];
      const color = colorForValue(layer.scale, value);
      const p = idx * 4;
      if (color) {
        image.data[p] = color[0];
        image.data[p + 1] = color[1];
        image.data[p + 2] = color[2];
        image.data[p + 3] = color[3];
      } else {
        image.data[p + 3] = 0;
      }
    }
  }
  ctx.putImageData(image, 0, 0);
  return canvas.toDataURL("image/png");
}

export function gridCellValue(
  field: Pick<MapFieldResponse, "grid" | "nx" | "ny" | "values">,
  lat: number,
  lon: number,
): number | null {
  const g = field.grid;
  const dlat = g.dlat || (g.lat_max - g.lat_min) / Math.max(1, field.ny - 1);
  const dlon = g.dlon || (g.lon_max - g.lon_min) / Math.max(1, field.nx - 1);
  const row = Math.min(
    field.ny - 1,
    Math.max(0, Math.round((g.lat_max - lat) / dlat)),
  );
  const col = Math.min(
    field.nx - 1,
    Math.max(0, Math.round((lon - g.lon_min) / dlon)),
  );
  const value = field.values[row * field.nx + col];
  return value === undefined ? null : value;
}

function offsetPoint(lon: number, lat: number, bearingDeg: number, lengthDeg: number): [number, number] {
  const rad = (bearingDeg * Math.PI) / 180;
  const dNorth = Math.cos(rad) * lengthDeg;
  const dEast = Math.sin(rad) * lengthDeg;
  // Approximate degrees longitude scaling at ~9 degrees north.
  const latScale = Math.cos((lat * Math.PI) / 180) || 1;
  return [lon + dEast / latScale, lat + dNorth];
}

/**
 * Build GeoJSON arrow segments showing wind flow-toward direction on a
 * subsampled grid. Uses companion wind direction (degrees FROM) + 180.
 */
export interface WindArrowsGeoJSON {
  type: "FeatureCollection";
  features: Array<{
    type: "Feature";
    properties: Record<string, unknown>;
    geometry: { type: "LineString"; coordinates: [number, number][] };
  }>;
}

export function buildWindArrowsGeoJSON(
  field: Pick<MapFieldResponse, "grid" | "nx" | "ny" | "values"> & {
    companion?: FieldCompanion | null;
  },
  stride = 4,
): WindArrowsGeoJSON {
  const features: WindArrowsGeoJSON["features"] = [];
  const companion = field.companion;
  if (!companion || !Array.isArray(companion.values)) {
    return { type: "FeatureCollection", features };
  }
  const g = field.grid;
  for (let row = 0; row < field.ny; row += stride) {
    for (let col = 0; col < field.nx; col += stride) {
      const idx = row * field.nx + col;
      const speed = field.values[idx];
      const direction = companion.values[idx];
      if (speed === null || speed === undefined || direction === null || direction === undefined) continue;
      if (!Number.isFinite(speed) || !Number.isFinite(direction)) continue;
      if (speed < 0.5) continue;
      const lat = g.lat_max - row * g.dlat;
      const lon = g.lon_min + col * g.dlon;
      const flowBearing = (direction + 180) % 360;
      const length = 0.34 + Math.min(speed, 16) * 0.02;
      const tail = offsetPoint(lon, lat, flowBearing, -length / 2);
      const head = offsetPoint(lon, lat, flowBearing, length / 2);
      const headLeft = offsetPoint(head[0], head[1], (flowBearing + 150) % 360, length * 0.42);
      const headRight = offsetPoint(head[0], head[1], (flowBearing + 210) % 360, length * 0.42);
      const props = { speed, direction };
      features.push({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: [tail, head] } });
      features.push({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: [head, headLeft] } });
      features.push({ type: "Feature", properties: props, geometry: { type: "LineString", coordinates: [head, headRight] } });
    }
  }
  return { type: "FeatureCollection", features };
}
