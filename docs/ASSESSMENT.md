# NWI assessment and milestone 1 report

Date: 27 December 2026. Scope: assessment of the four NWI source documents, the repository and technology choices, followed by delivery and verification of the first end-to-end vertical slice. Nothing in this report has been deployed to the cloud; all verification is local.

> **Later-phase note:** Platform hardening and QA are recorded in [PHASE2_REPORT.md](PHASE2_REPORT.md); offline Azure Integration deployment readiness (Bicep/OIDC/smoke, not provisioned) in [PHASE3_REPORT.md](PHASE3_REPORT.md); the seven-day horizon with native mixed cadence in [PHASE4_REPORT.md](PHASE4_REPORT.md); and release/security gates (rate limiting, headers/CORS, dependency/image scans CI, least-privilege DB role, local restore drill, release/rollback checklist) in [PHASE5_REPORT.md](PHASE5_REPORT.md) and [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md). Statements below about "no git commit", "no browser automation", "no load/performance measurements" and the 48 h horizon describe the Milestone 1 point in time and have been superseded locally by later phases; **no cloud deployment or Azure provisioning has occurred**.

## 1. Confirmation of source documents located and read

All four project documents were located at the repository root and read in full (extracted text) before any implementation:

| File | Title | Version / date |
| --- | --- | --- |
| `NWI_Product_Requirements_Document.docx` | Product Requirements Document — vision, scope, user needs, functional requirements and acceptance criteria | v1.0, 27 December 2026 |
| `NWI_Architectural_Documentation.docx` | Architectural Documentation — system architecture, data engineering, APIs and deployment blueprint | v1.0, 27 December 2026 |
| `NWI_Design_Methodology.docx` | Design Methodology — experience strategy, visual system, map interaction and accessibility standards | v1.0, 27 December 2026 |
| `NWI_Implementation_Plan.docx` | Implementation Plan — milestones, workstreams, testing, deployment and release governance | v1.0, 27 December 2026 |

All four share the product baseline: independent national weather intelligence platform for Nigeria, public and professional audiences, free, web-first, English/Hausa/Yoruba/Igbo/Nigerian Pidgin, ECMWF IFS and NOAA GFS. The architecture document explicitly says it is a design baseline, not a claim of deployed services.

## 2. PRD summary

**Product promise.** Help people across Nigeria understand weather conditions and explore forecasts through clear public information and technically rich meteorological visualisations.

| Baseline decision | Value |
| --- | --- |
| Product | Nigeria Weather Intelligence (NWI) |
| Audience | General public, weather-dependent users, meteorologists, researchers, students |
| Geography | All 36 states + FCT; LGA and point exploration |
| Platform / access | Responsive web; free, no paywall; PWA readiness later |
| Experience | Hybrid public interface + professional workspace |
| Languages | English, Hausa, Yoruba, Igbo, Nigerian Pidgin |
| Initial NWP models | ECMWF IFS and NOAA GFS, subject to product availability and licensing |

**MVP scope.** National overview dashboard and Nigeria map; location search and point forecasts; hourly and daily forecast views; temperature, rainfall, wind and humidity map layers; forecast-time slider and animation; ECMWF/GFS model selection and compatible comparison; source attribution, metadata and stale-data indicators; English interface with i18n architecture prepared for five languages.

**Out of scope initially.** Replacing NiMet or issuing official government warnings; operating an observation network; developing a new NWP model; claiming local forecast verification without suitable observations; native mobile apps. **Post-MVP:** satellite explorer, advanced rainfall intelligence and threshold alerts, multilingual insights, historical/reanalysis explorer, professional profiles/Skew-T/export.

**Functional requirements by priority.**

- **P0:** national overview (DASH-001/003), interactive Nigeria map (DASH-002), model source/init/update time (DASH-004); temperature/precipitation/wind/humidity layers, pan/zoom/layer/opacity, timeline/animation, legend/units/model/valid time (MAP-001…004); place search or coordinate selection, hourly up to 48 h and daily up to 7 days where source permits (POINT-001…003); list ECMWF/GFS runs, select model/cycle/parameter/lead, compare at comparable valid times (MODEL-001…003); stale/incomplete/unavailable flags and provenance (TRUST-001/002); language preference and translation framework (I18N-001).
- **P1:** satellite products and animation (SAT-001), separate official advisories from platform notices (ALERT-001), data-grounded plain-language summaries (INSIGHT-001).
- **P2:** Skew-T, profiles, advanced parameter explorer (PRO-001).

**Scientific and data requirements.** Every product carries provider, model, initialisation time, lead, valid time, parameter, units, grid/resolution and processing version. Internal timestamps in UTC, local time for display. Forecasts are not observations; model-derived alerts are not official warnings. Point extraction uses nearest-neighbour or bilinear with the method recorded. Never compare incompatible units, grids, levels, accumulations or valid times. Distinguish accumulation from rate and probability. Retain missing values as missing; never silently convert to zero.

**Non-functional targets.** LCP < 2.5 s p75; cached ordinary API reads < 500 ms p95; 99.5% monthly availability objective; workers separated from API/frontend; WCAG 2.2 AA with text alternatives to maps; HTTPS, secrets management, rate limiting, least privilege, tested authorisation; retries, idempotency, stale indicators, backups and recovery; responsive desktop/mobile, common Android browsers.

**MVP acceptance criteria.** All 36 states + FCT searchable/selectable, LGA coverage where validated data exists; point responses include model/init/valid/units/extraction method; map layers render correct geography, legend and timestamp; animation is chronological without mixing cycles; model comparison rejects or warns about incompatible fields; failed processing does not replace a good published cycle; public forecasts require no account; core workflows usable on mobile; automated tests cover parameter conversion, interpolation, API contracts and ingestion failure cases.

**Personas/journeys.** Public user (will it rain / plan the day), weather-dependent user (farming, transport, construction, events), meteorologist/researcher (fields, metadata, comparison, export), student/educator. Journeys: check local weather; explore map; compare models (including difference view); change language with persisted preference. **Success measures** include adoption, successful runs, freshness, latency, error rates, language adoption and verification scores after beta. **Open questions in the PRD:** exact product catalogue/steps, LGA source and licence, hosting region/budget/retention, satellite terms, observation sources for verification.

## 3. Repository assessment

**Initial state (verified before changes).** The repository directory `C:\Users\jatto\NWI` contained exactly four files: the four `.docx` documents. There was no source code, no tests, no configuration, no data and no git repository. The parent directory (`C:\Users\jatto`) was an unrelated git repository with no commits. There was therefore no existing implementation to preserve or integrate with, and no prior constraints beyond the documents.

**Action taken.** Initialised a new git repository in `C:\Users\jatto\NWI` on branch `main`. No commit has been created yet; all work is currently uncommitted.

**State now.** A modular monorepo implementing the first vertical slice (≈5,157 lines of Python across `apps/api`, `workers`, `packages`; ≈7,058 lines of TypeScript/TSX/CSS across `apps/web` app, components, lib and tests; plus configs, datasets, docs and tests):

- `apps/api` — FastAPI application (`nwi_api`): service layer, serializers, TTL cache, typed error envelope, routers for system/models/compare, weather, maps, locations/geo.
- `apps/web` — Next.js 16 App Router application: overview, forecast, maps (single + compare), models, data pages; MapLibre map component, charts, legends, provenance, search, i18n, theme.
- `workers/ingestion` — provider adapters for GFS (NOMADS filter) and ECMWF Open Data (range requests), GRIB validation, manifest building, pipeline, CLI.
- `workers/processing` — cfgrib/xarray decoding, normalisation/derivation, state overview, publication to storage + DB, CLI.
- `workers/scheduling` — orchestration CLI (`nwi-pipeline` / `python -m nwi_scheduling`) and status output.
- `packages/weather-utils` (`nwi_core`) — settings, time utilities, parameter config loader, science routines, storage abstraction, DB models/seeding, geography helpers, provenance.
- `datasets/geography` — deterministic Natural Earth v5.1.2 build (37 states/FCT, West Africa countries, 72 places) and provenance notes; `datasets/parameter-config` — canonical parameter/legend/model config.
- `tests/` — 58 offline tests plus a synthetic fixture; `scripts/prepare_geography.py`; `docs/` (assessment, ADRs, data sources, API reference, runbook); `README.md`, `.env.example`, `.gitignore`.
- `data/` (gitignored) holds the live local raw GRIB, processed NetCDF/JSON and SQLite DB.

## 4. Stack assessment

**Chosen stack vs. requirements.** The delivered stack follows the documented MVP stack. Installed and verified versions:

| Layer | Technology (verified) | Assessment |
| --- | --- | --- |
| Frontend | Next.js 16.5.3 (App Router), React 19.3.1, TypeScript 5.9, MapLibre GL 6.23.1, ECharts 6.1.0, Vitest 5.1.2, Node 24.14.0 / npm 11.9.0 | Matches the target (Next.js/TS/MapLibre/ECharts). Next.js rewrites `/api/*` to the API server, keeping a single browser origin. No remote basemap, fonts or API keys. Typecheck, production build and 23 unit tests pass. |
| API | Python 3.14.3, FastAPI 0.169.0, Uvicorn, Pydantic 2.14.4, Starlette 1.11.2 | Matches the target. Versioned `/api/v1`, OpenAPI at `/api/docs`, error/success envelopes, sync endpoints reading cached artifacts. |
| Scientific processing | xarray 2026.12.0, cfgrib 0.9.15.1, ecCodes 2.51.0, NumPy 2.5.5, SciPy 1.18.1, shapely | Matches the target. Verified on real GFS and ECMWF GRIB2. |
| Database | SQLAlchemy 2.1.10 ORM, SQLite locally (`data/nwi.db`) | Dev-friendly and portable; PostgreSQL/PostGIS target deferred (ADR-003). No migration tool yet. |
| Storage | `ObjectStorage` protocol + local filesystem driver under `data/` | Clean seam for Azure Blob (ADR-002); Azure driver not written yet. |
| Cache/queue | In-process TTL cache (60 s), sequential orchestrator CLI | Sufficient locally; Redis/queue and scheduled jobs deferred. |
| Testing | pytest (58 passed), Vitest (23 passed), `tsc --noEmit` clean, `next build` succeeds | Strong deterministic core coverage; no browser E2E, load, a11y automated audit or cloud integration tests yet. |

**Strengths.**
- Exactly the requested scientific stack; the hard parts (provider access, validation, GRIB decoding, accumulation semantics, derived variables, time zone rules) are implemented against real data rather than mocked.
- Clean separation: API never downloads or decodes GRIB per request; workers publish immutable per-run artifacts; the storage/database seams are explicit.
- Cost-conscious by construction: open data, no API keys, no paid basemap, no cloud resources needed to run or test.
- Honest semantics are encoded in tests (missing values, step 0, WAT days, grid mismatch refusal, stale flags).

**Risks / constraints of the stack.**
- Native geospatial/meteorological dependencies (`eccodes`, `cfgrib`, `shapely`, `scipy`) complicate container builds (system libraries, wheel availability for Python 3.14); needs verification in a container image before Azure jobs.
- Very recent major versions (Next.js 16 / React 19 / MapLibre GL 6 ESM-only / xarray 2026) are pinned; upgrades should be deliberate.
- SQLite and in-process cache do not scale to multi-worker/cloud deployments; they are development substitutes with a planned replacement path.
- Client-side grid rendering keeps infra cost near zero but shifts performance work to the browser; unmeasured on low-end Android.
- Windows PowerShell is the current development shell; POSIX commands and container parity are untested so far.

## 5. Comparison with the documented architecture

| Architecture area | Documented baseline | Implemented in milestone 1 | Status |
| --- | --- | --- | --- |
| External data | ECMWF Open Data, NOAA/NCEP GFS, EUMETSAT, NiMet subject to access | ECMWF IFS Open Data 0.25° (range requests) and NOAA GFS 0.25° (NOMADS filter) integrated. Satellite and NiMet feeds not integrated. | Partial (forecast models aligned) |
| Asynchronous processing | Ingestion/processing off user request path | Pipeline runs offline via workers/CLI; API only reads published artifacts; request-time GRIB/processing impossible by design | Aligned (orchestration is sequential CLI, not queued jobs) |
| Ingestion | Discover cycles, download, verify integrity, retry | Cycle discovery with completeness probes; GFS filtered per-step requests; ECMWF `.index`/range requests; bounded retries/backoff; GRIB magic/trailer, ecCodes scan, metadata, units/levels, grid coverage, step-variable completeness checks | Aligned |
| Processing | Decode GRIB2, subset Nigeria, normalise units, derive fields, interpolate | cfgrib/xarray decode; 2–16°E × 3.5–15°N 57 × 47 grid at 0.25°; Kelvin→°C; RH Magnus derivation (ECMWF); wind speed/direction from u/v (interpolating u/v first); precipitation intervals from cumulative/windowed accumulations; bilinear/nearest extraction; state overview aggregation with shapely point-in-polygon | Aligned |
| Storage separation | Raw files, multidimensional datasets, tiles, metadata in blob/object storage; Zarr/COG/tiles; PostgreSQL/PostGIS | Separate raw GRIB, processed NetCDF + metadata/overview JSON, DB product rows; local storage driver behind protocol. No Zarr/COG/tiles, no PostGIS geometry, no Azure Blob yet. | Partial |
| Map products | Raster tiles / vector products / chunked datasets; `/maps/tiles/{z}/{x}/{y}` | Compact 3-hourly grid JSON (`/maps/frames`, `/maps/field`) rendered client-side onto MapLibre canvas overlay; no tile endpoint | Deliberate deviation (ADR-004) |
| Publication & lifecycle | DISCOVERED → DOWNLOADING → VALIDATING → PROCESSING → PUBLISHED; FAILED/EXPIRED/SUPERSEDED; keep last good run; idempotent; per-product status | All statuses defined; orchestrator records failures, supersedes previous published run, preserves last good run, skips unchanged published runs, records per-product rows and `processing_jobs` schema. `EXPIRED` not yet set automatically; no dead-letter queue. | Mostly aligned |
| API | `/api/v1`, consistent envelope, stable error codes, explicit metadata; endpoints health, locations/search, states, lgas, weather overview/point/hourly/daily, models, runs, compare, maps/layers, maps/tiles, alerts | Base path, `{data, meta}` / `{error, meta}` envelopes, stable error codes documented in `docs/API.md`, provenance on all weather/map data; implemented health, locations states/places/search, weather overview/point/hourly/daily, models, models/runs, models/compare + compare/field, maps layers/frames/field, geo states/countries/places, data/sources, alerts (explicitly empty, `official_feeds_integrated: false`); **`/locations/lgas` returns 501**, **`/maps/tiles` absent** | Mostly aligned (deliberate deviations documented) |
| Caching | Redis cache | In-process TTL cache (`NWI_CACHE_TTL_SECONDS`) + gzip middleware | Partial (local substitute) |
| Presentation | Next.js, TypeScript, MapLibre GL, deck.gl, ECharts | Next.js/TS/MapLibre GL/ECharts implemented; deck.gl deferred; 5 pages; dark navy/slate/cyan visual language; per-variable legends; reduced motion; text/tabular alternatives; mobile-first CSS | Aligned except deck.gl and cloud hosting |
| Operations | Azure Monitor, Application Insights, Key Vault, CI/CD, budget alerts | stdout/stderr logs, env-only secrets, `.env.example`. No cloud monitoring, Key Vault, CI/CD or budget resources. | Deferred |
| Deployment topology | Web (Static Web Apps/App Service/Vercel), API + jobs (Container Apps), PostgreSQL Flexible Server, Blob, Redis, Key Vault | Local processes only: API on Uvicorn, web via `next start`, pipeline CLI. Nothing provisioned or deployed. | Deferred (planned mapping in RUNBOOK) |
| Monorepo layout | apps/web, apps/api, workers/{ingestion,processing,mapping,scheduling}, packages/{shared-types,weather-utils,map-config,ui}, infrastructure/{docker,azure,database,storage}, datasets/{geography,parameter-config}, docs, scripts, tests, docker-compose.yml | apps/{web,api}, workers/{ingestion,processing,scheduling}, packages/weather-utils, datasets/{geography,parameter-config}, docs, scripts, tests created. No `workers/mapping`, no separate shared-types/map-config/ui packages (folded into web lib/components and config), no `infrastructure/`, no `docker-compose.yml`. | Partial |
| Data model | states, lgas, locations, weather_models, forecast_runs, forecast_products, parameter_definitions, processing_jobs, data_sources, alerts, users/preferences | Implemented tables: weather_models, data_sources, forecast_runs, forecast_products, processing_jobs, states, locations, alerts. No lgas, no users/preferences, no parameter_definitions table (parameter config is versioned JSON). States/locations seeded idempotently (37/72). Boundary geometry served from GeoJSON files, not PostGIS. | Partial (by design for milestone) |
| Security/ops | Managed identity, separate public/privileged endpoints, rate limits, CORS, least privilege, backups/restore tests, monitoring, budgets | Public read-only API only; CORS configurable; secrets via env only; `.env` gitignored. No rate limits, HTTPS edge, Key Vault, DB roles/backups or budget controls yet. | Deferred |
| Testing gates | Data, processing, API, UI, release gates | Data/processing/API gates covered by 58 offline tests (incl. bad GRIB, wrong grid, failed run preservation, daily WAT semantics, grid mismatch refusal) plus live pipeline verification. UI gate is design-verified but lacks browser automation/a11y audit; release gate not applicable until deployment. | Partial |

## 6. Gaps

**Product / PRD gaps**
1. **Forecast horizon:** milestone 1 fetches 48 h (GFS 49 hourly steps, ECMWF 17 3-hourly steps). PRD POINT-003 asks for daily forecasts up to 7 days where source data permits; only 3 WAT calendar days (two partial) are produced today.
2. **LGA coverage:** `/api/v1/locations/lgas` returns HTTP 501 `lga_dataset_unavailable`; no licensed, validated LGA/ward boundaries were available (PRD conditions LGA coverage on validated data, but national LGA exploration is still missing).
3. **Regional summaries:** national and per-state summary series exist; geopolitical-zone/regional aggregates (DASH-003 "regional summaries") are not implemented.
4. **Model/cycle selection in UI:** model selection (GFS/ECMWF/compare) works; the models page lists all cycles including superseded/failed runs, and superseded runs are readable via explicit API `run_id`, but the forecast/map workspace does not offer selecting an older cycle in the UI.
5. **Difference view:** PRD journey "Compare models" mentions inspecting a field difference view; milestone 1 shows both models side by side on a shared valid-time axis with lead-time mapping, not a numeric difference layer.
6. **Coordinate entry:** search covers states, capitals, cities and towns; clicking the map selects coordinates (and the API supports `lat`/`lon` queries), but there is no typed coordinate-input field and no geolocation-with-consent flow.
7. **No dedicated grid/geographic point search for arbitrary coordinates outside the map.**
8. **P1/P2 features not started:** satellite explorer/animation (SAT-001), official advisories feed and platform notices (ALERT-001 — only an honest empty endpoint and schema), plain-language insights (INSIGHT-001), professional profiles/Skew-T/advanced explorer/export (PRO-001).
9. **Translations:** only English is complete; Hausa, Yoruba, Igbo and Nigerian Pidgin are minimal draft key sets with fallback and an unreviewed notice. Human meteorological/terminology review has not happened.
10. **Alerts / official warnings separation:** no NiMet or other official feed is integrated; the UI and API clearly state this, so the product does not pretend to provide official warnings.

**Design / accessibility gaps**
11. WCAG 2.2 AA is targeted by design choices (contrast-oriented palette, focus styles, text alternatives, reduced motion, colour not sole carrier), but no formal audit, screen-reader walkthrough or automated accessibility test has been run. Mobile responsiveness is implemented in CSS but not verified on physical Android devices or low-end hardware.
12. No PWA/offline support, no user preference persistence server-side (locale persists client-side only), no usage analytics/measurement of success metrics.

**Architecture / engineering gaps**
13. **Tiles/map delivery:** no `/maps/tiles/{z}/{x}/{y}`, no pre-rendered raster/vector tiles, no Zarr/COG, no deck.gl. Client-side grid rendering is verified only at 57 × 47 × 17 frames on a desktop-class environment.
14. **Cloud infrastructure:** no Azure resources provisioned (Container Apps/Jobs, Static Web Apps, PostgreSQL Flexible Server/PostGIS, Blob Storage, Redis/queue, Key Vault, Application Insights/Monitor), no Dockerfiles or `docker-compose.yml`, no CI/CD pipelines, no Azure Blob storage driver.
15. **Temporal coverage / scheduling:** orchestration is a manual/one-shot CLI; no cron or scheduler, no queue, no dead-letter handling, no automatic `EXPIRED` marking, no retention/lifecycle job. Independent verification of parallel safety (SQLite, overlapping runs) is absent.
16. **Caching/scale:** in-process TTL cache only; no Redis; API latency under concurrency and performance targets (LCP < 2.5 s p75, API < 500 ms p95, 99.5% availability) are unmeasured.
17. **Security hardening:** no rate limiting, HTTPS termination, managed identity/Key Vault, least-privilege DB roles, backups/restore drills, admin/privileged separation (none exist yet), audit logging or dependency/container scanning.
18. **Testing gaps:** no browser E2E tests, load tests, accessibility automation, visual regression, container tests, Postgres integration tests or scheduled live-data smoke tests. Third-party deprecation warning (Starlette TestClient + httpx) is harmless but present.
19. **Geography/data:** boundaries are simplified and explicitly non-authoritative; gazetteer has 72 places and is not an official settlement register; state summaries are unweighted grid-point statistics; no population weighting. No observations/verification dataset is integrated, so no verification scores or accuracy claims exist.
20. **Documented modules not separately created:** `workers/mapping`, `packages/shared-types`, `packages/map-config`, `packages/ui`, `infrastructure/` (these concerns currently live inside the web app, `nwi_core` and `datasets/parameter-config`).

## 7. Technical and scientific risks

| Risk | Likelihood / impact | Current mitigation / evidence | Remaining exposure & next step |
| --- | --- | --- | --- |
| Provider outage or catalogue change (GFS NOMADS, ECMWF Open Data) | Medium / High | Adapter settings, bounded retries, validation failure recorded, last good cycle kept and age shown; live ingestion proven for both providers | No automated schedule/monitoring. Add scheduled jobs, freshness alerting and a provider-status runbook; test failure paths against real outages. |
| ECMWF Open Data terms/attribution non-compliance | Low / High | Required attribution string embedded in config, API provenance, `/data/sources`, `/maps/layers`, UI; CC BY 4.0 + ECMWF Terms URL recorded | Legal review before public launch; confirm attribution display meets ECMWF guidance. GFS public domain; Natural Earth public domain. |
| Long-run performance / storage growth (raw GRIB, NetCDF, tiles, egress) | Medium / High | 48 h scope; subsetting; measured ~42 MB raw + ~13 MB processed per cycle pair; gzip responses | Longer horizons (7-day daily target) and tile products would multiply volume. Measure in Azure cost prototype and set lifecycle/retention rules before recurring jobs. |
| Precipitation semantics misread or mis-derived | Medium / High | Distinct `precipitation_interval_mm` vs `precipitation_3h`; accumulation not rate/probability; window-aware GFS derivation; missing inputs → null; step-0 null; daily totals only when exact WAT day tiling; tests pin all rules | ECMWF daily precipitation totals are `null` at 3-hourly cadence — users expecting daily rain numbers for ECMWF may see this as a defect; messaging must remain clear. Validate GFS APCP window edge cases across cycles (e.g. cycles where the 0–3 h anchor is missing). |
| Derived-variable divergence between models | Medium / Medium | ECMWF RH derived via Magnus from T/2d and disclosed; wind derived identically from u/v for both; comparison limited to comparable parameters | RH is not a direct ECMWF output; model comparison of RH is a comparison of derived fields. Keep disclosure in UI/provenance; consider independent scientific review of the Magnus constants used. |
| Model grid changes / mismatch | Low / High | Per-run grid metadata; comparison refuses non-identical grids (422 `grid_mismatch`); point extraction validated inside grid | If a provider changes resolution/domain, comparison will (correctly) refuse until a regridding decision is made; monitoring should catch unexpected validation failures. |
| Forecast values presented as observations or official warnings | Medium / High | `is_observation: false`, disclaimers in API/UI, no observation integration, alerts endpoint says official feeds not integrated, independence disclaimer | Public messaging and design review must keep these labels prominent as features expand (alerts/P1 is highest risk area). |
| Time-zone / daily aggregation errors | Low / High | UTC storage, WAT fixed UTC+1 (no DST), WAT-day grouping, partial flags, crossing-midnight exclusion, step-0 skip; 58 tests incl. WAT boundary cases | Horizon-limited daily view (3 days, mostly partial). Extend tests across multiple cycles and longer horizons. |
| Missing-data mishandling | Low / High | Null preserved end-to-end; bilinear null propagation; missing step reporting; map missing counts/reason; tests on injected missing cell | Client interpolation/rendering of null cells and animation with mixed missing frames needs visual QA on more scenarios. |
| Map payload/client rendering performance on low-end Android | Medium / Medium | 57 × 47 grid; ~17 KB JSON per field frame uncompressed (gzip enabled); canvas overlay; no external tiles/fonts | Unmeasured on real devices/variable networks. Profile on target devices; consider tiles/compressed frame delivery and deck.gl only after measurement. |
| Browser/visual regressions | Medium / Medium | Typecheck, build, 23 unit tests for pure helpers | No E2E/browser automation or cross-browser test matrix yet. Add Playwright-based smoke tests. |
| Accessibility non-compliance | Medium / Medium | Design tokens, ARIA labels, text alternatives, reduced motion, focus styles | Formal WCAG 2.2 AA audit and screen-reader/keyboard testing pending. |
| Translation errors (safety-critical wording) | Medium / High | Non-English locales ship as draft with English fallback and visible unreviewed notice | Fluent-speaker + meteorological review required before enabling; do not expose translated warnings until reviewed. |
| Unverified model accuracy claims | High / Medium | No accuracy claims anywhere; comparison notes say differences are not model errors and no verification exists | No ground observations secured. Pursue observation partnership; until then keep verification absent and avoid implied skill claims. |
| Geography inaccuracy / licensing | Medium / Medium | Natural Earth public domain pinned v5.1.2; simplified geometry labelled non-authoritative; LGA absent (501) | Gazetteer is not exhaustive/official; boundary simplification may affect state aggregation at edges. Acquire validated LGA dataset with licence. |
| Native dependency/container build breakage | Medium / Medium | Versions pinned and working locally (Python 3.14, Node 24) | ecCodes/cfgrib/shapely native libs must be validated in container images; pin base images and test builds in CI. |
| SQLite single-writer / in-process cache limits | Medium / Medium | Single local process usage; DB abstraction; artifacts immutable | Concurrent jobs/API workers will need PostgreSQL and shared cache; document and enforce one pipeline instance locally. |
| Secrets/security exposure on deployment | Medium / High | Env-only settings, `.env` gitignored, `.env.example` safe defaults, no credentials in repo | Rate limiting, HTTPS, Key Vault/managed identity, DB least privilege, backups, dependency scanning remain pre-deployment gates. |

## 8. Infrastructure and cost considerations

**Current spend.** Zero cloud spend: everything runs locally. Data providers and geography are free/open (GFS public domain; ECMWF Open Data CC BY 4.0; Natural Earth public domain), with no API keys or paid basemap.

**Measured local footprint (one 48 h cycle per model, live data):**

| Item | GFS | ECMWF | Notes |
| --- | --- | --- | --- |
| Raw input | ≈ 1.4 MB (49 filtered GRIB2 files ≈ 1.1 MB + 0.34 MB manifest) | ≈ 40.9 MB (17 selected GRIB2 files ≈ 40.8 MB + 0.09 MB manifest) | ECMWF dominates raw volume because whole selected messages are downloaded by range request |
| Processed dataset | ≈ 9.2 MB `forecast.nc` + 8.8 KB metadata + 0.23 MB overview | ≈ 4.4 MB `forecast.nc` + 6.7 KB metadata + 0.23 MB overview | 49 vs 17 native steps on 57 × 47 grid |
| Database | SQLite file ≈ 0.16 MB | | Metadata/run products only; tiny |
| API payloads (uncompressed) | map field ≈ 17 KB; hourly point ≈ 17 KB; daily point ≈ 6 KB | | Overview (37 states) ≈ 150 KB; states GeoJSON ≈ 95 KB; gzip enabled for ≥ 1 KB bodies |

**Extrapolated volume (estimate, before retention rules):** at 4 cycles/day per model with 48 h horizon, raw ≈ 0.17 GB/day (≈ 61 GB/year) and processed ≈ 0.054 GB/day (≈ 20 GB/year); the database stays small. Extending the horizon toward 7-day daily coverage, adding more variables/levels or pre-rendered tile products would increase raw, processed and egress volumes; these must be re-measured before committing to a launch date (the Implementation Plan makes the same point).

**Planned Azure topology and cost drivers** (from the architecture document; none provisioned):

- **Web:** Azure Static Web Apps / App Service / Container Apps (or Vercel) — mostly fixed low cost at modest traffic; Next.js server needed for rewrites/SSR if not statically exported.
- **API:** Azure Container Apps — consumption scaling; cost driven by request volume, min replicas (can scale to zero in non-production), and egress.
- **Ingestion/processing:** Container Apps Jobs — scheduled 8×/day (4 cycles × 2 models); jobs stop when done, so cost tracks execution time; images with ecCodes/cfgrib are larger (slower cold pulls) — cache images or use a smaller base.
- **Database:** Azure Database for PostgreSQL – Flexible Server — fixed monthly cost even when idle; choose the smallest burstable tier that supports PostGIS once LGA geometry is added; verify region availability. For the cost prototype, consider starting on a lower tier or delaying Postgres until multi-user access is needed, while keeping local SQLite parity tested.
- **Object storage:** Azure Blob Storage — cheap for tens of GB; lifecycle rules to cool/delete superseded raw and processed cycles dominate long-run cost control.
- **Cache/queue:** Azure Managed Redis / queue — optional until concurrency/caching needs are measured; in-process caching covers milestone 1. Confirm current service availability and pricing in the chosen region.
- **Secrets/monitoring:** Key Vault (low fixed cost), Log Analytics/Application Insights (ingest/retention are the drivers — set daily caps and retention).
- **Network/egress:** map field and overview responses dominate outbound bytes; gzip and cache headers help; avoid external map tiles/fonts (already avoided). Budget alerts, quotas and a monthly budget ceiling must be configured before enabling recurring jobs.

**Operational cost controls.** Budget alerts and resource quotas from day one of cloud deployment; scale-to-zero for jobs; short retention (e.g. 2–3 published cycles hot, archive/delete superseded); gzip; in-process/Redis caching; avoid idle PostgreSQL where possible (or use smallest tier); monitor storage growth, egress and job duration; use Azure for Students credits if eligible (referenced by the architecture document) with the same controls.

## 9. Prioritised roadmap

The Implementation Plan's 16-week schedule is retained as the reference, re-estimated after this prototype as the plan itself advises. Milestone 1 (equivalent to the first vertical slice in "Immediate first-week actions" plus parts of weeks 1–11) is done. Suggested priority order for what follows:

**P0 — finish MVP credibility and production readiness**
1. **Scheduling + observability:** containerise API and workers; scheduled Container Apps Jobs after each provider cycle with bounded retries, dead-letter handling and automatic `EXPIRED`/retention; alerting on provider failures, stale data and processing lag. *Exit:* hands-off publishing across multiple consecutive real cycles, with a tested failure cycle preserving the last good run.
2. **Azure data services:** implement Azure Blob storage driver; provision PostgreSQL Flexible Server + PostGIS (with schema migrations, backups and a tested restore); shared Redis cache/queue when needed. *Exit:* parity smoke tests on Azure integration environment; secrets in Key Vault; budget alerts and quotas enabled.
3. **CI/CD and security gates:** automated pytest/vitest/typecheck/build, container build checks (especially ecCodes/cfgrib), dependency/image scanning, rate limiting, HTTPS, restricted CORS, least-privilege DB roles, rollback procedure. *Exit:* release checklist and rollback drill.
4. **Extend horizon to support 7-day daily outlooks** where provider data permits (GFS to 168–240 h, ECMWF Open Data steps); adjust ingestion volume, map frames, retention and daily aggregation flags; measure cost/time. *Exit:* 7-day daily view for both models with honest cadence/coverage flags and measured footprint.
5. **LGA dataset acquisition:** select, licence-check and import validated LGA boundaries/gazetteer; add spatial tables and state/LGA endpoints replacing the 501; LGA search/summaries. *Exit:* licensed, validated LGA coverage with provenance.
6. **Accessibility, mobile and browser QA:** WCAG 2.2 AA audit (keyboard, screen reader, contrast, reduced motion), Playwright E2E coverage of core journeys, low-end Android/network testing; optimise LCP/API latency against PRD targets with load tests. *Exit:* audit findings resolved, E2E suite in CI, performance report.
7. **Localization review:** fluent-speaker and meteorological review of Hausa, Yoruba, Igbo and Nigerian Pidgin; remove unreviewed notices only after sign-off. *Exit:* reviewed locale strings and review sign-off record.

**P1 — professional depth and trust**
8. **Model cycle selection in UI and comparison difference view:** choose explicit runs/cycles; numeric difference layer on common valid-time frames with clear non-verification labelling.
9. **Map delivery performance prototype:** measure tile vs grid JSON; decide COG/PMTiles/raster/vector tiles, deck.gl adoption; add pre-rendered/cached frame products if warranted.
10. **Geopolitical-zone/regional summaries and richer gazetteer** (coordinate search UX, geolocation consent, more towns).
11. **Official alerts separation:** integrate authorised NiMet/official feeds with explicit official vs platform-notice labelling, expiry and source tracking; never fabricate warnings.
12. **Satellite products (P1)** subject to licence/attribution terms; cloud animation.

**P2 — later**
13. **Observation partnership and forecast verification** (depends on securing ground observations): verify and publish skill metrics responsibly.
14. **Insights (P1/P2):** data-grounded plain-language summaries with human-reviewed templates.
15. **Professional workspace (P2):** Skew-T/profiles, advanced parameter/level explorer, data export.
16. **Historical/reanalysis explorer and PWA/offline readiness.**

## 10. First milestone: exact scope, work completed and verification record

### Milestone definition

Deliver one real model run from each provider (GFS and ECMWF) through the complete chain: discover → download valid GRIB2 → validate → subset to Nigeria → normalise/derive into a usable published dataset → expose through the versioned API → render in the frontend vertical slice, for a 48 h horizon with native hourly/3-hourly steps where the source permits, plus offline tests. Also complete the assessment in sections 1–9 above.

### What was implemented and run

1. **Provider ingestion and validation (live):**
   - GFS `gfs-20261227T12Z` (initialised 2026-12-27 12:00 UTC): 49 hourly steps (0–48 h) retrieved via NOMADS GRIB filter, validated, `PUBLISHED`, 48 h horizon.
   - ECMWF IFS `ecmwf-20261227T06Z` (initialised 2026-12-27 06:00 UTC): 17 three-hourly steps (0–48 h) retrieved via Open Data index + HTTP range requests, validated, `PUBLISHED`, 48 h horizon.
   - Validation checks: GRIB magic/trailer, ecCodes scan, metadata init/valid consistency, expected variables/levels/units, grid bbox coverage, step completeness; failures recorded `FAILED` without replacing the published cycle (covered by tests).
   - Live processed artifacts: 57 × 47 grid (2,679 points) at 0.25°, 17 three-hourly map frames per model; both models `PUBLISHED`; `python -m nwi_scheduling status` confirmed persisted state.

2. **Processing and API:**
   - NetCDF datasets, `metadata.json` (including grid, steps, layers, missing/precipitation/derived-field records, manifest and validation references, disclaimers) and `overview.json` written under `data/processed/<model>/<run_id>/`; product rows in DB.
   - FastAPI app with all endpoints listed in `docs/API.md` (stable error codes; `{data, meta}` / `{error, meta}` envelopes). Verified against live data via TestClient probes and over local HTTP (below).
   - Scientific rules verified live and by tests: Kelvin→°C units; ECMWF RH derived via Magnus; wind derived from u/v (calm direction null); GFS precipitation interval sums vs ECMWF cumulative differences; step-0 precipitation null and reported unavailable on maps/comparison; missing values preserved; WAT daily grouping; contiguous/split rules; freshness status; superseded readability; failed run refusal; grid mismatch refusal; `hourly_complete` false for ECMWF with explicit cadence notes.

3. **Frontend (Next.js):**
   - Pages: `/` national overview (summary, map preview, state/city table, freshness/provenance), `/forecast` (search, location resolution, current snapshot at lead 0, hourly chart tabs with native-step cadence messaging, daily WAT cards with precipitation coverage/notes, provenance and disclaimers), `/maps` (GFS/ECMWF/compare; 4 layers with served legends; timeline and playback with reduced-motion and pause-on-interaction; opacity; wind arrows toggle; missing-frame messaging; compare side-by-side on shared common valid times with lead mapping; point pick; provenance), `/models` (model catalogue, runs lifecycle including superseded/failed, parameters, comparison compatibility table), `/data` (sources, licences, attribution, methodology, disclaimers), `not-found`.
   - Theme: deep navy background, slate surfaces, atmospheric cyan accent, system Inter-like sans; no external fonts/basemaps/keys. Accessibility affordances: ARIA labels, table/text alternatives, focus styles, reduced motion; i18n with English complete and draft locales marked unreviewed.

4. **Science/edge fixes made during verification:**
   - `ForecastService.build_daily` originally counted the lead-0 entry (valid at init, precipitation structurally null) as an accumulation interval ending at init, inflating daily precipitation coverage and interval counts. Fixed to skip `lead_hours <= 0`. Verified before/after: GFS first partial day coverage 12.0 → 11.0 h (intervals 12 → 11); ECMWF first day 18.0 → 15.0 h (6 → 5 intervals); other days unchanged. Tests now pin exact values.
   - `wind_direction_from_components` now returns NaN/null for calm winds (`u = v = 0`) instead of an undefined `0°`; tests updated.

5. **Tests and checks actually run (latest results):**
   - `.\.venv\Scripts\python.exe -m pytest -q` → **58 passed, 1 warning** in 18.78 s (warning: third-party Starlette `TestClient` httpx deprecation). Covers science conversions/wind/RH/interpolation/precipitation/time/freshness, ingestion validation and GRIB failure cases, DB seeding counts (37 states, 72 places, 2 models, 3 data sources; idempotent), run/product persistence, daily WAT aggregation (lead-0 exclusion, full/partial day totals 12.0 mm synthetic, crossing-midnight exclusion 15/21/6 h coverage, missing interval → null, all-missing instantaneous → null), and API contracts against the offline synthetic fixture (envelopes, errors, models/runs, locations/search/geo/LGA 501, point/hourly/daily GFS vs ECMWF, map layers/frames/field + missing cells + wind companion + precip lead 0 unavailable, overview, sources, alerts, comparison compatibility/common times/lead offsets/compare field/grid mismatch, superseded/failed run behaviour, OpenAPI/docs).
   - `npm test` in `apps/web` → **23 passed** (1 file) via Vitest 5.1.2.
   - `npx tsc --noEmit` in `apps/web` → clean.
   - `npm run build` in `apps/web` → succeeded (Next.js 16.5.3, 7 static pages generated); no frontend source changes since this build.

6. **Local end-to-end HTTP verification (live data, no deployment):**
   - Started `nwi-api` on `127.0.0.1:8000` and `next start` on `127.0.0.1:3000` (background processes, later stopped).
   - Web routes `/`, `/forecast`, `/maps`, `/models`, `/data` returned HTTP 200 with page title "Nigeria Weather Intelligence"; `/definitely-not-a-page` returned 404.
   - Through the web origin's `/api/*` rewrite: `/api/v1/health` → `status=ok`, published runs `gfs-20261227T12Z` and `ecmwf-20261227T06Z`; `/api/v1/models` → 2 models, 4 map layers; `/api/v1/weather/daily?model=gfs&location_id=lagos-ng-la` → 3 days, first day partial 11/24 with 11.0 covered hours and null total, 2026-12-28 complete with 0.54 mm total; ECMWF daily → coverage 15.0/21.0/6.0 h and null totals; `/api/v1/maps/field?model=gfs&layer=temperature_2m&lead_hours=3` → available, 0 missing / 2,679 points, first value 30.7 °C; `/api/v1/models/compare` → 15 common 3-hourly frames, GFS lead 0 vs ECMWF lead 6 at 2026-12-27T12:00Z, running to 2026-12-29T06:00Z (GFS lead 42 / ECMWF lead 48); `/api/v1/locations/lgas` → HTTP 501.
   - Additional live probes (TestClient) confirmed overview (37 state series), hourly cadence/missing steps, map wind companion, compare field, search and error envelopes on the real dataset.

7. **Documentation and configuration:** `README.md`, `docs/ASSESSMENT.md` (this report), `docs/ARCHITECTURE_DECISIONS.md` (ADR-001…015 and deferred decisions), `docs/DATA_SOURCES.md`, `docs/API.md`, `docs/RUNBOOK.md`, `datasets/geography/GEOGRAPHY_SOURCES.md`, `.env.example`, `.gitignore`.

### Explicitly not verified / not done

- **No deployment** to Azure or any cloud; no Azure resources, domains, HTTPS, Key Vault, monitoring or CI/CD exist.
- **No git commit** has been made; all files are uncommitted on `main` in the newly initialised repository.
- **No real browser automation** (Playwright/Cypress), visual regression, screen-reader or formal accessibility audit; HTTP responses and build/typecheck/tests were verified, and layout/responsiveness was authored by CSS but not device-tested.
- **No load, latency or low-end device performance measurements**; PRD performance/availability targets are unverified.
- **No live-provider failure injection during the live run** (failure paths are covered by synthetic/unit tests).
- **No cloud container build** of the Python stack was performed (native ecCodes/cfgrib libraries need verification in Docker).
- **No third-party translation review** of the four draft locales.
- **No observation-based verification or accuracy claims**; none were attempted.
