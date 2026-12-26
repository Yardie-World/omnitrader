"""Tests for the high-conviction confluence filter and its historical hit rate."""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.services import edge_engine

START_TS = 1_700_000_000


def _trend_bars(n=700, drift=0.0008, wave=0.8, period=48, base=100.0):
    rows = []
    prev = base
    for i in range(n):
        trend = base * math.exp(drift * i)
        close = (
            trend
            + wave * math.sin(i / period)
            + 0.4 * wave * math.sin(i / (period * 2.7))
            + 0.3 * math.sin(i / 3.1)
        )
        open_ = prev
        high = max(open_, close) + 0.5
        low = min(open_, close) - 0.5
        rows.append({
            "time": START_TS + i * 3600,
            "open": round(open_, 4), "high": round(high, 4),
            "low": round(low, 4), "close": round(close, 4),
            "volume": 1000.0,
        })
        prev = close
    return rows


def test_edge_response_shape_and_honest_historical_stats():
    bars = _trend_bars()
    out = edge_engine.analyze_bars(
        "TEST", "1h", bars, horizon=5,
        meta={"asset_class": "stock", "source": "yahoo", "live": True},
    )
    assert out["symbol"] == "TEST" and out["interval"] == "1h"
    assert out["horizon_bars"] == 5
    assert out["source"] == "yahoo" and out["live"] is True
    assert out["insufficient_history"] is False
    assert out["raw"]["action"] in ("BUY", "SELL", "HOLD")
    assert 0.0 <= out["raw"]["confidence"] <= 1.0

    hc = out["high_conviction"]
    assert hc["checks"] and hc["checks_total"] == len(hc["checks"]) >= 5
    assert hc["checks_passed"] == sum(1 for c in hc["checks"] if c["passed"])
    assert hc["action"] in ("BUY", "SELL", "HOLD")
    if hc["passed"]:
        assert hc["action"] in ("BUY", "SELL")
    else:
        assert hc["action"] == "HOLD"
    keys = {c["key"] for c in hc["checks"]}
    assert {"ensemble", "confidence", "htf_4h", "htf_1d", "rsi", "adx"} <= keys

    hist = out["historical"]
    assert hist["bars_tested"] == len(bars)
    assert hist["raw"]["signals"] > 0
    assert 0.0 <= hist["raw"]["hit_rate"] <= 1.0
    assert hist["baseline_up_rate"] is not None
    assert [b["min_confidence"] for b in hist["buckets"]] == list(edge_engine.BUCKET_THRESHOLDS)
    assert hist["high_conviction"]["signals"] <= hist["raw"]["signals"]

    ind = out["indicators"]
    assert ind["rsi"] is not None and ind["adx"] is not None
    assert [h["interval"] for h in ind["higher_timeframes"]] == ["4h", "1d"]

    text = " ".join(out["notes"]) + " " + out["disclaimer"]
    assert "not a guarantee" in text.lower() or "no accuracy" in text.lower() or "not a promise" in text.lower()


def test_high_conviction_filter_fires_in_an_uptrend_with_pullbacks():
    # Ending mid-pullback keeps RSI in the continuation zone (not exhausted).
    out = edge_engine.analyze_bars(
        "TEST", "1h", _trend_bars(n=775, drift=0.0006, wave=3.0, period=28)
    )
    hc = out["high_conviction"]
    assert out["raw"]["action"] == "BUY"
    assert hc["passed"] is True
    assert hc["action"] == "BUY"
    hist = out["historical"]["high_conviction"]
    assert hist["signals"] > 0
    assert hist["hit_rate"] is not None


def test_overextended_uptrend_is_rejected_as_late():
    # Parabolic move: RSI ~100 / ADX ~100 means a Buy here is chasing.
    out = edge_engine.analyze_bars("TEST", "1h", _trend_bars(n=900, drift=0.0012, wave=0.6))
    assert out["raw"]["action"] == "BUY"
    hc = out["high_conviction"]
    assert hc["passed"] is False and hc["action"] == "HOLD"
    failed = {c["key"] for c in hc["checks"] if not c["passed"]}
    assert "rsi" in failed


def test_htf_alignment_has_no_lookahead():
    bars = _trend_bars(n=700)
    df = edge_engine._frame_from_bars(bars)
    full, _, _ = edge_engine._htf_trend(df, "4h")
    prefix, _, _ = edge_engine._htf_trend(df.iloc[:350], "4h")
    assert np.allclose(full.iloc[:350].to_numpy(), prefix.to_numpy())


def test_insufficient_history_is_reported_not_fabricated():
    out = edge_engine.analyze_bars("TEST", "1h", _trend_bars(n=20))
    assert out["insufficient_history"] is True
    assert out["raw"]["action"] == "HOLD"
    assert out["high_conviction"]["action"] == "HOLD"
    assert out["historical"] == {}


def test_unsupported_interval_raises():
    with pytest.raises(ValueError):
        edge_engine.analyze_bars("TEST", "2h", _trend_bars(n=100))
