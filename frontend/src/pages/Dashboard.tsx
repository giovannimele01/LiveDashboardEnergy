import { useState } from "react";

import { Controls } from "../components/Controls";
import { KpiTable } from "../components/KpiTable";
import { RefreshBar } from "../components/RefreshBar";
import {
  useAggregate,
  useDatasets,
  useDebounced,
  useRefresh,
  useStatus,
} from "../hooks/useDashboard";

export function Dashboard() {
  const datasetsQuery = useDatasets();
  const status = useStatus();
  const refresh = useRefresh();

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
          <p className="muted">Dati pubblici Terna · carico e generazione elettrica in Italia</p>
        </div>
        {status.data?.data_source === "demo" && (
          <span className="badge" title="DATA_SOURCE=demo: dati sintetici, non reali">
            Dati demo
          </span>
        )}
      </header>

      {datasetsQuery.isError && <p className="error">Backend non raggiungibile.</p>}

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
