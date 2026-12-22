from typing import Any

from sqlalchemy import Connection

from app.core.config import get_settings
from app.db.repositories.aggregates import last_timestamp
from app.db.repositories.runs import last_run
from app.services.catalog import CATALOG
from app.services.refresh import RefreshService


def get_status(conn: Connection, refresh: RefreshService) -> dict[str, Any]:
    datasets = []
    for ds in CATALOG.values():
        run = last_run(conn, ds.id)
        datasets.append(
            {
                "dataset": ds.id,
                "last_data_ts": last_timestamp(conn, ds.table),
                "last_run": dict(run) if run else None,
            }
        )
    return {
        "data_source": get_settings().data_source,
        "refresh": refresh.snapshot(),
        "datasets": datasets,
    }
