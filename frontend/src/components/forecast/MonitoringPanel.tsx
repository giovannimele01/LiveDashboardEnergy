import type { Alert, Check } from "../../api/client";
import { formatDay } from "../../format";
import {
  describeCheck,
  describeDriftFamily,
  formatCheckValue,
  latestChecks,
} from "../../forecastData";

interface Props {
  checks: Check[];
  alerts: Alert[];
  /** With the true drifts switched on: "day|name" -> drift family ("" = false alarm). */
  explanations: Map<string, string> | null;
}

/** The latest value of every monitoring check and the alarms raised. */
export function MonitoringPanel({ checks, alerts, explanations }: Props) {
  const latest = latestChecks(checks);
  return (
    <section className="card">
      <h2>
        Monitoraggio <span className="muted">· ultimo valore di ogni controllo</span>
      </h2>
      {latest.length === 0 ? (
        <p className="muted">Nessun controllo ancora eseguito.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Controllo</th>
                <th>Giorno</th>
                <th className="num">Valore</th>
                <th className="num">Soglia</th>
                <th>Stato</th>
              </tr>
            </thead>
            <tbody>
              {latest.map((c) => (
                <tr key={c.name}>
                  <th scope="row">{describeCheck(c.name)}</th>
                  <td>{formatDay(c.day)}</td>
                  <td className="num">{formatCheckValue(c.name, c.value)}</td>
                  <td className="num">{formatCheckValue(c.name, c.threshold)}</td>
                  <td>
                    {c.alert ? (
                      <span className="status-failed">⚠ oltre soglia</span>
                    ) : (
                      <span className="status-success">✓ nella norma</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3>Allarmi</h3>
      {alerts.length === 0 ? (
        <p className="muted">Nessun allarme.</p>
      ) : (
        <div className="table-wrap scroll-y">
          <table>
            <thead>
              <tr>
                <th>Giorno</th>
                <th>Controllo</th>
                <th className="num">Valore</th>
                <th className="num">Soglia</th>
                {explanations && <th>Drift vero</th>}
              </tr>
            </thead>
            <tbody>
              {alerts.map((a) => {
                const explained = explanations?.get(`${a.day}|${a.name}`);
                return (
                  <tr key={`${a.day}-${a.name}`}>
                    <td>{formatDay(a.day)}</td>
                    <th scope="row">⚠ {describeCheck(a.name)}</th>
                    <td className="num">{formatCheckValue(a.name, a.value)}</td>
                    <td className="num">{formatCheckValue(a.name, a.threshold)}</td>
                    {explanations && (
                      <td>
                        {explained === undefined
                          ? "—"
                          : explained === ""
                            ? <span className="status-partial">falso allarme</span>
                            : describeDriftFamily(explained)}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
