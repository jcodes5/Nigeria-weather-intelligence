# API reference (v1)

Base path: `/api/v1`. Interactive OpenAPI docs: `/api/docs` (Swagger UI). OpenAPI schema: `/api/openapi.json`. `GET /` returns service discovery links.

The API is read-only public JSON. It serves only precomputed, validated published runs; user requests never trigger provider downloads or model processing.

## Envelopes

Successful responses:

```json
{
  "data": { "...": "..." },
  "meta": {
    "generated_at": "2026-12-27T12:34:56.789012Z",
    "extraction": { "method": "bilinear", "...": "..." }
  }
}
```

Error responses:

```json
{
  "error": {
    "code": "unknown_model",
    "message": "Unknown model 'icon'.",
    "details": { "available_models": ["gfs", "ecmwf"] }
  },
  "meta": { "generated_at": "2026-12-27T12:34:56.789012Z" }
}
```

Timestamps are UTC ISO 8601 (`Z`). Fields ending in `_wat` are West Africa Time (UTC+1, no DST) ISO 8601 with `+01:00`. Missing forecast values are `null` and are never zero-filled. Forecast values are model output, not observations.

## HTTP headers and operational behaviour

- **`X-Request-ID`**: echoed from the request's `X-Request-ID` header when supplied, otherwise generated; returned on every response and included in the structured request log (`event: http.request`, with method, path, status code and duration).
- **Security headers:** `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, `Permissions-Policy: geolocation=(), microphone=(), camera=(), payment=()` and `Strict-Transport-Security: max-age=31536000` are set on API responses (and the web app adds the same set).
- **Rate limiting:** when enabled (`NWI_RATE_LIMIT_ENABLED=true`; Azure Bicep enables it for the API container at 300 requests / 60 s), `/api/v1/*` requests are limited per client in a fixed window. Health (`/api/v1/health`), docs (`/api/docs`, `/api/openapi.json`), root and `OPTIONS` preflight are exempt. Allowed responses include `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (seconds). Exceeded requests return HTTP **429** with the standard error envelope (`code: rate_limited`) plus `Retry-After`, and the same `X-RateLimit-*` headers. Behind `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR=true` the rightmost `X-Forwarded-For` entry is used; otherwise the socket peer address. The local/E2E default is disabled; the store is in-process (single replica) and must be replaced with a shared store before scaling API replicas.
- **GZip** compression is applied when the client sends `Accept-Encoding: gzip` and the body is at least 1 KB.
- **CORS** allows `GET` and `OPTIONS` only from the configured `NWI_API_CORS_ORIGINS` (default localhost origins; Bicep sets the web HTTPS origin); credentials are not allowed. Allowed origins receive `Access-Control-Allow-Origin`; disallowed origins do not.
- The API is read-only public JSON. Logs are structured JSON-lines by default (`NWI_LOG_JSON=true`) and do not include full query secrets or tokens.

## Common query parameters

| Parameter | Used by | Meaning |
| --- | --- | --- |
| `model` | weather, maps, models/runs | `gfs` (default) or `ecmwf`. Other values return 422 `unknown_model`. |
| `run_id` | weather, maps | Explicit run id (e.g. `gfs-20261227T12Z`). Defaults to the model's latest `PUBLISHED` run. A superseded run is readable when named explicitly. A failed/unpublished run returns 409 `run_not_published`; an expired run (artifacts removed by retention) returns 410 `run_expired`; an unknown id or a run of another model returns 404 `run_not_found`. |
| `location_id` | weather/point, hourly, daily | Location id from `/locations/search` or `/locations/states` (e.g. `lagos-ng-la`, `abuja-ng-fc`, `state-ng-la`). |
| `lat`, `lon` | weather/point, hourly, daily | Coordinate pair inside the grid, mutually exclusive with `location_id`. Both must be given. Outside the grid returns 422 `outside_grid`. |
| `method` | weather/point, hourly, daily | `bilinear` (default) or `nearest`; recorded in `meta.extraction`. |

Extraction rules: wind `u`/`v` components are interpolated first, then speed and direction derived. Bilinear extraction returns `null` when any surrounding corner cell is missing; such steps are listed in `missing_steps` on hourly responses. Coordinate lookups report `location.kind == "coordinates"`.

## Response `provenance` block

Every weather, map field, frames, overview and comparison response carries provenance. A typical run provenance object includes:

- `run_id`, `model_id`, `model_name`, `provider`
- `init_time`, `published_at`, `last_successful_update`, `status`, `is_latest_published`
- `processing_version`, `native_step_cadence_minutes` / `native_interval_hours` (base/finest cadence), `native_step_hours`, `native_cadence_segments`, `frame_step_hours`, `frame_lead_hours`, `frame_cadence_segments`, `frame_step_note`
- `grid` (`type: regular_latlon`, `nx`, `ny`, `lat_min/max`, `lon_min/max`, `dlat`, `dlon`, `bbox_centers`, `extent`, `resolution_deg`, `orientation`)
- `freshness` (`status`: `current` / `delayed` / `stale`, thresholds, age hours)
- `licence`, `attribution`, `terms_url`, `access_url`, parameter `sources` / `provenance_note`, `derived_fields`, and disclaimers where applicable

## Endpoints

### System

| Method & path | Description |
| --- | --- |
| `GET /health` | Service health and freshness. Returns `status` (`ok` when storage check passes, otherwise `degraded`; database failure returns 503 `database_unavailable`), `service`, `api_version`, `processing_version`, `checked_at`, `checks.database` (`ok`, `dialect`), `checks.storage` (`ok`, `driver`, plus backend details or a truncated error), `published_runs` per model (`run_id`, `init_time`, `published_at`, `data_age_hours`, `freshness`, `stale`), `stale`, `stale_models`, and `warnings`. Warning codes currently emitted: `stale_forecast:<model>`, `no_published_runs`, `storage_unavailable`. |
| `GET /models` | The two model definitions (base cadence, cycle hours, licence, attribution, endpoints and horizon/cadence notes), parameter catalogue (units, kind, level, map/compare flags, scale info), `map_layers`, `compare_parameters`, `map_frame_step_hours`, forecast and independence disclaimers. Default 168 h horizon: GFS has 137 native steps (hourly 0–120 h, then 3-hourly 123–168 h); ECMWF has 53 native steps (3-hourly 0–144 h, then 6-hourly 150–168 h, from 00/12 UTC cycles). |
| `GET /models/runs` | Run list with lifecycle status, including `EXPIRED` runs retained for audit after retention. Query: `model` (optional), `status` (optional e.g. `FAILED`, `SUPERSEDED`, `EXPIRED`), `limit` (1–100, default 20). Each item includes run summary, `native_step_hours`, `native_cadence_segments`, `frame_lead_hours`, `frame_cadence_segments`, freshness and `is_latest_published`; failed runs include `error_message`. |
| `GET /models/compare` | Compatibility report for the latest published runs of two models. Query: `models` comma-separated pair (default `gfs,ecmwf`). Returns `compatible`, both model run summaries/provenance (with cadence segments), `common_valid_times`, `common_frame_valid_times`, `lead_hours_by_common_frame` (valid time → `{gfs: h, ecmwf: h}`), parameters, grid, notes and disclaimers. Comparison is on common **native map frames** (not necessarily 3-hourly after ECMWF 144 h). Requires exactly 2 distinct models; requires identical grids and at least one common frame, else 422 `models_not_comparable` (`details.reason` e.g. `grid_mismatch`). |
| `GET /models/compare/field` | Both models' grids at one common native map-frame valid time. Query: `parameter` (`temperature_2m`, `relative_humidity_2m`, `wind_speed_10m`, `precipitation_3h`), `valid_time` (ISO 8601 UTC, must be a common frame), optional `models`. Each model entry has `lead_hours`, `run_id`, `values`, `available`, `missing_point_count`, `missing_reason`, and `companion` (wind direction for `wind_speed_10m`). `precipitation_3h` is unavailable (all null with an explicit `missing_reason`) at lead 0 and at ECMWF 6-hourly late steps (150, 156, 162, 168 h). Errors: 422 `unsupported_compare_parameter`, 422 `invalid_valid_time`, 422 `valid_time_not_comparable`, 422 `invalid_compare_models`, 422 `models_not_comparable`. |
| `GET /data/sources` | Data sources, licences, attribution, geography source and version, parameter config version, processing version, freshness policy, time conventions and disclaimers. Provider notes describe the 168 h mixed-cadence schedules (GFS hourly then 3-hourly; ECMWF 3-hourly then 6-hourly). |
| `GET /alerts` | Advisory feed placeholder. Milestone 1 returns `alerts: []`, `count: 0`, `official_feeds_integrated: false`, a status note and a disclaimer that no official NiMet feed is integrated. |

### Locations and geography

| Method & path | Description |
| --- | --- |
| `GET /locations/states` | All 36 states and the FCT with code, name, display name (`"<Name> State"` except `"Federal Capital Territory"`), capital, centroid, capital coordinates, area, aliases and a point note that the representative point is the state centroid. |
| `GET /locations/places` | Curated capitals, cities and towns (72 in milestone 1) with coordinates, state reference, type, `is_state_capital`, coordinate basis/source notes. |
| `GET /locations/search` | Query `q` (1–80 chars, required), `limit` (1–25, default 10). Ranks matching places and states; each result carries `match_type` (`capital` / `city` / `town` / `state`, etc.), display name, coordinates, and coordinate basis. Empty/invalid `q` returns 422 `invalid_request`. |
| `GET /locations/lgas` | **Not available in milestone 1.** Always returns HTTP 501 `lga_dataset_unavailable` with `details: {available: false, reason: "no_validated_licensed_lga_dataset", alternatives: [...]}`. No LGA boundaries are fabricated. |
| `GET /geo/states` | GeoJSON `FeatureCollection` of Nigeria's 37 state/FCT boundaries (simplified), with attribution and licence metadata. |
| `GET /geo/countries` | GeoJSON `FeatureCollection` of West Africa country boundaries for the basemap context. |
| `GET /geo/places` | Gazetteer places with coordinates and metadata. |

### Weather

| Method & path | Description |
| --- | --- |
| `GET /weather/overview` | Query `model`, optional `run_id`, optional `state` (ISO 3166-2:NG code, case-insensitive; unknown returns 404 `state_not_found`). Returns national series at native map frames (57 GFS / 53 ECMWF frames at 168 h; 3-hourly precipitation fields are null at ECMWF 6-hourly steps and lead 0) and per-state series + summary over grid points inside each state polygon; `state_count`, `methodology`, `units`, `frame_cadence_segments`, `frame_step_note`, `provenance`. Unknown model → 422 `unknown_model`. |
| `GET /weather/point` | Current snapshot at model initialisation (lead 0) for a location/coordinates. Contains `is_observation: false`, `value_note`, resolved `location`, `current` values (`lead_hours: 0`, `valid_time`, `valid_time_wat`, canonical variables, `interval_hours`), `units`, `display_conversions` (wind km/h factor 3.6), precipitation semantics (`point_interval_hours`, `cadence_segments`, `interval_hours_note`, `step_zero_note`), `series_summary` (`native_steps`, first/last valid time, base `cadence_hours`, `cadence_segments`), and `provenance`. Step 0 precipitation fields are `null`. |
| `GET /weather/hourly` | Native-step series for a point. At the default 168 h horizon: GFS returns 137 native steps (hourly 0–120 h, then 3-hourly 123–168 h; `cadence_hours: 1` is the base cadence, `hourly_complete: false`) and ECMWF returns 53 native steps (3-hourly 0–144 h, then 6-hourly 150–168 h; `cadence_hours: 3`, `hourly_complete: false`). Responses include `cadence_segments` (`{start_lead_hours, end_lead_hours, interval_hours}`), a `cadence_note` describing the exact schedule, and no implied hourly values between listed steps. Each entry has `lead_hours`, `valid_time`, `valid_time_wat`, its own `interval_hours`, canonical variables; `precipitation_3h` appears only on frames where an exact 3-hour total is derivable and is `null` otherwise (e.g. ECMWF 6-hourly steps). Includes `missing_steps` (leads where extraction returned null due to missing cells) and `provenance`. A 48 h run still returns 49 GFS steps (`hourly_complete: true`) and 17 ECMWF steps. |
| `GET /weather/daily` | Daily summaries grouped by **WAT calendar date** (8 calendar days for a 168 h run, with first/last partial flags). Fields per day: `date`, `partial`, `steps_included`, `steps_expected` (computed from the native cadence schedule, including mixed-cadence transition days), `lead_hours`, first/last valid times (UTC and WAT), temperature min/max/mean, relative humidity mean, wind speed mean/max, `precipitation_total_mm` (only when complete), `precipitation_complete`, `precipitation_covered_hours`, `precipitation_intervals_inside`, `precipitation_note`. Top-level `timezone`, `sampling_cadence_hours` (base cadence), `sampling_cadence_segments`, `sampling_note`, `precipitation_note`, `provenance`. Each accumulation interval uses the entry's own `interval_hours`; partial days and non-tilable accumulation intervals (ECMWF 3 h/6 h steps straddling WAT midnight; GFS 3-hourly late steps crossing midnight) return `null` totals with explicit coverage and notes. |

Canonical variable fields: `temperature_2m` (°C), `relative_humidity_2m` (%), `wind_speed_10m` (m/s), `wind_direction_10m` (degrees FROM, clockwise from north; null when calm), `precipitation_interval_mm` (mm over native interval), `precipitation_3h` (mm / 3 h, only at 3-hourly frames). `null` = missing/unavailable.

Location errors: missing both `location_id` and coordinates → 422 `location_required`; both provided → 422 `invalid_request`; only one of `lat`/`lon` → 422 `location_required`; non-finite coordinates → 422 `invalid_coordinates`; unknown location id → 404 `location_not_found`; invalid `method` → 422 `invalid_interpolation_method`; bad query types → 422 `invalid_request`.

### Maps

| Method & path | Description |
| --- | --- |
| `GET /maps/layers` | Layer metadata for the 4 map layers (`temperature_2m`, `precipitation_3h`, `wind_speed_10m`, `relative_humidity_2m`): units, kind, level, descriptions, provenance notes, display conversions, `scale` (linear stops or precipitation thresholds, plus zero and missing treatment), companion (wind direction), availability per model, `frame_step_hours`, attribution for models and geography, and `layers_note` explaining `null` treatment. |
| `GET /maps/frames` | Query `model`, optional `run_id`. Timeline frames follow native steps on the 3-hourly grid: 17 frames for a 48 h run; at 168 h, 57 GFS frames (every 3 h, 0–168 h) and 53 ECMWF frames (every 3 h 0–144 h, then 6 h at 150, 156, 162, 168 h). Each frame has `lead_hours`, `valid_time`, `valid_time_wat`, `available_layers`, `missing_layers`; response includes `frame_step_hours` (base 3), `frame_cadence_segments`, `native_interval_hours`, `native_cadence_segments`, `native_step_hours`, `frame_step_note`, `layer_availability`, and `provenance`. `precipitation_3h` is missing at lead 0 and at ECMWF 6-hourly late steps (150, 156, 162, 168 h). |
| `GET /maps/field` | Query `layer` (map layer id), `model`, optional `run_id`, and exactly one of `lead_hours` (a native map-frame lead) or `valid_time` (a frame valid time). Returns flat `values` (`ny × nx`, row-major north→south, west→east), `ny`, `nx`, `row_order`, `col_order`, `units`, `available`, `missing_point_count`, `total_point_count`, `missing_reason`, `lead_hours`, `frame_index`, `valid_time`, `valid_time_wat`, `layer`, `provenance`, and for wind speed a `companion` block (`parameter: wind_direction_10m`, `units: degrees`, `meaning: direction_from`, `values`, missing count, note that arrows use direction + 180°). `precipitation_3h` returns `available: false`, all values `null`, `missing_point_count == total_point_count` and an explicit `missing_reason` at lead 0 (no accumulation interval ends at initialisation) and at ECMWF 6-hourly late steps because the native interval is 6 h and is never split into a 3 h value. Errors: `unknown_layer` (422), `frame_required` (422 when neither lead nor valid_time given), `conflicting_parameters` (422 when both given), `invalid_valid_time` (422), `frame_not_available` (422 when the lead/time is not a native map frame of that run). |

There is **no** `/maps/tiles/{z}/{x}/{y}` endpoint in milestone 1 (see ADR-004). Responses are gzip-compressed when the client sends `Accept-Encoding: gzip` and the body is ≥ 1 KB.

## Error codes

All errors use the error envelope. `code` values currently emitted:

| HTTP | `code` | Meaning |
| --- | --- | --- |
| 404 | `not_found` | Unknown route |
| 405 | `method_not_allowed` | Unsupported HTTP method |
| 404 | `location_not_found` | Unknown `location_id` |
| 422 | `location_required` | No location id and no complete lat/lon pair |
| 422 | `invalid_coordinates` | Non-finite lat/lon |
| 422 | `invalid_interpolation_method` | Unsupported `method` (outside schema validation) |
| 422 | `unknown_model` | Model not in `gfs`/`ecmwf` |
| 404 | `run_not_found` | Unknown run id or run belongs to a different model |
| 409 | `run_not_published` | Named run exists but is not published (e.g. `FAILED`) |
| 410 | `run_expired` | Named run was expired by retention and its artifacts were removed |
| 404 | `no_published_run` | Model has no published run yet |
| 429 | `rate_limited` | Per-client rate limit exceeded; see `Retry-After`, `X-RateLimit-*` headers and `details` (`limit`, `window_seconds`, `retry_after_seconds`) |
| 404 | `state_not_found` | Unknown state code on overview |
| 422 | `invalid_request` | FastAPI query/path validation failure or bad argument combination (details include validation errors) |
| 422 | `invalid_compare_models` | `models` is not exactly two distinct valid model ids |
| 422 | `models_not_comparable` | Runs not comparable (grid mismatch, no common valid times, etc.; see `details.reason`) |
| 422 | `unsupported_compare_parameter` | Parameter not in the comparable set |
| 422 | `invalid_valid_time` | Unparseable `valid_time` |
| 422 | `valid_time_not_comparable` | `valid_time` is not a common 3-hourly frame of both runs |
| 422 | `unknown_layer` | Unknown map layer id |
| 422 | `frame_required` | Neither `lead_hours` nor `valid_time` supplied on `/maps/field` |
| 422 | `conflicting_parameters` | Both `lead_hours` and `valid_time` supplied |
| 422 | `frame_not_available` | Requested frame is not a 3-hourly frame of the run |
| 422 | `outside_grid` | Coordinates outside the Nigeria grid |
| 501 | `lga_dataset_unavailable` | LGA data not available in milestone 1 |
| 503 | `database_unavailable` / `product_unavailable` / `product_unreadable` | Storage/database artifact missing or unreadable for a published run |
| 500 | `internal_error` | Unexpected server error (details are not leaked) |

## Examples

```bash
# Health
curl http://127.0.0.1:8000/api/v1/health

# Latest GFS hourly forecast for Lagos (49 hourly steps)
curl "http://127.0.0.1:8000/api/v1/weather/hourly?model=gfs&location_id=lagos-ng-la"

# Daily forecast (WAT grouping, partial-day and precipitation coverage flags)
curl "http://127.0.0.1:8000/api/v1/weather/daily?model=ecmwf&location_id=abuja-ng-fc"

# Coordinate extraction with nearest-neighbour
curl "http://127.0.0.1:8000/api/v1/weather/point?model=gfs&lat=9.0&lon=8.0&method=nearest"

# Map frames and one temperature field frame
curl "http://127.0.0.1:8000/api/v1/maps/frames?model=gfs"
curl "http://127.0.0.1:8000/api/v1/maps/field?model=gfs&layer=temperature_2m&lead_hours=3"

# Model comparison at a common valid time
curl "http://127.0.0.1:8000/api/v1/models/compare"
curl "http://127.0.0.1:8000/api/v1/models/compare/field?parameter=temperature_2m&valid_time=2026-12-27T12:00:00Z"
```

Through the web application (port 3000) the same paths are available under `http://localhost:3000/api/v1/...` via the Next.js rewrite.
