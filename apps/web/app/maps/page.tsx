"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { EmptyBlock, ErrorBlock, LoadingBlock, StaleNotice } from "@/components/Feedback";
import { Legend } from "@/components/Legend";
import { MajorCitiesTable } from "@/components/MajorCitiesTable";
import { ProvenanceCard } from "@/components/ProvenanceCard";
import { useApp } from "@/components/Providers";
import { FreshnessBadge } from "@/components/StatusBadge";
import { WeatherMap, type WeatherField } from "@/components/WeatherMap";
import { useApi } from "@/lib/api";
import {
  cadenceDescription,
  cadenceShortLabel,
} from "@/lib/cadence";
import { formatUtc, formatWat, formatWatTime } from "@/lib/format";
import { usePrefersReducedMotion } from "@/lib/usePrefersReducedMotion";
import type {
  CompareFieldResponse,
  CompareResponse,
  FramesResponse,
  LayersResponse,
  MapFieldResponse,
} from "@/lib/types";

type ModelChoice = "gfs" | "ecmwf" | "compare";
type SingleModel = "gfs" | "ecmwf";

const MODEL_OPTIONS: { id: ModelChoice; label: string }[] = [
  { id: "gfs", label: "NOAA GFS" },
  { id: "ecmwf", label: "ECMWF IFS" },
  { id: "compare", label: "Compare" },
];

const LAYER_ORDER = [
  "temperature_2m",
  "precipitation_3h",
  "wind_speed_10m",
  "relative_humidity_2m",
];

const LAYER_FALLBACK_LABELS: Record<string, string> = {
  temperature_2m: "Temperature",
  precipitation_3h: "Rainfall (3 h)",
  wind_speed_10m: "Wind",
  relative_humidity_2m: "Humidity",
};

const MODEL_LABELS: Record<string, string> = {
  gfs: "NOAA GFS",
  ecmwf: "ECMWF IFS",
};

function isModelChoice(value: string | null): value is ModelChoice {
  return value === "gfs" || value === "ecmwf" || value === "compare";
}

function attributionFor(model: SingleModel): string {
  return model === "ecmwf"
    ? "Boundaries: Natural Earth (simplified). Forecast: ECMWF open data (CC BY 4.0)."
    : "Boundaries: Natural Earth (simplified). Forecast: NOAA GFS via NOMADS (public domain).";
}

export default function MapsPage() {
  const { mode, location, setLocation } = useApp();
  const reducedMotion = usePrefersReducedMotion();
  const [model, setModel] = useState<ModelChoice>("gfs");
  const [layerId, setLayerId] = useState<string>("temperature_2m");
  const [frameIndex, setFrameIndex] = useState(0);
  const [compareIndex, setCompareIndex] = useState(0);
  const [opacity, setOpacity] = useState(0.78);
  const [showWind, setShowWind] = useState(true);
  const [playing, setPlaying] = useState(false);

  // Optional deep links: /maps?model=compare&layer=precipitation_3h
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const m = params.get("model");
    if (isModelChoice(m)) setModel(m);
    const l = params.get("layer");
    if (l && LAYER_ORDER.includes(l)) setLayerId(l);
  }, []);

  const layerMetaRes = useApi<LayersResponse>("/maps/layers");

  const frames = useApi<FramesResponse>(model !== "compare" ? `/maps/frames?model=${model}` : null);
  const compare = useApi<CompareResponse>(model === "compare" ? "/models/compare" : null);

  const singleFrames = frames.data?.frames ?? [];
  const safeFrameIndex = singleFrames.length
    ? Math.min(frameIndex, singleFrames.length - 1)
    : 0;
  const currentFrame = singleFrames[safeFrameIndex] ?? null;

  const singleField = useApi<MapFieldResponse>(
    model !== "compare" && currentFrame
      ? `/maps/field?model=${model}&layer=${layerId}&lead_hours=${currentFrame.lead_hours}`
      : null,
  );

  const compareTimes = compare.data?.common_frame_valid_times ?? [];
  const safeCompareIndex = compareTimes.length
    ? Math.min(compareIndex, compareTimes.length - 1)
    : 0;
  const compareValidTime = compareTimes[safeCompareIndex] ?? null;

  const compareField = useApi<CompareFieldResponse>(
    model === "compare" && compare.data?.compatible && compareValidTime
      ? `/models/compare/field?parameter=${layerId}&valid_time=${encodeURIComponent(compareValidTime)}`
      : null,
  );

  const layers = useMemo(() => {
    const fromApi = layerMetaRes.data?.layers ?? [];
    const byId = new Map(fromApi.map((l) => [l.id, l]));
    return LAYER_ORDER.map((id) => byId.get(id)).filter(
      (l): l is NonNullable<typeof l> => Boolean(l),
    );
  }, [layerMetaRes.data]);

  const layerMeta =
    layers.find((l) => l.id === layerId) ??
    (model === "compare" ? compareField.data?.parameter ?? null : null) ??
    null;

  const totalFrames = model === "compare" ? compareTimes.length : singleFrames.length;
  const activeIndex = model === "compare" ? safeCompareIndex : safeFrameIndex;

  const setActiveIndex = useCallback(
    (index: number) => {
      if (model === "compare") {
        setCompareIndex(Math.max(0, Math.min(index, Math.max(0, compareTimes.length - 1))));
      } else {
        setFrameIndex(Math.max(0, Math.min(index, Math.max(0, singleFrames.length - 1))));
      }
    },
    [model, compareTimes.length, singleFrames.length],
  );

  // Playback: disabled automatically when the user prefers reduced motion.
  useEffect(() => {
    if (reducedMotion) {
      setPlaying(false);
      return;
    }
    if (!playing || totalFrames <= 1) return;
    const id = window.setInterval(() => {
      setActiveIndex((activeIndex + 1) % totalFrames);
    }, 1000);
    return () => window.clearInterval(id);
  }, [playing, reducedMotion, totalFrames, activeIndex, setActiveIndex]);

  useEffect(() => {
    setPlaying(false);
  }, [model, layerId]);

  const changeModel = (next: ModelChoice) => {
    if (next === model) return;
    setPlaying(false);
    setModel(next);
    setFrameIndex(0);
    setCompareIndex(0);
  };

  const handlePick = (lat: number, lon: number) => {
    const grid =
      model === "compare" ? compareField.data?.grid ?? compare.data?.grid : singleField.data?.grid;
    if (grid) {
      const inBounds =
        lat >= grid.lat_min &&
        lat <= grid.lat_max &&
        lon >= grid.lon_min &&
        lon <= grid.lon_max;
      if (!inBounds) return;
    }
    setLocation({
      id: null,
      name: "Map point",
      display_name: `Map point (${lat.toFixed(2)}°, ${lon.toFixed(2)}°)`,
      lat,
      lon,
      kind: "point",
      state_name: null,
    });
  };

  // Current frame metadata (single or compare).
  const validTime = model === "compare" ? compareValidTime : currentFrame?.valid_time ?? null;
  const leadsByModel: Record<string, number> = useMemo(() => {
    if (model !== "compare" || !compare.data || !compareValidTime) return {};
    return compare.data.lead_hours_by_common_frame?.[compareValidTime] ?? {};
  }, [model, compare.data, compareValidTime]);

  const provenanceSingle = singleField.data?.provenance ?? frames.data?.provenance ?? null;
  const singleFreshness = provenanceSingle?.freshness;

  const singleLoading = frames.loading;
  const compareLoading = compare.loading;
  const topError = model === "compare" ? compare.error && !compare.data ? compare.error : null : frames.error && !frames.data ? frames.error : null;
  const fieldError = model === "compare" ? compareField.error && !compareField.data ? compareField.error : null : singleField.error && !singleField.data ? singleField.error : null;

  const missingTicks = useMemo(() => {
    if (model === "compare") return new Set<number>();
    const missing = new Set<number>();
    singleFrames.forEach((frame, index) => {
      if (frame.missing_layers.includes(layerId)) missing.add(index);
    });
    return missing;
  }, [model, singleFrames, layerId]);

  const availability = frames.data?.layer_availability?.[layerId];
  const availCount = availability?.available_frame_lead_hours.length ?? 0;
  const frameCadenceSegments =
    frames.data?.frame_cadence_segments ?? provenanceSingle?.frame_cadence_segments ?? null;
  const frameCadenceFallback =
    frames.data?.frame_step_hours ?? provenanceSingle?.frame_step_hours ?? 3;
  const frameCadenceText = cadenceDescription(frameCadenceSegments, frameCadenceFallback);
  const frameCadenceShort = cadenceShortLabel(frameCadenceSegments, frameCadenceFallback);
  const lastFrameLead =
    singleFrames.length > 0 ? singleFrames[singleFrames.length - 1].lead_hours : null;
  const layerTitle = layerMeta?.display_name ?? LAYER_FALLBACK_LABELS[layerId] ?? layerId;
  const windLayer = layerId === "wind_speed_10m" && Boolean(layerMeta?.companion);

  const singleFieldForTable = singleField.data ?? null;
  // Compare API places the shared grid at response level; attach it to each
  // model's field so maps and tables can consume fields uniformly.
  const compareEntries = useMemo(() => {
    const resp = compareField.data;
    if (!resp) return { gfs: null, ecmwf: null } as Record<
      "gfs" | "ecmwf",
      (CompareFieldResponse["models"][string] & {
        grid: CompareFieldResponse["grid"];
        nx: number;
        ny: number;
      }) | null
    >;
    const wrap = (mid: "gfs" | "ecmwf") => {
      const entry = resp.models[mid];
      if (!entry) return null;
      return { ...entry, grid: resp.grid, nx: resp.nx, ny: resp.ny };
    };
    return { gfs: wrap("gfs"), ecmwf: wrap("ecmwf") };
  }, [compareField.data]);

  const compareColumns = useMemo(() => {
    if (model !== "compare" || !compareField.data) return [];
    return (["gfs", "ecmwf"] as const).map((mid) => ({
      key: mid,
      label: MODEL_LABELS[mid] ?? mid.toUpperCase(),
      field: compareEntries[mid],
    }));
  }, [model, compareField.data, compareEntries]);

  const compareModels = compare.data?.models ?? [];

  return (
    <div className="container page">
      <div className="page-head">
        <span className="eyebrow">Interactive forecast maps · native-cadence frames</span>
        <h1 className="page-title">Maps</h1>
        <p className="lead">
          Explore temperature, rainfall, wind and humidity across Nigeria from NOAA GFS and ECMWF
          IFS over the published forecast horizon (up to 7 days). Scrub or play the timeline, switch
          layers, or compare both models on the same valid times. Every frame is labelled with lead
          time, valid time and provenance.
        </p>
      </div>

      <section className="card controls" aria-label="Map controls">
        <div className="controls__row">
          <div className="controls__group">
            <span className="controls__label" id="model-label">
              Model
            </span>
            <div className="segmented" role="group" aria-labelledby="model-label">
              {MODEL_OPTIONS.map((option) => (
                <button
                  key={option.id}
                  type="button"
                  className={`segmented__btn${model === option.id ? " segmented__btn--active" : ""}`}
                  aria-pressed={model === option.id}
                  onClick={() => changeModel(option.id)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>

          <div className="controls__group">
            <span className="controls__label" id="layer-label">
              Layer
            </span>
            <div className="segmented segmented--wrap" role="group" aria-labelledby="layer-label">
              {LAYER_ORDER.map((id) => {
                const meta = layers.find((l) => l.id === id);
                return (
                  <button
                    key={id}
                    type="button"
                    className={`segmented__btn${layerId === id ? " segmented__btn--active" : ""}`}
                    aria-pressed={layerId === id}
                    onClick={() => setLayerId(id)}
                  >
                    {meta?.short_name ?? LAYER_FALLBACK_LABELS[id] ?? id}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="controls__spacer" />

          <div className="controls__group">
            <span className="controls__label">Display</span>
            <div className="row">
              {layerId === "wind_speed_10m" ? (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={showWind}
                    onChange={(e) => setShowWind(e.target.checked)}
                  />
                  Wind flow arrows
                </label>
              ) : (
                <span className="card__note">Flow arrows are shown on the wind layer.</span>
              )}
              <label className="opacity-control">
                <span>Opacity</span>
                <input
                  type="range"
                  className="range"
                  min={0.3}
                  max={1}
                  step={0.02}
                  value={opacity}
                  aria-label="Layer opacity"
                  onChange={(e) => setOpacity(Number(e.target.value))}
                />
              </label>
            </div>
          </div>
        </div>

        {/* Timeline */}
        {model !== "compare" && singleFrames.length > 0 ? (
          <div className="timeline" role="group" aria-label="Forecast timeline">
            <div className="timeline__top">
              <div className="timeline__buttons">
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Previous frame"
                  disabled={safeFrameIndex <= 0}
                  onClick={() => setActiveIndex(safeFrameIndex - 1)}
                >
                  ◀
                </button>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  aria-pressed={playing}
                  disabled={reducedMotion || totalFrames <= 1}
                  onClick={() => setPlaying((p) => !p)}
                  title={
                    reducedMotion
                      ? "Animation disabled because your system requests reduced motion"
                      : undefined
                  }
                >
                  {playing ? "❚❚ Pause" : "▶ Play"}
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Next frame"
                  disabled={safeFrameIndex >= totalFrames - 1}
                  onClick={() => setActiveIndex(safeFrameIndex + 1)}
                >
                  ▶
                </button>
              </div>
              <div className="timeline__readout">
                <span className="timeline__time">
                  {validTime ? formatWat(validTime) : "—"}
                </span>
                <span className="timeline__lead">
                  Lead {currentFrame?.lead_hours ?? 0} h · Frame {safeFrameIndex + 1} of{" "}
                  {totalFrames}
                </span>
                <span className="timeline__utc">
                  {validTime ? formatUtc(validTime, { withYear: false }) : ""}
                </span>
              </div>
            </div>
            <div className="timeline__range-row">
              <span className="timeline__end">
                {singleFrames[0] ? formatWatTime(singleFrames[0].valid_time) : ""}
              </span>
              <input
                type="range"
                className="range"
                min={0}
                max={Math.max(0, totalFrames - 1)}
                step={1}
                value={safeFrameIndex}
                onChange={(e) => setActiveIndex(Number(e.target.value))}
                aria-label="Forecast frame"
                aria-valuetext={`Frame ${safeFrameIndex + 1} of ${totalFrames}, lead ${
                  currentFrame?.lead_hours ?? 0
                } hours, valid ${validTime ? formatWat(validTime) : ""}`}
              />
              <span className="timeline__end">
                {singleFrames[singleFrames.length - 1]
                  ? formatWatTime(singleFrames[singleFrames.length - 1].valid_time)
                  : ""}
              </span>
            </div>
            <div className="timeline__ticks" aria-hidden="true">
              {singleFrames.map((frame, index) => (
                <span
                  key={frame.valid_time}
                  className={`timeline__tick${missingTicks.has(index) ? " timeline__tick--missing" : ""}`}
                  style={{
                    left: `${
                      lastFrameLead && lastFrameLead > 0
                        ? Math.min(100, Math.max(0, (frame.lead_hours / lastFrameLead) * 100))
                        : totalFrames > 1
                          ? (index / (totalFrames - 1)) * 100
                          : 0
                    }%`,
                  }}
                />
              ))}
            </div>
            <p className="timeline__note">
              {reducedMotion
                ? "Reduced-motion preference detected: automatic playback is disabled. Use the slider, arrow buttons or keyboard to step through frames."
                : `Frames follow the native schedule (${frameCadenceText}). Amber ticks mark frames where this layer is unavailable.`}{" "}
              {availability
                ? `Layer available for ${availCount} of ${totalFrames} frames${
                    availability.missing_frame_lead_hours.length > 0
                      ? `; missing at lead ${availability.missing_frame_lead_hours.join(", ")} h`
                      : ""
                  }.`
                : ""}
            </p>
          </div>
        ) : null}

        {model === "compare" && compare.data?.compatible && compareTimes.length > 0 ? (
          <div className="timeline" role="group" aria-label="Forecast timeline">
            <div className="timeline__top">
              <div className="timeline__buttons">
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Previous frame"
                  disabled={safeCompareIndex <= 0}
                  onClick={() => setActiveIndex(safeCompareIndex - 1)}
                >
                  ◀
                </button>
                <button
                  type="button"
                  className="btn btn--secondary btn--sm"
                  aria-pressed={playing}
                  disabled={reducedMotion || totalFrames <= 1}
                  onClick={() => setPlaying((p) => !p)}
                >
                  {playing ? "❚❚ Pause" : "▶ Play"}
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Next frame"
                  disabled={safeCompareIndex >= totalFrames - 1}
                  onClick={() => setActiveIndex(safeCompareIndex + 1)}
                >
                  ▶
                </button>
              </div>
              <div className="timeline__readout">
                <span className="timeline__time">
                  {validTime ? formatWat(validTime) : "—"}
                </span>
                <span className="timeline__lead">
                  {compareModels
                    .map((m) => `${MODEL_LABELS[m.model_id] ?? m.model_id} lead ${leadsByModel[m.model_id] ?? "—"} h`)
                    .join(" · ")}{" "}
                  · Frame {safeCompareIndex + 1} of {totalFrames}
                </span>
                <span className="timeline__utc">
                  {validTime ? formatUtc(validTime, { withYear: false }) : ""}
                </span>
              </div>
            </div>
            <div className="timeline__range-row">
              <span className="timeline__end">
                {compareTimes[0] ? formatWatTime(compareTimes[0]) : ""}
              </span>
              <input
                type="range"
                className="range"
                min={0}
                max={Math.max(0, totalFrames - 1)}
                step={1}
                value={safeCompareIndex}
                onChange={(e) => setActiveIndex(Number(e.target.value))}
                aria-label="Comparison valid time"
                aria-valuetext={`Valid ${validTime ? formatWat(validTime) : ""}`}
              />
              <span className="timeline__end">
                {compareTimes[compareTimes.length - 1]
                  ? formatWatTime(compareTimes[compareTimes.length - 1])
                  : ""}
              </span>
            </div>
            <p className="timeline__note">
              {reducedMotion
                ? "Reduced-motion preference detected: automatic playback is disabled. Step through common valid times with the slider."
                : "Comparison uses valid times common to both models' latest published runs (common native map frames)."}{" "}
              Lead times differ because the models were initialised at different times.
              {layerId === "precipitation_3h"
                ? " GFS has no accumulation at lead 0 h, so the first common frame has only ECMWF rainfall; ECMWF 6-hourly late steps also have no exact 3-hour total."
                : ""}
            </p>
          </div>
        ) : null}
      </section>

      {topError ? (
        <ErrorBlock
          title={model === "compare" ? "Model comparison unavailable" : "Map frames unavailable"}
          message={topError.message}
          onRetry={model === "compare" ? compare.retry : frames.retry}
        />
      ) : null}

      {model !== "compare" && singleLoading && !frames.data ? (
        <div className="card loading-reserve">
          <LoadingBlock label="Loading map frames…" />
        </div>
      ) : null}

      {model === "compare" && compareLoading && !compare.data ? (
        <div className="card loading-reserve">
          <LoadingBlock label="Loading model comparison…" />
        </div>
      ) : null}

      {model === "compare" && compare.data && !compare.data.compatible ? (
        <EmptyBlock
          title="Latest runs are not comparable"
          message={
            compare.data.comparison_note ||
            "The latest published runs of GFS and ECMWF do not share identical grids or common native map frames."
          }
          action={
            <button type="button" className="btn btn--secondary" onClick={() => changeModel("gfs")}>
              View GFS map
            </button>
          }
        />
      ) : null}

      {model === "compare" &&
      compare.data?.compatible &&
      compareTimes.length === 0 ? (
        <EmptyBlock
          title="No common valid times"
          message="The two models share no common native map-frame valid times within their current horizons."
        />
      ) : null}

      {/* Single-model map and rail */}
      {model !== "compare" && frames.data && singleFrames.length > 0 ? (
        <>
          <div className="grid grid--maps">
            <div className="stack">
              <div className="map-panel">
                <div className="map-panel__head">
                  <div className="map-panel__title">
                    {layerTitle}
                    <span className="pill">{MODEL_LABELS[model]}</span>
                    {singleFreshness ? <FreshnessBadge freshness={singleFreshness} /> : null}
                  </div>
                  <div className="map-panel__meta">
                    Lead {currentFrame?.lead_hours ?? 0} h · valid{" "}
                    {validTime ? formatWat(validTime) : "—"}
                  </div>
                </div>
                {singleFreshness && singleFreshness.status !== "current" ? (
                  <StaleNotice status={singleFreshness.status} label={singleFreshness.label} />
                ) : null}
                {fieldError && !singleField.data ? (
                  <ErrorBlock
                    title="Map field unavailable"
                    message={fieldError.message}
                    onRetry={singleField.retry}
                  />
                ) : (
                  <WeatherMap
                    field={singleField.data}
                    layer={layerMeta}
                    opacity={opacity}
                    showWindArrows={showWind && windLayer}
                    selectedLocation={location}
                    onPick={handlePick}
                    loading={singleField.loading && !singleField.data}
                    size="full"
                    ariaLabel={`${layerTitle} map for Nigeria from ${MODEL_LABELS[model]}, lead ${
                      currentFrame?.lead_hours ?? 0
                    } hours, valid ${validTime ? formatWat(validTime) : "unknown"}. Values are shown for the nearest grid cells; a table of major-city values follows below.`}
                    attribution={attributionFor(model)}
                  />
                )}
                <div className="row row--between">
                  <p className="map-caption">
                    Weather values are rendered from the 0.25° model grid as a colour field; state
                    boundaries are simplified Natural Earth geometry. Click inside the grid to set a
                    point for the forecast page.
                  </p>
                  <Link href="/forecast" className="btn btn--secondary btn--sm">
                    Forecast for {location.name} →
                  </Link>
                </div>
              </div>

              {layerMeta ? (
                <MajorCitiesTable
                  layer={layerMeta}
                  columns={[
                    {
                      key: model,
                      label: `${MODEL_LABELS[model]} · lead ${currentFrame?.lead_hours ?? 0} h`,
                      field: singleFieldForTable,
                    },
                  ]}
                  caption={`${layerTitle} at major cities, ${MODEL_LABELS[model]}, valid ${
                    validTime ? formatWat(validTime) : ""
                  }`}
                />
              ) : null}
            </div>

            <aside className="rail" aria-label="Legend and provenance">
              {layerMeta ? (
                <section className="card" aria-label="Map legend">
                  <Legend layer={layerMeta} mode={mode} />
                </section>
              ) : (
                <div className="card">
                  <LoadingBlock label="Loading legend…" />
                </div>
              )}
              {provenanceSingle ? (
                <ProvenanceCard provenance={provenanceSingle} mode={mode} />
              ) : null}
              <section className="card stack stack--sm">
                <h3 className="card__title">Reading this map</h3>
                <ul className="note-list">
                  <li>
                    <strong>Native frames only ({frameCadenceShort}).</strong> The timeline follows
                    each model&apos;s native step schedule ({frameCadenceText}); values between
                    frames are not implied.
                  </li>
                  <li>
                    <strong>{layerId === "precipitation_3h" ? "Accumulation, not rate." : "Model field."}</strong>{" "}
                    {layerId === "precipitation_3h"
                      ? "Colours show rainfall accumulated over the 3 hours ending at the valid time. The initialisation frame (lead 0 h) has no accumulation, and ECMWF 6-hourly late steps have no exact 3-hour total; those frames are transparent."
                      : layerMeta?.provenance_note}
                  </li>
                  <li>
                    <strong>Missing is transparent.</strong> Grid points with no value are not
                    drawn and are never filled with zero.
                  </li>
                  <li>
                    <strong>Model guidance only.</strong> Not observations and not official
                    warnings; consult NiMet for official alerts.
                  </li>
                </ul>
              </section>
            </aside>
          </div>
        </>
      ) : null}

      {/* Compare maps */}
      {model === "compare" && compare.data?.compatible && compareTimes.length > 0 ? (
        <>
          <div className="grid grid--maps">
            <div className="stack">
              {compareField.error && !compareField.data ? (
                <ErrorBlock
                  title="Comparison field unavailable"
                  message={compareField.error.message}
                  onRetry={compareField.retry}
                />
              ) : (
                <div className="grid grid--2">
                  {(["gfs", "ecmwf"] as const).map((mid) => {
                    const info = compareModels.find((m) => m.model_id === mid);
                    const entry = compareEntries[mid];
                    const lead = leadsByModel[mid] ?? entry?.lead_hours ?? null;
                    return (
                      <div className="map-panel" key={mid}>
                        <div className="map-panel__head">
                          <div className="map-panel__title">
                            {info?.name ?? MODEL_LABELS[mid]}
                            <span className="pill">Lead {lead ?? "—"} h</span>
                            {info ? <FreshnessBadge freshness={info.freshness} /> : null}
                          </div>
                          <div className="map-panel__meta">
                            {info ? `Run ${info.run_id} · initialised ${formatWat(info.init_time)}` : ""}
                          </div>
                        </div>
                        <WeatherMap
                          field={entry as WeatherField | null}
                          layer={layerMeta}
                          opacity={opacity}
                          showWindArrows={showWind && windLayer}
                          selectedLocation={location}
                          onPick={handlePick}
                          loading={compareField.loading && !compareField.data}
                          size="compare"
                          ariaLabel={`${layerTitle} comparison map for ${info?.name ?? mid}, valid ${
                            validTime ? formatWat(validTime) : "unknown"
                          }, lead ${lead ?? "unknown"} hours.`}
                          attribution={attributionFor(mid)}
                        />
                      </div>
                    );
                  })}
                </div>
              )}

              {layerMeta ? (
                <MajorCitiesTable
                  layer={layerMeta}
                  columns={compareColumns}
                  caption={`${layerTitle} compared at major cities, valid ${
                    validTime ? formatWat(validTime) : ""
                  }`}
                  defaultOpen
                />
              ) : null}

              {compareField.data ? (
                <p className="card__note">{compareField.data.comparison_note}</p>
              ) : null}
            </div>

            <aside className="rail" aria-label="Legend and provenance">
              {layerMeta ? (
                <section className="card" aria-label="Map legend">
                  <Legend layer={layerMeta} mode={mode} />
                </section>
              ) : (
                <div className="card">
                  <LoadingBlock label="Loading legend…" />
                </div>
              )}
              {compareModels.map((m) =>
                compareField.data?.models[m.model_id]?.provenance ? (
                  <ProvenanceCard
                    key={m.model_id}
                    provenance={compareField.data.models[m.model_id].provenance}
                    mode={mode}
                    title={`${m.name} provenance`}
                  />
                ) : null,
              )}
              <section className="card stack stack--sm">
                <h3 className="card__title">About this comparison</h3>
                <p className="card__note">
                  {compare.data.comparison_note ||
                    "Both models are shown on identical valid times and an identical 0.25° grid. Lead times differ when the models were initialised at different hours."}
                </p>
                <p className="card__note">
                  Differences between the two panels are model spread, not a statement that one
                  model is more accurate. Neither panel is an observation.
                </p>
                <Link href="/models" className="btn btn--secondary btn--sm">
                  Model details &amp; run history →
                </Link>
              </section>
            </aside>
          </div>
        </>
      ) : null}

      {layers.length === 0 && layerMetaRes.error ? (
        <ErrorBlock
          title="Layer configuration unavailable"
          message={layerMetaRes.error.message}
          onRetry={layerMetaRes.retry}
        />
      ) : null}
    </div>
  );
}
