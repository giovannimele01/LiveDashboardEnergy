# Energy Dashboard · Terna

[![CI](https://github.com/giovannimele01/LiveDashboardEnergy/actions/workflows/ci.yml/badge.svg)](https://github.com/giovannimele01/LiveDashboardEnergy/actions/workflows/ci.yml)

Dashboard sui dati pubblici Terna: **Total Load** per zona di mercato e **Actual Generation** per fonte primaria.

```
Terna API ─► ingestion (extract → transform → validate → upsert) ─► PostgreSQL ─► FastAPI ─► React
```

## Avvio

```bash
cp .env.example .env        # DATA_SOURCE=demo per partire senza credenziali
docker compose up -d --build
```

- Dashboard: http://localhost:8080
- API (Swagger): http://localhost:8000/docs
- Postgres: `localhost:5433` (energy / energy)

Premi **Aggiorna dati**: il backend scarica gli ultimi 90 giorni (`REFRESH_WINDOW_DAYS`), fa l'upsert
idempotente su Postgres e la tabella si ricarica a fine job.

### Dati reali Terna

In `.env` imposta `DATA_SOURCE=terna`, `TERNA_CLIENT_ID` e `TERNA_CLIENT_SECRET`, poi
`docker compose up -d backend`.

## Endpoint

| Metodo | Path | Descrizione |
|---|---|---|
| GET | `/api/datasets` | dataset e metriche disponibili |
| GET | `/api/data/{dataset}/aggregate?metric=&days=` | valore per zona/fonte negli ultimi N giorni di dati |
| POST | `/api/refresh` | avvia l'aggiornamento (409 se già in corso) |
| GET | `/api/status` | stato del job, ultimo dato e ultimo run per dataset |

## Sviluppo

```bash
# test, lint e type check del backend (nel container)
docker compose run --rm --no-deps backend sh -c "pytest -q && ruff check . && mypy app"

# ingestion da riga di comando
docker compose exec backend python -m app.ingestion.cli run all --days 90

# frontend con hot reload (backend in docker su :8000)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

## Contribuire e CI

Workflow Git, hook pre-commit/pre-push, CI e immagini Docker: vedi [CONTRIBUTING.md](CONTRIBUTING.md).
