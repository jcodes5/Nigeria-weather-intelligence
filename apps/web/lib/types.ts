// Shared API response types for the NWI web application.

export interface CadenceSegment {
  start_lead_hours: number;
  end_lead_hours: number;
  interval_hours: number;
}

export interface Freshness {
  status: "current" | "delayed" | "stale" | string;
  label: string;
  age_hours: number;
  fresh_after_hours: number;
  delayed_after_hours: number;
  evaluated_at: string;
  data_age_hours?: number | null;
  is_latest_published?: boolean | null;
}

export interface GridMeta {
  type: string;
  nx: number;
  ny: number;
  lat_min: number;
  lat_max: number;
  lon_min: number;
  lon_max: number;
  dlat: number;
  dlon: number;
  bbox_centers: number[];
  extent: [number, number, number, number];
  resolution_deg: number;
  orientation: string;
}

export interface RunInfo {
  run_id: string;
  model_id: string;
  model_name?: string | null;
  provider?: string | null;
  init_time: string;
  status: string;
  published_at: string | null;
  last_successful_update?: string | null;
  processing_version: string;
  lead_hours: number | null;
  native_step_hours?: number[] | null;
  native_cadence_segments?: CadenceSegment[] | null;
  frame_step_hours?: number;
  frame_lead_hours?: number[] | null;
  frame_cadence_segments?: CadenceSegment[] | null;
  frame_step_note?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  freshness: Freshness;
  is_latest_published?: boolean | null;
  attribution?: string;
  licence?: string;
  terms_url?: string;
  access_url?: string;
  source_variables?: string | null;
  native_interval_hours?: number | null;
  grid?: GridMeta | null;
  forecast_disclaimer?: string;
  independence_disclaimer?: string;
  error_message?: string | null;
}

export interface ParameterInfo {
  id: string;
  display_name: string;
  short_name: string;
  units: string;
  kind: string;
  level: string;
  description: string;
  provenance_note: string;
  display?: { unit: string; factor: number; decimals: number } | null;
  is_map_layer?: boolean;
  comparable?: boolean;
}

export interface ModelInfo {
  id: string;
  name: string;
  long_name: string;
  provider: string;
  resolution_deg: number;
  cycle_hours_utc: number[];
  native_step_cadence_minutes?: number;
  map_step_cadence_minutes?: number;
  licence: string;
  attribution: string;
  terms_url: string;
  access_url: string;
  source_variables?: string | null;
  notes?: string | null;
  available: boolean;
  latest_run: RunInfo | null;
}

export interface ModelsResponse {
  models: ModelInfo[];
  parameters: ParameterInfo[];
  map_layers: string[];
  compare_parameters: string[];
  map_frame_step_hours: number;
  config_version: string;
  forecast_disclaimer: string;
  independence_disclaimer: string;
}

export interface RunsResponse {
  runs: RunInfo[];
  count: number;
}

export interface LinearScale {
  type: "linear";
  units: string;
  domain: [number, number];
  stops: [number, string][];
}

export interface ThresholdBand {
  min: number;
  max: number | null;
  color: string;
  label: string;
}

export interface ThresholdScale {
  type: "thresholds";
  units: string;
  zero: { label: string; max: number; color?: string };
  bands: ThresholdBand[];
}

export type LayerScale = LinearScale | ThresholdScale;

export interface LayerMeta {
  id: string;
  display_name: string;
  short_name: string;
  units: string;
  kind: string;
  level: string;
  description: string;
  provenance_note: string;
  display: { unit: string; factor: number; decimals: number };
  rounding: number;
  scale: LayerScale | null;
  accumulation_hours?: number | null;
  missing_legend?: string;
  companion?: { id: string; display_name: string; units: string; description: string };
  companion_label?: string;
}

export interface LayersResponse {
  layers: LayerMeta[];
  layers_note: string;
  models: Record<string, { id: string; name: string; available: boolean; latest_run: RunInfo | null }>;
  frame_step_hours: number;
  attribution: Record<string, string>;
  forecast_disclaimer: string;
}

export interface FrameInfo {
  index: number;
  lead_hours: number;
  valid_time: string;
  valid_time_wat: string;
  available_layers: string[];
  missing_layers: string[];
}

export interface FramesResponse {
  frames: FrameInfo[];
  frame_count: number;
  frame_step_hours: number;
  frame_cadence_segments?: CadenceSegment[];
  frame_step_note?: string | null;
  native_interval_hours: number;
  native_cadence_segments?: CadenceSegment[];
  native_step_hours: number[];
  grid: GridMeta;
  layers: LayerMeta[];
  layer_availability: Record<
    string,
    { available_frame_lead_hours: number[]; missing_frame_lead_hours: number[]; units: string }
  >;
  provenance: RunInfo;
}

export interface FieldCompanion {
  parameter: string;
  units: string;
  meaning: string;
  display_note?: string;
  values: (number | null)[];
  missing_point_count?: number;
  note?: string;
}

export interface MapFieldResponse {
  layer: LayerMeta;
  layer_meta?: LayerMeta;
  model_id?: string;
  run_id?: string;
  lead_hours: number;
  frame_index: number;
  valid_time: string;
  valid_time_wat: string;
  grid: GridMeta;
  ny: number;
  nx: number;
  row_order: string;
  col_order: string;
  values: (number | null)[];
  available: boolean;
  missing_point_count: number;
  total_point_count: number;
  missing_reason: string | null;
  units: string;
  companion?: FieldCompanion;
  provenance: RunInfo;
}

export interface CompareModelField {
  run_id: string;
  model_id: string;
  name: string;
  init_time: string;
  lead_hours: number;
  valid_time: string;
  valid_time_wat: string;
  values: (number | null)[];
  available: boolean;
  missing_point_count: number;
  total_point_count: number;
  missing_reason: string | null;
  companion?: FieldCompanion;
  provenance: RunInfo;
}

export interface CompareFieldResponse {
  parameter: LayerMeta;
  valid_time: string;
  valid_time_wat: string;
  grid: GridMeta;
  ny: number;
  nx: number;
  row_order: string;
  col_order: string;
  models: Record<string, CompareModelField>;
  comparison_note: string;
  forecast_disclaimer: string;
}

export interface CompareModelInfo {
  model_id: string;
  name: string;
  run_id: string;
  init_time: string;
  native_interval_hours: number;
  native_cadence_segments?: CadenceSegment[];
  native_step_hours: number[];
  frame_step_hours: number;
  frame_cadence_segments?: CadenceSegment[];
  frame_lead_hours: number[];
  freshness: Freshness;
}

export interface CompareResponse {
  compatible: boolean;
  models: CompareModelInfo[];
  common_valid_times: string[];
  common_frame_valid_times: string[];
  common_valid_time_count: number;
  common_frame_valid_time_count: number;
  lead_hours_by_common_frame: Record<string, Record<string, number>>;
  compare_parameters: string[];
  parameters: Record<
    string,
    { display_name: string; units: string; description: string; provenance_note: string }
  >;
  grid: GridMeta;
  comparison_note: string;
  forecast_disclaimer: string;
  provenance: Record<string, RunInfo>;
}

export interface NationalPoint {
  lead_hours: number;
  valid_time: string;
  total_points: number;
  valid_points: number;
  temperature_mean: number | null;
  temperature_min: number | null;
  temperature_max: number | null;
  relative_humidity_mean: number | null;
  wind_speed_mean: number | null;
  precipitation_3h_max: number | null;
  precipitation_3h_mean?: number | null;
}

export interface StateSeriesPoint {
  lead_hours: number;
  valid_time: string;
  valid_points: number;
  temperature_mean: number | null;
  temperature_min: number | null;
  temperature_max: number | null;
  relative_humidity_mean: number | null;
  wind_speed_mean: number | null;
  precipitation_3h_max: number | null;
}

export interface StateOverview {
  code: string;
  name: string;
  land_grid_points: number;
  series: StateSeriesPoint[];
}

export interface OverviewResponse {
  national_series: NationalPoint[];
  states: Record<string, StateOverview>;
  state_count: number;
  methodology: Record<string, unknown> | null;
  units: Record<string, string> | null;
  layers: Record<
    string,
    { available_frame_lead_hours: number[]; missing_frame_lead_hours: number[]; units: string }
  > | null;
  grid: GridMeta | null;
  frame_lead_hours: number[] | null;
  frame_step_hours: number | null;
  frame_cadence_segments?: CadenceSegment[] | null;
  frame_step_note?: string | null;
  provenance: RunInfo;
}

export interface LocationResult {
  id: string | null;
  kind: string;
  name: string;
  display_name: string;
  state_code?: string | null;
  state_name?: string | null;
  code?: string;
  capital?: string;
  type?: string;
  is_state_capital?: boolean;
  lat: number;
  lon: number;
  population?: number | null;
  aliases?: string[];
  match_type?: string;
  centroid?: { lat: number; lon: number };
  capital_coordinates?: { lat: number; lon: number };
  area_sqkm?: number | null;
  point_note?: string;
  coordinates_basis?: string;
  capital_coordinates_note?: string;
}

export interface SearchResponse {
  query: string;
  normalized_query?: string;
  results: LocationResult[];
  count: number;
  note: string;
}

export interface StatesResponse {
  states: LocationResult[];
  count: number;
  note: string;
}

export interface PlacesResponse {
  places: LocationResult[];
  count: number;
  note: string;
}

export interface HourlyEntry {
  lead_hours: number;
  valid_time: string;
  valid_time_wat: string;
  interval_hours: number;
  temperature_2m: number | null;
  relative_humidity_2m: number | null;
  wind_speed_10m: number | null;
  wind_direction_10m: number | null;
  precipitation_interval_mm: number | null;
  precipitation_3h?: number | null;
}

export interface HourlyResponse {
  location: LocationResult;
  cadence_hours: number;
  cadence_minutes: number;
  cadence_segments?: CadenceSegment[];
  hourly_complete: boolean;
  step_count: number;
  series: HourlyEntry[];
  missing_steps: number[];
  missing_steps_note: string;
  cadence_note: string;
  timezone: string;
  units: Record<string, string>;
  precipitation: Record<string, unknown>;
  provenance: RunInfo;
  meta: Record<string, unknown>;
}

export interface DailyDay {
  date: string;
  timezone: string;
  partial: boolean;
  steps_included: number;
  steps_expected: number;
  sampling_cadence_hours: number;
  first_valid_time: string;
  last_valid_time: string;
  first_valid_time_wat: string;
  last_valid_time_wat: string;
  lead_hours: number[];
  temperature_min: number | null;
  temperature_max: number | null;
  temperature_mean: number | null;
  relative_humidity_mean: number | null;
  wind_speed_mean: number | null;
  wind_speed_max: number | null;
  precipitation_total_mm: number | null;
  precipitation_complete: boolean;
  precipitation_covered_hours: number;
  precipitation_intervals_inside: number;
  precipitation_note: string | null;
}

export interface DailyResponse {
  location: LocationResult;
  timezone: string;
  days: DailyDay[];
  day_count: number;
  sampling_cadence_hours: number;
  sampling_cadence_segments?: CadenceSegment[];
  sampling_note: string;
  precipitation_note: string;
  units: Record<string, string>;
  provenance: RunInfo;
  meta: Record<string, unknown>;
}

export interface PointCurrent {
  lead_hours: number;
  valid_time: string;
  valid_time_wat: string;
  temperature_2m: number | null;
  relative_humidity_2m: number | null;
  wind_speed_10m: number | null;
  wind_direction_10m: number | null;
  precipitation_interval_mm: number | null;
  precipitation_3h?: number | null;
  interval_hours?: number | null;
}

export interface PointResponse {
  location: LocationResult;
  current: PointCurrent;
  is_observation: boolean;
  value_note: string;
  units: Record<string, string>;
  precipitation: Record<string, unknown>;
  series_summary: {
    native_steps: number;
    first_valid_time: string;
    last_valid_time: string;
    cadence_hours: number;
    cadence_segments?: CadenceSegment[];
  };
  provenance: RunInfo;
  meta: Record<string, unknown>;
}

export interface GeoFeature {
  type: "Feature";
  properties: Record<string, unknown>;
  geometry: unknown;
}

export interface GeoCollection {
  type: "FeatureCollection";
  features: GeoFeature[];
  attribution?: string;
  licence?: string;
  source?: Record<string, unknown>;
}

export interface DataSourceInfo {
  id: string;
  provider: string;
  product: string;
  licence: string;
  attribution: string;
  access_url: string;
  notes?: string | null;
}

export interface DataSourcesResponse {
  sources: DataSourceInfo[];
  geography: {
    name: string;
    version: string;
    licence: string;
    attribution: string;
    url: string;
    notes: string;
  };
  parameter_config: { version: string; path: string };
  processing_version: string;
  freshness_policy: {
    current_max_age_hours_from_init: number;
    delayed_max_age_hours_from_init: number;
    note: string;
  };
  time_conventions: { storage: string; display_default: string; precipitation: string };
  disclaimers: { forecast: string; independence: string; alerts: string };
}

export interface AlertsResponse {
  alerts: Record<string, unknown>[];
  count: number;
  official_feeds_integrated: boolean;
  status_note: string;
  disclaimer: string;
}
