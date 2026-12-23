# CLAUDE.md — Terna Energy Dashboard

## Scopo del progetto

Dashboard energetica interattiva basata sui dati pubblici di Terna (carico, generazione, prezzi/mercato).
Flusso: **API Terna → ingestion → PostgreSQL → FastAPI (KPI ed estrazioni) → React**, con aggiornamento della dashboard via WebSocket.

Obiettivo secondario, altrettanto importante: il progetto deve dimostrare un'architettura **riutilizzabile quasi in toto in un contesto aziendale** (es. dashboard KPI su dati assicurativi), dove cambia solo la sorgente dati (database aziendale, file su SFTP, data lake) e il dominio. Per questo **lo strato di ingestion deve essere nettamente separato dal resto**. Ogni scelta di design va valutata con questa domanda: *"se domani la sorgente fosse un database Oracle/SQL Server invece dell'API Terna, quanto codice dovrei toccare?"*. La risposta deve essere: solo il connettore e il mapping.

## Architettura a layer

```
[Sorgente]  →  [Ingestion]  →  [Storage]  →  [API]  →  [Frontend]
 Terna API     extract          PostgreSQL    FastAPI    React
               validate         (Alembic)     KPI/WS
               transform
               load
```

Regole di dipendenza (da rispettare rigorosamente):
- `ingestion` non importa nulla da `api`. `api` non importa nulla da `ingestion/sources`.
- L'unico punto di contatto tra ingestion e API è il **database** (e, per il refresh, un'interfaccia di servizio che avvia un job; vedi sotto).
- Il codice specifico di Terna vive **solo** in `ingestion/sources/terna/` e nei mapping/transform di dominio. Nessun altro modulo deve sapere che la sorgente è un'API HTTP.
- Il frontend parla solo con FastAPI, mai con Terna né con il DB.

## Struttura del repository

```
.
├── CLAUDE.md
├── docker-compose.yml          # db (postgres), backend, frontend
├── .env.example                # mai committare .env
├── backend/
│   ├── pyproject.toml
│   ├── alembic/                # migrazioni
│   ├── app/
│   │   ├── core/               # config (pydantic-settings), logging, db engine/session
│   │   ├── db/
│   │   │   ├── models.py       # modelli SQLAlchemy (tabelle di destinazione)
│   │   │   └── repositories/   # accesso ai dati in lettura/scrittura
│   │   ├── ingestion/
│   │   │   ├── base.py         # interfacce astratte: DataSource, Transformer, Loader
│   │   │   ├── sources/
│   │   │   │   └── terna/      # client HTTP, auth OAuth2, rate limit, endpoint specifici
│   │   │   ├── transforms/     # mapping sorgente → schema interno, uno per dataset
│   │   │   ├── validation/     # schemi Pandera/Pydantic per i dati in ingresso
│   │   │   ├── loader.py       # upsert generico su Postgres
│   │   │   ├── pipeline.py     # run_pipeline(source, transform, loader) — agnostico dalla sorgente
│   │   │   ├── registry.py     # mappa dataset → (source, transform, tabella)
│   │   │   └── cli.py          # es. `python -m app.ingestion.cli run load --from 2026-01-01`
│   │   ├── services/
│   │   │   ├── kpi/            # logica dei KPI (usa repositories, non sa nulla della sorgente)
│   │   │   └── refresh.py      # avvia job di ingestion, lock, notifica fine job
│   │   ├── api/
│   │   │   ├── routers/        # kpi.py, data.py, refresh.py, ws.py
│   │   │   ├── schemas/        # modelli Pydantic di request/response
│   │   │   └── deps.py
│   │   ├── scheduler.py        # APScheduler per refresh periodico
│   │   └── main.py
│   └── tests/
│       ├── ingestion/          # test con fixture JSON registrate, niente chiamate reali
│       ├── services/
│       └── api/
└── frontend/
    ├── package.json            # Vite + React + TypeScript
    └── src/
        ├── api/                # client REST tipizzato
        ├── hooks/              # useKpi (TanStack Query), useLiveUpdates (WebSocket)
        ├── components/         # grafici, tabelle, filtri, KPI card
        └── pages/
```

## Ingestion — il contratto da rispettare

Interfacce in `ingestion/base.py`:

```python
class DataSource(ABC):
    name: str
    @abstractmethod
    def extract(self, start: datetime, end: datetime) -> pd.DataFrame: ...

class Transformer(Protocol):
    def __call__(self, raw: pd.DataFrame) -> pd.DataFrame: ...

class Loader(ABC):
    @abstractmethod
    def last_watermark(self, dataset: str) -> datetime | None: ...
    @abstractmethod
    def upsert(self, dataset: str, df: pd.DataFrame) -> int: ...
```

Requisiti:
- `pipeline.run_pipeline(...)` deve funzionare con **qualsiasi** `DataSource`. Includere, oltre a `TernaApiSource`, almeno uno stub/esempio `SqlSource` (lettura via SQLAlchemy con `pd.read_sql` e `chunksize`) e/o `FileSource` (CSV/Parquet) per dimostrare l'intercambiabilità. Non serve che siano usati in produzione, ma devono essere testati.
- **Caricamento incrementale** tramite watermark (ultimo timestamp caricato per dataset), con possibilità di backfill su intervallo esplicito.
- **Idempotenza**: rieseguire lo stesso intervallo non deve creare duplicati (`INSERT ... ON CONFLICT DO UPDATE` su chiave naturale, es. `(ts, zone)`).
- **Validazione** prima del load: tipi, valori ammessi, nulli, duplicati. Righe scartate loggate con motivo.
- **Tracciamento dei run** in una tabella `ingestion_runs` (id, dataset, source, start/end intervallo, started_at, finished_at, status, rows_extracted, rows_loaded, error).
- Timestamp sempre in **UTC** nel DB; conversione a Europe/Rome solo in presentazione.

Specifiche per la sorgente Terna (`sources/terna/`):
- Autenticazione OAuth2 client credentials (developer.terna.it); credenziali da variabili d'ambiente (`TERNA_CLIENT_ID`, `TERNA_CLIENT_SECRET`). Cache del token e rinnovo alla scadenza.
- Rispettare rate limit e quote del portale: throttling lato client, retry con backoff esponenziale su 429/5xx (es. `tenacity`).
- Spezzare intervalli lunghi in finestre compatibili con i limiti dell'API.
- Verificare sempre la documentazione ufficiale per path, parametri e formato delle risposte prima di implementare un endpoint; non inventare campi.
- Dataset iniziali: Total Load (carico reale e previsto), generazione per fonte, prezzi/PUN se disponibili. Aggiungerne altri solo registrandoli in `registry.py`.

## Storage — PostgreSQL

- SQLAlchemy 2.x + Alembic per tutte le modifiche di schema (mai `create_all` in produzione). Driver: psycopg 3.
- **Approccio misto ORM / Core / SQL puro**, con questa divisione dei ruoli:
  - **Modelli ORM** (`db/models.py`, stile `Mapped[...]`/`mapped_column`) solo per definire le tabelle: sono l'unica fonte dello schema e servono ad Alembic per l'autogenerate delle migrazioni.
  - **Core** per le scritture: upsert con `sqlalchemy.dialects.postgresql.insert(...).on_conflict_do_update(...)`, in batch e in transazione.
  - **SQL puro** per la logica dei KPI: view e materialized view scritte in SQL dentro le migrazioni Alembic (`op.execute(...)`); query analitiche dei repository scritte con `text()` e parametri legati (`:start`, `:end`), restituite con `.mappings()`.
  - **Core** (`select(...).group_by(...)`) solo per l'endpoint di aggregazione generico, dove colonne e raggruppamenti sono dinamici e vanno validati contro una whitelist.
  - Le query SQL lunghe possono stare in file `.sql` dedicati (es. `app/db/sql/`) caricati dai repository, per tenerle leggibili e testabili a mano in psql.
  - Mai comporre SQL con f-string o concatenazione di input utente; i nomi di colonna dinamici passano solo dalla whitelist.
  - Niente query ORM complesse (`session.query` con join e aggregazioni) per l'analitica: lì si usa SQL esplicito.
- Tabelle per dominio (es. `load`, `generation`, `prices`) con chiave naturale univoca e indici su `ts`.
- KPI pesanti come **view o materialized view** SQL, rinfrescate a fine job di ingestion.
- Opzionale: TimescaleDB, solo se non complica il setup.

## API — FastAPI

- Struttura router → service → repository. I router non contengono logica né SQL.
- Endpoint KPI dedicati, es. `/kpi/peak-load`, `/kpi/renewable-share`, `/kpi/forecast-error`, `/kpi/avg-price`, con parametri `from`, `to`, `zone`, `granularity`.
- Un endpoint di **aggregazione generico** (es. `/data/{dataset}/aggregate?group_by=zone,source&metric=sum&granularity=day`) con whitelist di dimensioni e metriche ammesse: è il pattern riutilizzabile per dashboard aziendali "KPI per categoria".
- `/refresh` (POST) e `/ws` (WebSocket):
  1. il client chiede un refresh (messaggio WS o POST);
  2. `services/refresh.py` acquisisce un lock (no job concorrenti), avvia l'ingestion in background e notifica `{"type": "refresh_started"}`;
  3. a fine job rinfresca le materialized view e invia in broadcast `{"type": "data_updated", "datasets": [...], "last_data_ts": ...}` (oppure `refresh_failed`);
  4. il frontend invalida le query interessate e ricarica.
- Connection manager WebSocket in memoria per istanza singola; lasciare un'astrazione (`Notifier`) che in futuro possa usare Redis pub/sub o Postgres LISTEN/NOTIFY.
- Scheduler (APScheduler) che lancia lo stesso servizio di refresh a intervalli configurabili.
- Endpoint `/health` e `/status` (ultimo run per dataset, timestamp dell'ultimo dato disponibile).
- Autenticazione: predisporre il punto di estensione (dependency `get_current_user`, anche no-op), perché in contesto aziendale servirà JWT/ruoli.

## Frontend — React

- Vite + React + TypeScript, TanStack Query per i dati REST, Recharts o ECharts per i grafici.
- Hook `useLiveUpdates` con riconnessione automatica e backoff; su `data_updated` invalida le query.
- Dashboard: KPI card in alto, grafici temporali, filtri (intervallo date, zona, fonte, granularità), tabella dati con ordinamento, pulsante "Aggiorna" con stato del job, indicatore "dati aggiornati al …".
- Nessuna logica di calcolo KPI nel frontend: solo presentazione.

## Convenzioni

- Python 3.12, type hints ovunque, `ruff` (lint + format), `mypy` sui moduli core.
- Test con `pytest`: le sorgenti esterne si mockano con risposte registrate (fixture JSON); test del pipeline con una `DataSource` finta per dimostrare l'agnosticità; test API con `httpx.AsyncClient` e DB di test.
- Configurazione solo via env/`pydantic-settings`; nessun segreto nel codice o nei log.
- Logging strutturato con id del run di ingestion.
- Ogni fase deve lasciare il progetto avviabile con `docker compose up`.

## Workflow Git e GitHub

Il repository è anche una dimostrazione di un uso professionale di Git e GitHub: il workflow va rispettato sempre, anche per modifiche piccole.

### Branch
- `main` è il branch stabile e protetto: **mai commit o push diretti su `main`**.
- Ogni lavoro parte da un branch secondario creato da `main` aggiornato:
  - `feature/<descrizione-breve>` per nuove funzionalità (es. `feature/terna-total-load-source`)
  - `fix/<descrizione>` per bug
  - `refactor/<descrizione>`, `test/<descrizione>`, `docs/<descrizione>`, `chore/<descrizione>` (config, dipendenze, CI)
- Un branch = un obiettivo circoscritto. Branch corti, da integrare presto.
- Prima di aprire la PR, riallinearsi a `main` (`git fetch && git rebase origin/main`) e risolvere eventuali conflitti.

### Commit
- Formato **Conventional Commits**: `feat(ingestion): add Terna total load source`, `fix(api): handle empty date range`, `test(pipeline): ...`, `docs: ...`, `chore(ci): ...`. Scope consigliati: `ingestion`, `db`, `api`, `kpi`, `ws`, `frontend`, `ci`, `docker`.
- Commit piccoli e atomici, messaggi in inglese, all'imperativo. Niente commit tipo "wip" o "fix" sul branch finale (eventualmente squash prima della PR).

### Test prima di ogni push (obbligatorio)
Prima di **ogni** `git push` eseguire e far passare, in locale:
- backend: `ruff check .`, `ruff format --check .`, `mypy app`, `pytest`
- frontend (se toccato): `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`

Se un controllo fallisce non si fa push: si corregge prima. Per renderlo automatico:
- configurare **pre-commit** (`.pre-commit-config.yaml`) con ruff, ruff-format, controllo file grandi/segreti (es. `detect-private-key`), end-of-file e trailing whitespace;
- un hook **pre-push** che lancia la suite di test (via pre-commit `stages: [pre-push]` oppure script in `scripts/check.sh`, usato anche dalla CI).

Ogni nuova funzionalità o fix arriva con i relativi test nello stesso branch.

### Pull Request
- Si integra in `main` **solo tramite Pull Request**, anche lavorando da solo.
- Template in `.github/pull_request_template.md`: cosa cambia, perché, come è stato testato, checklist (test aggiunti, lint ok, docs aggiornate, nessun segreto).
- PR collegata a una issue (`Closes #N`). Merge con **squash** e branch eliminato dopo il merge.

### CI — GitHub Actions
- Workflow `.github/workflows/ci.yml` su `pull_request` verso `main` e su `push` a `main`:
  - job **backend**: setup Python, installazione dipendenze con cache, ruff, mypy, pytest con un service container **PostgreSQL** e migrazioni Alembic applicate prima dei test; report di coverage;
  - job **frontend**: setup Node con cache, lint, typecheck, test, build;
  - (opzionale) job che verifica la build delle immagini Docker.
- I test della CI non chiamano mai l'API reale di Terna (fixture registrate); nessun segreto necessario per far girare la CI.
- Branch protection su `main` (da impostare su GitHub): PR obbligatoria e CI verde prima del merge.
- Badge della CI nel README.

### Organizzazione su GitHub
- Ogni fase di sviluppo è una **milestone**, scomposta in **issue** (template in `.github/ISSUE_TEMPLATE/` per feature e bug), eventualmente su un GitHub Project (board).
- Al completamento di ogni fase: tag semantico e **release** con changelog (es. `v0.1.0` scaffolding, `v0.2.0` ingestion, …). Mantenere un `CHANGELOG.md`.
- File di repo standard: `README.md`, `LICENSE`, `.gitignore` (Python, Node, `.env`), `.env.example`, `CONTRIBUTING.md` breve che riassume questo workflow.
- Dependabot (`.github/dependabot.yml`) per dipendenze pip, npm e GitHub Actions.

### Istruzioni operative per Claude Code
- Prima di iniziare un task: verificare il branch corrente; se si è su `main`, creare il branch appropriato.
- Non eseguire mai `git push` su `main`, né `push --force` su branch condivisi.
- Prima di ogni push: lanciare tutti i controlli della sezione "Test prima di ogni push" e riportarne l'esito; fare push solo se sono tutti verdi.
- Dopo il push: proporre titolo e descrizione della PR secondo il template (o aprirla con `gh pr create` se disponibile).

## Fasi di sviluppo

Ogni fase corrisponde a una milestone GitHub: si sviluppa su uno o più branch con PR dedicate, e a fine fase si crea una release.

1. Scaffolding repo, Docker Compose, config, DB e Alembic, **pre-commit, CI GitHub Actions, template di PR e issue**.
2. Interfacce di ingestion + `TernaApiSource` per un dataset (Total Load) + loader idempotente + tabella `ingestion_runs` + CLI.
3. Secondo/terzo dataset; stub `SqlSource`/`FileSource` con test.
4. Service KPI + endpoint REST + endpoint di aggregazione generico.
5. Frontend statico che legge via REST.
6. Refresh via WebSocket + scheduler + stato dei job.
7. Rifinitura: test, README con diagramma architetturale, screenshot, e una sezione **"Adattamento a un contesto aziendale"** che spiega quali moduli cambiano (sorgente, transform, schema, KPI) e quali restano invariati.

## Cosa NON fare

- Non chiamare l'API Terna dal frontend o dagli endpoint di lettura: i dati si leggono sempre da Postgres.
- Non mettere logica specifica di Terna fuori da `ingestion/sources/terna/` e `ingestion/transforms/`.
- Non scrivere SQL nei router: l'SQL vive nei repository, nei file `.sql` o nelle migrazioni.
- Non introdurre dipendenze pesanti (Kafka, Celery, Kubernetes) senza necessità reale.
- Non lavorare né fare push direttamente su `main`; non fare push con test o lint falliti.
- Non committare `.env`, credenziali, dump del database o dati scaricati.
