import type { StatusResponse } from "../api/client";
import { formatDateTime } from "../format";

interface Props {
  status?: StatusResponse;
  datasetId: string;
  onRefresh: () => void;
  requestError?: string;
}

const STATUS_TEXT: Record<string, string> = {
  success: "Ultimo aggiornamento completato",
  partial: "Ultimo aggiornamento completato solo in parte",
  failed: "Ultimo aggiornamento non riuscito",
};

export function RefreshBar({ status, datasetId, onRefresh, requestError }: Props) {
  const demo = status?.mode === "demo";
  const running = status?.refresh.running ?? false;
  const ds = status?.datasets.find((d) => d.dataset === datasetId);
  const refresh = status?.refresh;
  const error = requestError ?? (refresh && !running ? refresh.error : null);
  // Demo: the simulated clock; real data: the last hour received.
  const shownTs = demo ? (status?.sim_now ?? ds?.last_data_ts) : ds?.last_data_ts;

  return (
    <section className="refresh-bar">
      <div className="refresh-info">
        <span>
          {demo ? "Ora simulata" : "Dati aggiornati al"}{" "}
          <strong>{formatDateTime(shownTs)}</strong>
          {demo && status?.demo_paused && <span className="badge badge-muted">In pausa</span>}
        </span>
        {running ? (
          <span className="muted">
            {demo ? "Generazione dei dati in corso…" : "Download dei dati in corso…"}
          </span>
        ) : refresh && refresh.status !== "idle" ? (
          <span className={`muted status-${refresh.status}`}>
            {STATUS_TEXT[refresh.status]} · {formatDateTime(refresh.finished_at)}
          </span>
        ) : ds?.last_run ? (
          <span className="muted">Ultimo caricamento: {formatDateTime(ds.last_run.finished_at)}</span>
        ) : null}
        {error && <span className="error">{error}</span>}
      </div>
      <button type="button" className="primary" onClick={onRefresh} disabled={running}>
        {running && <span className="spinner" aria-hidden="true" />}
        {running ? "Aggiornamento…" : demo ? "Avanza di 1 ora" : "Aggiorna dati"}
      </button>
    </section>
  );
}
