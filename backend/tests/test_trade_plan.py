"""Tests for the structure-based trade plan (levels, plan, session stats)."""
import asyncio

import pytest

from app.services import trade_plan

BASE_TS = 1735689600  # 2025-01-01T00:00:00Z


def _bars(closes, step=86400):
    return [
        {"time": BASE_TS + i * step, "open": c, "high": c + 1.0, "low": c - 1.0,
         "close": c, "volume": 1000.0}
        for i, c in enumerate(closes)
    ]


def _zigzag(periods=40):
    closes = []
    for i in range(periods):
        closes.extend([95.0, 105.0])
    closes.append(100.0)
    return closes


def _info(symbol="TEST", asset_class="stock", precision=2):
    return {"symbol": symbol, "asset_class": asset_class, "precision": precision}


def test_levels_include_support_resistance_and_pivots():
    bars = _bars(_zigzag())
    levels = trade_plan.build_levels(bars, _info(), price=100.0)
    assert levels["price"] == 100.0
    assert levels["supports"], "expected at least one support below price"
    assert levels["resistances"], "expected at least one resistance above price"
    assert all(s["price"] < 100.0 for s in levels["supports"])
    assert all(r["price"] > 100.0 for r in levels["resistances"])
    assert levels["pivots"], "previous-session pivots should be computed"
    assert levels["round_numbers"], "round-number levels should be present"
    assert levels["atr"] > 0


def test_plan_long_has_stop_below_and_targets_above():
    bars = _bars([90.0 + i * 0.25 for i in range(80)])  # steady uptrend
    info = _info("AAPL", "stock")
    levels = trade_plan.build_levels(bars, info, price=bars[-1]["close"])
    plan = trade_plan.build_plan(bars, levels, info, bars[-1]["close"], 100_000.0, 1.0)
    assert plan["bias"] == "long"
    assert plan["stop"] < plan["entry"]
    assert plan["tp1"] > plan["entry"]
    assert plan["tp2"] >= plan["tp1"]
    assert plan["risk_reward"] > 0
    assert plan["risk_amount"] == pytest.approx(1000.0, rel=1e-6)  # 1% of 100k
    assert plan["position_size"] > 0
    assert plan["pip_size"] is None


def test_plan_short_has_stop_above_and_targets_below():
    bars = _bars([110.0 - i * 0.25 for i in range(80)])  # steady downtrend
    info = _info("MSFT", "stock")
    levels = trade_plan.build_levels(bars, info, price=bars[-1]["close"])
    plan = trade_plan.build_plan(bars, levels, info, bars[-1]["close"], 50_000.0, 2.0)
    assert plan["bias"] == "short"
    assert plan["stop"] > plan["entry"]
    assert plan["tp1"] < plan["entry"]
    assert plan["risk_reward"] > 0
    assert plan["risk_amount"] == pytest.approx(1000.0, rel=1e-6)  # 2% of 50k


def test_pip_size_by_instrument():
    assert trade_plan._pip_size("EURUSD", "forex") == 0.0001
    assert trade_plan._pip_size("USDJPY", "forex") == 0.01
    assert trade_plan._pip_size("XAUUSD", "forex") == 0.01
    assert trade_plan._pip_size("AAPL", "stock") is None


def test_session_stats_daily_uses_weekday_basis():
    bars = _bars([100.0 + (i % 5) for i in range(40)])
    out = trade_plan.session_stats(bars, "1d")
    assert out["basis"] == "weekday"
    assert out["buckets"]
    assert out["best"]


def test_session_stats_intraday_uses_hour_basis():
    bars = _bars([100.0 + (i % 7) for i in range(60)], step=3600)
    out = trade_plan.session_stats(bars, "1h")
    assert out["basis"] == "hour"
    assert out["buckets"]
    assert all("UTC" in label for label in out["best"])


@pytest.mark.asyncio
async def test_analyze_builds_full_payload(monkeypatch):
    from app.services import chart_data

    bars = _bars([95.0, 105.0] * 40 + [100.0])

    async def fake_ohlcv(symbol, interval="1d", limit=500):
        return {
            "symbol": symbol, "name": "Test Co", "asset_class": "stock",
            "interval": interval, "precision": 2, "source": "test", "live": True,
            "bars": bars,
            "quote": {"price": 100.0, "updated_at": 123},
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)
    payload = await trade_plan.analyze("TEST", "1d", risk_pct=1.0, account_size=25_000.0)
    assert payload["symbol"] == "TEST"
    assert payload["price"] == 100.0
    assert payload["levels"]["supports"] and payload["levels"]["resistances"]
    assert payload["plan"]["entry"] == 100.0
    assert payload["plan"]["risk_amount"] == pytest.approx(250.0, rel=1e-6)
    assert payload["sessions"]["basis"] == "weekday"


@pytest.mark.asyncio
async def test_analyze_45m_resamples_real_15m_bars(monkeypatch):
    from app.services import chart_data

    requested = []
    fifteen = [
        {"time": BASE_TS + i * 900, "open": 100.0 + i * 0.1, "high": 100.5 + i * 0.1,
         "low": 99.5 + i * 0.1, "close": 100.1 + i * 0.1, "volume": 10.0}
        for i in range(120)
    ]

    async def fake_ohlcv(symbol, interval="15m", limit=500):
        requested.append((interval, limit))
        return {
            "symbol": symbol, "name": "Test Co", "asset_class": "stock",
            "interval": interval, "precision": 2, "source": "yahoo", "live": True,
            "bars": fifteen,
            "quote": {"price": 100.1, "updated_at": 123},
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)
    payload = await trade_plan.analyze("TEST", "45m", risk_pct=1.0, account_size=25_000.0)
    assert requested and requested[0][0] == "15m"
    assert payload["interval"] == "45m"
    assert payload["action"] in ("BUY", "SELL")
    assert payload["sessions"]["basis"] == "hour"
    assert payload["plan"]["entry"] > 0


@pytest.mark.asyncio
async def test_analyze_30m_and_4h_reuse_lower_timeframes(monkeypatch):
    from app.services import chart_data

    requested = []

    async def fake_ohlcv(symbol, interval="1d", limit=500):
        requested.append((interval, limit))
        step = 900 if interval == "15m" else 3600
        bars = [
            {
                "time": BASE_TS + i * step, "open": 100.0 + (i % 5), "high": 106.0 + (i % 5),
                "low": 94.0 + (i % 5), "close": 100.5 + (i % 5), "volume": 10.0,
            }
            for i in range(160)
        ]
        return {
            "symbol": symbol, "name": "Test Co", "asset_class": "stock",
            "interval": interval, "precision": 2, "source": "alpaca", "live": True,
            "bars": bars, "quote": {"price": 100.5, "updated_at": 123},
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)

    p30 = await trade_plan.analyze("TEST", "30m", risk_pct=1.0, account_size=25_000.0)
    assert requested[-1] == ("15m", 1500)
    assert p30["interval"] == "30m" and p30["source"] == "alpaca"
    assert p30["sessions"]["basis"] == "hour" and p30["plan"]["entry"] > 0

    p4h = await trade_plan.analyze("TEST", "4h", risk_pct=1.0, account_size=25_000.0)
    assert requested[-1] == ("1h", 2000)
    assert p4h["interval"] == "4h" and p4h["plan"]["entry"] > 0


def test_resample_daily_bars_aggregates_weeks_and_months():
    bars = [
        {"time": "2025-01-06", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 10},
        {"time": "2025-01-07", "open": 101, "high": 105, "low": 100, "close": 104, "volume": 20},
        {"time": "2025-01-08", "open": 104, "high": 106, "low": 97, "close": 98, "volume": 5},
        {"time": "2025-02-03", "open": 98, "high": 110, "low": 96, "close": 109, "volume": 7},
    ]
    weekly = trade_plan._resample_daily_bars(bars, "1w")
    assert [b["time"] for b in weekly] == ["2025-01-06", "2025-02-03"]
    assert weekly[0]["open"] == 100 and weekly[0]["high"] == 106 and weekly[0]["low"] == 97
    assert weekly[0]["close"] == 98 and weekly[0]["volume"] == 35
    monthly = trade_plan._resample_daily_bars(bars, "1M")
    assert [b["time"] for b in monthly] == ["2025-01-01", "2025-02-01"]
    assert monthly[0]["high"] == 106 and monthly[0]["low"] == 97 and monthly[0]["volume"] == 35


@pytest.mark.asyncio
async def test_analyze_weekly_monthly_resample_from_daily(monkeypatch):
    from datetime import date, timedelta

    from app.services import chart_data

    requested = []
    daily = []
    start = date(2024, 1, 1)
    for i in range(420):
        d = start + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        px = 100.0 + (i % 20) * 0.5
        daily.append({
            "time": d.isoformat(), "open": px, "high": px + 1.0, "low": px - 1.0,
            "close": px + 0.25, "volume": 100.0,
        })

    async def fake_ohlcv(symbol, interval="1d", limit=500):
        requested.append((interval, limit))
        return {
            "symbol": symbol, "name": "Test Co", "asset_class": "stock",
            "interval": interval, "precision": 2, "source": "alpaca", "live": True,
            "bars": daily, "quote": {"price": 100.0, "updated_at": 123},
        }

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", fake_ohlcv)
    weekly = await trade_plan.analyze("TEST", "1w", risk_pct=1.0, account_size=25_000.0)
    assert requested[-1] == ("1d", 3000)
    assert weekly["interval"] == "1w" and weekly["plan"]["entry"] > 0
    monthly = await trade_plan.analyze("TEST", "1M", risk_pct=1.0, account_size=25_000.0)
    assert requested[-1] == ("1d", 3000)
    assert monthly["interval"] == "1M" and monthly["plan"]["entry"] > 0


@pytest.mark.asyncio
async def test_analyze_multi_votes_buy_sell_hold(monkeypatch):
    async def fake_analyze(symbol, interval, risk_pct=1.0, account_size=0.0):
        action = {"1m": "BUY", "5m": "BUY", "15m": "SELL"}[interval]
        return {
            "action": action, "price": 100.0,
            "plan": {"confidence": "high", "entry": 100.0, "stop": 99.0,
                     "tp1": 102.0, "tp2": 104.0, "risk_reward": 2.0},
        }

    monkeypatch.setattr(trade_plan, "analyze", fake_analyze)
    out = await trade_plan.analyze_multi("TEST", ("1m", "5m", "15m"))
    assert out["signal"]["action"] == "BUY"       # 2 buy vs 1 sell
    assert out["signal"]["buy"] == 2 and out["signal"]["sell"] == 1
    assert set(out["timeframes"]) == {"1m", "5m", "15m"}
    assert out["signal"]["score"] == pytest.approx(0.333, abs=1e-6)

    async def all_sell(symbol, interval, risk_pct=1.0, account_size=0.0):
        return {"action": "SELL", "price": 100.0, "plan": {"confidence": "low"}}

    monkeypatch.setattr(trade_plan, "analyze", all_sell)
    out = await trade_plan.analyze_multi("TEST", ("1h", "4h"))
    assert out["signal"]["action"] == "SELL"

    async def mixed(symbol, interval, risk_pct=1.0, account_size=0.0):
        return {"action": "BUY" if interval == "1h" else "SELL", "price": 100.0, "plan": {}}

    monkeypatch.setattr(trade_plan, "analyze", mixed)
    out = await trade_plan.analyze_multi("TEST", ("1h", "4h"))
    assert out["signal"]["action"] == "HOLD"


def test_allowed_intervals_include_45m_and_filter_unknown():
    assert "45m" in trade_plan.ALLOWED_INTERVALS
    assert "bogus" not in trade_plan.ALLOWED_INTERVALS
    clean = [iv for iv in ("1m", "45m", "bogus") if iv in trade_plan.ALLOWED_INTERVALS]
    assert clean == ["1m", "45m"]