import type { BootstrapProgress } from "../api/client";

interface Props {
  progress: BootstrapProgress;
  historyDays: number;
}

/** Progress of the demo history generation (first start, reset, new simulator version). */
export function BootstrapNotice({ progress, historyDays }: Props) {
  const percent = progress.total > 0 ? Math.round((100 * progress.done) / progress.total) : 0;
  return (
    <section className="card bootstrap" aria-live="polite">
      <h2>Preparazione dei dati demo</h2>
      <p className="muted">
        Generazione di {historyDays} giorni di storico orario: carico, generazione, meteo osservato
        e previsto.
      </p>
      <div
        className="progress"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div className="progress-bar" style={{ width: `${percent}%` }} />
      </div>
      <span className="hint">
        Blocco {progress.done} di {progress.total} · {percent}%
      </span>
    </section>
  );
}
