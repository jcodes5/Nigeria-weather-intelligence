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

**Status (Phase 2 update):** Azure Blob driver implemented and covered by fake-client/Azurite-gated tests; see ADR-016. The local driver remains the default.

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

**Phase 2 update:** Alembic migrations, psycopg 3 URL normalisation and PostgreSQL JSONB support are implemented; see ADR-017. PostGIS geometry tables remain deferred.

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

**Phase 2 update:** The internal scheduler loop (`nwi-pipeline loop`), tick, retries/backoff, dead-letter job states, stale-run recovery, cross-process lock and retention (setting `EXPIRED` and deleting artifacts) are implemented; see ADR-018. External orchestration (Container Apps Jobs/cron) remains a deployment task.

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

**Phase 2 update:** Playwright browser E2E + axe scans, mobile 390 px overflow checks, keyboard/skip-link checks, reduced-motion checks and lab web-vitals probes are implemented; MapLibre GL 6's worker is self-hosted and loading-state layout reserves reduce CLS. Screen-reader walkthroughs, physical devices and low-end Android testing remain pending; see ADR-020.

---

## ADR-015 — Offline deterministic test fixture

**Context.** Tests must not depend on live provider availability, network state, the machine clock, or the gitignored `data/` directory produced by live runs.

**Decision.** `tests/synthetic.py` builds a temporary SQLite database, local storage, synthetic xarray datasets, metadata and overview artifacts for a GFS run (hourly steps, one injected missing NE-corner cell at lead 3 h, a superseded run and a failed run) and an ECMWF run (3-hourly steps), plus state/location rows. Science, validation, database, daily and API tests use this fixture; API tests use `create_app(settings, db=..., storage=...)`, not the module-level live app. Live verification is done separately against real cycles and reported as such.

**Consequences.** `pytest -q` runs in ~19 s with 58 passing tests and one third-party Starlette/httpx deprecation warning. Synthetic values are clearly test-only and never enter production data paths. Future work should add contract tests for Postgres and browser E2E tests separately.

**Phase 2 update:** The fixture now also drives the Playwright E2E fixture API (`scripts/e2e_fixture_api.py`) and the load probe; the Python suite has grown with migrations, storage, operations and health tests (see `docs/PHASE2_REPORT.md` for exact final counts), and PostgreSQL/Azurite integration tests are env-gated.

---

## ADR-016 — Object storage portability: LocalStorage and Azure Blob Storage

**Context.** ADR-002 deferred the Azure Blob driver and noted that production code still used local paths for xarray/cfgrib reads. Phase 2 needed PostgreSQL/Azure parity for local Docker testing (Azurite) and future Azure deployment without provisioning cloud resources.

**Decision.**
- Keep the `ObjectStorage` protocol in `nwi_core.storage` with `write_file`, `materialize` (context-managed local path), `delete`, `delete_prefix`, `list_keys`, `check`, and JSON/bytes helpers. Keys are relative POSIX paths; `normalize_key` rejects empty keys, `.`/`..` traversal segments, backslash-normalises, strips leading slashes and rejects `:` in the first segment.
- `LocalStorage` roots keys under `NWI_DATA_DIR`. `AzureBlobStorage` supports either a connection string (Azurite or account key) or `NWI_AZURE_STORAGE_ACCOUNT_URL` + `DefaultAzureCredential` (managed identity), applies an optional `NWI_AZURE_STORAGE_PREFIX`, is compatible with Azurite, lazy-imports Azure SDKs, and cleans up temporary downloads after `materialize`.
- Pipeline/processing/API code reads artifacts through `materialize()` and writes through `write_file()`; the previous production coupling to `LocalStorage.path()`/`ensure_parent()` was removed. `get_storage()` selects `local` or `azure_blob` from `NWI_STORAGE_DRIVER`.
- `GET /api/v1/health` calls `storage.check()`; a failed check yields `status: degraded` and `storage_unavailable` warning.

**Consequences.**
- Localhost defaults are unchanged and need no cloud account; Docker Compose can exercise the real Azure Blob API locally via Azurite.
- Remote reads download a temporary copy (disk/latency cost), not streaming/range reads; acceptable for the current 57 × 47 / 48 h artifacts. Revisit if artifacts grow substantially.
- Azure SDK packages (`azure-storage-blob`, `azure-identity`) live in the `[azure]`/`[all]` extras and are installed in the container image; local tests without extras still work through the fake client/local driver.
- The driver attempts to create a missing container on initialisation but does not rely on that succeeding (managed identities may lack create rights); `check()` reports a clear error if the container/credentials are wrong.
- Azurite and managed-identity paths are covered by tests/fakes, and the env-gated live Azurite contract test passed locally (1 January 2027); live Azure provisioning has not been done.

---

## ADR-017 — PostgreSQL portability and Alembic schema migrations

**Context.** ADR-003 deferred migrations and PostgreSQL support. Production/cloud parity requires reproducible schema creation, PostgreSQL JSON types, and a safe alternative to the development `create_all` convenience.

**Decision.**
- Use SQLAlchemy 2 with `psycopg` 3 for PostgreSQL; `normalize_database_url` maps `postgres://`, `postgresql://` and `postgresql+psycopg2://` URLs to `postgresql+psycopg://`. Non-SQLite engines use `pool_pre_ping=True`.
- Define a `JSONColumn` type that uses PostgreSQL `JSONB` and SQLite JSON. All 8 tables and indexes are captured in Alembic revision `1d2e482d300c` (`migrations/versions/1d2e482d300c_initial_schema.py`).
- `NWI_DATABASE_AUTO_CREATE` stays `true` for local development convenience but production sets it `false` and runs `alembic upgrade head` first (Compose `migrate` service; migration is a prerequisite for API/worker). `init_database` still seeds reference data idempotently.
- `migrations/env.py` resolves the database URL from `-x url=...`, `alembic.ini`, then `Settings`; supports offline SQL generation and SQLite/PostgreSQL online runs. The local `data/nwi.db` is stamped at head.

**Consequences.**
- One schema definition path for local SQLite and PostgreSQL; migrations are reviewable and reversible for the initial schema (verified upgrade/downgrade on SQLite and offline PostgreSQL DDL showing `JSONB`).
- Schema evolution now requires an Alembic revision. Development databases created before Alembic must be stamped/migrated deliberately.
- PostgreSQL live tests are env-gated (`NWI_TEST_POSTGRES_URL`); they passed locally against the Compose PostGIS container on 1 January 2027, and CI runs them against a PostGIS service container. No PostgreSQL server was provisioned in Azure.
- JSONB is used for metadata/overview fields, but PostGIS geometry tables and spatial indexes remain deferred (state geometry stays GeoJSON; aggregation uses shapely).
- `create_all` can still create tables in development; production must not rely on it.

---

## ADR-018 — Operations hardening: locks, retries, scheduler, retention and health

**Context.** ADR-012 deferred retries/dead-letter handling, recovery and retention; the production plan calls for idempotent scheduled jobs, safe recovery, stale-data indicators and cost control. Phase 2 needed these locally without adding cloud queues.

**Decision.**
- **Structured logging** (`nwi_core.logging`): JSON-lines by default (`NWI_LOG_JSON=true`) with timestamp, level, logger, message and optional fields (`event`, `request_id`, `method`, `path`, `status_code`, `duration_ms`, `run_id`, `model_id`, `job_id`, attempts, status, deleted objects). API request middleware echoes/generates `X-Request-ID`, logs `http.request`, and adds `X-Content-Type-Options`/`Referrer-Policy` headers.
- **Pipeline lock** (`nwi_core.locking`): PostgreSQL session advisory lock key `0x4E574950` or atomic SQLite lock file `NWI_DATA_DIR/.pipeline.lock` with stale takeover after `NWI_PIPELINE_LOCK_STALE_MINUTES`. Shared by `run` and scheduler ticks.
- **Retries/dead-letter**: each ingest/process/recovery stage retries up to `NWI_PIPELINE_MAX_ATTEMPTS` with exponential backoff; exhausted jobs are marked `DEAD_LETTER`, retryable attempts `RETRYING`, successes `SUCCEEDED`; runs remain `FAILED` without replacing the published cycle.
- **Stale-run recovery**: `recover_stale_runs` reprocesses abandoned `VALIDATING`/`PROCESSING` runs older than `NWI_PIPELINE_STALE_RUN_MINUTES` only if newer than the model's current published run.
- **Scheduler**: `scheduler_tick` runs lock → recovery → retention → ingest/process and returns `ok`/`busy`/`degraded`/`failed`; `scheduler_loop` repeats at `NWI_PIPELINE_LOOP_INTERVAL_MINUTES`, catches per-tick exceptions and is the container worker entry point. CLI adds `retention [--dry-run]`, `tick`, `loop [--once] [--max-iterations]`.
- **Retention** (`nwi_scheduling.retention`): never touches the current published run; keeps at least `NWI_RETENTION_KEEP_SUPERSEDED_PER_MODEL` superseded cycles and only expires superseded/FAILED/abandoned runs older than `NWI_RETENTION_OLDER_THAN_HOURS`; deletes raw/processed objects through the storage driver, marks products `EXPIRED` and sets run status `EXPIRED` with audit metadata. Explicit API requests for expired runs return 410 `run_expired`.
- **Health/freshness**: `/api/v1/health` checks database and storage, reports latest published run, data age, freshness, stale models and warnings (`stale_forecast:<model>`, `no_published_runs`, `storage_unavailable`); storage failure yields `degraded`, database failure 503 `database_unavailable`.

**Consequences.**
- Overlapping manual/scheduled runs are prevented across processes; crashed runs recover without letting an old cycle supersede a newer one.
- Retention is automated in scheduler ticks and via CLI; expired runs remain auditable but artifacts are gone (by design).
- No Redis/shared cache or external queue: only one pipeline holder runs at a time and API cache remains per-process. Scheduler loop is a single process managed by container restart policy.
- No metrics/tracing/alerts backend yet; health fields are designed to be polled by Azure Monitor/alerting later.
- Recovery/retry/retention paths are covered by offline tests; the Compose worker also passed an idempotent rerun and retention dry run locally on 1 January 2027. No cloud scheduling exists yet.

---

## ADR-019 — Local containerisation, Compose parity and CI

**Context.** The architecture baseline targets Azure Container Apps/Jobs; Phase 2 is local-first with no cloud provisioning. Developers need a reproducible local stack and CI that matches production packaging.

**Decision.**
- Root `Dockerfile`: Python 3.12-slim, installs local packages (`weather-utils[all]`, ingestion, processing, scheduling, API), runs as non-root user `nwi`, `NWI_DATA_DIR=/data`, default command `nwi-api`; used by API, migration and worker services. ecCodes native libraries come from the Linux `eccodeslib` wheel, confirmed by the local image build and live pipeline run.
- `apps/web/Dockerfile`: node:22-alpine multi-stage build using `npm ci`, Next.js `output: "standalone"`; `NWI_API_INTERNAL_URL` is a build arg (default `http://api:8000` for Compose) because Next.js bakes rewrites at build time. Copies `.next/standalone`, `.next/static` and `public`; runs as non-root `nextjs`.
- `docker-compose.yml`: PostgreSQL/PostGIS 16, Azurite Blob, one-shot `migrate` (`alembic upgrade head`), `api`, `web`, and opt-in `worker` profile (`nwi-pipeline loop`); healthchecks and named volumes; development-only credentials; no Azure resources created. `.dockerignore` files keep local data/artifacts out of build contexts. Host ports are interpolated via optional `NWI_POSTGRES_HOST_PORT`/`NWI_API_HOST_PORT`/`NWI_AZURITE_HOST_PORT`/`NWI_WEB_HOST_PORT` overrides. Container-internal PostgreSQL/Azurite settings are fixed in Compose so host `.env` values (e.g. `NWI_STORAGE_DRIVER=local`) cannot leak into containers. The Postgres healthcheck uses TCP via `127.0.0.1` to avoid racing `migrate` against the PostGIS image's temporary initdb server.
- GitHub Actions `.github/workflows/ci.yml`: `python` job with PostgreSQL and Azurite services (creates `nwi_test`, runs pytest), `web` job (typecheck, Vitest, Chromium install, production build against fixture on 8001, Playwright E2E/axe, failure report artifact), `docker` job (builds both images and validates compose).
- Secrets remain environment-only; `.env.example` documents local, PostgreSQL/Azure Blob and operational settings.

**Consequences.**
- Local Compose closely mirrors planned Azure managed services (Postgres, Blob API, migrations, API, web, scheduled worker) without cloud cost.
- Verified locally on 1 January 2027 on Docker Desktop 29.10.1: all three images built (~1.19 GB API/migrate/worker, ~341 MB web), a clean Compose stack started with `migrate` exit 0 at head `1d2e482d300c` and healthy API/web, and the worker container published live GFS `gfs-20270101T12Z` (49 steps) and ECMWF `ecmwf-20270101T06Z` (17 steps) runs to PostgreSQL + Azurite. API/web/data smoke, an idempotent rerun, retention dry run and the env-gated PostgreSQL/Azurite pytest tests (80 passed) also passed. Runtime defects found and fixed during this verification: Azure Blob SDK 12.31.1 removed `BlobClient.download_to_filename` (switched to `download_blob().readinto(...)`), PostGIS healthcheck race, host `.env` storage leakage into Compose, and host-port overrides. See `docs/PHASE2_REPORT.md` section 3.
- Remaining gaps: GitHub Actions CI is written but not yet executed on GitHub; Compose web was smoke-tested at HTTP/API level only, not with Playwright/axe against the live stack; no container runtime test on Linux CI or Azure.
- Web image must be rebuilt when `NWI_API_INTERNAL_URL` changes; for Azure it must point at the API internal URL.
- Docker Compose local credentials are intentionally simple and must never be reused in Azure. No infrastructure-as-code or deployment workflow exists yet.

---

## ADR-020 — Browser E2E, accessibility, lab performance and load QA harness

**Context.** Milestone 1 had unit tests, typecheck, build and HTTP probes but no real-browser automation, accessibility audit, layout-shift measurement or HTTP load probe. The PRD targets WCAG 2.2 AA, responsive design, reduced motion and performance awareness without unsupported capacity claims.

**Decision.**
- Add Playwright (`@playwright/test` + `@axe-core/playwright`) under `apps/web/e2e/` with a deterministic fixture API (`scripts/e2e_fixture_api.py`) backed only by `tests.synthetic` in a temporary directory, and run against the production standalone server via `scripts/start-standalone.mjs`.
- `e2e/app.spec.ts`: core page/navigation/search/forecast/map/compare/models/data journeys, error/empty states, keyboard/skip-link/focus checks, mobile 390 px horizontal-overflow checks, reduced-motion check, and axe scans across all six routes plus compare map. Resolve violations found (MapLibre canvas tab stops, label-content-name-mismatch, scrollable table regions).
- Self-host the MapLibre GL 6 worker (`public/maplibre-gl-worker.mjs` copied from `node_modules` in `predev`/`prebuild`; gitignored) and call `setWorkerUrl` because Next.js bundling broke the default worker URL.
- Add `.loading-reserve` min-height to primary loading cards to reduce loading-state Cumulative Layout Shift, and make scrollable `.table-wrap` regions keyboard-focusable with labels.
- `e2e/perf.spec.ts`: lab web-vitals probe (LCP, CLS, TTFB, DCL, load, resource/JS transfer bytes) on five pages with loose local guardrails (LCP < 6000 ms, CLS < 0.25), merging results into gitignored `test-results/vitals.json`.
- `scripts/load_test.py`: dependency-free threaded HTTP probe (default in-process synthetic fixture, round-robin across 12 GET endpoints, gzip, p50/p90/p95/p99 and error stats, optional `--json-out`). It is a local regression probe, not a production capacity claim.

**Consequences.**
- Repeatable offline browser QA/accessibility regression checks and lab vitals run locally and in CI without live providers or production data.
- Current coverage is Chromium desktop headless + 390 px viewport emulation; no WebKit/Firefox, physical devices, screen-reader walkthrough or field-network measurements. Lab vitals depend on machine/fixture and are not user-facing performance claims.
- Load-probe numbers reflect an in-process fixture on one machine; no conclusion about production concurrency/capacity.
- Playwright/axe caught and fixed real issues (worker asset, accessibility, CLS); screenshots/traces kept only on failure; report/vitals directories gitignored.
- Docker/PostgreSQL/Azurite runtime integration is verified locally (ADR-019, `docs/PHASE2_REPORT.md` section 3); Azure deployment and CI execution on GitHub remain unverified.

---

## ADR-021 — Azure Integration-stage IaC, OIDC deployment workflow and smoke gate (prepared offline)

**Context.** Phase 2 completed local container/migration/operations hardening and the Compose stack parity run. The Implementation Plan calls for an Azure Integration stage (Container Apps API/jobs, Blob Storage, PostgreSQL test instance, budget caps, short retention) and Weeks 15–16 hardening/release. No Azure resources were to be provisioned without explicit approval, so the next phase needed reviewable infrastructure and deployment automation that could be validated offline first.

**Decision.**
- Add two Bicep templates under `infra/bicep/`:
  - `foundation.bicep`: Log Analytics workspace, Storage account with shared-key/anonymous access disabled and private `nwi-data` container, ACR Basic (admin user disabled), PostgreSQL Flexible Server 16 (`Standard_B1ms`, 32 GB, 7-day backups, `AllowAzureServices` firewall rule for integration), Container Apps environment, user-assigned identities and least-privilege role assignments, action group and monthly budget alerts.
  - `apps.bicep`: internal-ingress API Container App (`ca-*-api-*`), external-ingress web Container App (`ca-*-web-*`), manual migration job (`alembic upgrade head`), scheduled pipeline tick job (`nwi-pipeline tick`, cron `30 */6 * * *` UTC), probes, scale-to-zero, and an Azure Monitor scheduled query alert for API 5xx logs.
- Use managed identity for storage and ACR access: `apiIdentity` has `AcrPull` + `Storage Blob Data Contributor` (API, migration and pipeline jobs; `AZURE_CLIENT_ID` set for `DefaultAzureCredential`), `webIdentity` has only `AcrPull`. No storage account keys. The PostgreSQL password is a secure deployment parameter stored as a Container Apps secret (`database-url`) with URL-encoding; Key Vault is not wired yet.
- Deploy in two stages via `.github/workflows/deploy-azure.yml` (`workflow_dispatch`, OIDC, GitHub environment `azure-integration`/`azure-staging`): foundation → build/push SHA-tagged API and web images (web built with `NWI_API_INTERNAL_URL=https://<api-app>.internal.<default-domain>`) → apps/jobs → migration job → optional initial pipeline tick → smoke check. Support `image_tag`, `skip_migration` and `skip_pipeline_run` for rollback/redeploy. The workflow requires `Contributor`, `User Access Administrator` and `AcrPush` on the deployment identity; no long-lived Azure credentials.
- Add dependency-free `scripts/smoke_check.py` to check pages, health (DB/storage/freshness), expected published models, models list, location search, point forecast, map frames and two-model comparison, failing on stale data unless `--allow-stale`.
- Add an `infra` CI job that builds both Bicep templates with `az bicep build` (no Azure auth).

**Consequences.**
- Locally validated on 1 January 2027 with Bicep CLI 0.50.24 (both templates exit 0, no diagnostics), YAML parse + Git Bash syntax checks across workflow shell blocks, and the smoke checker against the standalone build + synthetic fixture (11/0 with stale allowed; intentional stale failure 10/1 without it). Offline pytest remained 78 passed, 2 skipped.
- No Azure resources, role assignments, images, jobs, alerts, budgets, restore drills or rollback drills were exercised in Azure; the workflow and new CI job have not run on GitHub. Region/free-tier availability, OIDC, managed-identity pulls, internal HTTPS DNS, migration/pipeline jobs and the Log Analytics alert query require first-deployment validation.
- Integration-stage security boundaries are explicit: integration-stage PostgreSQL public access + Azure-services firewall and admin DB login; no Key Vault, VNet/private endpoints, custom domain/HSTS/WAF, rate limiting, dependency/image scanning, stale/job-failure alerts or restore drill yet. These remain public/production-launch gates.
- Detailed operating instructions are in `infra/bicep/README.md`, `docs/RUNBOOK.md` §9–§10 and `docs/PHASE3_REPORT.md`.

---

## ADR-022 — Seven-day (168 h) horizon with provider-native mixed cadence

**Context.** The PRD P0 requirement NWI-POINT-003 targets daily forecasts up to 7 days where source data permits, and `docs/ASSESSMENT.md` P0 item 4 calls for extending the horizon with honest cadence/coverage flags and measured footprint. Phase 3 prepared Azure deployment offline; the next unblocked product milestone is the 7-day horizon. Providers do not publish hourly steps across 7 days: GFS 0.25 pgrb2 is hourly through 120 h then 3-hourly; ECMWF IFS Open Data 0.25 is 3-hourly through 144 h then 6-hourly, and 06/18 UTC cycles end at 144 h.

**Decision.**
- Change the default `NWI_INGEST_LEAD_HOURS` from 48 to **168 h (7 days)**; shorter horizons (including 48 h) remain supported.
- Define explicit provider-native schedules in `gfs.py`/`ecmwf.py`:
  - GFS: hourly 0–120 h, then 3-hourly 123–168 h = **137 native steps** at 168 h; maximum 384 h; horizons above 120 h must end on a 3-hourly step.
  - ECMWF: 3-hourly 0–144 h, then 6-hourly 150–168 h = **53 native steps** at 168 h; horizons above 144 h must end on a 6-hourly step; 06/18 UTC cycles naturally fall back to 00/12 UTC cycles for 168 h because later step indexes are absent.
- Map frames are native steps on the 3-hourly grid: **57 GFS frames** (`0..168` every 3 h) and **53 ECMWF frames** (`0..144` every 3 h, then 150/156/162/168 h). No intermediate 3-hourly ECMWF frames are invented between 144 and 168 h.
- Represent cadence explicitly in shared `nwi_core.cadence` helpers and API metadata: `native_cadence_segments` and `frame_cadence_segments` (`{start_lead_hours, end_lead_hours, interval_hours}`), base `native_interval_hours`, and per-entry `interval_hours`. `hourly_complete` is true only when every hour 0..last lead exists (so a 48 h GFS run is true; a 168 h GFS/ECMWF run is false).
- Processing derives each precipitation interval over the actual native step difference (GFS 1 h then 3 h; ECMWF 3 h then 6 h) using the shortest provider APCP window for GFS. `precipitation_3h` is computed only when native intervals exactly tile a 3 h window: GFS hourly sums or native 3 h interval totals; ECMWF 3 h intervals through 144 h; ECMWF 6-hourly late frames are left missing with an explicit `missing_reason` rather than splitting a 6 h accumulation.
- Daily aggregation uses each entry's `interval_hours` and derives `steps_expected` from the native cadence schedule (including mixed-cadence transition days). WAT-day precipitation totals are still returned only when native intervals exactly tile 24 h with no missing intervals; crossing-midnight intervals are never split. The first/last partial days and non-tilable cadence days keep explicit coverage/reason flags.
- Web UI derives horizon/cadence labels from API segments instead of hardcoding 48 h or fixed cadence; timeline ticks use lead-time position; precipitation table columns show per-row intervals; the E2E/fixture API uses a 168 h synthetic run while Python unit tests keep the 48 h fixture for regression parity and add dedicated 168 h coverage.
- Update provider notes, parameter config, Bicep `ingestLeadHours` default, `.env.example`, API/DATA_SOURCES/RUNBOOK/README and Phase 4 report.

**Consequences.**
- A default 168 h cycle increases raw/processed volumes, ingestion requests and map frames substantially compared with 48 h (GFS 137 vs 49 filtered files; ECMWF 53 vs 17 steps/selected GRIB sets). Measure and account for this in storage/bandwidth/retention budgets; the live verification footprint is recorded in `docs/PHASE4_REPORT.md`.
- ECMWF 168 h forecasts are only available on 00/12 UTC cycles; 06/18 UTC cycles can still publish shorter horizons if requested explicitly. The scheduler retries later cycles; freshness/staleness labels remain unchanged.
- ECMWF 6-hourly late frames have temperature/humidity/wind but no `precipitation_3h`; compare mode likewise shows null ECMWF rainfall at those common frames. Daily precipitation totals remain sparse/null where native intervals cannot tile a WAT day, including later GFS 3-hourly intervals that cross WAT midnight.
- No schema migration is required: existing run columns and metadata JSON accommodate the longer step lists and new cadence fields; old 48 h runs remain readable with computed cadence segments.
- New tests cover provider schedules, cadence helpers, exact/missing 3 h accumulation, 168 h API/map/daily/comparison semantics and frontend formatting; existing 48 h tests continue to pass. LGA, translation review, verified observations, additional variables and Azure deployment remain open.

---

## ADR-023 — Release/security gates: rate limiting, headers, scanning, least-privilege DB role and restore drill

**Context.** `docs/ASSESSMENT.md` P0 item 3 and `docs/RUNBOOK.md` §10 require rate limiting, HTTPS/HSTS, restricted CORS, least-privilege database roles, dependency/image scanning and rollback/restore procedures before public launch. Phase 3 prepared Azure IaC but nothing is provisioned; Phase 4 delivered the 7-day horizon. The remaining unblocked gates can be implemented and verified locally first.

**Decision.**
- **Rate limiting:** add an in-process fixed-window limiter (`nwi_api.rate_limit`) for `/api/v1/*` (health, docs, root and OPTIONS exempt), returning HTTP 429 with the standard error envelope (`rate_limited`), `Retry-After` and `X-RateLimit-*` headers. Client key is the socket peer or, only when `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR=true`, the rightmost `X-Forwarded-For` entry (trusted edge value). Settings default disabled locally; Bicep enables it on the API container (`300 req/60 s`, trusted proxy mode). Middleware ordering keeps request logging, request-ID/CORS and security headers on 429 responses.
- **Headers/HTTPS/CORS:** API middleware and Next.js config add `X-Frame-Options: DENY`, `Permissions-Policy` and `Strict-Transport-Security: max-age=31536000` alongside existing headers; CORS stays GET/OPTIONS/non-credentialed with allowlist and tests for allowed/denied origins/preflight. Container Apps ingress in Azure terminates HTTPS; API stays internal-ingress only.
- **Supply chain:** CI `security` job runs `pip-audit --skip-editable` and `npm audit --audit-level=high`; Docker job runs Trivy HIGH/CRITICAL image scans (ignore-unfixed, os+library); add Dependabot config for pip/npm/Docker/GitHub Actions.
- **Least-privilege DB role:** add `scripts/provision_db_role.py` (idempotent create/update; validates role/password; grants CONNECT/schema USAGE/table+sequence DML + default privileges; revokes CREATE on `public` and write on `alembic_version`). Copy into the API/worker image. Bicep adds a manual `job-*-db-role-*` job; API/pipeline use `app-database-url`, migration/db-role jobs use `admin-database-url`; workflow requires `NWI_APP_DB_PASSWORD` and runs migration → db-role → pipeline.
- **Backup/restore and release governance:** verify local `pg_dump`/`pg_restore` drill against Compose PostgreSQL 16 (restored 9 tables, Alembic head, marker data). Add `docs/RELEASE_CHECKLIST.md` with pre-release gates, rollback via `image_tag` + skip flags, ingestion pause/faulty-product procedure, DB/storage recovery and local vs Azure-pending status; update RUNBOOK §6/§9/§10 and API docs.

**Consequences.**
- Local verification: 94 passed/2 skipped Python tests (includes 5 security + 3 DB-role script tests), 27 Vitest tests, typecheck/build, 27 browser E2E tests (including security headers), pip-audit/npm audit clean locally, Bicep build clean, workflow shell syntax clean, live PostgreSQL 16 role/permission checks and backup/restore drill passed.
- Rate limiting is **per-process** and local-default-off; a shared store (Redis) or edge limiting is required before scaling API replicas. Bicep enables it and trusts rightmost XFF, which must be verified against Container Apps logs after deployment.
- CI/Trivy/Dependabot have not run on GitHub; Trivy may report base-image findings on first run. Docker images were not rebuilt after adding the DB-role script/HSTS/rate-limit code (CI builds fresh); Compose was not re-run end-to-end in Phase 5 (only Compose PostgreSQL 16 for role/restore drills).
- Still open: Key Vault secret references, VNet/private endpoints, custom domain/WAF, Azure deployment/rollback/alert/restore drills, stale/job-failure alerts, auth/admin/audit logging, multi-replica shared cache/rate-limit store, product gaps (LGA, translations, observations, difference view).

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
10. Azure Integration deployment execution, role-provisioning automation and staging/production IaC refinements (Bicep templates and OIDC workflow are prepared and locally validated in ADR-021; nothing is deployed; Key Vault wiring remains).
11. Multi-replica shared rate-limit store/edge protection, authentication/admin controls, audit logging and abuse protection for public endpoints (single-replica in-process rate limiting, headers and CORS tests are implemented in ADR-023 and enabled in Bicep).
12. Shared cache/queue (e.g. Redis) if multi-replica APIs or concurrent pipeline writers are needed beyond the current in-process cache and single pipeline lock.
13. Production monitoring dashboards, stale/job-failure alerting, Azure PITR/restore and rollback drills, VNet/private endpoints, custom domain/TLS/WAF, quotas and validated cost budgets (Log Analytics, an API 5xx query alert, action group and budget alerts are defined in Bicep but not deployed; local PostgreSQL backup/restore drill and release checklist are implemented in ADR-023).
14. Streaming/range artifact reads from Blob and PostGIS geometry tables for future LGA/spatial products.
