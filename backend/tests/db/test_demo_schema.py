"""Integration tests on a real PostgreSQL: migrations on both schemas, demo jobs, isolation.

Run with TEST_DATABASE_URL pointing to an empty, disposable database, e.g.
    TEST_DATABASE_URL=postgresql+psycopg://energy:energy@localhost:5433/energy_test pytest
"""

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import Engine, text

from alembic import command
from app.core import config as app_config
from app.core import db as app_db
from app.services.data_mode import SqlSettingsStore
from app.services.ingestion_jobs import IngestionJobs
from tests.fakes import make_settings

TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not set"),
]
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


def _count(engine: Engine, sql: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(sql)).scalar_one())


def test_migrations_create_same_tables_in_both_schemas(engine):
    sql = """
        SELECT table_schema, table_name FROM information_schema.tables
        WHERE table_schema IN ('public', 'demo') AND table_name <> 'alembic_version'
    """
    with engine.connect() as conn:
        rows = {(r[0], r[1]) for r in conn.execute(text(sql))}
    data_tables = {"load", "generation", "ingestion_runs"}
    assert {t for s, t in rows if s == "demo"} == data_tables
    assert {t for s, t in rows if s == "public"} == data_tables | {"app_settings"}


def test_settings_store_roundtrip(engine):
    store = SqlSettingsStore(engine)
    assert store.get("missing") is None
    store.put("demo", {"cadence_s": 10, "seed": 1, "paused": False})
    store.put("demo", {"cadence_s": 60, "seed": 1, "paused": True})
    assert store.get("demo") == {"cadence_s": 60, "seed": 1, "paused": True}


def test_demo_jobs_bootstrap_tick_and_reset_in_demo_schema_only(engine):
    jobs = IngestionJobs(make_settings(demo_history_days=2))
    hours = 2 * 24 + 1
    zones = 8

    first = jobs.demo_advance(seed=5)
    assert first.errors == {"load": None, "generation": None}
    assert _count(engine, "SELECT count(*) FROM demo.load") == hours * zones
    assert _count(engine, "SELECT count(*) FROM public.load") == 0  # real data untouched
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    assert first.last_data_ts == now_hour

    second = jobs.demo_advance(seed=5)
    assert second.last_data_ts == now_hour + timedelta(hours=1)
    assert _count(engine, "SELECT count(*) FROM demo.load") == (hours + 1) * zones
    assert _count(engine, "SELECT count(*) FROM demo.ingestion_runs") == 4

    with engine.connect() as conn:
        before = conn.execute(text("SELECT sum(total_load_mw) FROM demo.load")).scalar_one()
    jobs.demo_reset(seed=6)
    with engine.connect() as conn:
        after = conn.execute(text("SELECT sum(total_load_mw) FROM demo.load")).scalar_one()
    assert _count(engine, "SELECT count(*) FROM demo.load") == hours * zones
    assert _count(engine, "SELECT count(*) FROM demo.ingestion_runs") == 2
    assert before != after  # new seed, new data


def test_demo_engine_reads_demo_tables(engine):
    demo = app_db.get_engine("demo")
    with demo.connect() as conn:
        assert conn.execute(text("SHOW search_path")).scalar_one() == "demo"
        n = conn.execute(text("SELECT count(*) FROM load")).scalar_one()
    assert n == _count(engine, "SELECT count(*) FROM demo.load")
