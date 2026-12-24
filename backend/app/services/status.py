from typing import Any

from sqlalchemy import Connection

from app.db.repositories.aggregates import last_timestamp
from app.db.repositories.runs import last_run
from app.services.catalog import CATALOG
from app.services.data_mode import DataModeService
from app.services.refresh import RefreshService


def get_status(conn: Connection, modes: DataModeService, refresh: RefreshService) -> dict[str, Any]:
    """Status of the data the dashboard is showing (`conn` points to the current mode)."""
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
        "mode": modes.mode,
        "demo_paused": modes.demo.paused,
        "sim_now": modes.sim_now(),
        "refresh": refresh.snapshot(),
        "datasets": datasets,
    }
