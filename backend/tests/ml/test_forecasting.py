from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app.ml.features import build_features, decision_days, decision_time
from app.ml.forecasting import (
    BACKFILL,
    BENCHMARK,
    FALLBACK,
    LIVE,
    NAIVE_MODEL,
    backfill,
    challenge,
    issue_forecast,
    latest_decision_day,
    promotion_decision,
    publication,
)
from app.ml.model import DEFAULT_PARAMS, LoadForecaster, ModelConfig
from tests.ml.synthetic import synthetic_inputs

INPUTS = synthetic_inputs(date(2026, 1, 5), 120)
FAST = ModelConfig(rounds=30, params={**DEFAULT_PARAMS, "eta": 0.3})
WEIGHTS = {"NORD": 0.7, "SUD": 0.3}


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 3, 10, 8, 59, tzinfo=UTC), date(2026, 3, 9)),  # 09:59 in Rome (CET)
        (datetime(2026, 3, 10, 9, 0, tzinfo=UTC), date(2026, 3, 10)),  # 10:00 sharp
        (datetime(2026, 7, 10, 8, 30, tzinfo=UTC), date(2026, 7, 10)),  # 10:30 (CEST)
        (datetime(2026, 7, 9, 23, 30, tzinfo=UTC), date(2026, 7, 9)),  # 01:30 of the 10th
    ],
)
def test_latest_decision_day_follows_local_time(now, expected):
    assert latest_decision_day(now) == expected


def test_publication_adds_benchmark_and_falls_back_hour_by_hour():
    rows = build_features(INPUTS, [date(2026, 3, 10)], impute=True)
    forecast = np.full(len(rows), 50_000.0)
    forecast[:3] = np.nan  # the model could not predict these hours
    out = publication(rows.assign(forecast=forecast), model="7", kind=LIVE)

    published = out[out["kind"] != BENCHMARK]
    assert len(published) == 24
    assert (published["kind"] == FALLBACK).sum() == 3
    assert set(published.loc[published["kind"] == FALLBACK, "model"]) == {NAIVE_MODEL}
    assert set(published.loc[published["kind"] == LIVE, "model"]) == {"7"}
    np.testing.assert_allclose(
        published.loc[published["kind"] == FALLBACK, "forecast_mw"].astype(float),
        rows["naive"][:3],
    )
    benchmark = out[out["kind"] == BENCHMARK]
    assert len(benchmark) == 21  # the fallback hours already publish the benchmark
    assert (out["issued_at"] == decision_time(date(2026, 3, 10))).all()


def test_degraded_rows_carry_a_note():
    rows = build_features(INPUTS, [date(2026, 3, 10)], impute=True)
    rows["imputed_d1"], rows["degraded"] = 8, True
    out = publication(rows.assign(forecast=1.0), model="1", kind=LIVE)
    live = out[out["kind"] == LIVE]
    assert live["degraded"].all() and live["quality_notes"].str.contains("8 ore").all()
    assert not out[out["kind"] == BENCHMARK]["degraded"].any()


def test_issue_forecast_with_and_without_a_model():
    days = decision_days(date(2026, 1, 20), date(2026, 3, 1))
    model = LoadForecaster.fit(build_features(INPUTS, days, impute=False), WEIGHTS, FAST)
    day = date(2026, 3, 28)  # D+1 is the day of the change to summer time: 23 hours
    with_model = issue_forecast(INPUTS, day, model, "3")
    assert (with_model["kind"] == LIVE).sum() == 23
    assert (with_model["kind"] == BENCHMARK).sum() == 23
    assert with_model["forecast_mw"].notna().all()

    without = issue_forecast(INPUTS, day, None, "none")
    assert set(without["kind"]) == {FALLBACK} and len(without) == 23


def test_backfill_is_walk_forward_on_the_last_weeks():
    folds: list[tuple[int, int]] = []
    result = backfill(
        INPUTS,
        date(2026, 4, 19),
        weeks=2,
        train_days=60,
        model=FAST,
        on_fold=lambda done, total: folds.append((done, total)),
    )
    assert folds == [(1, 2), (2, 2)]
    issued = pd.DatetimeIndex(result.forecasts["issued_at"])
    assert issued.min() == decision_time(date(2026, 4, 6))
    assert issued.max() == decision_time(date(2026, 4, 19))
    assert set(result.forecasts["kind"]) <= {BACKFILL, BENCHMARK, FALLBACK}
    # The candidate champion is the model of the last week, trained only on earlier days.
    assert result.model.trained_on[1] < date(2026, 4, 13) + timedelta(days=1)
    assert result.scores.days == 14 and result.scores.skill > 0


def _daily(mapes: list[float], naive: float = 6.0, start: date = date(2026, 4, 1)) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "target_day": [start + timedelta(days=i) for i in range(len(mapes))],
            "mape": mapes,
            "naive_mape": naive,
        }
    )


def test_promotion_needs_a_better_mape_and_a_positive_skill():
    published = _daily([4.0] * 10)
    better = promotion_decision(_daily([3.0] * 10), published, paused=False)
    assert better.promote and better.days == 10
    assert better.challenger_skill == pytest.approx(0.5)

    worse = promotion_decision(_daily([4.5] * 10), published, paused=False)
    assert not worse.promote and "non migliora" in worse.reason

    bad_period = _daily([9.0] * 10)  # published forecasts were even worse than the benchmark
    no_skill = promotion_decision(_daily([7.0] * 10), bad_period, paused=False)
    assert not no_skill.promote and "settimana precedente" in no_skill.reason

    paused = promotion_decision(_daily([3.0] * 10), published, paused=True)
    assert not paused.promote and "sospese" in paused.reason

    few = promotion_decision(_daily([3.0] * 3), published, paused=False)
    assert not few.promote and few.days == 3


def test_challenger_is_compared_on_common_days_only():
    published = _daily([4.0] * 5, start=date(2026, 4, 1))
    challenger = _daily([3.0] * 10, start=date(2026, 4, 3))
    decision = promotion_decision(challenger, published, paused=False, min_days=3)
    assert decision.days == 3 and decision.champion_mape == pytest.approx(4.0)


def test_challenge_evaluates_the_last_weeks_and_trains_up_to_the_day():
    result = challenge(INPUTS, date(2026, 4, 20), weeks=2, train_days=60, model=FAST)
    assert len(result.result.folds) == 2
    assert result.daily["target_day"].min() == date(2026, 4, 7)
    assert result.daily["target_day"].max() == date(2026, 4, 20)
    # The final model knows every target day before the decision day, not just the folds'.
    assert result.model.trained_on[1] == date(2026, 4, 19)
