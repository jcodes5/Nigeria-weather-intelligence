# Operations runbook

This runbook covers local operation of the milestone 1 system, failure modes and recovery, retention, and the planned Azure deployment path. **No cloud resources, schedules, monitoring or CI/CD have been provisioned yet**; everything below the "Azure deployment plan" heading is a plan, not a record of deployment.

## 1. Environments and configuration

Settings come from environment variables or a repository-root `.env` file (copy `.env.example`). All have safe local defaults. Never commit `.env` or real secrets.

| Setting(s) | Default | Purpose |
| --- | --- | --- |
| `NWI_DATA_DIR` | `./data` | Root for raw GRIB, processed datasets and `nwi.db` |
| `NWI_DATABASE_URL` | SQLite `data/nwi.db` | Database connection; accepts a PostgreSQL URL later |
| `NWI_GEOGRAPHY_DIR`, `NWI_PARAMETER_CONFIG` | `./datasets/...` | Geography and parameter configuration |
| `NWI_INGEST_LEAD_HOURS` | `48` | Forecast horizon fetched |
| `NWI_BBOX_WEST/SOUTH/EAST/NORTH` | `2.0, 3.5, 16.0, 15.0` | Provider subset window |
| `NWI_HTTP_TIMEOUT_SECONDS`, `NWI_HTTP_MAX_RETRIES`, `NWI_HTTP_BACKOFF_SECONDS` | `60`, `3`, `2` | Provider HTTP retry policy |
| `NWI_GFS_BASE_URL`, `NWI_GFS_FILTER_URL`, `NWI_ECMWF_BASE_URL` | provider defaults | Override only if a provider moves its catalogue |
| `NWI_PROCESSING_VERSION` | `0.1.0` | Recorded on every published run/product |
| `NWI_API_HOST`, `NWI_API_PORT` | `0.0.0.0`, `8000` | API bind address |
| `NWI_API_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Allowed browser origins for split-origin use |
| `NWI_CACHE_TTL_SECONDS` | `60` | In-process API cache TTL |
| `NWI_FRESH_AFTER_HOURS`, `NWI_DELAYED_AFTER_HOURS` | `8`, `16` | Freshness thresholds from `init_time` (`current` ≤ 8 h, `delayed` ≤ 16 h, else `stale`) |
| `NWI_API_INTERNAL_URL` | `http://127.0.0.1:8000` | Next.js server-side rewrite target for `/api/*` |
| `NEXT_PUBLIC_API_BASE_URL` | `/api` | Public API base for the browser |
| `NWI_STORAGE_DRIVER`, `NWI_AZURE_STORAGE_*`, `NWI_REDIS_URL` | commented | Planned cloud settings (not used by current code) |

## 2. Running the pipeline

One-shot orchestrator (ingest → validate → process → publish for each model):

```powershell
# Latest complete cycle for both models, 48 h horizon
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs,ecmwf --lead-hours 48

# A specific cycle or force re-ingestion
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs --init-time 2026-12-27T12:00:00Z --force

# Inspect persisted runs
.\.venv\Scripts\python.exe -m nwi_scheduling status
```

Individual stages remain runnable for job containers:

```powershell
.\.venv\Scripts\nwi-ingest.exe discover --model gfs
.\.venv\Scripts\nwi-ingest.exe run --model gfs --lead-hours 48
.\.venv\Scripts\nwi-process.exe --model gfs      # or --run-id gfs-20261227T12Z
```

Expected cadence in production: GFS publishes 4 cycles/day (roughly 00/06/12/18 UTC + ~3–5 h latency); ECMWF Open Data cycles are also 4/day. Schedule ingestion+processing shortly after each cycle typically becomes complete, with a retry window. Locally, run the command manually or via Task Scheduler/cron.

What the orchestrator does per model:
1. Discover the latest complete cycle for the requested horizon from the provider catalogue (probing file availability for the required steps).
2. Download required steps/variables/subset into `raw/<model>/<run_id>/`, with retries/backoff.
3. Validate every GRIB file and the manifest (magic/trailer, ecCodes scan, expected variables/levels/units, init/valid consistency, grid bbox coverage, step completeness). On failure: record `FAILED` with `error_message`, keep previous published run, do not publish.
4. Process: decode, subset to the 57 × 47 grid, normalise units, derive fields, compute state overview, write `forecast.nc`, `metadata.json`, `overview.json`, insert `forecast_products` rows, mark the run `PUBLISHED` and supersede the model's previous published run.
5. Re-running a published run is skipped unless `--force`; if a published run has a shorter horizon than requested, ingestion extends it.

Logs go to stdout/stderr; the CLI prints a JSON summary of each run's outcome.

## 3. Running the services

```powershell
# API (port 8000)
.\.venv\Scripts\python.exe -m nwi_api            # or nwi-api.exe --host 127.0.0.1 --port 8000

# Web (production build, port 3000)
cd apps\web
npm run build
npm run start                                    # uses NWI_API_INTERNAL_URL at build/start time for rewrites
```

Development: `npm run dev` in `apps/web`. Smoke checks:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod "http://127.0.0.1:3000/api/v1/models"
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:3000/forecast).StatusCode
```

Note: the rewrite destination is read from `NWI_API_INTERNAL_URL` when Next.js loads `next.config.ts` (dev/start/build). If the API host changes, rebuild/restart the web app.

## 4. Failure modes and recovery

| Trigger | Detection | Action |
| --- | --- | --- |
| Provider outage / cycle unavailable | Orchestrator reports discovery/download failure; run recorded `FAILED` with error | Do not retry indefinitely; rerun the pipeline after the provider recovers. The last `PUBLISHED` run remains served, with `freshness.status` moving to `delayed` (> 8 h) then `stale` (> 16 h) via `/api/v1/models/runs`, `provenance` blocks and the UI. |
| Bad GRIB product | Validation raises `ManifestError` (or download error); run `FAILED` | Inspect `forecast_runs.error_message` / orchestrator logs. Do not publish. Re-run with `--force` only after the provider file is fixed or a different cycle is chosen. |
| Partial/incomplete steps | Manifest validation rejects missing expected steps/variables | Same as above; the previous good cycle stays live. Never manually mark a run `PUBLISHED`. |
| Stale public data | `freshness.status == "stale"` on `/models/runs` and in every provenance block; UI shows stale badge | Check pipeline logs and provider status; run pipeline manually; notify operator. |
| Processing backlog (planned cloud) | Queue/worker duration exceeds threshold | Inspect job logs; prioritize the newest required cycle; scale workers within budget. Locally, runs are sequential; avoid overlapping `nwi_scheduling run` invocations against the same DB. |
| Unreadable/missing product artifact | API returns 503 `product_unavailable` / `product_unreadable` / `database_unavailable` | Check that `data/processed/<model>/<run_id>/` artifacts exist and match DB `run_metadata.products`; re-run processing `nwi-process --run-id <id>` (or re-ingest with `--force`). Do not delete the DB row while investigating. |
| Failed run selected explicitly | API 409 `run_not_published` | Expected. Use the default (latest published) or a `PUBLISHED`/`SUPERSEDED` run id. |
| Storage growth | Measure `data/` size; in cloud, storage metrics/budget alerts | Apply retention (below). Do not delete artifacts referenced by a `PUBLISHED` run unless superseding/archiving the run first. |
| Database incident | `/health` fails, API 503 | Local: back up/restore `data/nwi.db`. Published datasets can be rebuilt by re-running the pipeline (`--force`) provided raw files remain. Production: follow managed PostgreSQL backup/restore procedure and verify with smoke tests. |
| Roll back a release | New API/web version misbehaves | Roll back the API/web revision while retaining the last known-good processed data and DB. Publish a new model run only after validation passes. |

### Resetting a single run locally

```powershell
# Re-ingest and reprocess a specific run (overwrites its artifacts)
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs --init-time 2026-12-27T12:00:00Z --force
```

### Manual smoke checklist after any operational change

- `GET /api/v1/health` shows `status: ok` and published run ids for both models.
- `GET /api/v1/models/runs` shows the latest runs `PUBLISHED`, previous ones `SUPERSEDED`, no unexpected `FAILED` latest cycle.
- `GET /api/v1/weather/daily?model=gfs&location_id=lagos-ng-la` returns WAT-grouped days with explicit partial/precipitation flags.
- `GET /api/v1/maps/frames?model=gfs` lists 17 frames and marks `precipitation_3h` missing at lead 0.
- `GET /api/v1/models/compare` reports `compatible: true` with common valid times.
- Web routes `/`, `/forecast`, `/maps`, `/models`, `/data` return 200; `/api/v1/...` through port 3000 returns the same JSON as port 8000.
- `pytest -q` and `npm test && npm run typecheck && npm run build` still pass.

## 5. Retention (recommended; not automated yet)

No retention job exists. Recommended starting policy once cloud lifecycle rules are configured (to be validated against cost measurements):

- Keep the last **2–3 published cycles per model** in hot storage for fast API reads; keep raw GRIB for the same window (enough for reprocessing/audit).
- Superseded runs older than the hot window can move to cool/archive tier or be deleted together with their DB products; mark `EXPIRED`.
- Retain logs 30 days (adjust to budget). Back up the metadata database daily with periodic restore tests.
- Never delete the raw/processed artifacts of the only `PUBLISHED` run for a model.

Measured local footprint for one 48 h cycle per model: GFS raw ≈ 1.4 MB (49 GRIB2 files + manifest), ECMWF raw ≈ 40.9 MB (17 GRIB2 files + manifest), processed NetCDF+JSON ≈ 13.4 MB (GFS `forecast.nc` 9.2 MB + ECMWF 4.4 MB + overview JSON 0.23 MB each), SQLite DB ≈ 0.16 MB. At 4 cycles/day × 2 models that is roughly **0.17 GB/day raw and 0.054 GB/day processed** (≈ 61 GB and ≈ 20 GB per year respectively) before lifecycle cleanup. These are measurements of one 48 h cycle, not a cost quote; longer horizons, tile products or satellite data will increase them.

## 6. Azure deployment plan (planned, not provisioned)

Mapping from local processes to the architecture baseline:

| Component | Local (verified) | Planned Azure |
| --- | --- | --- |
| Web | `next start` on port 3000 | Azure Static Web Apps / App Service or Container Apps; choose after SSR/routing tests |
| API | `nwi-api` (uvicorn) on port 8000 | Azure Container Apps, scale by HTTP demand; `/api/v1` public read-only |
| Ingestion / processing | `nwi_scheduling run` / `nwi-ingest` / `nwi-process` | Separate Container Apps Jobs, scheduled after each provider cycle, bounded retries and dead-letter handling |
| Database | SQLite `data/nwi.db` | Azure Database for PostgreSQL – Flexible Server (+ PostGIS once LGA geometry is added); confirm region/extension availability and sizing |
| Object storage | `LocalStorage` under `data/` | Azure Blob Storage containers for raw/processed artifacts; implements the `ObjectStorage` protocol (ADR-002) |
| Cache / queue | In-process TTL cache, sequential orchestration | Azure Managed Redis or compatible; choose queue mechanism only after job volume is measured |
| Secrets | `.env` (gitignored) | Azure Key Vault + managed identity; no credentials in source or images |
| Monitoring | stdout/stderr logs | Azure Monitor + Application Insights: provider failures, processing lag, stale data, API latency, storage growth, egress |
| Cost controls | none needed locally | Budget alerts, resource quotas, scale-to-zero for jobs, storage lifecycle rules, retention limits, egress monitoring before enabling recurring jobs |

Deployment sequence (when the Azure milestone is approved):
1. Confirm subscription, region, budget, PostgreSQL/Container Apps/Blob/Redis availability; create the cost prototype.
2. Implement and test the Azure Blob storage driver; containerise API and workers; verify ecCodes/cfgrib native libraries inside the images.
3. Provision PostgreSQL, run schema creation, update `NWI_DATABASE_URL`; verify idempotent seeding and artifact reads under the Blob driver.
4. Deploy jobs with a test cycle, verify validation failure path preserves the previous published run, and smoke-test API + web.
5. Add monitoring, budget alerts, backups + restore test, rollback procedure and documented ownership before enabling recurring schedules and a public launch.

## 7. Security checklist before any public deployment

- [ ] HTTPS termination and HSTS at the edge; API/web only reachable as intended.
- [ ] Secrets in Key Vault / managed identity; no `.env` or credentials in images or repo.
- [ ] Rate limiting on public API and map field endpoints; request size/parameter validation (present) reviewed.
- [ ] CORS restricted to the production web origin (`NWI_API_CORS_ORIGINS`).
- [ ] Least-privilege database roles and managed PostgreSQL firewall/private networking.
- [ ] Backups and a tested restore drill; retention rules configured.
- [ ] Budget alerts, quotas and cost ownership assigned.
- [ ] Dependency and container image scanning in CI.
- [ ] Accessibility, mobile/device and load testing completed; translation review completed before enabling locales without the draft notice.

## 8. Testing

```powershell
# Offline Python suite (does not touch data/ or the network)
.\.venv\Scripts\python.exe -m pytest -q

# Frontend
cd apps\web
npm test
npm run typecheck
npm run build
```

Live verification is a separate manual/CI step that runs the pipeline against providers and probes the API; see the verification record in `docs/ASSESSMENT.md`.
