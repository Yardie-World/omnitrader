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
    assert out["sources"] == ["cnbc", "goldapi"]
    assert out["running"] is False
    assert asyncio.run(realtime_tape.start()) is False
