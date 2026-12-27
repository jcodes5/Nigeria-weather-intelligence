"use client";

import { linearGradientCss } from "@/lib/colormap";
import type { LayerMeta, LinearScale } from "@/lib/types";

export function Legend({ layer, mode }: { layer: LayerMeta; mode: "public" | "professional" }) {
  const scale = layer.scale;
  return (
    <div className="legend" aria-label={`Legend for ${layer.display_name}`}>
      <div className="legend__head">
        <span className="legend__title">{layer.display_name}</span>
        <span className="legend__unit">{layer.units}</span>
      </div>

      {scale && scale.type === "linear" ? (
        <LinearLegend scale={scale} display={layer.display} />
      ) : null}
      {scale && scale.type === "thresholds" ? <ThresholdLegend scale={scale} display={layer.display} /> : null}
      {!scale ? (
        <p className="legend__note">This variable has no map color scale.</p>
      ) : null}

      <div className="legend__missing">
        <span className="legend__swatch legend__swatch--missing" aria-hidden="true" />
        <span>
          {layer.missing_legend ?? "No data (transparent on map, grey in legend)"} — missing values are
          never shown as zero.
        </span>
      </div>

      {layer.companion && layer.companion_label ? (
        <p className="legend__companion">{layer.companion_label}</p>
      ) : null}

      <details
        className="legend__details"
        key={`${layer.id}-${mode}`}
        open={mode === "professional" || undefined}
      >
        <summary>Scientific note &amp; provenance</summary>
        <p>{layer.description}</p>
        <p>{layer.provenance_note}</p>
        {layer.accumulation_hours ? (
          <p>
            This is an accumulation over {layer.accumulation_hours} hours ending at the valid time —
            not a rate and not a probability of precipitation.
          </p>
        ) : null}
      </details>
    </div>
  );
}

function LinearLegend({
  scale,
  display,
}: {
  scale: LinearScale;
  display: LayerMeta["display"];
}) {
  const [min, max] = scale.domain;
  const span = max - min || 1;
  const stops = [...scale.stops].sort((a, b) => a[0] - b[0]);
  return (
    <div className="legend__linear">
      <div className="legend__bar" style={{ background: linearGradientCss(scale) }} aria-hidden="true" />
      <div className="legend__ticks" aria-hidden="true">
        {stops.map(([value, color]) => {
          const pct = Math.min(100, Math.max(0, ((value - min) / span) * 100));
          const shown = value * display.factor;
          return (
            <span
              key={`${value}-${color}`}
              className="legend__tick"
              style={{
                left: `${pct}%`,
                transform: pct <= 4 ? "translateX(0)" : pct >= 96 ? "translateX(-100%)" : "translateX(-50%)",
              }}
            >
              {Number.isInteger(shown) ? shown : shown.toFixed(1)}
            </span>
          );
        })}
      </div>
      <div className="legend__range">
        <span>Low</span>
        <span>
          Scale in {display.unit}
          {display.factor !== 1
            ? ` (converted from ${scale.units} × ${display.factor})`
            : ""}
        </span>
        <span>High</span>
      </div>
    </div>
  );
}

function ThresholdLegend({
  scale,
  display,
}: {
  scale: Extract<LayerMeta["scale"], { type: "thresholds" }>;
  display: LayerMeta["display"];
}) {
  return (
    <div className="legend__thresholds">
      <div className="legend__threshold-row">
        <span className="legend__swatch legend__swatch--dry" aria-hidden="true" />
        <span>{scale.zero.label}</span>
      </div>
      {scale.bands.map((band) => (
        <div className="legend__threshold-row" key={`${band.min}-${band.max ?? "plus"}`}>
          <span className="legend__swatch" style={{ background: band.color }} aria-hidden="true" />
          <span>
            {band.label} {display.unit}
          </span>
        </div>
      ))}
    </div>
  );
}
