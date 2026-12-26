"""Kronos forecast endpoint: honest offline/synthetic handling and payload mapping."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import forecast as fc


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth(client):
    name = "fc_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _bars(n=60, source="yahoo"):
    start = datetime.now(timezone.utc) - timedelta(hours=n)
    data = []
    for i in range(n):
        ts = (start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%S")
        price = 100.0 + i * 0.25
        data.append({"date": ts, "open": price - 0.5, "high": price + 0.8, "low": price - 0.9, "close": price, "volume": 1000 + i})
    return {"symbol": "AAPL", "interval": "1h", "source": source, "data": data}


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        return _FakeResponse(200, {"loaded": True, "model": "NeoQuasar/Kronos-small", "device": "cpu", "load_error": None})

    async def post(self, url, json=None, **kwargs):
        last = json["bars"][-1]["close"]
        return _FakeResponse(
            200,
            {
                "model": "NeoQuasar/Kronos-small",
                "device": "cpu",
                "last_close": last,
                "pred_len": json["pred_len"],
                "expected_return_pct": 1.25,
                "direction": "up",
                "forecast": [
                    {"timestamp": 1700000000 + i * 3600, "open": last, "high": last + 1, "low": last - 1, "close": last + 0.1 * (i + 1), "volume": 1}
                    for i in range(json["pred_len"])
                ],
                "generated_at": "2026-01-01T00:00:00+00:00",
            },
        )


class _FakeMarket:
    validate_symbol = staticmethod(lambda s: s.strip().upper())

    def __init__(self, result):
        self._result = result

    async def get_ohlcv(self, *args, **kwargs):
        return self._result


def _market_cls(result):
    class _Market(_FakeMarket):
        def __init__(self):
            super().__init__(result)

    return _Market


def test_status_reports_offline_when_sidecar_down(client, auth, monkeypatch):
    class _Down:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, *a, **k):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(fc.httpx, "AsyncClient", _Down)
    r = client.get("/api/forecast/status", headers=auth)
    assert r.status_code == 200
    assert r.json()["available"] is False


def test_forecast_rejects_synthetic_history(client, auth, monkeypatch):
    monkeypatch.setattr(fc, "MarketDataService", _market_cls(_bars(source="synthetic")))
    r = client.post("/api/forecast/kronos", json={"symbol": "AAPL", "interval": "1h", "horizon": 6}, headers=auth)
    assert r.status_code == 400
    assert "No live history" in r.json()["detail"]


def test_forecast_requires_auth(client):
    r = client.post("/api/forecast/kronos", json={"symbol": "AAPL", "interval": "1h"})
    assert r.status_code == 401


def test_forecast_maps_model_output(client, auth, monkeypatch):
    monkeypatch.setattr(fc, "MarketDataService", _market_cls(_bars()))
    monkeypatch.setattr(fc.httpx, "AsyncClient", _FakeClient)
    r = client.post("/api/forecast/kronos", json={"symbol": "AAPL", "interval": "1h", "horizon": 6}, headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "AAPL"
    assert body["horizon"] == 6
    assert body["expected_return_pct"] == 1.25
    assert body["direction"] == "up"
    assert len(body["forecast"]) == 6
    assert body["bars_used"] == 60
    assert body["source"] == "yahoo"
    assert "not a price prediction" in body["disclaimer"]


def test_forecast_reports_engine_down(client, auth, monkeypatch):
    monkeypatch.setattr(fc, "MarketDataService", _market_cls(_bars()))

    class _Down:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *a, **k):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(fc.httpx, "AsyncClient", _Down)
    r = client.post("/api/forecast/kronos", json={"symbol": "AAPL", "interval": "1h"}, headers=auth)
    assert r.status_code == 503
    assert "not running" in r.json()["detail"]
