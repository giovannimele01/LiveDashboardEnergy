"""Mode / demo endpoints and WebSocket, with in-memory services (no database)."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.api.deps import Services
from app.api.websocket import ConnectionManager
from app.main import create_app
from app.services.forecast import ForecastService
from tests.fakes import FakeJobs, make_service, make_settings, wait_idle


@pytest.fixture
def client() -> Iterator[TestClient]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        notifier = ConnectionManager()
        notifier.bind_loop(asyncio.get_running_loop())
        modes, _, jobs, refresh = make_service(notifier=notifier)
        forecast = ForecastService(
            make_settings(ml_enabled=False),
            notifier,
            create_engine("postgresql+psycopg://"),  # never connected: the ML is disabled
            data_clock=jobs.sim_now,
            world=modes.world_id,
        )
        app.state.services = Services(
            modes=modes, refresh=refresh, notifier=notifier, forecast=forecast
        )
        yield

    with TestClient(create_app(lifespan)) as c:
        yield c


def _refresh(client: TestClient):
    return client.app.state.services.refresh  # type: ignore[attr-defined]


def test_get_mode_lists_options_and_demo_settings(client):
    body = client.get("/api/mode").json()
    assert body["mode"] is None
    options = {o["id"]: o for o in body["options"]}
    assert options["demo"]["available"] is True
    assert options["real"]["available"] is False
    assert body["demo"]["cadence_options_s"] == [1, 10, 60, 3600, 86400]
    assert body["demo"]["history_days"] == 1095
    assert {f["id"] for f in body["demo"]["drift_families"]} == {
        "covariate",
        "concept",
        "forecast",
        "supply",
    }


def test_real_mode_is_refused_while_unavailable(client):
    res = client.put("/api/mode", json={"mode": "real"})
    assert res.status_code == 409
    assert "Terna" in res.json()["detail"]


def test_unknown_mode_is_rejected(client):
    assert client.put("/api/mode", json={"mode": "other"}).status_code == 422


def test_refresh_requires_a_mode(client):
    assert client.post("/api/refresh").status_code == 409


def test_select_demo_then_change_cadence_pause_and_reset(client):
    body = client.put("/api/mode", json={"mode": "demo"}).json()
    assert body["mode"] == "demo"
    wait_idle(_refresh(client))

    body = client.patch("/api/demo", json={"cadence_s": 60, "paused": True}).json()
    assert body["demo"]["cadence_s"] == 60
    assert body["demo"]["paused"] is True
    assert client.patch("/api/demo", json={"cadence_s": 30}).status_code == 422

    res = client.post("/api/demo/reset", json={"seed": 99})
    assert res.status_code == 202
    assert res.json()["demo"]["seed"] == 99
    wait_idle(_refresh(client))
    assert client.post("/api/demo/reset", json={"seed": -5}).status_code == 422


def test_drift_events_endpoint_validates_interval(client):
    ok = client.get(
        "/api/demo/drift-events",
        params={"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"},
    )
    assert ok.status_code == 200
    assert ok.json()[0]["kind"] == "sudden"
    naive = client.get(
        "/api/demo/drift-events", params={"from": "2026-01-01T00:00", "to": "2026-02-01T00:00"}
    )
    assert naive.status_code == 422
    too_long = client.get(
        "/api/demo/drift-events",
        params={"from": "2024-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"},
    )
    assert too_long.status_code == 422


def test_trigger_drift_and_list_incidents(client):
    assert client.post("/api/demo/drift-events", json={"family": "concept"}).status_code == 409
    client.put("/api/mode", json={"mode": "demo"})
    wait_idle(_refresh(client))
    created = client.post("/api/demo/drift-events", json={"family": "concept"})
    assert created.status_code == 201
    assert created.json()["source"] == "manual"
    assert client.post("/api/demo/drift-events", json={"family": "x"}).status_code == 422
    incidents = client.get(
        "/api/demo/data-incidents",
        params={"from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z"},
    )
    assert incidents.status_code == 200 and incidents.json()[0]["kind"] == "gap"


def test_websocket_receives_config_and_data_events(client):
    with client.websocket_connect("/api/ws") as ws:
        assert ws.receive_json() == {"type": "connected"}
        client.put("/api/mode", json={"mode": "demo"})
        seen = [ws.receive_json()["type"] for _ in range(3)]
        assert seen == ["config_changed", "refresh_started", "data_updated"]


def test_websocket_refresh_message_starts_a_tick(client):
    client.put("/api/mode", json={"mode": "demo"})
    wait_idle(_refresh(client))
    with client.websocket_connect("/api/ws") as ws:
        ws.receive_json()  # connected
        ws.send_json({"type": "refresh"})
        event = ws.receive_json()
        assert event["type"] == "refresh_started"
        assert event["kind"] == "demo_tick"
        update = ws.receive_json()
        assert update["type"] == "data_updated"
        assert update["last_data_ts"] == FakeJobs.LAST.isoformat()


def test_forecast_endpoints_need_the_ml(client):
    paths = ("/api/forecast", "/api/models", "/api/forecast/scores")
    for path in (*paths, "/api/monitoring/checks", "/api/monitoring/alerts"):
        response = client.get(path)
        assert response.status_code == 409, path
        assert "detail" in response.json()
    assert client.get("/api/monitoring/detection").status_code == 409
    assert client.post("/api/models/1/promote").status_code == 409
    naive = client.get("/api/forecast", params={"from": "2026-01-01T00:00:00"})
    assert naive.status_code == 422  # dates without a time zone
