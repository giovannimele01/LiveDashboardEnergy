import { lazy, Suspense, useState } from "react";

import { AppHeader } from "./components/AppHeader";
import { useLiveUpdates } from "./hooks/useLiveUpdates";
import { useMode } from "./hooks/useMode";
import { usePage } from "./hooks/usePage";
import { Dashboard } from "./pages/Dashboard";
import { ModeSelect } from "./pages/ModeSelect";

// Loaded on demand: the charts library is only needed by the forecast page.
const Forecast = lazy(() => import("./pages/Forecast").then((m) => ({ default: m.Forecast })));

/** First run (no mode chosen yet) shows the source selection, then the dashboard. */
export function App() {
  const mode = useMode();
  const live = useLiveUpdates();
  const page = usePage();
  const [choosing, setChoosing] = useState(false);

  if (mode.isError) {
    return (
      <div className="page page-narrow">
        <h1>Energy Dashboard</h1>
        <p className="error">Backend non raggiungibile: {mode.error.message}</p>
        <button type="button" className="primary" onClick={() => void mode.refetch()}>
          Riprova
        </button>
      </div>
    );
  }
  if (!mode.data) {
    return (
      <div className="page page-narrow">
        <p className="muted">Caricamento…</p>
      </div>
    );
  }

  const config = mode.data;
  if (!config.mode || choosing) {
    return (
      <ModeSelect
        config={config}
        onCancel={config.mode ? () => setChoosing(false) : undefined}
        onDone={() => setChoosing(false)}
      />
    );
  }
  return (
    <div className="page" key={config.mode}>
      <AppHeader
        mode={config.mode}
        page={page}
        live={live.connected}
        onChangeMode={() => setChoosing(true)}
      />
      {page === "forecast" ? (
        <Suspense fallback={<p className="muted">Caricamento…</p>}>
          <Forecast mlProgress={live.mlProgress} />
        </Suspense>
      ) : (
        <Dashboard config={config} bootstrap={live.bootstrap} />
      )}
    </div>
  );
}
