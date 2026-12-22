"""Source-agnostic ingestion contracts.

The pipeline only knows these interfaces: swapping Terna for a SQL database or a file
means writing a new DataSource (and a Transformer), nothing else.
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Protocol

import pandas as pd


class DataSource(ABC):
    name: str

    @abstractmethod
    def extract(self, start: datetime, end: datetime) -> pd.DataFrame:
        """Return raw records covering [start, end] (UTC-aware datetimes)."""


class Transformer(Protocol):
    def __call__(self, raw: pd.DataFrame) -> pd.DataFrame: ...


class Loader(ABC):
    @abstractmethod
    def last_watermark(self, dataset: str) -> datetime | None: ...

    @abstractmethod
    def upsert(self, dataset: str, df: pd.DataFrame) -> int: ...


class RunTracker(Protocol):
    def start(self, dataset: str, source: str, start: datetime, end: datetime) -> int: ...

    def finish(
        self,
        run_id: int,
        status: str,
        rows_extracted: int = 0,
        rows_loaded: int = 0,
        rows_rejected: int = 0,
        error: str | None = None,
    ) -> None: ...
