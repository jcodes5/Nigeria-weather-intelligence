"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { languageInfo, translate, type Lang, type LangInfo } from "@/lib/i18n";
import type { LocationResult } from "@/lib/types";

export type ViewMode = "public" | "professional";

export interface SelectedLocation {
  id: string | null;
  name: string;
  display_name: string;
  lat: number;
  lon: number;
  kind: string;
  state_name?: string | null;
}

export const DEFAULT_LOCATION: SelectedLocation = {
  id: "lagos-ng-la",
  name: "Lagos",
  display_name: "Lagos, Lagos State",
  lat: 6.4452,
  lon: 3.3896,
  kind: "city",
  state_name: "Lagos",
};

interface AppContextValue {
  mode: ViewMode;
  setMode: (mode: ViewMode) => void;
  lang: Lang;
  setLang: (lang: Lang) => void;
  langInfo: LangInfo;
  location: SelectedLocation;
  setLocation: (location: SelectedLocation) => void;
  selectLocationResult: (result: LocationResult) => void;
  t: (key: string) => string;
}

const AppContext = createContext<AppContextValue | null>(null);

const STORAGE_KEY = "nwi.prefs.v1";

function isLang(value: unknown): value is Lang {
  return value === "en" || value === "ha" || value === "yo" || value === "ig" || value === "pcm";
}

function isLocation(value: unknown): value is SelectedLocation {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.name === "string" &&
    typeof v.display_name === "string" &&
    typeof v.lat === "number" &&
    typeof v.lon === "number" &&
    Number.isFinite(v.lat) &&
    Number.isFinite(v.lon)
  );
}

export function locationFromResult(result: LocationResult): SelectedLocation {
  return {
    id: result.id ?? null,
    name: result.name,
    display_name: result.display_name,
    lat: result.lat,
    lon: result.lon,
    kind: result.kind || result.type || "location",
    state_name: result.state_name ?? null,
  };
}

export function locationQuery(location: SelectedLocation): string {
  const sp = new URLSearchParams();
  if (location.id) sp.set("location_id", location.id);
  else {
    sp.set("lat", location.lat.toFixed(4));
    sp.set("lon", location.lon.toFixed(4));
  }
  return sp.toString();
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ViewMode>("public");
  const [lang, setLangState] = useState<Lang>("en");
  const [location, setLocationState] = useState<SelectedLocation>(DEFAULT_LOCATION);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const saved = JSON.parse(raw) as Partial<{
        mode: ViewMode;
        lang: Lang;
        location: SelectedLocation;
      }>;
      if (saved.mode === "public" || saved.mode === "professional") setModeState(saved.mode);
      if (isLang(saved.lang)) setLangState(saved.lang);
      if (isLocation(saved.location)) setLocationState(saved.location);
    } catch {
      // Ignore malformed or unavailable localStorage.
    }
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ mode, lang, location }));
    } catch {
      // Storage may be unavailable (private mode); preferences still work in memory.
    }
  }, [mode, lang, location]);

  const setMode = useCallback((next: ViewMode) => setModeState(next), []);
  const setLang = useCallback((next: Lang) => setLangState(next), []);
  const setLocation = useCallback((next: SelectedLocation) => setLocationState(next), []);
  const selectLocationResult = useCallback((result: LocationResult) => {
    setLocationState(locationFromResult(result));
  }, []);

  const value = useMemo<AppContextValue>(() => {
    const t = (key: string) => translate(lang, key);
    return {
      mode,
      setMode,
      lang,
      setLang,
      langInfo: languageInfo(lang),
      location,
      setLocation,
      selectLocationResult,
      t,
    };
  }, [mode, setMode, lang, setLang, location, setLocation, selectLocationResult]);

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used within AppProvider");
  return ctx;
}
