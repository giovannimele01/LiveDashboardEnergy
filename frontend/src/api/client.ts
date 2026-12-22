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

export interface RefreshState {
  running: boolean;
  status: RefreshStatus;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  datasets: Record<string, string>;
}

export interface StatusResponse {
  data_source: string;
  refresh: RefreshState;
  datasets: DatasetStatus[];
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
};
