"""In-memory fakes for the data mode service: no database, no scheduler threads."""

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import SecretStr

from app.core.config import Settings
from app.services.data_mode import DataModeService
from app.services.refresh import JobResult, RefreshService


class MemoryStore:
    def __init__(self, data: dict[str, dict[str, Any]] | None = None) -> None:
        self.data = dict(data or {})

    def get(self, key: str) -> dict[str, Any] | None:
        return self.data.get(key)

    def put(self, key: str, value: dict[str, Any]) -> None:
        self.data[key] = dict(value)


class FakeTicker:
    def __init__(self) -> None:
        self.interval_s: int | None = None
        self.fn: Callable[[], None] | None = None

    def schedule(self, interval_s: int, fn: Callable[[], None]) -> None:
        self.interval_s, self.fn = interval_s, fn

    def cancel(self) -> None:
        self.interval_s, self.fn = None, None


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def publish(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class FakeJobs:
    LAST = datetime(2026, 12, 22, 10, tzinfo=UTC)

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.hours: list[int] = []
        self.gate = threading.Event()
        self.gate.set()

    def _done(self) -> JobResult:
        self.gate.wait(2)
        return JobResult({"load": None, "generation": None}, self.LAST)

    def real_refresh(self) -> JobResult:
        self.calls.append(("real_refresh", None))
        return self._done()

    def demo_advance(self, seed: int, hours: int = 1) -> JobResult:
        self.calls.append(("demo_advance", seed))
        self.hours.append(hours)
        return self._done()

    def demo_reset(self, seed: int) -> JobResult:
        self.calls.append(("demo_reset", seed))
        return self._done()

    def drift_events(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [self._event(seed, "covariate", start)]

    def data_incidents(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return [{"kind": "gap", "zone": "NORD", "start": start, "hours": 2, "detail": {}}]

    def trigger_drift(self, seed: int, family: str) -> dict[str, Any]:
        self.calls.append(("trigger_drift", family))
        return self._event(seed, family, self.LAST, source="manual")

    def sim_now(self) -> datetime | None:
        return self.LAST

    @staticmethod
    def _event(seed: int, family: str, onset: datetime, source: str = "random") -> dict[str, Any]:
        return {
            "family": family,
            "subtype": "test",
            "onset": onset,
            "kind": "sudden",
            "ramp_hours": 1,
            "duration_hours": None,
            "params": {"seed": float(seed)},
            "source": source,
        }


def make_settings(with_terna: bool = False, **overrides: Any) -> Settings:
    creds = (
        {"terna_client_id": SecretStr("id"), "terna_client_secret": SecretStr("secret")}
        if with_terna
        else {"terna_client_id": None, "terna_client_secret": None}
    )
    return Settings(_env_file=None, **{**creds, **overrides})  # type: ignore[call-arg]


def make_service(
    store: MemoryStore | None = None,
    with_terna: bool = False,
    notifier: Any = None,
    clock: Callable[[], float] | None = None,
) -> tuple[DataModeService, FakeTicker, FakeJobs, RefreshService]:
    notifier = notifier or RecordingNotifier()
    refresh = RefreshService(notifier)
    ticker, jobs = FakeTicker(), FakeJobs()
    service = DataModeService(
        make_settings(with_terna),
        store or MemoryStore(),
        refresh,
        ticker,
        notifier,
        jobs,
        **({"clock": clock} if clock else {}),
    )
    service.load()
    return service, ticker, jobs, refresh


def wait_idle(refresh: RefreshService) -> dict[str, Any]:
    for _ in range(300):
        snap = refresh.snapshot()
        if not snap["running"]:
            return snap
        threading.Event().wait(0.01)
    raise AssertionError("job did not finish")
