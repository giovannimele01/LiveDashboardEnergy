"""Manual drift events of the demo simulator (table `demo.demo_drift_overrides`)."""

from datetime import UTC, datetime

from sqlalchemy import Connection, Table, insert, select

from app.db.models import DemoDriftOverride

_TABLE: Table = DemoDriftOverride.__table__  # type: ignore[assignment]


def list_overrides(conn: Connection) -> list[tuple[str, datetime]]:
    rows = conn.execute(select(_TABLE.c.family, _TABLE.c.onset).order_by(_TABLE.c.onset))
    return [(r.family, r.onset) for r in rows]


def add_override(conn: Connection, family: str, onset: datetime) -> None:
    conn.execute(insert(_TABLE).values(family=family, onset=onset, created_at=datetime.now(UTC)))
