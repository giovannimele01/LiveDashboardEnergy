import math

import pandas as pd
import pytest

from app.ml.metrics import score


def test_scores_on_known_values():
    frame = pd.DataFrame(
        {
            "decision_day": ["d1", "d1", "d2", "d2"],
            "y": [100.0, 200.0, 100.0, 200.0],
            "forecast": [110.0, 200.0, 100.0, 180.0],  # errors 10%, 0%, 0%, 10%
            "naive": [120.0, 160.0, 80.0, 240.0],  # errors 20% each
        }
    )
    s = score(frame)
    assert (s.hours, s.days) == (4, 2)
    assert s.mape == pytest.approx(5.0)
    assert s.naive_mape == pytest.approx(20.0)
    assert s.skill == pytest.approx(0.75)
    assert s.mae_mw == pytest.approx(7.5)
    assert s.worst_day_mape == pytest.approx(5.0)
    assert s.peak_error == pytest.approx(5.0)  # day 1 exact peak, day 2 off by 10%


def test_hours_without_a_benchmark_are_left_out():
    frame = pd.DataFrame(
        {"decision_day": ["d1", "d1"], "y": [100.0, 100.0], "forecast": [110.0, 150.0]}
    ).assign(naive=[100.0, None])
    assert score(frame).hours == 1 and score(frame).mape == pytest.approx(10.0)


def test_empty_frame_gives_nan():
    frame = pd.DataFrame(columns=["decision_day", "y", "forecast", "naive"])
    assert math.isnan(score(frame).mape)
