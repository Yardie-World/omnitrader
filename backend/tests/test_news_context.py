"""Tests for news/macro/Forex Factory context and the live edge track record."""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import edge_engine, edge_tracking, news_context

START_TS = 1_700_000_000


def _bars(n=10, start=100.0, step=1.0):
    return [
        {
            "time": START_TS + i * 3600,
            "open": start + i * step, "high": start + i * step + 1,
            "low": start + i * step - 1, "close": start + i * step, "volume": 10.0,
        }
        for i in range(n)
    ]


def _trend_bars(n=775, drift=0.0006, wave=3.0, period=28, base=100.0):
    rows = []
    prev = base
    for i in range(n):
        trend = base * math.exp(drift * i)
        close = (
            trend + wave * math.sin(i / period)
            + 0.4 * wave * math.sin(i / (period * 2.7))
            + 0.3 * math.sin(i / 3.1)
        )
        rows.append({
            "time": START_TS + i * 3600,
            "open": round(prev, 4), "high": round(max(prev, close) + 0.5, 4),
            "low": round(min(prev, close) - 0.5, 4), "close": round(close, 4),
            "volume": 1000.0,
        })
        prev = close
    return rows


# --------------------------------------------------------------------------- #
# Forex Factory calendar
# --------------------------------------------------------------------------- #
def test_forex_factory_calendar_filters_currency_and_flags_high_impact(monkeypatch):
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(minutes=25)).isoformat()
    later = (now + timedelta(hours=5)).isoformat()
    raw = [
        {"title": "Core PCE", "country": "USD", "date": soon, "impact": "High", "forecast": "0.2%", "previous": "0.3%"},
        {"title": "German GDP", "country": "EUR", "date": soon, "impact": "High", "forecast": "", "previous": ""},
        {"title": "Bank Holiday", "country": "USD", "date": soon, "impact": "Holiday", "forecast": "", "previous": ""},
        {"title": "GDP", "country": "CAD", "date": later, "impact": "High", "forecast": "", "previous": ""},
    ]

    async def fake_raw():
        return raw

    monkeypatch.setattr(news_context, "_ff_raw_events", fake_raw)

    out = asyncio.run(news_context.get_forex_factory_calendar("XAUUSD", "forex"))
    assert out["available"] is True and out["source"] == "forex_factory"
    assert out["currencies"] == ["USD"]
    assert [e["title"] for e in out["events"]] == ["Core PCE"]
    assert out["high_impact_within_minutes"] is not None
    assert 0 <= out["high_impact_within_minutes"] <= 60
    assert out["risk_note"] and "Core PCE" in out["risk_note"] and "USD" in out["risk_note"]

    eur = asyncio.run(news_context.get_forex_factory_calendar("EURUSD", "forex"))
    assert eur["currencies"] == ["EUR", "USD"]
    assert {e["title"] for e in eur["events"]} == {"Core PCE", "German GDP"}


def test_forex_factory_unavailable_is_graceful(monkeypatch):
    async def no_events():
        return []

    monkeypatch.setattr(news_context, "_ff_raw_events", no_events)
    out = asyncio.run(news_context.get_forex_factory_calendar("EURUSD", "forex"))
    assert out["available"] is False and out["events"] == []
    assert out["risk_note"] is None


# --------------------------------------------------------------------------- #
# News + macro tape
# --------------------------------------------------------------------------- #
def test_news_brief_scores_relevant_headlines(monkeypatch):
    rows = [
        {"headline": "Gold rallies as dollar weakens", "source": "Wire", "datetime": 1700000000, "url": "https://example.com/1", "summary": ""},
        {"headline": "Gold slips on stronger dollar", "source": "Wire", "datetime": 1700000000, "url": "https://example.com/2", "summary": ""},
        {"headline": "Tech earnings beat expectations", "source": "Wire", "datetime": 1700000000, "url": "https://example.com/3", "summary": ""},
    ]

    async def fake_headlines(kind, category):
        return rows, "ok"

    monkeypatch.setattr(news_context, "_finnhub_headlines", fake_headlines)
    news_context.clear_cache()
    out = asyncio.run(news_context.get_news_brief("XAUUSD", "forex"))
    assert out["available"] is True and out["source"] == "finnhub"
    assert out["count"] == 2 and len(out["headlines"]) == 2  # non-gold headline filtered out
    assert out["sentiment"] in ("bullish", "bearish", "neutral")
    assert -1.0 <= out["score"] <= 1.0


def test_macro_bias_gold_and_eurusd_react_to_usd_strength():
    # EUR/USD down 1.5% = USD stronger; yields flat, VIX/S&P flat.
    changes = {"tnx": 0.0, "vix": 0.0, "spx": 0.0, "eurusd": -1.5, "oil": 0.0, "btc": 0.0}
    gold, _unused, _drivers = news_context._macro_bias_for("XAUUSD", "forex", changes)
    eur, _u2, _d2 = news_context._macro_bias_for("EURUSD", "forex", changes)
    usdjpy, _u3, _d3 = news_context._macro_bias_for("USDJPY", "forex", changes)
    assert gold < 0 and eur < 0 and usdjpy > 0


# --------------------------------------------------------------------------- #
# Edge context notes
# --------------------------------------------------------------------------- #
def test_edge_context_notes_include_calendar_and_headwinds():
    ctx = {
        "forex_factory": {"available": True, "risk_note": "High-impact USD event in 20m: Core PCE"},
        "macro": {"available": True, "score": -0.5, "stance": "bearish"},
        "news": {"available": True, "score": -0.4, "sentiment": "bearish"},
    }
    out = edge_engine.analyze_bars("TEST", "1h", _trend_bars(), context=ctx)
    assert out["context"] == ctx
    assert out["high_conviction"]["action"] == "BUY"
    text = " ".join(out["notes"])
    assert "High-impact USD event" in text
    assert "headwind" in text.lower() and "against the BUY" in text


# --------------------------------------------------------------------------- #
# Live track-record grading
# --------------------------------------------------------------------------- #
def _record(action="BUY", bar_index=0, horizon=2, price=100.0):
    return SimpleNamespace(
        horizon_bars=horizon,
        bar_time=edge_tracking._bar_dt(START_TS + bar_index * 3600),
        price=price,
        action=action,
        status="open",
        outcome_price=None,
        outcome_pct=None,
        evaluated_at=None,
        created_at=datetime.utcnow(),
    )


def test_grade_record_marks_hit_miss_and_waits_for_horizon():
    bars = _bars(10, start=100.0, step=1.0)
    index = edge_tracking._bar_index(bars)

    buy = _record("BUY", 0, 2, 100.0)
    assert edge_tracking.grade_record(buy, bars, index) is True
    assert buy.status == "hit" and buy.outcome_price == 102.0
    assert buy.outcome_pct == pytest.approx(2.0)

    sell = _record("SELL", 0, 2, 100.0)
    assert edge_tracking.grade_record(sell, bars, index) is True
    assert sell.status == "miss" and sell.outcome_pct == pytest.approx(-2.0)

    pending = _record("BUY", 9, 2, 109.0)  # horizon not elapsed yet
    assert edge_tracking.grade_record(pending, bars, index) is False
    assert pending.status == "open"


def test_bucket_hit_rate_counts_only_evaluated():
    rows = [
        SimpleNamespace(status="hit", action="BUY", outcome_pct=1.0),
        SimpleNamespace(status="miss", action="BUY", outcome_pct=-0.5),
        SimpleNamespace(status="open", action="SELL", outcome_pct=None),
        SimpleNamespace(status="void", action="SELL", outcome_pct=None),
    ]
    bucket = edge_tracking._bucket(rows)
    assert bucket["signals"] == 4 and bucket["evaluated"] == 2
    assert bucket["hits"] == 1 and bucket["misses"] == 1
    assert bucket["hit_rate"] == pytest.approx(0.5)
    assert bucket["open"] == 1 and bucket["void"] == 1
