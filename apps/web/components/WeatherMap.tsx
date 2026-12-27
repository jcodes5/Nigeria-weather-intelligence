"use client";

import { useEffect, useRef, useState } from "react";
import type { GeoJSONSource, Map as MlMap, Marker as MlMarker } from "maplibre-gl";

import { apiGet } from "@/lib/api";
import { buildWindArrowsGeoJSON, gridImageBounds, rasterizeField } from "@/lib/colormap";
import { MAJOR_CITIES } from "@/lib/majorCities";
import type { FieldCompanion, GeoCollection, GridMeta, LayerMeta } from "@/lib/types";

/** Minimal field shape accepted by the map renderer (single or compare API). */
export interface WeatherField {
  grid: GridMeta;
  nx: number;
  ny: number;
  values: (number | null)[];
  companion?: FieldCompanion | null;
  available?: boolean;
  missing_reason?: string | null;
  missing_point_count?: number;
}

export interface MapFocus {
  lat: number;
  lon: number;
  name: string;
}

const INITIAL_CENTER: [number, number] = [8.6753, 9.082];
const WEATHER_SOURCE = "nwi-weather";
const WEATHER_LAYER = "nwi-weather-layer";
const WIND_SOURCE = "nwi-wind";
const WIND_LAYER = "nwi-wind-layer";

/**
 * Keep the interactive map out of the tab order and accessibility tree: the
 * wrapper is `aria-hidden` and every map has a text alternative (the
 * major-cities table and layer controls). MapLibre's canvas and navigation
 * buttons are focusable by default, so remove their tab stops.
 */
function removeMapTabStops(container: HTMLElement) {
  container
    .querySelectorAll<HTMLElement>("canvas, button, a, input, select, textarea, [tabindex]")
    .forEach((el) => el.setAttribute("tabindex", "-1"));
}

export function WeatherMap({
  field,
  layer,
  opacity = 0.78,
  showWindArrows = false,
  selectedLocation = null,
  onPick,
  ariaLabel,
  size = "full",
  loading = false,
  attribution,
}: {
  field: WeatherField | null;
  layer: LayerMeta | null;
  opacity?: number;
  showWindArrows?: boolean;
  selectedLocation?: MapFocus | null;
  onPick?: (lat: number, lon: number) => void;
  ariaLabel: string;
  size?: "preview" | "full" | "compare";
  loading?: boolean;
  attribution?: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MlMap | null>(null);
  const markerRef = useRef<MlMarker | null>(null);
  const focusRef = useRef<MapFocus | null>(selectedLocation);
  const pickRef = useRef(onPick);
  pickRef.current = onPick;
  const [ready, setReady] = useState(false);
  const [mapError, setMapError] = useState<string | null>(null);

  // Initialise MapLibre once (client-only dynamic import).
  useEffect(() => {
    let cancelled = false;
    let localMap: MlMap | null = null;
    const localMarkers: MlMarker[] = [];
    setMapError(null);

    (async () => {
      try {
        const maplibregl = await import("maplibre-gl");
        if (cancelled || !containerRef.current) return;

        // The bundler rewrites import.meta.url, so MapLibre cannot locate its
        // worker relative to the module chunk. Point it at the self-hosted
        // worker asset copied into /public by the prebuild script.
        maplibregl.setWorkerUrl(
          new URL("/maplibre-gl-worker.mjs", window.location.origin).href,
        );

        localMap = new maplibregl.Map({
          container: containerRef.current,
          style: {
            version: 8,
            sources: {},
            layers: [
              {
                id: "nwi-bg",
                type: "background",
                paint: { "background-color": "#071426" },
              },
            ],
          },
          center: focusRef.current
            ? [focusRef.current.lon, focusRef.current.lat]
            : INITIAL_CENTER,
          zoom: 5.4,
          minZoom: 4.2,
          maxZoom: 9.5,
          attributionControl: false,
          dragRotate: false,
          pitchWithRotate: false,
        });
        mapRef.current = localMap;

        localMap.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
        removeMapTabStops(containerRef.current);

        localMap.on("click", (event) => {
          const handler = pickRef.current;
          if (handler) handler(event.lngLat.lat, event.lngLat.lng);
        });

        for (const city of MAJOR_CITIES) {
          const el = document.createElement("div");
          el.className = "map-city-label";
          el.textContent = city.name;
          el.setAttribute("aria-hidden", "true");
          const marker = new maplibregl.Marker({ element: el, anchor: "left" })
            .setLngLat([city.lon, city.lat])
            .addTo(localMap);
          localMarkers.push(marker);
        }

        const activeMap = localMap;
        activeMap.on("load", async () => {
          if (cancelled || !mapRef.current) return;
          try {
            const [countries, states] = await Promise.all([
              apiGet<GeoCollection>("/geo/countries").catch(() => null),
              apiGet<GeoCollection>("/geo/states").catch(() => null),
            ]);
            if (cancelled || !mapRef.current) return;
            const map = mapRef.current;
            if (countries) {
              map.addSource("nwi-countries", {
                type: "geojson",
                data: countries as unknown as GeoJSON.FeatureCollection,
              });
              map.addLayer({
                id: "nwi-countries-fill",
                type: "fill",
                source: "nwi-countries",
                paint: { "fill-color": "#0d1f36", "fill-opacity": 0.9 },
              });
              map.addLayer({
                id: "nwi-countries-line",
                type: "line",
                source: "nwi-countries",
                paint: { "line-color": "#33577d", "line-width": 0.9 },
              });
            }
            if (states) {
              map.addSource("nwi-states", {
                type: "geojson",
                data: states as unknown as GeoJSON.FeatureCollection,
              });
              map.addLayer({
                id: "nwi-states-fill",
                type: "fill",
                source: "nwi-states",
                paint: { "fill-color": "#1a3a5c", "fill-opacity": 0.5 },
              });
              map.addLayer({
                id: "nwi-states-line",
                type: "line",
                source: "nwi-states",
                paint: {
                  "line-color": "#8bb4da",
                  "line-width": 1,
                  "line-opacity": 0.78,
                },
              });
            }
          } catch {
            // Boundaries are optional; the weather overlay still renders.
          } finally {
            if (!cancelled) setReady(true);
          }
        });
      } catch {
        if (!cancelled) {
          setMapError("The map renderer could not be loaded in this browser.");
        }
      }
    })();

    return () => {
      cancelled = true;
      for (const marker of localMarkers) {
        try {
          marker.remove();
        } catch {
          // Marker may already be detached with the map.
        }
      }
      markerRef.current?.remove();
      markerRef.current = null;
      if (mapRef.current) {
        mapRef.current.remove();
        mapRef.current = null;
      }
      localMap = null;
    };
  }, []);

  // Keep a ref of the focused location without recreating the map.
  useEffect(() => {
    focusRef.current = selectedLocation;
  }, [selectedLocation]);

  // Weather raster overlay.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    if (map.getLayer(WEATHER_LAYER)) map.removeLayer(WEATHER_LAYER);
    if (map.getSource(WEATHER_SOURCE)) map.removeSource(WEATHER_SOURCE);
    if (!field || !layer || !field.values || field.values.length === 0) return;

    const url = rasterizeField(field, layer);
    if (!url) return;
    const bounds = gridImageBounds(field.grid);
    try {
      map.addSource(WEATHER_SOURCE, {
        type: "image",
        url,
        coordinates: [
          [bounds.west, bounds.north],
          [bounds.east, bounds.north],
          [bounds.east, bounds.south],
          [bounds.west, bounds.south],
        ],
      });
      const beforeId = [WIND_LAYER, "nwi-states-line"].find((id) => Boolean(map.getLayer(id)));
      map.addLayer(
        {
          id: WEATHER_LAYER,
          type: "raster",
          source: WEATHER_SOURCE,
          paint: {
            "raster-opacity": opacity,
            "raster-resampling": "linear",
            "raster-fade-duration": 0,
          },
        },
        beforeId,
      );
    } catch {
      // Ignore transient style errors while the map is still settling.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, field, layer]);

  // Opacity is a cheap paint-property update.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    if (map.getLayer(WEATHER_LAYER)) {
      try {
        map.setPaintProperty(WEATHER_LAYER, "raster-opacity", opacity);
      } catch {
        // Layer may be mid-update.
      }
    }
  }, [opacity, ready]);

  // Wind direction arrows.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    if (!map.getSource(WIND_SOURCE)) {
      map.addSource(WIND_SOURCE, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: WIND_LAYER,
        type: "line",
        source: WIND_SOURCE,
        paint: {
          "line-color": "#eafcff",
          "line-width": 1.1,
          "line-opacity": 0.82,
        },
      });
    }
    const arrows =
      showWindArrows && field
        ? buildWindArrowsGeoJSON(field)
        : { type: "FeatureCollection" as const, features: [] };
    const source = map.getSource(WIND_SOURCE) as GeoJSONSource | undefined;
    if (source && typeof source.setData === "function") {
      source.setData(arrows as unknown as GeoJSON.FeatureCollection);
    }
  }, [ready, field, showWindArrows]);

  // Selected location marker with a DOM label (no external glyphs needed).
  useEffect(() => {
    if (!ready || !selectedLocation) return;
    let cancelled = false;
    (async () => {
      const maplibregl = await import("maplibre-gl");
      const map = mapRef.current;
      if (cancelled || !map) return;
      if (!markerRef.current) {
        const el = document.createElement("div");
        el.className = "map-pin";
        const label = document.createElement("span");
        label.className = "map-pin__label";
        el.appendChild(label);
        markerRef.current = new maplibregl.Marker({ element: el, anchor: "center" })
          .setLngLat([selectedLocation.lon, selectedLocation.lat])
          .addTo(map);
      } else {
        markerRef.current.setLngLat([selectedLocation.lon, selectedLocation.lat]);
      }
      const labelEl = markerRef.current.getElement().querySelector(".map-pin__label");
      if (labelEl) labelEl.textContent = selectedLocation.name;
    })();
    return () => {
      cancelled = true;
    };
  }, [ready, selectedLocation]);

  const unavailable = Boolean(field && field.available === false);
  const hasValues = Boolean(field && field.values && field.values.some((v) => v !== null));
  const sizeClass =
    size === "preview" ? "map-shell--preview" : size === "compare" ? "map-shell--compare" : "map-shell--full";

  return (
    <div className={`map-shell ${sizeClass}`} role="region" aria-label={ariaLabel}>
      <div ref={containerRef} className="map-canvas" aria-hidden="true" />
      {loading ? (
        <div className="map-overlay map-overlay--loading" role="status">
          <span className="spinner" aria-hidden="true" />
          <span>Loading map frame…</span>
        </div>
      ) : null}
      {!loading && unavailable ? (
        <div className="map-overlay map-overlay--warn" role="status">
          <strong>Layer unavailable at this valid time</strong>
          {field?.missing_reason ?? "No values are available for this layer at this time."}
        </div>
      ) : null}
      {!loading && !unavailable && field && !hasValues ? (
        <div className="map-overlay map-overlay--warn" role="status">
          <strong>No valid values</strong>
          All grid points are missing for this layer at this valid time.
        </div>
      ) : null}
      {!loading && !field && !mapError ? (
        <div className="map-empty">No map field selected.</div>
      ) : null}
      {mapError ? (
        <div className="map-empty" role="alert">
          {mapError}
        </div>
      ) : null}
      <div className="map-attribution">
        {attribution ??
          "Boundaries: Natural Earth (simplified, not authoritative). Forecast model data: see provenance."}
      </div>
    </div>
  );
}
