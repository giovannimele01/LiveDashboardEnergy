import { formatDay, formatHour, formatPercent, formatValue } from "../../format";
import type { LoadRow, ScoreRow } from "../../forecastData";

/** The chart data as tables, for screen readers and for reading exact values. */
export function DataTables({ load, scores }: { load: LoadRow[]; scores: ScoreRow[] }) {
  return (
    <details className="card data-tables">
      <summary>Dati dei grafici in tabella</summary>
      <div className="chart-pair">
        <div className="table-wrap scroll-y">
          <table>
            <caption>Carico orario (MW)</caption>
            <thead>
              <tr>
                <th>Ora</th>
                <th className="num">Effettivo</th>
                <th className="num">Previsione</th>
                <th className="num">Sett. prec.</th>
              </tr>
            </thead>
            <tbody>
              {[...load].reverse().map((r) => (
                <tr key={r.t}>
                  <td>
                    {formatHour(r.t)}
                    {r.fallback && <span className="muted"> · fallback</span>}
                  </td>
                  <td className="num">{formatValue(r.actual, "MW")}</td>
                  <td className="num">{formatValue(r.forecast, "MW")}</td>
                  <td className="num">{formatValue(r.naive, "MW")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-wrap scroll-y">
          <table>
            <caption>Giorni valutati</caption>
            <thead>
              <tr>
                <th>Giorno</th>
                <th className="num">MAPE</th>
                <th className="num">MAPE sett. prec.</th>
                <th className="num">Skill 28 gg</th>
              </tr>
            </thead>
            <tbody>
              {[...scores].reverse().map((r) => (
                <tr key={r.day}>
                  <td>{formatDay(r.day)}</td>
                  <td className="num">{formatPercent(r.mape)}</td>
                  <td className="num">{formatPercent(r.naiveMape)}</td>
                  <td className="num">{formatPercent(r.skill28, 1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </details>
  );
}
