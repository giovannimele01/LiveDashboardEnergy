"""Generic idempotent upsert into PostgreSQL (INSERT ... ON CONFLICT DO UPDATE)."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

import pandas as pd
from sqlalchemy import Engine, Table, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.ingestion.base import Loader


class PostgresLoader(Loader):
    def __init__(self, engine: Engine, tables: Mapping[str, Table], batch_size: int = 5000):
        self._engine = engine
        self._tables = dict(tables)
        self._batch_size = batch_size

    def last_watermark(self, dataset: str) -> datetime | None:
        table = self._tables[dataset]
        with self._engine.connect() as conn:
            value: datetime | None = conn.execute(select(func.max(table.c.ts))).scalar()
        return value

    def upsert(self, dataset: str, df: pd.DataFrame) -> int:
        if df.empty:
            return 0
        table = self._tables[dataset]
        keys = [c.name for c in table.primary_key.columns]
        records: list[dict[str, Any]] = (
            df.astype(object).where(df.notna(), None).to_dict(orient="records")  # type: ignore[assignment]
        )
        with self._engine.begin() as conn:
            for i in range(0, len(records), self._batch_size):
                batch = records[i : i + self._batch_size]
                stmt = pg_insert(table).values(batch)
                stmt = stmt.on_conflict_do_update(
                    index_elements=keys,
                    set_={c: stmt.excluded[c] for c in df.columns if c not in keys},
                )
                conn.execute(stmt)
        return len(records)
