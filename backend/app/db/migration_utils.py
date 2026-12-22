"""Helpers for Alembic migrations.

`alembic/env.py` runs every migration once per data schema (see `app.core.modes`).
Data tables are created with unqualified names, so they land in the current schema;
application-wide tables must be created only during the pass on the global schema.
"""

from alembic import context
from app.core.modes import GLOBAL_SCHEMA

SCHEMA_ATTRIBUTE = "schema"


def current_schema() -> str:
    schema: str = context.config.attributes.get(SCHEMA_ATTRIBUTE, GLOBAL_SCHEMA)
    return schema


def is_global_pass() -> bool:
    return current_schema() == GLOBAL_SCHEMA
