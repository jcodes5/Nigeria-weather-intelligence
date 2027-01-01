# Nigeria Weather Intelligence (NWI)

Independent, free, national weather intelligence platform for Nigeria — 36 states and the Federal Capital Territory. NWI ingests real numerical weather prediction data from NOAA GFS and ECMWF IFS, validates and normalises it to a Nigeria window, publishes traceable forecast datasets, and serves them through a versioned API and a web application.

> **Status:** Milestone 1 vertical slice, Phase 2 platform hardening/QA, Phase 3 offline Azure deployment preparation, Phase 4 seven-day horizon and Phase 5 release/security gates are implemented. Phase 2 is verified locally against live GFS and ECMWF cycles, the deterministic fixture, and the full Docker Compose stack (PostgreSQL/PostGIS, Azurite, migrations, API, web, worker pipeline and env-gated integration tests). Phase 3 adds Bicep templates, an OIDC deployment workflow and a smoke checker. Phase 4 extends the default horizon to 168 h with provider-native mixed cadence, verified with live 168 h GFS+ECMWF downloads and processing/publish plus a 7-day browser E2E fixture. Phase 5 adds API rate limiting, HSTS/security headers, CORS tests, CI dependency audits + Trivy scans + Dependabot, least-privilege DB role provisioning, a verified local PostgreSQL backup/restore drill and a release/rollback checklist; local verification is **94 passed Python tests (2 skipped), 27 Vitest tests, 27 browser E2E tests** and clean local dependency audits. **No Azure resources have been provisioned or deployed, and the deployment workflow has not been run.** See [docs/PHASE2_REPORT.md](docs/PHASE2_REPORT.md), [docs/PHASE3_REPORT.md](docs/PHASE3_REPORT.md), [docs/PHASE4_REPORT.md](docs/PHASE4_REPORT.md), [docs/PHASE5_REPORT.md](docs/PHASE5_REPORT.md), [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) and [infra/bicep/README.md](infra/bicep/README.md) for evidence and remaining unverified items (Azure services/Key Vault/private networking, GitHub Actions CI/scan execution, Docker image rebuild/Compose Phase 5/168 h re-run, Azure deployment/rollback/PITR drills, multi-replica rate-limit store). [docs/ASSESSMENT.md](docs/ASSESSMENT.md) remains the Milestone 1 assessment and verification record.

## What works today

- **Live ingestion** of two real model cycles over a **7-day (168 h) horizon**: NOAA GFS via the NOMADS GRIB filter (hourly 0–120 h, then 3-hourly 123–168 h; 137 native steps) and ECMWF IFS Open Data 0.25° via HTTP range requests (3-hourly 0–144 h, then 6-hourly 150–168 h; 53 native steps from 00/12 UTC cycles). Shorter horizons such as 48 h remain configurable.
- **Validation before processing**: GRIB magic/trailer, ecCodes scan, init/valid time consistency, units/levels, grid coverage of the Nigeria window, expected variables/steps. Invalid runs are recorded `FAILED` and never published.
- **Processing**: decode with cfgrib/xarray, subset to 2–16°E × 3.5–15°N (57 × 47 regular grid at 0.25°), unit normalisation, documented derivations (wind speed/direction from u/v, ECMWF RH from T/dewpoint via Magnus, interval precipitation from cumulative or windowed accumulations), publish `forecast.nc`, `metadata.json`, `overview.json` and product rows.
- **Versioned API** (`/api/v1`): health with database/storage checks, freshness/stale warnings and degradation, models, runs, model comparison, point/hourly/daily forecasts, national/state overview, map layers/frames/fields, locations/search, geography, data sources, alerts status. Consistent `{data, meta}` / `{error, meta}` envelopes, request IDs, structured request logs and GZip.
- **Web application** (Next.js App Router): national overview, point forecast with charts, interactive MapLibre map with timeline/animation and model comparison, model explorer, data transparency page. Dark navy/slate theme with cyan accent, per-variable legends, reduced-motion support, text alternatives, self-hosted MapLibre worker asset, and loading-state layout reserves to avoid layout shift.
- **Honest data semantics**: UTC storage and WAT (UTC+1) display; missing values stay `null` (never zero-filled); step 0 precipitation is structurally `null` (no accumulation interval ends at initialisation); stale/delayed freshness flags; provenance on every weather response; forecasts are clearly labelled as model output, not observations.
- **7-day horizon with native mixed cadence (Phase 4)**: default 168 h ingestion — GFS hourly 0–120 h then 3-hourly 123–168 h (137 native steps, 57 map frames); ECMWF 3-hourly 0–144 h then 6-hourly 150–168 h (53 native steps/frames from 00/12 UTC cycles). API responses carry `cadence_segments` and per-step `interval_hours`; `hourly_complete` is false when intermediate hours do not exist; `precipitation_3h` is unavailable (null with a reason) at ECMWF 6-hourly late steps; daily aggregation flags partial/transition days and returns precipitation totals only when native intervals exactly tile a WAT day. UI horizon/cadence labels, per-row interval table, timeline ticks and 7-day E2E fixture are derived from these schedules.
- **Platform hardening (Phase 2, local-first)**:
  - **Storage portability**: `ObjectStorage` abstraction with `LocalStorage` and `AzureBlobStorage` (connection string/Azurite or account URL + managed identity, optional key prefix); remote artifacts are materialised to temporary files for xarray/cfgrib reads. Health checks verify the active storage backend.
  - **Database portability + migrations**: SQLAlchemy 2 with SQLite locally and PostgreSQL via `psycopg` 3 (`JSONB` on PostgreSQL), plus Alembic migrations. Production runs `alembic upgrade head` with `NWI_DATABASE_AUTO_CREATE=false`.
  - **Operations**: structured JSON logging (`NWI_LOG_JSON`), request-ID logging middleware, pipeline lock (PostgreSQL advisory lock / SQLite lock file), bounded retries with exponential backoff and dead-letter jobs, stale-run recovery, lifecycle transitions, and automated retention that expires old non-published runs and deletes their objects (expired runs stay listed for audit and return HTTP 410 `run_expired` when requested explicitly).
  - **Scheduler**: `nwi-pipeline tick` and `nwi-pipeline loop` (interval configurable) with recovery, retention and ingestion/processing; CLI commands for `run`, `status`, `retention [--dry-run]`, `tick`, `loop [--once]`.
  - **Local Azure-parity stack**: root `Dockerfile` (Python 3.12-slim, non-root API/worker image), `apps/web/Dockerfile` (Node 22 multi-stage standalone image), `docker-compose.yml` with PostgreSQL/PostGIS, Azurite Blob emulator, one-shot migrations, API, web and optional scheduler worker profile.
  - **QA/CI**: Playwright browser E2E + axe accessibility audit + lab web-vitals probe, Vitest, typecheck, API load probe, GitHub Actions workflow covering Python (with PostgreSQL/Azurite services), web E2E, Docker builds and Bicep template validation.
  - **Azure deployment readiness (Phase 3, offline)**: two-stage Bicep templates (`infra/bicep/foundation.bicep`, `apps.bicep`) for an Integration-stage Container Apps API/web + migration/pipeline jobs, private Blob container, PostgreSQL Flexible Server, ACR, least-privilege managed identities, Log Analytics, API 5xx alert and budget alerts; manual OIDC deployment workflow (`.github/workflows/deploy-azure.yml`); dependency-free post-deployment smoke checker (`scripts/smoke_check.py`). Templates compile locally with Bicep CLI 0.50.24; **no Azure resources have been created or deployed**.
  - **Release/security gates (Phase 5, local-first)**: API in-process fixed-window rate limiting (`/api/v1/*`, 429 envelope + `Retry-After`/`X-RateLimit-*`, configurable, enabled in Bicep), HSTS + security headers on web/API, restricted CORS tests, CI dependency audits (`pip-audit`, `npm audit`), Trivy image scans + Dependabot config, `scripts/provision_db_role.py` least-privilege PostgreSQL role wired into Bicep/workflow (API/pipeline use app role; migrations/role job use admin), and a verified local `pg_dump`/`pg_restore` drill. See `docs/PHASE5_REPORT.md` and `docs/RELEASE_CHECKLIST.md`; Azure deployment/Key Vault/private networking and multi-replica rate-limit store remain pending.
- **Licensing and attribution**: ECMWF CC BY 4.0 attribution present in API/UI/config; GFS public domain; Natural Earth public domain (v5.1.2).

## Repository layout

```
apps/
  api/                  FastAPI service (nwi_api), versioned /api/v1
  web/                  Next.js 16 + TypeScript + MapLibre GL + ECharts frontend, Dockerfile, Playwright suite
workers/
  ingestion/            GFS/ECMWF discovery, download, GRIB validation (nwi_ingestion)
  processing/           Decode, normalise, derive, publish runs (nwi_processing)
  scheduling/           Orchestrator CLI, retries/dead-letter, scheduler tick/loop, retention (nwi_scheduling)
packages/
  weather-utils/        Shared settings, science, time, storage (local + Azure Blob), DB, locking, logging, provenance (nwi_core)
migrations/             Alembic environment and initial schema migration
datasets/
  geography/            States/FCT GeoJSON, West Africa context, 72-place gazetteer + sources
  parameter-config/     Canonical parameters, units, legends, model attribution
infra/bicep/            Azure Integration-stage Bicep templates (foundation + apps) and deployment README
docs/                   Assessment, ADRs, data sources, API reference, runbook, release checklist, Phase 2/3/4/5 reports
scripts/                prepare_geography.py, E2E fixture API, load probe, smoke_check.py, provision_db_role.py
tests/                  Offline pytest suite + env-gated PostgreSQL/Azurite integration tests
data/                   Local raw GRIB, processed NetCDF/JSON and SQLite DB (gitignored)
Dockerfile              API / migration / pipeline worker image
docker-compose.yml      Local PostgreSQL/PostGIS + Azurite + migrate + API + web + optional worker
.github/workflows/      CI (Python, web E2E/a11y, Docker+Trivy, dependency audits, Bicep) + manual OIDC Azure deployment workflow
```

## Quick start — plain localhost (Windows PowerShell)

Prerequisites: Python ≥ 3.11 (verified with 3.14.3), Node.js ≥ 22 and npm (verified with 24.14.0), git, and internet access for live GFS/ECMWF downloads.

```powershell
# 1. Configuration (all defaults are safe for local development)
Copy-Item .env.example .env

# 2. Python environment and editable packages (include PostgreSQL/Azure extras)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e "packages/weather-utils[all]" `
  -e workers/ingestion -e workers/processing -e workers/scheduling -e apps/api
# Test-only dependencies if not already present: pytest, httpx

# 3. Validate geography (already generated; rebuilds deterministically from Natural Earth)
.\.venv\Scripts\python.exe scripts\prepare_geography.py

# 4. Run one live end-to-end cycle (default 7-day / 168 h horizon; mixed native cadence)
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs,ecmwf --lead-hours 168
.\.venv\Scripts\python.exe -m nwi_scheduling status

# 5. API (port 8000)
.\.venv\Scripts\python.exe -m nwi_api

# 6. Web application (port 3000, new terminal)
cd apps\web
npm ci
npm run dev
```

Open http://localhost:3000. The Next.js server rewrites `/api/*` to `NWI_API_INTERNAL_URL` (default `http://127.0.0.1:8000`), so the browser uses a single origin in development. Swagger UI is at http://127.0.0.1:8000/api/docs.

Local defaults use SQLite (`data/nwi.db`, schema auto-created and reference data seeded in development) and local filesystem storage under `data/`. PostgreSQL and Azure Blob are supported by configuration; see the runbook.

## Quick start — Docker Compose localhost stack

Prerequisites: Docker Desktop (Linux containers, WSL 2 backend on Windows) with the daemon running; free localhost ports 3000, 8000, 5432 and 10000 (override with `NWI_WEB_HOST_PORT`, `NWI_API_HOST_PORT`, `NWI_POSTGRES_HOST_PORT`, `NWI_AZURITE_HOST_PORT` if something else is already listening). The compose file uses development-only local credentials and starts no Azure resources.

```powershell
# From the repository root
docker compose config --quiet
docker compose up --build -d
docker compose ps

# Publish a forecast cycle once (migration runs automatically before API)
docker compose --profile worker run --rm worker nwi-pipeline run --models gfs,ecmwf --lead-hours 168

# Optional: continuous scheduler worker (recovery, retention, ingest/process)
docker compose --profile worker up -d --build
```

Open http://localhost:3000; API health is http://localhost:8000/api/v1/health and Swagger is http://localhost:8000/api/docs. The stack runs PostgreSQL/PostGIS 16, Azurite (local Azure Blob API), an Alembic migration job, the FastAPI service, the Next.js standalone server, and the optional pipeline worker. See [docs/RUNBOOK.md](docs/RUNBOOK.md) for hybrid mode (dependencies in Docker, apps on host), integration tests and safe reset commands.

## Verification commands

```powershell
# Python: SQLite suite (PostgreSQL/Azurite integration tests are env-gated)
.\.venv\Scripts\python.exe -m pytest -q

# Frontend: Vitest unit tests, type check, production build
cd apps\web
npm test
npm run typecheck
$env:NWI_API_INTERNAL_URL="http://127.0.0.1:8001"
npm run build

# Browser E2E, axe accessibility audit and lab web-vitals probes
# Uses scripts/e2e_fixture_api.py (deterministic synthetic fixture, test-only)
# and the standalone production server; requires Chromium.
npx playwright install chromium
npm run test:e2e
```

The pytest suite is offline by default: API, daily-aggregation, storage fake-client, migration and operations tests use temporary directories and the deterministic synthetic fixture (`tests/synthetic.py`), never the live `data/` directory. Set `NWI_TEST_POSTGRES_URL` and `NWI_TEST_AZURE_STORAGE_CONNECTION_STRING` (against disposable PostgreSQL/Azurite instances) to run the two integration tests. The browser suite never uses production data or live providers.

Local QA probes:

```powershell
# API load probe against an in-process synthetic fixture by default
.\.venv\Scripts\python.exe scripts\load_test.py --requests 300 --concurrency 8

# Lab vitals are written by the perf spec to apps/web/test-results/vitals.json
```

Measured Phase 2 QA results, including lab web vitals and load-probe percentiles, are recorded in [docs/PHASE2_REPORT.md](docs/PHASE2_REPORT.md) as local lab evidence only — not production capacity or field-performance claims.

```powershell
# Infrastructure validation (offline, requires Bicep CLI; no Azure login/spend)
bicep build infra\bicep\foundation.bicep --outfile "$env:TEMP\foundation.json"
bicep build infra\bicep\apps.bicep --outfile "$env:TEMP\apps.json"

# Dependency audits (pip-audit is a dev/test tool; not a runtime dependency)
.\.venv\Scripts\python.exe -m pip_audit --skip-editable
cd apps\web; npm audit --audit-level=high; cd ..\..
```

## Documentation

| Document | Contents |
| --- | --- |
| [docs/ASSESSMENT.md](docs/ASSESSMENT.md) | Milestone 1 assessment and verification record: source documents, PRD summary, stack assessment, comparison with the documented architecture, gaps, risks, infrastructure/cost and roadmap |
| [docs/PHASE2_REPORT.md](docs/PHASE2_REPORT.md) | Phase 2 platform hardening and QA report: deliverables, test/QA evidence, Docker/cloud verification status, residual risks and next steps |
| [docs/PHASE3_REPORT.md](docs/PHASE3_REPORT.md) | Phase 3 offline Azure Integration readiness report: Bicep/OIDC/smoke deliverables, local validation evidence and unverified items |
| [docs/PHASE4_REPORT.md](docs/PHASE4_REPORT.md) | Phase 4 seven-day horizon report: native mixed-cadence schedules, API/UI changes, test/E2E/live evidence, footprint and remaining risks |
| [docs/PHASE5_REPORT.md](docs/PHASE5_REPORT.md) | Phase 5 release/security gates report: rate limiting, security headers, CORS, dependency/image scanning CI, least-privilege DB role and local backup/restore drill |
| [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) | Release gate checklist, deploy sequence and rollback/pause/restore procedures with local vs Azure-pending status |
| [infra/bicep/README.md](infra/bicep/README.md) | Azure Integration-stage Bicep resources, deployment prerequisites/roles, workflow, rollback and remaining production gaps |
| [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) | Architecture decision records (provider access, storage portability, SQLite→PostgreSQL + Alembic, map delivery, precipitation semantics, time zone, i18n, geography, security, operations, containers/CI, QA harness) |
| [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) | Providers, variables, derivations, units, licences, attribution text, geography and time conventions |
| [docs/API.md](docs/API.md) | Endpoint reference, envelopes, headers, error codes, examples |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | Local and Docker operations, migrations, storage drivers, scheduler/retention, failure modes, recovery, testing and planned Azure deployment |
| [datasets/geography/GEOGRAPHY_SOURCES.md](datasets/geography/GEOGRAPHY_SOURCES.md) | Geography provenance, licences and known limitations |

## Required attribution

> This data/output is based on data and products of the European Centre for Medium-Range Weather Forecasts (ECMWF).

ECMWF Open Data is used under CC BY 4.0 and the ECMWF Terms of Use. NOAA/NCEP GFS is a U.S. Government work in the public domain, accessed via NOMADS. Geography is derived from Natural Earth v5.1.2 (public domain).

NWI is independent and is **not affiliated with, endorsed by, or acting on behalf of NiMet, ECMWF, NOAA or any government agency**. Forecasts shown are numerical model output, not weather station observations and not official government warnings. See [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) for the full disclaimers.

## Current limitations

- **Horizon: 7 days (168 h) where the provider schedule permits**, with mixed native cadence rather than invented hourly steps: GFS hourly 0–120 h then 3-hourly 123–168 h; ECMWF 3-hourly 0–144 h then 6-hourly 150–168 h (06/18 UTC cycles end at 144 h, so 168 h uses 00/12 UTC cycles). Daily cards show 8 WAT calendar days for a 168 h run, with first/last partial flags; 3-hour precipitation map frames are unavailable at ECMWF 6-hourly steps and daily precipitation totals remain null where native intervals do not exactly tile a WAT day.
- **LGA boundaries are not included**: `/api/v1/locations/lgas` returns HTTP 501 `lga_dataset_unavailable` rather than serving an unlicensed or approximate dataset.
- **Map delivery** uses compact grid JSON (57 × 47) rendered on the client, not pre-rendered raster/vector tiles. `/maps/tiles/{z}/{x}/{y}` from the architecture document is not implemented.
- **Translations**: English is complete. Hausa, Yoruba, Igbo and Nigerian Pidgin exist as minimal draft key sets with English fallback and an unreviewed notice; they require fluent-speaker and meteorological review.
- **No alerts feeds, satellite imagery, observations/verification, user accounts or saved preferences** yet. No observation-based accuracy claims are made.
- **Cloud not deployed**: PostgreSQL and Azure Blob code paths, migrations, Dockerfiles and CI exist and are locally tested (SQLite/fakes, PostgreSQL/Azurite integration tests, and a live pipeline/API/web smoke run in Docker Compose). Phase 3 adds Bicep templates, an OIDC deployment workflow and a smoke checker; Phase 4 adds the 7-day horizon; Phase 5 adds rate limiting/security headers, dependency/image scanning CI, least-privilege DB role provisioning and release/rollback docs — all validated locally/offline only. **No Azure resources have been provisioned or deployed**; Key Vault wiring, VNet/private endpoints, custom domain/WAF, a shared rate-limit store for multi-replica APIs, Azure PITR/restore and rollback drills, and stale/job-failure alert validation remain. GitHub Actions CI/deployment workflows have not yet run on GitHub, and the managed-identity Azure path has not been exercised in Azure.
- **Storage/database details**: PostgreSQL uses JSONB; PostGIS geometry tables are not used yet (state geometry remains GeoJSON, aggregation uses shapely). Azure Blob materialisation copies remote artifacts to temporary files for reads; streaming/range dataset access is not implemented.
- **No Redis or external queue**: the API uses an in-process TTL cache and the pipeline runs sequentially under a cross-process lock. Rate limiting is an in-process fixed-window limiter (single API replica; disabled locally by default, enabled in Bicep); authentication/admin controls, audit logging and a shared cache/store do not exist yet.
- **Container runtime verification**: Images build locally and the full Compose stack was smoke-tested on Docker Desktop on 1 January 2027: fresh PostGIS/Azurite startup, Alembic migration, healthy API/web, live GFS+ECMWF pipeline in the worker container, API/web/data smoke checks, idempotent rerun/retention dry run and the env-gated PostgreSQL/Azurite tests. Compose web checks were HTTP/API-level only; browser E2E/axe ran against the standalone production build + fixture. See `docs/PHASE2_REPORT.md` section 3.
- **Performance/accessibility evidence is lab-only**: Playwright/axe checks and desktop headless Chromium lab vitals pass against the synthetic fixture; low-end Android devices, screen-reader walkthroughs, real-network field performance, formal WCAG 2.2 AA audit and capacity testing remain outstanding.
