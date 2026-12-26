import pytest

from app.ingestion.registry import DEMO_SIMULATOR_VERSION
from app.services.data_mode import (
    MIN_TICK_S,
    DemoNotActiveError,
    InvalidSettingError,
    JobRunningError,
    ModeNotSelectedError,
    ModeUnavailableError,
)
from tests.fakes import MemoryStore, make_service, wait_idle

CURRENT = {"cadence_s": 10, "seed": 42, "simulator_version": DEMO_SIMULATOR_VERSION}


def test_starts_without_a_mode_and_without_ticks():
    service, ticker, _, _ = make_service()
    assert service.mode is None
    assert service.schema() == "public"
    assert ticker.fn is None
    with pytest.raises(ModeNotSelectedError):
        service.refresh_now()


def test_real_mode_is_blocked_without_terna_credentials():
    service, _, _, _ = make_service()
    real = next(o for o in service.describe()["options"] if o["id"] == "real")
    assert real["available"] is False
    assert "TERNA_CLIENT_ID" in real["reason"]
    with pytest.raises(ModeUnavailableError):
        service.set_mode("real")
    assert service.mode is None


def test_real_mode_unlocks_with_credentials():
    service, ticker, jobs, refresh = make_service(with_terna=True)
    service.set_mode("real")
    assert service.schema() == "public"
    assert ticker.fn is None  # no periodic demo ticks on real data
    assert service.refresh_now() is True
    wait_idle(refresh)
    assert jobs.calls == [("real_refresh", None)]


def test_demo_mode_persists_schedules_and_generates_history():
    store = MemoryStore()
    service, ticker, jobs, refresh = make_service(store)
    service.set_mode("demo")
    wait_idle(refresh)

    assert service.schema() == "demo"
    assert store.data["data_mode"] == {"mode": "demo"}
    assert ticker.interval_s == 10
    # No data of the current simulator yet: the first job (re)generates the history.
    assert jobs.calls == [("demo_reset", 42)]
    assert store.data["demo"]["simulator_version"] == DEMO_SIMULATOR_VERSION

    ticker.fn()  # a scheduler tick advances one simulated hour
    wait_idle(refresh)
    assert jobs.calls[-1] == ("demo_advance", 42)


def test_cadence_and_pause_reschedule_the_ticker():
    store = MemoryStore()
    service, ticker, _, refresh = make_service(store)
    service.set_mode("demo")
    wait_idle(refresh)

    service.update_demo(cadence_s=3600)
    assert ticker.interval_s == 3600
    assert store.data["demo"]["cadence_s"] == 3600

    service.update_demo(paused=True)
    assert ticker.fn is None
    service.update_demo(paused=False)
    assert ticker.interval_s == 3600

    with pytest.raises(InvalidSettingError):
        service.update_demo(cadence_s=5)


def test_choice_survives_restart():
    store = MemoryStore()
    service, _, _, refresh = make_service(store)
    service.set_mode("demo")
    wait_idle(refresh)
    service.update_demo(cadence_s=60)

    restarted, ticker, _, _ = make_service(store)
    assert restarted.mode == "demo"
    assert restarted.demo.cadence_s == 60
    assert ticker.interval_s == 60


def test_persisted_real_mode_falls_back_when_credentials_are_gone():
    service, ticker, _, _ = make_service(MemoryStore({"data_mode": {"mode": "real"}}))
    assert service.mode is None
    assert ticker.fn is None


def test_invalid_persisted_cadence_falls_back_to_default():
    service, _, _, _ = make_service(MemoryStore({"demo": {"cadence_s": 7, "seed": 3}}))
    assert service.demo.cadence_s == 10  # the default, not the fastest option
    assert service.demo.seed == 3


def test_reset_uses_given_or_random_seed():
    store = MemoryStore()
    service, _, jobs, refresh = make_service(store)
    assert service.reset_demo(1234) == 1234
    wait_idle(refresh)
    assert jobs.calls[-1] == ("demo_reset", 1234)
    assert store.data["demo"]["seed"] == 1234

    seed = service.reset_demo()
    wait_idle(refresh)
    assert jobs.calls[-1] == ("demo_reset", seed)

    with pytest.raises(InvalidSettingError):
        service.reset_demo(-1)


def test_reset_is_refused_while_a_job_runs():
    service, _, jobs, refresh = make_service()
    jobs.gate.clear()  # jobs block until released
    service.set_mode("demo")  # starts the bootstrap job
    assert refresh.running
    with pytest.raises(JobRunningError):
        service.reset_demo(1)
    assert service.refresh_now() is False  # a tick is skipped too
    jobs.gate.set()
    wait_idle(refresh)
    assert [c[0] for c in jobs.calls] == ["demo_reset"]


def test_changes_are_published():
    service, _, _, refresh = make_service()
    notifier = service._notifier  # RecordingNotifier from make_service
    service.set_mode("demo")
    wait_idle(refresh)
    types = [e["type"] for e in notifier.events]
    assert types[0] == "config_changed"
    assert notifier.events[0]["mode"] == "demo"
    assert "refresh_started" in types and "data_updated" in types


def test_demo_data_of_the_current_simulator_is_kept():
    store = MemoryStore({"data_mode": {"mode": "demo"}, "demo": dict(CURRENT)})
    service, _, jobs, refresh = make_service(store)
    assert service.refresh_now()
    wait_idle(refresh)
    assert jobs.calls == [("demo_advance", 42)]


def test_demo_data_of_an_older_simulator_is_regenerated_once():
    old = {**CURRENT, "simulator_version": 1}
    store = MemoryStore({"data_mode": {"mode": "demo"}, "demo": old})
    service, _, jobs, refresh = make_service(store)
    service.refresh_now()
    wait_idle(refresh)
    service.refresh_now()
    wait_idle(refresh)
    assert jobs.calls == [("demo_reset", 42), ("demo_advance", 42)]
    assert store.data["demo"]["simulator_version"] == DEMO_SIMULATOR_VERSION


def test_trigger_drift_only_in_demo_mode():
    service, _, jobs, refresh = make_service()
    with pytest.raises(DemoNotActiveError):
        service.trigger_drift("concept")
    service.set_mode("demo")
    wait_idle(refresh)
    with pytest.raises(InvalidSettingError):
        service.trigger_drift("unknown")
    event = service.trigger_drift("concept")
    assert event["source"] == "manual"
    assert ("trigger_drift", "concept") in jobs.calls
    published = [e for e in service._notifier.events if e["type"] == "drift_triggered"]
    assert published and published[0]["event"]["family"] == "concept"


def test_sim_now_only_in_demo_mode():
    service, _, _, refresh = make_service()
    assert service.sim_now() is None
    service.set_mode("demo")
    wait_idle(refresh)
    assert service.sim_now() is not None


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _fast_demo() -> tuple:
    clock = FakeClock()
    store = MemoryStore({"demo": {**CURRENT, "cadence_s": 1}, "data_mode": {"mode": "demo"}})
    service, ticker, jobs, refresh = make_service(store, clock=clock)
    return service, ticker, jobs, refresh, clock


def test_presentation_speed_ticks_every_few_seconds_and_generates_the_hours_due():
    service, ticker, jobs, refresh, clock = _fast_demo()
    assert ticker.interval_s == MIN_TICK_S
    assert service.describe()["demo"]["step_hours"] == MIN_TICK_S
    ticker.fn()  # first tick after the schedule: one hour
    wait_idle(refresh)
    for elapsed in (3.0, 3.4, 2.7):  # jittery scheduler
        clock.now += elapsed
        ticker.fn()
        wait_idle(refresh)
    assert jobs.hours == [1, 3, 3, 3]  # 9.1 s -> 9 hours, the fractions are carried over


def test_a_slow_tick_is_recovered_without_piling_up_a_backlog():
    service, ticker, jobs, refresh, clock = _fast_demo()
    ticker.fn()
    wait_idle(refresh)
    jobs.gate.clear()  # the next job hangs
    clock.now += 3
    ticker.fn()
    for _ in range(5):  # skipped while the job runs, time keeps counting
        clock.now += 3
        ticker.fn()
    jobs.gate.set()
    wait_idle(refresh)
    clock.now += 3
    ticker.fn()
    wait_idle(refresh)
    assert jobs.hours == [1, 3, 2 * MIN_TICK_S]  # capped at two tick intervals


def test_slower_cadences_still_generate_one_hour_per_tick():
    store = MemoryStore({"demo": CURRENT, "data_mode": {"mode": "demo"}})
    clock = FakeClock()
    service, ticker, jobs, refresh = make_service(store, clock=clock)
    assert ticker.interval_s == 10 and service.describe()["demo"]["step_hours"] == 1
    for _ in range(3):
        clock.now += 25  # even if the ticks are late
        ticker.fn()
        wait_idle(refresh)
    assert jobs.hours == [1, 1, 1]


def test_demo_world_changes_at_every_reset_and_survives_restarts():
    store = MemoryStore()
    service, _, _, refresh = make_service(store)
    assert service.world_id() is None  # no mode chosen: no forecast
    service.set_mode("demo")
    wait_idle(refresh)
    first = service.world_id()
    assert first and store.data["demo"]["world_id"] == first

    again, *_ = make_service(store)
    assert again.world_id() == first

    service.reset_demo(seed=3)
    wait_idle(refresh)
    assert service.world_id() not in (None, first)


def test_demo_created_before_world_ids_gets_one():
    store = MemoryStore({"demo": {"cadence_s": 10, "seed": 1, "paused": False}})
    make_service(store)
    assert store.data["demo"]["world_id"]
