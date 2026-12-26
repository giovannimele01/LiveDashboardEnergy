# Energy Dashboard · Terna

[![CI](https://github.com/giovannimele01/LiveDashboardEnergy/actions/workflows/ci.yml/badge.svg)](https://github.com/giovannimele01/LiveDashboardEnergy/actions/workflows/ci.yml)

Dashboard sui dati pubblici Terna: **Total Load** per zona di mercato e **Actual Generation** per fonte primaria.

```
Sorgente (Terna API | simulatore demo) ─► ingestion (extract → transform → validate → upsert)
    ─► PostgreSQL (schema public | demo) ─► FastAPI (REST + WebSocket) ─► React
```

## Avvio

```bash
cp .env.example .env
docker compose up -d --build
```

- Dashboard: http://localhost:8080
- API (Swagger): http://localhost:8000/docs
- Postgres: `localhost:5433` (energy / energy)
- MLflow (esperimenti e registry dei modelli di previsione): http://localhost:5000. I metadati
  stanno nel database `mlflow` dello stesso Postgres (creato al primo avvio), i modelli nel volume
  `mlartifacts`. Senza `MLFLOW_TRACKING_URI` il backend usa un registry in memoria.

**Previsione del carico (solo dati demo).** Ogni giorno alle 10:00 (orologio dei dati) il backend pubblica
la previsione oraria del carico nazionale per il giorno dopo, con un modello XGBoost confrontato con la
stessa ora della settimana precedente. Il modello è valutato ogni giorno e monitorato (skill, Page-Hinkley,
KS sugli input); è riaddestrato ogni settimana o su allarme, e promosso solo se migliora le previsioni
pubblicate. Si può tornare a una versione precedente con un rollback manuale. Modelli ed esperimenti sono
in MLflow; tutto il resto è nella scheda **Previsione** della dashboard (http://localhost:8080/#previsione).

Architettura, ciclo giornaliero, lettura della pagina, di MLflow e del monitoraggio, cosa fare in caso di
allarme: **[guida al ML](docs/ml.md)** (in inglese). Scelte di progetto: [spec 0002](docs/specs/0002-forecasting-mlops.md).

Al primo avvio la dashboard chiede **da dove arrivano i dati**:

| Modalità | Sorgente | Schema Postgres | Aggiornamento |
|---|---|---|---|
| **Dati demo** | simulatore interno | `demo` | automatico, 1 ora simulata per tick |
| **Dati reali** | API Terna | `public` | pulsante «Aggiorna dati» (finestra di `REFRESH_WINDOW_DAYS`) |

La scelta viene salvata (`app_settings`) e si può cambiare in ogni momento con **Cambia sorgente**.
I due schemi hanno le stesse tabelle: i dati demo non si mescolano mai con quelli reali.

### Dati demo

Al primo avvio vengono generati **3 anni di storico orario** (`DEMO_HISTORY_DAYS=1095`), a blocchi di 30 giorni,
con una barra di avanzamento in dashboard: circa **2 minuti** in Docker su Windows. Poi ogni tick aggiunge
**un'ora simulata** e la dashboard si aggiorna da sola via WebSocket. La **cadenza** è il tempo reale tra due ore
simulate. Alla cadenza di 1 s il tick parte ogni 3 secondi e genera le 3 ore maturate (stesso costo di un tick
normale; un tick in ritardo viene recuperato senza accumulare arretrato), e la dashboard si ricarica al massimo
ogni 3 secondi:

| Cadenza | 1 giorno simulato dura | Uso |
|---|---|---|
| 1 s | 24 secondi | presentazioni veloci |
| 10 s | 4 minuti | presentazioni (default) |
| 1 min | 24 minuti | demo lunghe |
| 1 ora | 1 giorno (tempo reale) | esecuzione continua |
| 1 giorno | 24 giorni | test di lunga durata |

Dal pannello demo si può mettere in **pausa**, avanzare a mano di un'ora, **innescare un drift** e fare **reset**
(cancella i dati demo e rigenera lo storico con un seed scelto o casuale). Se il simulatore cambia versione, i
dati demo vengono rigenerati automaticamente.

Il simulatore (`backend/app/ingestion/sources/demo/`, specifica in
[docs/specs/0001-simulatore-esteso.md](docs/specs/0001-simulatore-esteso.md)) è pensato come "mondo" su cui
addestrare e monitorare una previsione day-ahead del carico. Produce:

| Dataset | Contenuto |
|---|---|
| `load` | carico per zona e totale Italia, effettivo e **previsto day-ahead** (stile Terna) |
| `generation` | generazione per fonte |
| `weather_observation` | temperatura osservata, una città per zona di mercato |
| `weather_forecast` | previsioni meteo con **ora di emissione e di disponibilità** (00 e 12 UTC, +5 h, 60 h) |

- **Carico** = livello × profilo di calendario (festività italiane, ponti, agosto, Natale) × effetto della
  temperatura (con l'inerzia degli edifici) − fotovoltaico sui tetti, più rumore.
- **Rumore con seed**: ogni valore è funzione pura di `(seed, tempo)`, quindi stesso seed ⇒ stessi dati, e lo
  storico generato in blocco coincide con quello generato ora per ora.
- **Drift in quattro famiglie**, con la "verità a terra" in `GET /api/demo/drift-events`:

  | Famiglia | Esempi | Probabilità per settimana |
  |---|---|---|
  | covariate | ondate di caldo e di freddo, clima medio | `DEMO_DRIFT_COVARIATE` (0,12) |
  | concept | sensibilità al caldo, fotovoltaico sui tetti, livello e profilo dei consumi | `DEMO_DRIFT_CONCEPT` (0,06) |
  | forecast | previsioni meteo meno precise o sbilanciate | `DEMO_DRIFT_FORECAST` (0,08 ogni 2 settimane) |
  | supply | rinnovabili, volatilità, bias della previsione del carico | `DEMO_DRIFT_SUPPLY` (0,25) |

- **Incidenti sui dati** del carico pubblicato (ritardi, buchi, valori anomali, valori bloccati), disattivabili
  con `DEMO_DATA_INCIDENTS=false`; elenco in `GET /api/demo/data-incidents`. Ogni tick riestrae le ultime 24 ore
  per raccogliere i dati arrivati in ritardo.

### Dati reali Terna

In `.env` imposta `TERNA_CLIENT_ID` e `TERNA_CLIENT_SECRET`, poi `docker compose up -d backend`: l'opzione
«Dati reali» diventa selezionabile.

## Endpoint

| Metodo | Path | Descrizione |
|---|---|---|
| GET | `/api/mode` | modalità corrente, opzioni disponibili, impostazioni demo |
| PUT | `/api/mode` | sceglie la modalità `{"mode": "demo" \| "real"}` (409 se non disponibile) |
| PATCH | `/api/demo` | cadenza e pausa `{"cadence_s": 10, "paused": false}` |
| POST | `/api/demo/reset` | rigenera la demo `{"seed": 42}` (`null` = casuale; 409 se un job è in corso) |
| GET | `/api/demo/drift-events?from=&to=` | eventi di drift del simulatore nell'intervallo |
| POST | `/api/demo/drift-events` | innesca un drift dall'ora simulata corrente `{"family": "covariate"}` |
| GET | `/api/demo/data-incidents?from=&to=` | incidenti sui dati demo nell'intervallo |
| GET | `/api/datasets` | dataset e metriche disponibili |
| GET | `/api/data/{dataset}/aggregate?metric=&days=` | valore per zona/fonte negli ultimi N giorni di dati |
| POST | `/api/refresh` | dati reali: scarica la finestra; demo: avanza di 1 ora (409 se già in corso) |
| GET | `/api/status` | modalità, ora simulata (`sim_now`), stato del job, ultimo dato e ultimo run per dataset |
| GET | `/api/forecast?from=&to=&days=` | previsione del carico (solo demo): per ora effettivo, previsione pubblicata, settimana precedente, tipo (`live`, `backfill`, `fallback`), flag degradata. Senza date: gli ultimi `days` giorni (default 14) fino a D+1 |
| GET | `/api/models` | modelli del mondo demo corrente: versioni con metriche, champion, ultimi job ML |
| GET | `/api/forecast/scores?from=&to=` | giorni valutati: errore del modello e della settimana precedente, skill, valori mobili a 7 e 28 giorni |
| GET | `/api/monitoring/checks?name=&from=&to=` | controlli del monitoraggio (skill, Page-Hinkley, KS, qualità degli input) con soglie |
| GET | `/api/monitoring/alerts?limit=` | allarmi del monitoraggio, dal più recente |
| POST | `/api/models/{version}/promote` | rollback manuale a una versione precedente; sospende le promozioni automatiche per 7 giorni di dati |
| GET | `/api/monitoring/detection?from=&to=` | solo demo: allarmi confrontati con i drift veri del simulatore (rilevati, ritardo, falsi allarmi) |
| WS | `/api/ws` | eventi `refresh_started`, `bootstrap_progress`, `data_updated`, `refresh_failed`, `config_changed`, `drift_triggered`, `ml_progress`, `model_promoted`, `forecast_issued`, `ml_alert`, `model_trained`; accetta `{"type": "refresh"}` |

## Sviluppo

```bash
# test, lint e type check del backend (nel container)
docker compose run --rm --no-deps backend sh -c "pytest -q && ruff check . && mypy app"

# test di integrazione su Postgres (database vuoto e usa-e-getta)
docker compose exec db createdb -U energy energy_test
docker compose run --rm backend sh -c \
  "TEST_DATABASE_URL=postgresql+psycopg://energy:energy@db:5432/energy_test pytest -q -m db"

# ingestion da riga di comando
docker compose exec backend python -m app.ingestion.cli run all --days 90              # dati reali
docker compose exec backend python -m app.ingestion.cli run all --mode demo --days 30  # dati demo

# report di taratura del simulatore (statistiche e grafici, fuori dal repository)
cd backend && pip install -e ".[report]" && python scripts/simulator_report.py --seed 42 --out ../../simulator-report

# previsione del carico (spec 0002): backtest walk-forward sui dati demo nel database
docker compose exec backend python -m app.ml.cli backtest --weeks 8
# report offline su più seed: regole di qualità contro gli incidenti veri, skill del modello
cd backend && python scripts/forecast_report.py --seeds 42 7 123 --out ../../forecast-report
# taratura del monitoraggio: controlli giorno per giorno contro i drift veri del simulatore
cd backend && python scripts/monitoring_report.py --seeds 42 7 123 --cache ../../monitoring-cache

# frontend con hot reload (backend in docker su :8000)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

Le migrazioni Alembic vengono applicate a **entrambi** gli schemi (`public` e `demo`), ciascuno con la propria
tabella `alembic_version`; le tabelle applicative (es. `app_settings`) esistono solo in `public`.

## Contribuire e CI

Workflow Git, hook pre-commit/pre-push, CI e immagini Docker: vedi [CONTRIBUTING.md](CONTRIBUTING.md).
Le novità di ogni versione sono in [CHANGELOG.md](CHANGELOG.md).
