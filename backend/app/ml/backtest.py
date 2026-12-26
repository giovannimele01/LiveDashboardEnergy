"""Walk-forward backtest with weekly refits (spec 0002, §7.2, §7.3, §10).

The test period is split into blocks of `refit_days` decision days. For each block a model
is trained only on rows whose target day ends before the block starts (that is: data known
at the first decision of the block), on a sliding window of `train_days`, and predicts the
block day by day, with features imputed as in production. The same procedure validates a
challenger, rebuilds the initial forecast history (backfill) and measures the model offline.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.ml.data import ForecastInputs
from app.ml.features import build_features, decision_days, local_midnight
from app.ml.model import LoadForecaster, ModelConfig, zone_weights
from app.ml.profiles import local_keys
from app.ml.quality import QualityRules


@dataclass(frozen=True)
class BacktestConfig:
    weeks: int = 48
    train_days: int = 730
    refit_days: int = 7
    model: ModelConfig = field(default_factory=ModelConfig)
    rules: QualityRules = field(default_factory=QualityRules)


@dataclass(frozen=True)
class Fold:
    first_day: date  # first decision day of the block
    last_day: date
    trained_on: tuple[date, date]  # first and last target day of the training rows
    train_rows: int


@dataclass
class BacktestResult:
    predictions: pd.DataFrame  # one row per target hour: features, y, naive, forecast
    folds: list[Fold]
    last_model: LoadForecaster | None = None  # model of the last block (the most recent)
    training: pd.DataFrame | None = None  # training rows of every block (not imputed)


def last_decision_day(inputs: ForecastInputs) -> date:
    """Latest decision day whose target day is fully covered by the load data."""
    dates, _ = local_keys(pd.DatetimeIndex(inputs.load.dropna().index))
    last_complete = dates.max() - pd.Timedelta(days=1)  # the last date may be partial
    return (last_complete - pd.Timedelta(days=1)).date()


def first_decision_day(inputs: ForecastInputs) -> date:
    dates, _ = local_keys(pd.DatetimeIndex(inputs.load.dropna().index))
    return (dates.min() + pd.Timedelta(days=15)).date()  # 14 days of lags + a full first day


def training_rows(rows: pd.DataFrame, block_start: date, train_days: int) -> pd.DataFrame:
    """Rows whose target day is in [block_start - train_days, block_start - 1].

    The target day of decision d is d+1; the first decision of the block (block_start) only
    knows the load up to the end of block_start - 1.
    """
    target_day = pd.DatetimeIndex(rows["decision_day"]) + pd.Timedelta(days=1)
    first = pd.Timestamp(block_start - timedelta(days=train_days))
    last = pd.Timestamp(block_start - timedelta(days=1))
    return rows[(target_day >= first) & (target_day <= last)]


def walk_forward(
    inputs: ForecastInputs,
    config: BacktestConfig | None = None,
    last_day: date | None = None,
    on_fold: Callable[[int, int], None] | None = None,
) -> BacktestResult:
    """Predict the `config.weeks` weeks of decision days ending at `last_day`.

    `on_fold(done, total)` is called after each block (progress of long runs).
    """
    config = config or BacktestConfig()
    last_day = last_day or last_decision_day(inputs)
    first_test = last_day - timedelta(days=7 * config.weeks - 1)
    first_train = max(first_decision_day(inputs), first_test - timedelta(days=config.train_days))
    # Training rows without imputation, test rows imputed as in production.
    train_all = build_features(
        inputs, decision_days(first_train, last_day), impute=False, rules=config.rules
    )
    test_days = decision_days(first_test, last_day)
    test_all = build_features(inputs, test_days, impute=True, rules=config.rules)

    predictions, folds = [], []
    model: LoadForecaster | None = None
    starts = range(0, len(test_days), config.refit_days)
    for start in starts:
        block = test_days[start : start + config.refit_days]
        train = training_rows(train_all, block[0], config.train_days)
        weights = zone_weights(
            inputs.zone_load,
            local_midnight(block[0] - timedelta(days=config.train_days)),
            local_midnight(block[0]),
        )
        model = LoadForecaster.fit(train, weights, config.model)
        decision = pd.DatetimeIndex(test_all["decision_day"])
        rows = test_all[
            (decision >= pd.Timestamp(block[0])) & (decision <= pd.Timestamp(block[-1]))
        ]
        predictions.append(rows.assign(forecast=model.predict(rows)))
        folds.append(Fold(block[0], block[-1], model.trained_on, model.n_rows))
        if on_fold:
            on_fold(len(folds), len(starts))
    result = pd.concat(predictions, ignore_index=True)
    # Production fallback: where the model cannot predict, the benchmark is published.
    result["fallback"] = np.isnan(result["forecast"].to_numpy(dtype=float))
    result["published"] = result["forecast"].fillna(result["naive"])
    return BacktestResult(result, folds, model, train_all)
