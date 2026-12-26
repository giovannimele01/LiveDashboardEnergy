"""Daily profiles: an hourly UTC series as a matrix of local days × local hours (0-23).

Lags "at the same local hour" (yesterday, last week) become row shifts of this matrix, and
the switch to and from summer time does not misalign them:
- on the 25-hour day the repeated hour holds the mean of its two values;
- on the 23-hour day the skipped hour is NaN (it does not exist).
"""

import numpy as np
import pandas as pd

from app.domain.calendar_it import LOCAL_TZ

HOURS = 24


def local_keys(idx: pd.DatetimeIndex) -> tuple[pd.DatetimeIndex, np.ndarray]:
    """Local date (naive midnight) and local hour of each UTC timestamp."""
    local = idx.tz_convert(LOCAL_TZ)
    return pd.DatetimeIndex(local.tz_localize(None).normalize()), np.asarray(local.hour)


def daily_profiles(series: pd.Series) -> pd.DataFrame:
    """Rows: every local date between the first and the last value; columns: hours 0-23."""
    values = series.dropna()
    if values.empty:
        return pd.DataFrame(columns=range(HOURS), index=pd.DatetimeIndex([]), dtype=float)
    dates, hours = local_keys(pd.DatetimeIndex(values.index))
    frame = pd.DataFrame({"date": dates, "hour": hours, "v": values.to_numpy(dtype=float)})
    matrix = frame.groupby(["date", "hour"])["v"].mean().unstack("hour")
    days = pd.date_range(dates.min(), dates.max(), freq="D")
    return matrix.reindex(index=days, columns=range(HOURS)).astype(float)


def shifted(matrix: np.ndarray, days: int) -> np.ndarray:
    """Row `i` of the result is row `i - days` of `matrix` (NaN before the first row)."""
    out = np.full_like(matrix, np.nan)
    if days < matrix.shape[0]:
        out[days:] = matrix[: matrix.shape[0] - days]
    return out


def lookup(
    profiles: pd.DataFrame, values: np.ndarray, dates: pd.DatetimeIndex, hours: np.ndarray
) -> np.ndarray:
    """values[date, hour] for each pair, NaN when the date is outside the profiles."""
    pos = profiles.index.get_indexer(dates)
    out = np.full(len(dates), np.nan)
    ok = pos >= 0
    out[ok] = values[pos[ok], np.asarray(hours)[ok]]
    return out


def row_lookup(profiles: pd.DataFrame, per_day: np.ndarray, dates: pd.DatetimeIndex) -> np.ndarray:
    """per_day[date] for each date, NaN when the date is outside the profiles."""
    pos = profiles.index.get_indexer(dates)
    out = np.full(len(dates), np.nan)
    ok = pos >= 0
    out[ok] = per_day[pos[ok]]
    return out


def nonexistent_hours(days: pd.DatetimeIndex) -> np.ndarray:
    """Boolean matrix days × 24, True for the local hour skipped by the switch to summer time."""
    out = np.zeros((len(days), HOURS), dtype=bool)
    # The switch happens on the last Sunday of March, at 02:00.
    for i, day in enumerate(days):
        if day.month == 3 and day.day_of_week == 6 and day.day > 24:
            stamp = pd.Timestamp(day) + pd.Timedelta(hours=2)
            if stamp.tz_localize(LOCAL_TZ, nonexistent="NaT") is pd.NaT:
                out[i, 2] = True
    return out
