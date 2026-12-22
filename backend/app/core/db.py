from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


def connection_scope() -> Iterator[Connection]:
    """Read-only connection, used as a FastAPI dependency."""
    with get_engine().connect() as conn:
        yield conn
