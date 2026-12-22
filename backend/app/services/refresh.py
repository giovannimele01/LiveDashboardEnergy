"""Refresh job: re-ingest the rolling window for every dataset, one job at a time."""

import logging
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

from app.core.config import get_settings
from app.core.db import get_engine
from app.ingestion.loader import PostgresLoader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.registry import TABLES, build_pipelines
from app.ingestion.tracking import SqlRunTracker

logger = logging.getLogger(__name__)


@dataclass
class RefreshState:
    running: bool = False
    status: str = "idle"  # idle | running | success | partial | failed
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    datasets: dict[str, str] = field(default_factory=dict)  # dataset -> success|failed


def ingest_all() -> dict[str, str | None]:
    """Run every registered pipeline over the rolling window. Returns dataset -> error."""
    settings = get_settings()
    end = datetime.now(UTC)
    start = end - timedelta(days=settings.refresh_window_days)
    engine = get_engine()
    loader = PostgresLoader(engine, TABLES)
    tracker = SqlRunTracker(engine)
    outcome: dict[str, str | None] = {}
    for p in build_pipelines(settings):
        try:
            run_pipeline(p.dataset, p.source, p.transform, p.schema, loader, tracker, start, end)
            outcome[p.dataset] = None
        except Exception as exc:  # one dataset failing must not block the others
            outcome[p.dataset] = str(exc)
    return outcome


class RefreshService:
    def __init__(self, job: Callable[[], dict[str, str | None]] = ingest_all) -> None:
        self._job = job
        self._lock = threading.Lock()
        self._state = RefreshState()
        self._state_lock = threading.Lock()

    def start(self) -> bool:
        """Start the job in background. False if a job is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        with self._state_lock:
            self._state = RefreshState(running=True, status="running", started_at=datetime.now(UTC))
        threading.Thread(target=self._run, name="refresh-job", daemon=True).start()
        return True

    def _run(self) -> None:
        status, error, per_dataset = "failed", None, {}
        try:
            outcome = self._job()
            per_dataset = {k: ("failed" if v else "success") for k, v in outcome.items()}
            errors = {k: v for k, v in outcome.items() if v}
            if not errors:
                status = "success"
            else:
                status = "partial" if len(errors) < len(outcome) else "failed"
                error = "; ".join(f"{k}: {v}" for k, v in errors.items())
        except Exception as exc:
            logger.exception("Refresh job failed")
            error = str(exc)
        finally:
            with self._state_lock:
                self._state = RefreshState(
                    running=False,
                    status=status,
                    started_at=self._state.started_at,
                    finished_at=datetime.now(UTC),
                    error=error,
                    datasets=per_dataset,
                )
            self._lock.release()

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return asdict(self._state)


@lru_cache
def get_refresh_service() -> RefreshService:
    return RefreshService()
