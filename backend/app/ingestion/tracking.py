"""Persists ingestion runs in the `ingestion_runs` table."""

from datetime import UTC, datetime

from sqlalchemy import Engine, Table, insert, update

from app.db.models import IngestionRun


class SqlRunTracker:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table: Table = IngestionRun.__table__  # type: ignore[assignment]

    def start(self, dataset: str, source: str, start: datetime, end: datetime) -> int:
        with self._engine.begin() as conn:
            run_id = conn.execute(
                insert(self._table)
                .values(
                    dataset=dataset,
                    source=source,
                    interval_start=start,
                    interval_end=end,
                    started_at=datetime.now(UTC),
                    status="running",
                    rows_extracted=0,
                    rows_loaded=0,
                    rows_rejected=0,
                )
                .returning(self._table.c.id)
            ).scalar_one()
        return int(run_id)

    def finish(
        self,
        run_id: int,
        status: str,
        rows_extracted: int = 0,
        rows_loaded: int = 0,
        rows_rejected: int = 0,
        error: str | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(self._table)
                .where(self._table.c.id == run_id)
                .values(
                    status=status,
                    finished_at=datetime.now(UTC),
                    rows_extracted=rows_extracted,
                    rows_loaded=rows_loaded,
                    rows_rejected=rows_rejected,
                    error=error,
                )
            )
