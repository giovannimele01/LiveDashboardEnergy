"""Generic idempotent upsert into PostgreSQL (INSERT ... ON CONFLICT DO UPDATE).

Small batches (the live ticks) use a multi-row INSERT. Large ones (backfills, the demo
bootstrap) are first streamed with COPY into a temporary table and then merged with one
INSERT ... SELECT ... ON CONFLICT: same semantics, an order of magnitude faster.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

import pandas as pd
from sqlalchemy import Column, Connection, Engine, MetaData, Table, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.ingestion.base import Loader


class PostgresLoader(Loader):
    def __init__(
        self,
        engine: Engine,
        tables: Mapping[str, Table],
        batch_size: int = 5000,
        watermark_columns: Mapping[str, str] | None = None,
        copy_threshold: int = 2_000,
    ):
        self._copy_threshold = copy_threshold
        self._engine = engine
        self._tables = dict(tables)
        self._batch_size = batch_size
        # Column telling how far a dataset has been loaded: `ts` unless stated otherwise
        # (e.g. forecasts are loaded up to their availability time, not their target time).
        self._watermarks = dict(watermark_columns or {})

    def last_watermark(self, dataset: str) -> datetime | None:
        table = self._tables[dataset]
        column = table.c[self._watermarks.get(dataset, "ts")]
        with self._engine.connect() as conn:
            value: datetime | None = conn.execute(select(func.max(column))).scalar()
        return value

    def upsert(self, dataset: str, df: pd.DataFrame) -> int:
        if df.empty:
            return 0
        table = self._tables[dataset]
        keys = [c.name for c in table.primary_key.columns]
        update = [c for c in df.columns if c not in keys]
        with self._engine.begin() as conn:
            if len(df) >= self._copy_threshold:
                self._copy_merge(conn, table, df, keys, update)
            else:
                records: list[dict[str, Any]] = (
                    df.astype(object).where(df.notna(), None).to_dict(orient="records")  # type: ignore[assignment]
                )
                # One statement, many parameter sets: SQLAlchemy batches them.
                stmt = pg_insert(table)
                stmt = stmt.on_conflict_do_update(
                    index_elements=keys, set_={c: stmt.excluded[c] for c in update}
                )
                for i in range(0, len(records), self._batch_size):
                    conn.execute(stmt, records[i : i + self._batch_size])
        return len(df)

    @staticmethod
    def _copy_merge(
        conn: Connection, table: Table, df: pd.DataFrame, keys: list[str], update: list[str]
    ) -> None:
        columns = [str(c) for c in df.columns]
        # Identifiers come from the ORM metadata, never from input data.
        quote = conn.dialect.identifier_preparer.quote
        stage_name = f"stage_{table.name}"
        conn.exec_driver_sql(
            f"CREATE TEMP TABLE {quote(stage_name)} "
            f"(LIKE {quote(table.name)} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        cols = ", ".join(quote(c) for c in columns)
        cursor = conn.connection.driver_connection.cursor()  # type: ignore[union-attr]
        # CSV built by pandas in one go; empty unquoted fields are NULL. Timestamps keep
        # their UTC offset ("+00:00"), so PostgreSQL stores exactly the same instant.
        # (No date_format: pandas would then format every value one by one, 3x slower.)
        payload = df.to_csv(index=False, header=False)
        sql = f"COPY {quote(stage_name)} ({cols}) FROM STDIN (FORMAT csv)"
        with cursor, cursor.copy(sql) as copy:
            copy.write(payload)
        stage = Table(stage_name, MetaData(), *(Column(c, table.c[c].type) for c in columns))
        stmt = pg_insert(table).from_select(columns, select(*(stage.c[c] for c in columns)))
        stmt = stmt.on_conflict_do_update(
            index_elements=keys, set_={c: stmt.excluded[c] for c in update}
        )
        conn.execute(stmt)
