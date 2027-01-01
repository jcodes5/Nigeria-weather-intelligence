"use client";

import { useMemo, useState } from "react";

import { Chart } from "@/components/Chart";
import { ErrorBlock, LoadingBlock, StaleNotice } from "@/components/Feedback";
import { ProvenanceCard } from "@/components/ProvenanceCard";
import { locationQuery, useApp } from "@/components/Providers";
import { FreshnessBadge } from "@/components/StatusBadge";
import { useApi } from "@/lib/api";
import {
  cadenceSegmentsLabel,
  horizonLabel,
} from "@/lib/cadence";
import {
  buildHourlyChartOption,
  type HourlyChartMode,
} from "@/lib/chartOptions";
import {
  compassPoint,
  describeWindDirection,
  formatNumber,
  formatWat,
  formatWatDay,
  windKmh,
} from "@/lib/format";
import type {
  DailyResponse,
  HourlyResponse,
  PointResponse,
} from "@/lib/types";

const MODELS = [
  { id: "gfs", label: "NOAA GFS", cadence: "1-hour to 120 h, then 3-hour native steps" },
  { id: "ecmwf", label: "ECMWF IFS", cadence: "3-hour to 144 h, then 6-hour native steps" },
] as const;

type ModelChoice = (typeof MODELS)[number]["id"];

const CHART_TABS: { id: HourlyChartMode; label: string }[] = [
  { id: "temperature", label: "Temperature" },
  { id: "humidity", label: "Humidity" },
  { id: "wind", label: "Wind" },
  { id: "precipitation", label: "Rainfall" },
];

function dayCardLabel(dateStr: string): string {
  const d = new Date(`${dateStr}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return dateStr;
  return formatWatDay(d.toISOString());
}

export default function ForecastPage() {
  const { mode, location } = useApp();
  const [model, setModel] = useState<ModelChoice>("gfs");
  const [chartMode, setChartMode] = useState<HourlyChartMode>("temperature");

  const lq = locationQuery(location);
  const point = useApi<PointResponse>(`/weather/point?model=${model}&${lq}`);
  const hourly = useApi<HourlyResponse>(`/weather/hourly?model=${model}&${lq}`);
  const daily = useApi<DailyResponse>(`/weather/daily?model=${model}&${lq}`);

  const chartOption = useMemo(() => {
    if (!hourly.data) return null;
    return buildHourlyChartOption(chartMode, hourly.data.series, {
      cadenceHours: hourly.data.cadence_hours,
      mixedCadence: (hourly.data.cadence_segments?.length ?? 0) > 1,
    });
  }, [chartMode, hourly.data]);

  const retryAll = () => {
    point.retry();
    hourly.retry();
    daily.retry();
  };

  const activeModel = MODELS.find((m) => m.id === model) ?? MODELS[0];
  const provenance = hourly.data?.provenance ?? point.data?.provenance ?? null;
  const current = point.data?.current ?? null;
  const cadenceLabel = hourly.data
    ? cadenceSegmentsLabel(hourly.data.cadence_segments, hourly.data.cadence_hours)
    : activeModel.cadence;
  const lastLead =
    hourly.data?.series?.[hourly.data.series.length - 1]?.lead_hours ??
    provenance?.lead_hours ??
    null;
  const horizon = horizonLabel(lastLead);
  const precipInfo = (hourly.data?.precipitation ?? point.data?.precipitation ?? {}) as Record<
    string,
    unknown
  >;

  const fatalError =
    (hourly.error && !hourly.data) || (point.error && !point.data)
      ? (hourly.error ?? point.error)
      : null;

  return (
    <div className="container page">
      <div className="page-head">
        <span className="eyebrow">Point forecast · native model steps</span>
        <h1 className="page-title">{location.name}</h1>
        <p className="lead">
          {location.display_name} · {location.lat.toFixed(3)}°
          {location.lat >= 0 ? "N" : "S"}, {Math.abs(location.lon).toFixed(3)}°
          {location.lon >= 0 ? "E" : "W"} ·{" "}
          {location.kind === "state"
            ? "state centroid coordinates"
            : "gazetteer settlement coordinates"}
          . Values are extracted by bilinear interpolation from the 0.25° model grid.
        </p>
        <div className="row">
          <div className="segmented" role="group" aria-label="Forecast model">
            {MODELS.map((m) => (
              <button
                key={m.id}
                type="button"
                className={`segmented__btn${model === m.id ? " segmented__btn--active" : ""}`}
                aria-pressed={model === m.id}
                onClick={() => setModel(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <span className="pill">{cadenceLabel}</span>
          <span className="card__note">Use the search box above to choose another state, city or town.</span>
        </div>
      </div>

      {(hourly.loading && !hourly.data) || (point.loading && !point.data) ? (
        <div className="card loading-reserve">
          <LoadingBlock label={`Loading ${location.name} forecast…`} />
        </div>
      ) : null}

      {fatalError ? (
        <ErrorBlock
          title="Forecast unavailable"
          message={fatalError.message}
          onRetry={retryAll}
        />
      ) : null}

      {provenance && provenance.freshness.status !== "current" ? (
        <StaleNotice
          status={provenance.freshness.status}
          label={provenance.freshness.label}
        />
      ) : null}

      {point.data && hourly.data ? (
        <>
          <section className="card card--accent" aria-label="Current model forecast at location">
            <div className="card__head">
              <div>
                <p className="eyebrow">Step 0 · forecast, not observation</p>
                <h2 className="card__title">
                  {current
                    ? `Valid ${formatWat(current.valid_time)} · lead ${current.lead_hours} h`
                    : "Current model step"}
                </h2>
              </div>
              {provenance ? <FreshnessBadge freshness={provenance.freshness} /> : null}
            </div>
            {current ? (
              <div className="grid grid--4">
                <div className="stat">
                  <span className="stat__label">Temperature (2 m)</span>
                  <span className="stat__value">
                    {formatNumber(current.temperature_2m, 1)}
                    <small>°C</small>
                  </span>
                  <span className="stat__sub">Instantaneous model value</span>
                </div>
                <div className="stat">
                  <span className="stat__label">Relative humidity (2 m)</span>
                  <span className="stat__value">
                    {formatNumber(current.relative_humidity_2m, 0)}
                    <small>%</small>
                  </span>
                  <span className="stat__sub">
                    {model === "ecmwf"
                      ? "Derived from 2 m dewpoint and temperature (Magnus formula)"
                      : "Model 2 m relative humidity"}
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Wind (10 m)</span>
                  <span className="stat__value">
                    {formatNumber(windKmh(current.wind_speed_10m), 1)}
                    <small>km/h</small>
                  </span>
                  <span className="stat__sub">
                    {describeWindDirection(current.wind_direction_10m)} ·{" "}
                    {formatNumber(current.wind_speed_10m, 1)} m/s
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Precipitation interval</span>
                  <span className="stat__value">
                    {current.precipitation_interval_mm === null
                      ? "—"
                      : formatNumber(current.precipitation_interval_mm, 2)}
                    {current.precipitation_interval_mm !== null ? (
                      <small>mm / {current.interval_hours ?? hourly.data.cadence_hours} h</small>
                    ) : null}
                  </span>
                  <span className="stat__sub">
                    {current.precipitation_interval_mm === null
                      ? "Not defined at step 0 h: accumulation intervals need a start and end time."
                      : `Accumulation over the ${current.interval_hours ?? hourly.data.cadence_hours} h ending at this valid time`}
                  </span>
                </div>
              </div>
            ) : null}
            <p className="card__note" style={{ marginTop: 10 }}>
              {point.data.value_note}
            </p>
          </section>

          <div className="grid grid--forecast">
            <div className="stack">
              <section className="card" aria-label="Native-step forecast chart">
                <div className="card__head">
                  <div>
                    <h2 className="card__title">Native-step forecast — next {horizon}</h2>
                    <p className="card__note">{hourly.data.cadence_note}</p>
                  </div>
                  <span className="pill">
                    {activeModel.label} · {cadenceLabel}
                  </span>
                </div>

                <div className="tabs" role="tablist" aria-label="Chart variable">
                  {CHART_TABS.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={chartMode === tab.id}
                      className={`tab${chartMode === tab.id ? " tab--active" : ""}`}
                      onClick={() => setChartMode(tab.id)}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                {hourly.data.missing_steps.length > 0 ? (
                  <p className="callout callout--warn" style={{ marginTop: 10 }}>
                    Missing steps (at least one instantaneous variable null):{" "}
                    {hourly.data.missing_steps.join(", ")} h. Missing values are left as gaps.
                  </p>
                ) : null}

                <div style={{ marginTop: 10 }}>
                  {chartOption ? (
                    <Chart
                      option={chartOption}
                      height={300}
                      ariaLabel={`${CHART_TABS.find((t) => t.id === chartMode)?.label ?? chartMode} forecast chart for ${location.name} from ${activeModel.label}, native model steps (${cadenceLabel}) over the next ${horizon}. Values in the accessible table below.`}
                    />
                  ) : null}
                </div>
                {chartMode === "precipitation" ? (
                  <p className="card__note" style={{ marginTop: 6 }}>
                    Bars show precipitation accumulated over each native step interval (shown per
                    row in the table), ending at the valid time. Step 0 h has no interval and is
                    shown as missing — it is not zero.
                  </p>
                ) : null}

                <details className="data-details" style={{ marginTop: 12 }}>
                  <summary>Full native-step table (accessible alternative)</summary>
                  <p className="data-details__note">
                    {hourly.data.step_count} native steps. Times in West Africa Time (WAT, UTC+1).
                    Wind speed is converted to km/h; direction is meteorological (degrees FROM).
                  </p>
                  <div
                    className="table-wrap"
                    role="region"
                    aria-label={`${location.display_name} · ${activeModel.label} · native steps (${cadenceLabel})`}
                    tabIndex={0}
                  >
                    <table className="data-table">
                      <caption>
                        {location.display_name} · {activeModel.label} · native steps ({cadenceLabel})
                      </caption>
                      <thead>
                        <tr>
                          <th scope="col">Valid (WAT)</th>
                          <th scope="col">Lead</th>
                          <th scope="col">Interval</th>
                          <th scope="col">Temp °C</th>
                          <th scope="col">RH %</th>
                          <th scope="col">Wind km/h</th>
                          <th scope="col">Dir (from)</th>
                          <th scope="col">Precip mm / interval</th>
                        </tr>
                      </thead>
                      <tbody>
                        {hourly.data.series.map((entry) => (
                          <tr key={entry.lead_hours}>
                            <th scope="row">{formatWat(entry.valid_time)}</th>
                            <td>{entry.lead_hours} h</td>
                            <td>{entry.interval_hours} h</td>
                            <td className={entry.temperature_2m === null ? "is-missing" : undefined}>
                              {entry.temperature_2m === null
                                ? "No data"
                                : formatNumber(entry.temperature_2m, 1)}
                            </td>
                            <td
                              className={
                                entry.relative_humidity_2m === null ? "is-missing" : undefined
                              }
                            >
                              {entry.relative_humidity_2m === null
                                ? "No data"
                                : formatNumber(entry.relative_humidity_2m, 0)}
                            </td>
                            <td className={entry.wind_speed_10m === null ? "is-missing" : undefined}>
                              {entry.wind_speed_10m === null
                                ? "No data"
                                : formatNumber(windKmh(entry.wind_speed_10m), 1)}
                            </td>
                            <td
                              className={
                                entry.wind_direction_10m === null ? "is-missing" : undefined
                              }
                            >
                              {entry.wind_direction_10m === null
                                ? "No data"
                                : `${compassPoint(entry.wind_direction_10m) ?? "—"} ${Math.round(
                                    entry.wind_direction_10m,
                                  )}°`}
                            </td>
                            <td
                              className={
                                entry.precipitation_interval_mm === null ? "is-missing" : undefined
                              }
                            >
                              {entry.precipitation_interval_mm === null
                                ? "No data"
                                : formatNumber(entry.precipitation_interval_mm, 2)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              </section>

              <section className="card" aria-label="Daily forecast">
                <div className="card__head">
                  <div>
                    <h2 className="card__title">Daily forecast — WAT calendar days</h2>
                    <p className="card__note">
                      {daily.data?.sampling_note ??
                        "Instantaneous summaries group native model steps by West Africa Time (WAT) calendar day."}
                    </p>
                  </div>
                  <span className="pill">Africa/Lagos · UTC+1</span>
                </div>

                {daily.loading && !daily.data ? (
                  <LoadingBlock label="Loading daily summary…" />
                ) : null}
                {daily.error && !daily.data ? (
                  <ErrorBlock
                    title="Daily summary unavailable"
                    message={daily.error.message}
                    onRetry={daily.retry}
                  />
                ) : null}

                {daily.data ? (
                  <>
                    <div className="days-grid">
                      {daily.data.days.map((day) => (
                        <article
                          key={day.date}
                          className="day-card"
                          aria-label={`Daily forecast for ${day.date}`}
                        >
                          <div className="day-card__head">
                            <span className="day-card__date">{dayCardLabel(day.date)}</span>
                            <span
                              className={`pill ${day.partial ? "pill--warn" : "pill--ok"}`}
                              title={`${day.steps_included} of ${day.steps_expected} native steps included`}
                            >
                              {day.partial
                                ? `Partial · ${day.steps_included}/${day.steps_expected} steps`
                                : "Full day"}
                            </span>
                          </div>
                          <div className="day-card__temps">
                            {formatNumber(day.temperature_min, 1)}° /{" "}
                            {formatNumber(day.temperature_max, 1)}°
                            <small>min / max °C</small>
                          </div>
                          <div className="day-card__rows">
                            <div>
                              <span>Mean temperature</span>
                              <strong>{formatNumber(day.temperature_mean, 1)} °C</strong>
                            </div>
                            <div>
                              <span>Mean humidity</span>
                              <strong>{formatNumber(day.relative_humidity_mean, 0)} %</strong>
                            </div>
                            <div>
                              <span>Wind mean / max</span>
                              <strong>
                                {formatNumber(windKmh(day.wind_speed_mean), 1)} /{" "}
                                {formatNumber(windKmh(day.wind_speed_max), 1)} km/h
                              </strong>
                            </div>
                            <div>
                              <span>Daily rainfall</span>
                              <strong>
                                {day.precipitation_total_mm === null
                                  ? "Not derivable"
                                  : `${formatNumber(day.precipitation_total_mm, 2)} mm`}
                              </strong>
                            </div>
                          </div>
                          {day.precipitation_complete ? (
                            <p className="precip-unavailable">
                              Exact total from native accumulation intervals covering 24 of 24
                              hours.
                            </p>
                          ) : (
                            <p className="precip-unavailable">
                              {day.precipitation_note ??
                                "Daily total not derivable from native accumulation intervals."}
                            </p>
                          )}
                          {day.partial ? (
                            <p className="precip-unavailable">
                              Partial day: {day.steps_included} of {day.steps_expected} native steps
                              fall on this WAT date; min/max may not capture the full day.
                            </p>
                          ) : null}
                        </article>
                      ))}
                    </div>
                    <p className="card__note" style={{ marginTop: 10 }}>
                      {daily.data.precipitation_note}
                    </p>
                  </>
                ) : null}
              </section>
            </div>

            <aside className="rail" aria-label="Location and provenance">
              {provenance ? (
                <ProvenanceCard
                  provenance={provenance}
                  mode={mode}
                  title="Point forecast provenance"
                />
              ) : null}

              <section className="card stack stack--sm">
                <h3 className="card__title">Location &amp; extraction</h3>
                <dl className="kv">
                  <div>
                    <dt>Selected place</dt>
                    <dd>{point.data.location.display_name}</dd>
                  </div>
                  <div>
                    <dt>Coordinates</dt>
                    <dd>
                      {point.data.location.lat.toFixed(4)}°, {point.data.location.lon.toFixed(4)}°
                      <span className="kv__sub">{point.data.location.coordinates_basis}</span>
                    </dd>
                  </div>
                  <div>
                    <dt>Extraction method</dt>
                    <dd>
                      {String(
                        (point.data.meta as { extraction?: { method?: string } })?.extraction
                          ?.method ?? "bilinear",
                      )}
                      <span className="kv__sub">
                        Bilinear interpolation from the 0.25° grid; wind components are interpolated
                        before speed and direction are derived.
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>Series coverage</dt>
                    <dd>
                      {point.data.series_summary.native_steps} native steps ·{" "}
                      {formatWat(point.data.series_summary.first_valid_time)} →{" "}
                      {formatWat(point.data.series_summary.last_valid_time)}
                    </dd>
                  </div>
                </dl>
                {point.data.location.point_note ? (
                  <p className="card__note">{point.data.location.point_note}</p>
                ) : null}
              </section>

              <section className="card stack stack--sm">
                <h3 className="card__title">How to read these numbers</h3>
                <ul className="note-list">
                  <li>
                    <strong>Native steps only.</strong>{" "}
                    {hourly.data?.cadence_note ??
                      `${activeModel.label} native model steps are shown; intermediate hours are not implied or interpolated in time.`}
                  </li>
                  <li>
                    <strong>Accumulations, not rates.</strong>{" "}
                    {typeof precipInfo.note === "string"
                      ? precipInfo.note
                      : "Precipitation is an accumulation over the native interval ending at the valid time; it is not a rate or a probability."}
                  </li>
                  <li>
                    <strong>Step 0 precipitation.</strong>{" "}
                    {typeof precipInfo.step_zero_note === "string"
                      ? precipInfo.step_zero_note
                      : "No accumulation interval ends at the initialisation time."}
                  </li>
                  <li>
                    <strong>Missing stays missing.</strong> Null values are never replaced with zero
                    and daily rainfall totals are withheld unless native intervals exactly tile the
                    WAT day.
                  </li>
                  <li>
                    <strong>Local time.</strong> Displayed times are West Africa Time (WAT, UTC+1,
                    no daylight saving). The API returns UTC timestamps alongside WAT equivalents.
                  </li>
                </ul>
              </section>
            </aside>
          </div>
        </>
      ) : null}
    </div>
  );
}
