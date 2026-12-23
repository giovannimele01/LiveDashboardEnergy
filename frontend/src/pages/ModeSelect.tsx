import { useState } from "react";

import type { DataMode, ModeResponse } from "../api/client";
import { CadencePicker } from "../components/CadencePicker";
import { describeCadence } from "../format";
import { useSetMode, useUpdateDemo } from "../hooks/useMode";

interface Props {
  config: ModeResponse;
  /** Present when a mode is already active: lets the user go back without changes. */
  onCancel?: () => void;
  onDone: () => void;
}

const DESCRIPTIONS: Record<DataMode, string> = {
  demo: "Dati simulati con rumore casuale e drift periodici. Si parte da uno storico orario e la dashboard si aggiorna in diretta, un'ora simulata alla volta.",
  real: "Dati pubblici di Terna (carico e generazione) scaricati dall'API ufficiale.",
};

export function ModeSelect({ config, onCancel, onDone }: Props) {
  const firstAvailable = config.options.find((o) => o.available)?.id;
  const [selected, setSelected] = useState<DataMode | undefined>(
    config.mode ?? firstAvailable,
  );
  const [cadence, setCadence] = useState(config.demo.cadence_s);
  const setMode = useSetMode();
  const updateDemo = useUpdateDemo();
  const busy = setMode.isPending || updateDemo.isPending;
  const error = setMode.error?.message ?? updateDemo.error?.message;

  const start = async () => {
    if (!selected) return;
    try {
      if (selected === "demo" && cadence !== config.demo.cadence_s) {
        await updateDemo.mutateAsync({ cadence_s: cadence });
      }
      await setMode.mutateAsync(selected);
      onDone();
    } catch {
      /* the error is shown from the mutation state */
    }
  };

  return (
    <div className="page page-narrow">
      <header>
        <h1>Energy Dashboard</h1>
        <p className="muted">Scegli da dove arrivano i dati della dashboard.</p>
      </header>

      <div className="mode-options" role="radiogroup" aria-label="Sorgente dei dati">
        {config.options.map((option) => {
          const active = selected === option.id;
          return (
            <div
              key={option.id}
              className={`mode-card${active ? " active" : ""}${option.available ? "" : " disabled"}`}
            >
              <button
                type="button"
                role="radio"
                aria-checked={active}
                aria-disabled={!option.available}
                className="mode-card-head"
                disabled={!option.available}
                onClick={() => setSelected(option.id)}
              >
                <span className="radio-dot" aria-hidden="true" />
                <span className="mode-card-title">{option.label}</span>
                {!option.available && <span className="badge badge-muted">Non disponibile</span>}
                {config.mode === option.id && <span className="badge">In uso</span>}
              </button>
              <p className="muted">{DESCRIPTIONS[option.id]}</p>
              {!option.available && option.reason && <p className="notice">{option.reason}</p>}

              {option.id === "demo" && option.available && (
                <div className="field">
                  <label htmlFor="cadence-select">Cadenza di generazione</label>
                  <CadencePicker
                    id="cadence-select"
                    options={config.demo.cadence_options_s}
                    value={cadence}
                    onChange={(s) => {
                      setCadence(s);
                      setSelected("demo");
                    }}
                  />
                  <span className="hint">
                    {describeCadence(cadence)}. Storico iniziale: {config.demo.history_days} giorni.
                  </span>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {error && <p className="error">{error}</p>}

      <div className="actions">
        {onCancel && (
          <button type="button" className="secondary" onClick={onCancel} disabled={busy}>
            Annulla
          </button>
        )}
        <button type="button" className="primary" onClick={() => void start()} disabled={!selected || busy}>
          {busy && <span className="spinner" aria-hidden="true" />}
          {busy ? "Avvio…" : "Avvia dashboard"}
        </button>
      </div>
    </div>
  );
}
