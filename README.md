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

Al primo avvio la dashboard chiede **da dove arrivano i dati**:

| Modalità | Sorgente | Schema Postgres | Aggiornamento |
|---|---|---|---|
| **Dati demo** | simulatore interno | `demo` | automatico, 1 ora simulata per tick |
| **Dati reali** | API Terna | `public` | pulsante «Aggiorna dati» (finestra di `REFRESH_WINDOW_DAYS`) |

La scelta viene salvata (`app_settings`) e si può cambiare in ogni momento con **Cambia sorgente**.
I due schemi hanno le stesse tabelle: i dati demo non si mescolano mai con quelli reali.

### Dati demo

All'avvio vengono generati **30 giorni di storico orario** (`DEMO_HISTORY_DAYS`); poi ogni tick aggiunge
**un'ora simulata** e la dashboard si aggiorna da sola via WebSocket. La **cadenza** è il tempo reale tra due
ore simulate:

| Cadenza | 1 giorno simulato dura | Uso |
|---|---|---|
| 10 s | 4 minuti | presentazioni |
| 1 min | 24 minuti | demo lunghe |
| 1 ora | 1 giorno (tempo reale) | esecuzione continua |
| 1 giorno | 24 giorni | test di lunga durata |

Dal pannello demo si può anche mettere in **pausa**, avanzare a mano di un'ora e fare **reset** (cancella i dati
demo e rigenera lo storico con un seed scelto o casuale).

Il simulatore (`backend/app/ingestion/sources/demo/`) produce carico per zona (effettivo e previsto) e
generazione per fonte, con:

- **stagionalità** giornaliera, settimanale e annuale;
- **rumore casuale con seed**: ogni valore è funzione pura di `(seed, timestamp)`, quindi stesso seed ⇒ stessi
  dati, e lo storico generato in blocco coincide con quello generato ora per ora;
- **drift a regimi**: in ogni blocco di `DEMO_DRIFT_BLOCK_DAYS` giorni, con probabilità
  `DEMO_DRIFT_PROBABILITY`, il generatore passa a un nuovo regime (livello del carico, ampiezza del profilo
  giornaliero, produzione rinnovabile, volatilità, bias della previsione), in modo improvviso (1 ora) o graduale
  (1–4 giorni). Sono i drift di covariate e di concetto che un modello di ML in produzione deve riconoscere per
  decidere un re-training. Gli eventi sono la "verità a terra": `GET /api/demo/drift-events?from=&to=`.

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
| GET | `/api/datasets` | dataset e metriche disponibili |
| GET | `/api/data/{dataset}/aggregate?metric=&days=` | valore per zona/fonte negli ultimi N giorni di dati |
| POST | `/api/refresh` | dati reali: scarica la finestra; demo: avanza di 1 ora (409 se già in corso) |
| GET | `/api/status` | modalità, stato del job, ultimo dato e ultimo run per dataset |
| WS | `/api/ws` | eventi `refresh_started`, `data_updated`, `refresh_failed`, `config_changed`; accetta `{"type": "refresh"}` |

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

# frontend con hot reload (backend in docker su :8000)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

Le migrazioni Alembic vengono applicate a **entrambi** gli schemi (`public` e `demo`), ciascuno con la propria
tabella `alembic_version`; le tabelle applicative (es. `app_settings`) esistono solo in `public`.

## Contribuire e CI

Workflow Git, hook pre-commit/pre-push, CI e immagini Docker: vedi [CONTRIBUTING.md](CONTRIBUTING.md).
