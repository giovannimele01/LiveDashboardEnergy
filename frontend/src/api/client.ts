export interface MetricInfo {
  id: string;
  label: string;
  unit: string;
  description: string;
}

export interface DatasetInfo {
  id: string;
  label: string;
  description: string;
  dimension_label: string;
  metrics: MetricInfo[];
}

export interface DatasetsResponse {
  max_days: number;
  datasets: DatasetInfo[];
}

export interface AggregateRow {
  member: string;
  label: string;
  value: number | null;
  samples: number;
}

export interface AggregateResponse {
  dataset: string;
  metric: string;
  metric_label: string;
  unit: string;
  days: number;
  window_start: string | null;
  window_end: string | null;
  rows: AggregateRow[];
  total: AggregateRow | null;
}

export interface RunInfo {
  status: string;
  started_at: string;
  finished_at: string | null;
  rows_extracted: number;
  rows_loaded: number;
  rows_rejected: number;
  error: string | null;
}

export interface DatasetStatus {
  dataset: string;
  last_data_ts: string | null;
  last_run: RunInfo | null;
}

export type RefreshStatus = "idle" | "running" | "success" | "partial" | "failed";
export type DataMode = "demo" | "real";

export interface RefreshState {
  running: boolean;
  status: RefreshStatus;
  kind: string | null;
  mode: DataMode | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  datasets: Record<string, string>;
}

export interface StatusResponse {
  mode: DataMode | null;
  demo_paused: boolean;
  /** Demo: the simulated clock (the hour after the last generated one). */
  sim_now: string | null;
  refresh: RefreshState;
  datasets: DatasetStatus[];
}

export interface ModeOption {
  id: DataMode;
  label: string;
  available: boolean;
  reason: string | null;
}

export interface DemoConfig {
  cadence_s: number;
  seed: number;
  paused: boolean;
  cadence_options_s: number[];
  history_days: number;
  step_hours: number;
  simulator_version: number;
  drift_families: DriftFamily[];
}

export interface DriftFamily {
  id: string;
  label: string;
}

export interface DriftEvent {
  family: string;
  subtype: string;
  onset: string;
  kind: "sudden" | "gradual";
  ramp_hours: number;
  duration_hours: number | null;
  params: Record<string, number>;
  source: "random" | "manual";
}

export interface BootstrapProgress {
  step: string;
  done: number;
  total: number;
}

export interface ModeResponse {
  mode: DataMode | null;
  options: ModeOption[];
  demo: DemoConfig;
}

export interface DemoSettingsUpdate {
  cadence_s?: number;
  paused?: boolean;
}

/** Events pushed by the backend on /api/ws. */
export type LiveEvent =
  | { type: "connected" }
  | { type: "refresh_started"; mode: DataMode; kind: string }
  | {
      type: "data_updated";
      mode: DataMode;
      kind: string;
      status: RefreshStatus;
      datasets: string[];
      last_data_ts: string | null;
    }
  | { type: "refresh_failed"; mode: DataMode; kind: string; error: string | null }
  | { type: "refresh_rejected"; error: string }
  | ({ type: "config_changed" } & ModeResponse)
  | ({ type: "bootstrap_progress" } & BootstrapProgress)
  | { type: "drift_triggered"; event: DriftEvent }
  | ({ type: "ml_progress" } & MlProgress)
  | { type: "forecast_issued"; kind: string; target_day: string; model: string | null }
  | { type: "model_trained"; version: string; trigger: string; promoted: boolean; decision: string }
  | { type: "model_promoted"; version: string; reason: string }
  | { type: "ml_alert"; day: string; name: string; family: string };

// ---- Day-ahead load forecast (demo data only) ----------------------------------------

export interface ForecastPoint {
  ts: string;
  actual_mw: number | null;
  forecast_mw: number | null;
  naive_mw: number | null;
  model: string;
  /** live | backfill | fallback */
  kind: string;
  degraded: boolean;
  quality_notes: string | null;
  issued_at: string;
}

export interface ForecastResponse {
  start: string;
  end: string;
  points: ForecastPoint[];
}

export interface ModelVersion {
  version: string;
  created_at: string;
  metrics: Record<string, number | null>;
  tags: Record<string, string>;
}

export interface MlRun {
  id: number;
  kind: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  model_version: string | null;
  details: Record<string, unknown> | null;
  error: string | null;
}

export interface ModelsResponse {
  world_id: string;
  registry: string;
  champion: string | null;
  versions: ModelVersion[];
  runs: MlRun[];
  running: boolean;
  retraining: boolean;
  registry_error: string | null;
}

export interface DailyScore {
  target_day: string;
  model: string;
  hours: number;
  mape: number | null;
  naive_mape: number | null;
  mae_mw: number | null;
  peak_error: number | null;
  skill: number | null;
  mape_7d: number | null;
  naive_mape_7d: number | null;
  skill_7d: number | null;
  days_7d: number;
  mape_28d: number | null;
  naive_mape_28d: number | null;
  skill_28d: number | null;
  days_28d: number;
}

export interface Check {
  day: string;
  name: string;
  /** performance | concept | data_drift | input_quality */
  family: string;
  value: number | null;
  threshold: number | null;
  alert: boolean;
  raised: boolean;
  details: Record<string, unknown> | null;
}

export interface Alert {
  day: string;
  name: string;
  family: string;
  value: number | null;
  threshold: number | null;
  details: Record<string, unknown> | null;
  created_at: string;
}

export interface TrueDrift {
  family: string;
  subtype: string;
  start: string;
  end: string;
  detected: boolean;
  detected_by: string | null;
  delay_days: number | null;
}

export interface Detection {
  first: string;
  last: string;
  families: {
    family: string;
    drifts: number;
    detected: number;
    median_delay_days: number | null;
  }[];
  drifts: TrueDrift[];
  /** explained_by: family of the true drift, null = false alarm */
  alarms: { day: string; name: string; explained_by: string | null }[];
  false_alarms: number;
  supply_drifts: number;
}

export interface MlProgress {
  /** training | backfill | retraining */
  step: string;
  done: number;
  total: number;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, init);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* body not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export const api = {
  datasets: () => request<DatasetsResponse>("/datasets"),
  aggregate: (dataset: string, metric: string, days: number) =>
    request<AggregateResponse>(
      `/data/${encodeURIComponent(dataset)}/aggregate?` +
        new URLSearchParams({ metric, days: String(days) }).toString(),
    ),
  status: () => request<StatusResponse>("/status"),
  refresh: () => request<{ started: boolean; refresh: RefreshState }>("/refresh", { method: "POST" }),
  mode: () => request<ModeResponse>("/mode"),
  setMode: (mode: DataMode) => request<ModeResponse>("/mode", jsonBody("PUT", { mode })),
  updateDemo: (update: DemoSettingsUpdate) =>
    request<ModeResponse>("/demo", jsonBody("PATCH", update)),
  resetDemo: (seed: number | null) =>
    request<ModeResponse>("/demo/reset", jsonBody("POST", { seed })),
  triggerDrift: (family: string) =>
    request<DriftEvent>("/demo/drift-events", jsonBody("POST", { family })),
  forecast: (days: number) => request<ForecastResponse>(`/forecast?days=${days}`),
  models: () => request<ModelsResponse>("/models"),
  scores: () => request<DailyScore[]>("/forecast/scores"),
  checks: () => request<Check[]>("/monitoring/checks"),
  alerts: () => request<Alert[]>("/monitoring/alerts"),
  detection: () => request<Detection>("/monitoring/detection"),
  promote: (version: string) =>
    request<ModelsResponse>(`/models/${encodeURIComponent(version)}/promote`, { method: "POST" }),
};

function jsonBody(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

/** WebSocket URL of the live updates, on the same host as the page (proxied to the API). */
export function liveUpdatesUrl(): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/api/ws`;
}
