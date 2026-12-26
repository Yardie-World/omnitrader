"""Regression tests for the full-site debug/security-hardening pass.

Covers redacted/no-traceback logging, WebSocket per-user connection caps and
bounded quote polling, signal persistence throttling and the /signals/macro
route, strict OHLCV range validation and controlled 400s, legacy quote
freshness metadata, agent-performance symbol extraction, TradingAgents runner
hardening, per-user LLM private-endpoint restrictions, env fallback semantics,
and the macro block on /api/llm/analyze.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.routing import Route
from starlette.websockets import WebSocketDisconnect

from app import main as main_mod
from app import middleware as mw
from app.main import app
from app.routers import agents as agents_router
from app.routers import llm as llm_router
from app.routers import signals as signals_router
from app.routers import websocket as websocket_mod
from app.services import backtest_engine
from app.services import llm_client as llm_mod
from app.services import llm_providers
from app.services import market_data as market_data_module
from app.services import macro_research
from app.services import trading_agents as trading_agents_mod
from app.services.llm_providers import private_endpoint_override, resolve_client
from app.services.market_data import MarketDataService

TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"


# --------------------------------------------------------------------------- #
# Helpers / fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _make_user(client: TestClient, prefix: str = "user") -> dict:
    suffix = uuid.uuid4().hex[:10]
    username = f"{prefix}_{suffix}"
    email = f"{username}@example.com"
    password = "Str0ngPass!2026"
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return {
        "id": data["id"],
        "username": username,
        "email": email,
        "password": password,
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"},
    }


def _sql(query: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()


def _scalar(query: str, params: tuple = ()):
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        row = conn.execute(query, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _make_request(peer="127.0.0.1", headers: dict | None = None, path: str = "/api/health") -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "client": (peer, 12345) if peer is not None else None,
        "server": ("testserver", 80),
    }
    return Request(scope)


def _isolated_market_service() -> MarketDataService:
    svc = MarketDataService()
    svc._redis_tried = True
    svc._redis = None
    svc._mem.clear()
    return svc


# --------------------------------------------------------------------------- #
# 1. Logging: no raw tracebacks / masked errors
# --------------------------------------------------------------------------- #
def test_error_middleware_and_unhandled_handler_log_without_tracebacks(monkeypatch, caplog):
    secret = "sk-ABCDEFGHIJKLMNOP12345"
    captured: dict = {}

    def fake_logger_error(event, **kwargs):
        captured["event"] = event
        captured.update(kwargs)

    monkeypatch.setattr(mw.logger, "error", fake_logger_error)

    async def boom(request):  # noqa: ARG001
        raise RuntimeError(f"upstream rejected https://api.example.com/v1?apikey={secret}")

    mini = Starlette(routes=[Route("/x", boom)], middleware=[Middleware(mw.ErrorHandlingMiddleware)])
    mini_client = TestClient(mini, raise_server_exceptions=False)
    resp = mini_client.get("/x")
    assert resp.status_code == 500
    assert captured["event"] == "unhandled_exception"
    assert "exc_info" not in captured
    assert captured["exception_type"] == "RuntimeError"
    assert captured["path"] == "/x"
    assert secret not in captured["error"]
    assert "***REDACTED***" in captured["error"]
    assert secret not in json.dumps(captured, default=str)

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="omnitrader"):
        out = asyncio.run(
            main_mod._unhandled_exception_handler(
                _make_request(path="/api/boom"), RuntimeError(f"failed {secret}")
            )
        )
    assert out.status_code == 500
    assert json.loads(out.body) == {"detail": "Internal server error"}
    records = [r for r in caplog.records if r.name == "omnitrader"]
    assert records
    record = records[-1]
    assert record.exc_info is None
    message = record.getMessage()
    assert secret not in message
    assert "***REDACTED***" in message
    assert "RuntimeError" in message
    assert "/api/boom" in message


# --------------------------------------------------------------------------- #
# 2. WebSocket connection cap / bounded polling
# --------------------------------------------------------------------------- #
class FakeWS:
    def __init__(self, *, fail_accept: bool = False, fail_send: bool = False):
        self.accepted = False
        self.fail_accept = fail_accept
        self.fail_send = fail_send
        self.sent: list[str] = []

    async def accept(self):
        if self.fail_accept:
            raise RuntimeError("handshake failed")
        self.accepted = True

    async def send_text(self, text: str):
        if self.fail_send:
            raise RuntimeError("send failed")
        self.sent.append(text)


@pytest.mark.asyncio
async def test_connection_manager_caps_per_user_and_cleans_up():
    manager = websocket_mod.ConnectionManager()
    u1 = [FakeWS() for _ in range(5)]
    for ws in u1:
        assert await manager.connect(ws, "user-1") is True
        assert ws.accepted is True
    assert manager.count_for_user("user-1") == 5

    extra = FakeWS()
    assert await manager.connect(extra, "user-1") is False
    assert extra.accepted is False
    assert extra not in manager.active_connections
    assert manager.count_for_user("user-1") == 5

    other = FakeWS()
    assert await manager.connect(other, "user-2") is True
    assert manager.count_for_user("user-2") == 1

    manager.disconnect(u1[0])
    assert manager.count_for_user("user-1") == 4
    replacement = FakeWS()
    assert await manager.connect(replacement, "user-1") is True
    assert manager.count_for_user("user-1") == 5

    # A failing accept must release the reserved slot.
    bad = FakeWS(fail_accept=True)
    with pytest.raises(RuntimeError):
        await manager.connect(bad, "user-3")
    assert manager.count_for_user("user-3") == 0
    assert "user-3" not in manager._by_user
    assert bad not in manager._conn_user
    assert bad not in manager.active_connections

    # Broadcast drops a connection whose send fails and cleans all indexes.
    other.fail_send = True
    await manager.broadcast("hello")
    assert other not in manager.active_connections
    assert manager.count_for_user("user-2") == 0
    assert "user-2" not in manager._by_user
    assert other not in manager._conn_user
    assert u1[1].sent == ["hello"]

    # Usage without a user id still works and disconnects cleanly.
    anon = FakeWS()
    assert await manager.connect(anon) is True
    assert anon in manager.active_connections
    manager.disconnect(anon)
    assert anon not in manager.active_connections

    for ws in list(manager.active_connections):
        manager.disconnect(ws)
    assert manager.active_connections == []
    assert manager._by_user == {}
    assert manager._conn_user == {}


def test_websocket_rejects_sixth_connection_for_same_user(client):
    u = _make_user(client, "wscap")
    url = f"/ws/market?token={u['token']}"
    with contextlib.ExitStack() as stack:
        for _ in range(websocket_mod.MAX_WS_CONNECTIONS_PER_USER):
            stack.enter_context(client.websocket_connect(url))
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(url) as sixth:
                sixth.receive_json()
        assert exc.value.code == 1008
    for _ in range(100):
        if websocket_mod.manager.count_for_user(u["id"]) == 0:
            break
        time.sleep(0.02)
    assert websocket_mod.manager.count_for_user(u["id"]) == 0


@pytest.mark.asyncio
async def test_poll_quotes_bounded_concurrency_and_timeouts(monkeypatch):
    state = {"active": 0, "peak": 0}

    async def fake_get_quote(self, sym):  # noqa: ARG001
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await asyncio.sleep(0.02)
            return {"symbol": sym, "price": 1.0}
        finally:
            state["active"] -= 1

    monkeypatch.setattr(market_data_module.MarketDataService, "get_quote", fake_get_quote)
    symbols = [f"S{i}" for i in range(9)]
    out = await websocket_mod._poll_quotes_bounded(symbols)
    assert set(out) == set(symbols)
    assert 2 <= state["peak"] <= websocket_mod.WS_POLL_CONCURRENCY
    assert state["active"] == 0

    async def mixed_get_quote(self, sym):  # noqa: ARG001
        if sym == "SLOW":
            await asyncio.sleep(1.0)
        return {"symbol": sym, "price": 2.0}

    monkeypatch.setattr(market_data_module.MarketDataService, "get_quote", mixed_get_quote)
    monkeypatch.setattr(websocket_mod, "WS_QUOTE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(websocket_mod, "WS_POLL_TIMEOUT_SECONDS", 1.0)
    out2 = await websocket_mod._poll_quotes_bounded(["FAST", "SLOW"])
    assert "FAST" in out2 and "SLOW" not in out2

    async def medium_get_quote(self, sym):  # noqa: ARG001
        await asyncio.sleep(0.3)
        return {"symbol": sym, "price": 3.0}

    monkeypatch.setattr(market_data_module.MarketDataService, "get_quote", medium_get_quote)
    monkeypatch.setattr(websocket_mod, "WS_QUOTE_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(websocket_mod, "WS_POLL_TIMEOUT_SECONDS", 0.05)
    started = time.monotonic()
    out3 = await websocket_mod._poll_quotes_bounded([f"M{i}" for i in range(8)])
    assert out3 == {}
    assert time.monotonic() - started < 0.25


# --------------------------------------------------------------------------- #
# 3. Signal persistence throttle and /signals/macro
# --------------------------------------------------------------------------- #
def test_signal_persistence_throttle_action_change_and_bounds(monkeypatch):
    monkeypatch.setattr(signals_router, "_last_persisted", {})
    fn = signals_router._should_persist_signal

    assert fn("u1", "aapl", "HOLD", now=1000.0) is True
    assert fn("u1", "AAPL", "HOLD", now=1001.0) is False
    assert fn("u1", "AAPL", "HOLD", now=1059.9) is False
    assert fn("u1", "AAPL", "HOLD", now=1060.0) is True
    assert fn("u1", "AAPL", "BUY", now=1060.5) is True
    assert fn("u1", "AAPL", "BUY", now=1060.6) is False
    assert fn("u2", "AAPL", "BUY", now=1060.6) is True

    monkeypatch.setattr(signals_router, "_SIGNAL_PERSIST_MAX_KEYS", 3)
    monkeypatch.setattr(signals_router, "_last_persisted", {})
    # Fresh entries at capacity: the oldest is evicted to stay bounded.
    assert fn("a", "X", "HOLD", now=100.0) is True
    assert fn("b", "X", "HOLD", now=101.0) is True
    assert fn("c", "X", "HOLD", now=102.0) is True
    assert fn("d", "X", "HOLD", now=103.0) is True
    assert len(signals_router._last_persisted) == 3
    assert ("a", "X") not in signals_router._last_persisted
    assert ("d", "X") in signals_router._last_persisted

    # At a later timestamp all existing entries are stale and are pruned.
    assert fn("e", "X", "HOLD", now=5000.0) is True
    assert list(signals_router._last_persisted) == [("e", "X")]


def test_signal_endpoint_persists_throttled_rows(client, monkeypatch):
    u = _make_user(client, "sigpersist")
    monkeypatch.setattr(signals_router, "_last_persisted", {})
    current = {"action": "HOLD"}
    calls: list[str] = []

    async def fake_analyze(symbol, config=None):  # noqa: ARG001
        calls.append(symbol)
        return {
            "symbol": symbol,
            "asset_class": "stock",
            "action": current["action"],
            "confidence": 0.5,
            "score": 0.2,
            "price": 100.0,
            "components": {"momentum": 0.2},
        }

    monkeypatch.setattr(signals_router, "analyze_symbol", fake_analyze)

    for _ in range(3):
        resp = client.get("/api/signals/AAPL", headers=u["headers"])
        assert resp.status_code == 200
        assert resp.json()["action"] == "HOLD"
    count = _scalar("SELECT COUNT(*) FROM signals WHERE user_id = ? AND symbol = ?", (u["id"], "AAPL"))
    assert count == 1

    current["action"] = "BUY"
    for _ in range(2):
        resp = client.get("/api/signals/AAPL", headers=u["headers"])
        assert resp.status_code == 200
        assert resp.json()["action"] == "BUY"
    count = _scalar("SELECT COUNT(*) FROM signals WHERE user_id = ? AND symbol = ?", (u["id"], "AAPL"))
    assert count == 2
    assert calls == ["AAPL"] * 5

    bad = client.get("/api/signals/AAPL;DROP", headers=u["headers"])
    assert bad.status_code == 400


def test_signals_macro_endpoint_is_authenticated_and_uses_service(client, monkeypatch):
    u = _make_user(client, "sigmacro")
    assert client.get("/api/signals/macro").status_code == 401

    snapshot_marker = {"available": False, "status": "insufficient_macro_data", "marker": "snapshot"}
    bias_calls: list[str] = []

    async def fake_snapshot(force=False):  # noqa: ARG001
        return snapshot_marker

    async def fake_bias(symbol):
        bias_calls.append(symbol)
        return {"available": True, "bias": 0.25, "bias_confidence": 0.5, "bias_profile": "equity"}

    monkeypatch.setattr(macro_research, "get_macro_snapshot", fake_snapshot)
    monkeypatch.setattr(macro_research, "get_macro_bias", fake_bias)

    snap = client.get("/api/signals/macro", headers=u["headers"])
    assert snap.status_code == 200
    assert snap.json() == snapshot_marker

    bias = client.get("/api/signals/macro", params={"symbol": "aapl"}, headers=u["headers"])
    assert bias.status_code == 200
    assert bias.json() == {
        "symbol": "AAPL",
        "available": True,
        "bias": 0.25,
        "bias_confidence": 0.5,
        "bias_profile": "equity",
    }
    assert bias_calls == ["AAPL"]

    # Blank symbol falls back to the snapshot route.
    blank = client.get("/api/signals/macro?symbol=%20%20", headers=u["headers"])
    assert blank.status_code == 200 and blank.json() == snapshot_marker

    assert client.get("/api/signals/macro", params={"symbol": "bad symbol!"}, headers=u["headers"]).status_code == 400
    assert client.get("/api/signals/macro", params={"symbol": "A" * 40}, headers=u["headers"]).status_code == 422


# --------------------------------------------------------------------------- #
# 4. Strict OHLCV validation, freshness metadata
# --------------------------------------------------------------------------- #
def test_validate_ohlcv_params_strict_bounds_and_intervals():
    validate = MarketDataService.validate_ohlcv_params
    assert validate("2024-01-01", "2024-01-31", "1d") == ("2024-01-01", "2024-01-31", "1d")
    assert validate(" 2024-02-29 ", "2024-03-01", "1h") == ("2024-02-29", "2024-03-01", "1h")
    assert validate("1970-01-01", "2100-12-31", "1M") == ("1970-01-01", "2100-12-31", "1M")

    start = date(2020, 1, 1)
    for interval, max_days in market_data_module._MAX_OHLCV_SPAN_DAYS.items():
        if interval == "1M":
            continue  # wider than the global date bounds; bounds test covers it
        end_ok = start + timedelta(days=max_days)
        assert validate(start.isoformat(), end_ok.isoformat(), interval)
        end_bad = start + timedelta(days=max_days + 1)
        with pytest.raises(ValueError, match="too large"):
            validate(start.isoformat(), end_bad.isoformat(), interval)

    for interval in ("", "3h", "2d", "1D", "bogus"):
        with pytest.raises(ValueError):
            validate("2024-01-01", "2024-01-05", interval)

    for start_s, end_s in (
        ("20240101", "2024-01-05"),
        ("2024/01/01", "2024-01-05"),
        ("2024-1-1", "2024-01-05"),
        ("not-a-date", "2024-01-05"),
        ("2024-02-30", "2024-03-05"),
        ("2024-13-01", "2024-12-31"),
        ("2024-01-05", "2024-01-01"),
        ("1969-12-31", "1970-01-05"),
        ("2099-12-01", "2101-01-01"),
    ):
        with pytest.raises(ValueError):
            validate(start_s, end_s, "1d")


@pytest.mark.asyncio
async def test_get_ohlcv_validates_before_cache_or_fetch(monkeypatch):
    svc = _isolated_market_service()
    calls = {"cache": 0, "fetch": 0}

    async def cache_get(key):  # noqa: ARG001
        calls["cache"] += 1
        return None

    async def fetch_keyed(*args, **kwargs):  # noqa: ARG001
        calls["fetch"] += 1
        raise AssertionError("provider fetch must not run on invalid params")

    monkeypatch.setattr(svc, "_cache_get", cache_get)
    monkeypatch.setattr(svc, "_fetch_keyed", fetch_keyed)

    with pytest.raises(ValueError):
        await svc.get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "3h")
    with pytest.raises(ValueError):
        await svc.get_ohlcv("AAPL", "2024-01-01", "2024-01-31", "1m")
    with pytest.raises(ValueError):
        await svc.get_ohlcv("AAPL;DROP", "2024-01-01", "2024-01-05", "1d")
    assert calls == {"cache": 0, "fetch": 0}


def test_ohlcv_history_endpoints_return_controlled_400s(client):
    u = _make_user(client, "ohlcvapi")
    h = u["headers"]
    cases = [
        ("/api/market/ohlcv", {"symbol": "AAPL", "start": "2024-01-01", "end": "2024-01-05", "interval": "3h"}),
        ("/api/market/ohlcv", {"symbol": "AAPL", "start": "2024-01-05", "end": "2024-01-01", "interval": "1d"}),
        ("/api/market/ohlcv", {"symbol": "AAPL", "start": "2024-01-01", "end": "2024-01-31", "interval": "1m"}),
        ("/api/market/ohlcv", {"symbol": "AAPL", "start": "2024-1-1", "end": "2024-01-05", "interval": "1d"}),
        ("/api/market/ohlcv", {"symbol": "AAPL", "start": "2024-01-01", "end": "2024-01-05", "interval": "1x"}),
        ("/api/stocks/history/AAPL", {"start": "2024-01-01", "end": "2024-01-05", "interval": "bogus"}),
        ("/api/crypto/history/BTC/USDT", {"start": "2024-02-01", "end": "2024-02-20", "interval": "1m"}),
        ("/api/forex/history/EURUSD", {"start": "2024-01-01", "end": "2024-01-05", "interval": "3h"}),
        ("/api/market/ohlcv", {"symbol": "AAPL;DROP", "start": "2024-01-01", "end": "2024-01-05", "interval": "1d"}),
    ]
    for url, params in cases:
        resp = client.get(url, params=params, headers=h)
        assert resp.status_code == 400, (url, params, resp.text)
        assert resp.json()["detail"] == "Invalid symbol, interval, or date range"

    ok = client.get(
        "/api/market/ohlcv",
        params={"symbol": "AAPL", "start": "2024-01-01", "end": "2024-01-05", "interval": "1d"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["symbol"] == "AAPL" and body["interval"] == "1d" and body["data"]


def test_quote_endpoints_include_freshness_metadata(client):
    u = _make_user(client, "quoteapi")
    h = u["headers"]
    for url in (
        "/api/market/quote?symbol=AAPL",
        "/api/stocks/quote/AAPL",
        "/api/crypto/price/BTC/USDT",
        "/api/forex/quote/EURUSD",
    ):
        resp = client.get(url, headers=h)
        assert resp.status_code == 200, (url, resp.text)
        body = resp.json()
        assert isinstance(body["live"], bool), body
        assert isinstance(body["delayed"], bool), body
        assert isinstance(body["age_seconds"], (int, float)), body
        assert isinstance(body["fetched_at"], (int, float)), body
        # Test configuration disables live data, so the daily synthetic fallback
        # must honestly report itself as delayed, never live.
        assert body["live"] is False, (url, body)
        assert body["delayed"] is True, (url, body)


@pytest.mark.asyncio
async def test_legacy_quote_freshness_and_held_quote(monkeypatch):
    svc = _isolated_market_service()
    now = 1_700_000_000.0
    original = {"price": 1.0, "source": "finnhub", "fetched_at": now - 5.0, "live": True, "delayed": False}
    fresh = svc._decorate_quote_freshness(original, now=now)
    assert fresh["live"] is True and fresh["delayed"] is False
    assert fresh["age_seconds"] == 5.0
    assert "age_seconds" not in original

    old = svc._decorate_quote_freshness({**original, "fetched_at": now - 31.0}, now=now)
    assert old["live"] is True and old["delayed"] is True
    assert old["age_seconds"] == 31.0

    legacy = svc._decorate_quote_freshness({"price": 1.0, "source": "synthetic"}, now=now)
    assert legacy["live"] is False and legacy["delayed"] is True
    assert legacy["age_seconds"] == 0.0

    monkeypatch.setattr(market_data_module, "_fresh_tick", lambda *a, **k: None)

    async def fake_ohlcv(symbol, start, end, interval="1d"):  # noqa: ARG001
        return {
            "symbol": symbol,
            "interval": interval,
            "source": "synthetic",
            "data": [
                {"date": "2024-01-01", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10},
                {"date": "2024-01-02", "open": 1.5, "high": 2.2, "low": 1.2, "close": 1.8, "volume": 12},
            ],
        }

    monkeypatch.setattr(svc, "get_ohlcv", fake_ohlcv)
    quote = await svc.get_quote("AAPL")
    assert quote["source"] == "synthetic"
    assert quote["live"] is False and quote["delayed"] is True
    assert quote["age_seconds"] == 0.0 and quote["fetched_at"] > 0
    cached = await svc.get_quote("AAPL")
    assert cached["live"] is False and cached["delayed"] is True
    assert cached["age_seconds"] >= 0.0
    assert cached["fetched_at"] > 0


@pytest.mark.asyncio
async def test_legacy_live_quote_becomes_delayed_when_held_or_ticked(monkeypatch):
    monkeypatch.setattr(market_data_module, "_fresh_tick", lambda *a, **k: None)
    svc = _isolated_market_service()

    async def fake_live(symbol, asset_class):  # noqa: ARG001
        return {
            "symbol": symbol,
            "price": 200.0,
            "change": 1.0,
            "change_pct": 0.5,
            "open": 199.0,
            "high": 201.0,
            "low": 198.0,
            "volume": 1000.0,
            "source": "finnhub",
        }

    monkeypatch.setattr(svc, "_get_live_quote", fake_live)
    first = await svc.get_quote("MSFT")
    assert first["source"] == "finnhub"
    assert first["live"] is True and first["delayed"] is False
    assert first["age_seconds"] == 0.0

    # Expire only the short quote cache; the last-live copy remains held.
    svc._mem.pop(svc._key("quote", "MSFT"), None)

    async def no_live(symbol, asset_class):  # noqa: ARG001
        return None

    monkeypatch.setattr(svc, "_get_live_quote", no_live)
    held = await svc.get_quote("MSFT")
    assert held["source"] == "finnhub" and held["price"] == 200.0
    assert held["live"] is True and held["delayed"] is False

    # Once the held quote is older than the live TTL, mark it delayed.
    svc._mem[svc._key("lastlive", "MSFT")].value["fetched_at"] = time.time() - 60.0
    stale = await svc.get_quote("MSFT")
    assert stale["source"] == "finnhub"
    assert stale["live"] is True and stale["delayed"] is True
    assert stale["age_seconds"] >= 59.0

    # A fresh streaming tick overlays the cached legacy quote and resets age.
    tick_svc = _isolated_market_service()
    tick_now = time.time()
    tick = {
        "symbol": "AAPL",
        "price": 999.0,
        "change": 5.0,
        "change_pct": 0.5,
        "open": 995.0,
        "high": 1000.0,
        "low": 994.0,
        "volume": 5.0,
        "source": "binance",
        "ts": tick_now,
    }
    monkeypatch.setattr(market_data_module, "_fresh_tick", lambda *a, **k: tick)
    tick_svc._mem[tick_svc._key("quote", "AAPL")] = market_data_module._TTL(
        {
            "symbol": "AAPL",
            "price": 100.0,
            "change": 1.0,
            "change_pct": 1.0,
            "open": 99.0,
            "high": 101.0,
            "low": 98.0,
            "volume": 10.0,
            "source": "finnhub",
            "fetched_at": tick_now - 60.0,
            "live": True,
            "delayed": True,
            "age_seconds": 60.0,
        },
        tick_now + 60.0,
    )
    refreshed = await tick_svc.get_quote("AAPL")
    assert refreshed["price"] == 999.0
    assert refreshed["source"] == "binance"
    assert refreshed["live"] is True and refreshed["delayed"] is False
    assert refreshed["age_seconds"] == 0.0 and refreshed["fetched_at"] >= tick_now


# --------------------------------------------------------------------------- #
# 5. Agent performance symbol extraction
# --------------------------------------------------------------------------- #
def test_agent_symbol_extraction_handles_varied_configs():
    extract = agents_router._agent_symbol
    assert extract({"symbol": "aapl"}) == "aapl"
    assert extract({"symbol": " msft , nvda "}) == "msft"
    assert extract({"symbol": ["GOOG", "MSFT"]}) == "GOOG"
    assert extract({"tickers": ["TSLA"]}) == "TSLA"
    assert extract({"tickers": "BTC/USDT,ETH/USDT"}) == "BTC/USDT"
    assert extract({"symbol": {"symbol": "NVDA"}}) == "NVDA"
    assert extract({"symbol": {"tickers": ["EURUSD"]}}) == "EURUSD"
    assert extract({"symbol": " , ", "tickers": ["AMD"]}) == "AMD"  # blank symbol falls through to tickers
    assert extract({"symbol": " , "}) == "AAPL"
    assert extract({}) == "AAPL"
    assert extract(None) == "AAPL"
    assert extract({"symbol": None, "tickers": []}) == "AAPL"
    assert extract({"symbol": 123}) == "AAPL"
    assert extract({"tickers": [{"ticker": "SHOP"}]}) == "SHOP"


def test_agent_performance_endpoint_validates_and_extracts_symbols(client, monkeypatch):
    u = _make_user(client, "agentperf")
    h = u["headers"]
    seen_symbols: list[str] = []

    async def fake_history(self, symbol, start, end, interval="1d"):  # noqa: ARG001
        seen_symbols.append(symbol)
        return object()

    def fake_backtest(df, **kwargs):  # noqa: ARG001
        return {"trades": 3, "win_rate": 0.5, "sharpe": 1.0, "max_drawdown_pct": -5.0}

    monkeypatch.setattr(MarketDataService, "get_history_df", fake_history)
    monkeypatch.setattr(backtest_engine, "run_backtest", fake_backtest)

    cases = [
        ({"symbol": "aapl"}, "AAPL"),
        ({"tickers": ["BTC/USDT", "ETH/USDT"]}, "BTC/USDT"),
        ({"symbol": ["msft"]}, "MSFT"),
        ({"symbol": " tsla , nvda "}, "TSLA"),
        ({}, "AAPL"),
        ({"tickers": []}, "AAPL"),
        ({"symbol": " , "}, "AAPL"),
    ]
    for cfg, expected in cases:
        created = client.post(
            "/api/agents/create",
            headers=h,
            json={"name": "Perf Agent", "agent_type": "ensemble", "config": cfg},
        )
        assert created.status_code == 200, created.text
        agent_id = created.json()["id"]
        resp = client.get(f"/api/agents/{agent_id}/performance", headers=h)
        assert resp.status_code == 200, (cfg, resp.text)
        body = resp.json()
        assert body["symbol"] == expected, cfg
        assert seen_symbols[-1] == expected
        assert body["total_trades"] == 3 and body["win_rate"] == 0.5

    before = len(seen_symbols)
    bad = client.post(
        "/api/agents/create",
        headers=h,
        json={"name": "Bad Perf Agent", "agent_type": "ensemble", "config": {"symbol": "AAPL;DROP"}},
    )
    assert bad.status_code == 200
    bad_resp = client.get(f"/api/agents/{bad.json()['id']}/performance", headers=h)
    assert bad_resp.status_code == 400
    assert bad_resp.json()["detail"] == "Invalid symbol in agent configuration"
    assert len(seen_symbols) == before


# --------------------------------------------------------------------------- #
# 6. TradingAgents runner hardening
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_trading_agents_runner_hardening(monkeypatch, tmp_path, caplog):
    svc = trading_agents_mod.TradingAgentsService()
    monkeypatch.setattr(svc.settings, "USE_EXTERNAL_AGENTS", True)
    monkeypatch.setattr(trading_agents_mod.key_pool, "next_key", lambda field: "")

    def forbidden_run(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("subprocess must not run for an invalid runner path")

    monkeypatch.setattr(subprocess, "run", forbidden_run)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.services.trading_agents"):
        svc.path = str(tmp_path / "missing-dir")
        assert await svc._external("AAPL", {}) is None
        svc.path = ""
        assert await svc._external("AAPL", {}) is None
    assert "TRADINGAGENTS_PATH is not a directory" in caplog.text

    runner_dir = tmp_path / "runner"
    runner_dir.mkdir()
    svc.path = str(runner_dir)
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout='{"action": "BUY", "confidence": 0.7}', stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out = await svc._external("aapl", {})
    assert out == {"action": "BUY", "confidence": 0.7}
    assert seen["cmd"][0] == sys.executable
    assert seen["cmd"][1:] == ["-m", "tradingagents", "--ticker", "AAPL", "--output", "json"]
    assert seen["cwd"] == str(runner_dir)
    assert seen["capture_output"] is True and seen["text"] is True and seen["timeout"] == 300

    # Non-dict JSON and non-zero exit codes are rejected without crashing.
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: SimpleNamespace(returncode=0, stdout="[1, 2, 3]", stderr=""),
    )
    assert await svc._external("AAPL", {}) is None
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kwargs: SimpleNamespace(returncode=1, stdout='{"action":"BUY"}', stderr=""),
    )
    assert await svc._external("AAPL", {}) is None

    # Exceptions are logged with secrets masked.
    secret = "sk-abcdefgh12345"

    def boom_run(cmd, **kwargs):  # noqa: ARG001
        raise RuntimeError(f"runner failed with {secret}")

    monkeypatch.setattr(subprocess, "run", boom_run)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.services.trading_agents"):
        assert await svc._external("AAPL", {}) is None
    assert secret not in caplog.text
    assert "***REDACTED***" in caplog.text


# --------------------------------------------------------------------------- #
# 7. Per-user LLM private-endpoint restrictions
# --------------------------------------------------------------------------- #
def _install_llm_dns(monkeypatch):
    async def fake_resolve(host, port):  # noqa: ARG001
        if host == "internal.example.test":
            return ["10.0.0.5"]
        return ["93.184.216.34"]

    monkeypatch.setattr(llm_mod, "_resolve_host_ips", fake_resolve)
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)


def _payload(name: str, base_url: str) -> dict:
    return {
        "label": name.replace("_", " ").title(),
        "name": name,
        "base_url": base_url,
        "model": "model-x",
        "api_key": "sk-test-123456789",
    }


class _FakeHTTPResponse:
    def __init__(self, data: dict):
        self.status_code = 200
        self._data = data
        self.text = json.dumps(data)
        self.request = None

    def json(self):
        return self._data

    def raise_for_status(self):
        return None


class _FakeAsyncClient:
    calls: list[dict] = []
    fail = False

    def __init__(self, *args, **kwargs):
        self.options = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def _reply(self, method: str, url: str, kwargs: dict):
        if _FakeAsyncClient.fail:
            raise AssertionError("httpx must not be called for a blocked endpoint")
        _FakeAsyncClient.calls.append({"method": method, "url": url, "options": self.options, **kwargs})
        if method == "GET":
            return _FakeHTTPResponse({"data": [{"id": "m1"}]})
        return _FakeHTTPResponse({"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 1}})

    async def post(self, url, **kwargs):
        return self._reply("POST", url, kwargs)

    async def get(self, url, **kwargs):
        return self._reply("GET", url, kwargs)


def test_private_endpoint_override_semantics():
    assert private_endpoint_override(SimpleNamespace(is_superuser=True)) is None
    assert private_endpoint_override(SimpleNamespace(is_superuser=False)) is False
    assert private_endpoint_override(SimpleNamespace()) is False


@pytest.mark.asyncio
async def test_resolve_validated_ip_allow_private_flag(monkeypatch):
    async def resolve_private(host, port):  # noqa: ARG001
        return ["10.0.0.5"]

    monkeypatch.setattr(llm_mod, "_resolve_host_ips", resolve_private)
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)
    assert await llm_mod.resolve_validated_ip("https://internal.example.test/v1") == "10.0.0.5"
    assert await llm_mod.resolve_validated_ip("https://internal.example.test/v1", allow_private=None) == "10.0.0.5"
    with pytest.raises(llm_mod.LLMError, match="not allowed"):
        await llm_mod.resolve_validated_ip("https://internal.example.test/v1", allow_private=False)

    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    assert await llm_mod.resolve_validated_ip("https://internal.example.test/v1", allow_private=True) == "10.0.0.5"
    with pytest.raises(llm_mod.LLMError, match="not allowed"):
        await llm_mod.resolve_validated_ip("https://internal.example.test/v1")
    assert await llm_mod.resolve_validated_ip("http://127.0.0.1:11434/v1", allow_private=True) is None
    with pytest.raises(llm_mod.LLMError, match="not allowed"):
        await llm_mod.resolve_validated_ip("http://127.0.0.1:11434/v1", allow_private=False)


@pytest.mark.asyncio
async def test_env_fallback_client_ignores_per_user_private_override():
    class EmptyResult:
        def scalar_one_or_none(self):
            return None

    class FakeDB:
        async def execute(self, stmt):  # noqa: ARG002
            return EmptyResult()

    client, source = await llm_providers.resolve_client(
        FakeDB(), "user-1", None, allow_private=False
    )
    assert source == "env" and client.allow_private is None
    client2, source2 = await llm_providers.resolve_client(
        FakeDB(), "user-1", "env", allow_private=False
    )
    assert source2 == "env" and client2.allow_private is None


def test_non_superuser_private_llm_endpoints_are_blocked(client, monkeypatch):
    _install_llm_dns(monkeypatch)
    u = _make_user(client, "llmnorm")
    h = u["headers"]

    private_urls = (
        "http://127.0.0.1:11434/v1",
        "http://localhost:11434/v1",
        "http://192.168.1.20:8080/v1",
    )
    for idx, url in enumerate(private_urls):
        created = client.post("/api/llm/providers", headers=h, json=_payload(f"norm_priv_{idx}", url))
        assert created.status_code == 422, (url, created.text)
        detail = str(created.json().get("detail", "")).lower()
        assert "private" in detail or "loopback" in detail, (url, detail)

        adhoc = client.post("/api/llm/test", headers=h, json=_payload(f"adhoc_priv_{idx}", url))
        assert adhoc.status_code == 422, (url, adhoc.text)
        probe = client.post("/api/llm/probe", headers=h, json=_payload(f"probe_priv_{idx}", url))
        assert probe.status_code == 422, (url, probe.text)

    # Create a public provider, then verify the per-config override is False.
    pub_payload = _payload("norm_pub_gw", "https://api.example.com/v1")
    created = client.post("/api/llm/providers", headers=h, json=pub_payload)
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]

    patched = client.patch(
        f"/api/llm/providers/{provider_id}",
        headers=h,
        json={"base_url": "http://127.0.0.1:11434/v1"},
    )
    assert patched.status_code == 422, patched.text

    seen_flags: list[object] = []
    original_test_connection = llm_mod.LLMClient.test_connection

    async def fake_test_connection(self):
        seen_flags.append(self.allow_private)
        return {"ok": True}

    monkeypatch.setattr(llm_mod.LLMClient, "test_connection", fake_test_connection)
    ok = client.post(f"/api/llm/providers/{provider_id}/test", headers=h)
    assert ok.status_code == 200 and ok.json()["ok"] is True
    adhoc_ok = client.post(
        "/api/llm/test",
        headers=h,
        json=_payload("norm_adhoc_pub", "https://api.example.com/v1"),
    )
    assert adhoc_ok.status_code == 200 and adhoc_ok.json()["ok"] is True
    assert seen_flags == [False, False]
    monkeypatch.setattr(llm_mod.LLMClient, "test_connection", original_test_connection)

    # Stored runtime rejection: literal private URL written directly to DB.
    _FakeAsyncClient.fail = True
    _FakeAsyncClient.calls = []
    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", _FakeAsyncClient)
    _sql("UPDATE llm_providers SET base_url = ? WHERE id = ?", ("http://127.0.0.1:11434/v1", provider_id))
    tested = client.post(f"/api/llm/providers/{provider_id}/test", headers=h)
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is False
    assert "not allowed" in tested.json()["error"].lower()

    # Stored runtime rejection: public-looking hostname resolving to a private IP.
    internal_patch = client.patch(
        f"/api/llm/providers/{provider_id}",
        headers=h,
        json={"base_url": "https://internal.example.test/v1"},
    )
    assert internal_patch.status_code == 200, internal_patch.text

    tested_dns = client.post(f"/api/llm/providers/{provider_id}/test", headers=h)
    assert tested_dns.status_code == 200
    assert tested_dns.json()["ok"] is False
    assert "not allowed" in tested_dns.json()["error"].lower()
    assert "private" in tested_dns.json()["error"].lower()

    models = client.get(f"/api/llm/providers/{provider_id}/models", headers=h)
    assert models.status_code == 200
    assert models.json()["models"] == [] and models.json()["count"] == 0
    assert "not allowed" in models.json()["error"].lower()

    async def fake_engine_analysis(symbol, config=None):  # noqa: ARG001
        return {
            "symbol": symbol,
            "action": "HOLD",
            "confidence": 0.0,
            "score": 0.0,
            "macro_research": {"available": False, "status": "insufficient_macro_data"},
            "macro_score": 0.0,
            "macro_delta": 0.0,
            "macro_applied": False,
            "macro_weight": 0.0,
        }

    monkeypatch.setattr(llm_router, "analyze_symbol", fake_engine_analysis)
    analyzed = client.post(
        "/api/llm/analyze",
        headers=h,
        json={"symbol": "AAPL", "provider": "norm_pub_gw"},
    )
    assert analyzed.status_code == 502, analyzed.text
    assert "not allowed" in analyzed.json()["detail"].lower()
    assert _FakeAsyncClient.calls == []

    async def _direct_private_chat():
        with pytest.raises(llm_mod.LLMError, match="not allowed"):
            await llm_mod.LLMClient(
                config=llm_mod.ProviderConfig(
                    name="x",
                    base_url="https://internal.example.test/v1",
                    model="m",
                    api_key="sk-test-123",
                    allow_private=False,
                )
            ).chat([{"role": "user", "content": "hi"}])

    asyncio.run(_direct_private_chat())


def test_superuser_private_llm_endpoints_follow_global_setting(client, monkeypatch):
    _install_llm_dns(monkeypatch)
    u = _make_user(client, "llmsu")
    _sql("UPDATE users SET is_superuser = 1 WHERE id = ?", (u["id"],))
    h = u["headers"]

    _FakeAsyncClient.fail = False
    _FakeAsyncClient.calls = []
    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", _FakeAsyncClient)

    created = client.post(
        "/api/llm/providers",
        headers=h,
        json=_payload("su_local_gw", "http://127.0.0.1:11434/v1"),
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]

    tested = client.post(f"/api/llm/providers/{provider_id}/test", headers=h)
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert _FakeAsyncClient.calls
    assert "127.0.0.1:11434/v1" in _FakeAsyncClient.calls[-1]["url"]

    adhoc = client.post(
        "/api/llm/test",
        headers=h,
        json=_payload("su_adhoc_local", "http://localhost:11434/v1"),
    )
    assert adhoc.status_code == 200, adhoc.text
    assert adhoc.json()["ok"] is True

    # Superusers follow the global setting for hostnames resolving privately.
    patched = client.patch(
        f"/api/llm/providers/{provider_id}",
        headers=h,
        json={"base_url": "https://internal.example.test/v1"},
    )
    assert patched.status_code == 200, patched.text
    dns_test = client.post(f"/api/llm/providers/{provider_id}/test", headers=h)
    assert dns_test.status_code == 200, dns_test.text
    assert dns_test.json()["ok"] is True
    assert _FakeAsyncClient.calls[-1]["options"].get("transport") is not None

    # Turning the global setting off blocks superuser private endpoints too.
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    blocked = client.post(
        "/api/llm/providers",
        headers=h,
        json=_payload("su_local_blocked", "http://127.0.0.1:11434/v1"),
    )
    assert blocked.status_code == 422, blocked.text
    blocked_adhoc = client.post(
        "/api/llm/test",
        headers=h,
        json=_payload("su_adhoc_blocked", "http://localhost:11434/v1"),
    )
    assert blocked_adhoc.status_code == 422, blocked_adhoc.text


# --------------------------------------------------------------------------- #
# 8. /api/llm/analyze carries macro fields
# --------------------------------------------------------------------------- #
def test_llm_analyze_includes_macro_research_and_engine_fields(client, monkeypatch):
    _install_llm_dns(monkeypatch)
    u = _make_user(client, "llmmacro")
    h = u["headers"]
    created = client.post(
        "/api/llm/providers",
        headers=h,
        json=_payload("macro_gw", "https://api.example.com/v1"),
    )
    assert created.status_code == 201, created.text

    macro = {
        "available": True,
        "status": "ok",
        "regime": "risk_on",
        "bias": 0.3,
        "bias_confidence": 0.6,
        "bias_profile": "equity",
        "drivers": ["Gold spot (XAUUSD) +1.23% 1d [LIVE]"],
        "coverage": {"usable_instruments": 14, "universe": 19},
        "provenance": {"live": 12, "delayed": 2},
    }
    analysis_state = {
        "value": {
            "symbol": "AAPL",
            "action": "BUY",
            "confidence": 0.62,
            "score": 0.41,
            "macro_research": macro,
            "macro_score": 0.3,
            "macro_delta": 0.027,
            "macro_applied": True,
            "macro_weight": 0.15,
        }
    }

    async def fake_engine_analysis(symbol, config=None):  # noqa: ARG001
        return dict(analysis_state["value"])

    async def fake_llm_analyze(self, symbol, analysis):  # noqa: ARG001
        return {
            "provider": "p",
            "model": "m",
            "parsed": {"action": "BUY", "confidence": 0.55, "macro_used": True},
            "text": "{}",
        }

    monkeypatch.setattr(llm_router, "analyze_symbol", fake_engine_analysis)
    monkeypatch.setattr(llm_mod.LLMClient, "analyze_symbol", fake_llm_analyze)

    resp = client.post(
        "/api/llm/analyze",
        headers=h,
        json={"symbol": "aapl", "provider": "macro_gw"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["symbol"] == "AAPL"
    assert body["provider"] == "p" and body["source"] == "macro_gw"
    assert body["decision"]["action"] == "BUY"
    assert body["macro_research"] == macro
    assert body["engine_signal"] == {
        "action": "BUY",
        "confidence": 0.62,
        "score": 0.41,
        "macro_score": 0.3,
        "macro_delta": 0.027,
        "macro_applied": True,
        "macro_weight": 0.15,
    }

    # Missing macro block falls back to an explicit unavailable marker.
    analysis_state["value"] = {
        "symbol": "AAPL",
        "action": "HOLD",
        "confidence": 0.0,
        "score": 0.0,
    }
    resp2 = client.post(
        "/api/llm/analyze",
        headers=h,
        json={"symbol": "AAPL", "provider": "macro_gw"},
    )
    assert resp2.status_code == 200, resp2.text
    fallback = resp2.json()
    assert fallback["macro_research"]["available"] is False
    assert fallback["macro_research"]["status"] == "macro_data_unavailable"
    assert fallback["macro_research"]["insufficient_reason"] == "macro_research_missing"
    assert fallback["engine_signal"]["macro_score"] == 0.0
    assert fallback["engine_signal"]["macro_delta"] == 0.0
    assert fallback["engine_signal"]["macro_applied"] is False
    assert fallback["engine_signal"]["macro_weight"] == 0.0
