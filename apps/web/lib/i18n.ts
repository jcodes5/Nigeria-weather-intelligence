// Minimal i18n dictionary. English is complete. Other languages contain a
// small set of safe, clearly-marked draft keys and fall back to English for
// everything else. Translations are unreviewed and must not be presented as
// professionally reviewed copy.

export type Lang = "en" | "ha" | "yo" | "ig" | "pcm";

export interface LangInfo {
  code: Lang;
  label: string;
  englishLabel: string;
  preview: boolean;
  notice?: string;
}

export const LANGUAGES: LangInfo[] = [
  { code: "en", label: "English", englishLabel: "English", preview: false },
  {
    code: "ha",
    label: "Hausa",
    englishLabel: "Hausa",
    preview: true,
    notice:
      "Hausa is an unreviewed draft preview. Only a few weather terms are translated; all other text falls back to English.",
  },
  {
    code: "yo",
    label: "Yorùbá",
    englishLabel: "Yoruba",
    preview: true,
    notice:
      "Yorùbá is an unreviewed draft preview. Only a few weather terms are translated; all other text falls back to English.",
  },
  {
    code: "ig",
    label: "Igbo",
    englishLabel: "Igbo",
    preview: true,
    notice:
      "Igbo is an unreviewed draft preview. Only a few weather terms are translated; all other text falls back to English.",
  },
  {
    code: "pcm",
    label: "Nigerian Pidgin",
    englishLabel: "Nigerian Pidgin",
    preview: true,
    notice:
      "Nigerian Pidgin is an unreviewed draft preview. Only a few weather terms are translated; all other text falls back to English.",
  },
];

export const EN: Record<string, string> = {
  "brand.name": "Nigeria Weather Intelligence",
  "brand.short": "NWI",
  "brand.tagline": "Independent · Free · Model-based",
  "skip.link": "Skip to main content",
  "nav.label": "Primary navigation",
  "nav.overview": "Overview",
  "nav.forecast": "Forecast",
  "nav.maps": "Maps",
  "nav.models": "Models",
  "nav.data": "Data",
  "search.label": "Search states, cities and towns",
  "search.placeholder": "Search state, city or town…",
  "search.searching": "Searching…",
  "search.noResults": "No matching state or place. Try a state or capital name.",
  "search.note": "Local gazetteer only (states, capitals and selected towns).",
  "search.results": "Search results",
  "mode.label": "View mode",
  "mode.public": "Public",
  "mode.professional": "Professional",
  "lang.label": "Language",
  "footer.independent":
    "Nigeria Weather Intelligence (NWI) is an independent platform. It is not affiliated with or endorsed by the Nigerian Meteorological Agency (NiMet) or any data provider. For official warnings, consult NiMet.",
  "footer.forecastNote":
    "All forecast values are numerical weather prediction model output, not observations. Model forecasts carry uncertainty and are not official warnings.",
  "common.temperature": "Temperature",
  "common.rainfall": "Rainfall",
  "common.wind": "Wind",
  "common.humidity": "Humidity",
  "common.loading": "Loading…",
  "common.retry": "Try again",
  "common.error": "Something went wrong",
  "common.noData": "No data",
  "common.updated": "Updated",
  "common.forecast": "Forecast",
  "common.observations": "Observations",
  "home.title": "Nigeria Weather Intelligence",
  "home.subtitle":
    "Independent, free, model-based weather intelligence for Nigeria's 36 states and the Federal Capital Territory, built on NOAA GFS and ECMWF IFS open data.",
  "forecast.title": "Forecast",
  "maps.title": "Maps",
  "models.title": "Models",
  "data.title": "Data",
  "term.weather": "Weather",
  "term.rain": "Rain",
  "term.wind": "Wind",
  "term.temperature": "Temperature",
};

const DRAFTS: Record<Exclude<Lang, "en">, Record<string, string>> = {
  ha: {
    "term.weather": "Yanayi",
    "term.rain": "Ruwan sama",
    "term.wind": "Iska",
    "term.temperature": "Zafin jiki",
    "common.temperature": "Zafin jiki",
    "common.rainfall": "Ruwan sama",
    "common.wind": "Iska",
    "maps.title": "Taswira",
  },
  yo: {
    "term.weather": "Ojú ọjọ́",
    "term.rain": "Òjò",
    "term.wind": "Afẹ́fẹ́",
    "term.temperature": "Ìwọ̀n otutu",
    "common.rainfall": "Òjò",
    "common.wind": "Afẹ́fẹ́",
  },
  ig: {
    "term.weather": "Ihu igwe",
    "term.rain": "Mmiri ozuzo",
    "term.wind": "Ifufe",
    "term.temperature": "Okpomọkụ",
    "common.rainfall": "Mmiri ozuzo",
    "common.wind": "Ifufe",
  },
  pcm: {
    "term.weather": "Weda",
    "term.rain": "Rain",
    "term.wind": "Wind",
    "maps.title": "Map",
    "data.title": "Data",
  },
};

export function translate(lang: Lang, key: string): string {
  if (lang !== "en") {
    const draft = DRAFTS[lang]?.[key];
    if (draft) return draft;
  }
  return EN[key] ?? key;
}

export function languageInfo(lang: Lang): LangInfo {
  return LANGUAGES.find((l) => l.code === lang) ?? LANGUAGES[0];
}
