"""Integration tests on a real PostgreSQL: migrations on both schemas, demo jobs, isolation.

Run with TEST_DATABASE_URL pointing to an empty, disposable database, e.g.
    TEST_DATABASE_URL=postgresql+psycopg://energy:energy@localhost:5433/energy_test pytest
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text

from app.core import db as app_db
from app.ml.data import read_inputs
from app.services.data_mode import SqlSettingsStore
from app.services.ingestion_jobs import IngestionJobs
from tests.fakes import make_settings

TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not set"),
]


def _count(engine: Engine, sql: str, **params: object) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(sql), params).scalar_one())


def test_migrations_create_same_tables_in_both_schemas(engine):
    sql = """
        SELECT table_schema, table_name FROM information_schema.tables
        WHERE table_schema IN ('public', 'demo') AND table_name <> 'alembic_version'
    """
    with engine.connect() as conn:
        rows = {(r[0], r[1]) for r in conn.execute(text(sql))}
    data_tables = {
        "load",
        "generation",
        "weather_observation",
        "weather_forecast",
        "ingestion_runs",
        "ml_runs",
        "load_forecasts",
        "ml_daily_scores",
        "ml_checks",
    }
    assert {t for s, t in rows if s == "demo"} == data_tables | {"demo_drift_overrides"}
    assert {t for s, t in rows if s == "public"} == data_tables | {"app_settings"}


def test_settings_store_roundtrip(engine):
    store = SqlSettingsStore(engine)
    assert store.get("missing") is None
    store.put("demo", {"cadence_s": 10, "seed": 1, "paused": False})
    store.put("demo", {"cadence_s": 60, "seed": 1, "paused": True})
    assert store.get("demo") == {"cadence_s": 60, "seed": 1, "paused": True}


DATASETS = ("load", "generation", "weather_observation", "weather_forecast")


def test_demo_jobs_bootstrap_tick_and_reset_in_demo_schema_only(engine):
    # 40 days: two bootstrap chunks. No incidents, so that row counts are exact.
    jobs = IngestionJobs(make_settings(demo_history_days=40, demo_data_incidents=False))
    hours = 40 * 24 + 1
    zones = 8

    first = jobs.demo_advance(seed=5)
    assert first.errors == dict.fromkeys(DATASETS)
    assert _count(engine, "SELECT count(*) FROM demo.load") == hours * zones
    assert _count(engine, "SELECT count(*) FROM demo.weather_observation") == hours * 7
    assert _count(engine, "SELECT count(*) FROM demo.weather_forecast") > 0
    assert _count(engine, "SELECT count(*) FROM public.load") == 0  # real data untouched
    assert _count(engine, "SELECT count(*) FROM public.weather_forecast") == 0
    now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    assert first.last_data_ts == now_hour
    assert jobs.sim_now() == now_hour + timedelta(hours=1)
    # No forecast is stored before it was available.
    late = "SELECT count(*) FROM demo.weather_forecast WHERE available_at > :now"
    assert _count(engine, late, now=now_hour) == 0
    runs_after_bootstrap = _count(engine, "SELECT count(*) FROM demo.ingestion_runs")
    assert runs_after_bootstrap == 2 * len(DATASETS)

    second = jobs.demo_advance(seed=5)
    assert second.last_data_ts == now_hour + timedelta(hours=1)
    assert _count(engine, "SELECT count(*) FROM demo.load") == (hours + 1) * zones
    runs = _count(engine, "SELECT count(*) FROM demo.ingestion_runs")
    assert runs == runs_after_bootstrap + len(DATASETS)

    event = jobs.trigger_drift(seed=5, family="covariate")
    assert event["source"] == "manual"
    assert _count(engine, "SELECT count(*) FROM demo.demo_drift_overrides") == 1
    listed = jobs.drift_events(5, now_hour, now_hour + timedelta(hours=3))
    assert any(e["source"] == "manual" for e in listed)

    with engine.begin() as conn:
        before = conn.execute(text("SELECT sum(total_load_mw) FROM demo.load")).scalar_one()
        conn.execute(
            text("INSERT INTO demo.ml_runs (kind, started_at, status) VALUES ('x', now(), 'ok')")
        )
        conn.execute(
            text(
                "INSERT INTO demo.load_forecasts (issued_at, ts, model, kind, degraded) "
                "VALUES (now(), now(), 'naive', 'live', false)"
            )
        )
    jobs.demo_reset(seed=6)
    with engine.connect() as conn:
        after = conn.execute(text("SELECT sum(total_load_mw) FROM demo.load")).scalar_one()
    assert _count(engine, "SELECT count(*) FROM demo.load") == hours * zones
    assert _count(engine, "SELECT count(*) FROM demo.demo_drift_overrides") == 0
    assert _count(engine, "SELECT count(*) FROM demo.ml_runs") == 0  # forecasts of the old world
    assert _count(engine, "SELECT count(*) FROM demo.load_forecasts") == 0
    assert before != after  # new seed, new data


def test_demo_engine_reads_demo_tables(engine):
    demo = app_db.get_engine("demo")
    with demo.connect() as conn:
        assert conn.execute(text("SHOW search_path")).scalar_one() == "demo"
        n = conn.execute(text("SELECT count(*) FROM load")).scalar_one()
    assert n == _count(engine, "SELECT count(*) FROM demo.load")


def test_ml_inputs_are_read_from_the_tables(engine):
    t0 = datetime(2001, 3, 1, tzinfo=UTC)
    rows = [
        {"ts": t0 + timedelta(hours=h), "zone": z, "v": 100.0 + h}
        for h in range(3)
        for z in ("NORD", "ITALIA")
    ]
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO load (ts, zone, total_load_mw) VALUES (:ts, :zone, :v)"), rows
        )
        conn.execute(
            text(
                "INSERT INTO weather_observation (ts, zone, temperature_c) VALUES (:ts, 'NORD', 5)"
            ),
            [{"ts": r["ts"]} for r in rows if r["zone"] == "NORD"],
        )
        conn.execute(
            text(
                "INSERT INTO weather_forecast (issued_at, available_at, ts, zone, temperature_c) "
                "VALUES (:issued, :available, :ts, 'NORD', 6)"
            ),
            {"issued": t0, "available": t0 + timedelta(hours=5), "ts": t0 + timedelta(hours=1)},
        )
    try:
        inputs = read_inputs(engine, t0, t0 + timedelta(days=1))
        assert list(inputs.load) == [100.0, 101.0, 102.0]
        assert list(inputs.zone_load.columns) == ["NORD"] and inputs.zones == ["NORD"]
        assert inputs.weather_fc["available_at"].iloc[0] == t0 + timedelta(hours=5)
        assert str(inputs.load.index.dtype) == "datetime64[ns, UTC]"
    finally:
        with engine.begin() as conn:
            for table in ("load", "weather_observation", "weather_forecast"):
                conn.execute(text(f"DELETE FROM {table} WHERE ts < '2002-01-01'"))
