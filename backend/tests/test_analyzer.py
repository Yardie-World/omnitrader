"""Tests for the Floating AI Analyzer (read-only, paper-only multi-TF read)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import ai_analyzer, chart_data, live_feed, news_context


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post(
        "/api/auth/register",
        json={"username": "analyzer_tester", "email": "analyzer@example.com", "password": "Secret12345"},
    )
    resp = client.post(
        "/api/auth/login", json={"username": "analyzer_tester", "password": "Secret12345"}
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(autouse=True)
def _clean_state():
    chart_data.clear_cache()
    live_feed.clear_ticks()
    yield
    chart_data.clear_cache()
    live_feed.clear_ticks()


def test_normalize_symbol_handles_aliases_and_broker_spellings():
    norm = ai_analyzer.normalize_symbol
    assert norm("GOLD") == "XAUUSD"
    assert norm("xau/usd") == "XAUUSD"
    assert norm("FX:XAUUSD") == "XAUUSD"
    assert norm("OANDA:XAU/USD") == "XAUUSD"
    assert norm("XAUUSDm") == "XAUUSD"
    assert norm("XAUUSD.cash") == "XAUUSD"
    assert norm("EURUSD") == "EURUSD"
    assert norm("EUR/USD") == "EURUSD"
    assert norm("EURUSD.pro") == "EURUSD"
    assert norm("GBPJPY") == "GBPJPY"
    assert norm("SILVER") == "XAGUSD"
    assert norm("US30") == "^DJI"
    assert norm("NASDAQ:AAPL") == "AAPL"
    assert norm("BTCUSDT") == "BTC/USDT"
    assert norm("BTC/USDT") == "BTC/USDT"
    assert norm("ETHUSD") == "ETH/USDT"
    assert norm("^GSPC") == "^GSPC"
    for bad in ("", "   ", "bad symbol!!", "X" * 40):
        with pytest.raises(ValueError):
            norm(bad)


def test_clean_timeframes_defaults_caps_and_keeps_focus():
    clean = ai_analyzer._clean_timeframes
    assert clean(None, "15m") == ["15m", "1h", "4h", "1d"]
    assert clean("", "5m") == ["5m", "15m", "1h", "4h", "1d"]
    assert clean("1h,bogus,1d", "15m") == ["15m", "1h", "1d"]
    assert clean("90m,1h", "4h") == ["1h", "4h"]
    # Over the cap: five kept, focus guaranteed included.
    capped = clean("1m,5m,15m,30m,1h,4h", "1d")
    assert len(capped) == ai_analyzer.MAX_TIMEFRAMES
    assert "1d" in capped
    assert capped == sorted(capped, key=ai_analyzer.ALLOWED_TIMEFRAMES.index)


def _frame(action: str, score: float, confidence: float, hc_passed: bool = False) -> dict:
    return {
        "interval": "x",
        "available": True,
        "action": action,
        "score": score,
        "confidence": confidence,
        "high_conviction": {
            "action": action if hc_passed else "HOLD",
            "passed": hc_passed,
        },
    }


def test_consensus_bullish_bearish_and_neutral_votes():
    bullish = ai_analyzer._consensus({
        "15m": _frame("BUY", 0.4, 0.5),
        "1h": _frame("BUY", 0.3, 0.5, hc_passed=True),
        "4h": _frame("BUY", 0.5, 0.6),
        "1d": _frame("HOLD", 0.05, 0.1),
    })
    assert bullish["action"] == "BUY" and bullish["direction"] == "bullish"
    assert bullish["bias"] == "long"
    assert bullish["timeframes"] == {"buy": 3, "sell": 0, "hold": 1, "total": 4}
    assert bullish["high_conviction"]["passed"] == 1
    assert 0.5 < bullish["agreement"] <= 1.0
    assert 0.0 < bullish["confidence"] <= 0.95
    assert "3 buy" in bullish["summary"] and "1 hold" in bullish["summary"]

    bearish = ai_analyzer._consensus({
        "15m": _frame("SELL", -0.4, 0.5),
        "1h": _frame("SELL", -0.3, 0.5),
        "4h": _frame("SELL", -0.5, 0.6),
        "1d": _frame("SELL", -0.2, 0.4),
    })
    assert bearish["action"] == "SELL" and bearish["direction"] == "bearish"
    assert bearish["bias"] == "short"

    # Split vote nets out to HOLD with a neutral direction.
    mixed = ai_analyzer._consensus({
        "15m": _frame("BUY", 0.4, 0.5),
        "1h": _frame("BUY", 0.3, 0.5),
        "4h": _frame("SELL", -0.35, 0.5),
        "1d": _frame("SELL", -0.4, 0.5),
    })
    assert mixed["action"] == "HOLD" and mixed["direction"] == "neutral"
    assert mixed["bias"] == "neutral"
    assert mixed["confidence"] <= 0.5

    empty = ai_analyzer._consensus({})
    assert empty["action"] == "HOLD" and empty["direction"] == "neutral"
    assert empty["timeframes"]["total"] == 0

    # Frames with no data never vote.
    no_data = ai_analyzer._consensus({
        "15m": {"available": False, "action": "HOLD", "score": 0.0, "confidence": 0.0},
        "1h": _frame("BUY", 0.5, 0.6),
    })
    assert no_data["action"] == "BUY"


def test_live_block_prefers_fresher_tick_store_tick():
    now = int(time.time())
    quote = {
        "price": 3540.0, "updated_at": now - 12, "tick_source": "swissquote",
        "tick_at": now - 12, "source": "swissquote", "live": True,
        "delayed": False, "stale": False, "market_closed": False, "precision": 2,
    }
    # An older tick-store print never overrides the newer quote tick.
    older = {"symbol": "XAUUSD", "price": 3541.0, "ts": now - 13, "source": "swissquote"}
    out = ai_analyzer._live_block("XAUUSD", "auto", quote, older, None)
    assert out["price"] == 3540.0 and out["tick_at"] == now - 12
    # A fresher tick-store print (e.g. arrived while frames were loading) wins.
    fresh = {
        "symbol": "XAUUSD", "price": 3549.5, "ts": now, "source": "swissquote",
        "bid": 3549.2, "ask": 3549.8,
    }
    out2 = ai_analyzer._live_block("XAUUSD", "auto", quote, fresh, None)
    assert out2["price"] == 3549.5 and out2["tick_at"] == now
    # The function reads the clock independently; allow a second boundary.
    assert 0 <= out2["tick_age_seconds"] <= 1 and out2["status"] == "live"
    assert out2["bid"] == 3549.2 and out2["ask"] == 3549.8
    assert out2["source"] == "swissquote"


def _fake_ohlcv(symbol, interval, limit=500, source="auto"):
    bars = chart_data.synthetic_chart_bars("XAUUSD", interval, 300, base_price=3500.0)
    now = int(time.time())
    return {
        "symbol": symbol,
        "interval": interval,
        "asset_class": "forex",
        "precision": 2,
        "currency": "USD",
        "exchange": "FX",
        "source": "twelvedata",
        "live": True,
        "delayed": False,
        "stale": False,
        "bars": bars[-limit:],
        "quote": {
            "price": float(bars[-1]["close"]),
            "prev_close": float(bars[-2]["close"]),
            "updated_at": now,
        },
        "market_closed": False,
    }


def _patch_feeds(monkeypatch):
    now = int(time.time())
    live_feed.store_tick("XAUUSD", 3550.5, now - 1, "swissquote", bid=3550.2, ask=3550.8)

    async def fake_ohlcv(symbol, interval, limit=500, source="auto"):
        return _fake_ohlcv(symbol, interval, limit, source)

    async def fake_quotes(symbols, source="auto"):
        return [{
            "symbol": "XAUUSD",
            "name": "Gold Spot / U.S. Dollar",
            "price": 3550.5,
            "change": 10.5,
            "change_pct": 0.3,
            "prev_close": 3540.0,
            "source": "swissquote",
            "tick_source": "swissquote",
            "live": True,
            "delayed": False,
            "stale": False,
            "market_closed": False,
            "updated_at": now - 1,
            "tick_at": now - 1,
            "tick_age_seconds": 1,
            "precision": 2,
            "currency": "USD",
        }]

    async def fake_news(symbol, asset_class, **kwargs):
        return {
            "available": True,
            "status": "ok",
            "sentiment": "bullish",
            "score": 0.42,
            "count": 8,
            "headlines": [
                {"headline": f"Headline {i}", "source": "wire", "url": f"https://example.com/{i}",
                 "datetime": "2026-12-30T10:00:00+00:00", "label": "positive", "compound": 0.4}
                for i in range(8)
            ],
            "as_of": "2026-12-30T10:00:00+00:00",
            "note": "context",
        }

    async def fake_macro(symbol, asset_class):
        return {
            "available": True, "status": "ok", "score": 0.25, "stance": "bullish",
            "drivers": ["DXY down"], "as_of": "2026-12-30T10:00:00+00:00", "note": "context",
        }

    async def fake_cal(symbol, asset_class, **kwargs):
        return {
            "available": True, "status": "ok", "currencies": ["USD"],
            "events": [{"title": "NFP", "currency": "USD", "date": "2026-12-30T12:30:00+00:00",
                        "impact": "high", "minutes_until": 45}],
            "risk_note": "High-impact USD event in 45m: NFP.",
            "as_of": "2026-12-30T10:00:00+00:00", "note": "context",
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)
    monkeypatch.setattr(chart_data, "get_quotes", fake_quotes)
    monkeypatch.setattr(news_context, "get_news_brief", fake_news)
    monkeypatch.setattr(news_context, "get_macro_tape", fake_macro)
    monkeypatch.setattr(news_context, "get_forex_factory_calendar", fake_cal)


def test_analyze_builds_full_multitimeframe_read(monkeypatch):
    _patch_feeds(monkeypatch)
    out = asyncio.run(ai_analyzer.analyze("OANDA:XAUUSD", "15m"))
    assert out["symbol"] == "XAUUSD"
    assert out["requested_symbol"] == "OANDA:XAUUSD"
    assert out["asset_class"] == "forex" and out["precision"] == 2
    assert out["interval"] == "15m"
    assert set(out["timeframes"]) == {"15m", "1h", "4h", "1d"}
    assert all(f["available"] and f["bars"] == 300 for f in out["timeframes"].values())
    assert out["timeframes_requested"] == ["15m", "1h", "4h", "1d"]

    live = out["live"]
    assert live["price"] == 3550.5
    assert live["source"] == "swissquote"
    assert live["status"] == "live" and live["fresh"] is True
    assert live["bid"] == 3550.2 and live["ask"] == 3550.8
    assert live["tick_age_seconds"] is not None and live["tick_age_seconds"] <= 15

    sig = out["signal"]
    assert sig["action"] in ("BUY", "SELL", "HOLD")
    assert sig["timeframes"]["total"] == 4
    assert sig["summary"]
    assert out["paper_only"] is True and out["not_investment_advice"] is True
    assert "not investment advice" in out["disclaimer"].lower()

    assert out["levels"] and "supports" in out["levels"] and "resistances" in out["levels"]
    assert out["paper_plan"]["paper_only"] is True
    assert out["paper_plan"]["bias"] in ("long", "short")
    assert "entry" in out["paper_plan"] and "stop" in out["paper_plan"]

    # Context is trimmed for the overlay payload.
    assert len(out["context"]["news"]["headlines"]) == 5
    assert out["context"]["macro"]["stance"] == "bullish"
    assert out["context"]["forex_factory"]["risk_note"].startswith("High-impact")
    assert out["sources"]["price"] == "swissquote"
    assert out["sources"]["chart_sources"] == ["twelvedata"]
    assert out["insights"] and any("Independent price" in s for s in out["insights"])
    assert any("NFP" in s for s in out["insights"])

    blob = json.dumps(out).lower()
    for needle in ("api_key", "apikey", "secret", "password", "bearer "):
        assert needle not in blob


def test_analyze_45m_focus_uses_resampled_timeframe(monkeypatch):
    _patch_feeds(monkeypatch)
    out = asyncio.run(
        ai_analyzer.analyze("XAUUSD", "45m", timeframes="45m,1h", include_news=False)
    )
    assert out["interval"] == "45m"
    assert set(out["timeframes"]) == {"45m", "1h"}
    frame = out["timeframes"]["45m"]
    assert frame["available"] is True and frame["insufficient_history"] is False
    assert out["signal"]["summary"]


def test_analyze_respects_news_flag_and_missing_data(monkeypatch):
    _patch_feeds(monkeypatch)

    async def failing_ohlcv(symbol, interval, limit=500, source="auto"):
        raise RuntimeError("provider down")

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", failing_ohlcv)
    out = asyncio.run(ai_analyzer.analyze("XAUUSD", "15m", timeframes="15m,1h", include_news=False))
    assert set(out["timeframes"]) == {"15m", "1h"}
    assert all(f["available"] is False and f["action"] == "HOLD" for f in out["timeframes"].values())
    assert out["signal"]["action"] == "HOLD"
    assert out["context"]["news"]["available"] is False
    assert out["levels"] is None and out["paper_plan"] is None
    assert any("No timeframe data" in n for n in out["notes"])


def test_analyzer_endpoints_require_auth_and_validate(monkeypatch, client, auth):
    assert client.get("/api/analyzer/status").status_code == 401
    assert client.get("/api/analyzer/analyze", params={"symbol": "XAUUSD"}).status_code == 401

    st = client.get("/api/analyzer/status", headers=auth)
    assert st.status_code == 200
    body = st.json()
    assert body["ready"] is True and body["paper_only"] is True
    assert body["endpoint"] == "/api/analyzer/analyze"
    assert "15m" in body["timeframes"]

    _patch_feeds(monkeypatch)
    r = client.get(
        "/api/analyzer/analyze",
        params={"symbol": "XAU/USD", "interval": "15m", "news": "false"},
        headers=auth,
    )
    assert r.status_code == 200
    data = r.json()
    assert data["symbol"] == "XAUUSD"
    assert data["live"]["price"] == 3550.5
    assert data["paper_only"] is True
    assert set(data["timeframes"]) == {"15m", "1h", "4h", "1d"}

    bad_symbol = client.get("/api/analyzer/analyze", params={"symbol": "bad symbol!!"}, headers=auth)
    assert bad_symbol.status_code == 400
    bad_interval = client.get(
        "/api/analyzer/analyze", params={"symbol": "XAUUSD", "interval": "7m"}, headers=auth
    )
    assert bad_interval.status_code == 400
    bad_source = client.get(
        "/api/analyzer/analyze", params={"symbol": "XAUUSD", "source": "bogus"}, headers=auth
    )
    assert bad_source.status_code == 400
