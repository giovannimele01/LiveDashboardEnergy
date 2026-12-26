from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.ml.backtest import BacktestConfig, training_rows, walk_forward
from app.ml.features import build_features, decision_days
from app.ml.metrics import score
from app.ml.model import DEFAULT_PARAMS, LoadForecaster, ModelConfig, design, usable, zone_weights
from tests.ml.synthetic import ZONES, synthetic_inputs

INPUTS = synthetic_inputs(date(2026, 1, 5), 120)
FAST = ModelConfig(rounds=60, params={**DEFAULT_PARAMS, "eta": 0.2})


def test_zone_weights_are_load_shares():
    weights = zone_weights(INPUTS.zone_load, INPUTS.zone_load.index[0], INPUTS.zone_load.index[-1])
    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["NORD"] / weights["SUD"] == pytest.approx(ZONES["NORD"] / ZONES["SUD"], rel=0.05)


def test_design_uses_relative_load_and_weighted_temperature():
    rows = build_features(INPUTS, [date(2026, 3, 10)], impute=False)
    x = design(rows, {"NORD": 0.75, "SUD": 0.25}, ModelConfig(level="week"))
    np.testing.assert_allclose(x["lag48"], rows["lag48"] / rows["level_week"])
    np.testing.assert_allclose(x["temp"], 0.75 * rows["temp_NORD"] + 0.25 * rows["temp_SUD"])
    raw = design(rows, {"NORD": 1.0}, ModelConfig(target="raw"))
    np.testing.assert_allclose(raw["lag48"], rows["lag48"])


def test_rows_without_inputs_are_not_usable():
    rows = build_features(INPUTS, [date(2026, 3, 10)], impute=False)
    assert usable(rows).all()
    rows.loc[3, "temp_SUD"] = np.nan
    rows.loc[5, "lag168"] = np.nan
    assert list(np.flatnonzero(~usable(rows))) == [3, 5]


def test_forecaster_beats_the_benchmark_on_regular_data():
    days = decision_days(date(2026, 1, 20), date(2026, 4, 20))
    rows = build_features(INPUTS, days, impute=False)
    train = rows[pd.DatetimeIndex(rows["decision_day"]) < pd.Timestamp("2026-04-01")]
    test = rows[pd.DatetimeIndex(rows["decision_day"]) >= pd.Timestamp("2026-04-01")]
    model = LoadForecaster.fit(train, {"NORD": 0.7, "SUD": 0.3}, FAST)
    scores = score(test.assign(forecast=model.predict(test)))
    assert scores.days == 20 and scores.skill > 0.3
    assert model.trained_on[1] < date(2026, 4, 2)


def test_prediction_is_nan_where_inputs_are_missing():
    rows = build_features(INPUTS, decision_days(date(2026, 2, 1), date(2026, 2, 20)), impute=False)
    model = LoadForecaster.fit(rows, {"NORD": 0.7, "SUD": 0.3}, FAST)
    rows.loc[0, "temp_NORD"] = np.nan
    predicted = model.predict(rows)
    assert np.isnan(predicted[0]) and np.isfinite(predicted[1:]).all()


def test_training_rows_end_before_the_block():
    rows = build_features(INPUTS, decision_days(date(2026, 2, 1), date(2026, 3, 31)), impute=False)
    train = training_rows(rows, date(2026, 3, 10), train_days=14)
    target_days = (pd.DatetimeIndex(train["decision_day"]) + pd.Timedelta(days=1)).date
    assert min(target_days) == date(2026, 2, 24) and max(target_days) == date(2026, 3, 9)


def test_walk_forward_trains_each_block_only_on_the_past():
    config = BacktestConfig(weeks=3, train_days=60, model=FAST)
    result = walk_forward(INPUTS, config)
    assert len(result.folds) == 3
    for fold in result.folds:
        assert fold.trained_on[1] < fold.first_day  # last target day known at the block start
        assert fold.trained_on[0] >= fold.first_day - timedelta(days=60)
    p = result.predictions
    assert p["decision_day"].nunique() == 21
    assert not p["fallback"].any()
    assert score(p).skill > 0
