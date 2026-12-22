"""Database engines.

Every data mode has its own PostgreSQL schema with the same tables (see `app.core.modes`).
Each engine pins `search_path` to one schema, so repositories, loaders and plain-SQL
queries use unqualified table names and work unchanged on any of them.
"""

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.core.config import get_settings

DEFAULT_SCHEMA = "public"


@lru_cache
def get_engine(schema: str = DEFAULT_SCHEMA) -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}"},
    )
