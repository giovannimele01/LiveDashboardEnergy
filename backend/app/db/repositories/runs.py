from sqlalchemy import Connection, RowMapping, text

_LAST_RUN_SQL = text(
    """
    SELECT status, started_at, finished_at, rows_extracted, rows_loaded, rows_rejected, error
    FROM ingestion_runs
    WHERE dataset = :dataset
    ORDER BY started_at DESC
    LIMIT 1
    """
)


def last_run(conn: Connection, dataset: str) -> RowMapping | None:
    return conn.execute(_LAST_RUN_SQL, {"dataset": dataset}).mappings().first()
