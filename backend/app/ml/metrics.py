"""Forecast metrics (spec 0002, §3): MAPE, MAE, peak error, worst day, skill vs benchmark.

All metrics are computed on the same hours: those with an actual value, a forecast and a
benchmark value, so that the skill compares like with like.
"""

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Scores:
    hours: int
    days: int
    mape: float  # %
    mae_mw: float
    peak_error: float  # % error on the daily maximum, mean over the days
    worst_day_mape: float  # %
    naive_mape: float  # %
    skill: float  # 1 - mape / naive_mape

    def as_dict(self) -> dict[str, float | int]:
        return asdict(self)


def score(frame: pd.DataFrame, forecast: str = "forecast") -> Scores:
    """Scores of `frame[forecast]` against `y`, benchmark `naive`, grouped by `decision_day`."""
    data = frame[["decision_day", "y", forecast, "naive"]].dropna()
    if data.empty:
        nan = float("nan")
        return Scores(0, 0, nan, nan, nan, nan, nan, nan)
    y = data["y"].to_numpy(dtype=float)
    f = data[forecast].to_numpy(dtype=float)
    n = data["naive"].to_numpy(dtype=float)
    ape = np.abs(f - y) / y
    naive_ape = np.abs(n - y) / y
    by_day = data.assign(ape=ape).groupby("decision_day")
    peaks = by_day.agg(actual=("y", "max"), predicted=(forecast, "max"))
    peak_error = np.abs(peaks["predicted"] - peaks["actual"]) / peaks["actual"]
    mape, naive_mape = float(ape.mean()), float(naive_ape.mean())
    return Scores(
        hours=len(data),
        days=int(by_day.ngroups),
        mape=100 * mape,
        mae_mw=float(np.abs(f - y).mean()),
        peak_error=100 * float(peak_error.mean()),
        worst_day_mape=100 * float(by_day["ape"].mean().max()),
        naive_mape=100 * naive_mape,
        skill=1.0 - mape / naive_mape if naive_mape > 0 else float("nan"),
    )
