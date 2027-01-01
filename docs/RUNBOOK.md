# Operations runbook

This runbook covers local (SQLite/filesystem) and Docker Compose operation of the current system (default 7-day horizon with provider-native mixed cadence), failure modes and recovery, migrations, storage drivers, scheduler/retention, testing, and the Azure Integration deployment path. **No Azure resources have been provisioned and the deployment workflow has not been run.** The Azure section describes the offline-validated IaC/workflow, not a record of deployment; QA evidence and unverified items are recorded in [PHASE2_REPORT.md](PHASE2_REPORT.md), [PHASE3_REPORT.md](PHASE3_REPORT.md), [PHASE4_REPORT.md](PHASE4_REPORT.md) and [PHASE5_REPORT.md](PHASE5_REPORT.md); release/rollback gates are in [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).

## 1. Environments and configuration

Settings come from environment variables or a repository-root `.env` file (copy `.env.example`; both are gitignored for local secrets). All have safe local defaults. Never commit `.env` or real secrets. Relative paths resolve against the repository root, not the current working directory.

| Setting(s) | Default | Purpose |
| --- | --- | --- |
| `NWI_ENV` | `development` | Environment label |
| `NWI_DATA_DIR` | `./data` | Local files root: raw GRIB, processed datasets, `nwi.db`, and the local pipeline lock file |
| `NWI_DATABASE_URL` | unset → SQLite `data/nwi.db` | Database connection. `postgres://`, `postgresql://` and `postgresql+psycopg2://` URLs are normalised to `postgresql+psycopg://` (psycopg 3) |
| `NWI_DATABASE_AUTO_CREATE` | `true` | Dev convenience: create missing tables on startup. Set `false` for PostgreSQL/production and run `alembic upgrade head` first |
| `NWI_GEOGRAPHY_DIR`, `NWI_PARAMETER_CONFIG` | `./datasets/...` | Geography and parameter configuration |
| `NWI_STORAGE_DRIVER` | `local` | `local` filesystem or `azure_blob` (Azure Blob Storage / Azurite) |
| `NWI_AZURE_STORAGE_CONNECTION_STRING` | unset | Storage connection string (Azurite locally or account key); treated as a secret |
| `NWI_AZURE_STORAGE_ACCOUNT_URL` | unset | Blob account URL for `DefaultAzureCredential` / managed identity; requires the `azure`/`all` extra (includes `azure-identity`) |
| `NWI_AZURE_STORAGE_CONTAINER` | `nwi-data` | Blob container name |
| `NWI_AZURE_STORAGE_PREFIX` | empty | Optional key prefix in the container (e.g. `local` in Compose, `prod` in Azure) |
| `NWI_INGEST_LEAD_HOURS` | `168` | Forecast horizon fetched (7 days; shorter horizons such as `48` remain supported). Native cadence changes over the horizon (GFS hourly 0–120 h then 3-hourly; ECMWF 3-hourly 0–144 h then 6-hourly) |
| `NWI_BBOX_WEST/SOUTH/EAST/NORTH` | `2.0, 3.5, 16.0, 15.0` | Provider subset window |
| `NWI_HTTP_TIMEOUT_SECONDS`, `NWI_HTTP_MAX_RETRIES`, `NWI_HTTP_BACKOFF_SECONDS` | `60`, `3`, `2` | Provider HTTP retry policy |
| `NWI_GFS_BASE_URL`, `NWI_GFS_FILTER_URL`, `NWI_ECMWF_BASE_URL` | provider defaults | Override only if a provider moves its catalogue |
| `NWI_PROCESSING_VERSION` | `0.1.0` | Recorded on every published run/product |
| `NWI_API_HOST`, `NWI_API_PORT` | `0.0.0.0`, `8000` | API bind address |
| `NWI_API_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Allowed browser origins for split-origin use |
| `NWI_CACHE_TTL_SECONDS` | `60` | In-process API cache TTL |
| `NWI_FRESH_AFTER_HOURS`, `NWI_DELAYED_AFTER_HOURS` | `8`, `16` | Freshness thresholds from `init_time` (`current` ≤ 8 h, `delayed` ≤ 16 h, else `stale`) |
| `NWI_RATE_LIMIT_ENABLED` | `false` | In-process fixed-window rate limit for `/api/v1` (health/docs exempt). Azure Bicep sets `true` on the API Container App; single-replica scope |
| `NWI_RATE_LIMIT_REQUESTS` | `300` | Requests per client key per window when rate limiting is enabled |
| `NWI_RATE_LIMIT_WINDOW_SECONDS` | `60` | Rate-limit fixed window in seconds |
| `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR` | `false` | Trust the rightmost `X-Forwarded-For` entry (only behind a trusted edge/proxy; Bicep sets `true` for the internal API behind Container Apps/Next) |
| `NWI_API_INTERNAL_URL` | `http://127.0.0.1:8000` | Next.js server-side rewrite target for `/api/*`; read at build/start time |
| `NEXT_PUBLIC_API_BASE_URL` | `/api` | Public API base for the browser |
| `NWI_PIPELINE_LOOP_INTERVAL_MINUTES` | `30` | Scheduler loop interval for `nwi-pipeline loop` |
| `NWI_PIPELINE_MAX_ATTEMPTS` | `3` | Bounded attempts per pipeline stage |
| `NWI_PIPELINE_RETRY_BACKOFF_SECONDS` | `15` | Base exponential backoff between attempts (`base × 2^(attempt-1)`) |
| `NWI_PIPELINE_LOCK_STALE_MINUTES` | `240` | Age after which a stale SQLite lock file may be reclaimed |
| `NWI_PIPELINE_STALE_RUN_MINUTES` | `45` | Age after which abandoned `VALIDATING`/`PROCESSING` runs are eligible for recovery |
| `NWI_RETENTION_OLDER_THAN_HOURS` | `120` | Expire non-published runs older than this |
| `NWI_RETENTION_KEEP_SUPERSEDED_PER_MODEL` | `2` | Keep this many newest superseded cycles per model regardless of age |
| `NWI_LOG_LEVEL` | `INFO` | Log level |
| `NWI_LOG_JSON` | `true` | JSON-lines logs (set `false` for compact human-readable logs) |

## 2. Database and migrations

The schema is managed by Alembic (`alembic.ini`, `migrations/`), with the initial revision `1d2e482d300c` creating all 8 tables and indexes. PostgreSQL uses `JSONB` for JSON columns; SQLite uses JSON text. Reference data (2 models, 3 data sources, 37 states/FCT, 72 places) is seeded idempotently on startup, including after migrations (`database_auto_create=false` still seeds reference data).

```powershell
# Local SQLite: apply migrations (creates data/nwi.db if needed)
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current

# PostgreSQL: set NWI_DATABASE_URL first, e.g.
#   postgresql+psycopg://nwi:nwi_local_dev_password@localhost:5432/nwi
#   or Azure: postgresql+psycopg://<user>:<pass>@<server>.postgres.database.azure.com:5432/nwi?sslmode=require
$env:NWI_DATABASE_URL="postgresql+psycopg://nwi:nwi_local_dev_password@localhost:5432/nwi"
$env:NWI_DATABASE_AUTO_CREATE="false"
.\.venv\Scripts\python.exe -m alembic upgrade head

# Inspect generated SQL offline (useful for reviewing PostgreSQL-only types)
.\.venv\Scripts\python.exe -m alembic upgrade head --sql
# Or target an explicit URL passed to Alembic:
.\.venv\Scripts\python.exe -m alembic -x url=postgresql+psycopg://nwi:nwi_local_dev_password@localhost:5432/nwi upgrade head --sql

# Downgrade one revision (destructive; local/test only)
.\.venv\Scripts\python.exe -m alembic downgrade -1
```

Rules:
- **Production:** set `NWI_DATABASE_AUTO_CREATE=false`, run `alembic upgrade head` before starting API/worker revisions. In Docker Compose the one-shot `migrate` service does this; API and worker wait for it to complete successfully.
- **Development:** `database_auto_create=true` is convenient for a fresh SQLite file, but schema changes still belong in Alembic migrations. The existing local `data/nwi.db` is stamped at head `1d2e482d300c`.
- **Backups:** SQLite — stop writes and copy `data/nwi.db` (plus WAL files if present); PostgreSQL — use provider/managed backup or `pg_dump`; restore and verify with `alembic current`, `/api/v1/health`, and a smoke query. Restore drills are not yet automated.
- **PostGIS:** the schema does not currently use PostGIS geometry types; state polygons remain versioned GeoJSON and aggregation uses shapely. The Compose/CI database image is PostGIS-enabled for future LGA geometry work.

## 3. Object storage

The API and workers use the `ObjectStorage` protocol (`nwi_core.storage`), never hard-coded local paths. Keys are safe relative POSIX paths (e.g. `raw/gfs/<run_id>/...`, `processed/gfs/<run_id>/forecast.nc`); traversal and absolute keys are rejected.

| Driver | Settings | Notes |
| --- | --- | --- |
| `local` (default) | `NWI_DATA_DIR` | Files stored under `data/`; `materialize()` yields the real path |
| `azure_blob` | connection string **or** account URL + managed identity, container, optional prefix | Compatible with Azurite. `materialize()` downloads a temp copy for cfgrib/xarray and cleans it up after use. `write_file()` uploads from a local temp file. Lazy-imports Azure SDKs |

- `GET /api/v1/health` calls `storage.check()` and reports `checks.storage` (`ok`, `driver`, backend details or a truncated error). A failed storage check makes `data.status` `degraded` and adds the warning `storage_unavailable`.
- Keys stored in the database are relative; the configured prefix is transparently applied by the Azure driver.
- Local Azurite settings are in `docker-compose.yml` (`http://azurite:10000/devstoreaccount1` inside containers; `http://127.0.0.1:10000/devstoreaccount1` from the host). The Compose account key is the public Azurite development key and must never be used in Azure.
- Managed identity in Azure needs **Storage Blob Data Contributor** on the storage account/container. Leave `NWI_AZURE_STORAGE_CONNECTION_STRING` unset when using `NWI_AZURE_STORAGE_ACCOUNT_URL`.
- Retention deletes objects under a run's `raw/` and `processed/` prefixes; never configure a prefix that overlaps another environment or shared data.

## 4. Pipeline, scheduler and retention

One-shot orchestrator (ingest → validate → process → publish for each model):

```powershell
# Latest complete cycle for both models, default 7-day (168 h) horizon
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs,ecmwf --lead-hours 168

# Shorter smoke cycle (48 h) remains supported
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs,ecmwf --lead-hours 48

# A specific cycle or force re-ingestion
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs --init-time 2026-12-27T12:00:00Z --force

# Inspect persisted runs and processing jobs
.\.venv\Scripts\python.exe -m nwi_scheduling status

# Scheduler operations
.\.venv\Scripts\python.exe -m nwi_scheduling retention --dry-run
.\.venv\Scripts\python.exe -m nwi_scheduling retention
.\.venv\Scripts\python.exe -m nwi_scheduling tick
.\.venv\Scripts\python.exe -m nwi_scheduling loop --once
.\.venv\Scripts\python.exe -m nwi_scheduling loop --interval-minutes 30
```

Individual stages remain runnable for job containers:

```powershell
.\.venv\Scripts\nwi-ingest.exe discover --model gfs --lead-hours 168
.\.venv\Scripts\nwi-ingest.exe run --model gfs --lead-hours 168
.\.venv\Scripts\nwi-process.exe --model gfs      # or --run-id gfs-20261227T12Z
```

Expected cadence in production: GFS publishes 4 cycles/day (roughly 00/06/12/18 UTC + ~3–5 h latency) with hourly steps through 120 h and 3-hourly steps thereafter; a 168 h horizon needs the 137 native steps 0–120 + 123–168. ECMWF Open Data cycles are 4/day, 3-hourly through 144 h then 6-hourly; 06/18 UTC cycles end at 144 h, so a 168 h horizon is discovered from 00/12 UTC cycles (53 native steps). Schedule shortly after each cycle typically becomes complete, with a retry window. Locally, run manually or through the scheduler loop/worker profile.

### What the orchestrator does per model

1. Discover the latest complete cycle for the requested horizon from the provider catalogue (probing file availability for required steps).
2. Download required steps/variables/subset into `raw/<model>/<run_id>/` via the active storage driver, with HTTP retries/backoff.
3. Validate every GRIB file and the manifest (magic/trailer, ecCodes scan, expected variables/levels/units, init/valid consistency, grid bbox coverage, step completeness). On failure: record `FAILED` with `error_message`, keep the previous published run, do not publish.
4. Process: decode, subset to the 57 × 47 grid, normalise units, derive fields, compute state overview, write `forecast.nc`, `metadata.json`, `overview.json`, insert `forecast_products` rows, mark the run `PUBLISHED` and supersede the model's previous published run.
5. Re-running a published run is skipped unless `--force`; if a published run has a shorter horizon than requested, ingestion extends it.

### Retries, dead-letter and recovery

- Each ingest/process stage runs with bounded attempts (`NWI_PIPELINE_MAX_ATTEMPTS`) and exponential backoff (`NWI_PIPELINE_RETRY_BACKOFF_SECONDS`, CLI `--max-attempts`, `--retry-backoff-seconds`).
- Failed attempts create/update `processing_jobs` rows; a retryable failure is marked `RETRYING`, a final failure `DEAD_LETTER` with the error, and success `SUCCEEDED`. A failed publish never replaces the last good cycle.
- On every tick, abandoned runs in `VALIDATING`/`PROCESSING` older than `NWI_PIPELINE_STALE_RUN_MINUTES` that are newer than the current published run are recovered by reprocessing under the same lock. An old run can never supersede a newer published one.
- Overlap protection: `nwi-pipeline run` and scheduler ticks share one lock — a PostgreSQL session advisory lock (`0x4E574950`) or, for SQLite, an atomic lock file `NWI_DATA_DIR/.pipeline.lock` (stale after `NWI_PIPELINE_LOCK_STALE_MINUTES`). If the lock is held, the command returns `status: busy` and exits 0 without doing work.
- `tick` runs lock → stale-run recovery → retention → pipeline, reporting `status` `ok`, `busy`, `degraded` or `failed` plus `errors`. `loop` repeats ticks at the configured interval, catches tick exceptions so one bad tick does not kill the loop, and exits non-zero if the last tick failed. `loop --once` is useful for a cron/Job invocation.

### Retention policy (automated)

`nwi-pipeline retention` / `python -m nwi_scheduling retention` (and every scheduler `tick`/`loop`) applies:
- The current `PUBLISHED` run per model is **never** touched.
- Superseded runs are kept for at least `NWI_RETENTION_KEEP_SUPERSEDED_PER_MODEL` newest cycles **and** are only expired when older than `NWI_RETENTION_OLDER_THAN_HOURS`.
- `FAILED` runs and abandoned non-terminal runs older than the cutoff are expired; their error message is retained for traceability.
- Expiring deletes all objects under `raw/<model>/<run_id>/` and `processed/<model>/<run_id>/` via the storage driver, marks product rows `EXPIRED`, and sets the run status `EXPIRED` (with `run_metadata.expired_at`/`expired_from_status`). The row remains listed by `/api/v1/models/runs` for audit.
- Explicit API requests for an expired run return HTTP **410 `run_expired`**. Default latest-published lookups are unaffected.
- Use `retention --dry-run` (or `tick --dry-run-retention`) to count candidate objects without deleting anything. Output is JSON with `expired`/`count`/`errors`; exit code is 1 if any cleanup error occurred.

## 5. Running the services

### Localhost without Docker

```powershell
# API (port 8000), structured logs according to NWI_LOG_*
.\.venv\Scripts\python.exe -m nwi_api            # or nwi-api.exe --host 127.0.0.1 --port 8000

# Web (production build, port 3000)
cd apps\web
npm run build
npm run start                                    # uses build-time NWI_API_INTERNAL_URL for rewrites
```

Development: `npm run dev` in `apps/web`. Smoke checks:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod "http://127.0.0.1:3000/api/v1/models"
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:3000/forecast).StatusCode
```

Note: the rewrite destination is read from `NWI_API_INTERNAL_URL` when Next.js loads `next.config.ts` (dev/start/build). If the API host changes, rebuild/restart the web app.

### Docker Compose local Azure-parity stack

Prerequisites: Docker Desktop in Linux containers mode with the daemon running (WSL 2 backend on Windows), ~4 GB RAM available, free CPU/disk for the ~1.2 GB API/migration and ~340 MB web images, and free host ports 3000, 8000, 5432 and 10000. If a host port is already in use, override it with `NWI_WEB_HOST_PORT`, `NWI_API_HOST_PORT`, `NWI_POSTGRES_HOST_PORT` or `NWI_AZURITE_HOST_PORT` (Compose interpolation; internal service addresses are unchanged; use the mapped port when opening the app or connecting from the host). First runs pull images and build Python/npm dependencies.

| Service | Image/build | Host port | Purpose |
| --- | --- | --- | --- |
| `postgres` | `postgis/postgis:16-3.4` | 5432 | PostgreSQL 16 + PostGIS, DB `nwi`, user `nwi`, dev password `nwi_local_dev_password` |
| `azurite` | `mcr.microsoft.com/azure-storage/azurite:latest` | 10000 | Local Azure Blob API; container `nwi-data`, prefix `local` |
| `migrate` | root `Dockerfile` | — | Runs `alembic upgrade head` once and exits |
| `api` | root `Dockerfile` (`nwi-api`) | 8000 | FastAPI reading Postgres + Azurite; healthcheck on `/api/v1/health` |
| `web` | `apps/web/Dockerfile` | 3000 | Next.js standalone server built with `NWI_API_INTERNAL_URL=http://api:8000` |
| `worker` | root `Dockerfile`, profile `worker` | — | Runs `nwi-pipeline loop` (recovery, retention, ingest/process) |

```powershell
# Validate compose without starting anything
docker compose config --quiet

# db + azurite + migrate + api + web
docker compose up --build -d
docker compose ps
docker compose logs -f api

# Publish a forecast cycle once (no published runs exist right after first migration)
docker compose --profile worker run --rm worker nwi-pipeline run --models gfs,ecmwf --lead-hours 168

# Optional continuous scheduler worker
docker compose --profile worker up -d --build

# Stop/remove containers (keeps Postgres/Azurite volumes) or DESTRUCTIVELY reset volumes
docker compose stop
docker compose down
docker compose down -v
```

Local development credentials in `docker-compose.yml` are not secrets for Azure; never reuse them. The web image bakes the API URL at build time, so changing the API service name/URL requires rebuilding `web`. Compose hard-codes the containers' PostgreSQL URL, storage driver (`azure_blob`), Azurite connection string and container name so that a host `.env` configured for plain-localhost/hybrid runs cannot leak into the Compose stack; only the storage prefix and Compose host-port overrides are interpolated from the environment. The Postgres healthcheck uses `pg_isready -h 127.0.0.1` over TCP so the `migrate` service waits for the final PostGIS server rather than the image's temporary initdb socket.

This Compose stack was verified locally on 1 January 2027 (Docker Desktop 29.10.1, host ports overridden to 5433/3001): fresh volumes, `migrate` exit 0 at Alembic head `1d2e482d300c`, healthy API/web, a live GFS+ECMWF 48 h pipeline run in the `worker` container publishing to PostgreSQL + Azurite, idempotent rerun, retention dry run, API/web smoke and the env-gated integration tests (80 passed). See [PHASE2_REPORT.md](PHASE2_REPORT.md) section 3 for details and remaining unverified items.

### Hybrid mode (dependencies in Docker, apps on host)

Useful for hot-reload development against real PostgreSQL/Azurite:

```powershell
docker compose up -d postgres azurite
docker compose exec postgres psql -U nwi -d nwi -c "CREATE DATABASE nwi_test;"   # once, for tests
```

Set in host `.env`:

```dotenv
NWI_DATABASE_URL=postgresql+psycopg://nwi:nwi_local_dev_password@localhost:5432/nwi
NWI_DATABASE_AUTO_CREATE=false
NWI_STORAGE_DRIVER=azure_blob
NWI_AZURE_STORAGE_CONNECTION_STRING=DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;
NWI_AZURE_STORAGE_CONTAINER=nwi-data
NWI_AZURE_STORAGE_PREFIX=local
```

Then run `alembic upgrade head`, publish a cycle and start `nwi-api`/web on the host. Host processes use `127.0.0.1:10000`; containers use `azurite:10000`.

### PostgreSQL + Azurite integration tests

The two env-gated integration test modules run against disposable resources (they reset/drop data; never point them at valuable databases). They were verified locally on 1 January 2027 against the Compose PostGIS container and Azurite: **80 passed, 1 warning** in 51.38 s (both integration tests ran).

```powershell
# Create the disposable test DB once (use the mapped Postgres host port if overridden)
docker compose exec postgres psql -U nwi -d nwi -c "CREATE DATABASE nwi_test;"

$env:NWI_TEST_POSTGRES_URL="postgresql+psycopg://nwi:nwi_local_dev_password@localhost:5432/nwi_test"
$env:NWI_TEST_AZURE_STORAGE_CONNECTION_STRING="DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
.\.venv\Scripts\python.exe -m pytest -q
```

## 6. Observability and health

- **Logging:** `nwi_api` and `nwi-pipeline` configure structured logging from `NWI_LOG_LEVEL`/`NWI_LOG_JSON` (default JSON-lines to stdout). The API request middleware logs `http.request` with `request_id`, `method`, `path`, `status_code`, `duration_ms`; it echoes/sets `X-Request-ID` and adds `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, `Permissions-Policy: geolocation=(), microphone=(), camera=(), payment=()` and `Strict-Transport-Security: max-age=31536000`. Scheduler/worker logs include events with `run_id`/`model_id`/status where available. Logs avoid secrets and full secret-bearing URLs.
- **Rate limiting:** when `NWI_RATE_LIMIT_ENABLED=true`, `/api/v1/*` requests (health, docs, root, OPTIONS exempt) are limited per client key with an in-process fixed window. Exceeded requests return HTTP 429 with the standard error envelope (`code: rate_limited`), `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` headers; allowed responses carry the three `X-RateLimit-*` headers too. With `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR=true`, the rightmost `X-Forwarded-For` entry is used (trusted edge value); otherwise the socket peer address is used. The store is per-process: use a shared backend (e.g. Redis) before running multiple API replicas. Local/E2E default is disabled; Azure Bicep sets `NWI_RATE_LIMIT_ENABLED=true`, 300 requests/60 s, trusted forwarded headers (verify IP handling from Container Apps logs after deployment).
- **Web headers:** Next.js responses add `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy` and `Strict-Transport-Security`; local plain HTTP browsers ignore HSTS, and Container Apps terminates HTTPS in Azure.
- **Health (`GET /api/v1/health`):**
  - Database reachable → `checks.database.ok=true`; database failure → HTTP 503 `database_unavailable`.
  - Storage check passes → `status: ok`; storage failure → HTTP 200 with `status: degraded`, `checks.storage.ok=false` and warning `storage_unavailable` (so the service can report degradation rather than disappearing).
  - `published_runs` maps each model to latest run id, init/publish times, `data_age_hours`, `freshness` and `stale`; `stale_models` and warnings include `stale_forecast:<model>` for runs older than the stale threshold, and `no_published_runs` if none exist.
  - Staleness does not make `status` degraded; consumers/alerting should check `stale`/`warnings` as well as `status`.
- **No metrics/tracing backend yet:** Azure Monitor/Application Insights integration, alert rules and dashboards are planned, not implemented.

## 7. Failure modes and recovery

| Trigger | Detection | Action |
| --- | --- | --- |
| Provider outage / cycle unavailable | Orchestrator reports discovery/download failure; run recorded `FAILED` with error; stage retried up to max attempts then job `DEAD_LETTER` | Do not retry indefinitely; rerun pipeline after provider recovers or next tick/cycle. Last `PUBLISHED` run remains served, with freshness moving `current` → `delayed` (> 8 h) → `stale` (> 16 h) on `/api/v1/health`, `/api/v1/models/runs`, provenance and UI. |
| Bad GRIB product | Validation raises `ManifestError`; run `FAILED`, job `DEAD_LETTER` after final attempt | Inspect `forecast_runs.error_message` / logs. Do not publish. Re-run with `--force` only after provider file is fixed or another cycle is chosen. |
| Partial/incomplete steps | Manifest validation rejects missing expected steps/variables | Same as above; previous good cycle stays live. Never manually mark a run `PUBLISHED`. |
| Unsupported horizon / cadence | Ingestion reports `ValueError`/provider discovery failure (e.g. GFS >120 h not multiple of 3; ECMWF >144 h not multiple of 6; ECMWF 168 h requested on a 06/18 cycle with no later indexes) | Use a supported native schedule (`--lead-hours 168`, or a shorter horizon such as 48). For ECMWF >144 h wait for the 00/12 UTC cycle; do not edit step lists or fabricate intermediate steps. |
| Pipeline lock busy | `run`/tick returns `status: busy`, `reason: pipeline_lock_held` | Another pipeline/scheduler process is active. Let it finish; check `nwi_scheduling status` and logs. Do not delete the SQLite lock unless the owning process is dead and the lock is stale (or rely on `NWI_PIPELINE_LOCK_STALE_MINUTES`). PostgreSQL advisory locks release when the session ends. |
| Crashed worker / abandoned run | Run left `VALIDATING`/`PROCESSING` past `NWI_PIPELINE_STALE_RUN_MINUTES` | Next scheduler tick recovers only runs newer than the current published cycle, reprocesses under the lock and records job attempts; check `recovery` in tick output/logs. |
| Stale public data | `freshness.status == "stale"` on `/api/v1/models/runs` and provenance; `/api/v1/health` `stale: true` and `warnings: ["stale_forecast:..."]`; UI stale badge | Check pipeline logs and provider status; run `nwi-pipeline run` or `tick` manually; notify operator. |
| Retention expired a run | Explicit request returns 410 `run_expired`; run row status `EXPIRED`; products `EXPIRED` | Expected after retention. Use the latest published run or re-run the pipeline for a new cycle. Expired rows remain for audit. |
| Failed run selected explicitly | API 409 `run_not_published` | Expected. Use latest published or a `PUBLISHED`/`SUPERSEDED` run id. |
| Storage unavailable | `/api/v1/health` `status: degraded`, `checks.storage.ok=false`, warning `storage_unavailable`; API reads may return 503 `product_unavailable`/`product_unreadable` | Check storage credentials, container existence, network/firewall/identity role, and local `NWI_DATA_DIR`. Restore access; artifacts remain in storage unless retention deleted them. |
| Unreadable/missing product artifact | API returns 503 `product_unavailable` / `product_unreadable` / `database_unavailable` | Check active storage driver/prefix and that artifacts exist and match DB `run_metadata.products`; re-run processing (`nwi-process --run-id <id>`) or re-ingest with `--force`. Do not delete the DB row while investigating. |
| Database incident | `/api/v1/health` returns 503 `database_unavailable`; API errors | Local: restore/back up `data/nwi.db`. Published datasets can be rebuilt by re-running the pipeline (`--force`) if raw files remain. Production: follow managed PostgreSQL backup/restore procedure and verify with smoke tests. |
| Storage growth | Measure `data/` size (local) or container metrics (Azure) | Run `nwi-pipeline retention --dry-run` then `retention`/`tick`; adjust thresholds; verify storage lifecycle rules later. Do not delete artifacts of the only `PUBLISHED` run manually. |
| Processing backlog (planned cloud) | Queue/worker duration exceeds threshold | Inspect job logs; prioritize newest required cycle; scale workers within budget. Locally runs are sequential under the lock. |
| Roll back a release | New API/web version misbehaves | Roll back API/web revision while retaining last known-good data and DB; apply backwards-compatible migrations first. Publish a new model run only after validation passes. |

### Resetting/reprocessing a single run locally

```powershell
# Re-ingest and reprocess a specific run (overwrites its artifacts)
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs --init-time 2026-12-27T12:00:00Z --force
```

### Manual smoke checklist after any operational change

- `GET /api/v1/health` shows `status: ok`, `checks.database.ok=true`, `checks.storage.ok=true` with the expected driver, and published run ids for both models; check `stale`/`warnings`.
- `GET /api/v1/models/runs` shows latest runs `PUBLISHED`, previous ones `SUPERSEDED`, expired runs `EXPIRED`, no unexpected `FAILED` latest cycle.
- `alembic current` reports head `1d2e482d300c` (or later migration).
- `GET /api/v1/weather/daily?model=gfs&location_id=lagos-ng-la` returns WAT-grouped days (8 days for 168 h) with explicit partial/precipitation flags and `sampling_cadence_segments`.
- `GET /api/v1/maps/frames?model=gfs` lists native frames (57 for a 168 h run; 17 for a 48 h run) and marks `precipitation_3h` missing at lead 0; for ECMWF at 168 h it lists 53 frames and marks `precipitation_3h` missing at leads 0, 150, 156, 162 and 168 h.
- `GET /api/v1/models/compare` reports `compatible: true` with common native map frames (count depends on both models' initialisation times and cadence; 3-hour precipitation is unavailable at ECMWF 6-hourly late frames).
- Web routes `/`, `/forecast`, `/maps`, `/models`, `/data` return 200; `/api/v1/...` through port 3000 returns the same JSON as port 8000.
- `nwi-pipeline status` shows expected runs/jobs; `nwi-pipeline retention --dry-run` has no unexpected candidates.
- `pytest -q` and `npm test && npm run typecheck && npm run build` still pass (and Playwright E2E after frontend/build changes).

## 8. Testing and QA

```powershell
# Offline Python suite (SQLite + fakes; does not touch data/ or network)
.\.venv\Scripts\python.exe -m pytest -q

# Env-gated PostgreSQL + Azurite integration tests: set NWI_TEST_* as shown above

# Frontend
cd apps\web
npm test
npm run typecheck
$env:NWI_API_INTERNAL_URL="http://127.0.0.1:8001"
npm run build
npx playwright install chromium
npm run test:e2e

# Local API load probe (in-process deterministic fixture by default)
cd ..\..
.\.venv\Scripts\python.exe scripts\load_test.py --requests 300 --concurrency 8
.\.venv\Scripts\python.exe scripts\load_test.py --base-url http://127.0.0.1:8000 --requests 200
```

- **Playwright (`apps/web/e2e/app.spec.ts`)** launches a deterministic fixture API (`scripts/e2e_fixture_api.py`, port 8001) and the standalone production web server (`scripts/start-standalone.mjs`, default port 3000) via `playwright.config.ts`. It covers core pages, search/navigation, forecast/maps/models/data, model comparison, error/empty handling, keyboard/focus, mobile 390 px overflow checks, reduced motion, and axe scans on all six routes plus the compare map. The fixture uses `tests.synthetic` only and never production data/providers.
- **Lab vitals (`apps/web/e2e/perf.spec.ts`)** measure LCP, CLS, TTFB, DCL, load, resource count/bytes and JS bytes on the five main pages with loose local guardrails (LCP < 6000 ms, CLS < 0.25), merging results into `apps/web/test-results/vitals.json`. These are lab regression guardrails, not field performance budgets or production capacity claims.
- **Load probe** (`scripts/load_test.py`) is dependency-free and reports error rates and p50/p90/p95/p99 latencies; by default it runs against an in-process synthetic fixture, so numbers describe this machine/test fixture only. Point it at a running local API with `--base-url` for smoke load checks; do not run destructive load against production without agreement.
- **CI** (`.github/workflows/ci.yml`): `python` job runs pytest with PostgreSQL and Azurite service containers and creates `nwi_test`; `web` job runs typecheck, Vitest, Chromium install, production build with `NWI_API_INTERNAL_URL=http://127.0.0.1:8001`, and Playwright E2E/axe, uploading the report on failure; `docker` job builds both images and validates compose. The workflow has not yet been executed on GitHub from this workspace.

## 9. Azure deployment (Integration IaC prepared; not provisioned)

**No Azure resources have been created, no deployment workflow has been executed against Azure, and no Azure credentials/role assignments exist yet.** Phase 3 added offline-validated infrastructure-as-code, an OIDC deployment workflow and a smoke checker; Phase 5 extended them with the least-privilege app DB role job, rate-limit env/headers checks and release gates:

- `infra/bicep/foundation.bicep` and `infra/bicep/apps.bicep` (structure, prerequisites, role assignments and full deployment instructions are in [infra/bicep/README.md](../infra/bicep/README.md))
- `.github/workflows/deploy-azure.yml` (manual `workflow_dispatch` OIDC deployment)
- `scripts/smoke_check.py` (dependency-free post-deployment smoke checker)
- `.github/workflows/ci.yml` `infra` job (Bicep build validation; not yet run on GitHub)

See [PHASE3_REPORT.md](PHASE3_REPORT.md) for deliverables, local validation evidence and the unverified list.

| Component | Local verified path | Azure target (defined in Bicep; not deployed) |
| --- | --- | --- |
| Web | Next.js dev/standalone on port 3000 | Container App `ca-<base>-web-<stage>` (external ingress :3000, HTTPS, scale-to-zero); image built with `NWI_API_INTERNAL_URL=https://<api-app>.internal.<environment-default-domain>` because Next.js bakes rewrites at build time |
| API | `nwi-api` on port 8000 | Container App `ca-<base>-api-<stage>` (internal ingress :8000, HTTPS, readiness `/api/v1/health`, liveness/startup `/`, scale-to-zero, max 2 by default); reachable publicly only through the web rewrite |
| Database | SQLite; PostgreSQL+Azurite via Compose/integration tests | PostgreSQL Flexible Server 16, Burstable `Standard_B1ms`, 32 GB, 7-day backup retention, no geo-redundant backup/HA, database `nwi`, `AllowAzureServices` firewall rule (integration-stage public access + TLS); app currently uses the server admin login |
| Migrations | `alembic upgrade head` (`migrate` compose service) | Manual Container Apps Job `job-<base>-migrate-<stage>` running `alembic upgrade head` with the API image **as the admin role**; workflow runs it after app deployment and can skip it (with role provisioning) for rollback |
| DB least-privilege role | `scripts/provision_db_role.py` (verified locally against PostgreSQL 16) | Manual Container Apps Job `job-<base>-db-role-<stage>` running `python scripts/provision_db_role.py` with admin URL + app password; creates/updates `nwi_app` with CONNECT/schema USAGE/table+sequence DML, revokes CREATE on `public` and write on `alembic_version`. API and pipeline jobs use the app role; migrations/role provisioning use the admin URL. Workflow runs this job after migration before pipeline/smoke (skipped together with migration on rollback). |
| Pipeline | `nwi-pipeline run/tick/loop` | Scheduled Container Apps Job `job-<base>-pipeline-<stage>` running `nwi-pipeline tick` as the app DB role, default cron `30 */6 * * *` UTC (4/day), 1 CPU/2 GiB, timeout 3600 s (a measured 168 h live cycle took ~14 min clean sequential, ~20 min including discovery/retries); can also be started on demand from the workflow/CLI; PostgreSQL advisory lock prevents overlap |
| Object storage | `LocalStorage` or Azurite via `AzureBlobStorage` | Storage account `Standard_LRS`, private container `nwi-data`, stage prefix; shared-key and anonymous access disabled; API/jobs authenticate with user-assigned managed identity + `Storage Blob Data Contributor` |
| Identity/secrets | `.env` (gitignored) | User-assigned identities: `apiIdentity` (`AcrPull` + `Storage Blob Data Contributor`, used by API/migrate/db-role/pipeline with `AZURE_CLIENT_ID` set for `DefaultAzureCredential`) and `webIdentity` (`AcrPull` only). PostgreSQL admin and app-role passwords are GitHub environment secrets passed as secure Bicep parameters and stored as Container Apps secrets (`admin-database-url`, `app-database-url`, `app-db-password`); Key Vault references are not wired yet. No credentials in images/repo |
| Logs/monitoring | JSON logs to stdout; `/api/v1/health` | Log Analytics workspace (30-day default retention) receiving Container Apps logs; action group; scheduled query alert on API 5xx JSON response logs; monthly budget alerts at 80% actual and 100% forecasted. Stale-data/provider-failure/pipeline-job-failure alerts and App Insights tracing are not implemented yet |
| Registry | Local Docker images | ACR Basic (`adminUserEnabled=false`), images tagged with the 12-character Git SHA, pulled via managed identity `AcrPull` |
| Cost controls | Manual thresholds | Budget amount (workflow input; default 25 in billing currency), email budget alerts, scale-to-zero apps, scheduled ticks aligned to 6-hour provider cycles, retention settings, log retention. ACR Basic and PostgreSQL incur fixed charges while provisioned |

The Azure environment variables are generated by `apps.bicep` (no manual `.env` paste): `NWI_ENV=<stage>`, `NWI_DATABASE_URL` (secret ref; API/pipeline use the least-privilege app role via `app-database-url`, while migration/role jobs use the admin URL via `admin-database-url`; both `postgresql+psycopg://...?sslmode=require` with URL-encoded passwords), `NWI_DATABASE_AUTO_CREATE=false`, `NWI_STORAGE_DRIVER=azure_blob`, `NWI_AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.<storage-suffix>`, `NWI_AZURE_STORAGE_CONTAINER=nwi-data`, `NWI_AZURE_STORAGE_PREFIX=<stage>`, `NWI_DATA_DIR=/tmp/nwi-data`, `NWI_GEOGRAPHY_DIR=/app/datasets/geography`, `NWI_PARAMETER_CONFIG=/app/datasets/parameter-config/parameters.json`, `NWI_LOG_JSON=true`, `NWI_LOG_LEVEL=INFO`, `NWI_API_CORS_ORIGINS=https://<web-fqdn>`, `NWI_RATE_LIMIT_ENABLED=true`, `NWI_RATE_LIMIT_REQUESTS=300`, `NWI_RATE_LIMIT_WINDOW_SECONDS=60`, `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR=true`, ingest/pipeline retry/retention settings, and `AZURE_CLIENT_ID=<apiIdentity clientId>`. Leave `NWI_AZURE_STORAGE_CONNECTION_STRING` unset (managed identity path).

### Deployment workflow prerequisites and roles

Configure the GitHub environment `azure-integration` (or `azure-staging`) with secrets:

- `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
- `NWI_POSTGRES_ADMIN_PASSWORD` (12+ characters; migration/role-provisioning admin only)
- `NWI_APP_DB_PASSWORD` (12+ characters; least-privilege app DB role password)
- `NWI_ALERT_EMAIL`

Add a GitHub OIDC federated credential with subject `repo:<owner>/<repo>:environment:azure-integration` (issuer `https://token.actions.githubusercontent.com`, audience `api://AzureADTokenExchange`). The deployment service principal needs `Contributor`, `User Access Administrator` (for the Bicep role assignments) and `AcrPush` (for image push; ACR admin user is disabled) at the target resource group scope, plus permission to create the group if it does not exist. Register `Microsoft.App`, `Microsoft.OperationalInsights`, `Microsoft.Storage`, `Microsoft.ContainerRegistry`, `Microsoft.DBforPostgreSQL`, `Microsoft.ManagedIdentity`, `Microsoft.Insights`, `Microsoft.Authorization` and `Microsoft.Consumption` as needed. Confirm subscription/credit, region availability and budget before approving a deployment.

Dispatch **Deploy Azure integration** from GitHub Actions. It validates the templates, deploys `foundation.bicep`, builds/pushes both images, deploys `apps.bicep`, runs the admin migration job, runs the database role provisioning job (admin URL → least-privilege app role), starts one app-role `nwi-pipeline tick` execution unless skipped, runs the smoke check and writes a summary. `image_tag` redeploys an existing ACR tag without rebuilding; `skip_migration` (also skips role provisioning) / `skip_pipeline_run` support rollback without touching schema or last-known-good data. The API container may temporarily fail readiness (schema/role missing) until the migration and role jobs finish; smoke waits for recovery. See [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) for the release/rollback gate.

### Offline validation and smoke commands (run locally)

```powershell
# Bicep compile (validated with standalone Bicep CLI 0.50.24; both exited 0 with no diagnostics)
bicep build infra\bicep\foundation.bicep --outfile "$env:TEMP\foundation.json"
bicep build infra\bicep\apps.bicep --outfile "$env:TEMP\apps.json"

# Smoke checker against the local standalone build + deterministic fixture API (test-only data)
.\.venv\Scripts\python.exe scripts\smoke_check.py --base-url http://127.0.0.1:3000 --allow-stale

# Smoke checker against the deployed web origin (used by the workflow)
python scripts\smoke_check.py --base-url https://<web-fqdn> --wait-seconds 300
```

## 10. Security checklist before any public deployment

Status reflects local Phase 5 preparation. **No item is considered verified on Azure yet**; unchecked items remain required before public launch. See [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) for the full release/rollback gate.

- [x] **HTTPS/security headers (local):** Next.js responses and API middleware set `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, `Permissions-Policy` and `Strict-Transport-Security: max-age=31536000`. *Prepared:* Container Apps ingress supplies HTTPS and the API is internal-ingress only in Bicep. *Azure pending:* deployed header check, custom domain/TLS and WAF.
- [x] **Rate limiting (local):** in-process fixed-window limiter for `/api/v1/*` (health/docs/root/OPTIONS exempt), 429 envelope with `Retry-After`/`X-RateLimit-*`, trusted rightmost `X-Forwarded-For` option, tests. *Prepared:* Bicep enables it (`300 req/60 s`) on the API Container App. *Limits:* single-replica in-process store; move to Redis/shared store before scaling API replicas; verify client IP extraction from Container Apps logs after deployment.
- [x] **CORS restricted:** `NWI_API_CORS_ORIGINS` allowlist; Bicep sets it to the web HTTPS origin; tests cover allowed/denied origins and preflight methods only (`GET`, `OPTIONS`, no credentials).
- [x] **Dependency and image scanning gates:** `pip-audit --skip-editable` and `npm audit --audit-level=high` pass locally (0 known vulnerabilities); CI adds a `security` job for both, Trivy HIGH/CRITICAL image scans (ignore-unfixed) in the `docker` job, and `.github/dependabot.yml`. *GitHub pending:* CI/scan jobs have not run on GitHub.
- [x] **Least-privilege app database role (local PostgreSQL 16 verified):** `scripts/provision_db_role.py` creates/updates the app login with CONNECT, schema USAGE, table/sequence DML, revokes CREATE on `public` and write on `alembic_version`. Bicep adds a manual `db-role` job and workflow runs it after migrations; API/pipeline use the app role, only migration/role provisioning use the admin URL. *Azure pending:* deploy and verify role job/permissions.
- [ ] **Secrets in Key Vault:** storage/ACR use managed identity with no keys, but PostgreSQL admin/app passwords are Bicep secure parameters stored as Container Apps secrets, not Key Vault references. *Gap.*
- [ ] **Database firewall/private networking:** integration-stage template uses `AllowAzureServices` and public access; no VNet/private endpoints or admin-login restriction beyond job separation. *Gap.*
- [x] **Storage container private / least privilege (Bicep prepared):** shared-key and public access disabled; `apiIdentity` has Blob Data Contributor, `webIdentity` only AcrPull; verify after deployment.
- [x] **Local backup/restore drill:** `pg_dump`/`pg_restore` against Compose PostgreSQL 16 restored 9 tables, Alembic head and marker data. *Azure pending:* managed PostgreSQL PITR/restore drill and documented RTO/RPO.
- [ ] **Budget alerts, quotas and cost ownership:** Bicep defines a monthly budget (80% actual / 100% forecasted email alerts), action group and tags; quotas are not configured, ownership must be assigned, and nothing is deployed.
- [ ] **Accessibility, mobile/device and load testing:** lab Playwright/axe/vitals/load probe pass against local fixtures; physical devices, screen-reader walkthrough, real-network field performance, formal WCAG audit and capacity testing remain outstanding.
- [ ] **Logging/monitoring alert rules and incident ownership:** structured JSON logs, Log Analytics, action group, API 5xx scheduled query alert and budget alerts are in Bicep; stale/provider-failure/job-failure alerts, live alert verification and incident ownership remain.
