"use client";

import { useEffect, useId, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";

import { apiGet, buildQuery } from "@/lib/api";
import type { LocationResult, SearchResponse } from "@/lib/types";

import { useApp } from "./Providers";

function kindLabel(result: LocationResult): string {
  if (result.kind === "state") return `State · capital ${result.capital ?? ""}`.trim();
  if (result.kind === "capital") return `State capital · ${result.state_name ?? ""}`;
  if (result.kind === "city") return `City · ${result.state_name ?? ""}`;
  if (result.kind === "town") return `Town · ${result.state_name ?? ""}`;
  return result.kind;
}

export function SearchBox() {
  const { t, selectLocationResult } = useApp();
  const router = useRouter();
  const pathname = usePathname();
  const listboxId = useId();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<LocationResult[]>([]);
  const [count, setCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const requestSeq = useRef(0);

  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setResults([]);
      setCount(0);
      setError(null);
      setLoading(false);
      setOpen(false);
      return;
    }
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      apiGet<SearchResponse>(`/locations/search${buildQuery({ q: trimmed, limit: 8 })}`, controller.signal)
        .then((res) => {
          if (seq !== requestSeq.current) return;
          setResults(res.results);
          setCount(res.count);
          setActiveIndex(0);
          setOpen(true);
          setLoading(false);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || seq !== requestSeq.current) return;
          setError((err as Error).message || "Search failed.");
          setResults([]);
          setOpen(true);
          setLoading(false);
        });
    }, 240);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [query]);

  function choose(result: LocationResult) {
    selectLocationResult(result);
    setOpen(false);
    setQuery("");
    if (pathname !== "/forecast" && pathname !== "/maps") {
      router.push("/forecast");
    }
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      setOpen(false);
      return;
    }
    if (!open || results.length === 0) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((i) => (i + 1) % results.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((i) => (i - 1 + results.length) % results.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const picked = results[activeIndex] ?? results[0];
      if (picked) choose(picked);
    }
  }

  const activeId = open && results[activeIndex] ? `${listboxId}-opt-${activeIndex}` : undefined;

  return (
    <div
      className="search-box"
      role="search"
      ref={wrapperRef}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <svg className="search-box__icon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" strokeWidth="2" />
        <path d="M16 16l4.5 4.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      </svg>
      <label htmlFor="nwi-search" className="sr-only">
        {t("search.label")}
      </label>
      <input
        id="nwi-search"
        type="search"
        className="search-box__input"
        placeholder={t("search.placeholder")}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => {
          if (results.length > 0 || error) setOpen(true);
        }}
        onKeyDown={onKeyDown}
        role="combobox"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-activedescendant={activeId}
        autoComplete="off"
        spellCheck={false}
      />
      {open ? (
        <div className="search-pop">
          {loading ? (
            <div className="search-status" role="status">
              {t("search.searching")}
            </div>
          ) : error ? (
            <div className="search-status search-status--error" role="alert">
              {error}
            </div>
          ) : results.length === 0 ? (
            <div className="search-status" role="status">
              {t("search.noResults")}
            </div>
          ) : (
            <ul id={listboxId} role="listbox" aria-label={t("search.results")} className="search-list">
              {results.map((result, index) => {
                const optionId = `${listboxId}-opt-${index}`;
                return (
                  <li
                    key={`${result.kind}-${result.id ?? result.name}-${index}`}
                    id={optionId}
                    role="option"
                    aria-selected={index === activeIndex}
                    className={`search-option${index === activeIndex ? " search-option--active" : ""}`}
                    onMouseDown={(event) => event.preventDefault()}
                    onMouseEnter={() => setActiveIndex(index)}
                    onClick={() => choose(result)}
                  >
                    <span className="search-option__name">{result.display_name}</span>
                    <span className="search-option__meta">
                      {kindLabel(result)} · {result.lat.toFixed(2)}°, {result.lon.toFixed(2)}°
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
          <p className="search-pop__note">
            {count > results.length ? `Showing ${results.length} of ${count} matches. ` : ""}
            {t("search.note")}
          </p>
        </div>
      ) : null}
    </div>
  );
}
