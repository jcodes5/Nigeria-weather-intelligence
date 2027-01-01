import { describe, expect, it } from "vitest";

import {
  buildWindArrowsGeoJSON,
  colorForThreshold,
  colorForValue,
  gridCellValue,
  gridImageBounds,
  hexToRgb,
  interpolateLinear,
  linearGradientCss,
} from "@/lib/colormap";
import {
  cadenceDescription,
  cadenceSegmentsLabel,
  cadenceShortLabel,
  horizonAdjective,
  horizonLabel,
} from "@/lib/cadence";
import {
  buildHourlyChartOption,
  buildNationalChartOption,
  hourlyChartSeries,
  hourlyLabels,
  nationalChartRows,
} from "@/lib/chartOptions";
import {
  compassPoint,
  describeWindDirection,
  formatLayerValue,
  formatNumber,
  formatUtc,
  formatWat,
  formatWatTime,
  toDisplayValue,
  watParts,
  windKmh,
} from "@/lib/format";
import { EN, LANGUAGES, languageInfo, translate } from "@/lib/i18n";
import type {
  FieldCompanion,
  GridMeta,
  HourlyEntry,
  LayerMeta,
  LinearScale,
  MapFieldResponse,
  NationalPoint,
  ThresholdScale,
} from "@/lib/types";

const GRID: GridMeta = {
  type: "regular_lat_lon",
  nx: 3,
  ny: 2,
  lat_min: 4.0,
  lat_max: 5.0,
  lon_min: 3.0,
  lon_max: 5.0,
  dlat: 1.0,
  dlon: 1.0,
  bbox_centers: [3.0, 4.0, 5.0, 5.0],
  extent: [2.0, 3.0, 6.0, 6.0],
  resolution_deg: 0.25,
  orientation: "row 0 = north, col 0 = west",
};

function linearLayer(): LayerMeta {
  return {
    id: "temperature_2m",
    display_name: "Temperature (2 m)",
    short_name: "Temperature",
    units: "°C",
    kind: "instantaneous",
    level: "2 m",
    description: "Air temperature at 2 m.",
    provenance_note: "Model 2 m temperature.",
    display: { unit: "°C", factor: 1, decimals: 1 },
    rounding: 1,
    scale: {
      type: "linear",
      units: "°C",
      domain: [10, 40],
      stops: [
        [10, "#0000ff"],
        [25, "#00ff00"],
        [40, "#ff0000"],
      ],
    },
  };
}

function thresholdLayer(): LayerMeta {
  return {
    id: "precipitation_3h",
    display_name: "Precipitation (3-hour accumulation)",
    short_name: "Rainfall",
    units: "mm / 3 h",
    kind: "accumulation",
    level: "surface",
    description: "3-hour rainfall accumulation.",
    provenance_note: "Accumulation over 3 h ending at valid time.",
    display: { unit: "mm", factor: 1, decimals: 1 },
    rounding: 2,
    accumulation_hours: 3,
    scale: {
      type: "thresholds",
      units: "mm / 3 h",
      zero: { label: "Dry (< 0.1 mm)", max: 0.1 },
      bands: [
        { min: 0.1, max: 1, color: "#7dd3fc", label: "0.1 – 1" },
        { min: 1, max: 3, color: "#38bdf8", label: "1 – 3" },
        { min: 3, max: null, color: "#2563eb", label: "3+" },
      ],
    },
  };
}

describe("West Africa Time formatting", () => {
  it("shifts UTC to WAT (UTC+1) without relying on device timezone", () => {
    expect(formatWat("2026-12-27T12:00:00Z")).toBe("27 Dec, 13:00 WAT");
    expect(formatWatTime("2026-12-27T12:00:00Z")).toBe("13:00 WAT");
    expect(formatUtc("2026-12-27T12:00:00Z", { withYear: false })).toBe("27 Dec, 12:00 UTC");
  });

  it("rolls over the date at 23:00 UTC (midnight WAT)", () => {
    const parts = watParts("2026-12-27T23:30:00Z");
    expect(parts).not.toBeNull();
    expect(parts?.day).toBe(28);
    expect(parts?.hour).toBe(0);
    expect(formatWat("2026-12-27T23:30:00Z")).toBe("28 Dec, 00:30 WAT");
  });

  it("returns placeholders for missing or invalid timestamps", () => {
    expect(formatWat(null)).toBe("—");
    expect(formatWat("not-a-date")).toBe("—");
    expect(watParts(undefined)).toBeNull();
  });
});

describe("number and wind formatting", () => {
  it("formats finite numbers and marks null/NaN as no data sentinel", () => {
    expect(formatNumber(3.14159, 2)).toBe("3.14");
    expect(formatNumber(null, 1)).toBe("—");
    expect(formatNumber(Number.NaN)).toBe("—");
  });

  it("converts m/s to km/h", () => {
    expect(windKmh(10)).toBeCloseTo(36, 10);
    expect(windKmh(null)).toBeNull();
  });

  it("maps meteorological direction (FROM) to compass points", () => {
    expect(compassPoint(0)).toBe("N");
    expect(compassPoint(90)).toBe("E");
    expect(compassPoint(225)).toBe("SW");
    expect(compassPoint(359)).toBe("N");
    expect(compassPoint(null)).toBeNull();
    expect(describeWindDirection(225)).toBe("SW (225° from)");
    expect(describeWindDirection(null)).toBe("No data");
  });

  it("converts canonical values into layer display units", () => {
    const windLayer = {
      units: "m/s",
      display: { unit: "km/h", factor: 3.6, decimals: 0 },
    } as LayerMeta;
    expect(toDisplayValue(windLayer, 10)).toBe(36);
    expect(toDisplayValue(windLayer, null)).toBeNull();
    expect(formatLayerValue(windLayer, 10)).toBe("36 km/h");
    expect(formatLayerValue(windLayer, null)).toBe("No data");
  });
});

describe("colormaps", () => {
  it("parses hex colours", () => {
    expect(hexToRgb("#ff0000")).toEqual([255, 0, 0]);
    expect(hexToRgb("#0f8")).toEqual([0, 255, 136]);
  });

  it("interpolates linear scales and clamps out-of-domain values", () => {
    const scale = linearLayer().scale as LinearScale;
    expect(interpolateLinear(scale, 10)).toEqual([0, 0, 255, 225]);
    expect(interpolateLinear(scale, 40)).toEqual([255, 0, 0, 225]);
    expect(interpolateLinear(scale, 17.5)).toEqual([0, 128, 128, 225]);
    expect(interpolateLinear(scale, 25)).toEqual([0, 255, 0, 225]);
    expect(interpolateLinear(scale, 32.5)).toEqual([128, 128, 0, 225]);
    expect(interpolateLinear(scale, -100)).toEqual([0, 0, 255, 225]);
    expect(interpolateLinear(scale, 100)).toEqual([255, 0, 0, 225]);
  });

  it("keeps dry and missing precipitation transparent and colours threshold bands", () => {
    const scale = thresholdLayer().scale as ThresholdScale;
    expect(colorForThreshold(scale, 0.0)).toBeNull();
    expect(colorForThreshold(scale, 0.05)).toBeNull();
    expect(colorForThreshold(scale, 0.1)).toEqual([125, 211, 252, 235]);
    expect(colorForThreshold(scale, 0.99)).toEqual([125, 211, 252, 235]);
    expect(colorForThreshold(scale, 1)).toEqual([56, 189, 248, 235]);
    expect(colorForThreshold(scale, 50)).toEqual([37, 99, 235, 235]);
    expect(colorForValue(scale, null)).toBeNull();
    expect(colorForValue(scale, Number.NaN)).toBeNull();
  });

  it("builds a CSS gradient from scale stops", () => {
    const css = linearGradientCss(linearLayer().scale as LinearScale);
    expect(css).toBe("linear-gradient(to right, #0000ff 0.0%, #00ff00 50.0%, #ff0000 100.0%)");
  });

  it("expands grid centre bounds by half a cell", () => {
    expect(gridImageBounds(GRID)).toEqual({ west: 2.5, east: 5.5, south: 3.5, north: 5.5 });
  });

  it("reads grid values with row 0 = north and clamps to the grid", () => {
    // rows: north row [10, 20, 30]; south row [40, 50, 60]
    const field = { grid: GRID, nx: 3, ny: 2, values: [10, 20, 30, 40, 50, 60] };
    expect(gridCellValue(field, 5.0, 3.0)).toBe(10);
    expect(gridCellValue(field, 5.0, 4.0)).toBe(20);
    expect(gridCellValue(field, 4.0, 5.0)).toBe(60);
    // Out-of-grid points are clamped: far north-east → north row, east column;
    // far south-west → south row, west column.
    expect(gridCellValue(field, 99, 99)).toBe(30);
    expect(gridCellValue(field, -99, -99)).toBe(40);
  });

  it("renders wind arrows pointing downwind (meteorological direction + 180)", () => {
    const companion: FieldCompanion = {
      parameter: "wind_direction_10m",
      units: "degrees",
      meaning: "degrees FROM",
      values: [270, null, 90, 0, 180, 270],
    };
    const field = {
      grid: GRID,
      nx: 3,
      ny: 2,
      values: [5, 5, 5, 5, 5, 5],
      companion,
    };
    const arrows = buildWindArrowsGeoJSON(field, 1);
    // 5 points with a valid direction (index 1 is null) → 3 features each (shaft + 2 barbs)
    expect(arrows.features).toHaveLength(15);
    const shaft = arrows.features[0];
    const [tail, head] = shaft.geometry.coordinates;
    // direction 270 = wind FROM the west → blows toward the east (lon increases)
    expect(head[0]).toBeGreaterThan(tail[0]);
    expect(Math.abs(head[1] - tail[1])).toBeLessThan(1e-9);
  });

  it("omits arrows for calm winds or missing companions", () => {
    const calm: MapFieldResponse["companion"] = {
      parameter: "wind_direction_10m",
      units: "degrees",
      meaning: "degrees FROM",
      values: [270, 270, 270, 270, 270, 270],
    };
    const calmField = { grid: GRID, nx: 3, ny: 2, values: [0.1, 0.1, 0.1, 0.1, 0.1, 0.1], companion: calm };
    expect(buildWindArrowsGeoJSON(calmField, 1).features).toHaveLength(0);

    const noCompanion = { grid: GRID, nx: 3, ny: 2, values: [5, 5, 5, 5, 5, 5] };
    expect(buildWindArrowsGeoJSON(noCompanion, 1).features).toHaveLength(0);
  });
});

describe("chart option builders", () => {
  const series: HourlyEntry[] = [
    {
      lead_hours: 0,
      valid_time: "2026-12-27T12:00:00Z",
      valid_time_wat: "2026-12-27T13:00:00+01:00",
      interval_hours: 3,
      temperature_2m: 30.2,
      relative_humidity_2m: 55.0,
      wind_speed_10m: 5.0,
      wind_direction_10m: 225.0,
      precipitation_interval_mm: null,
      precipitation_3h: null,
    },
    {
      lead_hours: 3,
      valid_time: "2026-12-27T15:00:00Z",
      valid_time_wat: "2026-12-27T16:00:00+01:00",
      interval_hours: 3,
      temperature_2m: null,
      relative_humidity_2m: 60.0,
      wind_speed_10m: 2.0,
      wind_direction_10m: 210.0,
      precipitation_interval_mm: 1.25,
      precipitation_3h: 1.25,
    },
  ];

  it("labels points in WAT", () => {
    expect(hourlyLabels(series)).toEqual(["13:00 WAT", "16:00 WAT"]);
  });

  it("adds dates to chart labels when a multi-day horizon is plotted", () => {
    const nextDay: HourlyEntry = {
      ...series[1],
      lead_hours: 27,
      valid_time: "2026-12-28T15:00:00Z",
      valid_time_wat: "2026-12-28T16:00:00+01:00",
    };
    expect(hourlyLabels([series[0], series[1], nextDay])).toEqual([
      "27 Dec 13:00",
      "27 Dec 16:00",
      "28 Dec 16:00",
    ]);
  });

  it("converts wind to km/h and keeps nulls in every series", () => {
    expect(hourlyChartSeries("temperature", series).data).toEqual([30.2, null]);
    expect(hourlyChartSeries("humidity", series).data).toEqual([55, 60]);
    expect(hourlyChartSeries("wind", series).data).toEqual([18, 7.2]);
    expect(hourlyChartSeries("precipitation", series).data).toEqual([null, 1.25]);
  });

  it("names the precipitation axis with the native interval and preserves null bars", () => {
    const option = buildHourlyChartOption("precipitation", series, { cadenceHours: 3 });
    const yAxis = option.yAxis as { name?: string };
    expect(yAxis.name).toBe("mm / 3 h");
    const chartSeries = option.series as { type: string; data: (number | null)[] }[];
    expect(chartSeries[0].type).toBe("bar");
    expect(chartSeries[0].data).toEqual([null, 1.25]);
  });

  it("never connects null gaps on line charts", () => {
    const option = buildHourlyChartOption("temperature", series, { cadenceHours: 1 });
    const chartSeries = option.series as { type: string; connectNulls?: boolean }[];
    expect(chartSeries[0].type).toBe("line");
    expect(chartSeries[0].connectNulls).toBe(false);
  });

  it("uses a variable-interval precipitation label when native cadence changes", () => {
    const option = buildHourlyChartOption("precipitation", series, {
      cadenceHours: 1,
      mixedCadence: true,
    });
    const yAxis = option.yAxis as { name?: string };
    expect(yAxis.name).toBe("mm / native interval");
    const chartSeries = option.series as { data: (number | null)[] }[];
    expect(chartSeries[0].data).toEqual([null, 1.25]);
  });

  it("builds the national dual-axis chart with precipitation gaps kept as null", () => {
    const points: NationalPoint[] = [
      {
        lead_hours: 0,
        valid_time: "2026-12-27T12:00:00Z",
        total_points: 100,
        valid_points: 100,
        temperature_mean: 32.1,
        temperature_min: 21.0,
        temperature_max: 39.0,
        relative_humidity_mean: 20.0,
        wind_speed_mean: 3.0,
        precipitation_3h_max: null,
      },
      {
        lead_hours: 3,
        valid_time: "2026-12-27T15:00:00Z",
        total_points: 100,
        valid_points: 100,
        temperature_mean: null,
        temperature_min: 21.0,
        temperature_max: 39.0,
        relative_humidity_mean: 22.0,
        wind_speed_mean: 3.2,
        precipitation_3h_max: 2.4,
      },
    ];
    const rows = nationalChartRows(points);
    expect(rows.labels).toEqual(["13:00 WAT", "16:00 WAT"]);
    expect(rows.temperatureMean).toEqual([32.1, null]);
    expect(rows.precipitationMax).toEqual([null, 2.4]);
    const option = buildNationalChartOption(points);
    expect((option.series as unknown[]).length).toBe(2);
  });
});

describe("cadence and horizon formatting", () => {
  const gfsSegments = [
    { start_lead_hours: 0, end_lead_hours: 120, interval_hours: 1 },
    { start_lead_hours: 120, end_lead_hours: 168, interval_hours: 3 },
  ];
  const ecmwfSegments = [
    { start_lead_hours: 0, end_lead_hours: 144, interval_hours: 3 },
    { start_lead_hours: 144, end_lead_hours: 168, interval_hours: 6 },
  ];

  it("describes uniform and mixed native cadence", () => {
    expect(cadenceSegmentsLabel(undefined, 1)).toBe("1-hour native steps");
    expect(cadenceSegmentsLabel([{ start_lead_hours: 0, end_lead_hours: 48, interval_hours: 3 }], 3)).toBe(
      "3-hour native steps",
    );
    expect(cadenceSegmentsLabel(gfsSegments, 1)).toBe("1-hour to 120 h, then 3-hour native steps");
    expect(cadenceSegmentsLabel(ecmwfSegments, 3)).toBe("3-hour to 144 h, then 6-hour native steps");
    expect(cadenceShortLabel(gfsSegments, 1)).toBe("hourly then 3-hourly");
    expect(cadenceDescription(ecmwfSegments, 3)).toBe(
      "every 3 hours through 144 h, then every 6 hours through 168 h",
    );
  });

  it("labels 48-hour and 7-day horizons honestly", () => {
    expect(horizonLabel(48)).toBe("48 hours");
    expect(horizonAdjective(48)).toBe("48-hour");
    expect(horizonLabel(168)).toBe("7 days");
    expect(horizonAdjective(168)).toBe("7-day");
    expect(horizonLabel(null)).toBe("—");
  });
});

describe("i18n dictionary", () => {
  it("has complete English strings for core navigation", () => {
    expect(translate("en", "nav.maps")).toBe("Maps");
    expect(translate("en", "maps.title")).toBe("Maps");
    expect(EN["brand.name"]).toBe("Nigeria Weather Intelligence");
  });

  it("falls back to English for untranslated keys in preview languages", () => {
    expect(translate("ha", "nav.overview")).toBe("Overview");
    expect(translate("ha", "maps.title")).toBe("Taswira");
    expect(translate("yo", "term.rain")).toBe("Òjò");
    expect(translate("ig", "term.wind")).toBe("Ifufe");
    expect(translate("pcm", "maps.title")).toBe("Map");
  });

  it("marks all non-English locales as previews and provides notices", () => {
    expect(LANGUAGES).toHaveLength(5);
    const english = languageInfo("en");
    expect(english.preview).toBe(false);
    for (const code of ["ha", "yo", "ig", "pcm"] as const) {
      const info = languageInfo(code);
      expect(info.preview).toBe(true);
      expect(info.notice).toMatch(/unreviewed/i);
    }
  });
});
