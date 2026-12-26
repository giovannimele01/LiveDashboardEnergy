"""Monitoring of the load forecast (spec 0002, §8): daily scores, rolling skill, Page-Hinkley on
the daily error, Kolmogorov-Smirnov on deseasonalized inputs.

Pure functions; the thresholds were tuned with `scripts/forecast_report.py` on three seeds of
the simulator against its true drift events (spec 0002, §15).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import cast

import numpy as np
import pandas as pd

from app.domain.calendar_it import LOCAL_TZ
from app.ml.data import ForecastInputs
from app.ml.metrics import score

PERFORMANCE = "performance"
CONCEPT = "concept"
DATA_DRIFT = "data_drift"
INPUT_QUALITY = "input_quality"

SKILL_CHECK = "skill_28d"
PAGE_HINKLEY_CHECK = "page_hinkley"
INPUT_CHECK = "input_quality"
# Deseasonalized inputs compared with Kolmogorov-Smirnov.
KS_FEATURES = ("temp_fc", "load_rel_d1", "temp_err")
KS_CHECKS = {f"ks_{name}": name for name in KS_FEATURES}

CHECK_FAMILIES: dict[str, str] = {
    SKILL_CHECK: PERFORMANCE,
    PAGE_HINKLEY_CHECK: CONCEPT,
    INPUT_CHECK: INPUT_QUALITY,
    **{check: DATA_DRIFT for check in KS_CHECKS},
}


@dataclass(frozen=True)
class MonitoringConfig:
    skill_threshold: float = 0.30  # spec 0002, §3: acceptable level
    skill_window_days: int = 28
    min_days: int = 14  # fewer evaluated days in the window: no skill check
    ph_delta: float = 0.5  # tolerance, percentage points of daily MAPE
    ph_threshold: float = 9.0  # alarm level, percentage points x days
    ks_window_days: int = 7
    ks_thresholds: Mapping[str, float] = field(
        default_factory=lambda: {"temp_fc": 0.70, "load_rel_d1": 0.50, "temp_err": 0.50}
    )
    quiet_days: int = 7  # an ongoing condition is not raised again within this period


# ---- scores -----------------------------------------------------------------------------


def target_days(ts: pd.Series | pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Local (Europe/Rome) date of each hour, as midnight timestamps."""
    local = pd.DatetimeIndex(ts).tz_convert(LOCAL_TZ)
    return pd.DatetimeIndex(local.date)


def daily_scores(frame: pd.DataFrame) -> pd.DataFrame:
    """Scores per target day from hourly rows with `ts`, `y`, `forecast`, `naive`.

    Columns: target_day, hours, mape, naive_mape, mae_mw, peak_error, skill.
    """
    columns = ["target_day", "hours", "mape", "naive_mape", "mae_mw", "peak_error", "skill"]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    data = frame.assign(decision_day=target_days(frame["ts"]))
    out = []
    for day, rows in data.groupby("decision_day"):
        s = score(rows)
        if s.hours:
            out.append(
                {
                    "target_day": cast(pd.Timestamp, day).date(),
                    "hours": s.hours,
                    "mape": s.mape,
                    "naive_mape": s.naive_mape,
                    "mae_mw": s.mae_mw,
                    "peak_error": s.peak_error,
                    "skill": s.skill,
                }
            )
    return pd.DataFrame(out, columns=columns)


@dataclass(frozen=True)
class Rolling:
    days: int  # evaluated days in the window
    mape: float
    naive_mape: float
    skill: float


def rolling(scores: pd.DataFrame, end: date, window_days: int) -> Rolling:
    """MAPE and skill over the evaluated days in (end - window_days, end]. Each day weighs the
    same; the skill compares the two mean MAPEs (same days for both)."""
    days = pd.to_datetime(scores["target_day"]).dt.date
    start = end - pd.Timedelta(days=window_days)
    window = scores[(days > start) & (days <= end)]
    if window.empty:
        nan = float("nan")
        return Rolling(0, nan, nan, nan)
    mape, naive = float(window["mape"].mean()), float(window["naive_mape"].mean())
    skill = 1.0 - mape / naive if naive > 0 else float("nan")
    return Rolling(len(window), mape, naive, skill)


def raised_alarms(alarm_days: Sequence[date], quiet_days: int) -> list[date]:
    """Days on which an alarm is raised, given the (sorted) days its condition held.

    A condition that lasts raises one alarm; after `quiet_days` without it, a new one.
    """
    out: list[date] = []
    previous: date | None = None
    for day in alarm_days:
        if previous is None or (day - previous).days > quiet_days:
            out.append(day)
        previous = day
    return out


# ---- concept drift: Page-Hinkley ----------------------------------------------------------


@dataclass(frozen=True)
class PageHinkley:
    statistic: list[float]  # one value per input value
    alarms: list[int]  # indices of the values that raised an alarm


def page_hinkley(values: Sequence[float], delta: float, threshold: float) -> PageHinkley:
    """Page-Hinkley test for an increase of the mean (here: the daily error of the model).

    m_t = sum(x_i - mean_i - delta), PH_t = m_t - min(m_1..m_t). An alarm when PH_t exceeds
    `threshold`; then the test starts again from the next value (the new error level is the
    reference from there on). NaN values are skipped (statistic unchanged).
    """
    stats: list[float] = []
    alarms: list[int] = []
    n, mean, cum, low = 0, 0.0, 0.0, 0.0
    for i, x in enumerate(values):
        if not np.isfinite(x):
            stats.append(stats[-1] if stats else 0.0)
            continue
        n += 1
        mean += (x - mean) / n
        cum += x - mean - delta
        low = min(low, cum)
        stat = cum - low
        stats.append(stat)
        if stat > threshold:
            alarms.append(i)
            n, mean, cum, low = 0, 0.0, 0.0, 0.0
    return PageHinkley(stats, alarms)


# ---- data drift: Kolmogorov-Smirnov on anomalies -------------------------------------------


def ks_statistic(a: np.ndarray, b: np.ndarray) -> float:
    """Two-sample Kolmogorov-Smirnov statistic D: largest distance between the empirical CDFs.

    Only D is used, never the p-value (with thousands of points any difference is significant).
    """
    a = np.sort(a[np.isfinite(a)])
    b = np.sort(b[np.isfinite(b)])
    if len(a) == 0 or len(b) == 0:
        return float("nan")
    grid = np.concatenate([a, b])
    cdf_a = np.searchsorted(a, grid, side="right") / len(a)
    cdf_b = np.searchsorted(b, grid, side="right") / len(b)
    return float(np.max(np.abs(cdf_a - cdf_b)))


def drift_frame(
    rows: pd.DataFrame, inputs: ForecastInputs, weights: Mapping[str, float]
) -> pd.DataFrame:
    """Monitored inputs of feature rows (one per target hour):

    - `temp_fc`: temperature used by the forecast (best known at the decision), zones weighed
      as in the model;
    - `load_rel_d1`: load of D-1 at the same hour relative to the 7-day level;
    - `temp_err`: that temperature minus the observed one (NaN until observed).
    """
    temp = np.zeros(len(rows))
    observed = np.zeros(len(rows))
    ts = pd.DatetimeIndex(rows["ts"])
    for zone, weight in weights.items():
        temp = temp + weight * rows[f"temp_{zone}"].to_numpy(dtype=float)
        obs = inputs.weather_obs[zone] if zone in inputs.weather_obs else pd.Series(dtype=float)
        observed = observed + weight * obs.reindex(ts).to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        relative = rows["lag48"].to_numpy(dtype=float) / rows["level_week"].to_numpy(dtype=float)
    return pd.DataFrame(
        {
            "decision_day": rows["decision_day"].to_numpy(),
            "ts": ts,
            "temp_fc": temp,
            "load_rel_d1": relative,
            "temp_err": temp - observed,
        }
    )


SEASON_WEEKS = 2  # the seasonal mean of a week also uses this many weeks on each side


def _season_keys(ts: pd.Series | pd.DatetimeIndex) -> tuple[np.ndarray, np.ndarray]:
    """Week of the year (0-based, 53 weeks) and local hour: the seasonal and daily cycles."""
    local = pd.DatetimeIndex(ts).tz_convert(LOCAL_TZ)
    weeks = np.asarray(local.isocalendar().week, dtype=int) - 1
    return weeks, np.asarray(local.hour, dtype=int)


def seasonal_means(reference: pd.DataFrame) -> dict[str, np.ndarray]:
    """Mean of each monitored input per week of the year and hour in the reference window.

    Each week also uses the `SEASON_WEEKS` weeks on each side: with two years of reference a
    single (week, hour) has only 14 values, too few for a stable mean.
    """
    weeks, hours = _season_keys(reference["ts"])
    out = {}
    for name in KS_FEATURES:
        values = reference[name].to_numpy(dtype=float)
        ok = np.isfinite(values)
        sums, counts = np.zeros((53, 24)), np.zeros((53, 24))
        np.add.at(sums, (weeks[ok], hours[ok]), values[ok])
        np.add.at(counts, (weeks[ok], hours[ok]), 1)
        window_sums, window_counts = np.zeros_like(sums), np.zeros_like(counts)
        for shift in range(-SEASON_WEEKS, SEASON_WEEKS + 1):
            window_sums += np.roll(sums, shift, axis=0)
            window_counts += np.roll(counts, shift, axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            means = window_sums / window_counts
        overall = float(values[ok].mean()) if ok.any() else 0.0
        out[name] = np.where(window_counts > 0, means, overall)
    return out


def anomalies(frame: pd.DataFrame, means: Mapping[str, np.ndarray]) -> pd.DataFrame:
    """Values minus the mean of the same period of the year and hour of the day.

    Removing both cycles leaves the weather (or load) of the period: a normal July or a normal
    afternoon is not an anomaly, a heat wave is.
    """
    weeks, hours = _season_keys(frame["ts"])
    return pd.DataFrame(
        {
            name: frame[name].to_numpy(dtype=float) - means[name][weeks, hours]
            for name in KS_FEATURES
        }
    )


def ks_values(reference: pd.DataFrame, recent: pd.DataFrame) -> dict[str, float]:
    """D statistic of each monitored input: recent anomalies against the reference ones."""
    means = seasonal_means(reference)
    ref, now = anomalies(reference, means), anomalies(recent, means)
    return {
        f"ks_{name}": ks_statistic(now[name].to_numpy(), ref[name].to_numpy())
        for name in KS_FEATURES
    }
