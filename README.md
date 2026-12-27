# Nigeria Weather Intelligence (NWI)

Independent, free, national weather intelligence platform for Nigeria — 36 states and the Federal Capital Territory. NWI ingests real numerical weather prediction data from NOAA GFS and ECMWF IFS, validates and normalises it to a Nigeria window, publishes traceable forecast datasets, and serves them through a versioned API and a web application.

> **Status:** Milestone 1 vertical slice is implemented and verified locally against live GFS and ECMWF model cycles. **Nothing has been deployed to the cloud, and no git commit has been created yet.** See [docs/ASSESSMENT.md](docs/ASSESSMENT.md) for the full assessment and [docs/RUNBOOK.md](docs/RUNBOOK.md) for operations.

## What works today

- **Live ingestion** of two real model cycles: NOAA GFS via the NOMADS GRIB filter (hourly steps 0–48 h, 49 steps) and ECMWF IFS Open Data 0.25° via HTTP range requests (3-hourly steps 0–48 h, 17 steps).
- **Validation before processing**: GRIB magic/trailer, ecCodes scan, init/valid time consistency, units/levels, grid coverage of the Nigeria window, expected variables/steps. Invalid runs are recorded `FAILED` and never published.
- **Processing**: decode with cfgrib/xarray, subset to 2–16°E × 3.5–15°N (57 × 47 regular grid at 0.25°), unit normalisation, documented derivations (wind speed/direction from u/v, ECMWF RH from T/dewpoint via Magnus, interval precipitation from cumulative or windowed accumulations), publish `forecast.nc`, `metadata.json`, `overview.json` and product rows.
- **Versioned API** (`/api/v1`): health, models, runs, model comparison, point/hourly/daily forecasts, national/state overview, map layers/frames/fields, locations/search, geography, data sources, alerts status. Consistent `{data, meta}` / `{error, meta}` envelopes.
- **Web application** (Next.js App Router): national overview, point forecast with charts, interactive MapLibre map with timeline/animation and model comparison, model explorer, data transparency page. Dark navy/slate theme with cyan accent, per-variable legends, reduced-motion support, text alternatives.
- **Honest data semantics**: UTC storage and WAT (UTC+1) display; missing values stay `null` (never zero-filled); step 0 precipitation is structurally `null` (no accumulation interval ends at initialisation); stale/delayed freshness flags; provenance on every weather response; forecasts are clearly labelled as model output, not observations.
- **Licensing and attribution**: ECMWF CC BY 4.0 attribution present in API/UI/config; GFS public domain; Natural Earth public domain (v5.1.2).

## Repository layout

```
apps/
  api/                  FastAPI service (nwi_api), versioned /api/v1
  web/                  Next.js 16 + TypeScript + MapLibre GL + ECharts frontend
workers/
  ingestion/            GFS/ECMWF discovery, download, GRIB validation (nwi_ingestion)
  processing/           Decode, normalise, derive, publish runs (nwi_processing)
  scheduling/           Orchestrator CLI tying ingestion → processing (nwi_scheduling)
packages/
  weather-utils/        Shared settings, science, time, storage, DB, provenance (nwi_core)
datasets/
  geography/            States/FCT GeoJSON, West Africa context, 72-place gazetteer + sources
  parameter-config/     Canonical parameters, units, legends, model attribution
docs/                   Assessment, ADRs, data sources, API reference, runbook
scripts/                prepare_geography.py (deterministic Natural Earth build)
tests/                  Offline pytest suite (science, validation, DB, daily WAT, API contracts)
data/                   Local raw GRIB, processed NetCDF/JSON and SQLite DB (gitignored)
```

## Quick start (Windows PowerShell)

Prerequisites: Python ≥ 3.11 (verified with 3.14.3), Node.js (verified with 24.14.0) and npm, git.

```powershell
# 1. Configuration (all defaults are safe for local development)
Copy-Item .env.example .env

# 2. Python environment and editable packages
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e packages/weather-utils -e workers/ingestion -e workers/processing -e workers/scheduling -e apps/api
#    Test-only dependencies: pytest, httpx

# 3. Validate geography (already committed; rebuilds deterministically from Natural Earth)
.\.venv\Scripts\python.exe scripts\prepare_geography.py

# 4. Run one live end-to-end cycle (GFS 1-hourly + ECMWF 3-hourly, 48 h horizon)
.\.venv\Scripts\python.exe -m nwi_scheduling run --models gfs,ecmwf --lead-hours 48
.\.venv\Scripts\python.exe -m nwi_scheduling status

# 5. API (port 8000)
.\.venv\Scripts\python.exe -m nwi_api

# 6. Web application (port 3000, new terminal)
cd apps\web
npm install
npm run dev
```

Open http://localhost:3000. The Next.js server rewrites `/api/*` to `NWI_API_INTERNAL_URL` (default `http://127.0.0.1:8000`), so the browser uses a single origin in development. Swagger UI is at http://127.0.0.1:8000/api/docs.

No API keys are required: all data providers and the geography source are free/open, and the map uses a self-contained MapLibre style (API-served GeoJSON boundaries, no external basemap or font requests).

## Verification commands

```powershell
# Python: 58 tests (science, ingestion validation, DB, daily WAT semantics, API contracts)
.\.venv\Scripts\python.exe -m pytest -q

# Frontend: unit tests (23), type check, production build
cd apps\web
npm test
npm run typecheck
npm run build
```

The test suite is fully offline: API and daily-aggregation tests run against a deterministic synthetic fixture (`tests/synthetic.py`), never the live `data/` directory.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/ASSESSMENT.md](docs/ASSESSMENT.md) | Full assessment: source documents, PRD summary, repository and stack assessment, comparison with the documented architecture, gaps, risks, infrastructure/cost, roadmap, and milestone verification record |
| [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) | Architecture decision records (grid delivery, storage abstraction, SQLite→PostgreSQL, caching, precipitation semantics, time zone, i18n, geography, security) |
| [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) | Providers, variables, derivations, units, licences, attribution text, geography and time conventions |
| [docs/API.md](docs/API.md) | Endpoint reference, envelopes, error codes, examples |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | Local operations, failure modes, recovery, retention and Azure deployment plan |
| [datasets/geography/GEOGRAPHY_SOURCES.md](datasets/geography/GEOGRAPHY_SOURCES.md) | Geography provenance, licences and known limitations |

## Required attribution

> This data/output is based on data and products of the European Centre for Medium-Range Weather Forecasts (ECMWF).

ECMWF Open Data is used under CC BY 4.0 and the ECMWF Terms of Use. NOAA/NCEP GFS is a U.S. Government work in the public domain, accessed via NOMADS. Geography is derived from Natural Earth v5.1.2 (public domain).

NWI is independent and is **not affiliated with, endorsed by, or acting on behalf of NiMet, ECMWF, NOAA or any government agency**. Forecasts shown are numerical model output, not weather station observations and not official government warnings. See [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) for the full disclaimers.

## Current limitations (milestone 1)

- **Horizon 48 h** (GFS hourly, ECMWF 3-hourly). The PRD target of daily forecasts up to 7 days where source data permits is not yet fetched.
- **LGA boundaries are not included**: `/api/v1/locations/lgas` returns HTTP 501 `lga_dataset_unavailable` rather than serving an unlicensed or approximate dataset.
- **Map delivery** uses compact grid JSON (57 × 47) rendered on the client, not pre-rendered raster/vector tiles. `/maps/tiles/{z}/{x}/{y}` from the architecture document is not implemented.
- **Translations**: English is complete. Hausa, Yoruba, Igbo and Nigerian Pidgin exist as minimal draft key sets with English fallback and an unreviewed notice; they require fluent-speaker and meteorological review.
- **No alerts feeds, satellite imagery, observations/verification, user accounts or saved preferences** yet.
- **Local-first infrastructure**: SQLite, local filesystem storage, in-process TTL cache and a one-shot orchestrator CLI. PostgreSQL/PostGIS, Azure Blob Storage, Redis/queue, scheduled jobs, monitoring and CI/CD are not provisioned.
- **Observations**: no ground-truth observations are integrated, so NWI makes no accuracy or verification claims.
