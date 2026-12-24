import { useState } from "react";

import type { DemoConfig, DriftEvent } from "../api/client";
import { describeCadence, describeDriftSubtype, formatDateTime } from "../format";
import { useResetDemo, useTriggerDrift, useUpdateDemo } from "../hooks/useMode";
import { CadencePicker } from "./CadencePicker";

interface Props {
  demo: DemoConfig;
  jobRunning: boolean;
}

/** Playback controls of the demo simulation: cadence, pause, reset with seed. */
export function DemoPanel({ demo, jobRunning }: Props) {
  const updateDemo = useUpdateDemo();
  const resetDemo = useResetDemo();
  const triggerDrift = useTriggerDrift();
  const [family, setFamily] = useState(demo.drift_families[0]?.id ?? "covariate");
  const [seedText, setSeedText] = useState("");
  const [confirming, setConfirming] = useState(false);

  const seed = seedText.trim() === "" ? null : Number(seedText);
  const seedValid = seed === null || (Number.isInteger(seed) && seed >= 0 && seed <= 2 ** 31 - 1);
  const error =
    updateDemo.error?.message ?? resetDemo.error?.message ?? triggerDrift.error?.message;
  const triggered = triggerDrift.data;

  const reset = () => {
    resetDemo.mutate(seed, {
      onSuccess: () => {
        setConfirming(false);
        setSeedText("");
      },
    });
  };

  return (
    <section className="card demo-panel" aria-label="Simulazione demo">
      <div className="demo-row">
        <div className="field">
          <label htmlFor="cadence">Cadenza</label>
          <CadencePicker
            id="cadence"
            options={demo.cadence_options_s}
            value={demo.cadence_s}
            disabled={updateDemo.isPending}
            onChange={(s) => updateDemo.mutate({ cadence_s: s })}
          />
          <span className="hint">{describeCadence(demo.cadence_s)}</span>
        </div>

        <button
          type="button"
          className="secondary"
          disabled={updateDemo.isPending}
          onClick={() => updateDemo.mutate({ paused: !demo.paused })}
        >
          {demo.paused ? "▶ Riprendi" : "❚❚ Pausa"}
        </button>

        <div className="field">
          <label htmlFor="drift-family">Innesca drift</label>
          <div className="reset-confirm">
            <select
              id="drift-family"
              value={family}
              onChange={(e) => setFamily(e.target.value)}
            >
              {demo.drift_families.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="secondary"
              disabled={triggerDrift.isPending || jobRunning}
              onClick={() => triggerDrift.mutate(family)}
            >
              Innesca
            </button>
          </div>
          <span className="hint">
            {triggered
              ? describeTriggered(triggered)
              : "Parte dall'ora simulata corrente, per mostrare il drift in presentazione."}
          </span>
        </div>

        <div className="field reset-field">
          <label htmlFor="seed">Reset demo</label>
          {confirming ? (
            <div className="reset-confirm">
              <input
                id="seed"
                type="number"
                min={0}
                placeholder={`casuale (attuale ${demo.seed})`}
                value={seedText}
                onChange={(e) => setSeedText(e.target.value)}
                aria-invalid={!seedValid}
              />
              <button
                type="button"
                className="danger"
                disabled={!seedValid || resetDemo.isPending || jobRunning}
                onClick={reset}
              >
                Rigenera
              </button>
              <button type="button" className="secondary" onClick={() => setConfirming(false)}>
                Annulla
              </button>
            </div>
          ) : (
            <button type="button" className="secondary" onClick={() => setConfirming(true)}>
              Reset…
            </button>
          )}
          <span className="hint">
            {confirming
              ? `Cancella i dati demo e rigenera ${demo.history_days} giorni di storico. Lascia vuoto per un seed casuale.`
              : `Seed attuale: ${demo.seed}`}
          </span>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
    </section>
  );
}

function describeTriggered(event: DriftEvent): string {
  const what = describeDriftSubtype(event.subtype);
  const days = event.duration_hours ? ` per ${Math.round(event.duration_hours / 24)} giorni` : "";
  return `Avviato: ${what} dalle ${formatDateTime(event.onset)}${days}`;
}
