"""Tests for the Binance-first crypto stream with Bybit/OKX failover and the
real-time tick push inside the authenticated /ws/market socket."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import websocket as websocket_mod
from app.services import live_feed


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean_stream_state():
    """Never let ticks/interests/provider rotation leak into other test modules."""
    from app.services import realtime_tape

    def _reset() -> None:
        live_feed.clear_ticks()
        for store in live_feed._INTERESTS.values():
            store.clear()
        realtime_tape._INTERESTS.clear()
        live_feed._FEED_STATE["crypto"]["provider"] = "binance"
        live_feed._FEED_STATE["crypto"]["failovers"] = 0

    _reset()
    yield
    _reset()


def test_bybit_ticker_message_is_normalized_and_stored():
    live_feed.clear_ticks()
    now_ms = int(time.time() * 1000)
    message = json.dumps(
        {
            "topic": "tickers.BTCUSDT",
            "type": "snapshot",
            "ts": now_ms,
            "data": {
                "symbol": "BTCUSDT",
                "lastPrice": "48103.5",
                "prevPrice24h": "48554.9",
                "highPrice24h": "49302.0",
                "lowPrice24h": "47897.0",
                "volume24h": "15049.11",
                "price24hPcnt": "-0.0093",
            },
        }
    )
    ticks = live_feed._handle_bybit_message(message)
    assert len(ticks) == 1
    tick = ticks[0]
    assert tick["symbol"] == "BTC/USDT"
    assert tick["source"] == "bybit"
    assert tick["price"] == 48103.5
    assert abs(tick["change_pct"] - (-0.93)) < 1e-6
    assert live_feed.get_tick("BTC/USDT")["source"] == "bybit"


def test_okx_ticker_message_is_normalized_and_stored():
    live_feed.clear_ticks()
    now_ms = int(time.time() * 1000)
    message = json.dumps(
        {
            "arg": {"channel": "tickers", "instId": "ETH-USDT"},
            "data": [
                {
                    "instId": "ETH-USDT",
                    "last": "3210.5",
                    "open24h": "3100.0",
                    "high24h": "3250.0",
                    "low24h": "3050.0",
                    "vol24h": "12345.6",
                    "ts": str(now_ms),
                }
            ],
        }
    )
    ticks = live_feed._handle_okx_message(message)
    assert len(ticks) == 1
    tick = ticks[0]
    assert tick["symbol"] == "ETH/USDT"
    assert tick["source"] == "okx"
    assert tick["price"] == 3210.5
    assert tick["change_pct"] > 3.5
    # Non-ticker payloads (subscribe acks / errors) are ignored.
    assert live_feed._handle_okx_message(json.dumps({"event": "subscribe"})) == []
    assert live_feed._handle_bybit_message(json.dumps({"op": "pong"})) == []


def test_crypto_status_exposes_primary_and_keyless_fallbacks(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    live_feed._FEED_STATE["crypto"]["provider"] = "binance"
    out = live_feed.status()
    crypto = out["feeds"]["crypto"]
    assert crypto["provider"] == "binance"
    assert crypto["primary"] == "binance"
    assert set(crypto["fallbacks"]) == {"bybit", "okx"}
    assert "failovers" in crypto
    # URLs remain keyless public WebSocket endpoints.
    assert live_feed._bybit_url().startswith("wss://")
    assert live_feed._okx_url().startswith("wss://")
    assert "tickers.BTCUSDT" in live_feed._bybit_subscribe(("BTC/USDT",))
    assert "BTC-USDT" in live_feed._okx_subscribe(("BTC/USDT",))


def test_ws_collect_ticks_dedupes_and_filters_stale_ticks():
    live_feed.clear_ticks()
    now = int(time.time())
    live_feed.store_tick("BTC/USDT", 48000.0, now, "binance", change_pct=1.2)
    sent = {}
    first = websocket_mod._collect_ticks(["BTC/USDT"], sent)
    assert len(first) == 1
    assert first[0]["symbol"] == "BTC/USDT"
    assert first[0]["price"] == 48000.0
    assert first[0]["source"] == "binance"
    assert abs(first[0]["change_pct"] - 1.2) < 1e-9
    # Same timestamp is not re-sent.
    assert websocket_mod._collect_ticks(["BTC/USDT"], sent) == []
    # A newer tick is sent.
    live_feed.store_tick("BTC/USDT", 48100.0, now + 1, "binance")
    second = websocket_mod._collect_ticks(["BTC/USDT"], sent)
    assert len(second) == 1 and second[0]["price"] == 48100.0
    # Stale ticks (> max age) are ignored even if never sent.
    live_feed.clear_ticks()
    live_feed._ticks["BTC/USDT"] = {
        "symbol": "BTC/USDT",
        "price": 1.0,
        "ts": now - websocket_mod.WS_TICK_MAX_AGE_SECONDS - 5,
        "source": "binance",
    }
    assert websocket_mod._collect_ticks(["BTC/USDT"], {}) == []


def test_ws_collect_ticks_supports_source_pinned_subscriptions():
    now = int(time.time())
    live_feed.store_tick("BTC/USDT", 100.0, now, "binance")
    live_feed.store_tick("BTC/USDT", 100.5, now - 1, "bybit")
    sent = {}
    auto = websocket_mod._collect_ticks(["BTC/USDT"], sent)
    bybit = websocket_mod._collect_ticks([{"symbol": "BTC/USDT", "source": "bybit"}], sent)
    assert len(auto) == 1 and auto[0]["source"] == "binance" and auto[0]["price"] == 100.0
    assert auto[0]["for_source"] == "auto"
    assert len(bybit) == 1 and bybit[0]["source"] == "bybit" and bybit[0]["price"] == 100.5
    assert bybit[0]["for_source"] == "bybit"
    # Deduped per (source, symbol) pair.
    assert websocket_mod._collect_ticks([{"symbol": "BTC/USDT", "source": "bybit"}], sent) == []
    assert websocket_mod._collect_ticks(["BTC/USDT"], sent) == []


def test_ws_protocol_pushes_ticks_for_subscribed_symbol(client, monkeypatch):
    """End-to-end: subscribe over /ws/market and receive a pushed tick."""
    import contextlib
    import secrets

    async def _no_quotes(symbols):  # noqa: ARG001
        return {}

    monkeypatch.setattr(websocket_mod, "_poll_quotes_bounded", _no_quotes)
    name = "wsticks_" + secrets.token_hex(4)
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "WsTickTest!2026x"},
    )
    assert reg.status_code == 200, reg.text
    token = reg.json()["access_token"]
    url = f"/ws/market?token={token}"
    live_feed.clear_ticks()
    with contextlib.ExitStack() as stack:
        ws = stack.enter_context(client.websocket_connect(url))
        ws.send_json({"action": "subscribe", "symbols": ["BTC/USDT"]})
        reply = ws.receive_json()
        assert reply["type"] == "subscribed" and reply["symbols"] == ["BTC/USDT"]
        live_feed.store_tick("BTC/USDT", 48250.25, int(time.time()), "binance")
        seen_tick = False
        for _ in range(4):
            msg = ws.receive_json()
            if msg.get("type") == "ticks" and any(
                t.get("symbol") == "BTC/USDT" and t.get("price") == 48250.25
                for t in msg.get("ticks", [])
            ):
                seen_tick = True
                break
        assert seen_tick
