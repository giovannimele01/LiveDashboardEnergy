"""Fixtures of the integration tests on PostgreSQL (TEST_DATABASE_URL, empty and disposable).

TEST_DATABASE_URL=postgresql+psycopg://energy:energy@localhost:5433/energy_test pytest
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import Engine

from alembic import command
from app.core import config as app_config
from app.core import db as app_db

TEST_URL = os.environ.get("TEST_DATABASE_URL")
BACKEND = Path(__file__).resolve().parents[2]


def _alembic(direction: str) -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    if direction == "up":
        command.upgrade(cfg, "head")
    else:
        command.downgrade(cfg, "base")


@pytest.fixture(scope="module")
def migrated() -> Iterator[None]:
    mp = pytest.MonkeyPatch()
    mp.setenv("DATABASE_URL", TEST_URL or "")
    app_config.get_settings.cache_clear()
    app_db.get_engine.cache_clear()
    _alembic("down")  # start from a clean database even after an aborted run
    _alembic("up")
    yield
    app_db.get_engine.cache_clear()
    app_config.get_settings.cache_clear()
    mp.undo()


@pytest.fixture
def engine(migrated: None) -> Engine:
    return app_db.get_engine("public")
