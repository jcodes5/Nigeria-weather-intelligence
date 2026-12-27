"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { LANGUAGES, type Lang } from "@/lib/i18n";

import { AppProvider, useApp } from "./Providers";
import { SearchBox } from "./SearchBox";

const NAV_ITEMS = [
  { href: "/", key: "nav.overview" },
  { href: "/forecast", key: "nav.forecast" },
  { href: "/maps", key: "nav.maps" },
  { href: "/models", key: "nav.models" },
  { href: "/data", key: "nav.data" },
];

function Header() {
  const { mode, setMode, lang, setLang, langInfo, t } = useApp();
  const pathname = usePathname();

  return (
    <>
      <a className="skip-link" href="#main-content">
        {t("skip.link")}
      </a>
      <header className="site-header">
        <div className="site-header__top">
          <Link href="/" className="brand">
            <span className="brand__mark" aria-hidden="true">
              NWI
            </span>
            <span className="brand__text">
              <span className="brand__name">{t("brand.name")}</span>
              <span className="brand__tagline">{t("brand.tagline")}</span>
            </span>
          </Link>
          <div className="header-controls">
            <SearchBox />
            <div className="segmented" role="group" aria-label={t("mode.label")}>
              <button
                type="button"
                className={`segmented__btn${mode === "public" ? " segmented__btn--active" : ""}`}
                aria-pressed={mode === "public"}
                onClick={() => setMode("public")}
              >
                {t("mode.public")}
              </button>
              <button
                type="button"
                className={`segmented__btn${mode === "professional" ? " segmented__btn--active" : ""}`}
                aria-pressed={mode === "professional"}
                onClick={() => setMode("professional")}
              >
                {t("mode.professional")}
              </button>
            </div>
            <label className="lang-select">
              <span className="sr-only">{t("lang.label")}</span>
              <select
                value={lang}
                onChange={(e) => setLang(e.target.value as Lang)}
                aria-label={t("lang.label")}
                className="lang-select__control"
              >
                {LANGUAGES.map((l) => (
                  <option key={l.code} value={l.code}>
                    {l.label}
                    {l.preview ? " (preview)" : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
        <nav className="main-nav" aria-label={t("nav.label")}>
          {NAV_ITEMS.map((item) => {
            const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`main-nav__link${active ? " main-nav__link--active" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                {t(item.key)}
              </Link>
            );
          })}
        </nav>
        {langInfo.preview ? (
          <div className="preview-banner" role="status">
            <strong>Language preview:</strong> {langInfo.notice}
          </div>
        ) : null}
      </header>
    </>
  );
}

function Footer() {
  return (
    <footer className="site-footer">
      <div className="site-footer__inner">
        <div className="site-footer__col">
          <p className="site-footer__brand">
            <span aria-hidden="true">NWI</span> Nigeria Weather Intelligence
          </p>
          <p>
            Independent platform. Not affiliated with or endorsed by the Nigerian Meteorological
            Agency (NiMet) or any data provider. For official warnings, consult NiMet.
          </p>
        </div>
        <div className="site-footer__col">
          <p>
            <strong>Data attribution:</strong> This data/output is based on data and products of the
            European Centre for Medium-Range Weather Forecasts (ECMWF), used under CC BY 4.0. NOAA/NCEP
            Global Forecast System (GFS) via NOMADS (public domain). Made with Natural Earth (public
            domain).
          </p>
          <p>
            All forecast values are numerical weather prediction model output, not observations, and
            are not official warnings.
          </p>
        </div>
        <div className="site-footer__col site-footer__links">
          <Link href="/data">Data &amp; methodology</Link>
          <Link href="/models">Models &amp; runs</Link>
          <a href="/api/docs" target="_blank" rel="noreferrer">
            API documentation
          </a>
          <a href="/api/v1/health" target="_blank" rel="noreferrer">
            API health
          </a>
        </div>
      </div>
    </footer>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <AppProvider>
      <Header />
      <main id="main-content" tabIndex={-1} className="site-main">
        {children}
      </main>
      <Footer />
    </AppProvider>
  );
}
