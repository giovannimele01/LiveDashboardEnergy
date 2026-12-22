import pytest

from app.services.data_mode import (
    CADENCE_OPTIONS_S,
    InvalidSettingError,
    JobRunningError,
    ModeNotSelectedError,
    ModeUnavailableError,
)
from tests.fakes import MemoryStore, make_service, wait_idle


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
    assert jobs.calls == [("demo_advance", 42)]  # first call bootstraps the history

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
    assert service.demo.cadence_s == CADENCE_OPTIONS_S[0]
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
    assert [c[0] for c in jobs.calls] == ["demo_advance"]


def test_changes_are_published():
    service, _, _, refresh = make_service()
    notifier = service._notifier  # RecordingNotifier from make_service
    service.set_mode("demo")
    wait_idle(refresh)
    types = [e["type"] for e in notifier.events]
    assert types[0] == "config_changed"
    assert notifier.events[0]["mode"] == "demo"
    assert "refresh_started" in types and "data_updated" in types
