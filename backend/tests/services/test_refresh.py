import threading
from datetime import UTC, datetime
from typing import Any

from app.services.refresh import JobResult, RefreshService


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def publish(self, event: dict[str, Any]) -> None:
        self.events.append(event)


def _wait_idle(service: RefreshService) -> dict:
    for _ in range(200):
        snap = service.snapshot()
        if not snap["running"]:
            return snap
        threading.Event().wait(0.01)
    raise AssertionError("job did not finish")


def test_rejects_concurrent_jobs_and_reports_success():
    gate = threading.Event()
    last = datetime(2026, 1, 1, tzinfo=UTC)

    def job() -> JobResult:
        gate.wait(2)
        return JobResult({"load": None, "generation": None}, last)

    notifier = RecordingNotifier()
    service = RefreshService(notifier)
    assert service.start(job, mode="demo", kind="demo_tick") is True
    assert service.running
    assert service.start(job, mode="demo") is False  # already running
    gate.set()
    snap = _wait_idle(service)
    assert snap["status"] == "success"
    assert snap["kind"] == "demo_tick"
    assert snap["datasets"] == {"load": "success", "generation": "success"}
    assert [e["type"] for e in notifier.events] == ["refresh_started", "data_updated"]
    assert notifier.events[1]["datasets"] == ["load", "generation"]
    assert notifier.events[1]["last_data_ts"] == last.isoformat()

    assert service.start(job, mode="demo") is True  # lock released
    _wait_idle(service)


def test_partial_failure_still_notifies_loaded_datasets():
    notifier = RecordingNotifier()
    service = RefreshService(notifier)
    service.start(lambda: JobResult({"load": None, "generation": "HTTP 500"}), mode="real")
    snap = _wait_idle(service)
    assert snap["status"] == "partial"
    assert "generation: HTTP 500" in snap["error"]
    assert notifier.events[-1]["type"] == "data_updated"
    assert notifier.events[-1]["datasets"] == ["load"]


def test_job_exception_notifies_failure():
    def job() -> JobResult:
        raise RuntimeError("boom")

    notifier = RecordingNotifier()
    service = RefreshService(notifier)
    service.start(job, mode="real")
    snap = _wait_idle(service)
    assert snap["status"] == "failed"
    assert notifier.events[-1] == {
        "type": "refresh_failed",
        "mode": "real",
        "kind": "refresh",
        "error": "boom",
    }


def test_listeners_run_after_every_job():
    seen: list[tuple[object, object, str]] = []
    service = RefreshService()
    service.add_listener(lambda mode, kind, status: seen.append((mode, kind, status)))
    service.add_listener(lambda *_: 1 / 0)  # a failing listener does not stop the others
    service.add_listener(lambda mode, kind, status: seen.append(("second", kind, status)))
    service.start(lambda: JobResult({"load": None}), mode="demo", kind="demo_tick")
    for _ in range(300):
        if len(seen) == 2:
            break
        threading.Event().wait(0.01)
    assert seen == [("demo", "demo_tick", "success"), ("second", "demo_tick", "success")]
