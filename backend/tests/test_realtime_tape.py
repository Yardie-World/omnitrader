"""Tests for the keyless real-time tape (CNBC quote cache + gold-api spot metals)."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import pytest

from app.services import live_feed, realtime_tape


@pytest.fixture(autouse=True)
def _clean_tape():
    realtime_tape.clear()
    live_feed.clear_ticks()
    yield
    realtime_tape.clear()
    live_feed.clear_ticks()


def test_cnbc_symbol_mapping():
    assert realtime_tape.cnbc_symbol_for("^GSPC") == ".SPX"
    assert realtime_tape.cnbc_symbol_for("^GDAXI", "index") == ".GDAXI"
    assert realtime_tape.cnbc_symbol_for("^TNX", "index") == "US10Y"
    assert realtime_tape.cnbc_symbol_for("GC=F", "commodity") == "@GC.1"
    assert realtime_tape.cnbc_symbol_for("CL=F", "commodity") == "@CL.1"
    assert realtime_tape.cnbc_symbol_for("EURUSD", "forex") == "EUR="
    assert realtime_tape.cnbc_symbol_for("GBPUSD", "forex") == "GBP="
    assert realtime_tape.cnbc_symbol_for("USDJPY", "forex") == "JPY="
    assert realtime_tape.cnbc_symbol_for("USDTRY", "forex") == "TRY="
    assert realtime_tape.cnbc_symbol_for("EURGBP", "forex") == "EURGBP="
    assert realtime_tape.cnbc_symbol_for("AAPL", "stock") == "AAPL"
    assert realtime_tape.cnbc_symbol_for("SPY", "etf") == "SPY"
    # Spot metals use gold-api; crypto uses Binance WebSocket.
    assert realtime_tape.cnbc_symbol_for("XAUUSD", "forex") is None
    assert realtime_tape.cnbc_symbol_for("BTC/USDT", "crypto") is None


def test_parse_cnbc_quote_handles_commas_percent_and_offsets():
    row = {
        "symbol": ".SPX", "last": "7,318.07", "open": "7,313.68",
        "high": "7,322.54", "low": "7,277.36", "change_pct": "-0.42%",
        "last_time": "2026-12-22T16:36:55.000-0500", "realTime": "true",
    }
    parsed = realtime_tape.parse_cnbc_quote(row)
    assert parsed is not None
    assert parsed["price"] == 7318.07
    assert parsed["change_pct"] == -0.42
    assert parsed["real_time"] is True
    assert parsed["ts"] == int(
        datetime(2026, 12, 22, 21, 36, 55, tzinfo=timezone.utc).timestamp()
    )
    # Placeholders / missing prices are skipped.
    assert realtime_tape.parse_cnbc_quote({"symbol": ".BSESN", "last": None}) is None
    assert realtime_tape.parse_cnbc_quote({"symbol": "X", "last": "N/A", "last_time": "2026-12-22"}) is None


def test_parse_gold_quote_and_iso_timestamp():
    parsed = realtime_tape.parse_gold_quote(
        "XAUUSD", {"price": 3608.51001, "updatedAt": "2026-12-23T01:12:37Z"}
    )
    assert parsed is not None and parsed["price"] == 3608.51001
    assert parsed["source"] == "goldapi" and parsed["ts"] > 0
    assert live_feed._to_epoch_seconds("2026-12-22T16:36:55.000-0500") > 0


def test_poll_once_stores_cnbc_and_gold_ticks(monkeypatch):
    now = int(time.time())
    realtime_tape.note_interest("^GSPC", "index")
    realtime_tape.note_interest("XAUUSD", "forex")

    async def fake_cnbc(mapping):
        assert mapping == {"^GSPC": ".SPX"}
        return [(
            "^GSPC",
            {
                "cnbc_symbol": ".SPX", "price": 7318.07, "ts": now,
                "open": 7313.68, "high": 7322.54, "low": 7277.36,
                "change_pct": -0.42, "volume": 0.0, "real_time": True,
            },
        )]

    async def fake_gold(symbol):
        assert symbol == "XAUUSD"
        return {"symbol": "XAUUSD", "price": 3608.51, "ts": now, "source": "goldapi"}

    monkeypatch.setattr(realtime_tape, "_fetch_cnbc", fake_cnbc)
    monkeypatch.setattr(realtime_tape, "_fetch_gold", fake_gold)

    stored = asyncio.run(realtime_tape.poll_once())
    assert stored == 2

    spx = live_feed.get_tick("^GSPC")
    assert spx and spx["price"] == 7318.07 and spx["source"] == "cnbc"
    gold = live_feed.get_tick("XAUUSD")
    assert gold and gold["price"] == 3608.51 and gold["source"] == "goldapi"

    info = {"symbol": "^GSPC", "asset_class": "index"}
    assert live_feed.tick_market_open(info, now) is True
    assert live_feed.is_tick_usable(spx, info, 3600, now) is True


def test_tape_status_is_secret_free_and_start_noop_in_tests():
    realtime_tape.note_interest("^GSPC", "index")
    out = realtime_tape.status()
    assert out["interests"] == 1
    assert out["sources"] == ["swissquote", "cnbc", "goldapi"]
    assert out["swiss_poll_seconds"] == 2.0
    assert out["swissquote_running"] is False
    assert out["running"] is False
    assert asyncio.run(realtime_tape.start()) is False


def test_swiss_instrument_maps_metals_and_fx_only():
    assert realtime_tape.swiss_instrument("XAUUSD") == ("XAU", "USD")
    assert realtime_tape.swiss_instrument("xau/usd", "forex") == ("XAU", "USD")
    assert realtime_tape.swiss_instrument("EURUSD=X") == ("EUR", "USD")
    assert realtime_tape.swiss_instrument("GBPJPY", "forex") == ("GBP", "JPY")
    # Non-FX asset classes and non-currency symbols are never polled.
    assert realtime_tape.swiss_instrument("BTCUSDT", "crypto") is None
    assert realtime_tape.swiss_instrument("AAPL", "stock") is None
    assert realtime_tape.swiss_instrument("EURUSD", "stock") is None
    assert realtime_tape.swiss_instrument("^GSPC", "index") is None


def test_parse_swissquote_quote_uses_premium_mid_and_ms_timestamp():
    payload = [
        {
            "ts": 1798623580956,
            "spreadProfilePrices": [
                {"spreadProfile": "prime", "bid": 3550.0, "ask": 3550.2},
                {"spreadProfile": "premium", "bid": 3550.2, "ask": 3550.8},
            ],
        },
        {
            "ts": 1798623580500,
            "spreadProfilePrices": [
                {"spreadProfile": "premium", "bid": 3550.1, "ask": 3550.3},
            ],
        },
    ]
    tick = realtime_tape.parse_swissquote_quote("XAUUSD", payload)
    assert tick["symbol"] == "XAUUSD"
    assert tick["source"] == "swissquote"
    assert tick["ts"] == 1798623580
    assert tick["price"] == pytest.approx(3550.5)
    assert tick["bid"] == 3550.2 and tick["ask"] == 3550.8
    # Malformed / empty responses are ignored instead of producing bad ticks.
    assert realtime_tape.parse_swissquote_quote("XAUUSD", {"error": "nope"}) is None
    assert realtime_tape.parse_swissquote_quote("XAUUSD", []) is None
    assert realtime_tape.parse_swissquote_quote(
        "XAUUSD", [{"ts": 1798623580956, "spreadProfilePrices": [
            {"spreadProfile": "premium", "bid": 10.0, "ask": 9.0}]}]
    ) is None


def _swiss_payload(ts_ms: int, bid: float, ask: float):
    return [{"ts": ts_ms, "spreadProfilePrices": [
        {"spreadProfile": "premium", "bid": bid, "ask": ask}]}]


def test_poll_swiss_once_stores_fx_and_metals_and_skips_others(monkeypatch):
    now_ms = int(time.time() * 1000)
    calls = []

    async def fake_fetch(symbol):
        calls.append(symbol)
        if symbol == "XAUUSD":
            return realtime_tape.parse_swissquote_quote(
                "XAUUSD", _swiss_payload(now_ms, 3550.2, 3550.8)
            )
        return realtime_tape.parse_swissquote_quote(
            symbol, _swiss_payload(now_ms, 1.0610, 1.0612)
        )

    monkeypatch.setattr(realtime_tape, "_fetch_swissquote", fake_fetch)
    realtime_tape.note_interest("XAUUSD", "forex")
    realtime_tape.note_interest("EURUSD", "forex")
    realtime_tape.note_interest("AAPL", "stock")
    realtime_tape.note_interest("BTC/USDT", "crypto")
    stored = asyncio.run(realtime_tape.poll_swiss_once())
    assert stored == 2
    assert sorted(calls) == ["EURUSD", "XAUUSD"]
    tick = live_feed.get_tick("XAUUSD")
    assert tick["source"] == "swissquote"
    assert tick["price"] == pytest.approx(3550.5)
    assert tick["ts"] == now_ms // 1000
    assert tick["bid"] == 3550.2 and tick["ask"] == 3550.8
    assert live_feed.get_tick("EURUSD")["price"] == pytest.approx(1.0611)
    status = realtime_tape.status()
    assert status["swissquote_symbols"] == 2
    assert status["swissquote_ticks"] == 2
    assert status["swissquote_polls"] == 1
    assert status["last_swissquote_ok_at"] is not None


def test_gold_api_replaces_only_stale_non_gold_tick(monkeypatch):
    now = int(time.time())
    old_ts = now - 60
    stale_td = {"symbol": "XAUUSD", "price": 3540.0, "ts": old_ts, "source": "twelvedata"}
    fresh_gold = {"symbol": "XAUUSD", "price": 3550.5, "ts": now, "source": "goldapi"}

    async def fake_fetch_gold(symbol):
        return fresh_gold

    async def no_cnbc(mapping):
        return []

    monkeypatch.setattr(realtime_tape, "_fetch_gold", fake_fetch_gold)
    monkeypatch.setattr(realtime_tape, "_fetch_cnbc", no_cnbc)
    realtime_tape.note_interest("XAUUSD", "forex")
    # A stale Twelve Data print must not block a newer gold-api tick.
    live_feed.store_tick("XAUUSD", stale_td["price"], stale_td["ts"], "twelvedata")
    assert asyncio.run(realtime_tape.poll_once()) == 1
    assert live_feed.get_tick("XAUUSD")["source"] == "goldapi"
    assert live_feed.get_tick("XAUUSD")["price"] == pytest.approx(3550.5)

    # A fresher live tick (e.g. Swissquote) is never overwritten by gold-api.
    live_feed.store_tick("XAUUSD", 3551.0, now, "swissquote")
    assert asyncio.run(realtime_tape.poll_once()) == 0
    assert live_feed.get_tick("XAUUSD")["source"] == "swissquote"
