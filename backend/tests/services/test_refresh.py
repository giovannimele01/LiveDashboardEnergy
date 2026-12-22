import threading

from app.services.refresh import RefreshService


def _wait_idle(service: RefreshService) -> dict:
    for _ in range(200):
        snap = service.snapshot()
        if not snap["running"]:
            return snap
        threading.Event().wait(0.01)
    raise AssertionError("refresh did not finish")


def test_refresh_rejects_concurrent_jobs_and_reports_success():
    gate = threading.Event()

    def job():
        gate.wait(2)
        return {"load": None, "generation": None}

    service = RefreshService(job=job)
    assert service.start() is True
    assert service.start() is False  # already running
    gate.set()
    snap = _wait_idle(service)
    assert snap["status"] == "success"
    assert snap["datasets"] == {"load": "success", "generation": "success"}
    assert service.start() is True  # lock released
    _wait_idle(service)


def test_refresh_partial_failure():
    service = RefreshService(job=lambda: {"load": None, "generation": "HTTP 500"})
    service.start()
    snap = _wait_idle(service)
    assert snap["status"] == "partial"
    assert "generation: HTTP 500" in snap["error"]
