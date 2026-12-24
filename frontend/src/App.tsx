import { useState } from "react";

import { useLiveUpdates } from "./hooks/useLiveUpdates";
import { useMode } from "./hooks/useMode";
import { Dashboard } from "./pages/Dashboard";
import { ModeSelect } from "./pages/ModeSelect";

/** First run (no mode chosen yet) shows the source selection, then the dashboard. */
export function App() {
  const mode = useMode();
  const live = useLiveUpdates();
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
    <Dashboard
      key={config.mode}
      config={config}
      live={live.connected}
      bootstrap={live.bootstrap}
      onChangeMode={() => setChoosing(true)}
    />
  );
}
