"""Host-page feed analyzer tests (extension overlay).

The host analyzer must analyze ONLY the validated host snapshot (quote + bars)
and must never fall back to OmniTrader's own backend market data.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import chart_data, host_analyzer

ET = ZoneInfo("America/New_York")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post(
        "/api/auth/register",
        json={
            "username": "host_analyzer_tester",
            "email": "host-analyzer@example.com",
            "password": "Secret12345",
        },
    )
    resp = client.post(
        "/api/auth/login",
        json={"username": "host_analyzer_tester", "password": "Secret12345"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _bars(n: int, step: int, end_ts: int, start_price: float = 3500.0) -> list:
    """Build ascending OHLCV arrays ending on the last complete bucket before now."""
    last_bucket = (end_ts // step) * step
    start = last_bucket - (n - 1) * step
    rows = []
    price = start_price
    for i in range(n):
        o = price
        c = o + (0.25 if i % 2 == 0 else -0.1)
        h = max(o, c) + 0.5
        l = min(o, c) - 0.5
        v = 10.0 + (i % 5)
        rows.append([start + i * step, round(o, 4), round(h, 4), round(l, 4), round(c, 4), v])
        price = c
    return rows


def _snapshot(
    *,
    symbol: str = "XAUUSD",
    now: int | None = None,
    tfs: dict | None = None,
    quote: dict | None | bool = True,
    adapter: str = "tradingview",
    display_symbol: str = "OANDA:XAUUSD",
    include_tfs: bool = True,
) -> dict:
    now = int(time.time()) if now is None else int(now)
    snap = {
        "version": 1,
        "captured_at": now * 1000,
        "adapter": adapter,
        "page_host": "www.tradingview.com",
        "page_url": "https://www.tradingview.com/chart/abc123/?symbol=OANDA:XAUUSD",
        "symbol": symbol,
        "display_symbol": display_symbol,
    }
    if quote is True:
        snap["quote"] = {
            "price": 3600.0,
            "bid": 3599.5,
            "ask": 3600.5,
            "open": 3585.0,
            "high": 3605.0,
            "low": 3579.0,
            "prev_close": 3580.0,
            "volume": 1234.0,
            "ts": now - 6,
            "updated_at": now - 3,
            "via": "websocket",
            "source_text": "TradingView WebSocket",
        }
    elif isinstance(quote, dict):
        snap["quote"] = quote
    if include_tfs:
        if tfs is None:
            tfs = {
                "15m": {
                    "bars": _bars(200, 900, now - 60),
                    "via": "websocket",
                    "source_text": "TradingView WebSocket",
                    "updated_at": now - 4,
                },
                "1h": {
                    "bars": _bars(120, 3600, now - 60, 3480.0),
                    "via": "websocket",
                    "source_text": "TradingView WebSocket",
                    "updated_at": now - 4,
                },
                "4h": {
                    "bars": _bars(60, 14400, now - 60, 3400.0),
                    "via": "websocket",
                    "source_text": "TradingView WebSocket",
                    "updated_at": now - 4,
                },
                "1d": {
                    "bars": _bars(40, 86400, now - 86400, 3200.0),
                    "via": "fetch",
                    "source_text": "TradingView history fetch",
                    "updated_at": now - 300,
                },
            }
        snap["timeframes"] = tfs
    return snap


# --------------------------------------------------------------------------- #
# Validation / missing host feed
# --------------------------------------------------------------------------- #
def test_missing_host_feed_raises_clear_error():
    for payload in (
        {},
        {"snapshot": None},
        {"snapshot": "nope"},
        {"snapshot": {"symbol": "XAUUSD"}},
        {"snapshot": {"symbol": "XAUUSD", "quote": {"price": 0}}},
        {"snapshot": {"symbol": "XAUUSD", "timeframes": {"15m": {"bars": []}}}},
        {"snapshot": {"symbol": "XAUUSD", "quote": "bad", "timeframes": {}}},
    ):
        with pytest.raises(ValueError) as exc:
            host_analyzer.analyze_host_snapshot(payload)
        assert "Host feed missing" in str(exc.value)


def test_symbol_interval_horizon_validation():
    snap = _snapshot()
    with pytest.raises(ValueError, match="no symbol"):
        host_analyzer.analyze_host_snapshot({"snapshot": {**snap, "symbol": ""}})
    with pytest.raises(ValueError, match="not valid"):
        host_analyzer.analyze_host_snapshot({"snapshot": {**snap, "symbol": "bad symbol!!"}})
    with pytest.raises(ValueError, match="Unsupported interval"):
        host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "7m"})
    for bad_horizon in (0, 31, "abc", True):
        with pytest.raises(ValueError, match="horizon"):
            host_analyzer.analyze_host_snapshot({"snapshot": snap, "horizon": bad_horizon})


def test_quote_only_snapshot_returns_host_price_with_unavailable_frames():
    now = int(time.time())
    snap = _snapshot(now=now, quote=None, include_tfs=False)
    snap["quote"] = {
        "price": 3600.0,
        "bid": 3599.5,
        "ask": 3600.5,
        "prev_close": 3580.0,
        "updated_at": now - 4,
        "via": "websocket",
        "source_text": "TradingView WebSocket",
    }
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "15m"})
    assert out["feed_source"] == "host_page"
    assert out["backend_market_data_used"] is False
    live = out["live"]
    assert live["price"] == 3600.0
    assert live["bid"] == 3599.5 and live["ask"] == 3600.5
    assert live["change"] == pytest.approx(20.0)
    assert live["change_pct"] == pytest.approx(round(20.0 / 3580.0 * 100.0, 4))
    assert live["source"] == "host_page"
    assert live["host_source"] == "TradingView WebSocket"
    assert live["quote_source"] == "host_page" and live["tick_source"] == "host_page"
    assert live["backend_feed_used"] is False
    assert live["feed_origin"] == "host_chart_page"
    assert live["status"] in ("live", "recent") and live["fresh"] in (True, False)
    assert live["delayed"] is False
    assert live["price_from"] == "host_quote"
    assert out["levels"] is None and out["paper_plan"] is None
    for tf in ("15m", "1h", "4h", "1d"):
        frame = out["timeframes"][tf]
        assert frame["available"] is False
        assert frame["error"] == "not_provided_by_host"
        assert frame["source"] == "host_page"
    assert out["signal"]["action"] == "HOLD"
    assert out["signal"]["timeframes"]["total"] == 0
    assert out["host_feed"]["quote"]["present"] is True
    assert out["host_feed"]["timeframes"] == {}
    assert out["host_feed"]["adapter"] == "tradingview"
    assert out["host_feed"]["page_host"] == "www.tradingview.com"
    assert out["host_feed"]["page_url"].startswith("https://www.tradingview.com/chart/abc123/")
    assert "?" not in out["host_feed"]["page_url"]  # query strings are stripped
    assert out["context"]["news"]["available"] is False
    assert out["context"]["news"]["status"] == "host_mode"
    assert out["paper_only"] is True and out["not_investment_advice"] is True
    assert out["notes"][0].startswith("Feed source: host chart page only")
    assert any("No host chart bars were captured" in n for n in out["notes"])
    assert any("Host page price" in s for s in out["insights"])
    assert any("not used" in s for s in out["insights"])
    assert out["sources"]["backend_market_data_used"] is False


def test_quote_status_recent_stale_unknown_and_dom_unverified():
    now = int(time.time())
    base = _snapshot(now=now, quote=None, include_tfs=False)

    def run(quote):
        snap = {**base, "quote": quote}
        return host_analyzer.analyze_host_snapshot({"snapshot": snap})["live"]

    # Recent (30s old) websocket quote.
    live = run({"price": 3600.0, "updated_at": now - 30, "via": "websocket", "source_text": "TV WS"})
    assert live["status"] == "recent" and live["fresh"] is False and live["stale"] is False
    # Stale (10 min old) quote.
    live = run({"price": 3600.0, "updated_at": now - 600, "via": "websocket", "source_text": "TV WS"})
    assert live["status"] == "stale" and live["stale"] is True and live["fresh"] is False
    # Missing updated_at -> unknown / stale, never claims live.
    live = run({"price": 3600.0, "via": "websocket", "source_text": "TV WS"})
    assert live["status"] == "unknown" and live["stale"] is True and live["fresh"] is False
    assert live["tick_age_seconds"] is None
    # Future updated_at beyond skew is ignored -> unknown.
    live = run({"price": 3600.0, "updated_at": now + 600, "via": "websocket"})
    assert live["status"] == "unknown"
    # DOM quote: can never claim "live" or trusted freshness.
    live = run({"price": 3600.0, "updated_at": now - 5, "via": "dom", "source_text": "Page text"})
    assert live["unverified"] is True
    assert live["status"] == "recent" and live["fresh"] is False
    dom_out = host_analyzer.analyze_host_snapshot(
        {"snapshot": {**base, "quote": {"price": 3600.0, "updated_at": now - 5, "via": "dom", "source_text": "Page text"}}}
    )
    assert any("displayed text" in n and "freshness cannot be verified" in n for n in dom_out["notes"])
    # Bid/ask only -> mid used as price.
    live = run({"bid": 3599.0, "ask": 3601.0, "updated_at": now, "via": "websocket"})
    assert live["price"] == 3600.0 and live["price_from"] == "host_quote"
    assert live["derived_mid"] is True
    mid_out = host_analyzer.analyze_host_snapshot(
        {"snapshot": {**base, "quote": {"bid": 3599.0, "ask": 3601.0, "updated_at": now, "via": "websocket"}}}
    )
    assert any("Host page BBO" in s and "mid used as price" in s for s in mid_out["insights"])
    # Explicit price + BBO -> price is not described as a derived mid.
    live_bbo = run({"price": 3600.5, "bid": 3599.0, "ask": 3601.0, "updated_at": now, "via": "websocket"})
    assert live_bbo["price"] == 3600.5 and live_bbo["derived_mid"] is False
    bbo_out = host_analyzer.analyze_host_snapshot(
        {"snapshot": {**base, "quote": {"price": 3600.5, "bid": 3599.0, "ask": 3601.0, "updated_at": now, "via": "websocket"}}}
    )
    assert any("Host page BBO" in s and "BBO shown for reference" in s for s in bbo_out["insights"])
    # Invalid/inverted bid/ask dropped.
    live = run({"bid": 3605.0, "ask": 3599.0, "price": 3600.0, "updated_at": now, "via": "websocket"})
    assert live["bid"] is None and live["ask"] is None and live["price"] == 3600.0
    # Derived quote fields from prev_close.
    live = run({"price": 3600.0, "prev_close": 3590.0, "updated_at": now, "via": "websocket"})
    assert live["change"] == pytest.approx(10.0)
    assert live["change_pct"] == pytest.approx(round(10.0 / 3590.0 * 100.0, 4))


def test_bars_validation_errors():
    now = int(time.time())
    base = {"symbol": "XAUUSD"}

    def run(tfs):
        return host_analyzer.analyze_host_snapshot(
            {"snapshot": {**base, "timeframes": tfs, "quote": {"price": 3600.0, "updated_at": now, "via": "websocket"}}}
        )

    with pytest.raises(ValueError, match="must be an object"):
        run([])
    with pytest.raises(ValueError, match="Unsupported host timeframe"):
        run({"7m": {"bars": [[now - 60, 1, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="Duplicate host timeframe"):
        run({"15m": {"bars": []}, "15": {"bars": []}})
    with pytest.raises(ValueError, match="must be an object"):
        run({"15m": []})
    with pytest.raises(ValueError, match="must be a list"):
        run({"15m": {"bars": "nope"}})
    with pytest.raises(ValueError, match="too many bars"):
        run({"15m": {"bars": [[now - i * 60, 1, 2, 1, 1.5, 0] for i in range(2100)]}})
    with pytest.raises(ValueError, match="invalid timestamp"):
        run({"15m": {"bars": [[now + 1000, 1, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="invalid timestamp"):
        run({"15m": {"bars": [["not-a-date", 1, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="strictly increasing"):
        run({"15m": {"bars": [[now - 120, 1, 2, 1, 1.5, 0], [now - 120, 1, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="strictly increasing"):
        run({"15m": {"bars": [[now - 60, 1, 2, 1, 1.5, 0], [now - 120, 1, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="invalid OHLC"):
        run({"15m": {"bars": [[now - 60, 0, 2, 1, 1.5, 0]]}})
    with pytest.raises(ValueError, match="inconsistent"):
        run({"15m": {"bars": [[now - 60, 1.5, 1.6, 1.0, 2.0, 0]]}})
    with pytest.raises(ValueError, match="inconsistent"):
        run({"15m": {"bars": [[now - 60, 1.5, 2.0, 1.6, 1.2, 0]]}})
    with pytest.raises(ValueError, match="invalid volume"):
        run({"15m": {"bars": [[now - 60, 1, 2, 1, 1.5, -1]]}})
    with pytest.raises(ValueError, match="OHLCV row"):
        run({"15m": {"bars": [[now - 60, 1, 2]]}})
    with pytest.raises(ValueError, match="OHLCV row"):
        run({"15m": {"bars": [42]}})

    # Dict rows, empty/missing volume -> 0.0, and trimming to last MAX_BARS_PER_TF.
    bars = []
    for i in range(1500):
        bars.append({
            "time": now - 1500 * 60 + i * 60,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": "" if i == 0 else 1.0,
        })
    out = run({"15m": {"bars": bars}, "1m": {"bars": [[now - 120, 1, 2, 1, 1.5]]}})
    # 1m array of length 5 has no volume -> valid; 5m/15m... frames derived.
    tf_1m = out["host_feed"]["timeframes"].get("1m")
    assert tf_1m is not None and tf_1m["bars"] == 1
    # 1500 raw rows for 15m are trimmed to the newest 1000 rows.
    assert out["host_feed"]["timeframes"]["15m"]["bars"] == 1000
    first_kept_ts = now - 1500 * 60 + 500 * 60
    assert out["host_feed"]["timeframes"]["15m"]["first_bar_ts"] == first_kept_ts

    # Empty bars list is ignored (falls back to quote-only), not a crash.
    out2 = run({"15m": {"bars": []}})
    assert out2["host_feed"]["timeframes"] == {}
    assert out2["live"]["price"] == 3600.0


# --------------------------------------------------------------------------- #
# Host-only analysis
# --------------------------------------------------------------------------- #
def test_analyze_uses_only_host_data(monkeypatch):
    def _forbidden(*args, **kwargs):
        raise AssertionError("backend market data must not be used for host analysis")

    async def _forbidden_async(*args, **kwargs):
        raise AssertionError("backend market data must not be used for host analysis")

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", _forbidden_async)
    monkeypatch.setattr(chart_data, "get_quotes", _forbidden_async)
    monkeypatch.setattr(chart_data, "_provider_chart", _forbidden_async)
    monkeypatch.setattr(chart_data, "_call_provider", _forbidden_async)

    now = int(time.time())
    snap = _snapshot(now=now)
    out = host_analyzer.analyze_host_snapshot(
        {"snapshot": snap, "interval": "15m", "horizon": 5}
    )
    assert out["symbol"] == "XAUUSD"
    assert out["requested_symbol"] == "OANDA:XAUUSD"
    assert out["interval"] == "15m"
    assert out["feed_source"] == "host_page"
    assert out["backend_market_data_used"] is False
    assert set(out["timeframes"]) == {"15m", "1h", "4h", "1d"}
    assert out["timeframes_requested"] == ["15m", "1h", "4h", "1d"]
    for tf, frame in out["timeframes"].items():
        assert frame["available"] is True, tf
        assert frame["source"] == "host_page"
        assert frame["origin"] == "host_direct"
        assert frame["derived_from"] is None
        assert frame["live"] is True
        assert frame["delayed"] is False
        assert frame["bars"] == out["host_feed"]["timeframes"][tf]["bars"]
    assert out["timeframes"]["15m"]["bars"] == 200
    assert out["timeframes"]["1d"]["bars"] == 40
    assert out["timeframes"]["1h"]["host_source"] == "TradingView WebSocket"

    live = out["live"]
    assert live["price"] == 3600.0
    assert live["fresh"] is True and live["status"] == "live"
    assert live["source"] == "host_page"
    assert live["host_source"] == "TradingView WebSocket"
    assert live["via"] == "websocket"
    assert live["tick_age_seconds"] is not None and live["tick_age_seconds"] <= 15
    assert live["backend_feed_used"] is False

    assert out["signal"]["timeframes"]["total"] == 4
    assert out["signal"]["summary"]
    assert out["levels"] and "supports" in out["levels"] and "resistances" in out["levels"]
    assert out["paper_plan"] and out["paper_plan"]["paper_only"] is True
    assert "host chart bars" in out["paper_plan"]["basis"]
    assert out["paper_plan"]["bias"] in ("long", "short")
    assert any("Host page price" in s for s in out["insights"])
    assert any("OmniTrader's own market feed is not used" in s for s in out["insights"])
    assert not any("Independent price" in s for s in out["insights"])
    assert out["context"]["news"]["available"] is False
    assert out["context"]["macro"]["available"] is False
    assert out["context"]["forex_factory"]["available"] is False
    labels = [f["label"] for f in out["factors"]]
    assert "Multi-timeframe trend" in labels and "15m RSI" in labels
    assert out["sources"]["price"] == "host_page"
    assert out["sources"]["chart_sources"] == ["host_page"]
    assert out["sources"]["backend_market_data_used"] is False
    assert out["host_feed"]["origin"] == "host_chart_page"
    assert out["host_feed"]["backend_market_data_used"] is False
    assert out["host_feed"]["timeframes"]["15m"]["via"] == "websocket"
    assert out["host_feed"]["timeframes"]["1d"]["via"] == "fetch"
    assert out["host_feed"]["timeframes"]["1d"]["source_text"] == "TradingView history fetch"
    assert out["host_feed"]["quote"]["present"] is True
    assert out["host_feed"]["unavailable_timeframes"] == {}
    assert out["notes"][0].startswith("Feed source: host chart page only")

    # No secrets or backend-provider labels leak into the response.
    blob = json.dumps(out).lower()
    for needle in ("api_key", "apikey", "secret", "password", "bearer "):
        assert needle not in blob


def test_analyze_quote_from_bars_when_quote_missing():
    now = int(time.time())
    snap = _snapshot(now=now, quote=None)
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "15m"})
    live = out["live"]
    assert live["price_from"] == "host_bars_last_close"
    bars_15 = snap["timeframes"]["15m"]["bars"]
    assert live["price"] == pytest.approx(bars_15[-1][4], abs=1e-6)
    # Latest bar timestamp across all host timeframes is the 15m bar end.
    assert live["tick_at"] == bars_15[-1][0]
    # Freshness comes from the bars series updated_at, not from request time.
    assert live["updated_at"] == snap["timeframes"]["15m"]["updated_at"]
    assert any("No host quote was captured" in n for n in out["notes"])
    assert out["host_feed"]["quote"]["present"] is False


def test_stale_host_feed_is_labelled_stale():
    now = int(time.time())
    stale = now - 3600
    snap = _snapshot(now=now, quote={"price": 3600.0, "updated_at": stale, "via": "websocket", "source_text": "TV WS"})
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap})
    assert out["live"]["status"] == "stale"
    assert out["live"]["stale"] is True
    assert any("not updated recently" in n for n in out["notes"])
    assert out["timeframes"]["15m"]["stale"] is True


# --------------------------------------------------------------------------- #
# Derivation from finer host bars
# --------------------------------------------------------------------------- #
def test_derive_timeframes_from_finer_host_bars():
    now = int(time.time())
    bars_15 = _bars(400, 900, now - 60, 3500.0)
    snap = _snapshot(
        now=now,
        tfs={"15m": {"bars": bars_15, "via": "websocket", "source_text": "TV WS", "updated_at": now - 4}},
    )
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "15m"})
    assert out["timeframes_requested"] == ["15m", "1h", "4h", "1d"]
    assert out["timeframes"]["15m"]["origin"] == "host_direct"
    assert out["timeframes"]["15m"]["bars"] == 400
    for tf in ("1h", "4h", "1d"):
        frame = out["timeframes"][tf]
        assert frame["available"] is True, tf
        assert frame["origin"] == "host_derived"
        assert frame["derived_from"] == "15m"
        assert frame["source"] == "host_page"
        assert frame["via"] == "websocket"
        assert frame["live"] is True
        assert "Derived strictly from finer host-page 15m bars" in frame["note"]
    assert out["host_feed"]["timeframes"]["1h"]["derived_from"] == "15m"
    assert out["host_feed"]["timeframes"]["1h"]["origin"] == "host_derived"
    assert out["sources"]["derived_from"]["1h"] == "15m"
    assert out["notes"][1].startswith("Derived strictly from host bars: 1h from 15m")
    assert out["sources"]["backend_market_data_used"] is False

    # Verify 1h aggregation math against UTC-aligned buckets of the 15m bars.
    buckets: dict[int, list[float]] = {}
    for ts, o, h, l, c, v in bars_15:
        key = ts - (ts % 3600)
        if key not in buckets:
            buckets[key] = [o, h, l, c, v]
        else:
            b = buckets[key]
            b[1] = max(b[1], h)
            b[2] = min(b[2], l)
            b[3] = c
            b[4] += v
    keys = sorted(buckets)
    first = out["host_feed"]["timeframes"]["1h"]
    assert first["first_bar_ts"] == keys[0]
    assert first["last_bar_ts"] == keys[-1]
    assert first["bars"] == len(keys)
    # 15m count 400 -> 100h => 100 or 101 hourly buckets; 1d => 5 dates.
    assert 100 <= first["bars"] <= 101
    assert 4 <= out["host_feed"]["timeframes"]["1d"]["bars"] <= 6
    # Spot-gold 4h is anchored to each 18:00 ET session open, so an ~100h
    # window touching 4-5 sessions yields ~25-31 buckets (23h sessions hold 6).
    assert 25 <= out["host_feed"]["timeframes"]["4h"]["bars"] <= 34
    assert out["timeframes"]["4h"]["origin"] == "host_derived"
    assert out["timeframes"]["4h"]["derived_from"] == "15m"
    # Focus is still host 15m and levels are built from it.
    assert out["paper_plan"] is not None


def test_derivation_prefers_finest_host_source_and_session_buckets():
    now = int(time.time())
    bars_1m = _bars(300, 60, now - 60, 3500.0)
    bars_5m = _bars(100, 300, now - 60, 3500.0)
    snap = _snapshot(
        now=now,
        tfs={
            "1m": {"bars": bars_1m, "via": "websocket", "source_text": "TV WS", "updated_at": now - 2},
            "5m": {"bars": bars_5m, "via": "fetch", "source_text": "TV fetch", "updated_at": now - 60},
        },
    )
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "5m"})
    # Focus 5m is host-provided directly; 15m is derived from the finest source (1m).
    assert out["timeframes"]["5m"]["origin"] == "host_derived" or out["timeframes"]["5m"]["origin"] == "host_direct"
    assert out["timeframes"]["5m"]["origin"] == "host_direct"
    assert out["timeframes"]["15m"]["origin"] == "host_derived"
    assert out["timeframes"]["15m"]["derived_from"] == "1m"
    assert 20 <= out["host_feed"]["timeframes"]["15m"]["bars"] <= 21  # 300 1m bars -> ~5h -> 20-21 15m buckets
    assert out["host_feed"]["timeframes"]["15m"]["via"] == "websocket"


def test_unavailable_focus_timeframe_does_not_substitute_other_tf_for_levels():
    now = int(time.time())
    snap = _snapshot(
        now=now,
        tfs={"15m": {"bars": _bars(200, 900, now - 60), "via": "websocket",
                     "source_text": "TV WS", "updated_at": now - 4}},
    )
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "1m"})
    assert out["interval"] == "1m"
    assert out["timeframes_requested"][0] == "1m"
    assert out["timeframes"]["1m"]["available"] is False
    assert out["timeframes"]["1m"]["error"] == "not_provided_by_host"
    # 15m/1h/4h/1d are still analyzed (derived from 15m).
    for tf in ("15m", "1h", "4h", "1d"):
        assert out["timeframes"][tf]["available"] is True
    # However focus levels/plan are NOT silently computed from another timeframe.
    assert out["levels"] is None and out["paper_plan"] is None
    assert any("No host bars are available for the focus timeframe 1m" in s for s in out["insights"])
    assert "1m" in out["host_feed"]["unavailable_timeframes"]
    assert any("Not available from the host page: 1m" in n for n in out["notes"])


def test_spot_gold_4h_and_daily_derivation_uses_session_calendar():
    now_ts = int(time.time())
    now_et = datetime.fromtimestamp(now_ts, tz=ET)
    days_since_sun = (now_et.weekday() + 1) % 7
    sunday = (now_et - timedelta(days=days_since_sun)).date()
    open_dt = datetime(sunday.year, sunday.month, sunday.day, 18, 0, tzinfo=ET)
    if open_dt.timestamp() > now_ts - 20 * 3600:
        open_dt = open_dt - timedelta(days=7)
    open_ts = int(open_dt.timestamp())
    # 30 hourly bars starting Sunday 18:00 ET (all in the past).
    n = min(30, max(4, int((now_ts - open_ts) // 3600) - 1))
    bars_1h = []
    for i in range(n):
        ts = open_ts + i * 3600
        o = 3500.0 + i
        bars_1h.append([ts, o, o + 2.0, o - 1.0, o + 0.5, 4.0])
    snap = _snapshot(
        now=now_ts,
        tfs={"1h": {"bars": bars_1h, "via": "websocket", "source_text": "TV WS", "updated_at": now_ts - 5}},
    )
    out = host_analyzer.analyze_host_snapshot({"snapshot": snap, "interval": "1h"})
    assert "4h" in out["timeframes"]
    assert out["timeframes"]["4h"]["origin"] == "host_derived"
    assert out["timeframes"]["4h"]["derived_from"] == "1h"
    f4 = out["host_feed"]["timeframes"]["4h"]
    anchor_17 = open_ts - 3600  # tradingView 240m grid: 17:00 ET session boundary
    if n >= 4:
        assert f4["first_bar_ts"] == anchor_17  # first bar 18:00 ET -> 17:00 ET bucket
        if n > 4:
            assert (f4["last_bar_ts"] - anchor_17) % 14400 == 0
    # Derived 1d groups bars by the 18:00 ET session calendar, not UTC dates.
    assert out["timeframes"]["1d"]["origin"] == "host_derived"
    f1d = out["host_feed"]["timeframes"]["1d"]
    assert f1d["first_bar_ts"] == open_ts
    if n > 24:
        assert f1d["last_bar_ts"] == open_ts + 86400  # Monday 18:00 ET session
        assert f1d["bars"] >= 2
        assert f1d["last_bar_ts"] > open_ts


# --------------------------------------------------------------------------- #
# API endpoint
# --------------------------------------------------------------------------- #
def test_host_analyze_endpoint_requires_auth_and_validates(client, auth, monkeypatch):
    now = int(time.time())
    snap = _snapshot(now=now)

    assert client.post("/api/analyzer/host-analyze", json={"snapshot": snap}).status_code == 401

    st = client.get("/api/analyzer/status", headers=auth)
    assert st.status_code == 200
    status = st.json()
    assert status["host_endpoint"] == "/api/analyzer/host-analyze"
    assert status["host_feed_only"] is True

    def _forbidden(*args, **kwargs):
        raise AssertionError("backend market data must not be used")

    async def _forbidden_async(*args, **kwargs):
        raise AssertionError("backend market data must not be used")

    monkeypatch.setattr(chart_data, "get_chart_ohlcv", _forbidden_async)
    monkeypatch.setattr(chart_data, "get_quotes", _forbidden_async)

    r = client.post(
        "/api/analyzer/host-analyze",
        json={"snapshot": snap, "interval": "15m"},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["feed_source"] == "host_page"
    assert data["backend_market_data_used"] is False
    assert data["live"]["price"] == 3600.0
    assert data["live"]["source"] == "host_page"
    assert data["host_feed"]["adapter"] == "tradingview"
    assert data["paper_only"] is True
    assert set(data["timeframes"]) == {"15m", "1h", "4h", "1d"}

    # Missing host feed -> 422 with explicit message (never backend substitution).
    r_empty = client.post(
        "/api/analyzer/host-analyze",
        json={"snapshot": {"symbol": "XAUUSD"}},
        headers=auth,
    )
    assert r_empty.status_code == 422
    detail = r_empty.json()["detail"]
    assert "Host feed missing" in detail
    assert "OmniTrader" in detail

    r_bad = client.post(
        "/api/analyzer/host-analyze",
        json={"snapshot": snap, "interval": "7m"},
        headers=auth,
    )
    assert r_bad.status_code == 422
    assert "Unsupported interval" in r_bad.json()["detail"]

    # Malformed bars -> 422 with sanitized validation message.
    bad_snap = _snapshot(now=now, tfs={"15m": {"bars": [[now - 60, 1.5, 1.0, 2.0, 1.5, 1]]}})
    r_bars = client.post(
        "/api/analyzer/host-analyze",
        json={"snapshot": bad_snap},
        headers=auth,
    )
    assert r_bars.status_code == 422
    assert "inconsistent high/low" in r_bars.json()["detail"]

    # Missing snapshot object.
    r_none = client.post("/api/analyzer/host-analyze", json={}, headers=auth)
    assert r_none.status_code == 422
    assert "Host feed missing" in r_none.json()["detail"]

    # Malformed JSON body -> 422 from FastAPI.
    r_json = client.post(
        "/api/analyzer/host-analyze",
        content="{not-json",
        headers={**auth, "Content-Type": "application/json"},
    )
    assert r_json.status_code == 422

    # Oversized payload -> 413.
    huge = {"snapshot": {"symbol": "XAUUSD", "padding": "x" * 1_500_100}}
    r_huge = client.post("/api/analyzer/host-analyze", json=huge, headers=auth)
    assert r_huge.status_code == 413
    assert "too large" in r_huge.json()["detail"]
