"""The forecast service on PostgreSQL: first training with backfill, daily forecast,
fallback, API reads. Synthetic data in the demo schema, in-memory model registry."""

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine, text

from app.core import db as app_db
from app.db.models import ML_TABLES
from app.db.repositories.maintenance import truncate_demo_tables
from app.ingestion.registry import INGESTION_TABLES
from app.ml.features import decision_time
from app.ml.registry import InMemoryRegistry, ModelRegistry
from app.services.forecast import ForecastService, MlNotAvailableError
from app.services.retraining import UnknownVersionError
from tests.fakes import RecordingNotifier, make_settings
from tests.ml.synthetic import frames

TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not set"),
]

NOW = datetime(2026, 4, 20, 12, tzinfo=UTC)  # 14:00 in Rome: the decision of Apr 20 is due
TABLES = (*INGESTION_TABLES, *ML_TABLES)


def _empty(engine: Engine) -> None:
    with engine.begin() as conn:
        truncate_demo_tables(conn, TABLES)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def demo(migrated: None) -> Iterator[Engine]:
    engine = app_db.get_engine("demo")
    _empty(engine)
    load, obs, fc = frames(date(2026, 1, 5), 120)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO load (ts, zone, total_load_mw) VALUES (:ts, :zone, :total_load_mw)"),
            load.to_dict("records"),
        )
        conn.execute(
            text(
                "INSERT INTO weather_observation (ts, zone, temperature_c) "
                "VALUES (:ts, :zone, :temperature_c)"
            ),
            obs.to_dict("records"),
        )
        conn.execute(
            text(
                "INSERT INTO weather_forecast (issued_at, available_at, ts, zone, temperature_c) "
                "VALUES (:issued_at, :available_at, :ts, :zone, :temperature_c)"
            ),
            fc.to_dict("records"),
        )
    yield engine
    _empty(engine)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.monotonic = 0.0

    def __call__(self) -> datetime:
        return self.now


def _service(
    engine: Engine,
    clock: Clock,
    notifier: RecordingNotifier,
    registry: ModelRegistry | None = None,
    world: str | None = "w1",
    **settings: object,
) -> ForecastService:
    registries: dict[str, ModelRegistry] = {}

    def factory(name: str) -> ModelRegistry:
        return registries.setdefault(name, registry or InMemoryRegistry())

    return ForecastService(
        make_settings(ml_train_window_days=60, ml_backfill_weeks=2, **settings),
        notifier,
        engine,
        data_clock=clock,
        world=lambda: world,
        registry_factory=factory,
        background=False,
        clock=lambda: clock.monotonic,
    )


def _forecasts(engine: Engine, where: str = "true") -> list[dict[str, object]]:
    sql = f"SELECT issued_at, kind, model FROM load_forecasts WHERE {where}"
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql)).mappings()]


def _runs(engine: Engine) -> list[dict[str, object]]:
    with engine.connect() as conn:
        sql = "SELECT kind, status, model_version, details FROM ml_runs ORDER BY id"
        return [dict(r) for r in conn.execute(text(sql)).mappings()]


@pytest.fixture
def clean(demo: Engine) -> Engine:
    with demo.begin() as conn:
        truncate_demo_tables(conn, ML_TABLES)  # type: ignore[arg-type]
    return demo


def test_first_training_backfills_promotes_and_forecasts(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    service = _service(clean, clock, notifier)
    assert service.trigger()

    runs = _runs(clean)
    assert [r["kind"] for r in runs] == ["training", "forecast"]
    assert all(r["status"] == "success" for r in runs)
    training = runs[0]["details"]
    assert training["promoted"] is True and training["folds"] == 2
    assert runs[1]["model_version"] == "1"

    backfilled = {r["issued_at"] for r in _forecasts(clean, "kind = 'backfill'")}
    assert min(backfilled) == decision_time(date(2026, 4, 6))
    assert max(backfilled) == decision_time(date(2026, 4, 19))
    live = _forecasts(clean, "kind = 'live'")
    assert len(live) == 24 and {r["model"] for r in live} == {"1"}
    assert {r["issued_at"] for r in live} == {decision_time(date(2026, 4, 20))}

    types = [e["type"] for e in notifier.events]
    assert "ml_progress" in types
    assert types.index("model_promoted") < types.index("forecast_issued")

    # Same data clock: nothing more to do. Next day after 10:00: one more forecast.
    service.trigger()
    assert len(_runs(clean)) == 2
    clock.now += timedelta(days=1)
    service.trigger()
    assert [r["kind"] for r in _runs(clean)] == ["training", "forecast", "forecast"]

    # The system was down for 3 days: only the latest day is forecast, no late "live" days.
    clock.now += timedelta(days=3)
    service.trigger()
    issued = sorted({r["issued_at"] for r in _forecasts(clean, "kind = 'live'")})
    assert issued[-2:] == [decision_time(date(2026, 4, 21)), decision_time(date(2026, 4, 24))]


def test_series_and_models_for_the_api(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    service = _service(clean, clock, notifier)
    service.trigger()

    series = service.series(None, None)
    assert series["end"] == datetime(2026, 4, 21, 22, tzinfo=UTC)  # end of Apr 21 in Rome
    points = series["points"]
    assert len(points) == 14 * 24
    last = points[-1]
    assert last["kind"] == "live" and last["model"] == "1"
    assert last["forecast_mw"] and last["naive_mw"] and last["actual_mw"]
    assert all(p["quality_notes"] is None for p in points)  # NULL, never the text "NaN"
    week = service.series(None, None, days=7)
    assert week["end"] == series["end"] and len(week["points"]) == 7 * 24

    models = service.models()
    assert models["champion"] == "1" and models["world_id"] == "w1"
    assert models["versions"][0]["tags"]["reason"] == "initial"
    assert [r["kind"] for r in models["runs"]] == ["forecast", "training"]

    with pytest.raises(ValueError):
        service.series(NOW, NOW - timedelta(days=1))


class BrokenRegistry(InMemoryRegistry):
    def champion(self):  # type: ignore[no-untyped-def]
        raise ConnectionError("tracking server down")


def test_registry_down_publishes_the_benchmark_and_retries_training_later(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    service = _service(clean, clock, notifier, registry=BrokenRegistry())
    service.trigger()

    runs = _runs(clean)
    assert [r["kind"] for r in runs] == ["forecast"]  # no training without the registry
    assert runs[0]["details"]["fallback_hours"] == 24
    assert "registry" in runs[0]["details"]["notes"][0]
    assert {r["kind"] for r in _forecasts(clean)} == {"fallback"}

    clock.now += timedelta(days=1)
    clock.monotonic += 61  # the registry is asked again after a minute
    service.trigger()
    assert len(_runs(clean)) == 2


def test_not_available_outside_demo(clean):
    service = _service(clean, Clock(NOW), RecordingNotifier(), world=None)
    assert service.trigger() is False
    with pytest.raises(MlNotAvailableError):
        service.models()
    disabled = _service(clean, Clock(NOW), RecordingNotifier(), ml_enabled=False)
    assert disabled.trigger() is False


def _checks(engine: Engine) -> list[dict[str, object]]:
    sql = "SELECT day, name, family, value, alert, raised FROM ml_checks ORDER BY day, name"
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql)).mappings()]


def test_monitoring_evaluates_complete_days_and_checks_the_inputs(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    service = _service(clean, clock, notifier)
    service.trigger()

    # Evaluated: the backfill days whose actual load is complete 24 h after their end.
    scores = service.scores(None, None)
    days = [s["target_day"] for s in scores]
    assert days[0] == date(2026, 4, 7) and days[-1] == date(2026, 4, 18)
    assert all(s["hours"] == 24 and s["mape"] > 0 for s in scores)
    assert scores[-1]["days_7d"] == 7 and scores[-1]["skill_7d"] is not None

    checks = _checks(clean)
    names = {c["name"] for c in checks}
    assert names == {
        "skill_28d",
        "page_hinkley",
        "input_quality",
        "ks_temp_fc",
        "ks_load_rel_d1",
        "ks_temp_err",
    }
    skill = [c for c in checks if c["name"] == "skill_28d"]
    assert len(skill) == 12 and skill[-1]["value"] is None  # fewer than 14 evaluated days
    ks = [c for c in checks if c["name"].startswith("ks_")]
    assert {c["day"] for c in ks} == {date(2026, 4, 20)}  # at the live forecast
    assert all(0 <= c["value"] <= 1 for c in ks)
    quality = [c for c in checks if c["name"] == "input_quality"]
    assert quality[0]["alert"] is False

    # One more day: one more evaluated day, checks not duplicated.
    clock.now += timedelta(days=1)
    service.trigger()
    assert service.scores(None, None)[-1]["target_day"] == date(2026, 4, 19)
    assert len(service.checks(None, None, "ks_temp_fc")) == 2
    with pytest.raises(ValueError):
        service.checks(None, None, "unknown")


def test_an_ongoing_alarm_is_raised_once(clean):
    notifier = RecordingNotifier()
    service = _service(clean, Clock(NOW), notifier)
    monitor = service.monitor
    for day in (1, 2, 3, 12):
        monitor.input_quality(date(2026, 4, day), fallback_hours=24, degraded=False, notes=[])
    monitor.input_quality(date(2026, 4, 13), fallback_hours=0, degraded=False, notes=[])
    raised = [c["day"] for c in _checks(clean) if c["raised"]]
    assert raised == [date(2026, 4, 1), date(2026, 4, 12)]  # quiet period of 7 days
    alerts = [e for e in notifier.events if e["type"] == "ml_alert"]
    assert [a["day"] for a in alerts] == ["2026-04-01", "2026-04-12"]
    assert [a["day"] for a in service.alerts()] == [date(2026, 4, 12), date(2026, 4, 1)]


def _retrainings(engine: Engine) -> list[dict[str, object]]:
    return [r for r in _runs(engine) if r["kind"] == "retraining"]


def test_weekly_retraining_registers_a_challenger_and_promotes_it_only_if_better(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    registry = InMemoryRegistry()
    service = _service(clean, clock, notifier, registry=registry)
    service.trigger()
    assert _retrainings(clean) == []  # the first training is recent

    clock.now += timedelta(days=7)
    service.trigger()
    (retraining,) = _retrainings(clean)
    details = retraining["details"]
    assert retraining["status"] == "success" and details["trigger"] == "weekly"
    assert details["days_compared"] >= 7 and details["decision"]
    versions = registry.versions()
    assert [v.version for v in versions] == ["1", "2"]
    status = versions[1].tags["status"]
    assert status == ("promoted" if details["promoted"] else "rejected")
    champion = registry.champion()
    assert champion is not None
    assert champion[0].version == ("2" if details["promoted"] else "1")
    assert any(e["type"] == "model_trained" for e in notifier.events)

    # Retrained recently: nothing until the next week.
    clock.now += timedelta(days=1)
    service.trigger()
    assert len(_retrainings(clean)) == 1


def _raise_alarm(engine: Engine, day: date, name: str = "page_hinkley") -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ml_checks (day, name, family, value, threshold, alert, raised, "
                "created_at) VALUES (:day, :name, 'concept', 20, 9, true, true, now()) "
                "ON CONFLICT (day, name) DO UPDATE SET raised = true, alert = true"
            ),
            {"day": day, "name": name},
        )


def test_a_concept_alarm_starts_a_retraining_after_the_cooldown(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    service = _service(clean, clock, notifier)
    service.trigger()
    _raise_alarm(clean, date(2026, 4, 21))

    clock.now += timedelta(days=2)  # within the cooldown of 3 days
    service.trigger()
    assert _retrainings(clean) == []

    clock.now += timedelta(days=2)
    service.trigger()
    (retraining,) = _retrainings(clean)
    assert retraining["details"]["trigger"] in ("page_hinkley", "skill_28d")


def test_manual_rollback_pauses_automatic_promotions(clean):
    clock, notifier = Clock(NOW), RecordingNotifier()
    registry = InMemoryRegistry()
    service = _service(clean, clock, notifier, registry=registry)
    service.trigger()
    clock.now += timedelta(days=7)
    service.trigger()  # version 2 (promoted or not)
    registry.set_champion("2")

    models = service.promote("1")
    assert models["champion"] == "1"
    rollback = [r for r in _runs(clean) if r["kind"] == "rollback"][-1]
    assert rollback["details"]["previous"] == "2"
    assert rollback["details"]["pause_until"] == "2026-05-04"
    assert notifier.events[-1] == {"type": "model_promoted", "version": "1", "reason": "manual"}

    clock.now += timedelta(days=7)  # weekly retraining during the pause
    service.trigger()
    last = _retrainings(clean)[-1]["details"]
    assert last["promoted"] is False and "sospese" in last["decision"]
    champion = registry.champion()
    assert champion is not None and champion[0].version == "1"

    with pytest.raises(UnknownVersionError):
        service.promote("99")


def test_detection_compares_alarms_with_the_true_drifts(clean):
    concept = {
        "family": "concept",
        "subtype": "load_level",
        "onset": datetime(2026, 4, 10, 9, tzinfo=UTC),
        "ramp_hours": 1,
        "duration_hours": None,
    }
    service = ForecastService(
        make_settings(),
        RecordingNotifier(),
        clean,
        data_clock=lambda: NOW,
        world=lambda: "w1",
        registry_factory=lambda name: InMemoryRegistry(),
        background=False,
        drift_events=lambda start, end: [concept],
    )
    _raise_alarm(clean, date(2026, 4, 12))
    out = service.detection(None, None)
    assert out["last"] == date(2026, 4, 20)
    assert out["drifts"][0]["detected_by"] == "page_hinkley"
    assert out["drifts"][0]["delay_days"] == 2
    assert out["false_alarms"] == 0
    with pytest.raises(MlNotAvailableError):
        _service(clean, Clock(NOW), RecordingNotifier()).detection(None, None)
