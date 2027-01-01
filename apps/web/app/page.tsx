"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { Chart } from "@/components/Chart";
import { EmptyBlock, ErrorBlock, LoadingBlock, StaleNotice } from "@/components/Feedback";
import { Legend } from "@/components/Legend";
import { ProvenanceCard } from "@/components/ProvenanceCard";
import { useApp } from "@/components/Providers";
import { FreshnessBadge } from "@/components/StatusBadge";
import { WeatherMap } from "@/components/WeatherMap";
import { useApi } from "@/lib/api";
import {
  cadenceDescription,
  cadenceShortLabel,
  horizonAdjective,
  horizonLabel,
} from "@/lib/cadence";
import { buildNationalChartOption } from "@/lib/chartOptions";
import { formatNumber, formatWat, formatWatTime, windKmh } from "@/lib/format";
import type { FramesResponse, MapFieldResponse, OverviewResponse } from "@/lib/types";

const MODELS = [
  { id: "gfs", label: "NOAA GFS" },
  { id: "ecmwf", label: "ECMWF IFS" },
] as const;

type ModelChoice = (typeof MODELS)[number]["id"];

export default function OverviewPage() {
  const { mode, location } = useApp();
  const [model, setModel] = useState<ModelChoice>("gfs");

  const overview = useApi<OverviewResponse>(`/weather/overview?model=${model}`);
  const frames = useApi<FramesResponse>(`/maps/frames?model=${model}`);
  const preview = useApi<MapFieldResponse>(
    `/maps/field?model=${model}&layer=temperature_2m&lead_hours=0`,
  );

  const national = overview.data?.national_series ?? [];
  const current = national[0] ?? null;
  const firstRain = national.find((p) => p.precipitation_3h_max !== null) ?? null;
  const tempLayer = frames.data?.layers.find((l) => l.id === "temperature_2m") ?? null;
  const nationalOption = useMemo(
    () => buildNationalChartOption(national),
    [national],
  );
  const modelLabel = MODELS.find((m) => m.id === model)?.label ?? model.toUpperCase();
  const freshness = overview.data?.provenance.freshness;
  const lastLead =
    overview.data?.provenance.lead_hours ??
    national[national.length - 1]?.lead_hours ??
    null;
  const horizon = horizonLabel(lastLead);
  const horizonBadge = horizonAdjective(lastLead);
  const frameCadenceSegments =
    frames.data?.frame_cadence_segments ?? overview.data?.frame_cadence_segments ?? null;
  const frameCadenceFallback = frames.data?.frame_step_hours ?? 3;
  const frameCadenceShort = cadenceShortLabel(frameCadenceSegments, frameCadenceFallback);
  const frameCadenceText = cadenceDescription(frameCadenceSegments, frameCadenceFallback);

  return (
    <div className="container page">
      <section className="hero grid grid--hero">
        <div className="stack">
          <span className="eyebrow">Independent · Free · Model-based</span>
          <h1 className="page-title page-title--hero">
            Nigeria&apos;s weather, straight from the models.
          </h1>
          <p className="lead">
            Nigeria Weather Intelligence gives you clear, source-labelled forecasts for all 36 states
            and the Federal Capital Territory. Built on open NOAA GFS and ECMWF IFS data with full
            provenance, honest missing-data handling and no paywall.
          </p>
          <div className="hero__actions">
            <Link href="/maps" className="btn btn--primary">
              Explore interactive maps
            </Link>
            <Link href="/forecast" className="btn btn--secondary">
              Forecast for {location.name}
            </Link>
          </div>
          <div className="hero__meta">
            {freshness ? <FreshnessBadge freshness={freshness} /> : null}
            {overview.data ? (
              <>
                <span>
                  {modelLabel} · initialised {formatWat(overview.data.provenance.init_time)}
                </span>
                <span>·</span>
                <span>{horizonBadge} horizon</span>
              </>
            ) : (
              <span>Loading latest published run…</span>
            )}
          </div>
        </div>

        <div className="card card--accent hero__panel" aria-label="National snapshot">
          <div className="card__head">
            <div>
              <p className="eyebrow">National snapshot</p>
              <h2 className="card__title">
                {current ? `Lead 0 h · valid ${formatWat(current.valid_time)}` : "Loading…"}
              </h2>
            </div>
            <span className="pill">Forecast, not observed</span>
          </div>
          {overview.loading && !overview.data ? (
            <LoadingBlock label="Loading national snapshot…" />
          ) : overview.error && !overview.data ? (
            <ErrorBlock
              message={overview.error.message}
              onRetry={overview.retry}
              title="Could not load the national snapshot"
            />
          ) : current ? (
            <>
              <div className="grid grid--2">
                <div className="stat">
                  <span className="stat__label">Mean 2 m temperature</span>
                  <span className="stat__value">
                    {formatNumber(current.temperature_mean, 1)}
                    <small>°C</small>
                  </span>
                  <span className="stat__sub">
                    Range {formatNumber(current.temperature_min, 1)}–
                    {formatNumber(current.temperature_max, 1)} °C
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Mean relative humidity</span>
                  <span className="stat__value">
                    {formatNumber(current.relative_humidity_mean, 0)}
                    <small>%</small>
                  </span>
                  <span className="stat__sub">2 m level</span>
                </div>
                <div className="stat">
                  <span className="stat__label">Mean 10 m wind</span>
                  <span className="stat__value">
                    {formatNumber(windKmh(current.wind_speed_mean), 1)}
                    <small>km/h</small>
                  </span>
                  <span className="stat__sub">
                    {formatNumber(current.wind_speed_mean, 1)} m/s (model unit)
                  </span>
                </div>
                <div className="stat">
                  <span className="stat__label">Peak 3 h rainfall</span>
                  <span className="stat__value">
                    {firstRain ? formatNumber(firstRain.precipitation_3h_max, 1) : "—"}
                    <small>mm</small>
                  </span>
                  <span className="stat__sub">
                    {firstRain
                      ? `3 h ending ${formatWatTime(firstRain.valid_time)} · max grid point`
                      : "No 3 h accumulation frame yet"}
                  </span>
                </div>
              </div>
              <p className="card__note">
                Land-area statistics from model grid points inside Nigeria ({current.valid_points} of{" "}
                {current.total_points} points valid at lead 0 h). These are numerical weather
                prediction values, not station observations or official warnings.
              </p>
            </>
          ) : null}
        </div>
      </section>

      <div className="section-head">
        <div>
          <h2 className="section-title">National outlook — next {horizon}</h2>
          <p className="section-sub">
            Land-area mean conditions from the latest published run of each model. Map frames
            follow each model&apos;s native schedule ({frameCadenceText}); local times are West
            Africa Time (WAT, UTC+1).
          </p>
        </div>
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
      </div>

      {overview.error && overview.data ? (
        <ErrorBlock
          title="Refresh failed"
          message={`${overview.error.message} Showing the last successful response.`}
          onRetry={overview.retry}
        />
      ) : null}

      {overview.loading && !overview.data ? (
        <div className="card loading-reserve">
          <LoadingBlock label="Loading national outlook…" />
        </div>
      ) : null}

      {overview.error && !overview.data ? (
        <ErrorBlock
          title="National outlook unavailable"
          message={overview.error.message}
          onRetry={overview.retry}
        />
      ) : null}

      {overview.data ? (
        <>
          {overview.data.provenance.freshness.status !== "current" ? (
            <StaleNotice
              status={overview.data.provenance.freshness.status}
              label={overview.data.provenance.freshness.label}
            />
          ) : null}

          {national.length === 0 ? (
            <EmptyBlock
              title="No national series"
              message="This run does not contain a national summary."
            />
          ) : (
            <div className="grid grid--forecast">
              <div className="stack">
                <section className="card" aria-label="National trend chart">
                  <div className="card__head">
                    <div>
                      <h3 className="card__title">National trend — mean temperature and peak 3 h rainfall</h3>
                      <p className="card__note">
                        Hover or focus the chart for values; the same data is available in the table
                        below. Missing values are gaps, never zero.
                      </p>
                    </div>
                    <span className="pill">
                      {overview.data.provenance.model_name ?? modelLabel} ·{" "}
                      {frameCadenceShort}
                    </span>
                  </div>
                  <Chart
                    option={nationalOption}
                    height={300}
                    ariaLabel={`Chart of national mean 2 m temperature and maximum 3-hour rainfall over the next ${horizon} for ${modelLabel}. Values in the accessible table below.`}
                  />
                  <details className="data-details">
                    <summary>National series table (accessible alternative)</summary>
                    <p className="data-details__note">
                      Native map frames ({frameCadenceText}). Wind speed converted from the model
                      unit (m/s) to km/h. 3-hour rainfall is unavailable at ECMWF 6-hourly late
                      frames and at lead 0 h; those values remain missing.
                    </p>
                    <div
                      className="table-wrap"
                      role="region"
                      aria-label={`National land-area statistics, ${modelLabel}, valid times in WAT`}
                      tabIndex={0}
                    >
                      <table className="data-table">
                        <caption>
                          National land-area statistics, {modelLabel}, valid times in WAT
                        </caption>
                        <thead>
                          <tr>
                            <th scope="col">Valid (WAT)</th>
                            <th scope="col">Lead</th>
                            <th scope="col">Mean temp</th>
                            <th scope="col">Min–max</th>
                            <th scope="col">Mean RH</th>
                            <th scope="col">Mean wind</th>
                            <th scope="col">Max 3 h rain</th>
                            <th scope="col">Points</th>
                          </tr>
                        </thead>
                        <tbody>
                          {national.map((point) => (
                            <tr key={point.valid_time}>
                              <th scope="row">{formatWat(point.valid_time)}</th>
                              <td>{point.lead_hours} h</td>
                              <td>{formatNumber(point.temperature_mean, 1)} °C</td>
                              <td>
                                {formatNumber(point.temperature_min, 1)}–
                                {formatNumber(point.temperature_max, 1)} °C
                              </td>
                              <td>{formatNumber(point.relative_humidity_mean, 1)} %</td>
                              <td>{formatNumber(windKmh(point.wind_speed_mean), 1)} km/h</td>
                              <td className={point.precipitation_3h_max === null ? "is-missing" : undefined}>
                                {point.precipitation_3h_max === null
                                  ? "No data"
                                  : `${formatNumber(point.precipitation_3h_max, 2)} mm`}
                              </td>
                              <td>
                                {point.valid_points}/{point.total_points}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </details>
                </section>

                <section className="card" aria-label="Temperature map preview">
                  <div className="card__head">
                    <div>
                      <h3 className="card__title">2 m temperature — national preview</h3>
                      <p className="card__note">
                        {preview.data
                          ? `Lead ${preview.data.lead_hours} h · valid ${formatWat(preview.data.valid_time)} · ${preview.data.provenance.model_name ?? modelLabel}`
                          : "Loading temperature field…"}
                      </p>
                    </div>
                    <Link href="/maps" className="btn btn--ghost btn--sm">
                      Open full map →
                    </Link>
                  </div>
                  {preview.error && !preview.data ? (
                    <ErrorBlock
                      title="Map preview unavailable"
                      message={preview.error.message}
                      onRetry={preview.retry}
                    />
                  ) : (
                    <WeatherMap
                      field={preview.data}
                      layer={tempLayer}
                      size="preview"
                      loading={preview.loading && !preview.data}
                      selectedLocation={location}
                      ariaLabel={`Preview map of 2 metre temperature across Nigeria at lead 0 hours from ${modelLabel}, valid ${preview.data ? formatWat(preview.data.valid_time) : "soon"}.`}
                      attribution={
                        model === "ecmwf"
                          ? "Boundaries: Natural Earth (simplified). Forecast: ECMWF open data (CC BY 4.0)."
                          : "Boundaries: Natural Earth (simplified). Forecast: NOAA GFS via NOMADS (public domain)."
                      }
                    />
                  )}
                  {tempLayer ? (
                    <div style={{ marginTop: 12 }}>
                      <Legend layer={tempLayer} mode={mode} />
                    </div>
                  ) : null}
                </section>
              </div>

              <aside className="rail" aria-label="Data provenance and notes">
                <ProvenanceCard provenance={overview.data.provenance} mode={mode} />
                <section className="card stack stack--sm">
                  <h3 className="card__title">What this is — and is not</h3>
                  <ul className="note-list">
                    <li>
                      <strong>Model forecast, not observation.</strong> Values come from numerical
                      weather prediction models, not weather stations, radar or satellite.
                    </li>
                    <li>
                      <strong>Not official warnings.</strong> For official alerts and advisories,
                      consult the Nigerian Meteorological Agency (NiMet).
                    </li>
                    <li>
                      <strong>Independent.</strong> NWI is not affiliated with or endorsed by NiMet,
                      NOAA, ECMWF or any data provider.
                    </li>
                    <li>
                      <strong>Resolution-limited.</strong> The 0.25° grid (~28 km) cannot resolve
                      local microclimates, convective timing or street-level conditions.
                    </li>
                  </ul>
                </section>
                <section className="card stack stack--sm">
                  <h3 className="card__title">Quick links</h3>
                  <div className="row">
                    <Link href="/forecast" className="btn btn--secondary btn--sm">
                      Location forecast
                    </Link>
                    <Link href="/models" className="btn btn--secondary btn--sm">
                      Model comparison
                    </Link>
                    <Link href="/data" className="btn btn--secondary btn--sm">
                      Data &amp; methodology
                    </Link>
                  </div>
                </section>
              </aside>
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}
