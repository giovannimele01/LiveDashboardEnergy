"""The concrete data jobs: real refresh, demo tick, demo bootstrap and reset.

Each data mode writes to its own schema through an engine pinned to that schema.
"""

import logging
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine

from app.core.config import Settings
from app.core.db import get_engine
from app.core.modes import MODE_SCHEMA
from app.db.models import LoadForecast, MlRun
from app.db.repositories.drift_overrides import add_override, list_overrides
from app.db.repositories.maintenance import truncate_demo_tables
from app.ingestion.loader import PostgresLoader
from app.ingestion.pipeline import run_pipeline
from app.ingestion.registry import (
    CLOCK_DATASETS,
    INGESTION_TABLES,
    TABLES,
    WATERMARK_COLUMNS,
    DatasetPipeline,
    build_pipelines,
    demo_simulator,
)
from app.ingestion.sources.demo.drift import FAMILIES, ManualEvent
from app.ingestion.sources.demo.quality import MAX_DELAY_H
from app.ingestion.sources.demo.simulator import ZONE_BASE_MW, EnergySimulator
from app.ingestion.tracking import SqlRunTracker
from app.services.notifier import Notifier, NullNotifier
from app.services.refresh import JobResult

logger = logging.getLogger(__name__)

STEP = timedelta(hours=1)  # one tick = one simulated hour (the demo data granularity)
# Every tick re-extracts the last day, so that late-published hours are picked up
# (cheap: the upsert is idempotent). Bootstrap chunks overlap by the same amount.
REINGEST = timedelta(hours=MAX_DELAY_H)
CHUNK = timedelta(days=30)


class UnknownFamilyError(ValueError):
    pass


class NoDemoDataError(RuntimeError):
    pass


def _run_all(
    engine: Engine, pipelines: Sequence[DatasetPipeline], start: datetime, end: datetime
) -> dict[str, str | None]:
    loader = PostgresLoader(engine, TABLES, watermark_columns=WATERMARK_COLUMNS)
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
    def __init__(self, settings: Settings, notifier: Notifier | None = None) -> None:
        self._settings = settings
        self._notifier = notifier or NullNotifier()

    @staticmethod
    def _engine(mode: str) -> Engine:
        return get_engine(MODE_SCHEMA["demo" if mode == "demo" else "real"])

    # ---- real data ---------------------------------------------------------------------

    def real_refresh(self) -> JobResult:
        """Re-ingest the rolling window from the real source."""
        end = datetime.now(UTC)
        start = end - timedelta(days=self._settings.refresh_window_days)
        pipelines = build_pipelines(self._settings, "real")
        return JobResult(_run_all(self._engine("real"), pipelines, start, end), end)

    # ---- demo --------------------------------------------------------------------------

    def _manual_events(self) -> list[ManualEvent]:
        with self._engine("demo").connect() as conn:
            return [ManualEvent(family, onset) for family, onset in list_overrides(conn)]

    def _simulator(self, seed: int) -> EnergySimulator:
        return demo_simulator(self._settings, seed, self._manual_events())

    def _clock(self, engine: Engine) -> list[datetime | None]:
        loader = PostgresLoader(engine, TABLES, watermark_columns=WATERMARK_COLUMNS)
        return [loader.last_watermark(d) for d in CLOCK_DATASETS]

    def sim_now(self) -> datetime | None:
        """The simulated clock: the hour after the last generated one (None if empty)."""
        marks = self._clock(self._engine("demo"))
        present = [m for m in marks if m is not None]
        return max(present) + STEP if present else None

    def demo_advance(self, seed: int, hours: int = 1) -> JobResult:
        """Generate the next `hours` simulated hours, or the initial history if the demo is
        empty. The last 24 hours are extracted again, to collect late data."""
        engine = self._engine("demo")
        pipelines = build_pipelines(self._settings, "demo", seed, self._manual_events())
        marks = self._clock(engine)
        present = [m for m in marks if m is not None]
        if len(present) < len(marks):
            return self._bootstrap(engine, pipelines, seed)
        # Datasets share one simulated clock; a lagging dataset catches up here.
        end = max(present) + max(1, hours) * STEP
        start = min(min(present) + STEP, end - REINGEST)
        return JobResult(_run_all(engine, pipelines, start, end), end)

    def _bootstrap(
        self, engine: Engine, pipelines: Sequence[DatasetPipeline], seed: int
    ) -> JobResult:
        """Generate the history in chunks (bounded memory, visible progress)."""
        end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        start = end - timedelta(days=self._settings.demo_history_days)
        chunks = []
        cursor = start
        while cursor < end:
            chunks.append((max(start, cursor - REINGEST), min(cursor + CHUNK, end)))
            cursor += CHUNK
        logger.info(
            "Demo: generating history %s -> %s, %d chunks (seed %s)", start, end, len(chunks), seed
        )
        errors: dict[str, str | None] = {p.dataset: None for p in pipelines}
        self._progress(0, len(chunks))
        for i, (chunk_start, chunk_end) in enumerate(chunks, start=1):
            for dataset, error in _run_all(engine, pipelines, chunk_start, chunk_end).items():
                errors[dataset] = errors[dataset] or error
            self._progress(i, len(chunks))
        return JobResult(errors, end)

    def _progress(self, done: int, total: int) -> None:
        self._notifier.publish(
            {"type": "bootstrap_progress", "step": "history", "done": done, "total": total}
        )

    def demo_reset(self, seed: int) -> JobResult:
        """Delete all demo data, runs, manual events and forecasts, then generate the history
        again."""
        ml_tables = (LoadForecast.__table__, MlRun.__table__)
        with self._engine("demo").begin() as conn:
            truncate_demo_tables(conn, (*INGESTION_TABLES, *ml_tables))  # type: ignore[arg-type]
        logger.info("Demo data deleted, regenerating with seed %s", seed)
        return self.demo_advance(seed)

    def trigger_drift(self, seed: int, family: str) -> dict[str, Any]:
        """Start a drift event of `family` at the current simulated hour."""
        if family not in FAMILIES:
            raise UnknownFamilyError(family)
        onset = self.sim_now()
        if onset is None:
            raise NoDemoDataError("La demo non ha ancora dati")
        with self._engine("demo").begin() as conn:
            add_override(conn, family, onset)
        events = self._simulator(seed).drift.events_between(onset, onset)
        manual = [e for e in events if e.source == "manual" and e.family == family]
        return asdict(manual[-1])

    def drift_events(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Drift events of the demo simulator in [start, end] (ground truth for ML)."""
        return [asdict(e) for e in self._simulator(seed).drift.events_between(start, end)]

    def data_incidents(self, seed: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Data quality incidents of the demo load feed in [start, end] (ground truth)."""
        incidents = demo_simulator(self._settings, seed).incidents
        return [asdict(i) for i in incidents.incidents_between(start, end, list(ZONE_BASE_MW))]
