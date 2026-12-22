import type { DatasetInfo } from "../api/client";

interface Props {
  datasets: DatasetInfo[];
  datasetId: string;
  metricId: string;
  days: number;
  maxDays: number;
  onDatasetChange: (id: string) => void;
  onMetricChange: (id: string) => void;
  onDaysChange: (days: number) => void;
}

export function Controls(props: Props) {
  const dataset = props.datasets.find((d) => d.id === props.datasetId);
  const clamp = (n: number) => Math.min(props.maxDays, Math.max(1, Math.round(n) || 1));

  return (
    <section className="controls" aria-label="Filtri">
      <div className="field">
        <label htmlFor="dataset">Dataset</label>
        <div className="segmented" role="radiogroup" id="dataset">
          {props.datasets.map((d) => (
            <button
              key={d.id}
              type="button"
              role="radio"
              aria-checked={d.id === props.datasetId}
              className={d.id === props.datasetId ? "active" : ""}
              onClick={() => props.onDatasetChange(d.id)}
            >
              {d.label}
            </button>
          ))}
        </div>
      </div>

      <div className="field">
        <label htmlFor="metric">KPI</label>
        <select
          id="metric"
          value={props.metricId}
          onChange={(e) => props.onMetricChange(e.target.value)}
        >
          {dataset?.metrics.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label} ({m.unit})
            </option>
          ))}
        </select>
      </div>

      <div className="field field-days">
        <label htmlFor="days">Ultimi N giorni</label>
        <div className="days-input">
          <input
            type="range"
            min={1}
            max={props.maxDays}
            value={props.days}
            onChange={(e) => props.onDaysChange(clamp(Number(e.target.value)))}
            aria-label="Ultimi N giorni (cursore)"
          />
          <input
            id="days"
            type="number"
            min={1}
            max={props.maxDays}
            value={props.days}
            onChange={(e) => props.onDaysChange(clamp(Number(e.target.value)))}
          />
        </div>
      </div>
    </section>
  );
}
