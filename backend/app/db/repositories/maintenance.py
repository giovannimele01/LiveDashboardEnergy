"""Destructive maintenance operations, restricted to the demo schema."""

from collections.abc import Iterable

from sqlalchemy import Connection, Table, text

from app.core.modes import MODE_SCHEMA

DEMO_SCHEMA = MODE_SCHEMA["demo"]


def truncate_demo_tables(conn: Connection, tables: Iterable[Table]) -> None:
    """Empty the given tables in the demo schema.

    Table names come from the ORM models (never from user input) and are always qualified
    with the demo schema, so this can never touch real data whatever the search_path.
    """
    quote = conn.dialect.identifier_preparer.quote
    names = sorted({f"{quote(DEMO_SCHEMA)}.{quote(t.name)}" for t in tables})
    if names:
        conn.execute(text(f"TRUNCATE TABLE {', '.join(names)} RESTART IDENTITY"))
