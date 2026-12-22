"""Value per category over the last N days of *available* data."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Connection

from app.db.repositories.aggregates import aggregate_by_dimension, last_timestamp
from app.services.catalog import CATALOG


class UnknownDatasetError(LookupError):
    pass


class UnknownMetricError(LookupError):
    pass


@dataclass(frozen=True)
class AggregateRow:
    member: str
    label: str
    value: float | None
    samples: int


@dataclass(frozen=True)
class AggregateResult:
    dataset: str
    metric: str
    metric_label: str
    unit: str
    days: int
    window_start: datetime | None
    window_end: datetime | None
    rows: list[AggregateRow]
    total: AggregateRow | None


def get_aggregate(conn: Connection, dataset_id: str, metric_id: str, days: int) -> AggregateResult:
    ds = CATALOG.get(dataset_id)
    if ds is None:
        raise UnknownDatasetError(dataset_id)
    metric = ds.metric(metric_id)
    if metric is None:
        raise UnknownMetricError(metric_id)

    end = last_timestamp(conn, ds.table)
    rows: list[AggregateRow] = []
    total: AggregateRow | None = None
    start = None
    if end is not None:
        start = end - timedelta(days=days)
        for r in aggregate_by_dimension(
            conn,
            ds.table,
            ds.table.c[ds.dimension_column],
            ds.table.c[metric.column],
            metric.agg,
            start,
            end,
        ):
            row = AggregateRow(
                member=r["member"],
                label=ds.member_labels.get(r["member"], r["member"]),
                value=float(r["value"]) if r["value"] is not None else None,
                samples=int(r["samples"]),
            )
            if row.member == ds.total_member:
                total = row
            else:
                rows.append(row)
        rows.sort(key=lambda x: (x.value is None, -(x.value or 0.0)))

    return AggregateResult(
        dataset=ds.id,
        metric=metric.id,
        metric_label=metric.label,
        unit=metric.unit,
        days=days,
        window_start=start,
        window_end=end,
        rows=rows,
        total=total,
    )
