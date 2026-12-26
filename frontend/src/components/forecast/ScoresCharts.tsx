import type { ReactNode } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
    ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipProps,
} from "recharts";

import type { ChartTheme } from "../../chartTheme";
import { formatDay, formatPercent, formatTick } from "../../format";
import {
  dayTicks,
  describeCheck,
  percentTicks,
  shortDriftFamily,
  type Onset,
  type ScoreRow,
} from "../../forecastData";

interface Props {
  rows: ScoreRow[];
  /** Alarms raised by the monitoring: x = local midnight of the day. */
  alarms: { t: number; name: string }[];
  onsets: Onset[];
  theme: ChartTheme;
}

const DAY_MS = 86_400_000;

/** Daily error of the forecast and of the benchmark; rolling skill against its thresholds. */
export function ScoresCharts({ rows, alarms, onsets, theme }: Props) {
  if (rows.length === 0) {
    return <p className="muted">Nessun giorno ancora valutato: ogni giorno è valutato il giorno dopo.</p>;
  }
  const from = rows[0].t;
  const to = rows[rows.length - 1].t + DAY_MS;
  const axis = (
    <XAxis
      dataKey="t"
      type="number"
      scale="time"
      domain={[from, to]}
      ticks={dayTicks(from, to)}
      tickFormatter={formatTick}
      minTickGap={28}
      stroke={theme.grid}
      tick={{ fill: theme.axis, fontSize: 12 }}
    />
  );
  const skillTicks = percentTicks(rows.flatMap((r) => [r.skill7, r.skill28]), 0, 50);
  // Daily values are drawn at the middle of their day.
  const data = rows.map((r) => ({ ...r, t: r.t + DAY_MS / 2 }));
  const overlays = onsets.map((o) => (
    <ReferenceLine
      key={`${o.family}-${o.x}`}
      x={o.x}
      stroke={theme.drift[o.family] ?? theme.reference}
      strokeWidth={2}
      strokeDasharray="6 3"
      label={o.labeled ? { value: shortDriftFamily(o.family), position: "insideBottomLeft", fill: theme.axis, fontSize: 11 } : undefined}
    />
  ));

  return (
    <div className="chart-pair">
      <Panel title="Errore giornaliero (MAPE)">
        <ResponsiveContainer width="100%" height={240}>
          <LineChart data={data} margin={{ top: 10, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={theme.grid} vertical={false} />
            {axis}
            <YAxis
              tickFormatter={(v: number) => `${v}%`}
              width={44}
              stroke={theme.grid}
              tick={{ fill: theme.axis, fontSize: 12 }}
            />
            {overlays}
            <Tooltip content={<ScoreTooltip kind="mape" />} cursor={{ stroke: theme.reference }} />
            <Legend wrapperStyle={{ fontSize: 13 }} />
            <Line
              dataKey="mape"
              name="Previsione"
              stroke={theme.forecast}
              strokeWidth={2}
              dot={false}
              isAnimationActive={false}
            />
            <Line
              dataKey="naiveMape"
              name="Settimana precedente"
              stroke={theme.naive}
              strokeWidth={1.5}
              strokeDasharray="5 4"
              dot={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </Panel>

      <Panel title="Skill mobile rispetto alla settimana precedente">
        <ResponsiveContainer width="100%" height={240}>
          <LineChart data={data} margin={{ top: 10, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={theme.grid} vertical={false} />
            {axis}
            <YAxis
              tickFormatter={(v: number) => `${v}%`}
              width={44}
              domain={[skillTicks[0], skillTicks[skillTicks.length - 1]]}
              ticks={skillTicks}
              stroke={theme.grid}
              tick={{ fill: theme.axis, fontSize: 12 }}
            />
            {overlays}
            <ReferenceLine y={0} stroke={theme.reference} />
            <ReferenceLine y={30} stroke={theme.reference} strokeDasharray="4 4" />
            <ReferenceLine y={40} stroke={theme.reference} strokeDasharray="1 3" />
            {alarms.map((a) => (
              <ReferenceLine
                key={`${a.t}-${a.name}`}
                x={a.t + DAY_MS / 2}
                stroke={theme.alarm}
                strokeDasharray="3 3"
                ifOverflow="hidden"
                label={{ value: "⚠", position: "top", fill: theme.alarm, fontSize: 12 }}
              />
            ))}
            <Tooltip content={<ScoreTooltip kind="skill" />} cursor={{ stroke: theme.reference }} />
            <Legend wrapperStyle={{ fontSize: 13 }} />
            <Line
              dataKey="skill28"
              name="Skill 28 giorni"
              stroke={theme.forecast}
              strokeWidth={2}
              dot={false}
              isAnimationActive={false}
            />
            <Line
              dataKey="skill7"
              name="Skill 7 giorni"
              stroke={theme.forecast}
              strokeOpacity={0.55}
              strokeWidth={1.5}
              strokeDasharray="5 4"
              dot={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
        <p className="hint">
          Tratteggio a 30%: soglia accettabile (sotto, allarme) · puntini a 40%: obiettivo.
        </p>
        {alarms.length > 0 && (
          <p className="hint">
            ⚠ allarmi del monitoraggio: {[...new Set(alarms.map((a) => describeCheck(a.name)))].join(", ")}
          </p>
        )}
      </Panel>
    </div>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <figure className="chart">
      <figcaption>{title}</figcaption>
      {children}
    </figure>
  );
}

function ScoreTooltip({ active, payload, kind }: TooltipProps<number, string> & { kind: "mape" | "skill" }) {
  const row = payload?.[0]?.payload as ScoreRow | undefined;
  if (!active || !row) return null;
  return (
    <div className="chart-tooltip">
      <strong>{formatDay(row.day)}</strong>
      {kind === "mape" ? (
        <dl>
          <dt>Previsione</dt>
          <dd>{formatPercent(row.mape)}</dd>
          <dt>Settimana precedente</dt>
          <dd>{formatPercent(row.naiveMape)}</dd>
        </dl>
      ) : (
        <dl>
          <dt>Skill 28 giorni</dt>
          <dd>{formatPercent(row.skill28, 1)}</dd>
          <dt>Skill 7 giorni</dt>
          <dd>{formatPercent(row.skill7, 1)}</dd>
        </dl>
      )}
    </div>
  );
}
