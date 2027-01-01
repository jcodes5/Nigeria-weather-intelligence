# Phase 2 report — platform hardening and QA

Date: 1 January 2027. Repository baseline: `52bfdd0`. Scope: Phase 2 platform hardening and QA for NWI, delivered local-first with **no Azure provisioning, no cloud deployment and no production data changes**. This report covers verification of the Phase 2 work, plus runtime defects found and fixed during Docker/PostgreSQL/Azurite verification and the accompanying documentation updates. Changes are in the working tree (not committed or pushed).

> Related records: [ASSESSMENT.md](ASSESSMENT.md) (Milestone 1 assessment and verification), [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) (ADR-001–ADR-020), [API.md](API.md), [RUNBOOK.md](RUNBOOK.md) and [DATA_SOURCES.md](DATA_SOURCES.md).

## 1. Deliverables

| Area | What was delivered |
| --- | --- |
| Storage portability | `ObjectStorage` abstraction with `LocalStorage` and `AzureBlobStorage` (connection string/Azurite or account URL + `DefaultAzureCredential` managed identity, optional key prefix). Pipeline/API code reads through `materialize()`, writes through `write_file()`, and validates relative keys. Health checks verify the active storage backend. |
| Database portability and migrations | SQLAlchemy 2 with SQLite (local default) and PostgreSQL via `psycopg` 3 (URL normalisation, `pool_pre_ping`, `JSONB` on PostgreSQL). Alembic environment and initial revision `1d2e482d300c` covering all 8 tables/indexes; `NWI_DATABASE_AUTO_CREATE=false` production path. |
| Operations | Structured JSON logging, request-ID logging middleware, cross-process pipeline lock (PostgreSQL advisory lock / SQLite lock file), bounded retries with exponential backoff, `RETRYING`/`DEAD_LETTER` job states, stale-run recovery, scheduler `tick`/`loop`, and automated retention that expires old non-published runs, deletes their objects and keeps audit rows. |
| API hardening | `/api/v1/health` with database/storage checks, freshness/staleness, per-model run metadata and warning codes; degraded storage vs 503 database failure; HTTP 410 `run_expired`; `X-Request-ID`; `X-Content-Type-Options: nosniff`; `Referrer-Policy: strict-origin-when-cross-origin`; JSON request logs. |
| Local container stack and CI | Root `Dockerfile` (Python 3.12-slim, non-root API/worker/migration image), `apps/web/Dockerfile` (Node 22 multi-stage Next.js standalone image), `docker-compose.yml` (PostgreSQL/PostGIS 16, Azurite Blob, one-shot Alembic migration, API, web, opt-in scheduler worker profile), `.dockerignore` files, and GitHub Actions workflow for Python (PostgreSQL/Azurite services), web E2E/axe and Docker builds. |
| Browser/accessibility QA | Playwright suite with deterministic fixture API, axe scans on all routes plus the compare map, keyboard/focus checks, mobile 390 px overflow checks, reduced-motion check and lab web-vitals probe. Fixed issues found during QA. |
| Load QA | Dependency-free threaded API load probe (`scripts/load_test.py`) with latency percentiles, error reporting and JSON output, defaulting to an in-process synthetic fixture. |
| Documentation | Updated `.env.example`, `README.md`, `docs/RUNBOOK.md`, `docs/API.md`, `docs/ARCHITECTURE_DECISIONS.md` (ADR-016–020 and deferred decisions), `docs/ASSESSMENT.md` (Phase 2 note) and this report. Removed the `docs/` directory ignore rule so new documentation is trackable. |

## 2. Verification evidence (local, 1 January 2027)

All results below were run in this workspace against local deterministic fixtures (test-only synthetic data), the local SQLite database, or built static assets. They are **not** production capacity, field-performance or Azure deployment evidence.

### 2.1 Backend (Python)

| Check | Command | Result |
| --- | --- | --- |
| Offline test suite | `.\.venv\Scripts\python.exe -m pytest -q` | **78 passed, 2 skipped, 1 warning** in 53.29 s (exit 0) |
| Full suite with integration env vars | `pytest -q` with `NWI_TEST_POSTGRES_URL` (Compose PostgreSQL `nwi_test`) and `NWI_TEST_AZURE_STORAGE_CONNECTION_STRING` (Compose Azurite) | **80 passed, 1 warning** in 51.38 s (exit 0); both env-gated integration tests ran |
| Warning | Starlette TestClient / httpx deprecation warning from third-party dependency | Not an NWI failure; no action taken in this phase |

The two skipped tests are intentionally env-gated (`tests/test_postgres_integration.py`, Azurite test in `tests/test_storage.py`). The default suite is offline and uses temporary directories, the synthetic fixture (`tests/synthetic.py`) and fakes; it does not touch the live `data/` artifacts or provider network.

Test coverage areas (`tests/`): `test_api.py`, `test_daily.py`, `test_database.py`, `test_ingestion_validation.py`, `test_migrations.py`, `test_operations.py`, `test_postgres_integration.py`, `test_science.py`, `test_storage.py`.

### 2.2 Frontend (Next.js)

| Check | Command | Result |
| --- | --- | --- |
| Unit tests | `npm test` (Vitest 5.1.2) | **23 passed** (1 test file) |
| Type check | `npm run typecheck` (`tsc --noEmit`) | Clean (exit 0) |
| Production build | `NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run build` | Succeeded (Next.js 16.5.3, Turbopack, 7 static pages incl. `/_not-found`), MapLibre worker copied |
| Browser E2E + axe + lab vitals | `NWI_E2E_WEB_PORT=3001 NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run test:e2e` | **26 passed** in 4.1 min (exit 0) |

Playwright ran against the production standalone server with the deterministic fixture API on port 8001. `e2e/app.spec.ts` covers overview/navigation/search, keyboard skip link, forecast tables and model switching, maps frames/layers/legend, compare mode common valid times, reduced motion, models/data transparency, axe scans for `/`, `/forecast`, `/maps`, `/models`, `/data`, not-found and compare map, and mobile 390 px horizontal-overflow checks for the five main routes. `e2e/perf.spec.ts` covers lab vitals for the five main routes.

#### Lab web vitals (headless Chromium, production build, synthetic fixture)

Written to `apps/web/test-results/vitals.json` by the final E2E run. These are local lab guardrails (LCP < 6000 ms, CLS < 0.25), not field data or performance budgets.

| Route | LCP (ms) | CLS | TTFB (ms) | DCL (ms) | Load (ms) | Requests | Transfer (bytes) | JS transfer (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/` | 440 | 0.0504 | 13 | 325 | 923 | 31 | 233,602 | 199,278 |
| `/forecast` | 608 | 0 | 79 | 491 | 1,041 | 30 | 602,675 | 567,887 |
| `/maps` | 520 | 0.0014 | 9 | 410 | 1,226 | 30 | 226,403 | 191,777 |
| `/models` | 1,028 | 0 | 11 | 921 | 1,512 | 29 | 224,664 | 190,433 |
| `/data` | 1,168 | 0.0063 | 109 | 1,054 | 1,132 | 29 | 223,230 | 190,433 |

### 2.3 API load probe (synthetic fixture, local machine)

`scripts/load_test.py --requests 300 --concurrency 8`: round-robin across 12 GET endpoints against an in-process uvicorn fixture.

- 300/300 successful, **0 errors**, wall 11.28 s, throughput **26.6 req/s**.
- Overall latency: p50 **293.35 ms**, p90 **448.15 ms**, p95 **519.20 ms**, p99 **578.46 ms**, max **593.29 ms**.
- Per-endpoint p95 range: **317.77–578.46 ms** (25 requests per endpoint, all successful).
- Probe runs varied between ~21–35 req/s on this machine; treat these as local regression observations only. They do not describe production capacity, real provider data, PostgreSQL/Azure Blob latency or Internet clients.

### 2.4 Configuration and container build checks

| Check | Result |
| --- | --- |
| `docker compose config --quiet` | Exit 0 |
| `docker compose build` (root `Dockerfile` + `apps/web/Dockerfile`) | Succeeded; built images `nwi-migrate` (~1.19 GB), `nwi-api` (~1.19 GB), `nwi-web` (~341 MB) |

## 3. Docker Compose runtime verification

Verified locally on 1 January 2027 with Docker Desktop 29.10.1 (Linux containers / WSL 2) using rebuilt images and a clean Compose stack. Host ports 5432 and 3000 were occupied by unrelated local services, so the documented host-port overrides were used: `NWI_POSTGRES_HOST_PORT=5433`, `NWI_WEB_HOST_PORT=3001` (API 8000 and Azurite 10000 stayed on defaults). No Azure resources were involved.

### 3.1 Stack startup and migrations

- `docker compose down -v` then `docker compose up -d --no-build` (fresh volumes) completed with exit 0.
- `postgres` (`postgis/postgis:16-3.4`) and `azurite` reached healthy; `migrate` ran `alembic upgrade head` and exited 0; `api` and `web` reached healthy.
- `docker exec nwi-api-1 alembic current` reported `1d2e482d300c (head)`; `nwi-api` ran as uid 10001 (`nwi`) and `nwi-web` as uid 1001 (`nextjs`); the API container's `/data` directory was empty, confirming API reads were served from Azurite rather than local files.
- Images rebuilt after the Azure Blob `materialize()` fix: root image ~1.19 GB (`nwi-api`, `nwi-migrate`, and `nwi-worker` built on first `docker compose run` with cached layers), web image ~341 MB.

### 3.2 Live pipeline through the worker container

Command: `docker compose --profile worker run --rm worker nwi-pipeline run --models gfs,ecmwf --lead-hours 48 --json` (exit 0; 19:12:40Z → 19:15:58Z, ~3 min 18 s).

- GFS: `gfs-20270101T12Z`, init `2027-01-01T12:00:00Z`, 49 hourly steps, 1,021,873 raw bytes, 57 × 47 grid, 17 map frames, **PUBLISHED**.
- ECMWF: `ecmwf-20270101T06Z`, init `2027-01-01T06:00:00Z`, 17 3-hourly steps, 42,704,897 raw bytes, 57 × 47 grid, 17 map frames, **PUBLISHED**.
- Both ingest and process jobs were `SUCCEEDED` on attempt 1. Both models report 2,679 missing (NaN/None) precipitation values at step 0 (preserved, never zero-filled) and zero missing temperature/humidity/wind values. GFS ingestion logged the existing duplicate-GRIB-message warnings (identical metadata ignored for steps 1–6); no validation failure.
- A second run of the same command completed in ~12 s with both models `skipped` (`run already published for this horizon`); `nwi-pipeline retention --dry-run --json` returned `count: 0`, `errors: []`, exit 0.

### 3.3 API, web and data smoke checks

- `GET /api/v1/health` on port 8000 and through the web proxy (`http://127.0.0.1:3001/api/v1/health`) returned `status: ok`, `checks.database {ok: true, dialect: postgresql}`, `checks.storage {ok: true, driver: azure_blob, container: nwi-data}`, `stale: false` and no warnings. Published runs: GFS `gfs-20270101T12Z` `current` (init age 7.27 h), ECMWF `ecmwf-20270101T06Z` `delayed` (init age 13.27 h).
- `GET /api/v1/models/runs`: 2 runs, both `PUBLISHED`.
- Map frames: GFS and ECMWF each returned 17 frames; GFS `precipitation_3h` is marked missing at lead 0 (`missing_reason` explains no accumulation ends at initialisation) and available from lead 3 h. The temperature field at lead 0 returned 57 × 47 = 2,679 non-null values (20.8–40.7 °C); the precipitation field at lead 0 returned 2,679 nulls.
- Comparison: `GET /api/v1/models/compare?models=gfs,ecmwf` returned `compatible: true` with 15 common 3-hourly valid times, `2027-01-01T12:00:00Z` through `2027-01-03T06:00:00Z`; `/models/compare/field` served both models' temperature fields at the first common time.
- Forecast semantics: GFS hourly at Lagos returned 49 steps from init to +48 h with step-0 precipitation `null`; GFS daily returned 3 WAT days — first and last flagged `partial` with `precipitation_complete: false` and total `null`, interior 2027-01-02 complete (24 covered hours, total 0.0 mm). ECMWF daily returned 3 WAT days with all precipitation totals `null` under the exact-tiling rule. ECMWF point at Kano returned native init-time values.
- `GET /api/v1/locations/lgas` returned HTTP 501 `lga_dataset_unavailable`; location search returned results.
- Response headers included echoed `x-request-id`, `x-content-type-options: nosniff` and `referrer-policy: strict-origin-when-cross-origin`; API request logs were JSON lines.
- Web routes `/`, `/forecast`, `/maps`, `/models` and `/data` returned HTTP 200 and `/nope` returned 404 through port 3001; proxied `/api/v1/health`, `/api/v1/models/runs`, `/api/v1/models/compare` and `/api/v1/maps/frames` matched direct API responses.
- Scope caveat: the Compose web stack was checked by HTTP/API smoke only; the Playwright/axe browser suite ran against the standalone production build with the deterministic fixture API (section 2.2), not against the live Compose stack.

### 3.4 Env-gated PostgreSQL and Azurite integration tests

Created a disposable `nwi_test` database in the Compose PostGIS container and ran `pytest -q` with `NWI_TEST_POSTGRES_URL=postgresql+psycopg://nwi:nwi_local_dev_password@127.0.0.1:5433/nwi_test` and `NWI_TEST_AZURE_STORAGE_CONNECTION_STRING=...BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;`: **80 passed, 1 warning** in 51.38 s (exit 0). Both previously skipped tests ran: the PostgreSQL migration/seed/publish/API/advisory-lock test, and the Azure Blob contract test against Azurite (upload, download/materialize, list, prefix handling, delete).

After verification the stack was stopped with `docker compose down` (volumes retained; `down -v` resets them). The host's local `data/` SQLite/live artifacts were not modified.

## 4. Defects found and fixed during Phase 2 QA

- **MapLibre GL 6 worker** was not resolvable under the Next.js bundle. Fixed by copying the worker asset from `node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs` to `apps/web/public/` in `predev`/`prebuild` (`scripts/copy-maplibre-worker.mjs`) and calling `maplibregl.setWorkerUrl(...)`; generated asset is gitignored. Verified by browser map/compare tests and the production build.
- **Accessibility violations** found by axe/Playwright: MapLibre canvas/control tab stops, `label-content-name-mismatch` on the brand link, and scrollable tables lacking labelled regions. Fixed (`aria-hidden` map canvas with `removeMapTabStops()`, brand link labelling, `.table-wrap` `role="region"`/`aria-label`/`tabIndex=0` and focus-visible style); all seven axe checks pass.
- **Loading-state layout shift** was high on primary cards. Added `.loading-reserve` min-height reservations on `/`, `/forecast`, `/maps`, `/models` and `/data`; measured CLS dropped to the values above (0–0.0504).
- **Compose host-port conflicts**: added optional `NWI_WEB_HOST_PORT`, `NWI_API_HOST_PORT`, `NWI_POSTGRES_HOST_PORT`, `NWI_AZURITE_HOST_PORT` interpolation to `docker-compose.yml` so the local stack can run alongside other services without editing the file (defaults unchanged).
- **Azure Blob SDK 12.31.1 removed `BlobClient.download_to_filename`**: the first live pipeline run in Docker failed on `materialize()` with `AttributeError: 'BlobClient' object has no attribute 'download_to_filename'` for both models. Fixed `AzureBlobStorage.materialize` to stream through `BlobClient.download_blob().readinto(...)` (with a `readall()` fallback), removed the obsolete method from the fake client and added a `readinto` fake. The env-gated live Azurite contract test now passes against Azurite, including upload, download/materialize, list, prefix handling and delete.
- **PostGIS first-run healthcheck race**: the official `postgis/postgis` entrypoint runs a temporary Unix-socket-only server while loading extensions, then stops and restarts it. The original `pg_isready -U nwi -d nwi` healthcheck reported healthy against the temporary socket server; the `migrate` service connected during the shutdown window and failed with `connection refused`. Fixed the healthcheck to force TCP via `127.0.0.1` (only available on the final server), verified by `migrate` exiting 0 and API becoming healthy.
- **Host `.env` leaking into Compose storage settings**: Compose interpolated `NWI_STORAGE_DRIVER`, the Azurite connection string and container name from the repository `.env`, which is intended for plain-localhost/hybrid runs. A local `.env` with `NWI_STORAGE_DRIVER=local` made the Docker API use ephemeral container-local storage instead of Azurite. Compose now hard-codes `azure_blob`, the internal `azurite:10000` connection string and container `nwi-data`, documenting that only the prefix and host-port overrides are interpolated.
- **Stale documentation** from Milestone 1 updated across `.env.example`, README, runbook, API reference, ADRs and the Milestone 1 assessment banner.

## 5. Unverified items, limitations and residual risks

### Docker / CI
- **Docker runtime** was verified locally as recorded in section 3 (fresh Compose startup, Alembic migration, API/web health, live worker pipeline against PostgreSQL + Azurite, data/API/web smoke checks, idempotent rerun, retention dry run, env-gated integration tests). Remaining gaps: Compose web was smoke-tested at HTTP/API level only (browser E2E ran against the standalone build + fixture); the stack was run on this Windows Docker Desktop workstation, not in CI; Docker volumes from this verification were retained after `docker compose down` (reset with `down -v`).
- **GitHub Actions CI** is defined but **has not been executed on GitHub** from this workspace. Its first run should be checked (service readiness, Chromium install, Docker build cache/time).
- **Docker daemon reliability on this workstation**: Docker Desktop initially failed to initialise its engine (`init control API` / `_ping` timeouts and a missing WSL backend socket) and required restarting Docker Desktop and `wsl --shutdown`. If this recurs, restart Docker Desktop/reset WSL integration before retrying container commands.

### Azure / production
- **No Azure resources have been provisioned or deployed.** No infrastructure-as-code, deployment workflow (OIDC), managed-identity role assignment scripts, Key Vault wiring, custom domain/TLS/WAF, VNet/private endpoints, Azure Monitor alerts/dashboards or backup/restore drill exist yet.
- **Azure for Students budget caveats:** $100 credit for 12 months (not monthly), 12-month free monthly amounts on selected services, and region/subscription availability can vary. The student page lists PostgreSQL Flexible Server B1MS 750 h + 32 GB storage/backup for 12 months, but this must be confirmed under Free Services in the portal before provisioning. ACR Basic is ~$5/month, Container Apps has a monthly free grant and scales to zero, and stopped PostgreSQL still bills storage. See [RUNBOOK.md](RUNBOOK.md) section 9.
- **Managed identity / live PostgreSQL / Azurite paths** are covered by fakes/offline SQL plus local Compose PostgreSQL/Azurite pipeline, API smoke and env-gated integration tests. The `DefaultAzureCredential` managed-identity path has not been exercised in Azure; there has been no Azure Blob, managed PostgreSQL or managed identity test in Azure.

### Product and technical limitations (unchanged or deferred)
- Forecast horizon is **48 h** (GFS hourly, ECMWF 3-hourly); the PRD daily-7-day target is not fetched.
- **LGA boundaries** are intentionally absent (`/api/v1/locations/lgas` → 501 `lga_dataset_unavailable`).
- Map delivery is compact **57 × 47 grid JSON** rendered client-side, not raster/vector map tiles or `/maps/tiles/{z}/{x}/{y}`.
- **Translations**: English complete; Hausa, Yoruba, Igbo and Nigerian Pidgin are minimal draft key sets with English fallback and an unreviewed notice, pending fluent-speaker and meteorological review.
- Missing: alerts feeds, satellite imagery, observations/verification, accounts/preferences, Redis/external queue, rate limiting, authentication/admin controls, audit logging, metrics/tracing backend. API cache is per-process; pipeline is single-holder under one lock.
- PostgreSQL uses `JSONB` but **PostGIS geometry tables** are not used; state geometry remains GeoJSON and aggregation uses shapely. Azure Blob reads materialise temporary local copies rather than streaming/range reads.
- **Performance/accessibility evidence is lab-only**: desktop headless Chromium + 390 px viewport emulation against synthetic fixtures. No physical devices, low-end Android tests, WebKit/Firefox, screen-reader walkthrough, field-network measurements, formal WCAG 2.2 AA audit or capacity testing.
- **Test warning**: third-party Starlette TestClient/httpx deprecation warning remains; revisit when updating test client dependencies.

## 6. Recommended next steps

1. Push/run the GitHub Actions workflow and confirm all three jobs pass on GitHub, including PostgreSQL/Azurite service containers and image builds; optionally add a Compose-stack runtime smoke job.
2. Re-run the local Compose smoke checklist after any Dockerfile, Compose, dependency or storage-driver change; consider browser E2E against the live Compose stack in addition to the fixture-backed suite.
3. When Azure work is approved, follow [RUNBOOK.md](RUNBOOK.md) section 9 with a student budget plan: confirm region/free-service eligibility, budget alerts, scale-to-zero, scheduled Container Apps Jobs (`nwi-pipeline tick`), private Blob/managed identity and PostgreSQL backup/restore drill.
4. Before any public launch: rate limiting/abuse protection, HTTPS/HSTS, CORS restriction, dependency/image scanning, monitoring/alert rules, restore drill, and real-device/screen-reader accessibility and translation review.
5. Continue product scope only after operational readiness: 7-day horizon where source data permits, LGA dataset under a clear licence, tiles/streaming artifacts if data grows, and observation-based verification without unsupported accuracy claims.

## 7. How to reproduce the verified checks

```powershell
# Backend (offline SQLite/fakes)
.\.venv\Scripts\python.exe -m pytest -q

# Frontend
cd apps\web
npm test
npm run typecheck
$env:NWI_API_INTERNAL_URL="http://127.0.0.1:8001"
npm run build
$env:NWI_E2E_WEB_PORT="3001"
npm run test:e2e

# Local load probe (synthetic fixture)
cd ..\..
.\.venv\Scripts\python.exe scripts\load_test.py --requests 300 --concurrency 8 --json-out "$env:TEMP\nwi_load.json"

# Compose validation and image builds
docker compose config --quiet
docker compose build

# Compose runtime smoke (override host ports if 5432/3000 are busy)
$env:NWI_POSTGRES_HOST_PORT="5433"; $env:NWI_WEB_HOST_PORT="3001"
docker compose up -d --no-build
docker compose ps -a
docker compose --profile worker run --rm worker nwi-pipeline run --models gfs,ecmwf --lead-hours 48 --json
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:3001/maps

# Env-gated PostgreSQL/Azurite integration tests (disposable nwi_test DB/container;
# create nwi_test once in the Compose Postgres, then set both NWI_TEST_* variables)
$env:NWI_TEST_POSTGRES_URL="postgresql+psycopg://nwi:nwi_local_dev_password@127.0.0.1:5433/nwi_test"
$env:NWI_TEST_AZURE_STORAGE_CONNECTION_STRING="DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
.\.venv\Scripts\python.exe -m pytest -q
```

See [RUNBOOK.md](RUNBOOK.md) for PostgreSQL/Azurite integration test environment variables, Docker Compose startup, migrations, scheduler/retention commands, failure recovery and the planned Azure deployment path.
