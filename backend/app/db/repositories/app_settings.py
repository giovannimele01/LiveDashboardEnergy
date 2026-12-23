"""Key/value store for application-wide runtime settings (JSON values)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Table, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.models import AppSetting

_TABLE: Table = AppSetting.__table__  # type: ignore[assignment]

_GET_SQL = text("SELECT value FROM public.app_settings WHERE key = :key")


def get_setting(conn: Connection, key: str) -> dict[str, Any] | None:
    value: dict[str, Any] | None = conn.execute(_GET_SQL, {"key": key}).scalar()
    return value


def put_setting(conn: Connection, key: str, value: dict[str, Any]) -> None:
    stmt = pg_insert(_TABLE).values(key=key, value=value, updated_at=datetime.now(UTC))
    stmt = stmt.on_conflict_do_update(
        index_elements=["key"],
        set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
    )
    conn.execute(stmt)
