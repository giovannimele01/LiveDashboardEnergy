"""Helpers shared by the ML jobs: recording runs in `ml_runs`, errors, JSON-safe values."""

import logging
import traceback
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import Engine

from app.db.repositories import ml as ml_repo

logger = logging.getLogger(__name__)


class WorldChangedError(RuntimeError):
    """The demo was reset while a job was running: its results belong to the old world."""


def start_run(engine: Engine, kind: str) -> int:
    with engine.begin() as conn:
        return ml_repo.start_run(conn, kind, datetime.now(UTC))


def finish_run(
    engine: Engine,
    run_id: int,
    status: str,
    version: str | None = None,
    details: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    try:
        with engine.begin() as conn:
            ml_repo.finish_run(
                conn,
                run_id,
                status=status,
                finished_at=datetime.now(UTC),
                model_version=version,
                details=details,
                error=error,
            )
    except Exception:
        logger.exception("Could not record the end of ML run %s", run_id)


def fail_run(
    engine: Engine, run_id: int, exc: Exception, details: dict[str, Any] | None = None
) -> None:
    # After a reset the run table was emptied (and its ids restarted): leave it alone.
    if not isinstance(exc, WorldChangedError):
        finish_run(engine, run_id, "failed", details=details, error=error_text(exc))


def error_text(exc: BaseException) -> str:
    return "".join(traceback.format_exception_only(exc)).strip()[:500]


def finite(values: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe metrics: NaN becomes None."""
    return {
        k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in values.items()
    }
