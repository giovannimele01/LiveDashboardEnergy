"""Generic "value per category" aggregation.

Columns are passed as SQLAlchemy objects coming from the service-level whitelist
(catalog), never as user strings, so the dynamic query is safe.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import Column, Connection, RowMapping, Table, func, select

AGG_FUNCS: dict[str, Callable[[Any], Any]] = {
    "avg": func.avg,
    "max": func.max,
    "min": func.min,
    "sum": func.sum,
}


def last_timestamp(conn: Connection, table: Table) -> datetime | None:
    value: datetime | None = conn.execute(select(func.max(table.c.ts))).scalar()
    return value


def aggregate_by_dimension(
    conn: Connection,
    table: Table,
    dimension: Column[Any],
    value: Column[Any],
    agg: str,
    start: datetime,
    end: datetime,
) -> list[RowMapping]:
    stmt = (
        select(
            dimension.label("member"),
            AGG_FUNCS[agg](value).label("value"),
            func.count(value).label("samples"),
        )
        .where(table.c.ts > start, table.c.ts <= end)
        .group_by(dimension)
    )
    return list(conn.execute(stmt).mappings())
