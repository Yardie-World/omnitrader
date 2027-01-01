"""Spot-gold (XAUUSD) session-aware chart pipeline tests.

All timestamps are synthetic and deterministic. Nothing here touches the
network: Twelve Data is replaced by fixture rows shaped like its real API.
"""

from __future__ import annotations

import asyncio
import copy
import math
import time as time_mod
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.services import chart_data, live_feed, providers

ET = ZoneInfo("America/New_York")


def et(y: int, m: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> datetime:
    return datetime(y, m, d, h, mi, s, tzinfo=ET)


def ts(y: int, m: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> int:
    return int(et(y, m, d, h, mi, s).timestamp())


@pytest.fixture(autouse=True)
def _clean_cache():
    chart_data.clear_cache()
    yield
    chart_data.clear_cache()


def _info_xau() -> dict:
    return chart_data.describe("XAUUSD")


def _inject_tick(
    symbol: str,
    price: float,
    stamp: int,
    source: str = "swissquote",
    **extra,
) -> dict:
    tick = {
        "symbol": symbol,
        "price": float(price),
        "ts": int(stamp),
        "source": source,
        "received_at": time_mod.time(),
    }
    tick.update(extra)
    live_feed._ticks[symbol] = tick
    live_feed._SOURCE_TICKS[f"{source}|{symbol}"] = dict(tick)
    return tick


# --------------------------------------------------------------------------- #
# Session calendar helpers
# --------------------------------------------------------------------------- #
def test_spot_gold_session_key_open_schedule():
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 6, 18, 0)) == "2027-01-06"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 7, 2, 0)) == "2027-01-06"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 7, 16, 59, 59)) == "2027-01-06"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 7, 17, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 7, 17, 59, 59)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 7, 18, 0)) == "2027-01-07"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 8, 16, 59, 59)) == "2027-01-07"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 8, 17, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 9, 12, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 10, 17, 59, 59)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 10, 18, 0)) == "2027-01-10"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 11, 2, 0)) == "2027-01-10"
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 11, 17, 30)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 11, 18, 0)) == "2027-01-11"


def test_spot_gold_session_key_closed_on_fx_holidays():
    # New Year's Day 2027 (Friday): market closes Thu Dec 31 17:00 ET and
    # stays closed through Friday; no Thu 18:00 session opens for Friday.
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 31, 16, 59, 59)) == "2026-12-30"
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 31, 17, 30)) is None
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 31, 18, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 1, 0, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 1, 10, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 1, 16, 59, 59)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 1, 17, 30)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 1, 18, 0)) is None  # Saturday
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 3, 17, 59, 59)) is None
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 3, 18, 0)) == "2027-01-03"

    # Christmas Day 2026 (Friday) and Good Friday 2026 (Apr 3).
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 24, 16, 59, 59)) == "2026-12-23"
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 24, 18, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 25, 10, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2026, 12, 27, 18, 0)) == "2026-12-27"
    assert chart_data._spot_gold_session_key_open(ts(2026, 4, 2, 16, 59, 59)) == "2026-04-01"
    assert chart_data._spot_gold_session_key_open(ts(2026, 4, 2, 18, 0)) is None
    assert chart_data._spot_gold_session_key_open(ts(2026, 4, 3, 10, 0)) is None
    # US-only holidays do not close spot gold (Thanksgiving 2026-11-26 Thu).
    assert chart_data._spot_gold_session_key_open(ts(2026, 11, 26, 10, 0)) == "2026-11-25"
    assert chart_data._spot_gold_session_key_open(ts(2026, 11, 26, 18, 0)) == "2026-11-26"


def test_spot_gold_session_open_ts_dst_aware():
    winter = chart_data._spot_gold_session_open_ts("2027-01-05")
    assert winter == int(datetime(2027, 1, 5, 23, 0, tzinfo=timezone.utc).timestamp())
    assert datetime.fromtimestamp(winter, tz=ET).utcoffset() == timedelta(hours=-5)

    summer = chart_data._spot_gold_session_open_ts("2027-03-14")
    assert summer == int(datetime(2027, 3, 14, 22, 0, tzinfo=timezone.utc).timestamp())
    assert datetime.fromtimestamp(summer, tz=ET).utcoffset() == timedelta(hours=-4)

    assert chart_data._spot_gold_session_open_ts("not-a-date") is None
    assert chart_data._spot_gold_session_open_ts(None) is None


def test_is_spot_gold_only_forex_xauusd():
    assert chart_data._is_spot_gold(_info_xau()) is True
    assert chart_data._is_spot_gold({"symbol": "XAU/USD", "asset_class": "forex"}) is True
    assert chart_data._is_spot_gold({"symbol": "XAU-USD", "asset_class": "forex"}) is True
    assert chart_data._is_spot_gold({"symbol": "GC=F", "asset_class": "commodity"}) is False
    assert chart_data._is_spot_gold({"symbol": "XAUUSD", "asset_class": "commodity"}) is False
    assert chart_data._is_spot_gold({"symbol": "XAUUSD=X", "asset_class": "forex"}) is False
    assert chart_data._is_spot_gold(None) is False
    assert chart_data._is_spot_gold({}) is False


def test_live_feed_fx_break_and_freshness_reference():
    for weekday in (4, 5, 6, 7):  # Mon-Thu Jan 4-7 2027
        assert live_feed.fx_market_open(ts(2027, 1, weekday, 17, 0)) is False
        assert live_feed.fx_market_open(ts(2027, 1, weekday, 17, 59, 59)) is False
        assert live_feed.fx_market_open(ts(2027, 1, weekday, 18, 0)) is True
    assert live_feed.fx_market_open(ts(2027, 1, 10, 17, 30)) is True
    assert chart_data._spot_gold_session_key_open(ts(2027, 1, 10, 17, 30)) is None

    xau = _info_xau()
    eur = chart_data.describe("EURUSD")
    in_break = ts(2027, 1, 7, 17, 30)
    expected_ref = ts(2027, 1, 7, 17, 0)
    assert live_feed.freshness_reference(xau, in_break) == expected_ref
    assert live_feed.freshness_reference(eur, in_break) == expected_ref
    open_ts = ts(2027, 1, 7, 18, 30)
    assert live_feed.freshness_reference(xau, open_ts) == open_ts
    assert live_feed.freshness_reference(eur, open_ts) == open_ts

    # New Year's Day 2027 (Friday): FX/spot gold closed all day; the freshness
    # reference rolls back to Thursday Dec 31 17:00 ET close.
    holiday_ts = ts(2027, 1, 1, 5, 50)
    assert live_feed.fx_market_open(holiday_ts) is False
    assert live_feed.market_is_closed(xau, holiday_ts) is True
    assert live_feed.market_is_closed(eur, holiday_ts) is True
    last_close = ts(2026, 12, 31, 17, 0)
    assert live_feed.freshness_reference(xau, holiday_ts) == last_close
    assert live_feed.freshness_reference(eur, holiday_ts) == last_close
    # Thursday evening session for the Friday holiday never opens.
    assert live_feed.fx_market_open(ts(2026, 12, 31, 18, 30)) is False
    assert live_feed.freshness_reference(xau, ts(2026, 12, 31, 18, 30)) == last_close
    # Christmas Day 2026 (Friday) and Good Friday 2026 (Apr 3).
    xmas = ts(2026, 12, 25, 12, 0)
    assert live_feed.fx_market_open(xmas) is False
    assert live_feed.freshness_reference(xau, xmas) == ts(2026, 12, 24, 17, 0)
    good_friday = ts(2026, 4, 3, 12, 0)
    assert live_feed.fx_market_open(good_friday) is False
    assert live_feed.freshness_reference(xau, good_friday) == ts(2026, 4, 2, 17, 0)
    # Reopens normally for the next trading day.
    assert live_feed.fx_market_open(ts(2027, 1, 3, 18, 30)) is True
    assert live_feed.fx_market_open(ts(2026, 12, 27, 18, 30)) is True


# --------------------------------------------------------------------------- #
# Raw row validation + cache
# --------------------------------------------------------------------------- #
def _row(rts: int, o=100.0, h=101.0, l=99.0, c=100.5, v=1.0) -> dict:
    return {"ts": rts, "open": o, "high": h, "low": l, "close": c, "volume": v}


def test_canonical_td_raw_rows_parsing_and_clamping():
    rows = [
        {"ts": "1700000060", "open": "100", "high": "99", "low": "101", "close": "100.5", "volume": "2.5"},
        {"ts": 1700000000, "open": "100", "high": "101", "low": "99", "close": "100.5", "volume": ""},
        _row(1700000120, c=101.0),
        _row(1700000000, c=102.0),  # duplicate ts, later wins
        {"ts": 1700000180, "open": 0, "high": 1, "low": 1, "close": 1, "volume": 1},
        {"ts": 1700000240, "open": 1, "high": float("nan"), "low": 1, "close": 1, "volume": 1},
        {"ts": 1700000300, "open": 1, "high": 1, "low": 1, "close": 1, "volume": -1},
        {"bad": "row"},
        "not-a-dict",
    ]
    out = chart_data._canonical_td_raw_rows(rows, "1m")
    assert out is not None
    assert [b["ts"] for b in out] == [1700000000, 1700000060, 1700000120]
    first = out[0]
    assert first == {
        "ts": 1700000000,
        "open": 100.0,
        "high": 102.0,  # clamped to the later duplicate's close
        "low": 99.0,
        "close": 102.0,  # later duplicate wins
        "volume": 1.0,
    }
    clamped = out[1]
    assert clamped["high"] == 101.0
    assert clamped["low"] == 99.0
    assert clamped["close"] == 100.5
    assert clamped["volume"] == 2.5


def test_canonical_td_raw_rows_rejects_invalid_and_sparse():
    assert chart_data._canonical_td_raw_rows(None, "1m") is None
    assert chart_data._canonical_td_raw_rows("nope", "1m") is None
    assert chart_data._canonical_td_raw_rows([], "1m") is None
    assert chart_data._canonical_td_raw_rows([_row(1700000000)], "1m") is None
    assert chart_data._canonical_td_raw_rows(
        [_row(1700000000), _row(1700001800)], "1m"
    ) is None
    # Daily: ts-order dates must be strictly increasing.
    daily_bad = [
        {"ts": 1700000000, "date": "2027-01-02", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1},
        {"ts": 1700086400, "date": "2027-01-01", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1},
    ]
    assert chart_data._canonical_td_raw_rows(daily_bad, "1d") is None
    # Daily: median gap > 7 days is rejected.
    daily_gappy = [
        {"ts": 1700000000 + i * 86400 * 10, "date": f"2027-01-{i * 10 + 1:02d}", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1}
        for i in range(2)
    ]
    assert chart_data._canonical_td_raw_rows(daily_gappy, "1d") is None
    # Daily missing date falls back to UTC calendar date of ts.
    fallback = [
        _row(int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())),
        _row(int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())),
    ]
    out = chart_data._canonical_td_raw_rows(fallback, "1d")
    assert out is not None
    assert [b["date"] for b in out] == ["2027-01-01", "2027-01-02"]


def test_fetch_raw_td_spot_gold_caches_canonical_rows(monkeypatch):
    calls = []

    async def fake_td(symbol, interval, **kwargs):
        calls.append((symbol, interval, kwargs))
        return [_row(1700000000), _row(1700000060, c=100.75)]

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)

    first = asyncio.run(chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m"))
    assert first is not None and len(first) == 2
    assert len(calls) == 1
    assert calls[0] == ("XAUUSD", "1m", {"asset_class": "forex"})

    second = asyncio.run(chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m"))
    assert second == first
    assert len(calls) == 1

    key = "raw:td:xau:XAUUSD:1m"
    assert key in chart_data._CACHE
    expires, cached = chart_data._CACHE[key]
    assert cached == first
    remaining = expires - time_mod.time()
    assert 15.0 < remaining <= 20.1

    assert asyncio.run(
        chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m", allow_fetch=False)
    ) == first


def test_fetch_raw_td_spot_gold_missing_cache_no_fetch_and_no_cache_on_failure(monkeypatch):
    calls = []

    async def fake_td(symbol, interval, **kwargs):
        calls.append(interval)
        return [_row(1700000000), _row(1700000060)]

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    assert asyncio.run(
        chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m", allow_fetch=False)
    ) is None
    assert calls == []

    # Invalid rows are not cached.
    async def invalid(symbol, interval, **kwargs):
        calls.append(interval)
        return [_row(1700000000), _row(1700001800)]

    monkeypatch.setattr(providers, "twelvedata_ohlcv", invalid)
    assert asyncio.run(chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m")) is None
    assert "raw:td:xau:XAUUSD:1m" not in chart_data._CACHE

    # Provider exception is swallowed and not cached.
    async def boom(symbol, interval, **kwargs):
        calls.append(interval)
        raise RuntimeError("vendor down")

    monkeypatch.setattr(providers, "twelvedata_ohlcv", boom)
    assert asyncio.run(chart_data._fetch_raw_td_spot_gold("XAUUSD", "1m")) is None
    assert "raw:td:xau:XAUUSD:1m" not in chart_data._CACHE


# --------------------------------------------------------------------------- #
# Session filtering / aggregation helpers
# --------------------------------------------------------------------------- #
def test_spot_gold_aligned_1m_drops_break_and_closed_bars():
    specs = [
        ("wed", ts(2027, 1, 6, 16, 59)),
        ("wed", ts(2027, 1, 6, 17, 0)),
        ("wed", ts(2027, 1, 6, 17, 1)),
        ("wed", ts(2027, 1, 6, 17, 59)),
        ("wed", ts(2027, 1, 6, 18, 0)),
        ("wed", ts(2027, 1, 6, 18, 1)),
        ("wed", ts(2027, 1, 6, 18, 2)),
        ("fri", ts(2027, 1, 8, 16, 59)),
        ("fri", ts(2027, 1, 8, 17, 0)),
        ("fri", ts(2027, 1, 8, 17, 1)),
        ("fri", ts(2027, 1, 8, 18, 1)),
        ("sat", ts(2027, 1, 9, 12, 0)),
        ("sun", ts(2027, 1, 10, 17, 59)),
        ("sun", ts(2027, 1, 10, 18, 0)),
        ("sun", ts(2027, 1, 10, 18, 1)),
        ("sun", ts(2027, 1, 10, 18, 2)),
    ]
    rows = [_row(raw_ts) for _, raw_ts in specs]
    # Scramble input to verify sorting.
    rows = rows[::-1]
    out = chart_data._spot_gold_aligned_1m(rows)
    got = [b["time"] for b in out]
    assert got == sorted(got)
    assert got == [
        ts(2027, 1, 6, 16, 58),  # raw 16:59
        ts(2027, 1, 6, 16, 59),  # raw 17:00 -> aligned 16:59 kept
        ts(2027, 1, 6, 18, 1),   # raw 18:02 (raw 18:01 -> aligned 18:00 dropped)
        ts(2027, 1, 8, 16, 58),  # raw Fri 16:59
        ts(2027, 1, 8, 16, 59),  # raw Fri 17:00 (aligned Fri 16:59 kept)
        ts(2027, 1, 10, 18, 1),  # Sunday raw 18:02
    ]
    assert all(b["open"] == 100.0 and b["volume"] == 1.0 for b in out)


def test_spot_gold_native_intraday_keeps_reopen_bars():
    rows = [
        _row(ts(2027, 1, 6, 16, 0), v=1.0),
        _row(ts(2027, 1, 6, 17, 0), v=1.0),
        _row(ts(2027, 1, 6, 17, 59), v=1.0),
        _row(ts(2027, 1, 6, 18, 0), v=2.0),
        _row(ts(2027, 1, 8, 17, 0), v=1.0),
        _row(ts(2027, 1, 9, 12, 0), v=1.0),
        _row(ts(2027, 1, 10, 17, 30), v=1.0),
        _row(ts(2027, 1, 10, 18, 0), v=1.0),
    ]
    out = chart_data._spot_gold_native_intraday(rows, 3600)
    assert [b["time"] for b in out] == [
        ts(2027, 1, 6, 16, 0),
        ts(2027, 1, 6, 18, 0),
        ts(2027, 1, 10, 18, 0),
    ]
    assert [b["volume"] for b in out] == [1.0, 2.0, 1.0]
    assert all(isinstance(b["time"], int) for b in out)

    # Missing / empty volume becomes 0.0
    no_vol = [
        {"ts": ts(2027, 1, 6, 18, 0), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": ""},
        {"ts": ts(2027, 1, 6, 19, 0), "open": 101, "high": 102, "low": 100, "close": 101.5},
    ]
    out2 = chart_data._spot_gold_native_intraday(no_vol, 3600)
    assert [b["volume"] for b in out2] == [0.0, 0.0]


def test_spot_gold_merge_intraday_keeps_older_native_and_replaces_tail():
    base = 1_800_000_000  # divisible by 300
    aligned = [
        {"time": base, "open": 10.0, "high": 12.0, "low": 9.0, "close": 11.0, "volume": 1.0},
        {"time": base + 60, "open": 11.0, "high": 13.0, "low": 10.0, "close": 12.0, "volume": 2.0},
        {"time": base + 300, "open": 12.0, "high": 14.0, "low": 11.0, "close": 13.0, "volume": 3.0},
    ]
    native = [
        {"time": base - 600, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0},
        {"time": base - 300, "open": 2.0, "high": 3.0, "low": 1.5, "close": 2.5, "volume": 20.0},
        {"time": base, "open": 99.0, "high": 100.0, "low": 98.0, "close": 99.5, "volume": 30.0},
        {"time": base + 300, "open": 88.0, "high": 89.0, "low": 87.0, "close": 88.5, "volume": 40.0},
    ]
    merged = chart_data._spot_gold_merge_intraday(native, aligned, 300)
    assert [b["time"] for b in merged] == [base - 600, base - 300, base, base + 300]
    assert merged[0]["open"] == 1.0
    assert merged[1]["close"] == 2.5
    assert merged[2] == {
        "time": base,
        "open": 10.0,
        "high": 13.0,
        "low": 9.0,
        "close": 12.0,
        "volume": 3.0,
    }
    assert merged[3] == {
        "time": base + 300,
        "open": 12.0,
        "high": 14.0,
        "low": 11.0,
        "close": 13.0,
        "volume": 3.0,
    }

    assert chart_data._spot_gold_merge_intraday(native, [], 300) == native


def test_spot_gold_1h_sessions_drop_hour_18_and_closed():
    rows = [
        _row(ts(2027, 1, 6, 17, 0), v=1.0),  # break -> dropped
        _row(ts(2027, 1, 6, 18, 0), o=50.0, h=200.0, l=1.0, c=50.0, v=99.0),  # reopen hour -> dropped
        _row(ts(2027, 1, 6, 19, 0), o=100.0, h=105.0, l=99.0, c=102.0, v=2.0),
        _row(ts(2027, 1, 6, 20, 0), o=102.0, h=110.0, l=101.0, c=108.0, v=3.0),
        _row(ts(2027, 1, 7, 2, 0), o=108.0, h=109.0, l=107.0, c=109.0, v=1.0),
        _row(ts(2027, 1, 7, 17, 0), v=1.0),  # next-day break -> dropped
        _row(ts(2027, 1, 9, 12, 0), v=1.0),  # Saturday -> dropped
    ]
    sessions = chart_data._spot_gold_1h_sessions(rows)
    assert list(sessions) == ["2027-01-06"]
    s = sessions["2027-01-06"]
    assert s == {
        "open": 100.0,
        "high": 110.0,
        "low": 99.0,
        "close": 109.0,
        "volume": 6.0,
        "n": 3,
    }


# --------------------------------------------------------------------------- #
# Shaping (resampling)
# --------------------------------------------------------------------------- #
def _hourly_bars_11() -> list[dict]:
    start = ts(2027, 1, 3, 18, 0)  # Sunday 18:00 ET
    bars = []
    for i in range(11):
        o = 100.0 + i
        bars.append({
            "time": start + i * 3600,
            "open": o,
            "high": o + 0.5,
            "low": o - 0.5,
            "close": o + 0.25,
            "volume": float(i + 1),
        })
    return bars


def test_shape_bars_4h_spot_gold_anchored_to_1700_et_session_boundary():
    info = _info_xau()
    bars = _hourly_bars_11()
    out = chart_data._shape_bars(bars, "4h", chart_data.CHART_INTERVALS["4h"], info)
    # TradingView OANDA:XAUUSD 240m bars are anchored to the 17:00 ET session
    # boundary (17:00, 21:00, 01:00, 05:00, 09:00, 13:00 ET). The 17:00 bucket
    # holds only the open hours from 18:00 ET.
    assert [b["time"] for b in out] == [
        ts(2027, 1, 3, 17, 0),
        ts(2027, 1, 3, 21, 0),
        ts(2027, 1, 4, 1, 0),
    ]
    assert out[0] == {
        "time": ts(2027, 1, 3, 17, 0),
        "open": 100.0,
        "high": 102.5,
        "low": 99.5,
        "close": 102.25,
        "volume": 6.0,
    }
    assert out[1] == {
        "time": ts(2027, 1, 3, 21, 0),
        "open": 103.0,
        "high": 106.5,
        "low": 102.5,
        "close": 106.25,
        "volume": 22.0,
    }
    assert out[2] == {
        "time": ts(2027, 1, 4, 1, 0),
        "open": 107.0,
        "high": 110.5,
        "low": 106.5,
        "close": 110.25,
        "volume": 38.0,
    }

    # Non-spot-gold instruments keep UTC-aligned 4h buckets.
    crypto = {"symbol": "BTCUSD", "asset_class": "crypto", "currency": "USD"}
    generic = chart_data._shape_bars(bars, "4h", chart_data.CHART_INTERVALS["4h"], crypto)
    assert len(generic) == 4
    assert generic[0]["time"] == bars[0]["time"] - 3 * 3600
    assert all(b["time"] % 14400 == 0 for b in generic)
    assert sum(b["volume"] for b in generic) == sum(b["volume"] for b in bars)


def test_shape_bars_45m_from_15m_anchored_to_1700_et():
    info = _info_xau()
    start = ts(2027, 1, 6, 10, 0)  # Wed 10:00 ET
    bars = []
    for i in range(6):
        o = 200.0 + i
        bars.append({
            "time": start + i * 900,
            "open": o,
            "high": o + 1.0,
            "low": o - 0.5,
            "close": o + 0.25,
            "volume": float(i + 1),
        })
    out = chart_data._shape_bars(bars, "45m", chart_data.CHART_INTERVALS["45m"], info)
    # 17:00 ET session-boundary grid: 09:30, 10:15, 11:00, ... ET (matches
    # TradingView OANDA:XAUUSD 45m bars, including the partial 09:30 bucket).
    assert [b["time"] for b in out] == [
        ts(2027, 1, 6, 9, 30),
        ts(2027, 1, 6, 10, 15),
        ts(2027, 1, 6, 11, 0),
    ]
    anchor = chart_data._spot_gold_session_anchor_ts("2027-01-05")
    assert all((b["time"] - anchor) % 2700 == 0 for b in out)
    assert out[0] == {
        "time": ts(2027, 1, 6, 9, 30),
        "open": 200.0,
        "high": 201.0,
        "low": 199.5,
        "close": 200.25,
        "volume": 1.0,
    }
    assert out[1] == {
        "time": ts(2027, 1, 6, 10, 15),
        "open": 201.0,
        "high": 204.0,
        "low": 200.5,
        "close": 203.25,
        "volume": 9.0,
    }
    assert out[2] == {
        "time": ts(2027, 1, 6, 11, 0),
        "open": 204.0,
        "high": 206.0,
        "low": 203.5,
        "close": 205.25,
        "volume": 11.0,
    }

    # 45m bars across the 17:00-18:00 ET break: the 17:00 bucket is empty and
    # skipped; the 17:45 bucket carries only the 18:00-18:30 segment, exactly
    # like TradingView (no bucket opening at 17:30 inside the break).
    open_bars = []
    for i in range(8):
        o = 300.0 + i
        open_bars.append({
            "time": ts(2027, 1, 6, 18, 0) + i * 900,
            "open": o,
            "high": o + 1.0,
            "low": o - 0.5,
            "close": o + 0.25,
            "volume": 1.0,
        })
    shaped = chart_data._shape_bars(open_bars, "45m", chart_data.CHART_INTERVALS["45m"], info)
    assert [b["time"] for b in shaped] == [
        ts(2027, 1, 6, 17, 45),
        ts(2027, 1, 6, 18, 30),
        ts(2027, 1, 6, 19, 15),
    ]
    assert shaped[0]["open"] == 300.0 and shaped[0]["close"] == 301.25 and shaped[0]["volume"] == 2.0
    assert shaped[1]["open"] == 302.0 and shaped[1]["close"] == 304.25 and shaped[1]["volume"] == 3.0
    assert shaped[2]["open"] == 305.0 and shaped[2]["close"] == 307.25 and shaped[2]["volume"] == 3.0


# --------------------------------------------------------------------------- #
# Daily hybrid + fixtures
# --------------------------------------------------------------------------- #
def test_spot_gold_daily_eligible_rules():
    latest = "2027-01-03"
    elig = chart_data._spot_gold_daily_eligible
    assert elig("2027-01-01", {"2027-01-01": {"n": 1300, "first_secs": 19 * 3600}}, latest) is True
    assert elig("2027-01-01", {"2027-01-01": {"n": 1299, "first_secs": 18 * 3600}}, latest) is False
    assert elig("2027-01-01", {}, latest) is False
    for secs in (18 * 3600, 18 * 3600 + 60, 18 * 3600 + 300, 18 * 3600 + 900):
        assert elig(latest, {latest: {"n": 50, "first_secs": secs}}, latest) is True, secs
    assert elig(latest, {latest: {"n": 50, "first_secs": 18 * 3600 + 960}}, latest) is False
    assert elig(latest, {latest: {"n": 50}}, latest) is False
    assert elig(latest, {latest: {"n": 1300, "first_secs": 19 * 3600}}, latest) is True


def _fixture_raw_1m_250() -> list[dict]:
    rows = []
    start_aligned = ts(2027, 1, 3, 18, 1)
    for i in range(250):
        aligned = start_aligned + i * 60
        o = 3700.0 + 0.25 * i
        rows.append({
            "ts": aligned + 60,
            "open": o,
            "high": o + 0.5,
            "low": o - 0.5,
            "close": o + 0.2,
            "volume": 1.0,
        })
    return rows


def _fixture_raw_1h() -> list[dict]:
    rows = []
    for i in range(5):
        o = 3500.0 + 10 * i
        rows.append({
            "ts": ts(2026, 12, 30, 19 + i),
            "open": o,
            "high": o + 2.0,
            "low": o - 1.0,
            "close": o + 1.0,
            "volume": 4.0,
        })
    for i in range(4):
        o = 3600.0 + 10 * i
        rows.append({
            "ts": ts(2027, 1, 3, 19 + i),
            "open": o,
            "high": o + 3.0,
            "low": o - 2.0,
            "close": o + 0.5,
            "volume": 5.0,
        })
    return rows


def _fixture_raw_5m() -> list[dict]:
    rows = []
    for i in range(3):
        o = 3400.0 + 5 * i
        rows.append({
            "ts": ts(2026, 12, 30, 20, 0) + i * 300,
            "open": o,
            "high": o + 1.0,
            "low": o - 1.0,
            "close": o + 0.5,
            "volume": 2.0,
        })
    rows.append({
        "ts": ts(2027, 1, 3, 19, 0),
        "open": 5000.0,
        "high": 9999.0,
        "low": 4000.0,
        "close": 5000.0,
        "volume": 9.0,
    })
    return rows


def _fixture_raw_15m() -> list[dict]:
    rows = []
    for i in range(3):
        o = 3300.0 + 5 * i
        rows.append({
            "ts": ts(2026, 12, 30, 20, 0) + i * 900,
            "open": o,
            "high": o + 1.0,
            "low": o - 1.0,
            "close": o + 0.5,
            "volume": 2.0,
        })
    rows.append({
        "ts": ts(2027, 1, 3, 19, 0),
        "open": 6000.0,
        "high": 8888.0,
        "low": 5000.0,
        "close": 6000.0,
        "volume": 9.0,
    })
    return rows


def _fixture_raw_1d() -> list[dict]:
    rows = []
    d0 = date(2026, 12, 28)
    for i in range(8):
        d = d0 + timedelta(days=i)
        o = 3400.0 + 5 * i
        rows.append({
            "ts": int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()),
            "date": d.isoformat(),
            "open": o,
            "high": o + 4.0,
            "low": o - 2.0,
            "close": o + 1.5,
            "volume": 10.0,
        })
    return rows


def _fixture_raw_by_interval() -> dict[str, list[dict]]:
    return {
        "1m": _fixture_raw_1m_250(),
        "1h": _fixture_raw_1h(),
        "5m": _fixture_raw_5m(),
        "15m": _fixture_raw_15m(),
        "1d": _fixture_raw_1d(),
    }


def test_spot_gold_hybrid_daily_native_1h_plus_patched_1m_and_old_1d():
    raw_1m = _fixture_raw_1m_250()
    raw_1h = _fixture_raw_1h()
    raw_1d = _fixture_raw_1d()
    rows = chart_data._spot_gold_hybrid_daily(raw_1h, raw_1m, raw_1d)
    assert rows is not None
    # Daily session keys (evening date before the spot-gold trading day):
    # native 1d rows Dec 28-31 feed keys Dec 27-30; the holiday rows dated
    # Jan 1 (New Year's Day) and weekend dates Jan 2/3 are not sessions; the
    # 2026-12-31 key is never opened because Friday Jan 1 is a holiday.
    assert [datetime.fromtimestamp(b["ts"], tz=ET).date().isoformat() for b in rows] == [
        "2026-12-27",
        "2026-12-28",
        "2026-12-29",
        "2026-12-30",
        "2027-01-03",
    ]

    # Native 1d rows are keyed to the prior day's 18:00 ET session open.
    for b, i in zip(rows[:3], range(3)):
        o = 3400.0 + 5 * i
        assert b["open"] == o
        assert b["high"] == o + 4.0
        assert b["low"] == o - 2.0
        assert b["close"] == o + 1.5
        assert b["volume"] == 10.0
        expected_ts = chart_data._spot_gold_session_open_ts(
            datetime.fromtimestamp(b["ts"], tz=ET).date().isoformat()
        )
        assert b["ts"] == expected_ts

    # 2026-12-30: native 1h session (bars Wed 19:00-23:00 ET), unpatched ->
    # open is prior close clamped into this session's [low, high] so the bar
    # stays OHLC-consistent (prior close 3411.5 < low 3499.0).
    b = rows[3]
    assert b["open"] == 3499.0
    assert b["high"] == 3542.0
    assert b["low"] == 3499.0
    assert b["close"] == 3541.0
    assert b["volume"] == 20.0

    # 2027-01-03: latest 1m session starting 18:01 -> patched to full 1m OHLCV.
    b = rows[4]
    assert b["open"] == 3700.0
    assert b["high"] == 3762.75
    assert b["low"] == 3699.5
    assert b["close"] == 3762.45
    assert b["volume"] == 250.0

    wire_rows = [{"time": b["ts"], **{k: v for k, v in b.items() if k != "ts"}} for b in rows]
    shaped = chart_data._shape_bars(wire_rows, "1d", chart_data.CHART_INTERVALS["1d"], _info_xau())
    assert [b["time"] for b in shaped] == [
        "2026-12-27",
        "2026-12-28",
        "2026-12-29",
        "2026-12-30",
        "2027-01-03",
    ]


def test_spot_gold_hybrid_daily_skips_1d_keys_at_or_after_oldest_1h():
    raw_1h = [{
        "ts": ts(2027, 1, 7, 19, 0),  # key 2027-01-07 (trading day Fri Jan 8)
        "open": 1.6,
        "high": 2.0,
        "low": 1.0,
        "close": 1.8,
        "volume": 4.0,
    }]
    raw_1d = [
        # date 2027-01-07 -> key 2027-01-06 (kept, before oldest 1h key)
        {"ts": 1, "date": "2027-01-07", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 3},
        # date 2027-01-06 -> key 2027-01-05 (kept, before oldest 1h key)
        {"ts": 2, "date": "2027-01-06", "open": 2, "high": 3, "low": 1.5, "close": 2.5, "volume": 4},
        # date 2027-01-08 -> key 2027-01-07 == oldest 1h key -> skipped
        {"ts": 3, "date": "2027-01-08", "open": 9, "high": 9, "low": 9, "close": 9, "volume": 9},
        # date 2027-01-01 (New Year's Day holiday) -> skipped
        {"ts": 4, "date": "2027-01-01", "open": 8, "high": 8, "low": 8, "close": 8, "volume": 8},
    ]
    rows = chart_data._spot_gold_hybrid_daily(raw_1h, None, raw_1d)
    assert rows is not None
    keys = [datetime.fromtimestamp(b["ts"], tz=ET).date().isoformat() for b in rows]
    # Old 1d keys 2027-01-05/06, then the 1h-derived 2027-01-07 session.
    assert keys == ["2027-01-05", "2027-01-06", "2027-01-07"]
    assert rows[0]["open"] == 2.0 and rows[0]["close"] == 2.5 and rows[0]["volume"] == 4.0
    assert rows[1]["open"] == 1.0 and rows[1]["close"] == 1.5 and rows[1]["volume"] == 3.0
    # Unpatched open uses the prior close when it lies inside [low, high].
    assert rows[2]["open"] == 1.5
    assert chart_data._spot_gold_hybrid_daily([], None, None) is None
    assert chart_data._spot_gold_hybrid_daily([], _fixture_raw_1m_250(), None) is None


def test_spot_gold_hybrid_daily_single_1h_fallback_and_open_clamp():
    one = [{
        "ts": ts(2026, 12, 31, 19, 0),  # holiday eve for Jan 1 -> dropped
        "open": 3500.0,
        "high": 3505.0,
        "low": 3498.0,
        "close": 3502.0,
        "volume": 4.0,
    }]
    assert chart_data._spot_gold_hybrid_daily(one, None, None) is None

    valid = [{
        "ts": ts(2027, 1, 7, 19, 0),
        "open": 3500.0,
        "high": 3505.0,
        "low": 3498.0,
        "close": 3502.0,
        "volume": 4.0,
    }]
    rows = chart_data._spot_gold_hybrid_daily(valid, None, None)
    assert rows is not None and len(rows) == 1
    assert rows[0]["open"] == 3500.0
    assert rows[0]["high"] == 3505.0
    assert rows[0]["low"] == 3498.0
    assert rows[0]["close"] == 3502.0
    assert rows[0]["volume"] == 4.0

    # Unpatched session whose prior close lies OUTSIDE its own [low, high]:
    # the open is clamped into range so the daily OHLC remains consistent.
    two = [
        {"ts": ts(2027, 1, 6, 19, 0), "open": 3490.0, "high": 3492.0, "low": 3488.0, "close": 3491.0, "volume": 1.0},
        {"ts": ts(2027, 1, 7, 19, 0), "open": 3600.0, "high": 3605.0, "low": 3598.0, "close": 3602.0, "volume": 2.0},
    ]
    rows2 = chart_data._spot_gold_hybrid_daily(two, None, None)
    assert [b["open"] for b in rows2] == [3490.0, 3598.0]
    assert all(b["high"] >= max(b["open"], b["close"]) and b["low"] <= min(b["open"], b["close"]) for b in rows2)

    high_side = [
        {"ts": ts(2027, 1, 6, 19, 0), "open": 3700.0, "high": 3702.0, "low": 3698.0, "close": 3701.0, "volume": 1.0},
        {"ts": ts(2027, 1, 7, 19, 0), "open": 3600.0, "high": 3605.0, "low": 3598.0, "close": 3602.0, "volume": 2.0},
    ]
    rows3 = chart_data._spot_gold_hybrid_daily(high_side, None, None)
    assert rows3[-1]["open"] == 3605.0


def test_spot_gold_hybrid_daily_1300_bar_session_patched_even_starting_1900():
    start = ts(2027, 1, 3, 19, 0)  # Sunday 19:00 ET, first_secs > 18:15
    raw_1m = []
    for i in range(1300):
        aligned = start + i * 60
        o = 3700.0 + (i % 100) * 0.01
        raw_1m.append({
            "ts": aligned + 60,
            "open": o,
            "high": o + 0.5,
            "low": o - 0.5,
            "close": o + 0.25,
            "volume": 1.0,
        })
    raw_1h = [
        {"ts": ts(2026, 12, 29, 19, 0), "open": 3500, "high": 3504, "low": 3499, "close": 3502, "volume": 4},
        {"ts": ts(2027, 1, 3, 19, 0), "open": 3600, "high": 3605, "low": 3599, "close": 3602, "volume": 5},
    ]
    rows = chart_data._spot_gold_hybrid_daily(raw_1h, raw_1m, None)
    assert rows is not None and len(rows) == 2
    last = rows[1]
    aligned = chart_data._spot_gold_aligned_1m(raw_1m)
    sess = chart_data._spot_gold_1m_sessions(aligned)
    src = sess["2027-01-03"]
    assert src["n"] == 1300 and src["first_secs"] == 19 * 3600
    assert last["open"] == pytest.approx(src["open"])
    assert last["high"] == pytest.approx(src["high"])
    assert last["low"] == pytest.approx(src["low"])
    assert last["close"] == pytest.approx(src["close"])
    assert last["volume"] == pytest.approx(1300.0)
    assert last["close"] != pytest.approx(3602.0)  # not the native 1h last close


# --------------------------------------------------------------------------- #
# Spot-gold TD chart helper with fake provider
# --------------------------------------------------------------------------- #
def _install_fake_td(monkeypatch) -> list[tuple[str, dict]]:
    fixture = _fixture_raw_by_interval()
    calls: list[tuple[str, dict]] = []

    async def fake_td(symbol, interval, **kwargs):
        calls.append((interval, dict(kwargs)))
        return fixture[interval]

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    return calls


def test_spot_gold_td_chart_1h_merges_native_and_aligned_tail(monkeypatch):
    calls = _install_fake_td(monkeypatch)
    first = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1h", "1h"))
    assert first is not None
    assert sorted(interval for interval, _ in calls) == ["1h", "1m"]
    assert all(kwargs == {"asset_class": "forex"} for _, kwargs in calls)
    assert len(first) == 10
    times = [b["time"] for b in first]
    assert times == sorted(times)
    assert times == [
        ts(2026, 12, 30, 19),
        ts(2026, 12, 30, 20),
        ts(2026, 12, 30, 21),
        ts(2026, 12, 30, 22),
        ts(2026, 12, 30, 23),
        ts(2027, 1, 3, 18),
        ts(2027, 1, 3, 19),
        ts(2027, 1, 3, 20),
        ts(2027, 1, 3, 21),
        ts(2027, 1, 3, 22),
    ]
    assert first[0]["open"] == 3500.0
    assert first[4]["close"] == 3541.0
    assert first[5]["open"] == 3700.0
    assert first[5]["high"] == 3715.0
    assert first[5]["low"] == 3699.5
    assert first[5]["close"] == 3714.7
    assert first[5]["volume"] == 59.0
    assert first[-1]["close"] == 3762.45
    assert first[-1]["volume"] == 11.0

    # Second call uses the raw cache only.
    n = len(calls)
    second = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1h", "1h"))
    assert len(calls) == n
    assert second == first


def test_spot_gold_td_chart_5m_45m_4h(monkeypatch):
    calls = _install_fake_td(monkeypatch)
    info = _info_xau()

    merged_1h = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1h", "1h"))
    assert merged_1h is not None
    calls.clear()

    merged_5m = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "5m", "5m"))
    assert merged_5m is not None
    assert [interval for interval, _ in calls] == ["5m"]
    assert len(merged_5m) == 54
    # The 9999 trap at Sun 19:00 native 5m was replaced by the 1m-derived tail.
    assert all(b["high"] < 9000 for b in merged_5m)
    assert merged_5m[0]["time"] == ts(2026, 12, 30, 20, 0)
    assert merged_5m[0]["open"] == 3400.0
    assert merged_5m[2]["time"] == ts(2026, 12, 30, 20, 10)
    assert merged_5m[3]["time"] == ts(2027, 1, 3, 18, 0)
    assert merged_5m[3]["open"] == 3700.0
    assert merged_5m[3]["high"] == 3701.25
    assert merged_5m[3]["low"] == 3699.5
    assert merged_5m[3]["close"] == pytest.approx(3700.95)
    assert merged_5m[3]["volume"] == 4.0
    assert merged_5m[-1]["time"] == ts(2027, 1, 3, 22, 10)
    assert merged_5m[-1]["close"] == pytest.approx(3762.45)
    assert merged_5m[-1]["volume"] == 1.0

    calls.clear()
    merged_15m = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "45m", "15m"))
    assert merged_15m is not None
    assert [interval for interval, _ in calls] == ["15m"]
    assert len(merged_15m) == 20
    assert all(b["high"] < 8000 for b in merged_15m)
    shaped_45 = chart_data._shape_bars(
        merged_15m, "45m", chart_data.CHART_INTERVALS["45m"], info
    )
    assert shaped_45
    # 45m grid anchored to 17:00 ET (TradingView convention): Dec 30 native
    # 15m bars at 20:00/20:15/20:30 collapse into the 20:00 bucket; Jan 3 tail
    # starts at the partial 17:45 bucket (18:00 + 18:15 only).
    assert [b["time"] for b in shaped_45] == [
        ts(2026, 12, 30, 20, 0),
        ts(2027, 1, 3, 17, 45),
        ts(2027, 1, 3, 18, 30),
        ts(2027, 1, 3, 19, 15),
        ts(2027, 1, 3, 20, 0),
        ts(2027, 1, 3, 20, 45),
        ts(2027, 1, 3, 21, 30),
    ]
    anchor_dec30 = chart_data._spot_gold_session_anchor_ts("2026-12-30")
    anchor_jan3 = chart_data._spot_gold_session_anchor_ts("2027-01-03")
    assert (shaped_45[0]["time"] - anchor_dec30) % 2700 == 0
    assert all((b["time"] - anchor_jan3) % 2700 == 0 for b in shaped_45[1:])
    et_minutes = {
        datetime.fromtimestamp(b["time"], tz=ET).minute for b in shaped_45
    }
    assert et_minutes <= {0, 15, 30, 45}
    total_in = sum(b["volume"] for b in merged_15m)
    total_out = sum(b["volume"] for b in shaped_45)
    assert total_out == pytest.approx(total_in)

    calls.clear()
    merged_1h_again = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "4h", "1h"))
    assert merged_1h_again is not None
    assert calls == []  # raw 1m + 1h were cached
    shaped_4h = chart_data._shape_bars(
        merged_1h_again, "4h", chart_data.CHART_INTERVALS["4h"], info
    )
    assert [b["time"] for b in shaped_4h] == [
        ts(2026, 12, 30, 17, 0),
        ts(2026, 12, 30, 21, 0),
        ts(2027, 1, 3, 17, 0),
        ts(2027, 1, 3, 21, 0),
    ]
    assert shaped_4h[0] == {
        "time": ts(2026, 12, 30, 17, 0),
        "open": 3500.0,
        "high": 3512.0,
        "low": 3499.0,
        "close": 3511.0,
        "volume": 8.0,
    }
    assert shaped_4h[1] == {
        "time": ts(2026, 12, 30, 21, 0),
        "open": 3520.0,
        "high": 3542.0,
        "low": 3519.0,
        "close": 3541.0,
        "volume": 12.0,
    }
    assert shaped_4h[2] == {
        "time": ts(2027, 1, 3, 17, 0),
        "open": 3700.0,
        "high": 3745.0,
        "low": 3699.5,
        "close": 3744.7,
        "volume": 179.0,
    }
    assert shaped_4h[3] == {
        "time": ts(2027, 1, 3, 21, 0),
        "open": 3744.75,
        "high": 3762.75,
        "low": 3744.25,
        "close": 3762.45,
        "volume": 71.0,
    }


def test_spot_gold_td_chart_daily_bounded_never_fetches_1m(monkeypatch):
    calls = _install_fake_td(monkeypatch)
    raw_1m_key = "raw:td:xau:XAUUSD:1m"

    bounded = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1d", "1d", bounded=True))
    assert bounded is not None
    assert {interval for interval, _ in calls} == {"1h", "1d"}
    assert raw_1m_key not in chart_data._CACHE
    assert len(bounded) == 5
    # Unpatched 1h session opens are clamped into the session range when the
    # prior close lies outside it (OHLC consistency).
    assert bounded[3]["open"] == 3499.0  # prior close 3411.5 < low 3499.0
    last = bounded[-1]
    assert last["open"] == 3598.0  # prior close 3541.0 < low 3598.0
    assert last["high"] == 3633.0
    assert last["low"] == 3598.0
    assert last["close"] == 3630.5
    assert last["volume"] == 20.0

    calls.clear()
    unbounded = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1d", "1d", bounded=False))
    assert unbounded is not None
    assert [interval for interval, _ in calls] == ["1m"]
    assert raw_1m_key in chart_data._CACHE
    patched = unbounded[-1]
    assert patched["open"] == 3700.0
    assert patched["high"] == 3762.75
    assert patched["low"] == 3699.5
    assert patched["close"] == 3762.45
    assert patched["volume"] == 250.0

    calls.clear()
    bounded_again = asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1d", "1d", bounded=True))
    assert bounded_again == unbounded
    assert calls == []


def test_spot_gold_td_chart_unknown_interval_and_sparse_rows(monkeypatch):
    calls = _install_fake_td(monkeypatch)
    assert asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1w", "1w")) is None
    assert calls == []

    async def sparse(symbol, interval, **kwargs):
        calls.append((interval, dict(kwargs)))
        return [_row(1700000000), _row(1700001800)]  # 30 minutes apart for 1m

    monkeypatch.setattr(providers, "twelvedata_ohlcv", sparse)
    assert asyncio.run(chart_data._spot_gold_td_chart("XAUUSD", "1m", "1m")) is None
    assert [interval for interval, _ in calls] == ["1m"]


# --------------------------------------------------------------------------- #
# Provider dispatch
# --------------------------------------------------------------------------- #
def test_call_provider_routes_spot_gold_to_special(monkeypatch):
    sentinel = [{"time": 1, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}]
    special_calls = []
    legacy_calls = []

    async def fake_special(symbol, chart_interval, provider_interval, *, bounded=False):
        special_calls.append((symbol, chart_interval, provider_interval, bounded))
        return sentinel

    async def fake_td(symbol, interval, **kwargs):
        legacy_calls.append((symbol, interval, kwargs))
        return [{"legacy": True}]

    monkeypatch.setattr(chart_data, "_spot_gold_td_chart", fake_special)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    info = _info_xau()

    out = asyncio.run(
        chart_data._call_provider(
            "twelvedata", "XAUUSD", "1h", "2026-01-01", "2027-01-01", info,
            chart_interval="1h", bounded=True,
        )
    )
    assert out is sentinel
    assert special_calls == [("XAUUSD", "1h", "1h", True)]
    assert legacy_calls == []

    special_calls.clear()
    asyncio.run(
        chart_data._call_provider(
            "twelvedata", "XAUUSD", "1h", "2026-01-01", "2027-01-01", info,
            chart_interval="4h",
        )
    )
    asyncio.run(
        chart_data._call_provider(
            "twelvedata", "XAUUSD", "15m", "2026-01-01", "2027-01-01", info,
            chart_interval="45m",
        )
    )
    assert special_calls == [
        ("XAUUSD", "4h", "1h", False),
        ("XAUUSD", "45m", "15m", False),
    ]
    assert legacy_calls == []


def test_call_provider_spot_gold_special_none_falls_back_to_legacy(monkeypatch):
    special_calls = []
    legacy_calls = []

    async def fake_special(symbol, chart_interval, provider_interval, *, bounded=False):
        special_calls.append((chart_interval, bounded))
        return None

    async def fake_td(symbol, interval, **kwargs):
        legacy_calls.append((symbol, interval, kwargs))
        return [{"legacy": True}]

    monkeypatch.setattr(chart_data, "_spot_gold_td_chart", fake_special)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    info = _info_xau()

    out = asyncio.run(
        chart_data._call_provider(
            "twelvedata", "XAUUSD", "1h", "2026-01-01", "2027-01-01", info,
            chart_interval="1h",
        )
    )
    assert out == [{"legacy": True}]
    assert special_calls == [("1h", False)]
    assert legacy_calls == [("XAUUSD", "1h", {"asset_class": "forex"})]

    legacy_calls.clear()
    special_calls.clear()
    asyncio.run(
        chart_data._call_provider(
            "twelvedata", "XAUUSD", "1d", "2026-01-01", "2027-01-01", info,
            bounded=True, chart_interval="1d",
        )
    )
    assert special_calls == [("1d", True)]
    assert legacy_calls == [
        ("XAUUSD", "1d", {"asset_class": "forex", "start": "2026-01-01", "end": "2027-01-01"})
    ]


def test_call_provider_non_spot_and_unsupported_intervals_skip_special(monkeypatch):
    special_calls = []
    legacy_calls = []

    async def fake_special(symbol, chart_interval, provider_interval, *, bounded=False):
        special_calls.append(chart_interval)
        return [{"bad": True}]

    async def fake_td(symbol, interval, **kwargs):
        legacy_calls.append((symbol, interval, kwargs))
        return [{"legacy": True}]

    monkeypatch.setattr(chart_data, "_spot_gold_td_chart", fake_special)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    eur = chart_data.describe("EURUSD")
    xau = _info_xau()

    asyncio.run(
        chart_data._call_provider(
            "twelvedata", "EURUSD", "1h", "2026-01-01", "2027-01-01", eur,
            chart_interval="1h",
        )
    )
    assert special_calls == []
    assert legacy_calls == [("EURUSD", "1h", {"asset_class": "forex"})]

    for bad_interval in ("1w", None):
        legacy_calls.clear()
        asyncio.run(
            chart_data._call_provider(
                "twelvedata", "XAUUSD", "1d", "2026-01-01", "2027-01-01", xau,
                chart_interval=bad_interval,
            )
        )
        assert special_calls == []
        assert legacy_calls == [("XAUUSD", "1d", {"asset_class": "forex"})]

    # Polygon still dispatches straight through.
    poly_calls = []

    async def fake_poly(symbol, start_s, end_s, interval):
        poly_calls.append((symbol, start_s, end_s, interval))
        return [{"poly": True}]

    monkeypatch.setattr(providers, "polygon_ohlcv", fake_poly)
    out = asyncio.run(
        chart_data._call_provider(
            "polygon", "AAPL", "1d", "2026-01-01", "2027-01-01",
            chart_data.describe("AAPL"), chart_interval="1d",
        )
    )
    assert out == [{"poly": True}]
    assert poly_calls == [("AAPL", "2026-01-01", "2027-01-01", "1d")]
    assert special_calls == []


def test_call_provider_guarded_forwards_chart_interval(monkeypatch):
    recorded = []
    sentinel = [{"ok": True}]

    async def fake_call(pid, symbol, provider_interval, start_s, end_s, info, **kwargs):
        recorded.append((pid, symbol, provider_interval, start_s, end_s, kwargs))
        return sentinel

    monkeypatch.setattr(chart_data, "_call_provider", fake_call)
    out = asyncio.run(
        chart_data._call_provider_guarded(
            "twelvedata", "XAUUSD", "1h", "2026-01-01", "2027-01-01", _info_xau(),
            bounded=True, compact=True, timeout=2.0, chart_interval="45m",
        )
    )
    assert out is sentinel
    assert recorded == [
        (
            "twelvedata", "XAUUSD", "1h", "2026-01-01", "2027-01-01",
            {"bounded": True, "compact": True, "chart_interval": "45m"},
        )
    ]


def test_provider_chart_integration_shapes_spot_gold(monkeypatch):
    fixture = _fixture_raw_by_interval()
    calls: list[str] = []

    async def fake_td(symbol, interval, **kwargs):
        calls.append(interval)
        return fixture[interval]

    monkeypatch.setattr(chart_data.settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(providers, "configured_providers", lambda: ["twelvedata"])
    monkeypatch.setattr(providers, "realtime_providers", lambda: ["twelvedata"])
    monkeypatch.setattr(providers, "provider_supports", lambda *a, **k: True)
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 0.0)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)

    async def scenario():
        bars_1h, src_1h, _ = await chart_data._provider_chart("XAUUSD", "1h")
        bars_4h, src_4h, _ = await chart_data._provider_chart("XAUUSD", "4h")
        bars_45m, src_45m, _ = await chart_data._provider_chart("XAUUSD", "45m")
        bars_1d, src_1d, _ = await chart_data._provider_chart("XAUUSD", "1d")
        return (bars_1h, src_1h), (bars_4h, src_4h), (bars_45m, src_45m), (bars_1d, src_1d)

    (bars_1h, src_1h), (bars_4h, src_4h), (bars_45m, src_45m), (bars_1d, src_1d) = asyncio.run(
        scenario()
    )

    assert src_1h == src_4h == src_45m == src_1d == "twelvedata"
    assert len(bars_1h) == 10
    assert bars_1h[5]["time"] == ts(2027, 1, 3, 18, 0)
    assert bars_1h[5]["high"] == 3715.0
    assert bars_1h[5]["close"] == 3714.7
    assert bars_1h[5]["volume"] == 59.0
    assert bars_1h[-1]["close"] == 3762.45

    assert [b["time"] for b in bars_4h] == [
        ts(2026, 12, 30, 17, 0),
        ts(2026, 12, 30, 21, 0),
        ts(2027, 1, 3, 17, 0),
        ts(2027, 1, 3, 21, 0),
    ]
    assert bars_4h[2]["open"] == 3700.0
    assert bars_4h[2]["high"] == 3745.0
    assert bars_4h[2]["close"] == 3744.7
    assert bars_4h[3]["close"] == 3762.45

    assert bars_45m
    assert bars_45m[0]["time"] == ts(2026, 12, 30, 20, 0)
    anchor_dec30 = chart_data._spot_gold_session_anchor_ts("2026-12-30")
    anchor_jan3 = chart_data._spot_gold_session_anchor_ts("2027-01-03")
    assert (bars_45m[0]["time"] - anchor_dec30) % 2700 == 0
    assert all((b["time"] - anchor_jan3) % 2700 == 0 for b in bars_45m[1:])
    assert any(
        b["time"] == ts(2027, 1, 3, 17, 45) for b in bars_45m
    )  # partial reopen bucket, like TradingView

    assert [b["time"] for b in bars_1d] == [
        "2026-12-27",
        "2026-12-28",
        "2026-12-29",
        "2026-12-30",
        "2027-01-03",
    ]
    second_last = bars_1d[-2]
    assert second_last["open"] == 3499.0  # clamped into [low, high]
    assert second_last["high"] == 3542.0
    assert second_last["close"] == 3541.0
    last = bars_1d[-1]
    assert last["open"] == 3700.0
    assert last["high"] == 3762.75
    assert last["low"] == 3699.5
    assert last["close"] == 3762.45
    assert last["volume"] == 250.0

    assert sorted(calls) == ["15m", "1d", "1h", "1m"]
    assert {c: calls.count(c) for c in set(calls)} == {
        "15m": 1, "1d": 1, "1h": 1, "1m": 1,
    }


# --------------------------------------------------------------------------- #
# Payload freshness
# --------------------------------------------------------------------------- #
def test_build_payload_spot_gold_daily_freshness_uses_session_open(monkeypatch):
    now = ts(2027, 1, 5, 21, 0)  # Tuesday 21:00 ET, market open
    monkeypatch.setattr(
        chart_data,
        "time",
        SimpleNamespace(time=lambda: float(now), monotonic=time_mod.monotonic),
    )
    info = _info_xau()
    bars = [{
        "time": "2027-01-05",
        "open": 3600.0,
        "high": 3610.0,
        "low": 3595.0,
        "close": 3605.0,
        "volume": 10.0,
    }]
    payload = chart_data._build_payload(info, "1d", bars, "twelvedata", {})
    assert payload["age_seconds"] == 3 * 3600 == 10800
    assert payload["delayed"] is False
    assert payload["market_closed"] is False
    assert payload["freshness_reference_at"] == now


def test_build_payload_spot_gold_daily_weekend_marks_market_closed(monkeypatch):
    now = ts(2027, 1, 9, 12, 0)  # Saturday
    monkeypatch.setattr(
        chart_data,
        "time",
        SimpleNamespace(time=lambda: float(now), monotonic=time_mod.monotonic),
    )
    info = _info_xau()
    bars = [{
        "time": "2027-01-07",
        "open": 3600.0,
        "high": 3610.0,
        "low": 3595.0,
        "close": 3605.0,
        "volume": 10.0,
    }]
    payload = chart_data._build_payload(info, "1d", bars, "twelvedata", {})
    assert payload["market_closed"] is True
    assert payload["delayed"] is False


# --------------------------------------------------------------------------- #
# Live session bar + tick overlays
# --------------------------------------------------------------------------- #
def _payload_1d(bars: list[dict], quote: dict | None = None) -> dict:
    return {
        "symbol": "XAUUSD",
        "interval": "1d",
        "precision": 2,
        "live": True,
        "exchange": "TWELVEDATA",
        "bars": copy.deepcopy(bars),
        "quote": copy.deepcopy(quote or {
            "price": 3590.0,
            "prev_close": 3580.0,
            "change": 10.0,
            "change_pct": 0.2793,
            "open": 3590.0,
            "high": 3600.0,
            "low": 3585.0,
            "volume": 50.0,
            "updated_at": ts(2027, 1, 5, 15, 0),
        }),
    }


def _bar(day: str, o=3590.0, h=3600.0, l=3585.0, c=3595.0, v=50.0) -> dict:
    return {"time": day, "open": o, "high": h, "low": l, "close": c, "volume": v}


def test_ensure_current_session_bar_appends_live_session_bar():
    now = et(2027, 1, 6, 10, 0)
    now_ts = int(now.timestamp())
    tick_ts = now_ts - 30
    _inject_tick(
        "XAUUSD", 3601.25, tick_ts, source="swissquote",
        high=3603.0, low=3599.0, volume=42.0,
    )
    payload = _payload_1d([_bar("2027-01-04", c=3595.0)])
    info = _info_xau()
    asyncio.run(chart_data._ensure_current_session_bar(payload, info, now=now))
    assert payload["bars"][-1] == {
        "time": "2027-01-05",
        "open": 3595.0,
        "high": 3603.0,
        "low": 3595.0,
        "close": 3601.25,
        "volume": 42.0,
    }
    q = payload["quote"]
    assert q["price"] == 3601.25
    assert q["prev_close"] == 3595.0
    assert q["change"] == 6.25
    assert q["change_pct"] == round(6.25 / 3595.0 * 100.0, 4)
    assert q["open"] == 3595.0
    assert q["high"] == 3603.0
    assert q["low"] == 3595.0
    assert q["volume"] == 42.0
    assert q["source"] == "swissquote"
    assert q["updated_at"] == tick_ts
    assert payload["live_session_bar"] is True
    assert payload["age_seconds"] == 0
    assert payload["delayed"] is False


@pytest.mark.parametrize(
    "label,now,tick_ts",
    [
        ("already current", et(2027, 1, 6, 10, 0), ts(2027, 1, 6, 10, 0) - 30),
        ("saturday", et(2027, 1, 9, 12, 0), ts(2027, 1, 9, 12, 0) - 30),
        ("monday break", et(2027, 1, 11, 17, 30), ts(2027, 1, 11, 17, 30) - 30),
        ("stale tick", et(2027, 1, 6, 10, 0), ts(2027, 1, 6, 10, 0) - 200),
        (
            "tick from prior session",
            et(2027, 1, 10, 18, 0, 30),
            ts(2027, 1, 10, 17, 59, 50),
        ),
        ("no tick", et(2027, 1, 6, 10, 0), None),
    ],
)
def test_ensure_current_session_bar_noops(label, now, tick_ts):
    now_ts = int(now.timestamp())
    if tick_ts is not None:
        _inject_tick("XAUUSD", 3601.0, tick_ts)
    last_day = "2027-01-05" if label == "already current" else "2027-01-04"
    bars = [_bar("2027-01-04", c=3595.0)] if last_day != "2027-01-04" else [_bar("2026-12-31", c=3590.0), _bar("2027-01-04", c=3595.0)]
    if label == "already current":
        bars.append(_bar("2027-01-05", c=3598.0))
    payload = _payload_1d(bars)
    before = copy.deepcopy(payload)
    asyncio.run(chart_data._ensure_current_session_bar(payload, _info_xau(), now=now))
    assert payload == before, label


def test_apply_live_tick_spot_gold_daily_same_session_updates_in_place():
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick(
        "XAUUSD", 3602.0, tick_ts, source="swissquote", high=3604.0, low=3598.0
    )
    bars = [_bar("2027-01-04", c=3590.0), _bar("2027-01-05", o=3590.0, h=3600.0, l=3585.0, c=3595.0)]
    payload = _payload_1d(bars, {
        "price": 3595.0,
        "prev_close": 3580.0,
        "change": 15.0,
        "change_pct": 0.419,
        "open": 3590.0,
        "high": 3600.0,
        "low": 3585.0,
        "volume": 50.0,
        "updated_at": tick_ts - 10,
    })
    info = _info_xau()
    snapshot = copy.deepcopy(payload)
    out = chart_data._apply_live_tick(payload, info, now, source="auto")
    assert payload == snapshot  # never mutates the cached payload
    assert out is not payload
    last = out["bars"][-1]
    assert last["time"] == "2027-01-05"
    assert last["high"] == 3604.0
    assert last["low"] == 3585.0
    assert last["close"] == 3602.0
    assert out["bars"][-2] == snapshot["bars"][-2]
    q = out["quote"]
    assert q["prev_close"] == 3580.0
    assert q["change"] == 22.0
    assert q["change_pct"] == round(22.0 / 3580.0 * 100.0, 4)
    assert q["open"] == 3590.0
    assert q["high"] == 3604.0
    assert q["low"] == 3585.0
    assert q["updated_at"] == tick_ts
    assert q["source"] == "swissquote"
    assert out["live_tick"] is True
    assert out["tick_at"] == tick_ts
    assert out["tick_age_seconds"] == 30
    assert out["age_seconds"] == 30
    assert out["delayed"] is False
    assert out["stale"] is False
    assert out["market_closed"] is False


def test_apply_live_tick_spot_gold_daily_prev_close_fallbacks():
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick("XAUUSD", 3602.0, tick_ts, source="swissquote")
    info = _info_xau()

    # quote prev_close invalid, two bars -> bars[-2].close
    bars = [_bar("2027-01-04", c=3590.0), _bar("2027-01-05", c=3595.0)]
    out = chart_data._apply_live_tick(
        _payload_1d(bars, {"price": 3595.0, "prev_close": 0, "open": 3590.0, "high": 3600.0, "low": 3585.0}),
        info, now,
    )
    assert out["quote"]["prev_close"] == 3590.0
    assert out["quote"]["change"] == 12.0

    # one bar and no usable prev_close -> last bar open
    out2 = chart_data._apply_live_tick(
        _payload_1d(
            [_bar("2027-01-05", o=3591.0, c=3595.0)],
            {"price": 3595.0, "prev_close": None, "open": 3591.0, "high": 3600.0, "low": 3585.0},
        ),
        info, now,
    )
    assert out2["quote"]["prev_close"] == 3591.0


def test_apply_live_tick_spot_gold_daily_new_session_appends_bar():
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick(
        "XAUUSD", 3601.25, tick_ts, source="swissquote", high=3603.0, low=3599.0, volume=42.0
    )
    payload = _payload_1d([_bar("2027-01-04", c=3595.0)])
    info = _info_xau()
    out = chart_data._apply_live_tick(payload, info, now)
    assert len(out["bars"]) == 2
    assert out["bars"][-1] == {
        "time": "2027-01-05",
        "open": 3595.0,
        "high": 3603.0,
        "low": 3595.0,
        "close": 3601.25,
        "volume": 42.0,
    }
    q = out["quote"]
    assert q["prev_close"] == 3595.0
    assert q["change"] == 6.25
    assert q["change_pct"] == round(6.25 / 3595.0 * 100.0, 4)
    assert q["open"] == 3595.0
    assert q["high"] == 3603.0
    assert q["low"] == 3595.0
    assert q["volume"] == 42.0
    assert out["live_tick"] is True

    # No tick high/low/volume -> bar high/low derived from open/price, vol 0
    _inject_tick("XAUUSD", 3604.0, tick_ts, source="swissquote")
    out2 = chart_data._apply_live_tick(
        _payload_1d([_bar("2027-01-04", c=3595.0)]), info, now
    )
    assert out2["bars"][-1] == {
        "time": "2027-01-05",
        "open": 3595.0,
        "high": 3604.0,
        "low": 3595.0,
        "close": 3604.0,
        "volume": 0.0,
    }
    assert out2["quote"]["volume"] == 0.0


@pytest.mark.parametrize(
    "label,now,tick_ts,last_key",
    [
        ("saturday", ts(2027, 1, 9, 12, 0), ts(2027, 1, 9, 12, 0) - 30, "2027-01-07"),
        ("monday break", ts(2027, 1, 11, 17, 30), ts(2027, 1, 11, 17, 30) - 30, "2027-01-08"),
        ("sunday before spot session", ts(2027, 1, 10, 17, 30), ts(2027, 1, 10, 17, 30) - 30, "2027-01-08"),
        ("sunday tick before reopen", ts(2027, 1, 10, 18, 0, 30), ts(2027, 1, 10, 17, 59, 50), "2027-01-08"),
        ("future payload bar", ts(2027, 1, 5, 10, 0), ts(2027, 1, 5, 10, 0) - 30, "2027-01-06"),
    ],
)
def test_apply_live_tick_spot_gold_daily_noops(label, now, tick_ts, last_key):
    _inject_tick("XAUUSD", 3602.0, tick_ts, source="swissquote")
    payload = _payload_1d([_bar(last_key, c=3595.0)])
    info = _info_xau()
    out = chart_data._apply_live_tick(payload, info, now)
    assert out is payload, label


# --------------------------------------------------------------------------- #
# Quote row overlay + quote payload
# --------------------------------------------------------------------------- #
def _quote_row(session_date="2027-01-05", **overrides) -> dict:
    row = {
        "symbol": "XAUUSD",
        "name": "Gold Spot / U.S. Dollar",
        "live": True,
        "exchange": "FX",
        "precision": 2,
        "price": 3600.0,
        "prev_close": 3580.0,
        "change": 20.0,
        "change_pct": 0.5587,
        "volume": 123.0,
        "source": "twelvedata",
        "spark": [3580.0, 3590.0, 3600.0],
        "session_date": session_date,
    }
    row.update(overrides)
    if session_date is None:
        row.pop("session_date", None)
    return row


def test_apply_tick_to_quote_row_spot_gold_same_session():
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote")
    row = _quote_row()
    snapshot = copy.deepcopy(row)
    out = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert row == snapshot
    assert out is not row
    assert out["prev_close"] == 3580.0
    assert out["change"] == 22.5
    assert out["change_pct"] == round(22.5 / 3580.0 * 100.0, 4)
    assert out["spark"] == [3580.0, 3590.0, 3602.5]
    assert out["volume"] == 123.0
    assert out["source"] == "swissquote"
    assert out["tick_source"] == "swissquote"
    assert out["tick_at"] == tick_ts
    assert out["tick_age_seconds"] == 30
    assert out["updated_at"] == tick_ts
    assert out["session_date"] == "2027-01-05"
    assert out["live_tick"] is True
    assert out["delayed"] is False
    assert out["stale"] is False
    assert out["market_closed"] is False

    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote", volume=9.5)
    out2 = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert out2["volume"] == 9.5


def test_apply_tick_to_quote_row_spot_gold_rollover():
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote")
    old_spark = [3500.0 + i for i in range(21)] + [3595.0]
    row = _quote_row(
        session_date="2027-01-04", price=3595.0, prev_close=3585.0, volume=77.0, spark=old_spark
    )
    out = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert out["prev_close"] == 3595.0
    assert out["change"] == 7.5
    assert out["change_pct"] == round(7.5 / 3595.0 * 100.0, 4)
    assert out["session_date"] == "2027-01-05"
    assert out["spark"] == old_spark[1:] + [3602.5]
    assert len(out["spark"]) == 22
    assert out["volume"] == 0.0

    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote", volume=42.0)
    out2 = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert out2["volume"] == 42.0


@pytest.mark.parametrize(
    "label,now,tick_ts,session_date",
    [
        ("saturday", ts(2027, 1, 9, 12, 0), ts(2027, 1, 9, 12, 0) - 30, "2027-01-07"),
        ("sunday before spot session", ts(2027, 1, 10, 17, 30), ts(2027, 1, 10, 17, 30) - 30, "2027-01-08"),
        ("row ahead of current session", ts(2027, 1, 5, 10, 0), ts(2027, 1, 5, 10, 0) - 30, "2027-01-06"),
    ],
)
def test_apply_tick_to_quote_row_spot_gold_noops(label, now, tick_ts, session_date):
    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote")
    row = _quote_row(session_date=session_date)
    out = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert out is row, label


@pytest.mark.parametrize("legacy_value", [None, "", "   "])
def test_apply_tick_to_quote_row_spot_gold_legacy_missing_session_date(legacy_value):
    now = ts(2027, 1, 6, 10, 0)
    tick_ts = now - 30
    _inject_tick("XAUUSD", 3602.5, tick_ts, source="swissquote")
    row = _quote_row(price=3600.0, prev_close=3580.0, spark=[3580.0, 3600.0])
    if legacy_value is None:
        row.pop("session_date", None)
    else:
        row["session_date"] = legacy_value
    before = copy.deepcopy(row)
    out = chart_data._apply_tick_to_quote_row(row, _info_xau(), now)
    assert row == before
    assert out["prev_close"] == 3580.0
    assert out["change"] == 22.5
    assert out["session_date"] == "2027-01-05"
    assert out["spark"] == [3580.0, 3602.5]


def test_fetch_quote_spot_gold_sets_session_date_and_spark(monkeypatch):
    shown = {}

    async def fake_provider_chart(symbol, interval, **kwargs):
        bars = []
        d0 = date(2026, 12, 11)
        for i in range(25):
            d = d0 + timedelta(days=i)
            c = 100.0 + i
            bars.append({
                "time": d.isoformat(),
                "open": c - 0.5,
                "high": c + 0.5,
                "low": c - 1.0,
                "close": c,
                "volume": 5.0,
            })
        return bars, "twelvedata", {}

    async def fake_ensure(payload, info, now=None):
        payload["bars"].append({
            "time": "2027-01-05",
            "open": 124.0,
            "high": 3605.0,
            "low": 3596.0,
            "close": 3602.0,
            "volume": 12.0,
        })
        q = payload["quote"]
        q["price"] = 3602.0
        q["prev_close"] = 124.0
        q["open"] = 124.0
        q["high"] = 3605.0
        q["low"] = 3596.0
        q["volume"] = 12.0
        q["updated_at"] = 1794000000
        payload["live_session_bar"] = True
        shown["payload"] = payload

    monkeypatch.setattr(chart_data, "_provider_chart", fake_provider_chart)
    monkeypatch.setattr(chart_data, "_ensure_current_session_bar", fake_ensure)
    row = asyncio.run(chart_data._fetch_quote("XAUUSD"))
    assert row is not None
    assert row["session_date"] == "2027-01-05"
    assert row["price"] == 3602.0
    assert row["spark"] == [100.0 + i for i in range(4, 25)] + [3602.0]
    assert len(row["spark"]) == 22
    assert row["live"] is True


def test_ws_collect_ticks_suppresses_closed_and_holiday_spot_gold(monkeypatch):
    from app.routers import websocket as websocket_mod

    live_feed.clear_ticks()
    holiday = ts(2027, 1, 1, 5, 50)  # New Year's Day, market closed
    monkeypatch.setattr(websocket_mod.time, "time", lambda: float(holiday))
    live_feed.store_tick("XAUUSD", 3577.63, holiday, "goldapi")
    assert websocket_mod._collect_ticks(["XAUUSD"], {}) == []

    # Daily maintenance break (Mon-Thu 17:00-18:00 ET): also suppressed.
    in_break = ts(2027, 1, 7, 17, 30)
    live_feed.clear_ticks()
    monkeypatch.setattr(websocket_mod.time, "time", lambda: float(in_break))
    live_feed.store_tick("XAUUSD", 3577.63, in_break, "goldapi")
    assert websocket_mod._collect_ticks(["XAUUSD"], {}) == []

    # Open market: the tick is delivered normally.
    open_ts = ts(2027, 1, 7, 10, 0)
    live_feed.clear_ticks()
    monkeypatch.setattr(websocket_mod.time, "time", lambda: float(open_ts))
    live_feed.store_tick("XAUUSD", 3577.63, open_ts, "goldapi")
    out = websocket_mod._collect_ticks(["XAUUSD"], {})
    assert len(out) == 1 and out[0]["price"] == 3577.63
