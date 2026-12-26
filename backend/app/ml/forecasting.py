"""Production steps of the day-ahead forecast (spec 0002, §5.1, §7.1, §7.3).

Pure functions on `ForecastInputs`: when to decide, which data to read, and the rows to store
in `load_forecasts`. Reading and writing the database, the registry and the scheduling are
the job of the caller (`app.services.forecast`).

Rows stored for each target hour:

- the published forecast: the model (`model` = registered version, kind `live`; or
  `backfill` for the initial history), or, where the model cannot predict, the benchmark
  (`model` = "naive", kind `fallback`);
- the benchmark (`model` = "naive", kind `benchmark`) when the model was published, so that
  every hour has the same reference for the comparison.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from app.domain.calendar_it import LOCAL_TZ
from app.ml.backtest import BacktestConfig, BacktestResult, training_rows, walk_forward
from app.ml.data import ForecastInputs
from app.ml.features import DECISION_HOUR, build_features, decision_time, local_midnight
from app.ml.metrics import Scores, score
from app.ml.model import LoadForecaster, ModelConfig, zone_weights
from app.ml.monitoring import daily_scores
from app.ml.quality import QualityRules

LIVE = "live"
BACKFILL = "backfill"
BENCHMARK = "benchmark"
FALLBACK = "fallback"
NAIVE_MODEL = "naive"
BACKFILL_MODEL = "backfill"  # the weekly models of the backfill are not registered

# Days of load before the decision day needed by the features: 7-day level, lag of 6 days,
# benchmark of the previous week, imputation from up to two weeks earlier, spike check.
LIVE_HISTORY_DAYS = 35

COLUMNS = ["issued_at", "ts", "model", "forecast_mw", "kind", "degraded", "quality_notes"]


def latest_decision_day(now: datetime, decision_hour: int = DECISION_HOUR) -> date:
    """The last day whose decision time is not after `now`."""
    today = pd.Timestamp(now).tz_convert(LOCAL_TZ).date()
    if decision_time(today, decision_hour) <= pd.Timestamp(now):
        return today
    return today - timedelta(days=1)


def live_window(day: date) -> tuple[datetime, datetime]:
    """Data to read for the decision of `day`: history for the features, weather of D+1."""
    start = local_midnight(day - timedelta(days=LIVE_HISTORY_DAYS))
    end = local_midnight(day + timedelta(days=2))
    return start.to_pydatetime(), end.to_pydatetime()


def training_window(day: date, train_days: int, weeks: int) -> tuple[datetime, datetime]:
    """Data to read to backfill the `weeks` weeks before `day` with `train_days` windows."""
    start = local_midnight(day - timedelta(days=train_days + 7 * weeks + LIVE_HISTORY_DAYS))
    end = local_midnight(day + timedelta(days=1))
    return start.to_pydatetime(), end.to_pydatetime()


def _quality_note(imputed: int) -> str | None:
    return f"{imputed} ore di carico di D-1 stimate" if imputed else None


def publication(rows: pd.DataFrame, *, model: str, kind: str) -> pd.DataFrame:
    """Rows of `load_forecasts` from feature rows with a `forecast` column (NaN = the model
    could not predict that hour)."""
    if rows.empty:
        return pd.DataFrame(columns=COLUMNS)
    forecast = rows["forecast"].to_numpy(dtype=float)
    naive = rows["naive"].to_numpy(dtype=float)
    has_model = np.isfinite(forecast)
    issued = pd.DatetimeIndex(rows["decision_ts"])
    ts = pd.DatetimeIndex(rows["ts"])
    notes = [_quality_note(int(n)) for n in rows["imputed_d1"]]
    published = pd.DataFrame(
        {
            "issued_at": issued,
            "ts": ts,
            "model": np.where(has_model, model, NAIVE_MODEL),
            "forecast_mw": np.where(has_model, forecast, naive),
            "kind": np.where(has_model, kind, FALLBACK),
            "degraded": rows["degraded"].to_numpy(dtype=bool),
            "quality_notes": notes,
        }
    )
    benchmark = pd.DataFrame(
        {
            "issued_at": issued[has_model],
            "ts": ts[has_model],
            "model": NAIVE_MODEL,
            "forecast_mw": naive[has_model],
            "kind": BENCHMARK,
            "degraded": False,
            "quality_notes": None,
        }
    )
    out = pd.concat([published, benchmark], ignore_index=True)
    out["forecast_mw"] = out["forecast_mw"].astype(object).where(out["forecast_mw"].notna(), None)
    return out[COLUMNS]


def issue_forecast(
    inputs: ForecastInputs,
    day: date,
    model: LoadForecaster | None,
    model_label: str,
    *,
    kind: str = LIVE,
    rules: QualityRules | None = None,
    decision_hour: int = DECISION_HOUR,
) -> pd.DataFrame:
    """Rows to store for the decision of `day` (all the hours of day+1).

    Without a model the benchmark is published for every hour, marked as fallback.
    """
    rows = build_features(inputs, [day], impute=True, rules=rules, decision_hour=decision_hour)
    if rows.empty:
        return pd.DataFrame(columns=COLUMNS)
    forecast = model.predict(rows) if model is not None else np.full(len(rows), np.nan)
    return publication(rows.assign(forecast=forecast), model=model_label, kind=kind)


@dataclass
class Backfill:
    forecasts: pd.DataFrame  # rows of load_forecasts
    result: BacktestResult
    scores: Scores
    model: LoadForecaster  # model of the last week: the candidate first champion


def backfill(
    inputs: ForecastInputs,
    last_day: date,
    *,
    weeks: int,
    train_days: int,
    model: ModelConfig | None = None,
    rules: QualityRules | None = None,
    on_fold: Callable[[int, int], None] | None = None,
) -> Backfill:
    """Honest initial history (spec 0002, §7.3): walk-forward on the `weeks` weeks ending at
    `last_day`, one model per week trained only on earlier data."""
    config = BacktestConfig(
        weeks=weeks,
        train_days=train_days,
        model=model or ModelConfig(),
        rules=rules or QualityRules(),
    )
    result = walk_forward(inputs, config, last_day=last_day, on_fold=on_fold)
    if result.last_model is None:
        raise ValueError("No backfill week")
    forecasts = publication(result.predictions, model=BACKFILL_MODEL, kind=BACKFILL)
    return Backfill(forecasts, result, score(result.predictions), result.last_model)


# ---- retraining: challenger against champion (spec 0002, §7.2) ----------------------------


@dataclass
class Challenge:
    result: BacktestResult  # walk-forward of the recipe on the last weeks
    daily: pd.DataFrame  # its daily scores (as published: benchmark where it cannot predict)
    model: LoadForecaster  # the recipe trained on the full window up to the decision day


def challenge(
    inputs: ForecastInputs,
    day: date,
    *,
    weeks: int,
    train_days: int,
    model: ModelConfig | None = None,
    rules: QualityRules | None = None,
    on_fold: Callable[[int, int], None] | None = None,
) -> Challenge:
    """Evaluate the recipe honestly on the `weeks` weeks before `day` (one model per week,
    trained only on earlier data), then train it on the `train_days` known at `day`."""
    config = BacktestConfig(
        weeks=weeks,
        train_days=train_days,
        model=model or ModelConfig(),
        rules=rules or QualityRules(),
    )
    result = walk_forward(inputs, config, last_day=day - timedelta(days=1), on_fold=on_fold)
    if result.training is None:
        raise ValueError("No training rows")
    rows = training_rows(result.training, day, train_days)
    weights = zone_weights(
        inputs.zone_load, local_midnight(day - timedelta(days=train_days)), local_midnight(day)
    )
    final = LoadForecaster.fit(rows, weights, config.model)
    predictions = result.predictions
    daily = daily_scores(predictions.assign(forecast=predictions["published"]))
    return Challenge(result, daily, final)


@dataclass(frozen=True)
class Decision:
    promote: bool
    reason: str
    days: int  # days compared
    challenger_mape: float | None
    champion_mape: float | None
    naive_mape: float | None
    challenger_skill: float | None


def promotion_decision(
    challenger: pd.DataFrame, published: pd.DataFrame, *, paused: bool, min_days: int = 7
) -> Decision:
    """Promote if the challenger beats what was really published on the same evaluated days
    (MAPE) and the benchmark (skill >= 0).

    `challenger`: its daily scores; `published`: the evaluated days (`ml_daily_scores`), whose
    `naive_mape` is the benchmark of both.
    """
    days = set(challenger["target_day"]) & set(published["target_day"])
    ch = challenger[challenger["target_day"].isin(days)]
    pub = published[published["target_day"].isin(days)]
    if len(days) < min_days:
        return Decision(False, f"solo {len(days)} giorni confrontabili", len(days), *(None,) * 4)
    ch_mape, pub_mape = float(ch["mape"].mean()), float(pub["mape"].mean())
    naive = float(pub["naive_mape"].mean())
    skill = 1.0 - ch_mape / naive if naive > 0 else float("nan")
    values = (len(days), ch_mape, pub_mape, naive, skill)
    if paused:
        return Decision(False, "promozioni sospese dopo un rollback manuale", *values)
    if not ch_mape < pub_mape:
        return Decision(False, "il challenger non migliora le previsioni pubblicate", *values)
    if not skill >= 0:
        return Decision(False, "il challenger non batte la settimana precedente", *values)
    return Decision(True, f"MAPE da {pub_mape:.2f}% a {ch_mape:.2f}%", *values)
