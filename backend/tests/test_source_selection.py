"""Tests for multi-source live ticks, source preference and delayed flags."""
import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import chart_data, live_feed

# Fixed open-market instant (Wed 2027-01-06 10:00 ET) so spot-gold overlay
# tests do not depend on the wall-clock date (weekends/FX holidays).
OPEN_NOW = int(datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc).timestamp())


@pytest.fixture(autouse=True)
def _clean_ticks():
    live_feed.clear_ticks()
    chart_data.clear_cache()
    yield
    live_feed.clear_ticks()
    chart_data.clear_cache()


def test_per_source_ticks_are_kept_separately_and_newest_drives_primary():
    now = int(time.time())
    live_feed.store_tick("BTC/USDT", 100.0, now - 2, "binance")
    live_feed.store_tick("BTC/USDT", 100.5, now - 1, "bybit")
    live_feed.store_tick("BTC/USDT", 99.5, now, "okx")
    # Headline tick is the newest across venues.
    assert live_feed.get_tick("BTC/USDT")["price"] == 99.5
    assert live_feed.get_tick("BTC/USDT")["source"] == "okx"
    # Each venue keeps its own quote for pinned multi-chart panels.
    assert live_feed.get_tick_for_source("BTC/USDT", "binance")["price"] == 100.0
    assert live_feed.get_tick_for_source("BTC/USDT", "bybit")["price"] == 100.5
    assert live_feed.get_tick_for_source("BTC/USDT", "okx")["price"] == 99.5
    assert live_feed.get_tick_for_source("BTC/USDT", "auto")["price"] == 99.5
    assert live_feed.get_tick_for_source("BTC/USDT", "twelvedata") is None
    # An older print from the same venue is rejected without touching others.
    assert live_feed.store_tick("BTC/USDT", 98.0, now - 5, "bybit") is None
    assert live_feed.get_tick_for_source("BTC/USDT", "bybit")["price"] == 100.5
    # Compact alias lookup works for source-specific ticks too.
    assert live_feed.get_tick_for_source("BTCUSDT", "binance")["price"] == 100.0


def test_keyless_source_picks_newest_of_cnbc_and_goldapi():
    now = int(time.time())
    live_feed.store_tick("XAUUSD", 3500.0, now - 4, "goldapi")
    live_feed.store_tick("XAUUSD", 3501.0, now - 1, "twelvedata")
    keyless = live_feed.get_tick_for_source("XAUUSD", "keyless")
    assert keyless["source"] == "goldapi" and keyless["price"] == 3500.0
    # Headline stays the newest tick (Twelve Data here).
    assert live_feed.get_tick("XAUUSD")["source"] == "twelvedata"


def test_swissquote_tick_is_fastest_keyless_source_and_pins_cleanly():
    now = int(time.time())
    live_feed.store_tick("XAUUSD", 3500.0, now - 5, "twelvedata")
    live_feed.store_tick("XAUUSD", 3499.0, now - 4, "goldapi")
    live_feed.store_tick("XAUUSD", 3502.0, now, "swissquote")
    # Swissquote is the newest print, so it drives both keyless and headline.
    keyless = live_feed.get_tick_for_source("XAUUSD", "keyless")
    assert keyless["source"] == "swissquote" and keyless["price"] == 3502.0
    assert live_feed.get_tick_for_source("XAUUSD", "tape")["source"] == "swissquote"
    assert live_feed.get_tick_for_source("XAUUSD", "swissquote")["price"] == 3502.0
    assert live_feed.get_tick("XAUUSD")["source"] == "swissquote"
    # A stale Twelve Data print arriving late never regresses the headline.
    assert live_feed.store_tick("XAUUSD", 3500.5, now - 6, "twelvedata") is None
    assert live_feed.get_tick("XAUUSD")["price"] == 3502.0
    # Pinned Twelve Data panels still see their own quote.
    assert live_feed.get_tick_for_source("XAUUSD", "twelvedata")["price"] == 3500.0


def test_swissquote_tick_overlays_chart_payload_and_quote_row(monkeypatch):
    now = OPEN_NOW
    monkeypatch.setattr(live_feed, "time", SimpleNamespace(time=lambda: float(now)))
    bucket = (now // 60) * 60
    payload = {
        "symbol": "XAUUSD",
        "interval": "1m",
        "asset_class": "forex",
        "exchange": "FX",
        "precision": 2,
        "currency": "USD",
        "source": "twelvedata",
        "live": True,
        "delayed": True,
        "stale": True,
        "bars": [
            {"time": bucket - 60, "open": 3498.0, "high": 3500.0, "low": 3497.0, "close": 3499.0, "volume": 0.0},
            {"time": bucket, "open": 3499.0, "high": 3502.0, "low": 3499.0, "close": 3501.0, "volume": 0.0},
        ],
        "quote": {
            "price": 3501.0, "prev_close": 3496.0, "open": 3499.0,
            "high": 3502.0, "low": 3499.0, "volume": 0.0, "updated_at": bucket,
        },
        "market_closed": False,
    }
    live_feed.store_tick("XAUUSD", 3502.4, now, "swissquote")
    info = {"symbol": "XAUUSD", "asset_class": "forex"}
    out = chart_data._apply_live_tick(payload, info, now + 1, source="swissquote")
    assert out["live_tick"] is True and out["tick_source"] == "swissquote"
    assert out["delayed"] is False and out["stale"] is False
    assert out["quote"]["price"] == 3502.4
    row = {
        "symbol": "XAUUSD", "price": 3501.0, "change": 1.0, "change_pct": 0.02,
        "prev_close": 3496.0, "source": "twelvedata", "live": True, "delayed": True,
        "stale": True, "market_closed": False, "updated_at": 1, "precision": 2,
        "currency": "USD", "spark": [3500.0, 3501.0], "exchange": "FX",
    }
    q = chart_data._apply_tick_to_quote_row(row, info, now + 1, source="keyless")
    assert q["tick_source"] == "swissquote" and q["price"] == 3502.4


def test_source_choice_validation():
    assert chart_data._normalize_source_choice(None) == "auto"
    assert chart_data._normalize_source_choice("Binance") == "binance"
    assert chart_data._normalize_source_choice("keyless") == "keyless"
    assert chart_data._normalize_source_choice("swissquote") == "swissquote"
    assert "swissquote" in chart_data.CHART_SOURCE_CHOICES
    from app.routers import websocket as ws_router

    assert "swissquote" in ws_router.WS_SOURCES
    for bad in ("bogus", "yahoo", "http://x", "binance;drop"):
        with pytest.raises(ValueError):
            chart_data._normalize_source_choice(bad)


def test_fresh_tick_clears_delayed_and_stale_on_chart_payload():
    now = int(time.time())
    bucket = (now // 60) * 60
    bars = [
        {"time": bucket - 60, "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "volume": 1.0},
        {"time": bucket, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 2.0},
    ]
    payload = {
        "symbol": "BTC/USDT",
        "interval": "1m",
        "asset_class": "crypto",
        "exchange": "BINANCE",
        "precision": 2,
        "currency": "USDT",
        "source": "twelvedata",
        "live": True,
        "delayed": True,
        "stale": True,
        "bars": bars,
        "quote": {
            "price": 100.5, "prev_close": 99.0, "open": 100.0,
            "high": 101.0, "low": 99.0, "volume": 2.0, "updated_at": bucket,
        },
        "market_closed": False,
    }
    live_feed.store_tick("BTC/USDT", 102.25, now, "binance")
    out = chart_data._apply_live_tick(payload, {"symbol": "BTC/USDT", "asset_class": "crypto"}, now + 5)
    assert out["live_tick"] is True and out["tick_source"] == "binance"
    assert out["delayed"] is False and out["stale"] is False
    assert out["quote"]["price"] == 102.25
    # The original (cached) payload is never mutated.
    assert payload["delayed"] is True and payload["quote"]["price"] == 100.5


def test_fresh_tick_clears_delayed_and_stale_on_quote_row(monkeypatch):
    now = OPEN_NOW
    monkeypatch.setattr(live_feed, "time", SimpleNamespace(time=lambda: float(now)))
    row = {
        "symbol": "XAUUSD", "price": 3500.0, "change": 1.0, "change_pct": 0.02,
        "prev_close": 3499.0, "source": "twelvedata", "live": True, "delayed": True,
        "stale": True, "market_closed": False, "updated_at": 1, "precision": 2,
        "currency": "USD", "spark": [3498.0, 3500.0], "exchange": "FX",
    }
    live_feed.store_tick("XAUUSD", 3502.5, now, "goldapi")
    out = chart_data._apply_tick_to_quote_row(row, {"symbol": "XAUUSD", "asset_class": "forex"}, now + 1)
    assert out["live_tick"] is True and out["tick_source"] == "goldapi"
    assert out["delayed"] is False and out["stale"] is False
    assert out["price"] == 3502.5
    # Pinned source requests only overlay that source's tick.
    row_btc = dict(row, symbol="BTC/USDT", exchange="BINANCE")
    live_feed.store_tick("BTC/USDT", 100.0, now, "binance")
    live_feed.store_tick("BTC/USDT", 100.5, now, "bybit")
    info = {"symbol": "BTC/USDT", "asset_class": "crypto"}
    out_binance = chart_data._apply_tick_to_quote_row(row_btc, info, now + 1, source="binance")
    assert out_binance["tick_source"] == "binance" and out_binance["price"] == 100.0
    fallback = chart_data._apply_tick_to_quote_row(row_btc, info, now + 1, source="twelvedata")
    assert fallback is row_btc  # no Twelve Data tick for BTC → untouched


def test_crypto_source_preference_orders_ccxt_exchange(monkeypatch):
    captured = {}

    async def fake_fetch(symbol, interval, prefer_exchange=None):
        captured["symbol"] = symbol
        captured["interval"] = interval
        captured["prefer_exchange"] = prefer_exchange
        return chart_data.synthetic_chart_bars(symbol, interval, 80), "ccxt", {"ccxtExchange": "BYBIT"}

    monkeypatch.setattr(chart_data, "_fetch_series", fake_fetch)
    out = asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "5m", 25, source="bybit"))
    assert captured["prefer_exchange"] == "bybit"
    assert out["source_preference"] == "bybit"
    assert len(out["bars"]) == 25

    # Non-crypto symbols never force a crypto exchange.
    asyncio.run(chart_data.get_chart_ohlcv("EURUSD", "5m", 25, source="twelvedata"))
    assert captured["prefer_exchange"] is None
    # Unknown sources fail validation instead of being silently ignored.
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "5m", 25, source="nope"))
