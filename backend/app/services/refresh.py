"""Runs data jobs (refresh, demo tick, demo reset) one at a time, in background.

The runner only knows that a job loads datasets and may fail: what the job does (call the
Terna API, run the demo simulator...) is decided by the caller.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.services.notifier import Notifier, NullNotifier

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobResult:
    errors: dict[str, str | None]  # dataset -> error message, None when loaded
    last_data_ts: datetime | None = None


Job = Callable[[], JobResult]
# Called after every job with (mode, kind, status), e.g. to run the forecast on new data.
JobListener = Callable[[str | None, str | None, str], None]


@dataclass
class RefreshState:
    running: bool = False
    status: str = "idle"  # idle | running | success | partial | failed
    kind: str | None = None  # refresh | demo_tick | demo_reset
    mode: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    datasets: dict[str, str] = field(default_factory=dict)  # dataset -> success|failed


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class RefreshService:
    def __init__(self, notifier: Notifier | None = None) -> None:
        self._notifier = notifier or NullNotifier()
        self._lock = threading.Lock()
        self._state = RefreshState()
        self._state_lock = threading.Lock()
        self._listeners: list[JobListener] = []

    def add_listener(self, listener: JobListener) -> None:
        self._listeners.append(listener)

    @property
    def running(self) -> bool:
        return self._lock.locked()

    def start(self, job: Job, *, mode: str, kind: str = "refresh") -> bool:
        """Start the job in background. False if a job is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        with self._state_lock:
            self._state = RefreshState(
                running=True, status="running", kind=kind, mode=mode, started_at=datetime.now(UTC)
            )
        self._notifier.publish({"type": "refresh_started", "mode": mode, "kind": kind})
        threading.Thread(target=self._run, args=(job,), name=f"job-{kind}", daemon=True).start()
        return True

    def _run(self, job: Job) -> None:
        status, error, per_dataset, last_ts = "failed", None, {}, None
        try:
            result = job()
            last_ts = result.last_data_ts
            per_dataset = {k: ("failed" if v else "success") for k, v in result.errors.items()}
            errors = {k: v for k, v in result.errors.items() if v}
            if not errors:
                status = "success"
            else:
                status = "partial" if len(errors) < len(result.errors) else "failed"
                error = "; ".join(f"{k}: {v}" for k, v in errors.items())
        except Exception as exc:
            logger.exception("Job failed")
            error = str(exc)
        finally:
            with self._state_lock:
                started = self._state
                self._state = RefreshState(
                    running=False,
                    status=status,
                    kind=started.kind,
                    mode=started.mode,
                    started_at=started.started_at,
                    finished_at=datetime.now(UTC),
                    error=error,
                    datasets=per_dataset,
                )
            try:  # notify before releasing, so events of consecutive jobs keep their order
                self._notify_end(started, status, error, per_dataset, last_ts)
            finally:
                self._lock.release()
            for listener in self._listeners:
                try:
                    listener(started.mode, started.kind, status)
                except Exception:
                    logger.exception("Job listener failed")

    def _notify_end(
        self,
        started: RefreshState,
        status: str,
        error: str | None,
        per_dataset: dict[str, str],
        last_ts: datetime | None,
    ) -> None:
        base = {"mode": started.mode, "kind": started.kind}
        if status == "failed":
            self._notifier.publish({"type": "refresh_failed", **base, "error": error})
            return
        self._notifier.publish(
            {
                "type": "data_updated",
                **base,
                "status": status,
                "datasets": [k for k, v in per_dataset.items() if v == "success"],
                "last_data_ts": _iso(last_ts),
            }
        )

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return asdict(self._state)
