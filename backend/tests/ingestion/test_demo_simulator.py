"""Demo simulator: seeded, stateless, hourly, valid, with recurring drift."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app.domain.energy import TOTAL_ZONE
from app.ingestion.sources.demo import noise
from app.ingestion.sources.demo.drift import NEUTRAL, DriftConfig, DriftModel
from app.ingestion.sources.demo.simulator import ZONE_BASE_MW, EnergySimulator, hourly_index
from app.ingestion.validation.schema import GENERATION_SCHEMA, LOAD_SCHEMA, validate

END = datetime(2026, 12, 22, 10, tzinfo=UTC)
START = END - timedelta(days=30)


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


def test_bulk_and_hour_by_hour_generation_match():
    """A 30-day backfill and the live ticks produce exactly the same values."""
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


def test_seed_changes_the_data():
    idx = hourly_index(START, END)
    a = EnergySimulator(1).load(idx)
    assert a.equals(EnergySimulator(1).load(idx))
    assert not a.equals(EnergySimulator(2).load(idx))


@pytest.mark.parametrize("seed", [0, 1, 42, 2**31 - 1])
def test_generated_data_passes_validation(seed):
    sim = EnergySimulator(seed)
    idx = hourly_index(START, END)
    load = validate(sim.load(idx), LOAD_SCHEMA)
    generation = validate(sim.generation(idx), GENERATION_SCHEMA)
    assert load.rejected.empty and generation.rejected.empty
    assert len(load.valid) == len(idx) * (len(ZONE_BASE_MW) + 1)
    assert len(generation.valid) == len(idx) * 6
    assert (generation.valid.generation_gwh >= 0).all()


def test_total_zone_is_sum_of_zones_and_values_are_plausible():
    df = EnergySimulator(42).load(hourly_index(START, END))
    pivot = df.pivot(index="ts", columns="zone", values="total_load_mw")
    zones = pivot.drop(columns=TOTAL_ZONE).sum(axis=1)
    assert np.allclose(pivot[TOTAL_ZONE], zones, rtol=1e-6)
    assert 10_000 < pivot[TOTAL_ZONE].min() and pivot[TOTAL_ZONE].max() < 70_000


def test_drift_events_recur_and_change_the_regime():
    cfg = DriftConfig(block_hours=7 * 24, probability=0.35)
    model = DriftModel(42, cfg)
    year = model.events_between(datetime(2026, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    # ~52 blocks x 0.35: drift happens "every now and then", not never and not always.
    assert 8 <= len(year) <= 30
    assert {e.kind for e in year} == {"sudden", "gradual"}
    for e in year:
        assert abs(e.params["load_level"] - 1.0) >= 0.05  # every drift is significant
        assert set(e.params) == set(NEUTRAL)

    sudden = next(e for e in year if e.kind == "sudden")
    t = sudden.onset.timestamp() / 3600
    after = model.params_at(np.array([t, t + 5]))
    assert after["load_level"][0] == pytest.approx(sudden.params["load_level"], abs=1e-4)
    assert after["load_level"][1] == pytest.approx(sudden.params["load_level"], abs=1e-4)

    gradual = next(e for e in year if e.kind == "gradual")
    t = gradual.onset.timestamp() / 3600
    mid = model.params_at(np.array([t + gradual.ramp_hours / 2]))["load_level"][0]
    before = model.params_at(np.array([t - 1]))["load_level"][0]
    assert (
        min(before, gradual.params["load_level"]) < mid < max(before, gradual.params["load_level"])
    )


def test_drift_does_not_depend_on_requested_window():
    model = DriftModel(7)
    hours = np.arange(495_000, 495_200, dtype=float)
    full = model.params_at(hours)
    part = model.params_at(hours[150:])
    for name in NEUTRAL:
        assert np.allclose(full[name][150:], part[name])


def test_without_drift_the_regime_stays_neutral():
    model = DriftModel(42, DriftConfig(probability=0.0))
    params = model.params_at(np.arange(495_000, 495_100, dtype=float))
    for name, neutral in NEUTRAL.items():
        assert np.all(params[name] == neutral)
