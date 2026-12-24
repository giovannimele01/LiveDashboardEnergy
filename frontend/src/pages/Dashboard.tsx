import { useState } from "react";

import type { BootstrapProgress, ModeResponse } from "../api/client";
import { BootstrapNotice } from "../components/BootstrapNotice";
import { Controls } from "../components/Controls";
import { DemoPanel } from "../components/DemoPanel";
import { KpiTable } from "../components/KpiTable";
import { RefreshBar } from "../components/RefreshBar";
import {
  useAggregate,
  useDatasets,
  useDebounced,
  useRefresh,
  useStatus,
} from "../hooks/useDashboard";

interface Props {
  config: ModeResponse;
  live: boolean;
  bootstrap: BootstrapProgress | null;
  onChangeMode: () => void;
}

export function Dashboard({ config, live, bootstrap, onChangeMode }: Props) {
  const datasetsQuery = useDatasets();
  const status = useStatus();
  const refresh = useRefresh();
  const demo = config.mode === "demo";

  const [datasetId, setDatasetId] = useState<string>();
  const [metricId, setMetricId] = useState<string>();
  const [days, setDays] = useState(30);
  const debouncedDays = useDebounced(days);

  const datasets = datasetsQuery.data?.datasets ?? [];
  const dataset = datasets.find((d) => d.id === datasetId) ?? datasets[0];
  const metric = dataset?.metrics.find((m) => m.id === metricId) ?? dataset?.metrics[0];

  const aggregate = useAggregate(dataset?.id, metric?.id, debouncedDays);

  return (
    <div className="page">
      <header className="header">
        <div>
          <h1>Energy Dashboard</h1>
          <p className="muted">
            {demo
              ? "Dati simulati · carico, generazione elettrica e meteo"
              : "Dati pubblici Terna · carico e generazione elettrica in Italia"}
          </p>
        </div>
        <div className="header-actions">
          <span
            className={`live${live ? " on" : ""}`}
            title={live ? "Aggiornamenti in tempo reale attivi" : "Riconnessione in corso…"}
          >
            <span className="live-dot" aria-hidden="true" />
            {live ? "Live" : "Offline"}
          </span>
          <span className={`badge${demo ? " badge-demo" : ""}`}>
            {demo ? "DEMO" : "Dati reali"}
          </span>
          <button type="button" className="secondary" onClick={onChangeMode}>
            Cambia sorgente
          </button>
        </div>
      </header>

      {datasetsQuery.isError && <p className="error">Backend non raggiungibile.</p>}

      {demo && bootstrap && bootstrap.done < bootstrap.total && (
        <BootstrapNotice progress={bootstrap} historyDays={config.demo.history_days} />
      )}

      {demo && <DemoPanel demo={config.demo} jobRunning={status.data?.refresh.running ?? false} />}

      {dataset && metric && (
        <>
          <Controls
            datasets={datasets}
            datasetId={dataset.id}
            metricId={metric.id}
            days={days}
            maxDays={datasetsQuery.data?.max_days ?? 90}
            onDatasetChange={(id) => {
              setDatasetId(id);
              setMetricId(undefined);
            }}
            onMetricChange={setMetricId}
            onDaysChange={setDays}
          />

          <RefreshBar
            status={status.data}
            datasetId={dataset.id}
            onRefresh={() => refresh.mutate()}
            requestError={refresh.error?.message}
          />

          <section className="card">
            <h2>
              {dataset.label} <span className="muted">· {dataset.description}</span>
            </h2>
            {aggregate.isError && <p className="error">{aggregate.error.message}</p>}
            {aggregate.data ? (
              <KpiTable
                data={aggregate.data}
                dimensionLabel={dataset.dimension_label}
                loading={aggregate.isFetching}
                emptyHint={
                  demo
                    ? "Lo storico demo è in generazione: i dati compaiono tra pochi secondi."
                    : "Premi «Aggiorna dati» per scaricare gli ultimi giorni da Terna."
                }
              />
            ) : (
              aggregate.isLoading && <p className="muted">Caricamento…</p>
            )}
          </section>
        </>
      )}
    </div>
  );
}
