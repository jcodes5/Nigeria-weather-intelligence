"use client";

import Link from "next/link";

import { EmptyBlock, ErrorBlock, LoadingBlock } from "@/components/Feedback";
import { useApp } from "@/components/Providers";
import { FreshnessBadge, StatusPill } from "@/components/StatusBadge";
import { useApi } from "@/lib/api";
import {
  cadenceSegmentsLabel,
  cadenceShortLabel,
} from "@/lib/cadence";
import { formatWat, formatUtc } from "@/lib/format";
import type {
  CompareResponse,
  ModelsResponse,
  RunsResponse,
} from "@/lib/types";

const MODEL_LABELS: Record<string, string> = {
  gfs: "NOAA GFS",
  ecmwf: "ECMWF IFS",
};

export default function ModelsPage() {
  const { mode } = useApp();
  const models = useApi<ModelsResponse>("/models");
  const runs = useApi<RunsResponse>("/models/runs?limit=30");
  const compare = useApi<CompareResponse>("/models/compare");

  const compareModels = compare.data?.models ?? [];
  const commonFrameTimes = compare.data?.common_frame_valid_times ?? [];
  const leadRows = commonFrameTimes.slice(0, 12);

  return (
    <div className="container page">
      <div className="page-head">
        <span className="eyebrow">Numerical weather prediction · provenance first</span>
        <h1 className="page-title">Models &amp; runs</h1>
        <p className="lead">
          NWI publishes two independent global models: NOAA&apos;s Global Forecast System (GFS) and
          the European Centre for Medium-Range Weather Forecasts (ECMWF) IFS open data. Each run is
          validated, processed and labelled with its initialisation time, native cadence, licence
          and freshness. Neither model is &ldquo;the truth&rdquo; — they are complementary guidance.
        </p>
      </div>

      {models.loading && !models.data ? (
        <div className="card loading-reserve">
          <LoadingBlock label="Loading model catalog…" />
        </div>
      ) : null}
      {models.error && !models.data ? (
        <ErrorBlock
          title="Model catalog unavailable"
          message={models.error.message}
          onRetry={models.retry}
        />
      ) : null}

      {models.data ? (
        <>
          {models.data.models.every((m) => !m.available) ? (
            <EmptyBlock
              title="No published forecast runs yet"
              message="Run the ingestion and processing pipeline to publish a validated forecast cycle before using the map and forecast pages."
            />
          ) : null}

          <div className="grid grid--2">
            {models.data.models.map((m) => (
              <article key={m.id} className="card model-card" aria-label={`${m.name} model details`}>
                <div className="model-card__top">
                  <div>
                    <h2 className="model-card__name">{m.name}</h2>
                    <p className="model-card__provider">
                      {m.provider} · {m.long_name}
                    </p>
                  </div>
                  <div className="row">
                    <span className={`pill ${m.available ? "pill--ok" : "pill--muted"}`}>
                      {m.available ? "Available" : "Not published"}
                    </span>
                    {m.latest_run ? <FreshnessBadge freshness={m.latest_run.freshness} /> : null}
                  </div>
                </div>

                <div className="tag-list">
                  <span className="tag">{m.resolution_deg}° regular lat/lon grid</span>
                  <span className="tag">
                    Cycles {m.cycle_hours_utc.map((h) => `${String(h).padStart(2, "0")}Z`).join(" / ")}
                  </span>
                  <span className="tag">
                    {cadenceSegmentsLabel(
                      m.latest_run?.native_cadence_segments,
                      m.latest_run?.native_interval_hours ?? null,
                    )}
                  </span>
                  <span className="tag">
                    {cadenceShortLabel(
                      m.latest_run?.frame_cadence_segments,
                      m.latest_run?.frame_step_hours ?? 3,
                    )}{" "}
                    map frames
                  </span>
                  <span className="tag">{m.licence}</span>
                </div>

                {m.latest_run ? (
                  <dl className="kv">
                    <div>
                      <dt>Latest published run</dt>
                      <dd>
                        <span className="mono">{m.latest_run.run_id}</span>
                        <span className="kv__sub">
                          Initialised {formatWat(m.latest_run.init_time, { withYear: true })} (
                          {formatUtc(m.latest_run.init_time)})
                        </span>
                      </dd>
                    </div>
                    <div>
                      <dt>Published</dt>
                      <dd>
                        {m.latest_run.published_at
                          ? `${formatWat(m.latest_run.published_at, { withYear: true })} (${formatUtc(m.latest_run.published_at)})`
                          : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt>Forecast horizon</dt>
                      <dd>
                        {m.latest_run.lead_hours ?? "—"} hours ·{" "}
                        {m.latest_run.native_step_hours?.length ?? 0} native steps ·{" "}
                        {m.latest_run.frame_lead_hours?.length ?? 0} map frames
                        {m.latest_run.valid_from && m.latest_run.valid_to ? (
                          <span className="kv__sub">
                            Valid {formatWat(m.latest_run.valid_from)} →{" "}
                            {formatWat(m.latest_run.valid_to)}
                          </span>
                        ) : null}
                      </dd>
                    </div>
                    {mode === "professional" && m.latest_run.grid ? (
                      <div>
                        <dt>Nigeria subset grid</dt>
                        <dd>
                          {m.latest_run.grid.nx} × {m.latest_run.grid.ny} points,{" "}
                          {m.latest_run.grid.resolution_deg}° · lat {m.latest_run.grid.lat_min}–
                          {m.latest_run.grid.lat_max}°N, lon {m.latest_run.grid.lon_min}–
                          {m.latest_run.grid.lon_max}°E
                        </dd>
                      </div>
                    ) : null}
                  </dl>
                ) : (
                  <p className="callout callout--info">
                    No validated run has been published for this model yet. The pipeline will publish
                    the next available cycle once GRIB validation passes.
                  </p>
                )}

                <div className="stack stack--sm">
                  <p className="card__note">
                    <strong>Attribution:</strong> {m.attribution}
                  </p>
                  {m.source_variables ? (
                    <p className="card__note">
                      <strong>Source variables:</strong> {m.source_variables}
                    </p>
                  ) : null}
                  {m.notes ? <p className="card__note">{m.notes}</p> : null}
                  <div className="row">
                    <a
                      href={m.terms_url}
                      className="btn btn--ghost btn--sm"
                      target="_blank"
                      rel="noreferrer"
                    >
                      Provider terms of use ↗
                    </a>
                    <a
                      href={m.access_url}
                      className="btn btn--ghost btn--sm"
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open data portal ↗
                    </a>
                  </div>
                </div>
              </article>
            ))}
          </div>

          <section className="card" aria-label="Model comparison overview">
            <div className="card__head">
              <div>
                <h2 className="card__title">Side-by-side comparability</h2>
                <p className="card__note">
                  Comparison uses the latest published run of each model on their common native
                  map-frame valid times and identical 0.25° Nigeria grid.
                </p>
              </div>
              <div className="row">
                {compare.data ? (
                  <span className={`pill ${compare.data.compatible ? "pill--ok" : "pill--warn"}`}>
                    {compare.data.compatible ? "Comparable" : "Not comparable"}
                  </span>
                ) : null}
                <Link href="/maps?model=compare" className="btn btn--primary btn--sm">
                  Open comparison map →
                </Link>
              </div>
            </div>

            {compare.loading && !compare.data ? (
              <LoadingBlock label="Checking comparability…" />
            ) : null}
            {compare.error && !compare.data ? (
              <ErrorBlock
                title="Comparability check unavailable"
                message={compare.error.message}
                onRetry={compare.retry}
              />
            ) : null}
            {compare.data ? (
              <div className="stack">
                <p className="card__note">{compare.data.comparison_note}</p>
                <div className="grid grid--4">
                  <div className="stat">
                    <span className="stat__label">Common map frames</span>
                    <span className="stat__value">{compare.data.common_frame_valid_time_count}</span>
                    <span className="stat__sub">
                      {compare.data.common_valid_time_count} common native valid times
                    </span>
                  </div>
                  {compareModels.map((m) => (
                    <div className="stat" key={m.model_id}>
                      <span className="stat__label">{m.name}</span>
                      <span className="stat__value" style={{ fontSize: 18 }}>
                        {formatWat(m.init_time)}
                      </span>
                      <span className="stat__sub">
                        <span className="mono">{m.run_id}</span> ·{" "}
                        {cadenceSegmentsLabel(
                          m.native_cadence_segments,
                          m.native_interval_hours,
                        )}{" "}
                        · {m.frame_lead_hours.length} frames
                      </span>
                    </div>
                  ))}
                </div>

                {compare.data.compatible && leadRows.length > 0 ? (
                  <details className="data-details">
                    <summary>Lead times for each common valid time (first {leadRows.length})</summary>
                    <p className="data-details__note">
                      The same valid time has different lead times when runs are initialised at
                      different hours. Comparison is always on valid time, never on lead time.
                    </p>
                    <div
                      className="table-wrap"
                      role="region"
                      aria-label="Common map-frame valid times and model lead times"
                      tabIndex={0}
                    >
                      <table className="data-table">
                        <caption>Common map-frame valid times and model lead times</caption>
                        <thead>
                          <tr>
                            <th scope="col">Valid time (WAT)</th>
                            <th scope="col">Valid time (UTC)</th>
                            {compareModels.map((m) => (
                              <th scope="col" key={m.model_id}>
                                {m.name} lead
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {leadRows.map((time) => (
                            <tr key={time}>
                              <th scope="row">{formatWat(time)}</th>
                              <td>{formatUtc(time, { withYear: false })}</td>
                              {compareModels.map((m) => (
                                <td key={m.model_id}>
                                  {compare.data?.lead_hours_by_common_frame?.[time]?.[m.model_id] ?? "—"} h
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </details>
                ) : null}
              </div>
            ) : null}
          </section>

          <section className="card" aria-label="Run history">
            <div className="card__head">
              <div>
                <h2 className="card__title">Recent runs</h2>
                <p className="card__note">
                  Newest first. Only the latest published run per model is served when no run is
                  specified; superseded runs remain readable by explicit <span className="mono">run_id</span>{" "}
                  on the API. Failed or partial runs are never served as forecasts.
                </p>
              </div>
            </div>
            {runs.loading && !runs.data ? (
              <LoadingBlock label="Loading run history…" />
            ) : null}
            {runs.error && !runs.data ? (
              <ErrorBlock
                title="Run history unavailable"
                message={runs.error.message}
                onRetry={runs.retry}
              />
            ) : null}
            {runs.data ? (
              runs.data.runs.length === 0 ? (
                <EmptyBlock
                  title="No runs recorded"
                  message="No ingestion attempts have been recorded yet."
                />
              ) : (
                <div
                  className="table-wrap"
                  role="region"
                  aria-label="Recent ingestion and processing runs (all statuses)"
                  tabIndex={0}
                >
                  <table className="data-table">
                    <caption>Recent ingestion and processing runs (all statuses)</caption>
                    <thead>
                      <tr>
                        <th scope="col">Run ID</th>
                        <th scope="col">Model</th>
                        <th scope="col">Initialised (WAT)</th>
                        <th scope="col">Published (WAT)</th>
                        <th scope="col">Horizon</th>
                        <th scope="col">Native steps</th>
                        <th scope="col">Status</th>
                        <th scope="col">Freshness</th>
                      </tr>
                    </thead>
                    <tbody>
                      {runs.data.runs.map((run) => (
                        <tr key={run.run_id}>
                          <th scope="row" className="mono">
                            {run.run_id}
                          </th>
                          <td>{run.model_name ?? MODEL_LABELS[run.model_id] ?? run.model_id}</td>
                          <td>{formatWat(run.init_time, { withYear: true })}</td>
                          <td>{run.published_at ? formatWat(run.published_at, { withYear: true }) : "—"}</td>
                          <td>{run.lead_hours !== null ? `${run.lead_hours} h` : "—"}</td>
                          <td>{run.native_step_hours?.length ?? "—"}</td>
                          <td>
                            <StatusPill status={run.status} />
                          </td>
                          <td>
                            <FreshnessBadge freshness={run.freshness} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )
            ) : null}
          </section>
        </>
      ) : null}
    </div>
  );
}
