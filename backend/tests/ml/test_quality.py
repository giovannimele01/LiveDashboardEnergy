from datetime import date

import numpy as np
import pandas as pd

from app.ml.profiles import daily_profiles, nonexistent_hours
from app.ml.quality import (
    MISSING,
    OUTLIER,
    STUCK,
    ZERO,
    QualityRules,
    clean_load,
    impute_profiles,
    suspect_hours,
)
from tests.ml.synthetic import hours, synthetic_inputs


def _national() -> pd.Series:
    return synthetic_inputs(date(2026, 1, 5), 60).load


def test_good_data_has_no_suspect_hours():
    assert (suspect_hours(_national()) == "").all()


def test_missing_zero_and_stuck_hours_are_flagged():
    load = _national().copy()
    ts = load.index
    load = load.drop(ts[500])
    load[ts[600]] = 0.0
    load[ts[701:705]] = load[ts[700]]  # stuck for 5 hours after a genuine value
    reasons = suspect_hours(load)
    assert reasons[ts[500]] == MISSING
    assert reasons[ts[600]] == ZERO
    assert reasons[ts[700]] == ""
    assert (reasons[ts[701:705]] == STUCK).all()


def test_isolated_spikes_are_outliers():
    load = _national().copy()
    spike, dip = load.index[24 * 40 + 12], load.index[24 * 45 + 3]
    load[spike] *= 1.5
    load[dip] *= 0.6
    reasons = suspect_hours(load, QualityRules(spike_ratio=0.08))
    assert reasons[spike] == OUTLIER and reasons[dip] == OUTLIER
    # At most the adjacent hours are flagged too (they look like dips next to the spike).
    assert (reasons != "").sum() <= 6


def test_genuine_extremes_are_not_outliers():
    load = _national().copy()
    heat_wave = (load.index >= load.index[24 * 30]) & (load.index < load.index[24 * 37])
    load[heat_wave] *= 1.4  # a whole week far above the previous ones, but smooth
    reasons = suspect_hours(load)
    assert (reasons[heat_wave][1:-1] == "").all()


def test_rules_look_at_most_one_hour_ahead():
    load = _national()
    cut = load.index[24 * 30]
    full = suspect_hours(load)
    partial = suspect_hours(load[load.index <= cut])
    known = full.index < cut
    pd.testing.assert_series_equal(full[known], partial[partial.index < cut], check_names=False)


def test_clean_load_blanks_suspect_hours():
    load = _national().copy()
    load[load.index[600]] = 0.0
    clean = clean_load(load)
    assert np.isnan(clean[load.index[600]])
    assert clean.notna().sum() == len(load) - 1


def test_imputation_rescales_the_previous_week():
    idx = hours(date(2026, 2, 2), 14)
    load = pd.Series(1000.0, index=idx)
    second_week = idx >= idx[24 * 7]
    load[second_week] = 1100.0
    profiles = daily_profiles(load)
    profiles.iloc[10, 3:6] = np.nan
    filled, imputed = impute_profiles(profiles)
    assert imputed.iloc[10, 3:6].all() and imputed.to_numpy().sum() == 3
    np.testing.assert_allclose(filled.iloc[10, 3:6], 1100.0)


def test_the_skipped_summer_time_hour_is_not_imputed():
    load = pd.Series(1000.0, index=hours(date(2026, 3, 16), 21))
    profiles = daily_profiles(load)
    skipped = nonexistent_hours(pd.DatetimeIndex(profiles.index))
    assert skipped.sum() == 1 and profiles.index[skipped.any(axis=1)][0].date() == date(2026, 3, 29)
    filled, imputed = impute_profiles(profiles)
    assert not imputed.to_numpy().any()
    assert np.isnan(filled.to_numpy()[skipped]).all()
