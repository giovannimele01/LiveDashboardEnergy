import {
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipProps,
} from "recharts";

import type { ChartTheme } from "../../chartTheme";
import { formatHour, formatTick, formatValue } from "../../format";
import {
  dayTicks,
  flaggedRanges,
  shortDriftFamily,
  type Onset,
  type LoadRow,
} from "../../forecastData";

interface Props {
  rows: LoadRow[];
  from: number;
  to: number;
  /** The data clock (demo): the hours after it have no actual load yet. */
  now: number | null;
  onsets: Onset[];
  theme: ChartTheme;
}

const mw = (v: number) => `${Math.round(v / 1000).toLocaleString("it-IT")} GW`;

/** Hourly actual load, published forecast and benchmark (same hour last week). */
export function LoadChart({ rows, from, to, now, onsets, theme }: Props) {
  const flagged = flaggedRanges(rows);
  return (
    <div className="chart" role="img" aria-label="Carico effettivo, previsione e settimana precedente">
      <ResponsiveContainer width="100%" height={320}>
        <ComposedChart data={rows} margin={{ top: 18, right: 12, bottom: 0, left: 4 }}>
          <CartesianGrid stroke={theme.grid} vertical={false} />
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={[from, to]}
            ticks={dayTicks(from, to)}
            tickFormatter={formatTick}
            minTickGap={24}
            stroke={theme.grid}
            tick={{ fill: theme.axis, fontSize: 12 }}
          />
          <YAxis
            tickFormatter={mw}
            width={56}
            domain={["auto", "auto"]}
            stroke={theme.grid}
            tick={{ fill: theme.axis, fontSize: 12 }}
          />
          {onsets.map((o) => (
            <ReferenceLine
              key={`${o.family}-${o.x}`}
              x={o.x}
              stroke={theme.drift[o.family] ?? theme.reference}
              strokeWidth={2}
              strokeDasharray="6 3"
              label={o.labeled ? { value: shortDriftFamily(o.family), position: "insideTopLeft", fill: theme.axis, fontSize: 11 } : undefined}
            />
          ))}
          {flagged.map((r) => (
            <ReferenceArea
              key={`flag-${r.x1}`}
              x1={r.x1}
              x2={r.x2}
              fill={theme.reference}
              fillOpacity={0.12}
              ifOverflow="hidden"
            />
          ))}
          {now !== null && now > from && now < to && (
            <ReferenceLine
              x={now}
              stroke={theme.reference}
              strokeDasharray="2 3"
              label={{ value: "adesso", position: "top", fill: theme.axis, fontSize: 11 }}
            />
          )}
          <Tooltip content={<LoadTooltip />} cursor={{ stroke: theme.reference }} />
          <Legend wrapperStyle={{ fontSize: 13 }} />
          <Line
            dataKey="actual"
            name="Effettivo"
            stroke={theme.actual}
            strokeWidth={2}
            dot={false}
            isAnimationActive={false}
            connectNulls={false}
          />
          <Line
            dataKey="forecast"
            name="Previsione"
            stroke={theme.forecast}
            strokeWidth={2}
            dot={false}
            isAnimationActive={false}
          />
          <Line
            dataKey="naive"
            name="Settimana precedente"
            stroke={theme.naive}
            strokeWidth={1.5}
            strokeDasharray="5 4"
            dot={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

function LoadTooltip({ active, payload }: TooltipProps<number, string>) {
  const row = payload?.[0]?.payload as LoadRow | undefined;
  if (!active || !row) return null;
  return (
    <div className="chart-tooltip">
      <strong>{formatHour(row.t)}</strong>
      <dl>
        <dt>Effettivo</dt>
        <dd>{formatValue(row.actual, "MW")} MW</dd>
        <dt>Previsione</dt>
        <dd>{formatValue(row.forecast, "MW")} MW</dd>
        <dt>Settimana precedente</dt>
        <dd>{formatValue(row.naive, "MW")} MW</dd>
      </dl>
      {row.fallback && <p className="hint">Pubblicata la settimana precedente (input mancanti)</p>}
      {!row.fallback && row.degraded && <p className="hint">Input di qualità ridotta</p>}
    </div>
  );
}
