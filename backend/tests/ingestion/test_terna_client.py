from datetime import UTC, date, datetime

import httpx
import pytest

from app.ingestion.sources.terna.client import TernaAuthError, TernaClient
from app.ingestion.sources.terna.sources import TernaTotalLoadSource, date_windows


def _client(handler, **kwargs) -> TernaClient:
    http = httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(handler))
    kwargs.setdefault("min_interval_s", 0.0)
    return TernaClient("id", "secret", http=http, **kwargs)


def test_date_windows_cover_range_without_gaps():
    windows = list(date_windows(date(2026, 1, 1), date(2026, 1, 20), 7))
    assert windows == [
        (date(2026, 1, 1), date(2026, 1, 7)),
        (date(2026, 1, 8), date(2026, 1, 14)),
        (date(2026, 1, 15), date(2026, 1, 20)),
    ]


def test_token_is_cached_and_sent_as_bearer(load_fixture):
    calls = {"token": 0, "data": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/public-api/access-token":
            calls["token"] += 1
            assert b"grant_type=client_credentials" in request.content
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 300})
        calls["data"] += 1
        assert request.headers["Authorization"] == "Bearer tok"
        assert request.url.params["dateFrom"].count("/") == 2
        return httpx.Response(200, json=load_fixture("total_load.json"))

    source = TernaTotalLoadSource(_client(handler), max_days_per_call=7)
    df = source.extract(datetime(2026, 6, 1, tzinfo=UTC), datetime(2026, 6, 20, tzinfo=UTC))

    assert calls == {"token": 1, "data": 3}
    assert len(df) == 3 * 5


def test_retries_on_429(monkeypatch):
    monkeypatch.setattr("tenacity.nap.time.sleep", lambda _s: None)
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/public-api/access-token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 300})
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(429)
        return httpx.Response(200, json={"total_load": []})

    assert _client(handler).get_json("/load/v2.0/total-load", {}) == {"total_load": []}
    assert attempts["n"] == 3


def test_empty_body_returns_empty_dict():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/public-api/access-token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 300})
        return httpx.Response(200, content=b"")

    assert _client(handler).get_json("/x", {}) == {}


def test_bad_credentials_raise_auth_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with pytest.raises(TernaAuthError):
        _client(handler).get_json("/x", {})
