"""Jobs, outputs and monitoring of the load forecast: `ml_runs`, `load_forecasts`,
`ml_daily_scores`, `ml_checks`.

Writes with Core (idempotent upsert on the natural key), reads with plain SQL.
"""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, cast

import pandas as pd
from sqlalchemy import Connection, Table, insert, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import LoadForecast, MlCheck, MlDailyScore, MlRun

_FORECASTS = cast(Table, LoadForecast.__table__)
_RUNS = cast(Table, MlRun.__table__)
_SCORES = cast(Table, MlDailyScore.__table__)
_CHECKS = cast(Table, MlCheck.__table__)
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


# ---- evaluation --------------------------------------------------------------------------

_LAST_EVALUATED_SQL = text("SELECT max(target_day) FROM ml_daily_scores")
_FIRST_FORECAST_SQL = text("SELECT min(ts) FROM load_forecasts WHERE kind <> 'benchmark'")


def last_evaluated_day(conn: Connection) -> date | None:
    value = conn.execute(_LAST_EVALUATED_SQL).scalar_one()
    return value if isinstance(value, date) else None


def first_forecast_ts(conn: Connection) -> datetime | None:
    value = conn.execute(_FIRST_FORECAST_SQL).scalar_one()
    return value if isinstance(value, datetime) else None


def insert_daily_scores(conn: Connection, rows: list[dict[str, Any]]) -> int:
    """Insert the scores of days not evaluated yet (an evaluated day is final)."""
    if not rows:
        return 0
    stmt = pg_insert(_SCORES).on_conflict_do_nothing(index_elements=["target_day"])
    conn.execute(stmt, rows)
    return len(rows)


_ALL_SCORES_SQL = text(
    """
    SELECT target_day, model, hours, mape, naive_mape, mae_mw, peak_error, skill
    FROM ml_daily_scores
    ORDER BY target_day
    """
)


def all_daily_scores(conn: Connection) -> pd.DataFrame:
    result = conn.execute(_ALL_SCORES_SQL)
    return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


# Daily scores with rolling 7- and 28-day means over the evaluated days (each day weighs the
# same); the rolling skill compares the two mean MAPEs. The window is computed on the whole
# table, then filtered, so that the first days of the range have their full history.
_SCORES_SQL = text(
    """
    WITH rolled AS (
        SELECT target_day, model, hours, mape, naive_mape, mae_mw, peak_error, skill,
               avg(mape) OVER w7 AS mape_7d, avg(naive_mape) OVER w7 AS naive_mape_7d,
               count(*) OVER w7 AS days_7d,
               avg(mape) OVER w28 AS mape_28d, avg(naive_mape) OVER w28 AS naive_mape_28d,
               count(*) OVER w28 AS days_28d
        FROM ml_daily_scores
        WINDOW w7 AS (ORDER BY target_day RANGE BETWEEN INTERVAL '6 days' PRECEDING
                      AND CURRENT ROW),
               w28 AS (ORDER BY target_day RANGE BETWEEN INTERVAL '27 days' PRECEDING
                       AND CURRENT ROW)
    )
    SELECT *,
           1 - mape_7d / NULLIF(naive_mape_7d, 0) AS skill_7d,
           1 - mape_28d / NULLIF(naive_mape_28d, 0) AS skill_28d
    FROM rolled
    WHERE target_day >= :start AND target_day <= :end
    ORDER BY target_day
    """
)


def daily_scores(conn: Connection, start: date, end: date) -> list[dict[str, Any]]:
    params = {"start": start, "end": end}
    return [dict(r) for r in conn.execute(_SCORES_SQL, params).mappings()]


# ---- checks and alarms ---------------------------------------------------------------------

_LAST_ALERT_SQL = text(
    """
    SELECT max(day) FROM ml_checks WHERE name = :name AND alert AND day < :day
    """
)


def last_alert_day(conn: Connection, name: str, before: date) -> date | None:
    """Last day before `before` on which the condition of the check held."""
    value = conn.execute(_LAST_ALERT_SQL, {"name": name, "day": before}).scalar_one()
    return value if isinstance(value, date) else None


def insert_check(conn: Connection, row: dict[str, Any]) -> bool:
    """Insert a check result; False if that check was already done for that day."""
    stmt = (
        pg_insert(_CHECKS)
        .values(**row)
        .on_conflict_do_nothing(index_elements=["day", "name"])
        .returning(_CHECKS.c.id)
    )
    return conn.execute(stmt).scalar_one_or_none() is not None


_CHECKS_SQL = text(
    """
    SELECT day, name, family, value, threshold, alert, raised, details
    FROM ml_checks
    WHERE day >= :start AND day <= :end AND (CAST(:name AS text) IS NULL OR name = :name)
    ORDER BY day, name
    """
)


def checks(conn: Connection, start: date, end: date, name: str | None) -> list[dict[str, Any]]:
    params = {"start": start, "end": end, "name": name}
    return [dict(r) for r in conn.execute(_CHECKS_SQL, params).mappings()]


_ALERTS_SQL = text(
    """
    SELECT day, name, family, value, threshold, details, created_at
    FROM ml_checks
    WHERE raised
    ORDER BY day DESC, name
    LIMIT :limit
    """
)


def alerts(conn: Connection, limit: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(_ALERTS_SQL, {"limit": limit}).mappings()]


# ---- retraining --------------------------------------------------------------------------

_LAST_RUN_SQL = text(
    """
    SELECT id, kind, status, model_version, details
    FROM ml_runs
    WHERE kind = ANY(:kinds) AND (CAST(:status AS text) IS NULL OR status = :status)
    ORDER BY id DESC
    LIMIT 1
    """
)


def last_run(
    conn: Connection, kinds: Sequence[str], status: str | None = None
) -> dict[str, Any] | None:
    """Latest run of the given kinds (any status, or only `status`)."""
    params = {"kinds": list(kinds), "status": status}
    row = conn.execute(_LAST_RUN_SQL, params).mappings().first()
    return dict(row) if row else None


_RAISED_SQL = text(
    """
    SELECT day, name
    FROM ml_checks
    WHERE raised AND day >= :start AND day <= :end
          AND (CAST(:names AS text[]) IS NULL OR name = ANY(:names))
    ORDER BY day, name
    """
)


def raised_alarms(
    conn: Connection, start: date, end: date, names: Sequence[str] | None = None
) -> list[tuple[date, str]]:
    params = {"start": start, "end": end, "names": list(names) if names else None}
    return [(r.day, r.name) for r in conn.execute(_RAISED_SQL, params)]
