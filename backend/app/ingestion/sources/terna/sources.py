"""Terna endpoints exposed as DataSource implementations.

Endpoints (developer.terna.it, apis_catalog):
- GET /load/v2.0/total-load               -> "total_load" array
- GET /generation/v2.0/actual-generation  -> "actual_generation" array
Query params: dateFrom / dateTo in dd/mm/yyyy.
"""

import logging
from collections.abc import Iterator
from datetime import date, datetime, timedelta

import pandas as pd

from app.ingestion.base import DataSource
from app.ingestion.sources.terna.client import TernaClient

logger = logging.getLogger(__name__)


def date_windows(start: date, end: date, max_days: int) -> Iterator[tuple[date, date]]:
    """Split [start, end] (inclusive) into consecutive windows of at most `max_days` days."""
    if max_days < 1:
        raise ValueError("max_days must be >= 1")
    cursor = start
    while cursor <= end:
        window_end = min(cursor + timedelta(days=max_days - 1), end)
        yield cursor, window_end
        cursor = window_end + timedelta(days=1)


def _fmt(d: date) -> str:
    return d.strftime("%d/%m/%Y")


class TernaEndpointSource(DataSource):
    path: str
    payload_key: str

    def __init__(self, client: TernaClient, max_days_per_call: int = 7) -> None:
        self._client = client
        self._max_days = max_days_per_call

    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        frames: list[pd.DataFrame] = []
        for win_start, win_end in date_windows(start.date(), end.date(), self._max_days):
            body = self._client.get_json(
                self.path, {"dateFrom": _fmt(win_start), "dateTo": _fmt(win_end)}
            )
            records = body.get(self.payload_key) or []
            logger.info("%s %s..%s: %d records", self.name, win_start, win_end, len(records))
            if records:
                frames.append(pd.DataFrame.from_records(records))
        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)


class TernaTotalLoadSource(TernaEndpointSource):
    name = "terna.total_load"
    path = "/load/v2.0/total-load"
    payload_key = "total_load"


class TernaActualGenerationSource(TernaEndpointSource):
    name = "terna.actual_generation"
    path = "/generation/v2.0/actual-generation"
    payload_key = "actual_generation"
