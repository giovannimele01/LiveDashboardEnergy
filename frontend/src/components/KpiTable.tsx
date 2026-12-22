import { useMemo, useState } from "react";

import type { AggregateResponse, AggregateRow } from "../api/client";
import { formatDateTime, formatValue } from "../format";

type SortKey = "label" | "value";

interface Props {
  data: AggregateResponse;
  dimensionLabel: string;
  loading: boolean;
}

export function KpiTable({ data, dimensionLabel, loading }: Props) {
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "value", desc: true });

  const rows = useMemo(() => {
    const sorted = [...data.rows].sort((a, b) =>
      sort.key === "label"
        ? a.label.localeCompare(b.label, "it")
        : (a.value ?? -Infinity) - (b.value ?? -Infinity),
    );
    return sort.desc ? sorted.reverse() : sorted;
  }, [data.rows, sort]);

  const max = Math.max(0, ...data.rows.map((r) => r.value ?? 0));

  const toggle = (key: SortKey) =>
    setSort((s) => (s.key === key ? { key, desc: !s.desc } : { key, desc: key === "value" }));

  const arrow = (key: SortKey) => (sort.key === key ? (sort.desc ? " ↓" : " ↑") : "");

  if (data.rows.length === 0) {
    return (
      <div className="empty">
        <p>Nessun dato disponibile.</p>
        <p className="muted">Premi «Aggiorna dati» per scaricare gli ultimi giorni da Terna.</p>
      </div>
    );
  }

  return (
    <div className={`table-wrap${loading ? " is-loading" : ""}`}>
      <p className="window muted">
        {data.metric_label} · periodo {formatDateTime(data.window_start)} →{" "}
        {formatDateTime(data.window_end)}
      </p>
      <table>
        <thead>
          <tr>
            <th aria-sort={sort.key === "label" ? (sort.desc ? "descending" : "ascending") : "none"}>
              <button type="button" onClick={() => toggle("label")}>
                {dimensionLabel}
                {arrow("label")}
              </button>
            </th>
            <th
              className="num"
              aria-sort={sort.key === "value" ? (sort.desc ? "descending" : "ascending") : "none"}
            >
              <button type="button" onClick={() => toggle("value")}>
                {data.metric_label} ({data.unit}){arrow("value")}
              </button>
            </th>
            <th className="bar-col" aria-hidden="true" />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <Row key={r.member} row={r} unit={data.unit} max={max} />
          ))}
        </tbody>
        {data.total && (
          <tfoot>
            <tr>
              <th scope="row">{data.total.label}</th>
              <td className="num">{formatValue(data.total.value, data.unit)}</td>
              <td />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

function Row({ row, unit, max }: { row: AggregateRow; unit: string; max: number }) {
  const pct = max > 0 && row.value !== null ? Math.max(0, (row.value / max) * 100) : 0;
  return (
    <tr>
      <th scope="row">{row.label}</th>
      <td className="num">{formatValue(row.value, unit)}</td>
      <td className="bar-col">
        <div className="bar" style={{ width: `${pct}%` }} />
      </td>
    </tr>
  );
}
