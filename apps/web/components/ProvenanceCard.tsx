"use client";

import { formatWat, formatUtc } from "@/lib/format";
import type { RunInfo } from "@/lib/types";

import { FreshnessBadge } from "./StatusBadge";

export function ProvenanceCard({
  provenance,
  mode,
  title,
}: {
  provenance: RunInfo;
  mode: "public" | "professional";
  title?: string;
}) {
  const f = provenance.freshness;
  const isPro = mode === "professional";
  const nativeHours = provenance.native_step_hours?.length ?? null;
  const frameHours = provenance.frame_lead_hours?.length ?? null;
  const cadence =
    provenance.native_interval_hours === 1
      ? "1-hour steps (hourly)"
      : provenance.native_interval_hours === 3
        ? "3-hour steps (3-hourly)"
        : provenance.native_interval_hours
          ? `${provenance.native_interval_hours}-hour steps`
          : "—";

  return (
    <section className="card provenance-card" aria-label={title ?? "Forecast provenance"}>
      <div className="card__head">
        <div>
          <p className="eyebrow">{title ?? "Provenance"}</p>
          <h2 className="card__title">{provenance.model_name ?? provenance.model_id.toUpperCase()}</h2>
        </div>
        <FreshnessBadge freshness={f} />
      </div>
      <p className="provenance-card__run">
        <span className="mono">{provenance.run_id}</span>
        <span className={`pill pill--${f.status === "current" ? "ok" : f.status === "delayed" ? "warn" : "bad"}`}>
          {f.status === "current" ? "Current data" : f.status === "delayed" ? "Delayed data" : "Stale data"}
        </span>
      </p>
      <dl className="kv">
        <div>
          <dt>Initialised</dt>
          <dd>
            {formatWat(provenance.init_time, { withYear: true })}
            <span className="kv__sub">{formatUtc(provenance.init_time)}</span>
          </dd>
        </div>
        <div>
          <dt>Published</dt>
          <dd>
            {provenance.published_at ? formatWat(provenance.published_at, { withYear: true }) : "—"}
            {provenance.published_at ? (
              <span className="kv__sub">{formatUtc(provenance.published_at)}</span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Forecast horizon</dt>
          <dd>
            {provenance.lead_hours !== null ? `${provenance.lead_hours} hours` : "—"}
            {provenance.valid_from && provenance.valid_to ? (
              <span className="kv__sub">
                {formatWat(provenance.valid_from)} → {formatWat(provenance.valid_to)}
              </span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Native cadence</dt>
          <dd>{cadence}</dd>
        </div>
        <div>
          <dt>Freshness age</dt>
          <dd>
            {f.age_hours.toFixed(1)} h since initialisation
            <span className="kv__sub">
              Current ≤ {f.fresh_after_hours} h · Delayed ≤ {f.delayed_after_hours} h
            </span>
          </dd>
        </div>
        {provenance.attribution ? (
          <div>
            <dt>Attribution</dt>
            <dd>{provenance.attribution}</dd>
          </div>
        ) : null}
        {provenance.licence ? (
          <div>
            <dt>Licence</dt>
            <dd>{provenance.licence}</dd>
          </div>
        ) : null}
        {isPro ? (
          <>
            <div>
              <dt>Status</dt>
              <dd>
                {provenance.status}
                {provenance.is_latest_published === false ? " (not the latest published run)" : ""}
              </dd>
            </div>
            <div>
              <dt>Processing version</dt>
              <dd>{provenance.processing_version}</dd>
            </div>
            {provenance.grid ? (
              <div>
                <dt>Grid</dt>
                <dd>
                  {provenance.grid.nx} × {provenance.grid.ny} points, {provenance.grid.resolution_deg}°
                  <span className="kv__sub">
                    {provenance.grid.lat_min}°–{provenance.grid.lat_max}°N, {provenance.grid.lon_min}°–
                    {provenance.grid.lon_max}°E
                  </span>
                </dd>
              </div>
            ) : null}
            <div>
              <dt>Native / map steps</dt>
              <dd>
                {nativeHours ?? "—"} native steps · {frameHours ?? "—"} map frames
                {provenance.frame_step_hours ? ` (every ${provenance.frame_step_hours} h)` : ""}
              </dd>
            </div>
            {provenance.source_variables ? (
              <div>
                <dt>Source variables</dt>
                <dd>{provenance.source_variables}</dd>
              </div>
            ) : null}
            {provenance.terms_url ? (
              <div>
                <dt>Terms</dt>
                <dd>
                  <a href={provenance.terms_url} target="_blank" rel="noreferrer">
                    Provider terms of use
                  </a>
                </dd>
              </div>
            ) : null}
          </>
        ) : null}
      </dl>
      {f.status !== "current" ? (
        <p className={`callout callout--${f.status === "stale" ? "danger" : "warn"}`}>
          {f.status === "stale" ? "Stale run: " : "Delayed run: "}
          {f.label}. A newer cycle may not be available yet; this run is shown with its age clearly
          labelled.
        </p>
      ) : null}
      <p className="provenance-card__disclaimer">
        {provenance.forecast_disclaimer ??
          "Numerical weather prediction model output, not observations and not official warnings."}
      </p>
    </section>
  );
}
