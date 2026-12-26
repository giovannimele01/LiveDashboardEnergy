from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.ml.features import build_features, decision_time, local_midnight, target_hours
from tests.ml.synthetic import synthetic_inputs

INPUTS = synthetic_inputs(date(2026, 1, 5), 120)
FEATURES = [
    "hour",
    "dow",
    "day_type",
    "day_type_d1",
    "lag48",
    "lag168",
    "d1_mean",
    "d1_max",
    "level_week",
    "naive",
    "temp_NORD",
    "temp24_SUD",
    "tmax_NORD",
    "tobs_d1_SUD",
]


def _value_at(day: date, local_hour: int) -> float:
    ts = local_midnight(day) + pd.Timedelta(hours=local_hour)
    return float(INPUTS.load[ts])


@pytest.mark.parametrize(
    ("decision", "n_hours"),
    [(date(2026, 2, 10), 24), (date(2026, 3, 28), 23), (date(2026, 10, 24), 25)],
)
def test_one_row_per_local_hour_of_the_next_day(decision, n_hours):
    inputs = synthetic_inputs(date(2026, 1, 5), 300)
    rows = build_features(inputs, [decision], impute=True)
    assert len(rows) == n_hours
    assert pd.DatetimeIndex(rows["ts"]).equals(target_hours(decision + timedelta(days=1)))


def test_load_lags_at_the_same_local_hour():
    decision = date(2026, 2, 10)
    rows = build_features(INPUTS, [decision], impute=False)
    row = rows[rows["hour"] == 18].iloc[0]
    assert row["lag48"] == pytest.approx(_value_at(decision - timedelta(days=1), 18))
    assert row["lag168"] == pytest.approx(_value_at(decision - timedelta(days=6), 18))
    # The benchmark: same hour one week before the target day.
    assert row["naive"] == pytest.approx(_value_at(decision - timedelta(days=6), 18))
    assert row["y"] == pytest.approx(_value_at(decision + timedelta(days=1), 18))


def _known_at(day: date):
    """Inputs as they were at the decision: nothing published later is visible."""
    decision = decision_time(day)
    load = INPUTS.load[INPUTS.load.index < decision]
    obs = INPUTS.weather_obs[INPUTS.weather_obs.index + pd.Timedelta(hours=1) <= decision]
    fc = INPUTS.weather_fc[INPUTS.weather_fc["available_at"] <= decision]
    return replace(INPUTS, load=load, weather_obs=obs, weather_fc=fc)


@pytest.mark.parametrize("impute", [False, True])
def test_no_leakage_features_only_use_what_was_known_at_the_decision(impute):
    day = date(2026, 3, 10)
    full = build_features(INPUTS, [day], impute=impute)
    known = build_features(_known_at(day), [day], impute=impute)
    pd.testing.assert_frame_equal(full[FEATURES], known[FEATURES])


def test_no_leakage_load_after_the_cutoff_is_ignored():
    day = date(2026, 3, 10)
    tampered = INPUTS.load.copy()
    # The day D itself. The quality check of 23:00 of D-1 may look at 00:00 of D (published
    # before the decision): everything after that must be ignored.
    tampered[tampered.index > local_midnight(day)] *= 3.0
    tampered_fc = INPUTS.weather_fc.copy()
    late = tampered_fc["available_at"] > decision_time(day)
    tampered_fc.loc[late, "temperature_c"] += 10.0
    rows = build_features(INPUTS, [day], impute=False)
    other = build_features(
        replace(INPUTS, load=tampered, weather_fc=tampered_fc), [day], impute=False
    )
    pd.testing.assert_frame_equal(rows[FEATURES], other[FEATURES])


def test_temperature_comes_from_the_latest_forecast_available():
    day = date(2026, 3, 10)
    rows = build_features(INPUTS, [day], impute=False)
    # At 10:00 local (09:00 UTC) the latest run available is the one issued at 00 UTC.
    run = pd.Timestamp(day.isoformat(), tz="UTC")
    fc = INPUTS.weather_fc
    expected = fc[(fc["issued_at"] == run) & (fc["zone"] == "NORD")].set_index("ts")
    expected_temp = expected["temperature_c"].reindex(pd.DatetimeIndex(rows["ts"]))
    np.testing.assert_allclose(rows["temp_NORD"], expected_temp)


def test_missing_inputs_are_imputed_only_in_production():
    day = date(2026, 3, 10)
    d1 = local_midnight(day - timedelta(days=1))
    holes = (INPUTS.load.index >= d1 + pd.Timedelta(hours=8)) & (
        INPUTS.load.index < d1 + pd.Timedelta(hours=16)
    )
    inputs = replace(INPUTS, load=INPUTS.load[~holes])
    training = build_features(inputs, [day], impute=False)
    production = build_features(inputs, [day], impute=True)
    assert training["lag48"].isna().sum() == 8
    assert production["lag48"].notna().all()
    assert (production["imputed_d1"] == 8).all() and production["degraded"].all()
    assert not build_features(INPUTS, [day], impute=True)["degraded"].any()
