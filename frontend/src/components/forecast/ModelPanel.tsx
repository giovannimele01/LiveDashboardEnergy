import { useState } from "react";

import type { ModelsResponse } from "../../api/client";
import { formatDateTime, formatDay, formatPercent } from "../../format";
import {
  describeReason,
  lastForecast,
  nextDay,
  promotionsPausedUntil,
  versionRows,
} from "../../forecastData";
import { usePromote } from "../../hooks/useForecast";

interface Props {
  models: ModelsResponse;
  /** Local day of the data clock, to tell whether a rollback pause is still on. */
  today: string | null;
}

const STATUS: Record<string, string> = {
  initial: "primo modello",
  promoted: "promosso",
  rejected: "scartato",
};

/** The model in use, what the ML jobs are doing, the history of versions with rollback. */
export function ModelPanel({ models, today }: Props) {
  const promote = usePromote();
  const [confirming, setConfirming] = useState<string | null>(null);
  const rows = versionRows(models);
  const champion = rows.find((r) => r.champion);
  const forecast = lastForecast(models.runs);
  const pausedUntil = promotionsPausedUntil(models.runs, today);
  const busy = models.running || promote.isPending;

  return (
    <section className="card">
      <div className="model-summary">
        <div>
          <span className="field-label">Modello in uso</span>
          <strong className="model-version">{champion ? `v${champion.version}` : "—"}</strong>
          {champion && (
            <span className="muted">
              {describeReason(champion.reason)} · {formatDateTime(champion.createdAt)}
            </span>
          )}
        </div>
        <div>
          <span className="field-label">Ultima previsione</span>
          {forecast ? (
            <span>
              per il {formatDay(targetDay(forecast.details?.decision_day))}
              <span className="muted"> · emessa il {formatDateTime(forecast.started_at)}</span>
            </span>
          ) : (
            <span className="muted">nessuna ancora</span>
          )}
        </div>
        <div className="model-flags">
          {models.retraining && <span className="badge">Riaddestramento in corso</span>}
          {models.running && !models.retraining && <span className="badge">Job ML in corso</span>}
          {pausedUntil && (
            <span className="badge badge-demo">
              Promozioni automatiche sospese fino al {formatDay(pausedUntil)}
            </span>
          )}
        </div>
      </div>
      {models.registry_error && (
        <p className="error">Registro dei modelli (MLflow) non raggiungibile: {models.registry_error}</p>
      )}
      {promote.error && <p className="error">{promote.error.message}</p>}

      <h3>Storia dei modelli</h3>
      <p className="hint">
        Ogni riaddestramento produce un challenger, valutato su 4 settimane contro le previsioni
        pubblicate: è promosso solo se le migliora. Dettagli e artefatti in MLflow (
        <code>{models.registry}</code>).
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Versione</th>
              <th>Creata</th>
              <th>Motivo</th>
              <th>Esito</th>
              <th className="num">MAPE</th>
              <th className="num">MAPE pubblicate</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.version}>
                <th scope="row">
                  v{r.version}
                  {r.champion && <span className="badge badge-champion">in uso</span>}
                </th>
                <td>{formatDateTime(r.createdAt)}</td>
                <td>{describeReason(r.reason)}</td>
                <td className={r.status === "rejected" ? "muted" : undefined}>
                  {STATUS[r.status] ?? "—"}
                </td>
                <td className="num">{formatPercent(r.mape)}</td>
                <td className="num">{formatPercent(r.publishedMape)}</td>
                <td className="num">
                  {!r.champion &&
                    (confirming === r.version ? (
                      <span className="reset-confirm">
                        <button
                          type="button"
                          className="danger"
                          disabled={busy}
                          onClick={() =>
                            promote.mutate(r.version, { onSuccess: () => setConfirming(null) })
                          }
                        >
                          Conferma
                        </button>
                        <button type="button" className="secondary" onClick={() => setConfirming(null)}>
                          Annulla
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy}
                        title={models.running ? "Attendi la fine del job ML" : undefined}
                        onClick={() => setConfirming(r.version)}
                      >
                        Rimetti in uso
                      </button>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {confirming && (
        <p className="notice">
          Rimettere in uso la v{confirming}? Le previsioni dei prossimi giorni useranno questa
          versione e le promozioni automatiche resteranno sospese per un periodo (7 giorni di dati
          con la configurazione predefinita).
        </p>
      )}
    </section>
  );
}

/** A forecast decided on day D is for D+1. */
function targetDay(decisionDay: unknown): string | null {
  return typeof decisionDay === "string" ? nextDay(decisionDay) : null;
}
