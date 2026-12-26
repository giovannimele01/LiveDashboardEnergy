from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.ml.features import build_features
from app.ml.monitoring import (
    KS_FEATURES,
    daily_scores,
    drift_frame,
    ks_statistic,
    ks_values,
    page_hinkley,
    raised_alarms,
    rolling,
)
from tests.ml.synthetic import synthetic_inputs


def test_ks_statistic():
    rng = np.random.default_rng(0)
    a = rng.normal(size=2000)
    assert ks_statistic(a, a) == 0.0
    assert ks_statistic(a, a + 100) == 1.0
    assert ks_statistic(a, rng.normal(size=2000)) < 0.06
    assert ks_statistic(a, rng.normal(loc=1.0, size=2000)) == pytest.approx(0.38, abs=0.05)
    assert np.isnan(ks_statistic(a, np.array([np.nan])))


def test_page_hinkley_detects_a_step_and_starts_again():
    rng = np.random.default_rng(1)
    calm = list(3.5 + rng.normal(scale=0.5, size=60))
    assert page_hinkley(calm, delta=0.5, threshold=9).alarms == []

    step = calm + list(7.0 + rng.normal(scale=0.5, size=20))
    ph = page_hinkley(step, delta=0.5, threshold=9)
    assert ph.alarms and 60 <= ph.alarms[0] <= 64  # a few days after the step
    # After the alarm the new level is the reference: no alarm every day.
    assert len(ph.alarms) <= 2
    assert len(ph.statistic) == len(step)


def test_page_hinkley_skips_missing_days():
    ph = page_hinkley([3.0, float("nan"), 3.0], delta=0.5, threshold=9)
    assert ph.statistic[1] == ph.statistic[0] and ph.alarms == []


def test_an_ongoing_condition_raises_one_alarm():
    days = [date(2026, 1, d) for d in (1, 2, 3, 10, 20, 21)]
    assert raised_alarms(days, quiet_days=7) == [date(2026, 1, 1), date(2026, 1, 20)]


def test_daily_scores_and_rolling_skill():
    ts = pd.date_range("2026-03-01", periods=72, freq="h", tz="Europe/Rome").tz_convert("UTC")
    y = np.full(72, 100.0)
    frame = pd.DataFrame({"ts": ts, "y": y, "forecast": y * 1.02, "naive": y * 1.04})
    scores = daily_scores(frame)
    assert list(scores["target_day"]) == [date(2026, 3, d) for d in (1, 2, 3)]
    assert scores["mape"].tolist() == pytest.approx([2.0] * 3)
    assert scores["skill"].tolist() == pytest.approx([0.5] * 3)

    roll = rolling(scores, date(2026, 3, 3), 2)
    assert roll.days == 2 and roll.skill == pytest.approx(0.5)
    assert rolling(scores, date(2026, 4, 1), 7).days == 0


def _frame(days: int, start: str, shift: float = 0.0, seed: int = 0) -> pd.DataFrame:
    """Hourly inputs with a yearly and a daily cycle, day-to-day weather, optional shift."""
    rng = np.random.default_rng(seed)
    ts = pd.date_range(start, periods=24 * days, freq="h", tz="UTC")
    doy, hour = ts.day_of_year.to_numpy(), ts.hour.to_numpy()
    weather = np.repeat(rng.normal(scale=2.0, size=days), 24)
    temp = 15 - 10 * np.cos(2 * np.pi * doy / 365) + 5 * np.sin(2 * np.pi * hour / 24)
    return pd.DataFrame(
        {
            "ts": ts,
            "temp_fc": temp + weather + shift,
            "load_rel_d1": 1 + rng.normal(scale=0.02, size=len(ts)),
            "temp_err": rng.normal(scale=1.0, size=len(ts)),
        }
    )


def test_ks_ignores_the_seasons_but_sees_a_heat_wave():
    reference = _frame(730, "2024-07-01")
    july = _frame(7, "2026-07-10", seed=5)
    heat_wave = _frame(7, "2026-07-10", shift=8.0, seed=5)
    normal = ks_values(reference, july)
    hot = ks_values(reference, heat_wave)
    assert set(normal) == {f"ks_{name}" for name in KS_FEATURES}
    assert normal["ks_temp_fc"] < 0.5  # an ordinary July is not an anomaly
    assert hot["ks_temp_fc"] > 0.8
    assert hot["ks_load_rel_d1"] == pytest.approx(normal["ks_load_rel_d1"])


def test_drift_frame_weighs_zones_and_measures_the_weather_error():
    inputs = synthetic_inputs(date(2026, 1, 5), 60)
    rows = build_features(inputs, [date(2026, 2, 20)], impute=False)
    frame = drift_frame(rows, inputs, {"NORD": 0.75, "SUD": 0.25})
    expected = 0.75 * rows["temp_NORD"] + 0.25 * rows["temp_SUD"]
    np.testing.assert_allclose(frame["temp_fc"], expected)
    np.testing.assert_allclose(frame["load_rel_d1"], rows["lag48"] / rows["level_week"])
    observed = 0.75 * inputs.weather_obs["NORD"] + 0.25 * inputs.weather_obs["SUD"]
    error = expected.to_numpy() - observed.reindex(pd.DatetimeIndex(rows["ts"])).to_numpy()
    np.testing.assert_allclose(frame["temp_err"], error)
    assert len(frame) == 24
