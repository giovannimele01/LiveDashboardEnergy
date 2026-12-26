import type { Detection } from "../../api/client";
import { describeDriftSubtype, formatDay } from "../../format";
import { describeCheck, describeDriftFamily } from "../../forecastData";

/** Demo only: how the monitoring did against the true drifts of the simulator. */
export function DetectionPanel({ detection }: { detection: Detection }) {
  return (
    <section className="card truth-panel">
      <h2>
        Confronto con i drift veri{" "}
        <span className="muted">
          · dal {formatDay(detection.first)} al {formatDay(detection.last)}
        </span>
      </h2>
      <p className="hint">
        I drift veri del simulatore servono solo a valutare il monitoraggio a posteriori: non entrano
        mai negli allarmi, nel riaddestramento o nella promozione. Un drift è rilevato se un
        controllo atteso scatta entro 14 giorni.
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Famiglia</th>
              <th className="num">Drift veri</th>
              <th className="num">Rilevati</th>
              <th className="num">Ritardo mediano</th>
            </tr>
          </thead>
          <tbody>
            {detection.families.map((f) => (
              <tr key={f.family}>
                <th scope="row">{describeDriftFamily(f.family)}</th>
                <td className="num">{f.drifts}</td>
                <td className="num">{f.detected}</td>
                <td className="num">
                  {f.median_delay_days === null ? "—" : `${f.median_delay_days} giorni`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        <strong>{detection.false_alarms}</strong> falsi allarmi ·{" "}
        <strong>{detection.supply_drifts}</strong> drift dell&apos;offerta rinnovabile (non toccano
        il carico: nessun allarme atteso)
      </p>

      {detection.drifts.length > 0 && (
        <div className="table-wrap scroll-y">
          <table>
            <thead>
              <tr>
                <th>Periodo</th>
                <th>Drift</th>
                <th>Rilevato da</th>
              </tr>
            </thead>
            <tbody>
              {detection.drifts.map((d) => (
                <tr key={`${d.family}-${d.start}-${d.subtype}`}>
                  <td>
                    {formatDay(d.start)} – {formatDay(d.end)}
                  </td>
                  <th scope="row">
                    {describeDriftFamily(d.family)}{" "}
                    <span className="muted">· {describeDriftSubtype(d.subtype)}</span>
                  </th>
                  <td>
                    {d.family === "supply" ? (
                      <span className="muted">nessun allarme atteso</span>
                    ) : d.detected && d.detected_by ? (
                      <span className="status-success">
                        ✓ {describeCheck(d.detected_by)} dopo {d.delay_days} giorni
                      </span>
                    ) : (
                      <span className="muted">non rilevato</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
