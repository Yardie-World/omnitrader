import json

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app import middleware as mw
from app.services import prediction_markets as pm
from app.services.prediction_markets import PredictionMarketClient


def test_rate_limit_returns_429(monkeypatch):
    monkeypatch.setattr(mw.settings, "RATE_LIMIT_ENABLED", True)

    async def home(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/x", home)], middleware=[Middleware(mw.RateLimitMiddleware, per_minute=2)])
    client = TestClient(app)
    assert client.get("/x").status_code == 200
    assert client.get("/x").status_code == 200
    r = client.get("/x")
    assert r.status_code == 429
    assert "rate limit" in r.json()["detail"].lower()


def test_rate_limit_exempts_private_and_loopback_clients():
    """Local/LAN clients must never be locked out by the dashboard's own polling."""
    assert mw._private_or_loopback("127.0.0.1")
    assert mw._private_or_loopback("::1")
    assert mw._private_or_loopback("192.168.1.20")
    assert mw._private_or_loopback("10.0.0.5")
    assert not mw._private_or_loopback("8.8.8.8")
    assert not mw._private_or_loopback("testclient")


def test_rate_limit_disabled(monkeypatch):
    monkeypatch.setattr(mw.settings, "RATE_LIMIT_ENABLED", False)

    async def home(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/x", home)], middleware=[Middleware(mw.RateLimitMiddleware, per_minute=1)])
    client = TestClient(app)
    for _ in range(5):
        assert client.get("/x").status_code == 200


class _Resp:
    def __init__(self, data, status=200):
        self.status_code = status
        self._data = data
        self.text = json.dumps(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("error")


class _CM:
    last = None

    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        _CM.last = {"url": url, "json": json, "headers": headers}
        return self.resp


@pytest.mark.asyncio
async def test_pmxt_trading_requires_key():
    client = PredictionMarketClient()
    with pytest.raises(RuntimeError):
        await client.create_order("mkt", "out", amount=5)


@pytest.mark.asyncio
async def test_pmxt_trading_builds_authenticated_request(monkeypatch):
    monkeypatch.setattr(pm.settings, "PMXT_API_KEY", "pmxt_live_test")
    monkeypatch.setattr(pm.httpx, "AsyncClient", lambda *a, **k: _CM(_Resp({"ok": True})))
    client = PredictionMarketClient()
    res = await client.create_order("mkt-1", "out-1", side="buy", amount=7.5, slippage_pct=2)
    assert res["ok"] is True
    assert _CM.last["url"].endswith("/v0/trade/createOrder")
    assert _CM.last["headers"]["Authorization"] == "Bearer pmxt_live_test"
    assert _CM.last["json"]["marketId"] == "mkt-1"
    assert _CM.last["json"]["amount"] == 7.5


def test_enum_like_model_columns_stay_portable_varchar():
    """Models must not declare native enums: migration 001 creates VARCHAR, and
    Postgres rejects comparing a VARCHAR column to an enum-cast parameter
    (``operator does not exist: character varying = agent_status``)."""
    from sqlalchemy import String

    from app.models.agent import Agent
    from app.models.position import Position
    from app.models.trade import Trade

    pairs = [
        (Agent.__table__.c.agent_type, 32),
        (Agent.__table__.c.status, 16),
        (Position.__table__.c.asset_class, 16),
        (Position.__table__.c.side, 8),
        (Trade.__table__.c.side, 8),
    ]
    for column, length in pairs:
        assert isinstance(column.type, String), f"{column} is {type(column.type)}"
        assert column.type.length == length, f"{column} length {column.type.length}"


def test_cors_is_outermost_middleware_so_429_and_500_responses_are_readable():
    """429/500 responses are produced before the router; CORS headers are only
    attached if CORSMiddleware wraps those layers (registered last)."""
    from fastapi.middleware.cors import CORSMiddleware as FastAPICORS

    from app.main import app

    classes = [m.cls for m in app.user_middleware]
    assert classes[0] is FastAPICORS, classes
    assert classes.index(FastAPICORS) < classes.index(mw.RateLimitMiddleware)
    assert classes.index(FastAPICORS) < classes.index(mw.ErrorHandlingMiddleware)


def test_rate_limited_response_carries_cors_headers(monkeypatch):
    """End-to-end: a browser Origin receives Access-Control-Allow-Origin even
    on a 429 reply, so the SPA can read the status instead of a CORS error."""
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware as FastAPICORS

    monkeypatch.setattr(mw.settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(mw.settings, "CORS_ORIGINS", "*")
    full = FastAPI()
    # Same registration order as app.main (last added = outermost).
    full.add_middleware(mw.RateLimitMiddleware, per_minute=1)
    full.add_middleware(mw.ErrorHandlingMiddleware)
    full.add_middleware(mw.RequestLoggingMiddleware)
    full.add_middleware(mw.SecurityHeadersMiddleware)
    full.add_middleware(
        FastAPICORS, allow_origins=["*"], allow_credentials=False,
        allow_methods=["*"], allow_headers=["*"],
    )
    full.add_api_route("/api/ping", lambda: {"ok": True}, methods=["GET"])
    client = TestClient(full)
    headers = {"Origin": "http://127.0.0.1:8000"}
    first = client.get("/api/ping", headers=headers)
    second = client.get("/api/ping", headers=headers)
    assert first.status_code == 200
    assert first.headers.get("access-control-allow-origin") == "*"
    assert second.status_code == 429
    assert second.headers.get("access-control-allow-origin") == "*"