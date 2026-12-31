"""Tests for real-time streaming ticks, session-aware freshness and overlays.

Everything here is offline: WebSocket message handlers are pure functions,
the tick store is process-local, and provider/HTTP seams are monkeypatched.
"""
from __future__ import annotations

import asyncio
import copy
import json
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from app.services import chart_data, live_feed, market_data, providers, trade_plan

ET = ZoneInfo("America/New_York")


def _et(year: int, month: int, day: int, hour: int, minute: int = 0, second: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=ET).timestamp())


def _crypto_info(symbol: str = "BTC/USDT") -> dict:
    return {"symbol": symbol, "asset_class": "crypto"}


def _stock_info(symbol: str = "AAPL") -> dict:
    return {"symbol": symbol, "asset_class": "stock"}


def _futures_info(symbol: str = "GC=F") -> dict:
    return {"symbol": symbol, "asset_class": "commodity"}


@pytest.fixture(autouse=True)
def _clean_live_state(monkeypatch):
    """Keep every test independent of ticks, interests and provider keys."""
    settings = get_settings()
    chart_data.clear_cache()
    live_feed.clear_ticks()
    for store in live_feed._INTERESTS.values():
        store.clear()
    for state in live_feed._FEED_STATE.values():
        state.update({"connected": False, "last_tick_at": None, "last_error": None, "reconnects": 0})
    live_feed._RUNNING = False
    live_feed._FEED_TASKS = []
    for attr, value in {
        "POLYGON_API_KEY": "",
        "TWELVEDATA_API_KEY": "",
        "TIINGO_TOKEN": "",
        "ALPHAVANTAGE_KEY": "",
        "FINNHUB_API_KEY": "",
        "ALPACA_API_KEY": "",
        "ALPACA_SECRET": "",
        "ALPACA_DATA_FEED": "iex",
        "DATA_FEED_POLICY": "balanced",
        "MARKET_DATA_DB_CACHE": False,
    }.items():
        monkeypatch.setattr(settings, attr, value)
    yield
    chart_data.clear_cache()
    live_feed.clear_ticks()
    live_feed._RUNNING = False
    live_feed._FEED_TASKS = []


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post(
        "/api/auth/register",
        json={"username": "live_tester", "email": "live@example.com", "password": "Secret12345"},
    )
    resp = client.post(
        "/api/auth/login", json={"username": "live_tester", "password": "Secret12345"}
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# --------------------------------------------------------------------------- #
# Session-aware freshness
# --------------------------------------------------------------------------- #
def test_freshness_tolerance_scales_with_the_bar():
    assert live_feed.freshness_tolerance(60) == 120
    assert live_feed.freshness_tolerance(300) == 600
    assert live_feed.freshness_tolerance(3600) == 3900
    assert live_feed.freshness_tolerance(86400) == 86700


def test_freshness_reference_crypto_is_always_now():
    now = _et(2026, 12, 19, 12, 0)  # Saturday
    assert live_feed.freshness_reference(_crypto_info(), now) == now
    assert live_feed.market_is_closed(_crypto_info(), now) is False


def test_freshness_reference_fx_weekend():
    friday_close = _et(2026, 12, 18, 17, 0)
    assert live_feed.freshness_reference({"symbol": "EURUSD", "asset_class": "forex"}, friday_close - 60) == friday_close - 60
    assert live_feed.freshness_reference({"symbol": "EURUSD", "asset_class": "forex"}, friday_close + 60) == friday_close
    assert live_feed.freshness_reference({"symbol": "EURUSD", "asset_class": "forex"}, _et(2026, 12, 19, 12, 0)) == friday_close
    assert live_feed.freshness_reference({"symbol": "EURUSD", "asset_class": "forex"}, _et(2026, 12, 20, 16, 59)) == friday_close
    sunday_open = _et(2026, 12, 20, 17, 1)
    assert live_feed.freshness_reference({"symbol": "EURUSD", "asset_class": "forex"}, sunday_open) == sunday_open
    assert live_feed.fx_market_open(sunday_open) is True


def test_freshness_reference_futures_weekend_and_maintenance():
    info = _futures_info()
    friday_break = _et(2026, 12, 18, 17, 0)
    assert live_feed.freshness_reference(info, friday_break - 60) == friday_break - 60
    assert live_feed.freshness_reference(info, friday_break + 60) == friday_break
    assert live_feed.freshness_reference(info, _et(2026, 12, 19, 12, 0)) == friday_break
    # Futures reopen at 18:00 ET on Sunday (one hour after FX).
    assert live_feed.freshness_reference(info, _et(2026, 12, 20, 17, 59)) == friday_break
    sunday_open = _et(2026, 12, 20, 18, 1)
    assert live_feed.freshness_reference(info, sunday_open) == sunday_open
    # Mon-Thu maintenance break 17:00-18:00 ET.
    monday_break = _et(2026, 12, 21, 17, 0)
    assert live_feed.freshness_reference(info, monday_break + 1800) == monday_break
    assert live_feed.freshness_reference(info, monday_break + 3601) == monday_break + 3601
    assert live_feed.futures_market_open(monday_break + 1800) is False
    assert live_feed.futures_market_open(monday_break + 3601) is True


def test_freshness_reference_us_equity_session_close_and_holidays():
    info = _stock_info()
    monday_open = _et(2026, 12, 21, 9, 30)
    assert live_feed.freshness_reference(info, monday_open) == monday_open
    assert live_feed.freshness_reference(info, _et(2026, 12, 21, 15, 59)) == _et(2026, 12, 21, 15, 59)
    # Before the open and after the close the reference is the last 16:00 ET close.
    assert live_feed.freshness_reference(info, _et(2026, 12, 21, 9, 29)) == _et(2026, 12, 18, 16, 0)
    assert live_feed.freshness_reference(info, _et(2026, 12, 21, 16, 1)) == _et(2026, 12, 21, 16, 0)
    assert live_feed.freshness_reference(info, _et(2026, 12, 19, 12, 0)) == _et(2026, 12, 18, 16, 0)
    # Christmas 2026 is a Friday: the reference rolls back to Thursday's close.
    assert live_feed.freshness_reference(info, _et(2026, 12, 25, 12, 0)) == _et(2026, 12, 24, 16, 0)
    assert live_feed.market_is_closed(info, _et(2026, 12, 25, 12, 0)) is True
    # US indices follow the same session; international listings never fake a delay.
    assert live_feed.freshness_reference({"symbol": "^GSPC", "asset_class": "index"}, _et(2026, 12, 19, 12, 0)) == _et(2026, 12, 18, 16, 0)
    assert live_feed.freshness_reference({"symbol": "0700.HK", "asset_class": "stock"}, _et(2026, 12, 19, 12, 0)) == _et(2026, 12, 19, 12, 0)
    assert live_feed.freshness_reference({"symbol": "BRK.B", "asset_class": "stock"}, _et(2026, 12, 19, 12, 0)) == _et(2026, 12, 18, 16, 0)


def test_history_is_current_distinguishes_ten_minute_delay_from_fresh_bar():
    now = _et(2026, 12, 17, 22, 45)  # Thursday evening: futures are open.
    info = _futures_info()
    assert live_feed.history_is_current(now - 600, None, 60, reference_ts=now) is False
    assert live_feed.history_is_current(now - 57, None, 60, reference_ts=now) is True
    # Outside the US session the newest 1m bar only has to be near the close.
    stock = _stock_info()
    ref = _et(2026, 12, 21, 16, 0)
    after_close = _et(2026, 12, 21, 20, 0)
    assert live_feed.freshness_reference(stock, after_close) == ref
    assert live_feed.history_is_current(ref - 30, None, 60, reference_ts=ref) is True
    assert live_feed.history_is_current(ref - 3600, None, 60, reference_ts=ref) is False


def test_tick_freshness_requires_open_market_and_recent_stamp():
    now = _et(2026, 12, 17, 22, 45)
    info = _futures_info()
    assert live_feed.tick_is_fresh({"price": 2350.0, "ts": now - 600}, info, 60, now) is False
    assert live_feed.tick_is_fresh({"price": 2350.0, "ts": now - 57}, info, 60, now) is True
    assert live_feed.tick_is_fresh({"price": 0.0, "ts": now - 1}, info, 60, now) is False
    assert live_feed.tick_is_fresh({"price": 2350.0, "ts": now + 60}, info, 60, now) is False
    assert live_feed.tick_is_fresh(None, info, 60, now) is False
    # US stocks are closed over the weekend; crypto is always open.
    saturday = _et(2026, 12, 19, 12, 0)
    assert live_feed.tick_is_fresh({"price": 190.0, "ts": saturday - 10}, _stock_info(), 60, saturday) is False
    assert live_feed.tick_is_fresh({"price": 97000.0, "ts": saturday - 10}, _crypto_info(), 60, saturday) is True


# --------------------------------------------------------------------------- #
# Tick store and pure WebSocket handlers
# --------------------------------------------------------------------------- #
def test_tick_store_validates_and_supports_pair_lookup():
    now = int(time.time())
    tick = live_feed.store_tick(
        "btcusdt", 100.5, now, "binance",
        open=99.0, high=101.0, low=98.0, volume=12.5, change_pct=1.2,
    )
    assert tick is not None
    assert tick["symbol"] == "BTCUSDT"
    assert tick["price"] == 100.5 and tick["ts"] == now and tick["source"] == "binance"
    assert tick["open"] == 99.0 and tick["high"] == 101.0 and tick["low"] == 98.0
    assert tick["volume"] == 12.5 and tick["change_pct"] == 1.2
    assert live_feed.get_tick("BTC/USDT")["price"] == 100.5
    assert live_feed.get_tick("btc/usdt")["price"] == 100.5
    assert live_feed.get_tick("ETH/USDT") is None
    assert live_feed.store_tick("BTC/USDT", 0, now, "binance") is None
    assert live_feed.store_tick("BTC/USDT", 100.0, now - 301, "binance") is None
    assert live_feed.store_tick("BTC/USDT", 100.0, now + 60, "binance") is None
    # An older print never replaces a newer one.
    assert live_feed.store_tick("BTC/USDT", 99.0, now - 10, "binance") is None
    assert live_feed.get_tick("BTC/USDT")["price"] == 100.5


def test_binance_handler_stores_ticker_message():
    now_ms = int(time.time() * 1000)
    message = json.dumps({
        "stream": "btcusdt@ticker",
        "data": {
            "s": "BTCUSDT", "c": "101.5", "E": now_ms,
            "o": "99.0", "h": "102.0", "l": "98.0", "v": "12.5", "P": "1.25",
        },
    })
    tick = live_feed._handle_binance_message(message)
    assert tick is not None
    assert tick["symbol"] == "BTC/USDT" and tick["price"] == 101.5
    assert tick["source"] == "binance" and tick["open"] == 99.0
    assert live_feed.get_tick("BTC/USDT")["high"] == 102.0
    assert live_feed._handle_binance_message("not json") is None
    assert live_feed._handle_binance_message({"data": {}}) is None


def test_finnhub_handler_stores_trades():
    now_ms = int(time.time() * 1000)
    ticks = live_feed._handle_finnhub_message(json.dumps({
        "type": "trade",
        "data": [
            {"s": "AAPL", "p": 190.5, "t": now_ms},
            {"s": "MSFT", "p": 420.0, "t": now_ms},
            {"s": "", "p": 1.0, "t": now_ms},
        ],
    }))
    assert [t["symbol"] for t in ticks] == ["AAPL", "MSFT"]
    assert live_feed.get_tick("AAPL")["price"] == 190.5
    assert live_feed.get_tick("MSFT")["source"] == "finnhub"
    assert live_feed._handle_finnhub_message(json.dumps({"type": "ping"})) == []
    assert live_feed._handle_finnhub_message(json.dumps({"type": "trade", "data": "bad"})) == []


def test_twelvedata_handler_normalizes_fx_symbol():
    now = int(time.time())
    tick = live_feed._handle_twelvedata_message(json.dumps({
        "event": "price", "symbol": "EUR/USD", "price": "1.0842", "timestamp": now,
    }))
    assert tick is not None and tick["symbol"] == "EURUSD"
    assert tick["source"] == "twelvedata" and tick["price"] == 1.0842
    assert live_feed.get_tick("EUR/USD")["price"] == 1.0842
    assert live_feed._handle_twelvedata_message(json.dumps({"event": "subscribe-status"})) is None


def test_interest_lru_is_bounded_per_feed():
    for i in range(65):
        assert live_feed.note_interest({"symbol": f"C{i}/USDT", "asset_class": "crypto"}) == "crypto"
    assert len(live_feed._INTERESTS["crypto"]) == 60
    assert "C0/USDT" not in live_feed._INTERESTS["crypto"]
    assert "C64/USDT" in live_feed._INTERESTS["crypto"]

    for i in range(55):
        sym = "A" + chr(65 + i // 26) + chr(65 + i % 26)
        assert live_feed.note_interest({"symbol": sym, "asset_class": "stock"}) == "stocks"
    assert len(live_feed._INTERESTS["stocks"]) == 50

    for i in range(15):
        assert live_feed.note_interest({"symbol": f"PAIR{i}", "asset_class": "forex"}) == "forex"
    assert len(live_feed._INTERESTS["forex"]) == 12

    assert live_feed.note_interest(_futures_info()) is None
    assert live_feed.note_interest({"symbol": "^GSPC", "asset_class": "index"}) is None
    assert live_feed.note_interest({"symbol": "0700.HK", "asset_class": "stock"}) is None


def test_status_is_secret_free(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "FINNHUB_API_KEY", "fh-super-secret")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-super-secret")
    live_feed.note_interest(_crypto_info())
    out = live_feed.status()
    blob = json.dumps(out)
    assert "super-secret" not in blob
    assert out["enabled"] is True and out["running"] is False
    assert out["feeds"]["crypto"]["provider"] == "binance"
    assert out["feeds"]["crypto"]["interests"] == 1
    assert out["feeds"]["crypto"]["cap"] == 60
    assert out["feeds"]["stocks"]["cap"] == 50
    assert out["feeds"]["forex"]["cap"] == 12
    assert out["tick_count"] == 0


def test_start_is_a_noop_in_the_test_environment():
    assert asyncio.run(live_feed.start()) is False
    assert live_feed._FEED_TASKS == []


def test_start_stop_lifecycle(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    async def fake_run(feed: str) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(live_feed, "_run_feed", fake_run)

    async def scenario() -> None:
        try:
            assert await live_feed.start() is True
            assert await live_feed.start() is False
            await asyncio.sleep(0)
            status = live_feed.status()
            assert status["enabled"] is True and status["running"] is True
        finally:
            await live_feed.stop()
        assert live_feed.status()["running"] is False
        assert live_feed._FEED_TASKS == []

    asyncio.run(scenario())


def test_live_status_endpoint_requires_auth_and_is_secret_free(client, auth):
    assert client.get("/api/chart/live/status").status_code == 401
    r = client.get("/api/chart/live/status", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert {"enabled", "running", "feeds", "tick_count"} <= set(body)
    assert set(body["feeds"]) == {"crypto", "stocks", "forex"}
    assert "token" not in json.dumps(body).lower()


# --------------------------------------------------------------------------- #
# Tick overlay
# --------------------------------------------------------------------------- #
def _payload(
    symbol: str,
    interval: str,
    bars: list,
    *,
    live: bool = True,
    source: str = "yahoo",
    asset_class: str = "crypto",
    precision: int = 2,
) -> dict:
    last = bars[-1]
    return {
        "symbol": symbol,
        "name": symbol,
        "category": "crypto" if asset_class == "crypto" else "stocks",
        "asset_class": asset_class,
        "exchange": "TEST",
        "currency": "USD",
        "precision": precision,
        "interval": interval,
        "source": source,
        "live": live,
        "bars": bars,
        "quote": {
            "price": float(last["close"]),
            "change": 0.0,
            "change_pct": 0.0,
            "open": float(last["open"]),
            "high": float(last["high"]),
            "low": float(last["low"]),
            "prev_close": float(last["open"]),
            "volume": float(last.get("volume") or 0.0),
            "updated_at": 0,
        },
        "fetched_at": int(time.time()),
    }


def _inject_tick(symbol: str, price: float, ts: int, source: str = "binance", **extra) -> dict:
    tick = {
        "symbol": symbol,
        "price": float(price),
        "ts": int(ts),
        "source": source,
        "received_at": time.time(),
    }
    tick.update(extra)
    live_feed._ticks[symbol] = tick
    return tick


def test_spot_metal_never_overlays_a_futures_history_proxy():
    info = chart_data.describe("XAUUSD")
    assert info["yahoo"] == "XAUUSD=X"
    assert chart_data.describe("GC=F")["yahoo"] == "GC=F"
    now = int(time.time())
    _inject_tick("XAUUSD", 2400.0, now, source="twelvedata")
    payload = _payload("XAUUSD", "1d", _daily_bars(20, 0), asset_class="forex", source="yahoo")
    payload["exchange"] = "CMX"  # stale/pre-fix futures series mislabeled as spot
    assert chart_data._apply_live_tick(payload, info, now) is payload
    assert chart_data._is_futures_proxy_for_spot(info, "CMX") is True
    assert chart_data._is_futures_proxy_for_spot(info, "POLYGON") is False


def test_overlay_updates_forming_bar_without_accumulating_volume():
    bucket = (int(time.time()) // 300) * 300
    now = bucket + 60
    bars = [
        {"time": bucket - 300, "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "volume": 10.0},
        {"time": bucket, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 50.0},
    ]
    payload = _payload("BTC/USDT", "5m", bars)
    before = copy.deepcopy(payload)
    _inject_tick("BTC/USDT", 102.25, bucket + 30)
    out = chart_data._apply_live_tick(payload, _crypto_info(), now)
    assert out["bars"][-1]["time"] == bucket
    assert out["bars"][-1]["close"] == 102.25
    assert out["bars"][-1]["high"] == 102.25
    assert out["bars"][-1]["low"] == 99.0
    assert out["bars"][-1]["volume"] == 50.0
    assert out["quote"]["price"] == 102.25
    assert out["quote"]["updated_at"] == bucket + 30
    assert out["live_tick"] is True and out["tick_source"] == "binance"
    assert out["tick_at"] == bucket + 30 and out["tick_age_seconds"] == 30
    assert out["delayed"] is False and out["market_closed"] is False
    assert payload == before  # cached payload is never mutated


def test_overlay_appends_one_bar_for_a_new_bucket_even_across_gaps():
    bucket = (int(time.time()) // 300) * 300
    bars = [{"time": bucket - 3600, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}]
    payload = _payload("BTC/USDT", "5m", bars)
    _inject_tick("BTC/USDT", 103.0, bucket + 30)
    out = chart_data._apply_live_tick(payload, _crypto_info(), bucket + 60)
    assert len(out["bars"]) == 2
    assert out["bars"][-1] == {
        # New forming candle opens at the previous close (standard continuity),
        # not at the first tick price.
        "time": bucket, "open": 100.5, "high": 103.0, "low": 100.5,
        "close": 103.0, "volume": 0.0,
    }
    assert out["bars"][0]["close"] == 100.5


def test_overlay_uses_the_us_session_anchor_for_equities():
    day = datetime(2026, 12, 16, tzinfo=ET)  # Wednesday
    bars = []
    for i in range(3):  # 09:30, 09:45, 10:00 ET
        t = int(day.replace(hour=9, minute=30).timestamp()) + i * 900
        bars.append({"time": t, "open": 100.0 + i, "high": 101.0 + i,
                     "low": 99.0 + i, "close": 100.5 + i, "volume": 10.0})
    tick_ts = int(day.replace(hour=10, minute=22).timestamp())
    payload = _payload("AAPL", "15m", bars, asset_class="stock", source="twelvedata")
    _inject_tick("AAPL", 101.5, tick_ts, source="finnhub")
    out = chart_data._apply_live_tick(payload, _stock_info(), tick_ts)
    # 09:30 anchor + 15m => 10:15 ET, not the UTC-aligned 15:15 UTC bucket.
    assert out["bars"][-1]["time"] == int(day.replace(hour=10, minute=15).timestamp())
    assert out["tick_source"] == "finnhub"


def test_overlay_updates_todays_daily_bar_without_changing_volume():
    today = datetime.now(timezone.utc).date()
    tick_ts = int(datetime(today.year, today.month, today.day, 12, 0, tzinfo=timezone.utc).timestamp())
    bars = [{"time": today.isoformat(), "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 25.0}]
    payload = _payload("BTC/USDT", "1d", bars)
    _inject_tick("BTC/USDT", 103.0, tick_ts)
    out = chart_data._apply_live_tick(payload, _crypto_info(), tick_ts + 10)
    assert out["bars"][-1]["time"] == today.isoformat()
    assert out["bars"][-1]["close"] == 103.0
    assert out["bars"][-1]["high"] == 103.0
    assert out["bars"][-1]["volume"] == 25.0


def test_overlay_appends_a_new_daily_bar_with_tick_ohlc():
    today = datetime.now(timezone.utc).date()
    last_day = today - timedelta(days=2)
    tick_ts = int(datetime(today.year, today.month, today.day, 12, 0, tzinfo=timezone.utc).timestamp())
    bars = [{"time": last_day.isoformat(), "open": 99.0, "high": 101.0, "low": 98.0, "close": 100.5, "volume": 25.0}]
    payload = _payload("BTC/USDT", "1d", bars)
    _inject_tick("BTC/USDT", 103.0, tick_ts, open=101.0, high=104.0, low=100.0, volume=500.0)
    out = chart_data._apply_live_tick(payload, _crypto_info(), tick_ts + 10)
    assert len(out["bars"]) == 2
    assert out["bars"][-1] == {
        "time": today.isoformat(), "open": 101.0, "high": 104.0,
        "low": 100.0, "close": 103.0, "volume": 500.0,
    }
    assert out["quote"]["prev_close"] == 100.5
    assert out["quote"]["change"] == 2.5


def test_overlay_ignores_older_daily_prints():
    today = datetime.now(timezone.utc).date()
    tomorrow = today + timedelta(days=1)
    tick_ts = int(datetime(today.year, today.month, today.day, 12, 0, tzinfo=timezone.utc).timestamp())
    bars = [{"time": tomorrow.isoformat(), "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}]
    payload = _payload("BTC/USDT", "1d", bars)
    _inject_tick("BTC/USDT", 103.0, tick_ts)
    assert chart_data._apply_live_tick(payload, _crypto_info(), tick_ts + 10) is payload


def test_overlay_is_suppressed_when_the_market_is_closed():
    saturday = _et(2026, 12, 19, 12, 0)
    bars = [{"time": saturday - 300, "open": 190.0, "high": 191.0, "low": 189.0, "close": 190.5, "volume": 10.0}]
    payload = _payload("AAPL", "5m", bars, asset_class="stock")
    _inject_tick("AAPL", 200.0, saturday - 10, source="finnhub")
    assert chart_data._apply_live_tick(payload, _stock_info(), saturday) is payload


def test_overlay_never_touches_synthetic_payloads():
    bucket = (int(time.time()) // 60) * 60
    bars = [{"time": bucket, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1.0}]
    payload = _payload("BTC/USDT", "1m", bars, live=False, source="synthetic")
    _inject_tick("BTC/USDT", 99.0, bucket)
    assert chart_data._apply_live_tick(payload, _crypto_info(), bucket + 10) is payload


def test_cache_hit_still_applies_a_fresh_tick(monkeypatch):
    now = int(time.time())
    bucket = (now // 60) * 60
    bars = [
        {"time": bucket - 60, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 5.0},
        {"time": bucket, "open": 100.5, "high": 101.5, "low": 100.0, "close": 101.0, "volume": 7.0},
    ]
    payload = _payload("BTC/USDT", "1m", bars)
    chart_data._cache_set("ohlcv:BTC/USDT:1m", payload, 30)
    _inject_tick("BTC/USDT", 105.0, now)

    async def boom(*args, **kwargs):
        raise AssertionError("upstream fetch must not run on a cache hit")

    monkeypatch.setattr(chart_data, "_fetch_series", boom)
    out = asyncio.run(chart_data._get_full_payload("BTC/USDT", "1m"))
    assert out["live_tick"] is True
    assert out["quote"]["price"] == 105.0


def test_quote_row_overlay_updates_a_spark_copy():
    now = int(time.time())
    row = {
        "symbol": "BTC/USDT", "price": 100.0, "change": 1.0, "change_pct": 1.0,
        "prev_close": 99.0, "source": "yahoo", "live": True, "spark": [97.0, 98.0, 100.0],
        "precision": 2, "currency": "USD", "delayed": True, "market_closed": True,
        "updated_at": 1,
    }
    _inject_tick("BTC/USDT", 102.0, now)
    out = chart_data._apply_tick_to_quote_row(row, _crypto_info(), now)
    assert out["price"] == 102.0
    assert out["spark"] == [97.0, 98.0, 102.0]
    assert row["spark"] == [97.0, 98.0, 100.0]
    assert out["live_tick"] is True and out["tick_source"] == "binance"
    assert out["delayed"] is False and out["market_closed"] is False
    assert out["updated_at"] == now
    # No tick or synthetic row: returned untouched.
    live_feed.clear_ticks()
    assert chart_data._apply_tick_to_quote_row(row, _crypto_info(), now) is row
    _inject_tick("BTC/USDT", 102.0, now)
    synthetic = dict(row, live=False)
    assert chart_data._apply_tick_to_quote_row(synthetic, _crypto_info(), now) is synthetic


# --------------------------------------------------------------------------- #
# Provider race and series selection
# --------------------------------------------------------------------------- #
def _daily_bars(n: int = 30, last_offset: int = 0, base: float = 100.0) -> list:
    last = datetime.now(timezone.utc).date() - timedelta(days=last_offset)
    out = []
    for i in range(n):
        day = last - timedelta(days=n - 1 - i)
        ts = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
        close = base + i * 0.5
        out.append({
            "date": day.isoformat(), "ts": ts,
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": 1000.0,
        })
    return out


def _unix_daily_bars(n: int = 30, last_offset: int = 0, base: float = 100.0) -> list:
    return [
        {
            "time": b["ts"], "open": b["open"], "high": b["high"],
            "low": b["low"], "close": b["close"], "volume": b["volume"],
        }
        for b in _daily_bars(n, last_offset, base)
    ]


def _install_race(monkeypatch, results: dict, realtime=("twelvedata",)):
    monkeypatch.setattr(providers, "configured_providers", lambda: ["polygon", "twelvedata"])
    monkeypatch.setattr(providers, "provider_supports", lambda pid, asset_class, symbol: True)
    monkeypatch.setattr(providers, "realtime_providers", lambda: set(realtime))
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 0)

    async def fake_call(pid, symbol, interval, start, end, info, **kwargs):
        return results[pid]

    monkeypatch.setattr(chart_data, "_call_provider", fake_call)


def test_current_provider_beats_a_longer_stale_series(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    _install_race(monkeypatch, {
        "polygon": _daily_bars(3000, last_offset=5),
        "twelvedata": _daily_bars(30, last_offset=0),
    })
    bars, source, meta = asyncio.run(
        chart_data._provider_chart("AAPL", "1d", lookback_days=3700)
    )
    assert bars and source == "twelvedata"


def test_freshest_stale_tail_wins_when_no_provider_is_current(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    _install_race(monkeypatch, {
        "polygon": _daily_bars(2000, last_offset=10),
        "twelvedata": _daily_bars(40, last_offset=3),
    })
    bars, source, meta = asyncio.run(
        chart_data._provider_chart("AAPL", "1d", lookback_days=3700)
    )
    assert bars and source == "twelvedata"
    assert bars[-1]["time"] == _daily_bars(40, last_offset=3)[-1]["date"]


def test_crypto_fetch_series_returns_current_ccxt_without_calling_providers(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def fake_ccxt(symbol, interval, max_bars=1000):
        return _unix_daily_bars(30, last_offset=0)

    async def must_not_run(*args, **kwargs):
        raise AssertionError("keyed/Yahoo must not run when CCXT is current")

    monkeypatch.setattr(chart_data, "_ccxt_chart", fake_ccxt)
    monkeypatch.setattr(chart_data, "_provider_chart", must_not_run)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", must_not_run)
    bars, source, meta = asyncio.run(chart_data._fetch_series("BTC/USDT", "1d"))
    assert bars and source == "ccxt"


def test_crypto_stale_ccxt_is_kept_but_a_current_keyed_series_wins(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def fake_ccxt(symbol, interval, max_bars=1000):
        return _unix_daily_bars(30, last_offset=10)

    async def fake_provider(symbol, interval, *args, **kwargs):
        return _unix_daily_bars(30, last_offset=0), "polygon", {}

    monkeypatch.setattr(chart_data, "_ccxt_chart", fake_ccxt)
    monkeypatch.setattr(chart_data, "_provider_chart", fake_provider)
    bars, source, meta = asyncio.run(chart_data._fetch_series("BTC/USDT", "1d"))
    assert bars and source == "polygon"


def test_crypto_stale_ccxt_remains_a_fallback_when_nothing_else_answers(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def fake_ccxt(symbol, interval, max_bars=1000):
        return _unix_daily_bars(30, last_offset=10)

    async def no_provider(symbol, interval, *args, **kwargs):
        return None, "synthetic", {}

    async def no_yahoo(*args, **kwargs):
        return None

    monkeypatch.setattr(chart_data, "_ccxt_chart", fake_ccxt)
    monkeypatch.setattr(chart_data, "_provider_chart", no_provider)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
    bars, source, meta = asyncio.run(chart_data._fetch_series("BTC/USDT", "1d"))
    assert bars and source == "ccxt"


# --------------------------------------------------------------------------- #
# Session-anchored resampling
# --------------------------------------------------------------------------- #
def _us_session_hourly() -> list:
    day = datetime(2026, 12, 16, tzinfo=ET)  # Wednesday
    bars = []
    for hour, minute in ((9, 30), (10, 30), (11, 30), (12, 30), (13, 30), (14, 30), (15, 30)):
        t = int(day.replace(hour=hour, minute=minute).timestamp())
        bars.append({"time": t, "open": 100.0, "high": 101.0, "low": 99.0,
                     "close": 100.5, "volume": 10.0})
    return bars


def test_resample_session_bars_anchors_at_0930_et():
    bars = _us_session_hourly()
    start = bars[0]["time"]
    out = chart_data.resample_session_bars(bars, 4 * 3600, _stock_info())
    assert [b["time"] for b in out] == [start, start + 4 * 3600]
    assert out[0]["volume"] == 40.0 and out[1]["volume"] == 30.0
    # Without an anchor the same bars fall into UTC-aligned buckets instead.
    utc = chart_data.resample_bars(bars, 4 * 3600)
    assert [b["time"] for b in utc] != [b["time"] for b in out]
    assert all(b["time"] % (4 * 3600) == 0 for b in utc)


def test_shape_bars_4h_uses_the_session_anchor_for_equities():
    bars = _us_session_hourly()
    shaped = chart_data._shape_bars(bars, "4h", chart_data.CHART_INTERVALS["4h"], _stock_info())
    assert [b["time"] for b in shaped] == [bars[0]["time"], bars[0]["time"] + 4 * 3600]


def test_shape_bars_45m_resamples_three_15m_bars_with_session_anchor():
    day = datetime(2026, 12, 16, tzinfo=ET)  # Wednesday
    start = int(day.replace(hour=9, minute=30).timestamp())
    bars = [
        {
            "time": start + i * 900, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1,
            "low": 99.5 + i * 0.1, "close": 100.1 + i * 0.1, "volume": 10.0,
        }
        for i in range(26)  # 09:30 .. 15:45 ET
    ]
    shaped = chart_data._shape_bars(bars, "45m", chart_data.CHART_INTERVALS["45m"], _stock_info())
    assert [b["time"] for b in shaped] == [start + i * 2700 for i in range(9)]
    assert shaped[0]["open"] == bars[0]["open"]
    assert shaped[0]["close"] == bars[2]["close"]
    assert shaped[0]["high"] == max(b["high"] for b in bars[:3])
    assert shaped[0]["low"] == min(b["low"] for b in bars[:3])
    assert shaped[0]["volume"] == pytest.approx(30.0)
    # The final 15:30 bucket only holds the last two 15m bars of the session.
    assert shaped[-1]["time"] == start + 8 * 2700
    assert shaped[-1]["close"] == bars[-1]["close"]
    assert shaped[-1]["volume"] == pytest.approx(20.0)


def test_provider_chart_45m_requests_15m_and_resamples(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    now = int(time.time())
    base = now - now % 2700  # 42 consecutive 15m bars = 14 full 45m buckets
    raw = [
        {"ts": base - 42 * 900 + i * 900, "open": 100.0 + i, "high": 101.0 + i,
         "low": 99.0 + i, "close": 100.5 + i, "volume": 10.0}
        for i in range(42)
    ]
    seen = {}

    async def fake_call(pid, symbol, provider_interval, start_s, end_s, info, **kwargs):
        seen["interval"] = provider_interval
        return raw

    monkeypatch.setattr(providers, "configured_providers", lambda: ["twelvedata"])
    monkeypatch.setattr(providers, "realtime_providers", lambda: set())
    monkeypatch.setattr(providers, "provider_supports", lambda *a, **k: True)
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 0)
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})
    monkeypatch.setattr(chart_data, "_call_provider", fake_call)

    bars, source, _meta = asyncio.run(chart_data._provider_chart("BTC/USDT", "45m"))
    assert seen["interval"] == "15m" and source == "twelvedata"
    assert bars and len(bars) == 14
    assert all(b["time"] % 2700 == 0 for b in bars)
    assert bars[0]["time"] == base - 14 * 2700
    assert bars[-1]["time"] == base - 2700
    assert bars[0]["open"] == pytest.approx(100.0)
    assert bars[0]["close"] == pytest.approx(102.5)
    assert bars[0]["high"] == pytest.approx(103.0)
    assert bars[0]["low"] == pytest.approx(99.0)
    assert bars[0]["volume"] == pytest.approx(30.0)
    assert bars[1]["open"] == pytest.approx(103.0)
    assert bars[1]["close"] == pytest.approx(105.5)


def test_resample_session_bars_keeps_utc_for_non_session_shapes():
    day = datetime(2026, 12, 16, tzinfo=timezone.utc)
    bars = []
    for i in range(8):
        t = int(day.replace(hour=i).timestamp())
        bars.append({"time": t, "open": 100.0, "high": 101.0, "low": 99.0,
                     "close": 100.5, "volume": 1.0})
    out = chart_data.resample_session_bars(bars, 4 * 3600, _stock_info())
    assert all(b["time"] % (4 * 3600) == 0 for b in out)


def test_trade_plan_45m_resamples_through_the_session_helper(monkeypatch):
    fifteen = []
    for day_offset in range(3):
        day = datetime(2026, 12, 14 + day_offset, tzinfo=ET)
        for i in range(26):  # 09:30 .. 15:45 ET
            t = int(day.replace(hour=9, minute=30).timestamp()) + i * 900
            fifteen.append({
                "time": t, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1,
                "low": 99.5 + i * 0.1, "close": 100.1 + i * 0.1, "volume": 10.0,
            })

    async def fake_ohlcv(symbol, interval="15m", limit=500):
        return {
            "symbol": symbol, "name": "Test Co", "asset_class": "stock",
            "interval": interval, "precision": 2, "source": "yahoo", "live": True,
            "bars": fifteen,
            "quote": {"price": fifteen[-1]["close"], "updated_at": 123},
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)
    seen = {}
    real = chart_data.resample_session_bars

    def spy(bars, period_seconds, info=None):
        seen["period"] = period_seconds
        seen["info"] = info
        return real(bars, period_seconds, info)

    monkeypatch.setattr(chart_data, "resample_session_bars", spy)
    payload = asyncio.run(trade_plan.analyze("AAPL", "45m", 1.0, 25_000.0))
    assert seen["period"] == 2700
    assert seen["info"]["asset_class"] == "stock"
    assert payload["interval"] == "45m"
    assert payload["plan"]["entry"] > 0


# --------------------------------------------------------------------------- #
# Cache TTLs
# --------------------------------------------------------------------------- #
def _cached_ttl(key: str) -> float:
    expires, _value = chart_data._CACHE[key]
    return expires - time.time()


def _intraday_bars(n: int = 30, step: int = 3600, last_ts: int | None = None) -> list:
    end = int(last_ts if last_ts is not None else time.time())
    end -= end % step
    return [
        {
            "time": end - (n - 1 - i) * step,
            "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1,
            "low": 99.5 + i * 0.1, "close": 100.1 + i * 0.1, "volume": 10.0,
        }
        for i in range(n)
    ]


@pytest.mark.parametrize(
    "interval,ttl",
    [("1m", 4), ("5m", 8), ("15m", 12), ("30m", 15), ("45m", 18), ("1h", 20),
     ("4h", 30), ("1d", 60), ("1w", 300), ("1M", 600)],
)
def test_chart_interval_ttls_are_short(interval, ttl):
    assert chart_data.CHART_INTERVALS[interval]["ttl"] == ttl


def test_market_data_45m_resamples_15m_bars_and_caps_span():
    base = 1_800_000_000 - (1_800_000_000 % 2700)
    raw = [
        {"ts": base + i * 900, "open": 10.0 + i, "high": 11.0 + i,
         "low": 9.0 + i, "close": 10.5 + i, "volume": 2.0}
        for i in range(6)
    ]
    out = market_data.MarketDataService._resample_45m(raw)
    assert [b["ts"] for b in out] == [base, base + 2700]
    assert out[0]["open"] == 10.0 and out[0]["close"] == 12.5
    assert out[0]["high"] == 13.0 and out[0]["low"] == 9.0
    assert out[0]["volume"] == pytest.approx(6.0)
    assert "T" in out[0]["date"]
    validate = market_data.MarketDataService.validate_ohlcv_params
    assert validate("2026-11-15", "2026-12-31", "45m")[2] == "45m"
    with pytest.raises(ValueError):
        validate("2026-10-01", "2026-12-31", "45m")
    synth = market_data.MarketDataService.synthetic_bars("AAPL", "2026-12-01", "2026-12-05", "45m")
    assert synth and {"date", "open", "high", "low", "close", "volume"} <= set(synth[0])


def test_chart_cache_ttl_caps_delayed_and_synthetic(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    now = int(time.time())
    cases = [
        (_intraday_bars(last_ts=now - 60), "yahoo", 20.0),
        (_intraday_bars(last_ts=now - 7200), "yahoo", 4.0),
        (None, "synthetic", 5.0),
    ]
    for bars, source, expected in cases:
        chart_data.clear_cache()

        async def fake_series(symbol, interval, _bars=bars, _source=source):
            return _bars, _source, {}

        monkeypatch.setattr(chart_data, "_fetch_series", fake_series)
        asyncio.run(chart_data._get_full_payload("BTC/USDT", "1h"))
        assert expected - 1.0 <= _cached_ttl("ohlcv:BTC/USDT:1h") <= expected + 1.0


def test_chart_live_session_bar_caps_cache_at_twenty_seconds(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def fake_series(symbol, interval):
        return _unix_daily_bars(30, 0), "yahoo", {}

    async def mark_session_bar(payload, info):
        payload["live_session_bar"] = True

    monkeypatch.setattr(chart_data, "_fetch_series", fake_series)
    monkeypatch.setattr(chart_data, "_ensure_current_session_bar", mark_session_bar)
    asyncio.run(chart_data._get_full_payload("AAPL", "1d"))
    assert 19.0 <= _cached_ttl("ohlcv:AAPL:1d") <= 21.0


def test_screener_series_ttl_caps(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    cases = [
        (_unix_daily_bars(30, 0), "polygon", 30.0),
        (_unix_daily_bars(30, 5), "polygon", 4.0),
        (None, "synthetic", 5.0),
    ]
    for bars, source, expected in cases:
        chart_data.clear_cache()

        async def fake_provider(symbol, interval, _bars=bars, _source=source, **kwargs):
            return _bars, _source, {}

        async def no_yahoo(*args, **kwargs):
            return None

        monkeypatch.setattr(chart_data, "_provider_chart", fake_provider)
        monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
        asyncio.run(chart_data._get_screener_payload("AAPL"))
        assert expected - 1.0 <= _cached_ttl("screener-series:AAPL") <= expected + 1.0


def test_final_screener_ttl_is_fifteen_seconds_when_live(monkeypatch):
    bars = _daily_bars(30, 0)
    live_flag = {"value": True}

    async def fake_payload(symbol):
        closes = [float(b["close"]) for b in bars]
        return {
            "symbol": symbol, "name": symbol, "category": "etf", "asset_class": "etf",
            "precision": 2, "source": "yahoo", "live": live_flag["value"],
            "bars": [{"time": b["ts"], "open": b["open"], "high": b["high"],
                      "low": b["low"], "close": b["close"], "volume": b["volume"]}
                     for b in bars],
            "quote": {"price": closes[-1], "change": 0.5, "change_pct": 0.5, "updated_at": 1},
        }

    monkeypatch.setattr(chart_data, "_get_screener_payload", fake_payload)
    asyncio.run(chart_data.get_screener("etf", 3))
    assert 14.0 <= _cached_ttl("screener:etf") <= 16.0

    chart_data.clear_cache()
    live_flag["value"] = False
    asyncio.run(chart_data.get_screener("etf", 3))
    assert 4.0 <= _cached_ttl("screener:etf") <= 6.0


def test_market_data_db_ttl_default_is_thirty_seconds():
    assert Settings.model_fields["MARKET_DATA_DB_TTL"].default == 30


def test_gold_stock_is_catalogued_with_a_synthetic_base_price():
    info = chart_data.describe("GOLD")
    assert info["name"] == "Barrick Gold Corp."
    assert info["category"] == "stocks" and info["asset_class"] == "stock"
    assert chart_data._synthetic_base_price("GOLD", "stock", 0) == pytest.approx(37.63)


# --------------------------------------------------------------------------- #
# Legacy MarketDataService overlay/caching
# --------------------------------------------------------------------------- #
def _service() -> market_data.MarketDataService:
    svc = market_data.MarketDataService()
    svc._redis_tried = True
    svc._redis = None
    return svc


def test_legacy_quote_overlays_a_stream_tick_when_the_feed_fails(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def no_ticker(symbol):
        return None

    monkeypatch.setattr(providers, "binance_ticker", no_ticker)
    now = int(time.time())
    _inject_tick(
        "BTC/USDT", 97000.0, now, source="binance",
        open=96500.0, high=97500.0, low=96000.0, volume=1200.0, change_pct=0.52,
    )
    svc = _service()
    quote = asyncio.run(svc.get_quote("BTC/USDT"))
    assert quote["source"] == "binance"
    assert quote["price"] == round(97000.0, 6)
    assert quote["open"] == round(96500.0, 6)
    # A cached quote is re-overlaid with the newest tick instead of going stale.
    _inject_tick("BTC/USDT", 98000.0, now, source="binance", change_pct=1.0)
    refreshed = asyncio.run(svc.get_quote("BTC/USDT"))
    assert refreshed["price"] == round(98000.0, 6)


def test_yahoo_futures_quote_row_is_marked_delayed(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)

    async def no_provider(symbol, interval, **kwargs):
        return None, "synthetic", {}

    async def fake_yahoo(*args, **kwargs):
        return _unix_daily_bars(30, 0), {}

    monkeypatch.setattr(chart_data, "_provider_chart", no_provider)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    quote = asyncio.run(chart_data._fetch_quote("GC=F"))
    assert quote["source"] == "yahoo" and quote["live"] is True
    assert quote["delayed"] is True
    # The delayed quote is cached briefly (4s) rather than like a live row (20s).
    assert 3.0 <= _cached_ttl("quote:GC=F") <= 5.0


def test_legacy_ohlcv_memory_ttl_and_cache_hit(monkeypatch):
    calls = {"n": 0}

    async def fake_keyed(symbol, asset_class, start, end, interval):
        calls["n"] += 1
        return _daily_bars(30, 0), "polygon"

    svc = _service()
    monkeypatch.setattr(svc, "_fetch_keyed", fake_keyed)
    args = ("AAPL", "2024-01-01", "2024-02-01")
    asyncio.run(svc.get_ohlcv(*args, "1d"))
    key = svc._key("ohlcv", "AAPL", "2024-01-01", "2024-02-01", "1d")
    assert 59.0 <= svc._mem[key].expires - time.time() <= 61.0
    asyncio.run(svc.get_ohlcv(*args, "1d"))
    assert calls["n"] == 1

    svc2 = _service()
    monkeypatch.setattr(svc2, "_fetch_keyed", fake_keyed)
    asyncio.run(svc2.get_ohlcv(*args, "1h"))
    key1h = svc2._key("ohlcv", "AAPL", "2024-01-01", "2024-02-01", "1h")
    assert 14.0 <= svc2._mem[key1h].expires - time.time() <= 16.0
