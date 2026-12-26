from datetime import UTC, date, datetime

from app.ml.detection import summary, windows


def _event(family: str, onset: datetime, duration: int | None = None) -> dict[str, object]:
    return {
        "family": family,
        "subtype": "x",
        "onset": onset,
        "ramp_hours": 24,
        "duration_hours": duration,
    }


EVENTS = [
    _event("concept", datetime(2026, 3, 1, 9, tzinfo=UTC)),  # permanent
    _event("covariate", datetime(2026, 3, 20, tzinfo=UTC), duration=120),
    _event("supply", datetime(2026, 4, 10, tzinfo=UTC)),
]


def test_windows_of_permanent_and_temporary_drifts():
    concept, heat, _ = windows(EVENTS)
    assert (concept.start, concept.end) == (date(2026, 3, 1), date(2026, 3, 30))
    assert (heat.start, heat.end) == (date(2026, 3, 20), date(2026, 3, 26))


def test_summary_counts_detections_delays_and_false_alarms():
    alarms = [
        (date(2026, 3, 4), "page_hinkley"),  # detects the concept drift, 3 days late
        (date(2026, 3, 21), "ks_load_rel_d1"),  # explained, but by another drift
        (date(2026, 4, 12), "skill_28d"),  # during a supply drift: false alarm
        (date(2026, 4, 12), "input_quality"),  # not a drift check: ignored
    ]
    out = summary(alarms, EVENTS, date(2026, 3, 1), date(2026, 4, 30))
    by_family = {f["family"]: f for f in out["families"]}
    assert by_family["concept"] == {
        "family": "concept",
        "drifts": 1,
        "detected": 1,
        "median_delay_days": 3.0,
    }
    assert by_family["covariate"]["detected"] == 0  # no temperature KS alarm
    concept = next(d for d in out["drifts"] if d["family"] == "concept")
    assert concept["detected_by"] == "page_hinkley" and concept["delay_days"] == 3
    assert [a["explained_by"] for a in out["alarms"]] == ["concept", "covariate", None]
    assert out["false_alarms"] == 1 and out["supply_drifts"] == 1


def test_iso_strings_are_accepted():
    event = {
        **_event("concept", datetime(2026, 3, 1, tzinfo=UTC)),
        "onset": "2026-03-01T00:00:00+00:00",
    }
    assert windows([event])[0].start == date(2026, 3, 1)
