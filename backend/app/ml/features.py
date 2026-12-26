"""Point-in-time features of the day-ahead forecast (spec 0002, §4).

One function builds the rows for any set of decision days, and is used both to build the
training set (every historical day) and in production (one day). For a decision day D:

- the decision is taken at `decision_hour` (10:00) Europe/Rome of D;
- the rows are the local hours of D+1 (23 or 25 on the days of the clock change);
- load data is used only up to the end of D-1 (local midnight of D);
- for every zone and hour the temperature is the best one known at the decision: the
  observation if the hour is over, otherwise the most recent forecast with
  `available_at` <= decision.

Load lags are taken at the same local hour, from the daily profiles (`app.ml.profiles`).
Per-zone temperature columns are kept separate: the model weighs them with the load share of
each zone in its training window (`app.ml.model`).
"""

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from app.domain.calendar_it import (
    BRIDGE,
    HOLIDAY,
    LOCAL_TZ,
    SATURDAY,
    WORKDAY,
    CalendarFrame,
    day_type,
)
from app.ml.data import ForecastInputs
from app.ml.profiles import daily_profiles, local_keys, lookup, row_lookup
from app.ml.quality import QualityRules, clean_load, impute_profiles

DECISION_HOUR = 10
DAY_TYPE_CODES = {WORKDAY: 0, BRIDGE: 1, SATURDAY: 2, HOLIDAY: 3}
WEATHER_FEATURES = ("temp", "temp24", "tmax", "tobs_d1")
_H = np.timedelta64(1, "h")
_MIN_HOURS_D1 = 20  # D-1 statistics need at least this many valid hours
_MIN_HOURS_WEEK = 134  # 80% of the 168 hours of the last 7 days


def local_midnight(day: date) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, time()), tz=LOCAL_TZ).tz_convert("UTC")


def decision_time(day: date, hour: int = DECISION_HOUR) -> pd.Timestamp:
    """Moment of the decision taken on `day` (UTC)."""
    return pd.Timestamp(datetime.combine(day, time(hour)), tz=LOCAL_TZ).tz_convert("UTC")


def target_hours(day: date) -> pd.DatetimeIndex:
    """UTC hours of the local day `day` (23, 24 or 25)."""
    start, end = local_midnight(day), local_midnight(day + timedelta(days=1))
    return pd.date_range(start, end, freq="h", inclusive="left").as_unit("ns")


def decision_days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _skeleton(days: list[date], decision_hour: int) -> pd.DataFrame:
    """One row per (decision day, target hour), plus the 24 hours before the first target hour
    (needed for the thermal inertia); `is_target` marks the target rows."""
    frames = []
    for day in days:
        hours = target_hours(day + timedelta(days=1))
        window = pd.date_range(hours[0] - pd.Timedelta(hours=24), hours[-1], freq="h")
        frames.append(
            pd.DataFrame(
                {
                    "decision_day": pd.Timestamp(day),
                    "decision_ts": decision_time(day, decision_hour),
                    "ts": window.as_unit("ns"),
                    "is_target": window >= hours[0],
                }
            )
        )
    out = pd.concat(frames, ignore_index=True)
    out["decision_ts"] = out["decision_ts"].astype("datetime64[ns, UTC]")
    return out


def _best_known_temperature(
    inputs: ForecastInputs, skeleton: pd.DataFrame, zone: str
) -> np.ndarray:
    """Observed temperature if the hour is over at the decision, else the latest forecast."""
    ts = pd.DatetimeIndex(skeleton["ts"])
    observed = inputs.weather_obs[zone].reindex(ts).to_numpy(dtype=float)
    over = (ts + pd.Timedelta(hours=1)) <= pd.DatetimeIndex(skeleton["decision_ts"])
    fc = inputs.weather_fc
    right = fc.loc[fc["zone"] == zone, ["available_at", "ts", "temperature_c"]]
    right = right.sort_values("available_at", kind="stable")
    left = pd.DataFrame(
        {"decision_ts": skeleton["decision_ts"], "ts": ts, "order": np.arange(len(ts))}
    ).sort_values("decision_ts", kind="stable")
    merged = pd.merge_asof(
        left, right, left_on="decision_ts", right_on="available_at", by="ts", direction="backward"
    ).sort_values("order")
    forecast = merged["temperature_c"].to_numpy(dtype=float)
    return np.where(over & ~np.isnan(observed), observed, forecast)


def _weather_features(
    inputs: ForecastInputs, skeleton: pd.DataFrame, target_d1: pd.DatetimeIndex
) -> dict[str, np.ndarray]:
    target = skeleton["is_target"].to_numpy()
    group = skeleton["decision_day"].to_numpy()
    starts = np.flatnonzero(np.r_[True, group[1:] != group[:-1]])
    target_pos = np.flatnonzero(target)
    # First target row of each decision, as an index into the target rows.
    seg = np.searchsorted(target_pos, starts + 24)
    obs_daily = _daily_mean(inputs.weather_obs)
    out: dict[str, np.ndarray] = {}
    for zone in inputs.zones:
        temp = _best_known_temperature(inputs, skeleton, zone)
        valid = ~np.isnan(temp)
        csum = np.r_[0.0, np.cumsum(np.where(valid, temp, 0.0))]
        ccount = np.r_[0, np.cumsum(valid)]
        # Mean of the 24 hours before each target hour (always inside its decision window).
        total = csum[target_pos] - csum[target_pos - 24]
        count = ccount[target_pos] - ccount[target_pos - 24]
        with np.errstate(invalid="ignore", divide="ignore"):
            temp24 = np.where(count >= 18, total / count, np.nan)
        temp_t = temp[target_pos]
        with np.errstate(invalid="ignore"):
            tmax_day = np.fmax.reduceat(temp_t, seg)
        lengths = np.diff(np.r_[seg, len(temp_t)])
        out[f"temp_{zone}"] = temp_t
        out[f"temp24_{zone}"] = temp24
        out[f"tmax_{zone}"] = np.repeat(tmax_day, lengths)
        out[f"tobs_d1_{zone}"] = obs_daily[zone].reindex(target_d1).to_numpy(dtype=float)
    return out


def _daily_mean(frame: pd.DataFrame) -> pd.DataFrame:
    """Mean of each column per local day (index: naive local dates)."""
    if frame.empty:
        return frame
    dates, _ = local_keys(pd.DatetimeIndex(frame.index))
    return frame.groupby(dates).mean()


def build_features(
    inputs: ForecastInputs,
    days: Iterable[date],
    *,
    impute: bool,
    rules: QualityRules | None = None,
    decision_hour: int = DECISION_HOUR,
) -> pd.DataFrame:
    """Feature rows of the given decision days, one per target hour.

    impute=False (training): suspect or missing inputs stay NaN, the rows are dropped later.
    impute=True (production, backtest): missing hours are imputed from the previous week and
    the rows carry `imputed_d1` and `degraded`.

    Besides the features, each row has `y` (actual load of the hour after cleaning, NaN if
    unknown or suspect) and `naive` (the benchmark: same local hour one week earlier).
    """
    rules = rules or QualityRules()
    day_list = sorted(set(days))
    if not day_list:
        return pd.DataFrame()
    clean = clean_load(inputs.load, rules)
    profiles = daily_profiles(clean)
    values = profiles.to_numpy()
    if impute:
        filled_frame, imputed_frame = impute_profiles(profiles)
        filled, imputed = filled_frame.to_numpy(), imputed_frame.to_numpy()
    else:
        filled, imputed = values, np.zeros_like(values, dtype=bool)

    skeleton = _skeleton(day_list, decision_hour)
    rows = skeleton[skeleton["is_target"]].drop(columns="is_target").reset_index(drop=True)
    ts = pd.DatetimeIndex(rows["ts"])
    target_date, hour = local_keys(ts)
    decision = pd.DatetimeIndex(rows["decision_day"])
    d1 = decision - pd.Timedelta(days=1)
    d6 = decision - pd.Timedelta(days=6)

    # Load: same local hour yesterday (lag 48 h) and last week (lag 168 h), D-1 statistics,
    # mean of the last 7 days. Never later than the end of D-1.
    counts = (~np.isnan(filled)).sum(axis=1)
    with np.errstate(invalid="ignore"):
        day_mean = np.where(counts >= _MIN_HOURS_D1, np.nanmean(_nan_safe(filled), axis=1), np.nan)
        day_max = np.where(counts >= _MIN_HOURS_D1, np.nanmax(_nan_safe(filled), axis=1), np.nan)
        day_min = np.where(counts >= _MIN_HOURS_D1, np.nanmin(_nan_safe(filled), axis=1), np.nan)
    week_sum = pd.Series(np.nansum(filled, axis=1)).rolling(7).sum().to_numpy()
    week_count = pd.Series(counts).rolling(7).sum().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        week_mean = np.where(week_count >= _MIN_HOURS_WEEK, week_sum / week_count, np.nan)

    calendar = CalendarFrame(ts)
    data: dict[str, object] = {
        "decision_day": rows["decision_day"],
        "decision_ts": rows["decision_ts"],
        "ts": ts,
        "hour": calendar.hour,
        "dow": calendar.dow,
        "doy": calendar.doy,
        "day_type": _codes(calendar.day_type),
        "day_type_d1": _codes_of_dates(d1),
        "day_type_d6": _codes_of_dates(d6),
        "august": calendar.august,
        "christmas": calendar.christmas.astype(float),
        "lag48": lookup(profiles, filled, d1, hour),
        "lag168": lookup(profiles, filled, d6, hour),
        "d1_mean": row_lookup(profiles, day_mean, d1),
        "d1_max": row_lookup(profiles, day_max, d1),
        "d1_min": row_lookup(profiles, day_min, d1),
        "level_week": row_lookup(profiles, week_mean, d1),
        "naive": naive_benchmark(profiles, values, target_date, hour),
        "y": clean.reindex(ts).to_numpy(dtype=float),
    }
    imputed_d1 = np.nan_to_num(
        row_lookup(profiles, imputed.sum(axis=1).astype(float), d1), nan=0.0
    ).astype(int)
    data["imputed_d1"] = imputed_d1
    data["degraded"] = imputed_d1 > rules.max_imputed_hours
    data.update(_weather_features(inputs, skeleton, d1))
    return pd.DataFrame(data)


def naive_benchmark(
    profiles: pd.DataFrame, values: np.ndarray, target_date: pd.DatetimeIndex, hour: np.ndarray
) -> np.ndarray:
    """Same local hour one week before the target day; two weeks before if missing."""
    week = lookup(profiles, values, target_date - pd.Timedelta(days=7), hour)
    two_weeks = lookup(profiles, values, target_date - pd.Timedelta(days=14), hour)
    return np.where(np.isnan(week), two_weeks, week)


def _nan_safe(matrix: np.ndarray) -> np.ndarray:
    """All-NaN rows become zeros (their statistics are discarded by the hour count anyway)."""
    out = matrix.copy()
    out[np.all(np.isnan(out), axis=1)] = 0.0
    return out


def _codes(types: np.ndarray) -> np.ndarray:
    return np.array([DAY_TYPE_CODES[str(t)] for t in types], dtype=float)


def _codes_of_dates(dates: pd.DatetimeIndex) -> np.ndarray:
    unique, inverse = np.unique(np.asarray(dates.date), return_inverse=True)
    return np.array([DAY_TYPE_CODES[day_type(d)] for d in unique], dtype=float)[inverse]
