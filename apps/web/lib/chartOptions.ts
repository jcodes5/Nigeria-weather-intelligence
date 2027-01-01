// Pure ECharts option builders shared by the forecast and overview pages.
// Missing values stay as null so lines break and bars are omitted — they are
// never plotted as zero.

import type { EChartsOption } from "echarts";

import { formatWat, formatWatTime, pad2, watIsoDate, watParts, windKmh } from "./format";
import type { HourlyEntry, NationalPoint } from "./types";

export type HourlyChartMode = "temperature" | "humidity" | "wind" | "precipitation";

const TEXT_MUTED = "#9db2ca";
const TEXT_FAINT = "#7b93ae";
const GRID_LINE = "rgba(127, 170, 215, 0.14)";
const AXIS_LINE = "#2b4869";

function baseGrid(bottom = 34): EChartsOption["grid"] {
  return { left: 10, right: 14, top: 34, bottom, containLabel: true };
}

function categoryAxis(labels: string[]): Record<string, unknown> {
  return {
    type: "category",
    data: labels,
    boundaryGap: true,
    axisLine: { lineStyle: { color: AXIS_LINE } },
    axisTick: { show: false },
    axisLabel: { color: TEXT_MUTED, fontSize: 11, hideOverlap: true },
  };
}

function valueAxis(name: string, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    type: "value",
    name,
    nameTextStyle: { color: TEXT_FAINT, fontSize: 11, padding: [0, 0, 0, 0] },
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { color: TEXT_MUTED, fontSize: 11 },
    splitLine: { lineStyle: { color: GRID_LINE } },
    ...extra,
  };
}

function chartTimeLabels(items: { valid_time: string }[]): string[] {
  const multiDay = new Set(items.map((item) => watIsoDate(item.valid_time))).size > 1;
  if (!multiDay) {
    return items.map((item) => formatWatTime(item.valid_time));
  }
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return items.map((item) => {
    const p = watParts(item.valid_time);
    if (!p) return "—";
    return `${p.day} ${months[p.month]} ${pad2(p.hour)}:${pad2(p.minute)}`;
  });
}

export function hourlyLabels(series: HourlyEntry[]): string[] {
  return chartTimeLabels(series);
}

export function hourlyChartSeries(
  mode: HourlyChartMode,
  series: HourlyEntry[],
): { name: string; unit: string; data: (number | null)[] } {
  if (mode === "temperature") {
    return {
      name: "Temperature (2 m)",
      unit: "°C",
      data: series.map((e) => e.temperature_2m ?? null),
    };
  }
  if (mode === "humidity") {
    return {
      name: "Relative humidity (2 m)",
      unit: "%",
      data: series.map((e) => e.relative_humidity_2m ?? null),
    };
  }
  if (mode === "wind") {
    return {
      name: "Wind speed (10 m)",
      unit: "km/h",
      data: series.map((e) => windKmh(e.wind_speed_10m)),
    };
  }
  return {
    name: "Precipitation (native interval)",
    unit: "mm",
    data: series.map((e) => e.precipitation_interval_mm ?? null),
  };
}

export function buildHourlyChartOption(
  mode: HourlyChartMode,
  series: HourlyEntry[],
  opts: { cadenceHours: number; mixedCadence?: boolean },
): EChartsOption {
  const labels = hourlyLabels(series);
  const { name, unit, data } = hourlyChartSeries(mode, series);
  const cadence = Math.max(1, opts.cadenceHours);
  const unitLabel =
    mode === "precipitation"
      ? opts.mixedCadence
        ? "mm / native interval"
        : `mm / ${cadence} h`
      : unit;

  const base: EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    textStyle: { color: TEXT_MUTED, fontFamily: "inherit" },
    grid: baseGrid(),
    tooltip: {
      trigger: "axis",
      backgroundColor: "#0c1a2e",
      borderColor: "#24405f",
      textStyle: { color: "#e9f2fc", fontSize: 12 },
      valueFormatter: (value) =>
        value === null || value === undefined || Number.isNaN(Number(value))
          ? "No data"
          : mode === "precipitation" && opts.mixedCadence
            ? `${Number(value).toFixed(1)} mm (native interval)`
            : `${Number(value).toFixed(mode === "wind" ? 1 : mode === "humidity" ? 0 : 1)} ${unitLabel}`,
    },
    xAxis: categoryAxis(labels),
    yAxis: valueAxis(unitLabel, {
      scale: mode === "temperature" || mode === "wind",
      ...(mode === "humidity" ? { min: 0, max: 100 } : {}),
      ...(mode === "precipitation" ? { min: 0, minInterval: 0.5 } : {}),
    }),
    series: [],
  };

  if (mode === "precipitation") {
    base.series = [
      {
        name,
        type: "bar",
        data,
        barMaxWidth: 10,
        itemStyle: { color: "#3fd8f5", borderRadius: [2, 2, 0, 0] },
        emphasis: { itemStyle: { color: "#8ee9fa" } },
      },
    ];
  } else {
    const color =
      mode === "temperature" ? "#ffb454" : mode === "humidity" ? "#58d5f7" : "#7ef0c8";
    base.series = [
      {
        name,
        type: "line",
        data,
        smooth: false,
        showSymbol: series.length <= 24,
        symbol: "circle",
        symbolSize: 4,
        connectNulls: false,
        lineStyle: { width: 2.4, color },
        itemStyle: { color },
        areaStyle:
          mode === "temperature"
            ? {
                color: {
                  type: "linear",
                  x: 0,
                  y: 0,
                  x2: 0,
                  y2: 1,
                  colorStops: [
                    { offset: 0, color: "rgba(255, 180, 84, 0.22)" },
                    { offset: 1, color: "rgba(255, 180, 84, 0.01)" },
                  ],
                },
              }
            : undefined,
      },
    ];
  }

  return base;
}

export function nationalChartRows(national: NationalPoint[]): {
  labels: string[];
  temperatureMean: (number | null)[];
  precipitationMax: (number | null)[];
} {
  return {
    labels: chartTimeLabels(national),
    temperatureMean: national.map((point) => point.temperature_mean ?? null),
    precipitationMax: national.map((point) => point.precipitation_3h_max ?? null),
  };
}

export function buildNationalChartOption(national: NationalPoint[]): EChartsOption {
  const { labels, temperatureMean, precipitationMax } = nationalChartRows(national);
  return {
    backgroundColor: "transparent",
    animation: false,
    textStyle: { color: TEXT_MUTED, fontFamily: "inherit" },
    grid: { left: 10, right: 12, top: 42, bottom: 30, containLabel: true },
    legend: {
      top: 0,
      left: 0,
      textStyle: { color: TEXT_MUTED, fontSize: 11.5 },
      itemWidth: 14,
      itemHeight: 8,
      data: ["Mean temperature (°C)", "Max 3 h precipitation (mm)"],
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: "#0c1a2e",
      borderColor: "#24405f",
      textStyle: { color: "#e9f2fc", fontSize: 12 },
    },
    xAxis: categoryAxis(labels),
    yAxis: [
      valueAxis("°C", { scale: true }),
      valueAxis("mm / 3 h", { min: 0, splitLine: { show: false } }),
    ],
    series: [
      {
        name: "Mean temperature (°C)",
        type: "line",
        yAxisIndex: 0,
        data: temperatureMean,
        connectNulls: false,
        showSymbol: false,
        lineStyle: { width: 2.5, color: "#ffb454" },
        itemStyle: { color: "#ffb454" },
      },
      {
        name: "Max 3 h precipitation (mm)",
        type: "bar",
        yAxisIndex: 1,
        data: precipitationMax,
        barMaxWidth: 9,
        itemStyle: { color: "rgba(63, 216, 245, 0.78)", borderRadius: [2, 2, 0, 0] },
      },
    ],
  };
}

export function nationalSnapshotLabel(point: NationalPoint | null | undefined): string {
  if (!point) return "—";
  return `${formatWat(point.valid_time)} (lead ${point.lead_hours} h)`;
}
