# Day-ahead load forecast: architecture and operations guide

This guide explains how the load forecast works in production: what runs and when, where results are
stored, and how to read the **Previsione** page, MLflow and the monitoring. It also covers what to do
when something goes wrong.
The design decisions and their reasons are in [spec 0002](specs/0002-forecasting-mlops.md); this guide
describes the system as built.

> **Scope.** The forecast runs on **demo data only**: the real Terna feed has no weather source yet.
> With real data, the ML endpoints answer `409` and the page says so.

![The Previsione page](img/forecast-page.png)

## Contents

1. [What is forecast](#1-what-is-forecast)
2. [Architecture](#2-architecture)
3. [A day in the life of the model](#3-a-day-in-the-life-of-the-model)
4. [Reading the Previsione page](#4-reading-the-previsione-page)
5. [Reading MLflow](#5-reading-mlflow)
6. [Monitoring checks](#6-monitoring-checks)
7. [Runbook](#7-runbook)
8. [Configuration](#8-configuration)
9. [Reusing the ML stack in another domain](#9-reusing-the-ml-stack-in-another-domain)

## 1. What is forecast

| | |
|---|---|
| Target | hourly national load (zone ITALIA), in MW |
| Decision | every day at **10:00 Europe/Rome** on day D, for the 24 hours of **D+1** |
| Benchmark | the same hour of the previous week (what a planner would use with no model) |
| Main metric | **skill** = 1 − MAPE(model) / MAPE(benchmark) |
| Acceptable / target | skill ≥ **30%** (below it, an alarm) / **40%** (reporting only) |
| Model | one XGBoost model for all hours; target relative to the load level of the last 7 days; trained on a sliding 2-year window |

On the simulated data the model reaches a MAPE of about 3.3–3.7% against 5.3–6.0% for the benchmark
(skill 37–40%, spec §15).

## 2. Architecture

The ML code runs **inside the backend process**. It follows the **data clock** (`sim_now` in demo), not the
wall clock, so it keeps up when the demo runs at one simulated hour per second.

```mermaid
flowchart LR
    tick["Data job finished<br/>(demo tick or refresh)"] --> svc

    subgraph svc["ForecastService (services/forecast.py)"]
        direction TB
        first["First training<br/>+ 8-week backfill"]
        daily["Daily forecast<br/>at 10:00 for D+1"]
        monitor["ForecastMonitor<br/>evaluate, check, alarm"]
        retrain["Retrainer<br/>(own thread)"]
        first --> daily --> monitor --> retrain
    end

    svc --> pg[("Postgres<br/>load_forecasts · ml_runs<br/>ml_daily_scores · ml_checks")]
    svc --> mlflow[("MLflow<br/>runs · versions<br/>alias champion")]
    svc -- "WebSocket events" --> ui["Previsione page"]
    pg --> api["FastAPI<br/>/api/forecast · /api/models<br/>/api/monitoring/*"] --> ui
    mlflow --> api
```

### Code map

| Where | What | Depends on |
|---|---|---|
| `app/ml/` | pure ML logic: inputs, quality rules, features, model, metrics, backtest, challenger evaluation, promotion decision, monitoring statistics, registry interface | pandas, numpy, XGBoost, MLflow client. **Never** `api` or `ingestion` |
| `app/services/forecast.py` | orchestration: when to train, forecast, evaluate, retrain; API reads | `app/ml`, repositories, notifier |
| `app/services/monitoring.py` | daily evaluation, checks, alarms | `app/ml/monitoring.py` |
| `app/services/retraining.py` | retraining, promotion, manual rollback | `app/ml/forecasting.py` |
| `app/ml/detection.py` | demo only: alarms against the simulator's true drifts | – |
| `app/db/repositories/ml.py` | SQL of the ML tables | – |
| `app/api/routers/forecast.py` | REST endpoints (no logic) | services |
| `frontend/src/pages/Forecast.tsx` | the Previsione page (presentation only) | REST + WebSocket |

### Where results live

| Store | Content |
|---|---|
| `load_forecasts` | every published hour: forecast, benchmark, model version, kind (`live`, `backfill`, `fallback`), degraded flag, quality notes, issue time |
| `ml_runs` | every ML job: `training`, `forecast`, `backfill`, `retraining`, `rollback`, with status, model version and details (decision, metrics, pause) |
| `ml_daily_scores` | one row per evaluated day: MAPE, benchmark MAPE, MAE, peak error, skill, 7- and 28-day rolling values |
| `ml_checks` | every check value with its threshold, `alert` (beyond threshold) and `raised` (a new alarm) |
| MLflow | one run per trained model (params, metrics, tags, model files) and the registered model with its versions and the `champion` alias |

### The demo "world"

A demo reset generates different data, so models trained on the old data no longer apply. Each reset
creates a new `world_id`. The ML tables are emptied, and a new MLflow experiment and registered model are
used, named `load-forecast-demo-<world_id>`. Older worlds stay in MLflow as history.

## 3. A day in the life of the model

After every data job the service checks which events have been **passed** (not hit exactly), so a tick
that jumps several hours still triggers everything once.

| Event | When (data clock) | What happens | Recorded in |
|---|---|---|---|
| First training | no champion for the current world | walk-forward over the last 8 weeks (one model per week, each trained only on earlier data). The forecasts become the **backfill** history. The last model becomes **v1** and the champion if its skill is above 0 | `ml_runs` (`training`), MLflow, `load_forecasts` (`backfill`) |
| Daily forecast | past 10:00 on D, no forecast yet for D+1 | quality checks, features, champion prediction for the 24 hours of D+1, plus the benchmark | `load_forecasts` (`live`), `ml_runs` (`forecast`) |
| Input checks | after each live forecast | input quality and KS data-drift checks | `ml_checks` |
| Evaluation | 24 h after the end of a forecast day (late data has arrived) | day scores, rolling 7/28-day metrics, skill check, Page-Hinkley | `ml_daily_scores`, `ml_checks` |
| Retraining | ≥ 7 data days since the last training, **or** a new Page-Hinkley / skill alarm after it, at least 3 days after it | challenger evaluated, promoted or rejected (below) | `ml_runs` (`retraining`), MLflow |

If the clock jumps several days (system stopped), only the current day is forecast. Missed days stay
without a live forecast; nothing is forecast after the fact.

**Fallback.** If there is no champion, or MLflow does not answer, the benchmark is published instead and
flagged `fallback`. If some inputs are missing, they are estimated from the previous week and the
forecast is flagged `degraded`.

### Retraining, promotion and rollback

1. **Challenger evaluation.** For each of the last 4 weeks, the same recipe is trained on the 2 years
   before that week and forecasts its days. These are the forecasts the challenger *would have*
   published.
2. **Decision.** The challenger's MAPE is compared with the MAPE of the forecasts **actually published**
   on the same days. It is promoted only if all of these hold:
   - at least 7 days can be compared;
   - its MAPE is lower than that of the published forecasts;
   - its skill is ≥ 0;
   - promotions are not paused.
3. **Final fit.** The recipe is trained on the full window up to today. The model is registered in MLflow
   **whether promoted or not** (tag `status`), and becomes the champion if promoted.
4. **Concurrency.** Retraining takes 20–40 s, more than one simulated day at top speed. It runs in its own
   thread, while daily forecasts continue with the current champion.
5. **Manual rollback.** «Rimetti in uso» on the page, or `POST /api/models/{version}/promote`:
   - the `champion` alias moves to that version;
   - the rollback is recorded in `ml_runs`;
   - automatic promotions **pause for 7 data days**, so a retraining cannot override a human decision.
     Retrainings still run and are registered during the pause.

On the demo, the first two weekly retrainings took 23–24 s each and both promoted:
- v2: MAPE 6.40% → 6.17%;
- v3: MAPE 6.33% → 6.07%.

Daily forecasts had no gaps meanwhile.

## 4. Reading the Previsione page

Open http://localhost:8080/#previsione (tab **Previsione** in the header). The page reloads by itself on
every ML event.

| Panel | What it shows | What to look for |
|---|---|---|
| **Modello in uso** | champion version, why it was trained, last forecast. Badges: retraining in progress, promotions paused | `Registro dei modelli (MLflow) non raggiungibile`: forecasts are falling back to the benchmark |
| **Storia dei modelli** | every version, newest first: reason, outcome (`promosso` / `scartato`), its MAPE and the MAPE of the published forecasts it was compared with; rollback button | many rejected challengers in a row: the recipe no longer beats what is published, which is fine if performance is good |
| **Carico orario** | actual load, forecast and last week, 7/14/28 days. The dotted line marks *now*; grey areas mark hours published as fallback or with degraded inputs | after *now* only the forecast exists (tomorrow) |
| **Errore giornaliero** | daily MAPE of the forecast and of the benchmark | the orange line should stay below the dashed green one |
| **Skill mobile** | 28-day skill (solid) and 7-day skill (dashed) against 30% (acceptable) and 40% (target); ⚠ marks days with an alarm | the 7-day skill is noisy by nature; the 28-day one falling under 30% is what matters |
| **Monitoraggio** | latest value of every check against its threshold; list of alarms | see §6 for what each check means |
| **Dati dei grafici in tabella** | the chart data as tables | exact values, screen readers |

### The optional ground-truth view

The **«Confronta con i drift veri»** switch is **off by default**: the page shows what an operator would see
in production, where nobody knows the true drifts. When switched on (demo only), it adds:

- a coloured line where each true **load** drift starts: concept, temperature, weather forecast;
- next to each alarm, the drift it is attributed to (the most recently started load drift) or *falso
  allarme*;
- a panel with, per drift family, how many drifts were detected and the median delay.

Supply drifts (renewables) do not change the load: no alarm is expected for them.

The true drifts are **never** used by alarms, retraining or promotion. They are only used to judge the
monitoring after the fact.

![Ground-truth view switched on](img/forecast-page-truth.png)

## 5. Reading MLflow

Open http://localhost:5000. The UI has **no login**: fine on a laptop, not on a shared network.

**Experiments → `load-forecast-demo-<world_id>`** (one per demo world; `load-forecast-real` is reserved for
real data). Each run is one trained model:

| Field | First training | Retraining |
|---|---|---|
| Tag `reason` | `initial` | `weekly`, `page_hinkley` or `skill_28d` |
| Tag `status` | – | `promoted` or `rejected` |
| Tag `world_id` | the demo world | the demo world |
| Metrics | backfill scores: `mape`, `naive_mape`, `skill`, `mae_mw`, `peak_error`, `worst_day_mape`, `days`, `hours` | `challenger_mape`, `published_mape`, `naive_mape`, `challenger_skill`, `days_compared` |
| Params | XGBoost hyperparameters, `window_days`, `backfill_weeks` | XGBoost hyperparameters, `window_days`, `eval_weeks` |
| Artifacts | `model/`: the saved model and its metadata | same |

Useful moves:
- **Compare runs.** Tick two runs and press *Compare*.
- **See only rejected challengers.** Filter with `tags.status = "rejected"`.
- **Sort runs.** Sort by `challenger_mape` to rank the challengers.

**Models → `load-forecast-demo-<world_id>`** lists versions v1, v2, … The one in use carries the alias
**`champion`**. Promotions and rollbacks only move this alias, so nothing is ever deleted.

MLflow stores trainings only. The daily life of the model (scores, checks, alarms) is in Postgres. Read
it from the Previsione page or the API.

## 6. Monitoring checks

A value beyond its threshold sets `alert`. An **alarm** (`raised`) fires only when the condition
**starts**: no alert for the same check in the previous 7 days. A condition that lasts for weeks
therefore gives one alarm, not one per day.

| Check | Runs | Measures | Alarm when | Effect |
|---|---|---|---|---|
| `skill_28d` | each evaluated day (needs ≥ 14 days) | 28-day skill against the benchmark | < 30% | triggers a retraining |
| `page_hinkley` | each evaluated day | cumulative upward shift of the daily MAPE (tolerance 0.5 points). Resets after each alarm | statistic > 9 | triggers a retraining |
| `ks_temp_fc` | each live forecast | KS distance D between the last 7 days of forecast temperature anomalies and the champion's training window | D > 0.70 | informative |
| `ks_temp_err` | each live forecast | the same, on the error of the weather forecast | D > 0.50 | informative |
| `ks_load_rel_d1` | each live forecast | the same, on the load of D−1 relative to its level | D > 0.50 | informative |
| `input_quality` | each live forecast | hours published as fallback (the value); degraded inputs | any fallback hour, or degraded inputs | informative |

The KS checks compare **anomalies**: the value minus the mean of the same hour in the same period of the
year (±2 weeks), so a normal July afternoon is not an alarm. The threshold is on the statistic D, not on
the p-value, which with thousands of points flags irrelevant differences.

### How good the monitoring is

The thresholds were tuned by replaying 48 weeks on 3 seeds (1,008 simulated days) against the true
drifts (spec §16):

| Check | Expected drifts detected | Median delay | False alarms |
|---|---|---|---|
| Page-Hinkley | concept 7/12 | 3 days | 5 |
| Skill 28 days | concept 5/12 | 4 days | 4 |
| KS forecast temperature | covariate 4/11 | 6 days | 4 |
| KS weather forecast error | forecast 2/6 | 8 days | 1 |
| KS load of D−1 | concept 0/12 | – | 2 |

- **Page-Hinkley is the most useful check.** It catches half of the concept drifts within days, with fewer
  than two false alarms a year.
- **The KS signal is weak by nature here.** A simulated day deviates from its seasonal norm by about 3 °C,
  so only strong heat waves stand out. This is why KS alarms do not trigger retraining.
- **KS gaps in the ground-truth panel.** KS runs only at live forecasts, so drifts that started during the
  backfill show as not detected.

## 7. Runbook

| Situation | What to check | What to do |
|---|---|---|
| **A skill or Page-Hinkley alarm** | the skill chart and the error chart: is the model worse than usual, or the benchmark unusually good? | nothing, at first: a retraining starts automatically (after the 3-day cooldown). Then check in *Storia dei modelli* whether the challenger was promoted |
| **A KS alarm** | which input moved (temperature, weather-forecast error, load level) | informative: watch the skill over the next days. If performance drops, the skill and Page-Hinkley checks take over |
| **`input_quality` alarm / grey areas on the chart** | the data feed: late, missing or stuck hours | the forecast already fell back for those hours; fix the feed |
| **A promoted model performs worse** | the daily error since the promotion | roll back with «Rimetti in uso» on the previous version. Automatic promotions pause for 7 data days |
| **«MLflow non raggiungibile» / all hours fallback** | `docker compose ps mlflow`, http://localhost:5000/health | restart MLflow (`docker compose restart mlflow`). The next forecast uses the champion again; a first training that failed is retried after a minute. Forecasts already published stay as they are |
| **Retraining seems stuck** | badge *Riaddestramento in corso*, `ml_runs` rows of kind `retraining` | a retraining takes under a minute. A failed one is recorded with its error, and the next is attempted when due |
| **Retune the thresholds** | – | `cd backend && python scripts/monitoring_report.py --seeds 42 7 123 --cache ../../monitoring-cache`, then set the `ML_*` variables (§8) |
| **Turn the ML off** | – | `ML_ENABLED=false` and restart the backend: the dashboard keeps working, the ML endpoints answer `409` |
| **Offline experiments** | – | `docker compose exec backend python -m app.ml.cli backtest --weeks 8`, or `scripts/forecast_report.py` across seeds |

Useful queries in `psql` (`docker compose exec db psql -U energy -d energy`), on the demo schema:

```sql
SET search_path TO demo;
-- the latest ML jobs
SELECT id, kind, status, model_version, started_at, details->>'decision' AS decision
FROM ml_runs ORDER BY started_at DESC LIMIT 10;
-- the alarms
SELECT day, name, value, threshold FROM ml_checks WHERE raised ORDER BY day DESC;
```

## 8. Configuration

All settings are environment variables (see `.env.example`), read by `app/core/config.py`.

| Variable | Default | Meaning |
|---|---|---|
| `ML_ENABLED` | `true` | turns the forecast on or off |
| `MLFLOW_TRACKING_URI` | set by Docker Compose | MLflow server; empty = in-memory registry, lost at restart |
| `ML_DECISION_HOUR` | `10` | local hour of the daily forecast of D+1 |
| `ML_TRAIN_WINDOW_DAYS` | `730` | sliding training window |
| `ML_BACKFILL_WEEKS` | `8` | forecast history rebuilt by the first training |
| `ML_SKILL_ALERT` | `0.30` | alarm when the 28-day skill falls below |
| `ML_PH_DELTA` / `ML_PH_THRESHOLD` | `0.5` / `9` | Page-Hinkley tolerance and alarm level |
| `ML_ALERT_QUIET_DAYS` | `7` | an ongoing condition is not raised again within this period |
| `ML_RETRAIN_EVERY_DAYS` | `7` | scheduled retraining |
| `ML_RETRAIN_COOLDOWN_DAYS` | `3` | minimum gap between a training and a retraining on alarm |
| `ML_EVAL_WEEKS` | `4` | weeks of the challenger evaluation |
| `ML_ROLLBACK_PAUSE_DAYS` | `7` | pause of automatic promotions after a manual rollback |

The KS thresholds are defaults of `MonitoringConfig` in `app/ml/monitoring.py`.

## 9. Reusing the ML stack in another domain

Take a company forecasting, say, daily insurance claims per branch, instead of hourly load. Most of the
stack carries over:

| Changes | Stays the same |
|---|---|
| Input reading (`app/ml/data.py`) and its SQL | model registry and MLflow integration (`app/ml/registry.py`) |
| Features (`app/ml/features.py`) and the target | walk-forward backtest and challenger evaluation (`app/ml/backtest.py`, `forecasting.py`) |
| Data quality rules (`app/ml/quality.py`) | promotion decision, rollback and pause (`promotion_decision`, `services/retraining.py`) |
| The benchmark (e.g. same day last year) | metrics and skill (`app/ml/metrics.py`) |
| Decision time and horizon (settings) | monitoring: skill, Page-Hinkley, KS on a configurable list of inputs |
| The labels of the page | job tracking (`ml_runs`), API, WebSocket events, the Previsione page layout |

**What is specific to the demo.** The ground-truth verification (`app/ml/detection.py` and the optional
view) exists only because the simulator knows its true drifts. In production there is no ground truth,
and the monitoring stands on its own.

The general adaptation of the whole project (sources, ingestion, schema, KPIs) will be covered in the
README.
