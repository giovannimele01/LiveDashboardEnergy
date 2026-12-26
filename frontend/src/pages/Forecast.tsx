import { useMemo, useState } from "react";

import { ApiError, type MlProgress } from "../api/client";
import { useChartTheme } from "../chartTheme";
import { DataTables } from "../components/forecast/DataTables";
import { DetectionPanel } from "../components/forecast/DetectionPanel";
import { LoadChart } from "../components/forecast/LoadChart";
import { ModelPanel } from "../components/forecast/ModelPanel";
import { MonitoringPanel } from "../components/forecast/MonitoringPanel";
import { ScoresCharts } from "../components/forecast/ScoresCharts";
import {
  alarmExplanations,
  describeMlStep,
  driftOnsets,
  loadRows,
  romeDay,
  romeMidnight,
  scoreRows,
} from "../forecastData";
import { useStatus } from "../hooks/useDashboard";
import {
  useAlerts,
  useChecks,
  useDetection,
  useForecastSeries,
  useModels,
  useScores,
} from "../hooks/useForecast";

const SPANS = [7, 14, 28];
const DAY_MS = 86_400_000;

/** Day-ahead load forecast: model, forecasts, errors, monitoring (demo data only). */
export function Forecast({ mlProgress }: { mlProgress: MlProgress | null }) {
  const theme = useChartTheme();
  const models = useModels();
  const available = models.isSuccess;
  const [days, setDays] = useState(14);
  // The comparison with the true drifts of the simulator is off by default (spec 0002, §8.5).
  const [truth, setTruth] = useState(false);

  const status = useStatus();
  const series = useForecastSeries(days, available);
  const scores = useScores(available);
  const checks = useChecks(available);
  const alerts = useAlerts(available);
  const detection = useDetection(available && truth);

  const load = useMemo(() => loadRows(series.data?.points ?? []), [series.data]);
  const daily = useMemo(() => scoreRows(scores.data ?? []), [scores.data]);
  const simNow = status.data?.sim_now ? Date.parse(status.data.sim_now) : null;
  const today = simNow === null ? null : romeDay(simNow);

  if (models.isError) {
    const unavailable = models.error instanceof ApiError && models.error.status === 409;
    return (
      <section className="card empty">
        <p>
          <strong>{unavailable ? models.error.message : "Previsione non disponibile"}</strong>
        </p>
        <p className="muted">
          {unavailable
            ? "Scegli la sorgente demo per vedere il modello, le previsioni e il monitoraggio."
            : models.error.message}
        </p>
      </section>
    );
  }
  if (!models.data) return <p className="muted">Caricamento…</p>;

  const from = series.data ? Date.parse(series.data.start) : 0;
  const to = series.data ? Date.parse(series.data.end) : 0;
  const drifts = truth ? (detection.data?.drifts ?? []) : [];
  const scoreFrom = daily.length ? daily[0].t : 0;
  const scoreTo = daily.length ? daily[daily.length - 1].t + DAY_MS : 0;
  const alarmMarks = (alerts.data ?? [])
    .map((a) => ({ t: romeMidnight(a.day), name: a.name }))
    .filter((a) => a.t >= scoreFrom && a.t < scoreTo);
  const error = series.error ?? scores.error ?? checks.error ?? alerts.error ?? detection.error;

  return (
    <>
      {mlProgress && (
        <section className="card bootstrap" aria-live="polite">
          <p>
            <strong>{describeMlStep(mlProgress.step)}</strong>{" "}
            <span className="muted">
              {mlProgress.done} di {mlProgress.total}
            </span>
          </p>
          <div className="progress">
            <div
              className="progress-bar"
              style={{ width: `${(100 * mlProgress.done) / Math.max(1, mlProgress.total)}%` }}
            />
          </div>
        </section>
      )}

      <ModelPanel models={models.data} today={today} />

      <div className="controls">
        <div className="field">
          <span className="field-label">Periodo del grafico orario</span>
          <div className="segmented" role="group" aria-label="Periodo">
            {SPANS.map((n) => (
              <button
                key={n}
                type="button"
                className={n === days ? "active" : undefined}
                aria-pressed={n === days}
                onClick={() => setDays(n)}
              >
                {n} giorni
              </button>
            ))}
          </div>
        </div>
        <label className="toggle">
          <input type="checkbox" checked={truth} onChange={(e) => setTruth(e.target.checked)} />
          <span>
            Confronta con i drift veri
            <span className="hint"> · solo demo, per valutare il monitoraggio</span>
          </span>
        </label>
      </div>

      {error && <p className="error">{error.message}</p>}

      <section className="card">
        <h2>
          Carico orario <span className="muted">· effettivo, previsione del giorno prima, stessa ora della settimana precedente</span>
        </h2>
        {load.length === 0 ? (
          <p className="muted">
            {series.isLoading ? "Caricamento…" : "Nessuna previsione ancora: il primo addestramento è in corso."}
          </p>
        ) : (
          <LoadChart
            rows={load}
            from={from}
            to={to}
            now={simNow}
            onsets={driftOnsets(drifts, from, to)}
            theme={theme}
          />
        )}
        <p className="hint">
          Le fasce grigie segnano le ore pubblicate con la settimana precedente o con input di
          qualità ridotta. La previsione per domani è decisa alle 10:00 di oggi.
          {truth && " Le linee colorate segnano l'inizio dei drift veri che cambiano il carico."}
        </p>
      </section>

      <section className="card">
        <h2>
          Errore e skill <span className="muted">· giorni valutati, ultime 8 settimane</span>
        </h2>
        <ScoresCharts
          rows={daily}
          alarms={alarmMarks}
          onsets={driftOnsets(drifts, scoreFrom, scoreTo)}
          theme={theme}
        />
      </section>

      <MonitoringPanel
        checks={checks.data ?? []}
        alerts={alerts.data ?? []}
        explanations={truth ? alarmExplanations(detection.data) : null}
      />

      {truth && detection.data && <DetectionPanel detection={detection.data} />}

      <DataTables load={load} scores={daily} />
    </>
  );
}
