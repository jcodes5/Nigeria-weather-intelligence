# Phase 4 report — Seven-day forecast horizon with native mixed cadence

Date: 1 January 2027. Repository baseline: `52bfdd0` plus the uncommitted Phase 2/3/4 working-tree changes. Scope: the next unblocked P0 product milestone from `docs/ASSESSMENT.md` (PRD NWI-POINT-003) — extend forecast ingestion, processing, API and web UI from 48 h to a **7-day (168 h) horizon** where the providers permit it, without inventing hourly or 3-hourly data. No Azure resources were provisioned, no deployment was performed, and no commit/push was made.

> Related records: [PHASE2_REPORT.md](PHASE2_REPORT.md), [PHASE3_REPORT.md](PHASE3_REPORT.md), [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) ADR-022, [DATA_SOURCES.md](DATA_SOURCES.md), [API.md](API.md), [RUNBOOK.md](RUNBOOK.md).

## 1. Scope and deliverables

| Area | What changed |
| --- | --- |
| Horizon default | `NWI_INGEST_LEAD_HOURS` default 48 → **168 h (7 days)**; shorter horizons (e.g. 48 h) remain configurable via CLI/env. Bicep `ingestLeadHours` default updated to 168 h. |
| GFS native schedule | `gfs_planned_steps` now returns hourly 0–120 h + 3-hourly 123–168 h (137 native steps at 168 h; max 384 h). Discovery checks the transition files; horizons above 120 h must end on a 3-hourly step. |
| ECMWF native schedule | `ecmwf_planned_steps` returns 3-hourly 0–144 h + 6-hourly 150–168 h (53 native steps at 168 h; max 360 h). 06/18 UTC cycles naturally end at 144 h, so 168 h discovery selects 00/12 UTC cycles. Horizons above 144 h must end on a 6-hourly step. |
| Shared cadence model | New `nwi_core.cadence` helpers: `cadence_segments`, `step_intervals_hours`, `cadence_for_lead`, `expected_steps_for_window`; API/provenance include `native_cadence_segments`, `frame_cadence_segments`, per-entry `interval_hours` and transition-aware `steps_expected`. |
| Ingestion/validation/processing | Manifest validates the exact native step list. Processing uses the actual lead difference for each native precipitation interval (GFS 1 h then 3 h; ECMWF 3 h then 6 h), chooses the shortest GFS APCP window deterministically, and derives `precipitation_3h` only when native intervals exactly tile a 3 h window. ECMWF 6-hourly late frames (150/156/162/168 h) have no `precipitation_3h` (missing, never approximated). |
| Daily aggregation | Uses each entry's own `interval_hours`; `steps_expected`/`partial` come from the native schedule including mixed-cadence days; exact-only WAT-day precipitation totals, crossing-midnight exclusion and explicit coverage/notes remain unchanged. A 168 h run produces 8 WAT calendar days with first/last partial flags. |
| API | Hourly responses expose `cadence_segments`, `cadence_note` for mixed schedules and `hourly_complete: false` on mixed/coarse horizons; point/hourly entries expose per-step `interval_hours`; daily exposes `sampling_cadence_segments`; frames expose `frame_cadence_segments`/native cadence segments and list 57 GFS / 53 ECMWF frames at 168 h; field boundaries carry explicit 6 h missing reasons; comparison uses common native map frames. |
| Web UI | Horizon/cadence labels are derived from API segments instead of hardcoded 48 h/fixed cadence: forecast heading "Native-step forecast — next 7 days", cadence pills ("1-hour to 120 h, then 3-hour native steps"; "3-hour to 144 h, then 6-hour native steps"), per-row interval column, variable-interval precipitation chart label, dynamic map timeline/notes/ticks, model/provenance cadence labels, multi-day chart labels, updated overview/data/maps copy. |
| Fixture/tests/docs | E2E fixture API now serves a 168 h synthetic run (GFS 137 steps / 57 frames; ECMWF 53 steps / 53 frames with 6 h precipitation missing); Python tests retain the 48 h fixture for regression parity and add 7 dedicated 168 h/cadence tests. Updated parameter notes, `.env.example`, API/DATA_SOURCES/RUNBOOK/README/ADR-022. |

## 2. Scientific and product guardrails preserved

- **No invented steps:** GFS is not requested hourly past 120 h and ECMWF is not requested at 147/153 h etc. Native schedules are explicit and validated; missing intermediate times are never implied.
- **No split accumulations:** ECMWF 6-hourly late steps keep a 6-hour `precipitation_interval_mm`; `precipitation_3h` is `null` with `missing_reason` rather than halving a 6 h total. GFS 3-hourly late intervals are used directly as 3 h totals where they align.
- **Step 0 precipitation remains structurally `null`**; missing grid values remain `null` and propagate through derived/3 h calculations.
- **WAT daily semantics unchanged:** exact 24 h tiling only; crossing-midnight intervals excluded; ECMWF daily precipitation totals remain empty where intervals cannot tile a WAT day; later GFS 3-hourly intervals that cross WAT midnight likewise prevent totals rather than approximating.
- **Forecast provenance/freshness** unchanged; old 48 h published runs remain readable (cadence segments are computed from their stored step lists).

## 3. Verification actually performed (local, 1 January 2027)

All results are local; no Azure deployment evidence exists.

| Check | Command | Result |
| --- | --- | --- |
| Offline Python suite | `.\.venv\Scripts\python.exe -m pytest -q` | **86 passed, 2 skipped, 1 warning** in 61.76 s (exit 0 final run). Baseline 78 + 8 new `tests/test_horizon.py` tests; skipped tests are the env-gated PostgreSQL/Azurite integration tests. Warning is the third-party Starlette/httpx deprecation. |
| Frontend unit tests | `npm test` in `apps/web` | **27 passed** (one file) |
| Frontend type check | `npm run typecheck` | Clean (exit 0) |
| Production build | `NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run build` | Succeeded (Next.js 16.5.3; 7 static pages) |
| Browser E2E + axe + lab vitals (7-day fixture) | `NWI_E2E_WEB_PORT=3001 NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run test:e2e` | **26 passed (1.5 min)**, exit 0 final run. Fixture API served synthetic 168 h runs: forecast page 8 day cards, 137/53 native-step rows; maps 57 GFS frames; axe scans, mobile 390 px overflow checks, reduced-motion and compare map all passed. Earlier repeat runs surfaced an intermittent Next.js proxy `socket hang up` on idle keep-alive sockets; fixed by setting Uvicorn `timeout_keep_alive=65` in the API CLI and E2E fixture API; final rerun was clean. |
| API CLI/fixture keep-alive | `python -m py_compile` on edited API/fixture modules; final E2E run above | Both parse; final full E2E had no proxy resets. The API CLI uses `timeout_keep_alive=65` to outlast Next.js proxy socket reuse. |
| Live provider discovery | `python -m nwi_ingestion discover --model gfs --lead-hours 168` and `--model ecmwf --lead-hours 168` | GFS: `gfs-20270101T12Z` (init 2027-01-01T12:00Z, **137 native steps**). ECMWF: `ecmwf-20270101T12Z` (init 2027-01-01T12:00Z, **53 native steps**; 06Z cycle ended at 144 h and was correctly skipped). |
| Live download + validation (168 h, temp data dir) | `NWI_DATA_DIR=<temp> NWI_INGEST_LEAD_HOURS=168 python -m nwi_scheduling run --models gfs,ecmwf --lead-hours 168 --json` | Both live cycles ingested and validated: GFS `gfs-20270101T12Z` (137 steps, 138 raw files incl. manifest, ingest 1 m 46 s) and ECMWF `ecmwf-20270101T12Z` (53 steps + manifest, ingest 11 m 09 s). **A processing-only defect was caught:** `process_run` referenced `frame_segments`/`native_segments` outside `build_dataset`, causing `NameError` before publish (runs marked FAILED; nothing published; previous data unaffected). Fixed by defining the cadence segments in `process_run`; regression test added (`test_process_run_publishes_cadence_metadata`). |
| Live processing/publish (same downloaded raw data, fixed code) | `python -m nwi_processing --run-id gfs-20270101T12Z --json` and `--run-id ecmwf-20270101T12Z --json` | Both **PUBLISHED**: GFS 57×47 grid, 137 native steps, 57 frames, 42 s processing; ECMWF 57×47 grid, 53 native steps, 53 frames, 33 s processing. Missing counts: GFS `precipitation_3h`/`precipitation_interval_mm` 2,679 (step 0 only); ECMWF `precipitation_3h` 13,395 (5 frames × 2,679 = leads 0/150/156/162/168), `precipitation_interval_mm` 2,679 (step 0 only). |
| Live API smoke (TestClient on the temp live DB/storage) | verify script over `/api/v1` | Health `ok` (SQLite/local, both runs published; freshness `delayed` at verify time, not stale). Hourly: GFS 137 steps, segment 0–120 h/1 h + 120–168 h/3 h, lead 123/126/168 `interval_hours=3` and 3 h precip values present; ECMWF 53 steps, segment 0–144 h/3 h + 144–168 h/6 h, lead 150/156/168 `interval_hours=6` with `precipitation_interval_mm` finite (1.17/0.00/0.54 mm) and `precipitation_3h=null`. Frames: 57 GFS (missing p3 `[0]`) and 53 ECMWF (missing p3 `[0,150,156,162,168]`). ECMWF field lead 150: temperature available (17.2–33.2 °C), p3 unavailable with 2,679 nulls and reason "native model step interval is 6 h". Daily: 8 WAT days each; GFS full interior hourly days have exact totals (e.g. Jan 2 0.0 mm, Jan 3 0.13 mm, Jan 4 0.40 mm, Jan 5 0.37 mm) while transition/partial days are null with coverage; ECMWF all daily totals null with explicit coverage (e.g. 21/24 h on 3-hourly days, 18/24 h on 6-hourly transition, 9/24 and 12/24 partial ends). Compare: compatible, 53 common native frames from 2027-01-01T12:00Z to 2027-01-08T12:00Z; compare field at 2027-01-07T18:00Z (lead 150 both) has GFS p3 available and ECMWF p3 unavailable with 6 h reason. |
| Live idempotent rerun | Same `nwi_scheduling run` command after removing the temp lock left by the killed process | Exit 0, status `published`, both models `skipped` ("run already published for this horizon") in 50.6 s (includes discovery); no duplicate runs/jobs published. |
| Live footprint (measured) | Temp data dir file sizes | Raw 139,059,549 bytes (~132.6 MiB; GFS 138 files + ECMWF 53 steps+manifest; ECMWF dominates). Processed 41,800,681 bytes (~39.9 MiB): GFS `forecast.nc` 26,665,968 B, `overview.json` 760,645 B, `metadata.json` 18,181 B; ECMWF `forecast.nc` 13,635,020 B, `overview.json` 707,933 B, `metadata.json` 12,934 B. |
| Regression defect fix | `process_run` live run + new unit test | `frame_segments`/`native_segments` now defined in `process_run` from the stored step lists before metadata construction; `test_process_run_publishes_cadence_metadata` exercises the full process/publish path with monkeypatched GRIB decode and asserts published status and cadence metadata. Live processing later succeeded for both models. |

### Lab web vitals (7-day synthetic fixture, headless Chromium)

Laboratory guardrails only (LCP < 6000 ms, CLS < 0.25), not field performance or production capacity claims. Values are from the final E2E run's `apps/web/test-results/vitals.json`; transfer sizes are larger than the 48 h fixture because series/frames now cover 168 h.

| Route | LCP (ms) | CLS | TTFB (ms) | DCL (ms) | Load (ms) | Requests | Transfer (bytes) | JS transfer (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/` | 328 | 0.0525 | 8 | 55 | 312 | 36 | 1,093,045 | 844,345 |
| `/forecast` | 280 | 0 | 10 | 189 | 264 | 30 | 608,143 | 570,060 |
| `/maps` | 264 | 0.0001 | 8 | 186 | 253 | 34 | 714,653 | 466,891 |
| `/models` | 292 | 0 | 8 | 209 | 280 | 28 | 228,299 | 192,606 |
| `/data` | 328 | 0 | 8 | 45 | 327 | 29 | 225,943 | 192,606 |

## 4. New test coverage (`tests/test_horizon.py`)

1. GFS/ECMWF planned step schedules at 48 and 168 h, invalid-horizon rejection, map frame derivation (57 GFS / 53 ECMWF).
2. `cadence_segments`, per-lead intervals, cadence lookup/extrapolation and transition-aware expected daily sample counts (24/8/4).
3. Exact-or-missing 3 h accumulation helper for GFS hourly/3-hourly transitions and ECMWF 3 h/6 h transitions, including NaN propagation.
4. GFS APCP shortest-window selection from manifest (e.g. 120–126 h vs 0–126 h).
5. `build_dataset` on mixed ECMWF steps 138–156 h: 3 h intervals (0.3 mm) through 144 h, 6 h intervals (0.6 mm) at 150/156 h, exact 3 h map totals through 144 h and missing at 150/156 h.
6. 168 h API semantics: step counts, cadence segments/notes, per-step `interval_hours`, ECMWF 3 h precipitation null at 6 h steps, frames/availability/missing reason, 8 WAT daily cards with transition-aware partial flags, comparison on common native frames (51 common frames for the synthetic 12Z GFS / 06Z ECMWF init pair), compare-field ECMWF 6 h rainfall unavailable while GFS is available, run summary segments and `valid_to`.
7. `process_run` publish path with monkeypatched GRIB decode: asserts published status, 57×47-independent grid metadata, cadence metadata written to `metadata.json`, and run rows updated (regression for the live `frame_segments` NameError).

## 5. Not verified / risks / remaining

- **No Azure deployment** (Phase 3 IaC remains offline-validated only); GitHub Actions CI still has not run on GitHub; Compose was not re-run for the 168 h cycle (the live run used local SQLite/filesystem in a temporary data directory). The first combined live orchestrator run exposed a processing-only `NameError`; after the fix, live processing of the downloaded raw data succeeded and an idempotent orchestrator rerun skipped both models. Re-run the Compose worker once with 168 h to verify the containerised path after this fix.
- **Live provider runtime/cost:** the measured 168 h cycle downloaded ~132.6 MiB raw and produced ~39.9 MiB processed (vs ~42 MB raw/~13.6 MB processed for 48 h), with measured successful ingestion GFS 1 m 46 s + ECMWF 11 m 09 s and processing GFS 42 s + ECMWF 33 s (~14 min clean sequential total excluding discovery/retries). This is a substantial increase for 4 cycles/day: storage/retention/bandwidth budgets need review before Azure scheduling. The Bicep pipeline job timeout was increased to 3600 s and the deploy workflow wait to 3300 s for margin (not yet deployed/validated in Azure).
- **ECMWF 06/18 UTC cycles** cannot produce a 168 h run; the scheduler must be happy with 00/12 UTC cycles for the full horizon or use shorter horizons on 06/18. Freshness thresholds (8 h/16 h) and the 6-hourly scheduler tick remain unchanged; monitor whether ECMWF 168 h data arrives within freshness thresholds.
- **Precipitation completeness:** ECMWF 6-hourly late frames have no 3 h rainfall; daily totals remain null where intervals do not exactly tile a WAT day. This is intentional and disclosed in API/UI/docs, not a defect.
- **Remaining product gaps:** LGA dataset (501), translation review, observations/verification, official alerts, difference view, map tiles/performance work, low-end device testing, rate limiting/public launch security gates, and Azure deployment/rollback/restore drills.
- **E2E fixture is synthetic:** the 7-day browser run verifies UI/API contracts, not live-provider data quality. Real live 168 h data checks are recorded in section 3 and in the temporary output (not committed).

## 6. Next steps

1. Review the measured live 168 h footprint and decide whether default scheduled horizon stays 168 h or uses 168 h only on 00/12 UTC cycles / retains 48 h for 06/18.
2. Re-run the Compose stack (PostgreSQL/Azurite) with a 168 h cycle once convenient; update `docs/PHASE2_REPORT.md` scope only if needed (historical record remains).
3. When Azure deployment is approved, update the deployment runbook smoke expectations for 57/53 frames and verify ECMWF 6 h precipitation missing paths against live Azure data.
4. Proceed to remaining P0/P1 items from `docs/ASSESSMENT.md`: security/release gates, LGA dataset, localization review, observation verification and professional workspace depth.
