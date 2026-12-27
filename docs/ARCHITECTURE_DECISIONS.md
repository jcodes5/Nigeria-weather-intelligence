# Architecture decision records

These records capture the significant decisions made while delivering the first milestone. Each states the context, the decision, the consequences and what remains open. They complement the design baseline in `NWI_Architectural_Documentation.docx` (v1.0, 27 Dec 2026); where the milestone deviates from that baseline, the deviation is explicit.

---

## ADR-001 — Live provider access: NOMADS GRIB filter + ECMWF Open Data range requests

**Context.** NWI must ingest real GFS and ECMWF forecast data without paid provider contracts. Full global GRIB files are large and unnecessary for a Nigeria-focused product.

**Decision.**
- **GFS:** discover the latest complete cycle on NOMADS, then request only the configured surface variables and Nigeria-window bbox for each step through the NOMADS GRIB filter (`filter_gfs_0p25.pl`). Hourly steps 0–48 h = 49 filtered GRIB2 files.
- **ECMWF:** discover the latest available cycle on `data.ecmwf.int/forecasts/.../ifs/0p25/oper/`, read the per-step `.index` file, and fetch only the required surface messages from each step's GRIB2 file with HTTP Range requests. The selected messages are saved as per-step GRIB2 files for the shared validator/processor.
- Both adapters use bounded retries with backoff (`NWI_HTTP_*`), and provider base/filter URLs are settings so provider moves are configuration changes.

**Consequences.**
- Raw footprint for a 48 h cycle measured locally: GFS ≈ 1.4 MB (49 filtered GRIB2 files ≈ 1.1 MB plus a 0.34 MB manifest), ECMWF ≈ 40.9 MB (17 selected GRIB2 files ≈ 40.8 MB plus a 0.09 MB manifest). Both are manageable for scheduled jobs and cheap object storage.
- The adapter must tolerate provider catalogue formats and index-format changes; validation fails clearly when provider output is malformed or incomplete, and the failure is recorded on the run.
- GFS is retrieved through a provider-side subsetter; ECMWF through byte-range requests. Both depend on provider availability (no SLA is assumed) — the system keeps the last good published cycle and labels its age.

**Open:** longer horizons and additional variables will increase file counts and bytes; measure before extending. Satellite/NiMet feeds are separate future adapters.

---

## ADR-002 — Object storage abstraction with a local filesystem driver

**Context.** The architecture document separates raw files, processed datasets, map products and metadata in object storage (Azure Blob target), and components should be replaceable to avoid cloud lock-in. Cloud provisioning is out of scope for the first milestone.

**Decision.** Define a small `ObjectStorage` protocol in `nwi_core.storage` and implement `LocalStorage` rooted at `NWI_DATA_DIR` with safe, relative POSIX keys (e.g. `raw/gfs/<run>/...`, `processed/gfs/<run>/forecast.nc`). The database stores only storage keys/URIs, never absolute paths. The API reads artifacts exclusively through this abstraction.

**Consequences.**
- Local development needs no cloud account; the API never exposes filesystem paths.
- An Azure Blob driver implementing the same protocol is the intended replacement (planned; uses `NWI_AZURE_STORAGE_*` settings shown as comments in `.env.example`). Code that currently calls `storage.path()` for xarray/cfgrib reads is local-specific; an Azure driver will require streaming/range-readable dataset access or a local cache step in the processing job. This is an explicit design task for the cloud milestone.

**Status:** local driver implemented and verified; Azure Blob driver deferred.

---

## ADR-003 — SQLAlchemy database with SQLite locally, PostgreSQL/PostGIS target

**Context.** The documented data model names PostgreSQL/PostGIS for metadata, locations and geometry. The first milestone needs a zero-setup local database without blocking a later migration.

**Decision.** Use SQLAlchemy 2 ORM models in `nwi_core.db` with a UTC-normalising datetime type and JSON columns. Local default is SQLite at `data/nwi.db`; `NWI_DATABASE_URL` accepts a PostgreSQL URL later. Reference data (2 models, 3 data sources, 37 states/FCT, 72 places) is seeded idempotently on every `init_database`.

**Implemented entities:** `weather_models`, `data_sources`, `forecast_runs`, `forecast_products`, `processing_jobs`, `states`, `locations`, `alerts`.
**Not yet tables:** LGA geometry, users/preferences. Parameter definitions live in versioned JSON (`parameters.json`) rather than a table so the config is reviewable in git and served consistently to API/UI/pipeline.

**Consequences.**
- State/location rows store names, codes, centroids, coordinates, aliases and search text; full boundary geometry is served from versioned GeoJSON files rather than PostGIS geometries. Spatial point-in-polygon work (state overview aggregation) uses shapely on the GeoJSON geometry.
- PostgreSQL/PostGIS migration, spatial indexes, least-privilege roles and backups are deferred to the cloud milestone; no migrations tool (e.g. Alembic) has been introduced yet.
- SQLite is suitable for single-process local use only; concurrent API workers/jobs in production require PostgreSQL.

---

## ADR-004 — Map delivery as compact grid JSON rendered client-side (no tiles in milestone 1)

**Context.** The baseline lists raster tiles/vector products (`/maps/tiles/{z}/{x}/{y}`, Zarr/COG/tiles) and names deck.gl alongside MapLibre GL. Tile generation, CDN caching and a basemap provider introduce cost and scope. The milestone needed a usable interactive map vertical slice with honest legends and no external API keys.

**Decision.**
- The API serves precomputed 3-hourly frames (`/maps/frames`) and per-frame grids (`/maps/field`): 57 × 47 values row-major north→south, west→east, `null` for missing, with units, legend/scale, availability, missing counts/reason and provenance.
- The frontend renders the grid onto a canvas, registers it as a MapLibre image source overlay, and draws wind flow arrows from the companion `wind_direction_10m` field. Wind arrows are a toggle and are not the only way speed/direction is communicated.
- The MapLibre style is self-contained: West Africa and Nigeria GeoJSON from the API, no external basemap tiles, glyphs or fonts, no API keys. Labels are DOM overlays.
- Legends/colours come from `datasets/parameter-config/parameters.json` and are served by `/maps/layers`, so API and UI share one source of truth.
- Pre-rendered tiles (`/maps/tiles/{z}/{x}/{y}`) are **not implemented**.

**Consequences.**
- Payloads measured on the live 57 × 47 grid: ≈17 KB JSON per field frame; ≈0.3 MB per layer for a full 17-frame animation if all frames are fetched; overview ≈150 KB; states GeoJSON ≈95 KB.
- Client-side rendering keeps infrastructure at zero cost and works offline from third-party tile services, but pushes rendering and animation frame caching to the browser. Low-end Android performance has not yet been load-tested.
- If the horizon, domain or grid density grows, move to tiled/compressed delivery (e.g. COG/PMTiles/raster tiles or vector tiles) and evaluate deck.gl's wind/particle layers. That decision is deliberately deferred until measured with a performance prototype, as the baseline architecture itself notes.

**Open:** tile format, caching/CDN strategy, deck.gl evaluation, low-end device performance testing.

---

## ADR-005 — Canonical parameters and precipitation semantics

**Context.** GFS and ECMWF expose precipitation differently (GFS APCP accumulates over resetting provider windows; ECMWF `tp` accumulates from step 0) and ECMWF has no direct 2 m relative humidity in the selected Open Data messages. The PRD forbids mixing accumulation and rate, comparing incompatible fields, and zero-filling missing values.

**Decision.**
- Publish two precipitation parameters: `precipitation_interval_mm` (accumulation over the model's native step interval: GFS 1 h, ECMWF 3 h, with interval length reported per value) and `precipitation_3h` (3-hour accumulation: GFS sum of three consecutive 1-hour intervals; ECMWF native 3-hour interval). This is the map and comparison layer. Neither is labelled as a rate or probability.
- Interval totals are derived using GRIB accumulation metadata (`stepRange`/`startStep`/`endStep`), never by subtracting across provider window resets. Any missing input to a sum/difference yields `null`.
- Step 0 precipitation is structurally `null`: no accumulation interval ends at initialisation. The API, map layers, comparison and daily aggregation all treat step 0 accordingly. Frames that contain no precipitation availability report `missing_layers` and an actionable `missing_reason`.
- ECMWF 2 m relative humidity is derived from `2t` and `2d` using the Magnus formula and disclosed as a derived field everywhere.
- Wind speed/direction are derived from `u`/`v`; calm winds return `null` direction. Map arrows show the flow-toward direction (`direction + 180°`), with an explanation in the API companion and legend.

**Consequences.** Cross-model comparison is semantically valid on `temperature_2m`, `relative_humidity_2m`, `wind_speed_10m` and `precipitation_3h`. Differences in derivation (direct vs Magnus RH) are disclosed in parameter provenance. GFS hourly totals depend on provider windows including the previous accumulation anchor; runs missing it fail validation or yield missing values rather than wrong subtractions.

---

## ADR-006 — Time and daily aggregation semantics (UTC storage, WAT display)

**Context.** Nigeria uses West Africa Time (UTC+1, no daylight saving). A "day" for users is a WAT calendar day, which starts at 23:00 UTC. Daily precipitation totals must not be fabricated by splitting accumulation intervals or ignoring missing steps.

**Decision.**
- Store and transmit all timestamps in UTC; expose WAT alongside every relevant timestamp (`*_wat`). WAT is a fixed +01:00 offset (no DST in Nigeria).
- Daily instantaneous aggregates (temperature min/max/mean, humidity mean, wind mean/max) group native samples by the WAT date of their valid time. Partial first/last days are flagged (`partial`, `steps_included`, `steps_expected`) and the sampling cadence (1 h or 3 h) is stated; ECMWF daily extremes are explicitly described as sampled every 3 hours.
- Daily precipitation total is emitted only when native accumulation intervals exactly and completely cover the 24 h WAT day with no missing values. Interval attribution uses the WAT day the interval covers. Intervals crossing WAT midnight are excluded, never split.
- Step 0 is ignored for accumulation coverage (it is not coverage and not a missing interval).

**Consequences.**
- GFS interior WAT days inside a 48 h horizon produce complete totals (verified: 12.0 mm synthetic case, live cycle interior day complete); partial days return `null` totals with covered hours.
- ECMWF 3-hourly accumulation intervals initialize at 00/06/12/18 UTC and therefore straddle WAT midnight; **no full WAT day is completable from 3-hourly intervals alone**, so ECMWF daily precipitation totals are `null` with explicit coverage/notes. This is expected and documented in the API response. Producing ECMWF daily totals would require either shifting to a native 3-hourly aligned definition (would not be a calendar day) or time-shift interpolation (rejected). Revisit if provider cadence or product choice changes.
- Tests pin WAT boundary behaviour: full-day 24 h coverage, partial days, crossing intervals, missing interval, step-0 exclusion.

---

## ADR-007 — Point extraction and interpolation

**Context.** Users search places or coordinates; the PRD requires nearest-neighbour or bilinear extraction with method recorded, and forbids treating missing values as zero.

**Decision.**
- Default extraction is `bilinear`; `nearest` is also available; both are recorded in `meta.extraction` (method, grid reference, notes).
- Wind components are bilinearly interpolated first and speed/direction derived afterwards (so direction remains circularly valid). Scalar variables are interpolated independently.
- Bilinear extraction returns `null` if any of the four surrounding corners is missing at a lead step; the step is reported in `missing_steps`. Nearest-neighbour simply returns the nearest cell's value.
- Coordinates must lie inside the grid; locations outside the grid are rejected (`outside_grid`) rather than extrapolated. A location id from the gazetteer or a `(lat, lon)` pair may be used, not both; the response states coordinate basis and point note (e.g. state centroid).

**Consequences.** Synthetic test at a missing NE corner cell (lat 14, lon 15, lead 3): bilinear at 13.5, 14.5 returns `null` temperature and lists lead 3 in `missing_steps`, while wind (computed from its own fields) remains available. Nearest-neighbour at 13.4, 14.4 is unaffected. This makes sparse gaps visible rather than smeared.

---

## ADR-008 — Model comparison rules

**Context.** Comparing two NWP models is only meaningful when units, levels, accumulation windows and valid times align. The PRD requires rejecting or clearly warning about incompatible fields, and comparing at comparable valid times.

**Decision.**
- Comparison is between **exactly two distinct models** (`gfs` and `ecmwf`), latest published run of each. Invalid pairs return 422 (`invalid_compare_models` / `unknown_model`).
- Runs must have **identical grids** and at least one common valid time; otherwise 422 `models_not_comparable` with a reason (`grid_mismatch`, etc.). The code never interpolates one grid onto another.
- Lists common valid times at the 3-hourly map cadence (15 common frames in the live 06Z ECMWF / 12Z GFS pair) and maps each common valid time to each model's own lead hours (e.g. `2026-12-27T12:00:00Z` → GFS lead 0, ECMWF lead 6).
- `/models/compare/field` returns both models' grids (`values`, availability, missing counts, wind direction companions) at a single common valid time and one of the four comparable parameters. Requests for non-common valid times (including GFS native hourly steps between common frames) return 422 `valid_time_not_comparable`; unsupported parameters return 422 `unsupported_compare_parameter`.
- The UI shows both maps side by side with the shared timeline and an explanation that differences are not model errors and no observation-based verification exists.

**Open:** a numeric difference view (PRD journey mentions a difference view) is not implemented in milestone 1; the comparison API exposes both fields at common times, which is the necessary foundation.

---

## ADR-009 — Localization strategy

**Context.** The PRD requires English, Hausa, Yoruba, Igbo and Nigerian Pidgin, with human meteorological review. Machine-generated translations of weather-safety wording would be irresponsible.

**Decision.** Use locale-aware message keys (`apps/web/lib/i18n.ts`) with English as the complete source language. Hausa, Yoruba, Igbo and Nigerian Pidgin ship as minimal draft key sets with safe English fallback and a visible "unreviewed translation" notice. Locale preference persists client-side. Scientific units and symbols stay consistent. Dates/numbers are formatted locale-aware.

**Consequences.** Navigation and basic labels can be previewed in all five languages, but NWI does not claim translated weather warnings or complete localisation. Fluent-speaker and meteorological terminology review is a release gate before enabling these locales without the notice.

---

## ADR-010 — Geography: Natural Earth + curated gazetteer; LGA endpoint returns 501

**Context.** The PRD requires all 36 states and FCT, and LGA coverage "where validated boundary/gazetteer data exists". No licensed, validated LGA boundary dataset was available in the repository.

**Decision.** Build geography deterministically from Natural Earth v5.1.2 (public domain) via `scripts/prepare_geography.py`: 37 state/FCT polygons, West Africa context polygons, and a 72-place gazetteer (37 curated capitals + Natural Earth places, with curated corrections). Serve geometry as GeoJSON through the API and label it simplified/not authoritative. Do **not** fabricate LGA boundaries: `/api/v1/locations/lgas` returns HTTP 501 `lga_dataset_unavailable` with reason `no_validated_licensed_lga_dataset` and alternatives.

**Consequences.** All states/FCT and 72 places are searchable and selectable; LGA exploration is explicitly unavailable until a licence-checked dataset is acquired. State overview series are area-representative statistics from grid points inside each polygon, not population-weighted.

**Open:** LGA/ward dataset selection, licence check and import; gazetteer expansion; population-weighted state aggregation if population data is licensed.

---

## ADR-011 — API reads precomputed artifacts with in-process TTL caching

**Context.** User requests must never trigger GRIB downloads or full model processing. The baseline targets Redis cache and API reads from storage. One API process and low traffic suffice for the milestone.

**Decision.** Ingestion/processing run offline via workers and publish immutable per-run artifacts (`forecast.nc`, `metadata.json`, `overview.json`) plus DB rows. The API reads these artifacts and caches decoded run data/responses in-process with a TTL (`NWI_CACHE_TTL_SECONDS`, default 60 s). No Redis or external queue is required locally. Every response includes `meta.generated_at` in UTC; error and success envelopes are consistent. Default model is `gfs`; superseded runs are readable only with explicit `run_id`; failed runs return 409 `run_not_published`.

**Consequences.** API is decoupled from provider latency and outages; a failed new cycle never overwrites the last good one. Cache is per-process and lost on restart; Redis/shared cache and queue workers are deferred to production hardening. The API is synchronous `def` endpoints (threadpool) reading xarray eagerly for cached fields; latency under concurrency has not been load-tested.

---

## ADR-012 — Orchestration and run lifecycle

**Context.** The baseline specifies asynchronous processing via scheduled Container Apps Jobs, idempotent jobs, failure handling, superseding old runs while preserving the last good cycle, and per-product status.

**Decision.** Implement the lifecycle in the database (`DISCOVERED → DOWNLOADING → VALIDATING → PROCESSING → PUBLISHED`; failure states `FAILED`, `EXPIRED`, `SUPERSEDED`) and an orchestrator CLI (`python -m nwi_scheduling run --models gfs,ecmwf --lead-hours 48 [--force] [--init-time ...]`, plus `status`) that runs the same ingestion/processing code paths sequentially for local use. Publishing a new run supersedes the model's previous published run; a failed run is recorded with its error and does not replace a published run. Re-running ingestion for an already published run is skipped unless forced; a published run with a shorter horizon than requested is re-ingested to extend it. Each published run records 7 product rows (aggregate dataset/map products configured). Per-stage workers (`nwi-ingest`, `nwi-process`) remain independently runnable for job containers.

**Consequences.** Locally, one command gets from provider catalogue to API-served data. There is no cron/queue/container scheduler yet; production maps each stage to scheduled/triggered Container Apps Jobs (or equivalent) with external scheduling, retries and dead-letter handling added in the deployment milestone. `EXPIRED` is defined but no retention job sets it yet.

---

## ADR-013 — Configuration, secrets and public/privileged separation

**Decision.** All settings are environment-driven through `pydantic-settings` (`NWI_` prefix) with safe local defaults in `.env.example`; `.env` is gitignored. No secrets, provider keys or connection strings are committed. Public read endpoints live under `/api/v1`; administrative/privileged endpoints do not exist yet. CORS is restricted by `NWI_API_CORS_ORIGINS`. Provider endpoints and data dirs are configurable.

**Deferred to production hardening:** HTTPS termination, rate limiting, Azure Key Vault/managed identity, least-privilege database roles, admin authentication/authorisation, audit logging, backups and restoration tests, budget alerts and quotas.

---

## ADR-014 — Frontend stack choices

**Context.** The baseline names Next.js, TypeScript, MapLibre GL, deck.gl and ECharts, with a dark navy/slate/cyan visual language, accessibility target WCAG 2.2 AA, reduced motion and mobile responsiveness.

**Decision.**
- Pin Next.js 16.5.3, React 19.3.1, TypeScript 5.9, MapLibre GL 6.23.1, ECharts 6.1.0, Vitest 5.1.2 (verified working together). MapLibre GL 6 is ESM-only; CSS is imported in the root layout and named exports are used.
- No deck.gl in milestone 1: wind flow is drawn on the overlay canvas from the direction companion field, avoiding a heavy dependency until a particle-layer prototype justifies it.
- Use system font stack (no Google Fonts or remote fonts) for performance, privacy and offline operation; theme tokens live in `app/globals.css`.
- API access goes through same-origin `/api/*` rewritten by Next.js to `NWI_API_INTERNAL_URL` (default `http://127.0.0.1:8000`). `NEXT_PUBLIC_API_BASE_URL` remains an option for split-origin hosting.
- Animation respects `prefers-reduced-motion` (playback disabled or manual stepping only) and pause on user interaction; map/chart data have text alternatives (legends, tables, captions, ARIA labels); colour is never the sole carrier of meaning; focus states and keyboard-operable controls are styled.
- Pages: `/` national overview with map preview and major cities/state summaries; `/forecast` search, current snapshot, hourly/daily charts and tables; `/maps` GFS/ECMWF/compare map workspace with timeline, playback, opacity, wind arrows, legends, provenance; `/models` runs, cycles, parameters and comparison compatibility; `/data` sources, licences, methodology, disclaimers.

**Consequences.** Build and typecheck pass; 23 unit tests cover pure utilities (formatting, colour mapping, chart option construction, i18n helpers). Browser end-to-end automation, screen-reader audit, contrast verification against WCAG 2.2 AA, keyboard walkthrough on mobile and low-end Android testing are pending. The UI is responsive by CSS design but has not been tested on physical devices.

---

## ADR-015 — Offline deterministic test fixture

**Context.** Tests must not depend on live provider availability, network state, the machine clock, or the gitignored `data/` directory produced by live runs.

**Decision.** `tests/synthetic.py` builds a temporary SQLite database, local storage, synthetic xarray datasets, metadata and overview artifacts for a GFS run (hourly steps, one injected missing NE-corner cell at lead 3 h, a superseded run and a failed run) and an ECMWF run (3-hourly steps), plus state/location rows. Science, validation, database, daily and API tests use this fixture; API tests use `create_app(settings, db=..., storage=...)`, not the module-level live app. Live verification is done separately against real cycles and reported as such.

**Consequences.** `pytest -q` runs in ~19 s with 58 passing tests and one third-party Starlette/httpx deprecation warning. Synthetic values are clearly test-only and never enter production data paths. Future work should add contract tests for Postgres and browser E2E tests separately.

---

## Deferred decisions (not yet made)

1. Map tile format and delivery (COG/PMTiles/raster/vector) and whether deck.gl is adopted.
2. Whether/when to introduce Zarr or chunked storage for larger horizons or more variables.
3. LGA boundary/gazetteer dataset and licence; administrative-level forecast products.
4. Observation data partner for verification; verification metrics publication.
5. Official alerts feed (NiMet) access and separation of official vs platform notices — the `alerts` table and `/api/v1/alerts` contract exist, but no feed is integrated.
6. Satellite product selection, licensing and redistribution.
7. Translation review workflow and release gate for the four non-English locales.
8. Azure region, sizing, budget envelope and exact managed service choices (including Redis/queue); retention periods for raw GRIB, processed datasets and logs.
9. User accounts/preferences storage (only reserved for later if needed; basic forecasts remain account-free).
