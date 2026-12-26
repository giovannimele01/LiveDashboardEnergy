"""Quality of the load data: suspect hours, cleaning and imputation (spec 0002, §5).

Rules:
- missing: no value for the hour;
- zero: value <= 0;
- stuck: exactly the same value as the previous hour (real measurements never repeat to the
  last decimal; the first hour of a stuck run is the last genuine value);
- outlier: an isolated spike or dip, far from the mean of the previous and the next hour.

The rules look at most one hour ahead. Applied to the whole history, they give each hour of
D-1 the verdict it would have had at the decision (10:00 of D, when the next hour, 00:00 of D,
is normally published), so cleaning the training data does not use information unknown at
the decision. If the next hour is not there yet, the hour is not checked for spikes.

The outlier rule was chosen with the offline report (scripts/forecast_report.py): comparing
each hour with the same hour of the previous weeks discarded mostly genuine extremes (heat
waves, cold days) and missed half of the incidents. On three seeds the spike rule (8%) finds
~70% of the incidents that move the national total by more than 10%, and more than 8 flagged
hours out of 10 are real incidents (a 6% threshold was unstable across seeds).
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.ml.profiles import nonexistent_hours, shifted

MISSING, ZERO, STUCK, OUTLIER = "missing", "zero", "stuck", "outlier"


@dataclass(frozen=True)
class QualityRules:
    spike_ratio: float = 0.08  # distance from the mean of the adjacent hours
    max_imputed_hours: int = 6  # more imputed hours in D-1 make the forecast "degraded"


def hourly(series: pd.Series) -> pd.Series:
    """The series on a complete hourly index (missing hours become NaN)."""
    if series.empty:
        return series.astype(float)
    idx = pd.DatetimeIndex(series.index)
    full = pd.date_range(idx.min(), idx.max(), freq="h")
    return series.astype(float).groupby(level=0).mean().reindex(full)


def suspect_hours(load: pd.Series, rules: QualityRules | None = None) -> pd.Series:
    """Reason why each hour is suspect ("" = good), on a complete hourly index."""
    rules = rules or QualityRules()
    s = hourly(load)
    v = s.to_numpy(dtype=float)
    reason = np.full(len(v), "", dtype=object)
    if len(v) == 0:
        return pd.Series(reason, index=s.index, dtype=object)
    missing = np.isnan(v)
    previous = np.concatenate([[np.nan], v[:-1]])
    zero = ~missing & (v <= 0)
    stuck = ~missing & ~zero & (v == previous)
    outlier = _spikes(v, ~missing & ~zero & ~stuck, rules.spike_ratio)

    reason[outlier] = OUTLIER
    reason[stuck] = STUCK
    reason[zero] = ZERO
    reason[missing] = MISSING
    return pd.Series(reason, index=s.index, dtype=object)


def _spikes(v: np.ndarray, valid: np.ndarray, ratio: float) -> np.ndarray:
    """Hours far from the mean of their two neighbours, and farther than the neighbours are
    (a spike also makes the hours next to it look odd: only the spike itself is flagged).

    Hours next to a missing or suspect one are not checked: a single neighbour is no
    reference, because the load can change by ~10% in one hour on the morning ramp."""
    good = np.where(valid, v, np.nan)
    neighbours = np.vstack([np.r_[np.nan, good[:-1]], np.r_[good[1:], np.nan]])
    with np.errstate(invalid="ignore", divide="ignore"):
        reference = neighbours.mean(axis=0)  # NaN unless both neighbours are valid
        deviation = np.nan_to_num(np.abs(good / reference - 1.0), nan=0.0)
    around = np.maximum(np.r_[0.0, deviation[:-1]], np.r_[deviation[1:], 0.0])
    return np.asarray(valid & (deviation > ratio) & (deviation >= around))


def clean_load(load: pd.Series, rules: QualityRules | None = None) -> pd.Series:
    """The series on a complete hourly index, with suspect hours set to NaN."""
    reasons = suspect_hours(load, rules)
    return hourly(load).where(reasons == "")


def impute_profiles(profiles: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fill missing hours with the same hour one week earlier (two weeks if missing too).

    The week-old value is rescaled by the ratio between the means of the hours valid on both
    days. Returns the filled profiles and a boolean frame of the imputed hours. The hour that
    does not exist on the day of the switch to summer time stays NaN and is not imputed.
    """
    values = profiles.to_numpy(dtype=float)
    out = values.copy()
    for days in (7, 14):
        previous = shifted(values, days)
        both = ~np.isnan(values) & ~np.isnan(previous)
        with np.errstate(invalid="ignore", divide="ignore"):
            scale = np.where(both, values, 0).sum(axis=1) / np.where(both, previous, 0).sum(axis=1)
        scale = np.where(np.isfinite(scale) & (both.sum(axis=1) > 0), scale, 1.0)
        fill = np.isnan(out) & ~np.isnan(previous)
        out[fill] = (previous * scale[:, None])[fill]
    skipped = nonexistent_hours(pd.DatetimeIndex(profiles.index))
    out[skipped] = np.nan
    imputed = np.isnan(values) & ~np.isnan(out)
    return (
        pd.DataFrame(out, index=profiles.index, columns=profiles.columns),
        pd.DataFrame(imputed, index=profiles.index, columns=profiles.columns),
    )
