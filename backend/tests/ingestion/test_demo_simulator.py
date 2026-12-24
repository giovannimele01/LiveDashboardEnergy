"""Demo simulator: seeded, stateless, realistic enough to train and monitor a load forecast."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import (
    FAMILIES,
    NEUTRAL,
    DriftConfig,
    DriftModel,
    ManualEvent,
    to_hours,
)
from app.ingestion.sources.demo.quality import IncidentConfig
from app.ingestion.sources.demo.simulator import ZONE_BASE_MW, EnergySimulator, hourly_index
from app.ingestion.sources.demo.weather import (
    AVAILABLE_AFTER_H,
    HORIZON_H,
    WEATHER_POINTS,
    WeatherModel,
    index_of,
)
from app.ingestion.validation.schema import (
    GENERATION_SCHEMA,
    LOAD_SCHEMA,
    WEATHER_FORECAST_SCHEMA,
    WEATHER_OBSERVATION_SCHEMA,
    validate,
)

END = datetime(2026, 12, 22, 10, tzinfo=UTC)
START = END - timedelta(days=30)
NO_DRIFT = DriftConfig(covariate=0.0, concept=0.0, forecast=0.0, supply=0.0)


def italy(df: pd.DataFrame) -> pd.Series:
    return df[df.zone == TOTAL_ZONE].set_index("ts").total_load_mw


# ---- noise and determinism ---------------------------------------------------------------


def test_hourly_index_covers_whole_hours_in_interval():
    idx = hourly_index(datetime(2026, 1, 1, 0, 30, tzinfo=UTC), datetime(2026, 1, 1, 3, tzinfo=UTC))
    assert list(idx.hour) == [1, 2, 3]
    assert len(hourly_index(START, END)) == 30 * 24 + 1


def test_noise_is_seeded_and_stateless():
    counters = np.arange(1000, 1100)
    a = noise.normal(1, "x", counters)
    assert np.array_equal(a, noise.normal(1, "x", counters))
    assert np.array_equal(a[10:20], noise.normal(1, "x", counters[10:20]))
    assert not np.array_equal(a, noise.normal(2, "x", counters))
    assert not np.array_equal(a, noise.normal(1, "y", counters))
    big = noise.normal(1, "x", np.arange(100_000))
    assert abs(big.mean()) < 0.02
    assert abs(big.std() - 1.0) < 0.02


def test_keyed_smooth_noise_is_independent_per_key():
    x = np.arange(60, dtype=float)
    a = noise.smooth_keyed(1, "s", np.full(60, 5), x, 12.0)
    b = noise.smooth_keyed(1, "s", np.full(60, 6), x, 12.0)
    assert not np.allclose(a, b)
    assert np.allclose(a, noise.smooth_keyed(1, "s", np.full(60, 5), x, 12.0))
    assert np.abs(np.diff(a)).max() < 0.6  # smooth along x


def test_bulk_and_hour_by_hour_generation_match():
    """A long backfill and the live ticks produce exactly the same values."""
    sim = EnergySimulator(42)
    bulk = sim.load(hourly_index(START, END))
    ticks = pd.concat(
        [sim.load(hourly_index(t, t)) for t in hourly_index(END - timedelta(hours=5), END)],
        ignore_index=True,
    )
    tail = bulk[bulk.ts >= END - timedelta(hours=5)].sort_values(["ts", "zone"])
    pd.testing.assert_frame_equal(
        tail.reset_index(drop=True), ticks.sort_values(["ts", "zone"]).reset_index(drop=True)
    )
    obs = sim.weather_observations(hourly_index(START, END))
    one = sim.weather_observations(hourly_index(END, END))
    pd.testing.assert_frame_equal(
        obs[obs.ts == END].reset_index(drop=True), one.reset_index(drop=True)
    )


def test_seed_changes_the_data():
    idx = hourly_index(START, END)
    a = EnergySimulator(1).load(idx)
    assert a.equals(EnergySimulator(1).load(idx))
    assert not a.equals(EnergySimulator(2).load(idx))


@pytest.mark.parametrize("seed", [0, 1, 42, 2**31 - 1])
def test_generated_data_passes_validation(seed):
    sim = EnergySimulator(seed)
    idx = hourly_index(START, END)
    checks = [
        (sim.load(idx), LOAD_SCHEMA, len(idx) * (len(ZONE_BASE_MW) + 1)),
        (sim.generation(idx), GENERATION_SCHEMA, len(idx) * 6),
        (sim.weather_observations(idx), WEATHER_OBSERVATION_SCHEMA, len(idx) * 7),
        (sim.weather_forecasts(START, END), WEATHER_FORECAST_SCHEMA, None),
    ]
    for df, schema, expected_rows in checks:
        result = validate(df, schema)
        assert result.rejected.empty, result.reasons_summary()
        if expected_rows is not None:
            assert len(result.valid) == expected_rows


# ---- load model --------------------------------------------------------------------------


def test_total_zone_is_sum_of_zones_and_values_are_plausible():
    df = EnergySimulator(42).load(hourly_index(START, END))
    pivot = df.pivot(index="ts", columns="zone", values="total_load_mw")
    zones = pivot.drop(columns=TOTAL_ZONE).sum(axis=1)
    assert np.allclose(pivot[TOTAL_ZONE], zones, rtol=1e-6)
    assert 15_000 < pivot[TOTAL_ZONE].min() and pivot[TOTAL_ZONE].max() < 65_000


def test_holidays_and_weekends_have_lower_load_than_workdays():
    sim = EnergySimulator(3, NO_DRIFT)
    idx = hourly_index(datetime(2026, 12, 14, tzinfo=UTC), datetime(2026, 12, 27, tzinfo=UTC))
    load = italy(sim.load(idx))
    by_day = load.groupby(load.index.tz_convert("Europe/Rome").date).mean()
    workday = by_day[pd.Timestamp("2026-12-16").date()]
    assert by_day[pd.Timestamp("2026-12-20").date()] < 0.9 * workday  # Sunday
    assert by_day[pd.Timestamp("2026-12-25").date()] < 0.9 * workday  # Christmas (Friday)
    assert by_day[pd.Timestamp("2026-12-19").date()] < workday  # Saturday


def test_summer_load_follows_temperature():
    sim = EnergySimulator(5, NO_DRIFT)
    idx = hourly_index(datetime(2026, 6, 15, tzinfo=UTC), datetime(2026, 8, 5, tzinfo=UTC))
    load = italy(sim.load(idx))
    temps = sim.weather_observations(idx)
    north = temps[temps.zone == "NORD"].set_index("ts").temperature_c
    daily = pd.DataFrame({"load": load, "temp": north}).resample("D").mean()
    assert daily["load"].corr(daily["temp"]) > 0.5


def test_day_ahead_forecast_is_close_but_not_perfect():
    sim = EnergySimulator(11, NO_DRIFT)
    df = sim.load(hourly_index(START, END))
    it = df[df.zone == TOTAL_ZONE]
    mape = ((it.forecast_load_mw - it.total_load_mw).abs() / it.total_load_mw).mean()
    assert 0.005 < mape < 0.05


# ---- weather -----------------------------------------------------------------------------


def test_observed_temperatures_have_plausible_climate():
    sim = EnergySimulator(8, NO_DRIFT)
    year = sim.weather.observed(
        hourly_index(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 12, 31, 23, tzinfo=UTC))
    )
    for zone, point in WEATHER_POINTS.items():
        temps = year[zone]
        assert point.jan_c - 6 < temps[: 31 * 24].mean() < point.jan_c + 6
        assert point.jul_c - 6 < temps[181 * 24 : 212 * 24].mean() < point.jul_c + 6
    assert year["SICI"].mean() > year["NORD"].mean()


def test_forecast_runs_and_availability():
    runs = WeatherModel.runs_available_between(
        datetime(2026, 12, 22, 0, tzinfo=UTC), datetime(2026, 12, 22, 23, tzinfo=UTC)
    )
    # Runs of 00 and 12 UTC, available at 05 and 17 UTC.
    assert [index_of(np.array([r]))[0].hour for r in runs] == [0, 12]
    at_10_rome = int(to_hours(datetime(2026, 12, 22, 9, tzinfo=UTC)))
    latest = WeatherModel.latest_run_available_at(np.array([at_10_rome]))[0]
    assert index_of(np.array([latest]))[0] == datetime(2026, 12, 22, 0, tzinfo=UTC)

    df = EnergySimulator(1).weather_forecasts(
        datetime(2026, 12, 22, 0, tzinfo=UTC), datetime(2026, 12, 22, 23, tzinfo=UTC)
    )
    assert len(df) == 2 * HORIZON_H * len(WEATHER_POINTS)
    assert (df.available_at - df.issued_at == timedelta(hours=AVAILABLE_AFTER_H)).all()
    assert (df.ts > df.issued_at).all()


def test_forecast_error_grows_with_lead_time():
    sim = EnergySimulator(2, NO_DRIFT)
    runs = np.arange(490_000, 490_000 + 12 * 400, 12)
    err_short = sim.weather.forecast_error("CSUD", runs, runs + 3)
    err_long = sim.weather.forecast_error("CSUD", runs, runs + 54)
    assert np.abs(err_short).mean() < 1.2
    assert np.abs(err_long).mean() > 1.5 * np.abs(err_short).mean()
    assert abs(err_long.mean()) < 0.4  # unbiased without drift


def test_forecasts_do_not_depend_on_extraction_window():
    sim = EnergySimulator(4)
    wide = sim.weather_forecasts(START, END)
    day = datetime(2026, 12, 20, tzinfo=UTC)
    narrow = sim.weather_forecasts(day, day + timedelta(hours=23))
    merged = narrow.merge(wide, on=["issued_at", "ts", "zone"], suffixes=("", "_wide"))
    assert len(merged) == len(narrow) > 0
    assert np.allclose(merged.temperature_c, merged.temperature_c_wide)


# ---- drift -------------------------------------------------------------------------------

YEARS = (datetime(2024, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))


def test_drift_families_occur_with_expected_frequency():
    events = DriftModel(42).events_between(*YEARS)
    count = {f: sum(e.family == f for e in events) for f in FAMILIES}
    assert 8 <= count["covariate"] <= 35
    assert 3 <= count["concept"] <= 20
    assert 2 <= count["forecast"] <= 14
    assert 20 <= count["supply"] <= 65
    for e in events:
        assert e.kind == ("sudden" if e.ramp_hours <= 1 else "gradual")
        assert set(e.params) <= set(NEUTRAL)


def test_heat_wave_raises_temperature_and_then_ends():
    model = DriftModel(42)
    waves = [e for e in model.events_between(*YEARS) if e.subtype == "heat_wave"]
    assert waves
    wave = waves[0]
    assert wave.duration_hours is not None
    t = to_hours(wave.onset)
    before, during, after = model.params_at(
        np.array([t - 1, t + wave.ramp_hours + 1, t + wave.duration_hours + wave.ramp_hours + 1])
    )["temp_shift"]
    assert during - before >= 3.0
    assert after == pytest.approx(before, abs=1e-9)


def test_drift_does_not_depend_on_requested_window():
    model = DriftModel(7)
    hours = np.arange(495_000, 495_200, dtype=float)
    full = model.params_at(hours)
    part = DriftModel(7).params_at(hours[150:])
    for name in NEUTRAL:
        assert np.allclose(full[name][150:], part[name])


def test_without_drift_the_parameters_stay_neutral():
    params = DriftModel(42, NO_DRIFT).params_at(np.arange(495_000, 495_100, dtype=float))
    for name, neutral in NEUTRAL.items():
        assert np.all(params[name] == neutral)


def test_manual_event_is_included_reproducible_and_only_affects_the_future():
    onset = datetime(2026, 7, 10, 12, tzinfo=UTC)
    manual = [ManualEvent("concept", onset)]
    model = DriftModel(42, NO_DRIFT, manual)
    events = model.events_between(onset, onset)
    assert len(events) == 1 and events[0].source == "manual"
    assert events[0].ramp_hours <= 12
    again = DriftModel(42, NO_DRIFT, manual).events_between(onset, onset)
    assert again == events
    t = to_hours(onset)
    before = model.params_at(np.array([t - 1]))
    for name, neutral in NEUTRAL.items():
        assert before[name][0] == neutral
    after = model.params_at(np.array([t + 24]))
    assert any(after[k][0] != NEUTRAL[k] for k in NEUTRAL)


# ---- data incidents ----------------------------------------------------------------------

FREQUENT = IncidentConfig(
    delay_day_probability=0.5,
    gap_day_probability=0.3,
    outlier_hour_probability=0.01,
    stuck_day_probability=0.3,
)


def test_incidents_are_off_by_default_in_the_simulator():
    df = EnergySimulator(1).load(hourly_index(START, END), now=END)
    assert len(df) == (30 * 24 + 1) * 8


def test_delayed_hours_appear_only_once_published():
    sim = EnergySimulator(9, incidents=FREQUENT)
    delays = [
        i
        for i in sim.incidents.incidents_between(START, END - timedelta(days=2), [])
        if i.kind == "delay"
    ]
    assert delays
    d = delays[0]
    late = d.start + timedelta(hours=int(d.detail["delay_hours"]))
    idx = hourly_index(d.start - timedelta(hours=3), d.start + timedelta(hours=3))
    early = sim.load(idx, now=d.start + timedelta(hours=1))
    assert d.start not in set(early.ts)
    published = sim.load(idx, now=late)
    assert d.start in set(published.ts)


def test_incidents_are_listed_and_damage_the_published_data():
    sim = EnergySimulator(9, incidents=FREQUENT)
    zones = list(ZONE_BASE_MW)
    found = sim.incidents.incidents_between(START, END, zones)
    assert {i.kind for i in found} == {"delay", "gap", "outlier", "stuck"}
    clean = EnergySimulator(9).load(hourly_index(START, END))
    dirty = sim.load(hourly_index(START, END))  # now=None: every delay is over
    assert len(dirty) < len(clean)  # gaps
    gap = next(i for i in found if i.kind == "gap")
    rows = dirty[(dirty.zone == gap.zone) & (dirty.ts == gap.start)]
    assert rows.empty
    # The national total is the sum of what was published.
    pivot = dirty.pivot(index="ts", columns="zone", values="total_load_mw")
    assert np.allclose(pivot[TOTAL_ZONE], pivot.drop(columns=TOTAL_ZONE).sum(axis=1), rtol=1e-6)


def test_extreme_temperatures_stay_physical():
    # Many heat waves and climate shifts: the extremes are compressed, never absurd.
    hot = DriftConfig(covariate=1.0, concept=0.0, forecast=0.0, supply=0.0)
    sim = EnergySimulator(13, hot)
    idx = hourly_index(datetime(2025, 6, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC))
    temps = np.concatenate(list(sim.weather.observed(idx).values()))
    assert temps.max() < 46.0 and temps.min() > -21.0


def test_climate_shift_stays_bounded_over_the_years():
    climate = DriftConfig(covariate=0.5, concept=0.0, forecast=0.0, supply=0.0)
    model = DriftModel(42, climate)
    hours = np.arange(to_hours(datetime(2016, 1, 1, tzinfo=UTC)), to_hours(YEARS[1]), 24.0)
    shift = model.params_at(hours)["temp_shift"]
    permanent = [e for e in model.events_between(*YEARS) if e.subtype == "climate_shift"]
    assert permanent
    assert all(abs(e.params["temp_shift"]) <= 1.5 for e in permanent)
    # Heat waves and cold spells add up temporarily, but the climate does not run away.
    assert abs(np.median(shift)) < 1.5
