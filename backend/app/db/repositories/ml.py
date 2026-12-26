"""Jobs and outputs of the load forecast: `ml_runs` and `load_forecasts`.

Writes with Core (idempotent upsert on the natural key), reads with plain SQL.
"""

from datetime import datetime
from typing import Any, cast

import pandas as pd
from sqlalchemy import Connection, Table, insert, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import LoadForecast, MlRun

_FORECASTS = cast(Table, LoadForecast.__table__)
_RUNS = cast(Table, MlRun.__table__)
_BATCH = 5000


def start_run(conn: Connection, kind: str, started_at: datetime) -> int:
    result = conn.execute(
        insert(_RUNS)
        .values(kind=kind, started_at=started_at, status="running")
        .returning(_RUNS.c.id)
    )
    return int(result.scalar_one())


def finish_run(
    conn: Connection,
    run_id: int,
    *,
    status: str,
    finished_at: datetime,
    model_version: str | None = None,
    details: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        update(_RUNS)
        .where(_RUNS.c.id == run_id)
        .values(
            status=status,
            finished_at=finished_at,
            model_version=model_version,
            details=details,
            error=error,
        )
    )


def upsert_forecasts(conn: Connection, frame: pd.DataFrame) -> int:
    """Insert or replace forecasts on (issued_at, ts, model). Returns the rows written."""
    if frame.empty:
        return 0
    records = [
        {
            "issued_at": pd.Timestamp(r["issued_at"]).to_pydatetime(),
            "ts": pd.Timestamp(r["ts"]).to_pydatetime(),
            "model": str(r["model"]),
            "forecast_mw": None if pd.isna(r["forecast_mw"]) else float(r["forecast_mw"]),
            "kind": str(r["kind"]),
            "degraded": bool(r["degraded"]),
            "quality_notes": None if pd.isna(r["quality_notes"]) else str(r["quality_notes"]),
        }
        for r in frame.to_dict("records")
    ]
    stmt = pg_insert(_FORECASTS)
    stmt = stmt.on_conflict_do_update(
        index_elements=["issued_at", "ts", "model"],
        set_={c: stmt.excluded[c] for c in ("forecast_mw", "kind", "degraded", "quality_notes")},
    )
    for i in range(0, len(records), _BATCH):
        conn.execute(stmt, records[i : i + _BATCH])
    return len(records)


_ISSUED_SQL = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM load_forecasts WHERE issued_at = :issued_at AND kind <> 'benchmark'
    )
    """
)


def forecast_issued(conn: Connection, issued_at: datetime) -> bool:
    """Whether a forecast was already published with this decision time."""
    return bool(conn.execute(_ISSUED_SQL, {"issued_at": issued_at}).scalar_one())


# For every hour: the published forecast and the benchmark of the latest decision about it,
# and the actual national load.
_SERIES_SQL = text(
    """
    WITH published AS (
        SELECT DISTINCT ON (ts) ts, issued_at, model, forecast_mw, kind, degraded, quality_notes
        FROM load_forecasts
        WHERE ts >= :start AND ts < :end AND kind <> 'benchmark'
        ORDER BY ts, issued_at DESC
    ),
    naive AS (
        SELECT DISTINCT ON (ts) ts, forecast_mw
        FROM load_forecasts
        WHERE ts >= :start AND ts < :end AND model = 'naive'
        ORDER BY ts, issued_at DESC
    )
    SELECT p.ts, l.total_load_mw AS actual_mw, p.forecast_mw, n.forecast_mw AS naive_mw,
           p.model, p.kind, p.degraded, p.quality_notes, p.issued_at
    FROM published p
    LEFT JOIN naive n ON n.ts = p.ts
    LEFT JOIN load l ON l.ts = p.ts AND l.zone = :total_zone
    ORDER BY p.ts
    """
)


def forecast_series(
    conn: Connection, start: datetime, end: datetime, total_zone: str
) -> list[dict[str, Any]]:
    params = {"start": start, "end": end, "total_zone": total_zone}
    return [dict(r) for r in conn.execute(_SERIES_SQL, params).mappings()]


_RUNS_SQL = text(
    """
    SELECT id, kind, started_at, finished_at, status, model_version, details, error
    FROM ml_runs
    ORDER BY started_at DESC, id DESC
    LIMIT :limit
    """
)


def recent_runs(conn: Connection, limit: int = 20) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(_RUNS_SQL, {"limit": limit}).mappings()]
