import type { DataMode } from "../api/client";
import { PAGE_HASH, type Page } from "../forecastData";

interface Props {
  mode: DataMode;
  page: Page;
  live: boolean;
  onChangeMode: () => void;
}

const TABS: { page: Page; label: string }[] = [
  { page: "dashboard", label: "Dashboard" },
  { page: "forecast", label: "Previsione" },
];

/** Title, data source, live status and the page tabs (kept in the URL hash). */
export function AppHeader({ mode, page, live, onChangeMode }: Props) {
  const demo = mode === "demo";
  return (
    <header className="header-block">
      <div className="header">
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
          <span className={`badge${demo ? " badge-demo" : ""}`}>{demo ? "DEMO" : "Dati reali"}</span>
          <button type="button" className="secondary" onClick={onChangeMode}>
            Cambia sorgente
          </button>
        </div>
      </div>
      <nav className="tabs" aria-label="Pagine">
        {TABS.map((tab) => (
          <a
            key={tab.page}
            href={PAGE_HASH[tab.page]}
            className={tab.page === page ? "active" : undefined}
            aria-current={tab.page === page ? "page" : undefined}
          >
            {tab.label}
          </a>
        ))}
      </nav>
    </header>
  );
}
