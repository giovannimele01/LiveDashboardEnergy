"""The concrete data jobs: real refresh, demo tick, demo reset.

Each data mode writes to its own schema through an engine pinned to that schema.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine

from app.core.config import Settings
from app.core.db import get_engine
from app.core.modes import MODE_SCHEMA
from app.db.repositories.maintenance import truncate_demo_tables
from app.ingestion.loader import PostgresLoader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.registry import (
    INGESTION_TABLES,
    TABLES,
    DatasetPipeline,
    build_pipelines,
    demo_simulator,
)
from app.ingestion.tracking import SqlRunTracker
from app.services.refresh import JobResult

logger = logging.getLogger(__name__)

STEP = timedelta(hours=1)  # one tick = one simulated hour (the demo data granularity)


def _run_all(
    engine: Engine, pipelines: Sequence[DatasetPipeline], start: datetime, end: datetime
) -> dict[str, str | None]:
    loader = PostgresLoader(engine, TABLES)
    tracker = SqlRunTracker(engine)
    outcome: dict[str, str | None] = {}
    for p in pipelines:
        try:
            run_pipeline(p.dataset, p.source, p.transform, p.schema, loader, tracker, start, end)
            outcome[p.dataset] = None
        except Exception as exc:  # one dataset failing must not block the others
            outcome[p.dataset] = str(exc)
    return outcome


class IngestionJobs:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @staticmethod
    def _engine(mode: str) -> Engine:
        return get_engine(MODE_SCHEMA["demo" if mode == "demo" else "real"])

    def real_refresh(self) -> JobResult:
        """Re-ingest the rolling window from the real source."""
        end = datetime.now(UTC)
        start = end - timedelta(days=self._settings.refresh_window_days)
        pipelines = build_pipelines(self._settings, "real")
        return JobResult(_run_all(self._engine("real"), pipelines, start, end), end)

    def demo_advance(self, seed: int) -> JobResult:
        """Generate the next simulated hour, or the initial history if the demo is empty."""
        engine = self._engine("demo")
        pipelines = build_pipelines(self._settings, "demo", seed)
        loader = PostgresLoader(engine, TABLES)
        marks = [loader.last_watermark(p.dataset) for p in pipelines]
        present = [m for m in marks if m is not None]
        if len(present) < len(marks):
            end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
            start = end - timedelta(days=self._settings.demo_history_days)
            logger.info("Demo: generating history %s -> %s (seed %s)", start, end, seed)
        else:
            # Datasets share one simulated clock; a lagging dataset catches up here.
            start = min(present) + STEP
            end = max(present) + STEP
        return JobResult(_run_all(engine, pipelines, start, end), end)

    def demo_reset(self, seed: int) -> JobResult:
        """Delete all demo data and runs, then generate the history again with `seed`."""
        with self._engine("demo").begin() as conn:
            truncate_demo_tables(conn, INGESTION_TABLES)
        logger.info("Demo data deleted, regenerating with seed %s", seed)
        return self.demo_advance(seed)

    def drift_events(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Drift events of the demo simulator in [start, end] (ground truth for ML)."""
        events = demo_simulator(self._settings, seed).drift.events_between(start, end)
        return [
            {"onset": e.onset, "kind": e.kind, "ramp_hours": e.ramp_hours, "params": e.params}
            for e in events
        ]
