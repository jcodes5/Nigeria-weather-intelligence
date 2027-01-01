# Data sources, variables and conventions

This document records every external data source used by NWI, its licence and attribution, the canonical variables published by the API, how they are derived, and the scientific conventions the code enforces.

## 1. Providers and licences

| Source | Used for | Access | Licence | Required attribution / terms |
| --- | --- | --- | --- | --- |
| NOAA/NCEP Global Forecast System (GFS) 0.25° | Forecast fields, hourly steps 0-120 h then 3-hourly 123-168 h | NOMADS GRIB filter service (`nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl`), subset to the Nigeria window | Public domain (U.S. Government work) | Attribution: "NOAA/NCEP Global Forecast System (GFS), accessed via NOMADS (nomads.ncep.noaa.gov)". Product page: https://www.nco.ncep.noaa.gov/pmb/products/gfs/ |
| ECMWF IFS Open Data 0.25° (oper) | Forecast fields, 3-hourly steps 0-144 h then 6-hourly 150-168 h | `https://data.ecmwf.int/forecasts/YYYYMMDD/{cc}z/ifs/0p25/oper/` (00/12 UTC cycles extend beyond 144 h; 06/18 UTC cycles end at 144 h); selected surface messages fetched by HTTP Range requests using per-step `.index` files | Creative Commons Attribution 4.0 International (CC BY 4.0) plus ECMWF Terms of Use | **Required:** "This data/output is based on data and products of the European Centre for Medium-Range Weather Forecasts (ECMWF)". Terms: https://apps.ecmwf.int/datasets/licences/general/ ; dataset page: https://www.ecmwf.int/en/forecasts/datasets/open-data |
| Natural Earth v5.1.2 | Admin-1 states/FCT polygons (37), Admin-0 West Africa context polygons, populated places | Pinned release download by `scripts/prepare_geography.py` | Public domain | "Natural Earth v5.1.2" (https://www.naturalearthdata.com/) |
| NWI curated gazetteer | 37 state capitals with verified coordinates, state metadata, curated place corrections | Versioned in `datasets/geography/nigeria_places.json` | NWI project data + Natural Earth | See `datasets/geography/GEOGRAPHY_SOURCES.md` |
| NWI parameter configuration | Units, derivations, legends, rounding, model metadata | Versioned in `datasets/parameter-config/parameters.json` | NWI project configuration | Version `0.1.0` is exposed via `/api/v1/data/sources` |

Not yet integrated: EUMETSAT satellite products, NiMet advisories/warnings, ground observations, LGA/ward boundaries.

### Attribution text used in the product

The ECMWF attribution string is stored in `datasets/parameter-config/parameters.json` and returned by `/api/v1/models`, `/api/v1/maps/layers` and every `provenance` block for ECMWF data. It is also rendered in the web UI (footer, map attribution, provenance cards).

## 2. Forecast models and ingestion windows

| Property | GFS | ECMWF IFS (Open Data, oper) |
| --- | --- | --- |
| Model id | `gfs` | `ecmwf` |
| Cycles (UTC) | 00, 06, 12, 18 | 00, 06, 12, 18 |
| Native step cadence | 1-hour native steps 0-120 h, then 3-hourly 123-168 h | 3-hourly native steps 0-144 h, then 6-hourly 150-168 h |
| Default horizon (168 h / 7 days) | 137 native steps (0-120 hourly, 123-168 3-hourly) | 53 native steps (0-144 3-hourly, 150-168 6-hourly; 00/12 UTC cycles) |
| Map/animation frames | 57 frames, every 3 h from 0-168 h | 53 native frames: every 3 h 0-144 h, then 6 h at 150, 156, 162, 168 h (precipitation_3h unavailable at 6 h steps) |
| Retrieval | One filtered GRIB2 request per step from NOMADS, subset to the configured bbox | `.index` lookup + HTTP Range request per needed surface message from the step GRIB2 file, decoded and re-saved as per-step selected GRIB2 |
| Source variables | `2t`, `2r`, `10u`, `10v`, `tp` (APCP) | `2t`, `2d`, `10u`, `10v`, `tp` |
| Provider accumulations | APCP resets at provider window boundaries (e.g. 0-3 h, 0-6 h, 6-9 h). Interval totals are derived over the actual native step interval (1 h through 120 h, then 3 h) from consecutive running accumulations using GRIB `stepRange`/`startStep`/`endStep`; unavailable intervals stay null. | `tp` accumulates from forecast step 0. Interval totals are the difference between consecutive cumulative values over the native step interval (3 h through 144 h, then 6 h). |

Provider endpoints are configurable via environment variables (`NWI_GFS_BASE_URL`, `NWI_GFS_FILTER_URL`, `NWI_ECMWF_BASE_URL`) so a provider URL change does not require code changes.

## 3. Canonical variables

All canonical variables are defined in `datasets/parameter-config/parameters.json`; internal units are explicit in every API response.

| Canonical id | Display name | Canonical unit | Kind / level | Source and derivation |
| --- | --- | --- | --- | --- |
| `temperature_2m` | Temperature (2 m) | °C | Instantaneous, 2 m | GFS `2t` K → °C; ECMWF `2t` K → °C (subtract 273.15) |
| `relative_humidity_2m` | Relative humidity (2 m) | % | Instantaneous, 2 m | GFS direct `2r`; ECMWF **derived** from `2t` and `2d` (2 m dewpoint) using the Magnus formula — this is a documented NWI-derived variable, not a direct ECMWF output |
| `wind_speed_10m` | Wind speed (10 m) | m/s | Instantaneous, 10 m | Both models: `sqrt(u10² + v10²)` from 10 m wind components. UI optionally shows km/h (`× 3.6`); API returns canonical m/s |
| `wind_direction_10m` | Wind direction (10 m) | degrees | Instantaneous, 10 m | Both models: meteorological direction the wind blows **from**, clockwise from true north: `(270 − atan2(v, u) × 180/π) mod 360`. Calm winds (`u = v = 0`) return `null` (undefined direction). Map flow arrows use the direction **toward** the wind blows: `(direction + 180) mod 360` |
| `precipitation_interval_mm` | Precipitation (step interval) | mm | Accumulation over the model's native step interval | GFS: interval totals from APCP windows over the actual native step interval (1 h through 120 h, then 3 h). ECMWF: 3-hour interval totals through 144 h, then 6-hour interval totals. Every hourly/point entry reports its own `interval_hours`. Numerically kg m**-2 = mm. **Not** a rate and **not** a probability of precipitation |
| `precipitation_3h` | Precipitation (3-hour accumulation) | mm / 3 h | Accumulation over 3 hours | GFS: sum of the three consecutive 1-hour interval accumulations where native intervals tile the 3-hour window exactly, or the native 3-hour interval total at 3-hourly steps after 120 h (missing if any required interval is missing). ECMWF: native 3-hour interval accumulation through 144 h; unavailable at 6-hourly steps after 144 h because a 6-hour accumulation cannot be split into an exact 3-hour total. The common map and comparison layer |

Derived fields are disclosed in metadata (`derived_fields`), in each parameter's `provenance_note`, and in the API response `provenance`.

### Step 0 and missing accumulation values

No precipitation accumulation interval ends at forecast step 0 (initialisation time). Step 0 precipitation is therefore structurally **absent**, and is stored and returned as `null` — never as `0`. A zero value means the provider reported no accumulation over an interval; `null` means no value exists. This distinction is pinned by tests at the science, daily-aggregation and API layers.

Missing values anywhere in the pipeline stay missing (`NaN` internally, JSON `null` via the API). They are never silently replaced with zero. When a required input for a derived value is missing, the derived value is missing.

## 4. Grid, domain and interpolation

- The provider subset requests a buffer around Nigeria: **west 2.0°, south 3.5°, east 16.0°, north 15.0°** (configurable through `NWI_BBOX_*`).
- After validation the canonical grid is a regular latitude/longitude grid at 0.25°: **57 longitudes × 47 latitudes = 2,679 points**, longitudes 2.0…16.0°E, latitudes 3.5…15.0°N.
- Map field values are returned as a flat array in **row-major order, rows north-to-south, columns west-to-east** (row 0 = northernmost latitude), with `ny`, `nx`, `row_order` and `col_order` stated in every response. Geometrically the cell-centre extent is 1.875…16.125°E × 3.375…15.125°N.
- Both models currently produce identical 57 × 47 grids. **Model comparison refuses to compare grids that are not identical** (it returns HTTP 422 `models_not_comparable`, reason `grid_mismatch`); it never interpolates or misaligns one model onto the other's grid.
- Point extraction supports `nearest` and `bilinear` (default `bilinear`) and records the method in the response `meta.extraction`. Wind components `u`/`v` are interpolated **before** speed and direction are derived, keeping direction circularly valid. Bilinear extraction returns `null` if any surrounding corner cell is missing at that step; the step is listed in `missing_steps`.
- Grids are treated as distinct per run: the grid definition is stored in run metadata; code does not assume provider grids are interchangeable.

## 5. Time conventions

- **Storage and API:** all timestamps are UTC, ISO 8601 with `Z` (e.g. `2026-12-27T12:00:00Z`). Model initialisation time (`init_time`) is always recorded separately from forecast valid time (`valid_time`); lead time is stored as a duration in hours, not inferred from labels.
- **Display:** West Africa Time (WAT), **UTC+1 with no daylight saving**, is shown alongside UTC (e.g. `valid_time_wat: 2026-12-27T13:00:00+01:00`). Local day boundaries use WAT midnight = 23:00 UTC of the previous day.
- **Model comparison** aligns models on **valid time** (not lead time). Because cycles initialize at different hours (e.g. ECMWF 06Z vs GFS 12Z), the same valid time can correspond to different lead hours in each model; the API returns `lead_hours_by_common_frame` and per-model `lead_hours`.

### Daily aggregation (`/weather/daily`)

- **Instantaneous variables** (temperature, humidity, wind) are aggregated over samples grouped by the WAT calendar date of their valid time: min/max/mean for temperature; mean for humidity; mean/max for wind. Daily output is a summary of the available native-cadence samples, not an hourly interpolation. When native cadence changes over the horizon (GFS hourly then 3-hourly; ECMWF 3-hourly then 6-hourly), each day uses the native samples that exist; responses expose `sampling_cadence_segments` and explain the mixed schedule rather than implying hourly values.
- **Partial days** are flagged (`partial: true`, `steps_included`, `steps_expected`) at the start and end of a forecast horizon and on any interior WAT day where native samples are missing. `steps_expected` is computed from the model's native cadence schedule (including mixed-cadence transition days), not from a single fixed cadence.
- **Daily precipitation totals** are returned **only** when native accumulation intervals (using each entry's own `interval_hours`) exactly and completely tile the 24 hours of the WAT day, with no missing values. Each interval is attributed to the WAT day it covers (using the interval's start/end, not the date of its end timestamp), and an interval that crosses WAT midnight is **never split or approximated**; it is excluded from both days. Partial coverage is reported honestly in `precipitation_complete`, `precipitation_total_mm` (`null`), `precipitation_covered_hours`, `precipitation_intervals_inside` and `precipitation_note`.
- **Consequence for ECMWF:** ECMWF steps initialize at 00/06/12/18 UTC and its accumulation intervals can straddle WAT midnight (e.g. 22:00 to 01:00 WAT), so many WAT days are not completely tiled; ECMWF daily precipitation totals are therefore often `null` with explicit coverage and notes. After 144 h its 6-hourly intervals cannot tile a 3-hour map window; `precipitation_3h` frames at 150/156/162/168 h are missing and daily totals remain null unless intervals exactly tile the WAT day. GFS hourly steps tile full WAT days inside the hourly portion; the later 3-hourly intervals cross WAT midnight at some steps, so those daily totals are also withheld rather than approximated.
- Step 0 is skipped when computing accumulation coverage: no precipitation interval ends at initialisation, so it is neither coverage nor a "missing interval".

## 6. Freshness and staleness

Freshness is computed per published run from `init_time` to the current time (`now`), using configurable thresholds (`NWI_FRESH_AFTER_HOURS`, `NWI_DELAYED_AFTER_HOURS`):

| Status | Rule (hours since model initialisation) |
| --- | --- |
| `current` | ≤ 8 h |
| `delayed` | > 8 h and ≤ 16 h |
| `stale` | > 16 h |

Every weather, map and comparison response carries a `provenance` block with the run id, model, provider, init time, publication time, lifecycle status, `is_latest_published`, processing version, grid, native/frame cadence, freshness status and data age, licence, attribution and (where relevant) parameter sources. The UI shows this information and visibly labels delayed/stale data. If a new cycle fails validation, the previous published run stays available and its age is visible; superseded runs remain readable when requested by explicit `run_id`.

## 7. Geography

- **States/FCT:** Natural Earth v5.1.2 Admin-1, 37 features covering the 36 states and the FCT, simplified to 0.003° for web rendering, names normalised, centroids computed inside the state boundaries. State-level overview series are calculated from grid points inside each state polygon.
- **West Africa context:** Natural Earth v5.1.2 Admin-0 countries, simplified to 0.01°, used for the self-contained basemap.
- **Places:** 72 places — 37 curated state capitals plus selected cities/towns from Natural Earth populated places. Lagos State's capital is Ikeja. Curated corrections: Opobo assigned to Rivers State, Koko assigned to Delta State. Each search result states its coordinate basis (curated capital coordinates vs gazetteer estimates vs state centroid).
- **Not authoritative:** simplified boundaries are for web display and forecast aggregation only; they must not be used for surveying, legal or administrative boundary determinations. Natural Earth places are not an official Nigerian settlement register.
- **LGAs / wards:** intentionally absent until a validated, licensed dataset is selected. `/api/v1/locations/lgas` returns HTTP 501 with `code: lga_dataset_unavailable` and points to the available alternatives.

See `datasets/geography/GEOGRAPHY_SOURCES.md` for the full provenance notes.

## 8. Disclaimers exposed by the API and UI

- Forecasts are numerical model output and **not weather station observations**; values at a place are extracted from the model grid at that coordinate and may differ from local conditions.
- Model comparison shows differences between two models' output at a common valid time; it is **not** a verification or an estimate of model error, and NWI has **no observation-based verification**.
- NWI is independent and **not affiliated with NiMet, ECMWF, NOAA or any government agency**; nothing on the platform is an official government warning. Official advisories are not integrated in this milestone.
- No accuracy claims are made.

These strings are returned by `/api/v1/models`, `/api/v1/data/sources`, `/api/v1/alerts`, `/api/v1/models/compare`, and embedded in forecast responses.

## 9. Open data-source questions

- LGA/ward boundary and gazetteer source: licence and validation still to be selected.
- Ground observation sources for verification are not yet secured.
- Satellite products (e.g. EUMETSAT) and their redistribution/attribution terms are not yet integrated or confirmed.
- NiMet official advisory/warning feed access and terms are not yet secured.
- The default horizon is now 168 h (7 days) with provider-native mixed cadence. Longer horizons or additional variables/levels remain dependent on provider products, ingestion volume and cost measurement; see the roadmap in `docs/ASSESSMENT.md`.
