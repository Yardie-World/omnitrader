import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.services import chart_data, providers

# Captured before the autouse fixture swaps the module attribute for an
# offline stub; tests that exercise the real wrapper call this reference.
_ORIG_FETCH_YAHOO_RAW = chart_data._fetch_yahoo_raw


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post("/api/auth/register", json={"username": "chart_tester", "email": "chart@example.com", "password": "Secret12345"})
    resp = client.post("/api/auth/login", json={"username": "chart_tester", "password": "Secret12345"})
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _clean_chart_cache():
    chart_data.clear_cache()
    yield
    chart_data.clear_cache()


@pytest.fixture(autouse=True)
def _no_live_yahoo_by_default(monkeypatch):
    """Keep the suite offline: tests that exercise Yahoo install their own fake."""
    async def no_yahoo(*args, **kwargs):
        return None

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)


@pytest.fixture(autouse=True)
def _clean_provider_settings(monkeypatch):
    """Isolate provider keys/policy so tests never depend on a developer's .env."""
    settings = get_settings()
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
    }.items():
        monkeypatch.setattr(settings, attr, value)


def _yahoo_payload(timestamps, opens, highs, lows, closes, volumes, meta=None):
    return {
        "chart": {
            "result": [
                {
                    "meta": meta or {},
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [
                            {
                                "open": opens,
                                "high": highs,
                                "low": lows,
                                "close": closes,
                                "volume": volumes,
                            }
                        ]
                    },
                }
            ],
            "error": None,
        }
    }


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
def test_validate_symbol_accepts_catalog_forms():
    assert chart_data.validate_symbol(" aapl ") == "AAPL"
    assert chart_data.validate_symbol("btc/usdt") == "BTC/USDT"
    assert chart_data.validate_symbol("^gspc") == "^GSPC"
    assert chart_data.validate_symbol("gc=f") == "GC=F"
    assert chart_data.validate_symbol("eurusd=x") == "EURUSD=X"


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "../etc/passwd", "AAPL;rm -rf /", "AAPL?x=1", "A" * 25, "AA..BB", "AA\nPL", "AAPL\r\nX", "BTC USDT", "<script>"],
)
def test_validate_symbol_rejects_injection(bad):
    with pytest.raises(ValueError):
        chart_data.validate_symbol(bad)


def test_parse_yahoo_chart_normalizes_and_skips_bad_rows():
    payload = _yahoo_payload(
        timestamps=[300, 100, 200, 400, 100, 500],
        opens=[10.0, 5.0, 6.5, 12.0, 5.5, -1.0],
        highs=[11.0, 6.0, 7.0, 12.5, 6.5, 1.0],
        lows=[9.0, 4.0, 5.0, 11.5, 4.5, 0.5],
        closes=[10.5, 5.5, 6.0, 12.0, 6.0, 1.0],
        volumes=[100, 200, None, 400, 250, 10],
        meta={"symbol": "AAPL", "shortName": "Apple Inc.", "exchangeName": "NMS"},
    )
    bars, meta = chart_data.parse_yahoo_chart(payload)
    assert [b["time"] for b in bars] == [100, 200, 300, 400]
    assert bars[0]["close"] == 6.0  # duplicate timestamp keeps last row
    assert bars[1]["volume"] == 0.0  # missing volume -> 0
    assert meta["shortName"] == "Apple Inc."
    # high/low are clamped to include open/close
    assert all(b["high"] >= max(b["open"], b["close"]) and b["low"] <= min(b["open"], b["close"]) for b in bars)


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"chart": {"result": None}}, {"chart": {"result": []}}, {"chart": {"result": [{}]}},
     {"chart": {"result": [{"timestamp": [], "indicators": {"quote": [{}]}}]}}],
)
def test_parse_yahoo_chart_handles_invalid_payloads(payload):
    assert chart_data.parse_yahoo_chart(payload) is None


def test_yahoo_trailing_quote_bar_is_merged_into_hourly_candle():
    payload = _yahoo_payload(
        timestamps=[1797566400, 1797570000, 1797572644],
        opens=[3696.0, 3691.0, 3705.5],
        highs=[3696.4, 3698.5, 3705.5],
        lows=[3689.4, 3688.3, 3705.5],
        closes=[3692.0, 3693.6, 3705.5],
        volumes=[929, 2333, 0],
        meta={"regularMarketTime": 1797572644, "regularMarketPrice": 3705.5},
    )
    bars, meta = chart_data.parse_yahoo_chart(payload)
    out = chart_data._normalize_yahoo_intraday_tail(bars, meta, "60m")
    assert [b["time"] for b in out] == [1797566400, 1797570000]
    assert out[-1]["time"] == 1797570000  # 05:00 UTC candle, not 05:44:04
    assert out[-1]["open"] == 3691.0
    assert out[-1]["high"] == 3705.5
    assert out[-1]["low"] == 3688.3
    assert out[-1]["close"] == 3705.5
    assert out[-1]["volume"] == 2333


def test_yahoo_quote_bar_at_new_bucket_is_snapped_to_cadence():
    bars = [
        {"time": 1797566400, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0},
        {"time": 1797570005, "open": 101.0, "high": 101.0, "low": 101.0, "close": 101.0, "volume": 0.0},
    ]
    meta = {"regularMarketTime": 1797570005, "regularMarketPrice": 101.0}
    out = chart_data._normalize_yahoo_intraday_tail(bars, meta, "60m")
    assert [b["time"] for b in out] == [1797566400, 1797570000]
    assert out[-1]["close"] == 101.0


def test_yahoo_regular_last_bar_and_daily_series_are_untouched():
    bars = [
        {"time": 1797566400, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0},
        {"time": 1797570000, "open": 100.5, "high": 102.0, "low": 100.0, "close": 101.5, "volume": 25.0},
    ]
    meta = {"regularMarketTime": 1797570004, "regularMarketPrice": 101.5}
    assert chart_data._normalize_yahoo_intraday_tail(bars, meta, "60m") == bars
    flat_quote_only = [
        bars[0],
        {"time": 1797570004, "open": 101.5, "high": 101.5, "low": 101.5, "close": 101.5, "volume": 0.0},
    ]
    assert chart_data._normalize_yahoo_intraday_tail(flat_quote_only, meta, "1d") == flat_quote_only


def test_fetch_yahoo_raw_applies_tail_normalization(monkeypatch):
    monkeypatch.setattr(get_settings(), "ENABLE_LIVE_DATA", True)
    payload = _yahoo_payload(
        timestamps=[1797570000, 1797572644],
        opens=[3691.0, 3694.5],
        highs=[3698.5, 3694.5],
        lows=[3688.3, 3694.5],
        closes=[3693.6, 3694.5],
        volumes=[2333, 0],
        meta={"regularMarketTime": 1797572644, "regularMarketPrice": 3694.5},
    )

    class Resp:
        status_code = 200

        def json(self):
            return payload

    class Client:
        async def get(self, url, params=None):
            return Resp()

    monkeypatch.setattr(chart_data, "_get_yahoo_client", lambda: Client())
    bars, meta = asyncio.run(_ORIG_FETCH_YAHOO_RAW("GC=F", "60m", "6mo"))
    assert len(bars) == 1
    assert bars[0]["time"] == 1797570000
    assert bars[0]["close"] == 3694.5
    assert meta["regularMarketTime"] == 1797572644


def test_resample_bars_aggregates_into_buckets():
    step = 3600
    bars = [
        {"time": 0, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0},
        {"time": 3600, "open": 1.5, "high": 3.0, "low": 1.0, "close": 2.5, "volume": 20.0},
        {"time": 4 * 3600, "open": 2.5, "high": 2.8, "low": 2.0, "close": 2.2, "volume": 5.0},
    ]
    out = chart_data.resample_bars(bars, 4 * step)
    assert len(out) == 2
    assert out[0] == {"time": 0, "open": 1.0, "high": 3.0, "low": 0.5, "close": 2.5, "volume": 30.0}
    assert out[1]["time"] == 4 * step
    assert out[1]["open"] == 2.5 and out[1]["close"] == 2.2


def test_shape_bars_daily_uses_date_strings_and_dedupes():
    bars = [
        {"time": 1704067200, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1},  # 2024-01-01
        {"time": 1704153600, "open": 2, "high": 3, "low": 2, "close": 3, "volume": 1},  # 2024-01-02
        {"time": 1704157200, "open": 3, "high": 4, "low": 3, "close": 4, "volume": 1},  # same UTC date
    ]
    shaped = chart_data._shape_bars(bars, "1d", {})
    assert [b["time"] for b in shaped] == ["2024-01-01", "2024-01-02"]
    assert shaped[1]["close"] == 4
    intraday = chart_data._shape_bars(bars, "1h", {})
    assert [b["time"] for b in intraday] == [1704067200, 1704153600, 1704157200]


def test_synthetic_bars_are_deterministic_and_valid():
    a = chart_data.synthetic_chart_bars("AAPL", "1d", 200, end_ts=1760000000)
    b = chart_data.synthetic_chart_bars("AAPL", "1d", 200, end_ts=1760000000)
    c = chart_data.synthetic_chart_bars("MSFT", "1d", 200, end_ts=1760000000)
    assert a == b
    assert a != c
    assert len(a) == 200
    assert isinstance(a[0]["time"], str) and len(a[0]["time"]) == 10
    assert [x["time"] for x in a] == sorted(x["time"] for x in a)
    for bar in a:
        assert bar["low"] <= min(bar["open"], bar["close"]) <= max(bar["open"], bar["close"]) <= bar["high"]
        assert bar["close"] > 0
    # Mean-reverting around the base price (no runaway drift).
    assert 50 < a[-1]["close"] < 600


def test_synthetic_intraday_timestamps_and_forex_volume():
    bars = chart_data.synthetic_chart_bars("EURUSD", "15m", 120, end_ts=1760000000)
    assert all(isinstance(x["time"], int) for x in bars)
    diffs = {bars[i + 1]["time"] - bars[i]["time"] for i in range(len(bars) - 1)}
    assert diffs == {900}
    assert all(x["volume"] == 0.0 for x in bars)
    assert 0.8 < bars[-1]["close"] < 1.5


def test_last_good_real_series_survives_provider_outage(monkeypatch):
    """A transient provider rate limit must keep the real candles on screen.

    Regression: XAUUSD fell all the way to synthetic bars (price ~2414) after
    a Twelve Data per-minute throttle. The chart should instead serve the last
    genuine series, honestly flagged stale/delayed.
    """
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    now = int(time.time())
    hour = now - (now % 3600)
    hourly = [
        {
            "time": hour - 3600 * (59 - i),
            "open": 3590.0 + i * 0.1,
            "high": 3596.0 + i * 0.1,
            "low": 3588.0 + i * 0.1,
            "close": 3592.0 + i * 0.1,
            "volume": 0.0,
        }
        for i in range(60)
    ]

    async def real_series(symbol, interval):
        return [dict(b) for b in hourly], "twelvedata", {"shortName": "Gold Spot / U.S. Dollar"}

    monkeypatch.setattr(chart_data, "_fetch_series", real_series)
    first = asyncio.run(chart_data.get_chart_ohlcv("XAUUSD", "1h", 30))
    assert first["source"] == "twelvedata" and first["live"] is True
    assert first["quote"]["price"] == pytest.approx(3597.9, abs=0.01)

    async def no_series(symbol, interval):
        return None, "synthetic", {}

    monkeypatch.setattr(chart_data, "_fetch_series", no_series)
    chart_data._CACHE.clear()  # force the next request through the feed chain
    fallback = asyncio.run(chart_data.get_chart_ohlcv("XAUUSD", "1h", 30))
    assert fallback["source"] == "twelvedata" and fallback["live"] is True
    assert fallback["stale"] is True and fallback["delayed"] is True
    assert fallback["fallback"] == "last_good"
    assert fallback["bars"] == first["bars"]
    assert fallback["quote"]["price"] == first["quote"]["price"]


def test_short_stale_provider_slice_does_not_replace_recent_full_last_good(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    now = int(time.time())
    hour = now - (now % 3600)

    def _hourly(count, end_hour, base):
        return [
            {
                "time": end_hour - 3600 * (count - 1 - i),
                "open": base + i * 0.1, "high": base + 6.0 + i * 0.1,
                "low": base - 4.0 + i * 0.1, "close": base + 2.0 + i * 0.1,
                "volume": 0.0,
            }
            for i in range(count)
        ]

    full = _hourly(60, hour, 3590.0)
    short = _hourly(8, hour - 86400, 3600.0)

    async def full_series(symbol, interval):
        return [dict(b) for b in full], "twelvedata", {"shortName": "Gold Spot / U.S. Dollar"}

    monkeypatch.setattr(chart_data, "_fetch_series", full_series)
    first = asyncio.run(chart_data.get_chart_ohlcv("XAUUSD", "1h", 30))
    assert first["source"] == "twelvedata" and len(first["bars"]) == 30

    # Twelvedata is cooling; Massive/Polygon answers with a tiny stale slice.
    async def short_series(symbol, interval):
        return [dict(b) for b in short], "polygon", {"providerName": "polygon"}

    monkeypatch.setattr(chart_data, "_fetch_series", short_series)
    chart_data._CACHE.clear()
    payload = asyncio.run(chart_data.get_chart_ohlcv("XAUUSD", "1h", 30))
    assert payload["source"] == "twelvedata"
    assert payload["fallback"] == "last_good" and payload["delayed"] is True
    assert payload["bars"] == first["bars"]


def test_quote_uses_last_good_row_when_provider_is_cooling(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    daily = _current_bars(30, base=3590.0)

    async def real_td(symbol, interval, asset_class=None, start=None, end=None):
        return [dict(b) for b in daily]

    monkeypatch.setattr(providers, "configured_providers", lambda: ["twelvedata"])
    monkeypatch.setattr(providers, "twelvedata_ohlcv", real_td)
    first = asyncio.run(chart_data._fetch_quote("XAUUSD"))
    assert first["source"] == "twelvedata" and first["live"] is True

    # Provider now answers nothing and the keyed chain is skipped (rate-limited).
    async def no_td(symbol, interval, asset_class=None, start=None, end=None):
        return None

    monkeypatch.setattr(providers, "twelvedata_ohlcv", no_td)
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 60.0 if pid == "twelvedata" else 0.0)
    chart_data._CACHE.clear()
    fallback = asyncio.run(chart_data._fetch_quote("XAUUSD"))
    assert fallback["source"] == "twelvedata" and fallback["live"] is True
    assert fallback["stale"] is True and fallback["delayed"] is True
    assert fallback["price"] == first["price"]


def test_sparse_intraday_provider_slice_is_rejected(monkeypatch):
    """A handful of daily-spaced bars is not an hourly FX series.

    Free Massive/Polygon FX responses can be a single sample bar over a wide
    window; accepting them made a near-empty chart.
    """
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(providers, "configured_providers", lambda: ["polygon"])
    monkeypatch.setattr(providers, "provider_supports", lambda pid, asset_class, symbol: True)
    monkeypatch.setattr(providers, "realtime_providers", lambda: set())
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 0.0)
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})

    now = int(time.time())
    day = now - (now % 86400)
    sparse = [
        {
            "ts": day - 86400 * (20 - i), "date": "",
            "open": 3590.0, "high": 3600.0, "low": 3580.0, "close": 3595.0, "volume": 0.0,
        }
        for i in range(20)
    ]

    async def fake_call(pid, symbol, interval, start, end, info, **kwargs):
        return [dict(b) for b in sparse]

    monkeypatch.setattr(chart_data, "_call_provider", fake_call)
    bars, source, _meta = asyncio.run(chart_data._provider_chart("XAUUSD", "1h"))
    assert bars is None and source == "synthetic"

    hour = now - (now % 3600)
    hourly = [
        {
            "ts": hour - 3600 * (60 - i), "date": "",
            "open": 3590.0, "high": 3600.0, "low": 3580.0, "close": 3595.0, "volume": 0.0,
        }
        for i in range(60)
    ]

    async def fake_hourly(pid, symbol, interval, start, end, info, **kwargs):
        return [dict(b) for b in hourly]

    monkeypatch.setattr(chart_data, "_call_provider", fake_hourly)
    bars, source, _meta = asyncio.run(chart_data._provider_chart("XAUUSD", "1h"))
    assert bars and source == "polygon" and len(bars) == 60


def test_synthetic_fallback_anchors_to_known_real_price(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    bars = chart_data.synthetic_chart_bars("AAPL", "1d", 60, end_ts=1760000000, base_price=341.7)
    assert bars[0]["open"] == pytest.approx(341.7, abs=0.01)
    # Deterministic still holds with an explicit anchor.
    assert bars == chart_data.synthetic_chart_bars("AAPL", "1d", 60, end_ts=1760000000, base_price=341.7)

    async def no_series(symbol, interval):
        return None, "synthetic", {}

    monkeypatch.setattr(chart_data, "_fetch_series", no_series)
    monkeypatch.setattr(chart_data, "_fallback_base_price", lambda sym: 341.7)
    payload = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 3000))
    assert payload["source"] == "synthetic" and payload["live"] is False
    assert payload["bars"][0]["open"] == pytest.approx(341.7, abs=0.01)


def test_yahoo_covers_skips_spot_metals_but_keeps_fx_pairs():
    assert chart_data._yahoo_covers(chart_data.describe("XAUUSD")) is False
    assert chart_data._yahoo_covers(chart_data.describe("XAGUSD")) is False
    assert chart_data._yahoo_covers(chart_data.describe("EURUSD")) is True


# --------------------------------------------------------------------------- #
# Service behaviour
# --------------------------------------------------------------------------- #
def test_ohlcv_synthetic_fallback_when_live_disabled():
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 50))
    assert data["source"] == "synthetic"
    assert data["live"] is False
    assert len(data["bars"]) == 50
    assert isinstance(data["bars"][0]["time"], str)
    assert data["name"] == "Apple Inc."
    assert data["precision"] == 2
    assert data["quote"]["price"] > 0
    assert "change_pct" in data["quote"]


def test_ohlcv_interval_and_limit_validation():
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_chart_ohlcv("AAPL", "2h", 50))
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 5))
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", chart_data.MAX_CHART_BARS + 1))
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_chart_ohlcv("../etc", "1d", 50))


def test_live_yahoo_fetch_interval_mapping_and_quote(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    calls = []

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        calls.append((yahoo_symbol, yinterval, range_))
        base = 1699920000  # aligned to a 4-hour boundary
        step = 3600
        n = 12
        ts = [base + i * step for i in range(n)]
        return chart_data.parse_yahoo_chart(
            _yahoo_payload(
                timestamps=ts,
                opens=[100.0 + i for i in range(n)],
                highs=[101.0 + i for i in range(n)],
                lows=[99.0 + i for i in range(n)],
                closes=[100.5 + i for i in range(n)],
                volumes=[1000.0] * n,
                meta={
                    "shortName": "Apple Inc.", "exchangeName": "NMS", "currency": "USD",
                    "regularMarketPrice": 112.0, "previousClose": 100.0,
                    # Yahoo's chartPreviousClose is the close before the range
                    # start, not the prior session - it must be ignored here.
                    "chartPreviousClose": 50.0,
                },
            )
        )

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)

    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "4h", 100))
    assert calls[0] == ("AAPL", "60m", "2y")
    assert data["source"] == "yahoo" and data["live"] is True
    assert data["exchange"] == "NMS"
    assert data["precision"] == 2
    # 12 hourly bars from a 4h-aligned base -> 3 buckets of 4 hourly bars each.
    assert len(data["bars"]) == 3
    assert all(isinstance(b["time"], int) for b in data["bars"])
    assert all(b["time"] % (4 * 3600) == 0 for b in data["bars"])
    assert data["bars"][0]["volume"] == 4000.0
    assert data["bars"][0]["open"] == 100.0 and data["bars"][0]["close"] == 103.5
    assert data["quote"]["price"] == 112.0
    assert data["quote"]["prev_close"] == 100.0
    assert data["quote"]["change_pct"] == pytest.approx(12.0)

    # Second call is served from cache (no additional upstream fetch).
    smaller = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "4h", 10))
    assert smaller["bars"] == data["bars"]
    assert len(calls) == 1

    # Daily interval maps to 1d/10y and date-string timestamps.
    d = asyncio.run(chart_data.get_chart_ohlcv("MSFT", "1d", 100))
    assert calls[1] == ("MSFT", "1d", "10y")
    assert isinstance(d["bars"][0]["time"], str)

    # Index tickers keep the caret and are URL-safe (no exception path).
    asyncio.run(chart_data.get_chart_ohlcv("^GSPC", "1d", 100))
    assert calls[2] == ("^GSPC", "1d", "10y")


def test_ccxt_fallback_for_crypto_then_synthetic_for_stock(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    async def no_yahoo(*_args, **_kwargs):
        return None

    async def fake_ccxt(symbol, interval, max_bars=1000):
        assert symbol == "BTC/USDT"
        assert interval == "1h"
        base = 1700000000
        return [
            {"time": base + i * 3600, "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i, "volume": 5.0}
            for i in range(30)
        ]

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
    monkeypatch.setattr(chart_data, "_ccxt_chart", fake_ccxt)
    data = asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "1h", 20))
    assert data["source"] == "ccxt" and data["live"] is True
    assert data["precision"] == 2  # BTC price ~ 130 -> 2 decimals
    assert len(data["bars"]) == 20

    stock = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 20))
    assert stock["source"] == "synthetic" and stock["live"] is False


def test_quotes_dedupe_skip_invalid_and_cap(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", False)
    rows = asyncio.run(chart_data.get_quotes(["aapl", "AAPL", "bad;;", "BTC/USDT", "EURUSD"]))
    assert [r["symbol"] for r in rows] == ["AAPL", "BTC/USDT", "EURUSD"]
    for r in rows:
        assert r["price"] > 0
        assert r["source"] == "synthetic" and r["live"] is False
        assert len(r["spark"]) == 22
        assert r["precision"] > 0

    many = [f"SYM{i}" for i in range(chart_data.MAX_QUOTE_SYMBOLS + 15)]
    capped = asyncio.run(chart_data.get_quotes(many))
    assert len(capped) == chart_data.MAX_QUOTE_SYMBOLS
    assert asyncio.run(chart_data.get_quotes(["bad;;", "../x"])) == []


def test_quote_fetches_are_cached(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    calls = []

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        calls.append((yahoo_symbol, yinterval, range_))
        if yahoo_symbol == "FAIL":
            return None
        base = 1700000000
        n = 25
        return chart_data.parse_yahoo_chart(
            _yahoo_payload(
                timestamps=[base + i * 86400 for i in range(n)],
                opens=[100.0] * n, highs=[102.0] * n, lows=[99.0] * n,
                closes=[100.0 + i for i in range(n)], volumes=[10.0] * n,
                # chartPreviousClose (10y-ago close semantics) must be ignored;
                # the previous bar's close (123.0) is the prior session close.
                meta={"shortName": "Live Co", "regularMarketPrice": 130.0, "chartPreviousClose": 80.0, "currency": "USD"},
            )
        )

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    rows = asyncio.run(chart_data.get_quotes(["AAPL", "FAIL"]))
    assert calls[0] == ("AAPL", "1d", "1mo")
    by_symbol = {r["symbol"]: r for r in rows}
    assert by_symbol["AAPL"]["live"] is True
    # AAPL is a curated catalog symbol, so its canonical name wins over the
    # provider's label for consistency across charts, quotes and the picker.
    assert by_symbol["AAPL"]["name"] == "Apple Inc."
    assert by_symbol["AAPL"]["price"] == 130.0
    assert by_symbol["AAPL"]["prev_close"] == 123.0
    assert by_symbol["AAPL"]["change_pct"] == pytest.approx((130.0 - 123.0) / 123.0 * 100, abs=1e-3)
    assert by_symbol["FAIL"]["live"] is False
    asyncio.run(chart_data.get_quotes(["AAPL", "FAIL"]))
    # AAPL cached for 20s; FAIL is synthetic-cached for 60s
    assert len(calls) == 2


def test_crypto_quote_falls_back_to_ccxt_then_synthetic(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    async def no_yahoo(yahoo_symbol, yinterval, range_):
        return None

    async def fake_ccxt(symbol, interval, max_bars=1000):
        if symbol != "BTC/USDT":
            return None
        base = 1700000000
        return [
            {
                "time": base + i * 86400, "open": 100.0 + i, "high": 101.0 + i,
                "low": 99.0 + i, "close": 100.0 + i, "volume": 5.0,
            }
            for i in range(30)
        ]

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
    monkeypatch.setattr(chart_data, "_ccxt_chart", fake_ccxt)
    from app.services import providers

    async def no_binance_daily(*args, **kwargs):
        # Keep this test offline/deterministic: the live-session bar path is
        # exercised separately in test_providers.
        return None

    monkeypatch.setattr(providers, "binance_daily_bar", no_binance_daily)
    rows = asyncio.run(chart_data.get_quotes(["BTC/USDT", "ETH/USDT"]))
    by_symbol = {r["symbol"]: r for r in rows}
    btc = by_symbol["BTC/USDT"]
    assert btc["live"] is True and btc["source"] == "ccxt"
    assert btc["price"] == 129.0
    assert btc["prev_close"] == 128.0
    assert btc["change_pct"] == pytest.approx((129.0 - 128.0) / 128.0 * 100, abs=1e-3)
    assert len(btc["spark"]) == 22
    eth = by_symbol["ETH/USDT"]
    assert eth["live"] is False and eth["source"] == "synthetic"
    assert len(eth["spark"]) == 22


def test_screener_uses_compact_one_year_range(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    seen = []

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        seen.append((yahoo_symbol, yinterval, range_))
        if yahoo_symbol == "FAIL":
            return None
        base = 1700000000
        n = 260
        closes = [100.0 + i * 0.1 for i in range(n)]
        return chart_data.parse_yahoo_chart(
            _yahoo_payload(
                timestamps=[base + i * 86400 for i in range(n)],
                opens=[c - 0.2 for c in closes], highs=[c + 1.0 for c in closes],
                lows=[c - 1.0 for c in closes], closes=closes, volumes=[1000.0] * n,
                meta={"shortName": "Live Co", "regularMarketPrice": closes[-1], "currency": "USD"},
            )
        )

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    result = asyncio.run(chart_data.get_screener("stocks", 3))
    assert seen and all(iv == "1d" and rng == "1y" for _, iv, rng in seen)
    assert len(result["rows"]) == 3
    row = result["rows"][0]
    assert row["live"] is True and row["source"] == "yahoo"
    assert row["sma200"] is not None and row["perf_3m"] is not None and row["rsi"] is not None
    # Individual screener series are cached separately from the full chart payload.
    assert chart_data._cache_get("ohlcv:AAPL:1d") is None
    assert chart_data._cache_get("screener-series:AAPL") is not None


def test_screener_rows_and_validation(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", False)
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_screener("nonsense", 5))
    with pytest.raises(ValueError):
        asyncio.run(chart_data.get_screener("commodities", 0))

    result = asyncio.run(chart_data.get_screener("commodities", 5))
    assert result["category"] == "commodities"
    assert result["label"] == "Commodities"
    assert len(result["rows"]) == 5
    assert result["total"] == len(chart_data.CATALOG_GROUPS["commodities"])
    for row in result["rows"]:
        assert row["price"] > 0
        assert 0.0 <= row["rsi"] <= 100.0
        assert row["trend"] in ("up", "down", "sideways")
        assert row["perf_1w"] is not None and row["perf_1m"] is not None
        assert row["source"] == "synthetic"


def test_previous_close_semantics_for_daily_and_intraday(monkeypatch):
    """chartPreviousClose (range-start close) must never leak into change_pct."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    base_day = 1700006400  # 2023-11-15 00:00 UTC

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        # Two sessions of hourly bars: day1 closes at 200, day2 closes at 210.
        ts = [base_day - 6 * 3600 + i * 3600 for i in range(6)] + [base_day + i * 3600 for i in range(3)]
        closes = [195, 196, 197, 198, 199, 200, 205, 208, 210]
        return chart_data.parse_yahoo_chart(
            _yahoo_payload(
                timestamps=ts,
                opens=[c - 1 for c in closes],
                highs=[c + 1 for c in closes],
                lows=[c - 2 for c in closes],
                closes=closes,
                volumes=[100.0] * len(closes),
                meta={
                    "shortName": "Test Co", "regularMarketPrice": 210.0,
                    "chartPreviousClose": 50.0,  # bogus "start of range" value
                    "currency": "USD",
                },
            )
        )

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    # Intraday without meta.previousClose -> prior UTC session close (200).
    intraday = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1h", 50))
    assert intraday["quote"]["prev_close"] == 200.0
    assert intraday["quote"]["change"] == 10.0
    assert intraday["quote"]["change_pct"] == pytest.approx(5.0)

    chart_data.clear_cache()
    # Daily bars -> previous bar's close (from the shaped daily series).
    daily = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 50))
    assert daily["quote"]["prev_close"] == 200.0
    assert daily["quote"]["change_pct"] == pytest.approx(5.0)


def test_previous_session_close_helper():
    bars = [
        {"time": 1700006400, "close": 10.0},  # 2023-11-15 00:00
        {"time": 1700006400 + 3600, "close": 11.0},
        {"time": 1700092800, "close": 12.0},  # 2023-11-16 00:00
    ]
    assert chart_data._previous_session_close(bars) == 11.0
    assert chart_data._previous_session_close(bars[:2]) is None
    assert chart_data._previous_session_close([{"time": "2024-01-01", "close": 1.0}]) is None
    strings = [{"time": "2024-01-01", "close": 5.0}, {"time": "2024-01-02", "close": 6.0}]
    assert chart_data._previous_session_close(strings) == 5.0


def test_rsi_and_sma_helpers():
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    rsi = chart_data._rsi_last(closes, 14)
    assert 69.0 < rsi < 70.5  # Wilder's classic example ~70.46
    assert chart_data._sma_last([1, 2, 3, 4], 2) == 3.5
    assert chart_data._sma_last([1, 2], 5) is None
    assert chart_data._rsi_last([1, 2, 3], 14) is None
    assert chart_data._pct_change([10, 11, 12], 2) == pytest.approx(20.0)


def test_catalog_metadata_is_consistent():
    catalog = chart_data.get_catalog()
    ids = [c["id"] for c in catalog["categories"]]
    assert ids == ["stocks", "etf", "crypto", "forex", "indices", "commodities"]
    assert [i["value"] for i in catalog["intervals"]] == list(chart_data.CHART_INTERVALS)
    symbols = {s["symbol"]: s for s in catalog["symbols"]}
    assert len(symbols) == len(catalog["symbols"]) > 150
    for sym in ("AAPL", "SPY", "BTC/USDT", "EURUSD", "^GSPC", "GC=F"):
        assert sym in symbols
    assert symbols["^GSPC"]["asset_class"] == "index"
    assert symbols["GC=F"]["category"] == "commodities"
    assert symbols["EURUSD"]["currency"] == "USD"
    assert symbols["EURJPY"]["precision"] == 3
    assert symbols["BTC/USDT"]["category"] == "crypto"
    # describe() on a custom, uncatalogued ticker
    custom = chart_data.describe("nvda")
    assert custom["symbol"] == "NVDA" and custom["category"] == "stocks"
    custom_fx = chart_data.describe("eurjpy")
    assert custom_fx["asset_class"] == "forex" and custom_fx["yahoo"] == "EURJPY=X"
    custom_crypto = chart_data.describe("btcusdt")
    assert custom_crypto["asset_class"] == "crypto" and custom_crypto["yahoo"] == "BTC-USD"


# --------------------------------------------------------------------------- #
# API endpoints
# --------------------------------------------------------------------------- #
def test_chart_endpoints_require_auth(client):
    for path in ("/api/chart/catalog", "/api/chart/ohlcv?symbol=AAPL", "/api/chart/quotes?symbols=AAPL", "/api/chart/screener"):
        assert client.get(path).status_code == 401


def test_chart_catalog_endpoint(client, auth):
    r = client.get("/api/chart/catalog", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert len(body["categories"]) == 6
    assert any(s["symbol"] == "BTC/USDT" for s in body["symbols"])


def test_chart_ohlcv_endpoint(client, auth):
    r = client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "interval": "1d", "limit": 120}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["symbol"] == "AAPL" and body["interval"] == "1d"
    assert len(body["bars"]) == 120
    assert body["source"] == "synthetic" and body["live"] is False
    assert set(body["bars"][0]) == {"time", "open", "high", "low", "close", "volume"}
    assert body["quote"]["price"] > 0

    r = client.get("/api/chart/ohlcv", params={"symbol": "BTC/USDT", "interval": "15m", "limit": 80}, headers=auth)
    assert r.status_code == 200
    assert all(isinstance(b["time"], int) for b in r.json()["bars"])

    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL;DROP", "interval": "1d"}, headers=auth).status_code == 400
    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "interval": "3h"}, headers=auth).status_code == 400
    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "interval": "1d", "limit": 5000}, headers=auth).status_code == 422
    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "interval": "1d", "limit": 2}, headers=auth).status_code == 422


def test_chart_quotes_endpoint(client, auth):
    r = client.get("/api/chart/quotes", params={"symbols": "AAPL,MSFT,BAD;;,AAPL"}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert [q["symbol"] for q in body["quotes"]] == ["AAPL", "MSFT"]
    assert body["requested"] == 4 and body["returned"] == 2
    for q in body["quotes"]:
        assert q["price"] > 0 and len(q["spark"]) == 22 and q["name"]
    assert client.get("/api/chart/quotes", params={"symbols": "BAD;;,../x"}, headers=auth).status_code == 400
    assert client.get("/api/chart/quotes", headers=auth).status_code == 422


def test_chart_screener_endpoint(client, auth):
    r = client.get("/api/chart/screener", params={"category": "etf", "limit": 6}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "etf" and len(body["rows"]) == 6
    assert all("rsi" in row and "trend" in row for row in body["rows"])
    assert client.get("/api/chart/screener", params={"category": "nope"}, headers=auth).status_code == 400


def test_chart_routes_not_shadowed_by_spa(client, auth):
    # Unknown API paths still return JSON 404 even though the SPA is mounted at "/".
    r = client.get("/api/chart/does-not-exist", headers=auth)
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


# --------------------------------------------------------------------------- #
# Global data-feed chain (keyed providers, multi-exchange CCXT, /sources)
# --------------------------------------------------------------------------- #
def _provider_bars(n: int = 300, start: float = 1700000000.0) -> list:
    """Provider-shaped (date/ts) ascending daily bars."""
    out = []
    for i in range(n):
        close = 100.0 + i * 0.5
        out.append({
            "date": "2024-01-01",
            "ts": int(start + i * 86400),
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": 1000.0,
        })
    return out


def test_keyed_provider_outranks_keyless_yahoo(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "test-key")
    from app.services import providers

    async def fake_polygon(symbol, start, end, interval):
        assert interval == "1d"
        # Full, current series so the keyed provider covers the 10y lookback.
        return _provider_bars(3200, start=time.time() - 3199 * 86400)

    async def yahoo_should_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not be used when a keyed provider answers")

    monkeypatch.setattr(providers, "polygon_ohlcv", fake_polygon)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", yahoo_should_not_run)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert data["source"] == "polygon" and data["live"] is True
    assert data["exchange"] == "POLYGON"
    assert len(data["bars"]) == 100
    assert isinstance(data["bars"][0]["time"], str)
    # provider bars are real data, so the quote's prev close is the prior bar
    assert data["quote"]["prev_close"] == round(100.0 + 3199 * 0.5 - 0.5, data["precision"])
    assert data["quote"]["price"] == round(100.0 + 3199 * 0.5, data["precision"])


def test_provider_failure_falls_through_to_yahoo(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "test-key")
    from app.services import providers

    async def broken_polygon(symbol, start, end, interval):
        return None

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        return chart_data.parse_yahoo_chart(_yahoo_payload(
            timestamps=[1700000000 + i * 86400 for i in range(60)],
            opens=[10.0] * 60, highs=[11.0] * 60, lows=[9.0] * 60,
            closes=[10.0 + i * 0.1 for i in range(60)], volumes=[5.0] * 60,
            meta={"shortName": "Yahoo Co", "exchangeName": "NMS"},
        ))

    monkeypatch.setattr(providers, "polygon_ohlcv", broken_polygon)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 50))
    assert data["source"] == "yahoo" and data["live"] is True
    assert data["exchange"] == "NMS"


def test_ccxt_tries_each_exchange_and_labels_the_winner(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    class FakeExchange:
        def __init__(self, name, fail):
            self.name = name
            self.fail = fail

        async def fetch_ohlcv(self, sym, timeframe="1d", since=None, limit=1000):
            if self.fail:
                raise RuntimeError(f"{self.name} unreachable")
            return [[1700000000000 + i * 86400000, 100 + i, 101 + i, 99 + i, 100 + i, 7] for i in range(40)]

    def fake_exchange(exchange_id):
        return FakeExchange(exchange_id, fail=(exchange_id != "kraken"))

    async def no_yahoo(yahoo_symbol, yinterval, range_):
        return None

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
    monkeypatch.setattr(chart_data, "_get_ccxt_exchange", fake_exchange)
    data = asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "1d", 30))
    assert data["source"] == "ccxt" and data["live"] is True
    assert data["exchange"] == "KRAKEN"
    assert len(data["bars"]) == 30
    assert data["bars"][-1]["time"] == "2023-11-28" or isinstance(data["bars"][-1]["time"], str)


def test_sources_endpoint_lists_the_whole_global_chain(client, auth, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    r = client.get("/api/chart/sources", headers=auth)
    assert r.status_code == 200
    body = r.json()
    ids = {s["id"] for s in body["sources"]}
    assert {
        "polygon", "twelvedata", "alpaca", "tiingo", "alphavantage", "finnhub",
        "yahoo", "ccxt", "synthetic",
    } <= ids
    by_id = {s["id"]: s for s in body["sources"]}
    assert by_id["polygon"]["configured"] is True and by_id["polygon"]["enabled"] is True
    assert by_id["polygon"]["official"] is True and by_id["polygon"]["policy_blocked"] is False
    assert by_id["twelvedata"]["configured"] is False and by_id["twelvedata"]["enabled"] is False
    assert by_id["twelvedata"]["official"] is True and by_id["twelvedata"]["policy_blocked"] is False
    # Alpaca needs BOTH the key id and the secret.
    assert by_id["alpaca"]["configured"] is False and by_id["alpaca"]["official"] is True
    assert by_id["tiingo"]["enabled"] is False
    # Yahoo is keyless and enabled under the default balanced policy, but is
    # explicitly flagged as unofficial.
    assert by_id["yahoo"]["official"] is False
    assert by_id["yahoo"]["policy_blocked"] is False
    assert by_id["yahoo"]["enabled"] is True
    assert by_id["ccxt"]["official"] is True and by_id["ccxt"]["policy_blocked"] is False
    # The simulator is always listed, always flagged as a fallback, never live.
    assert by_id["synthetic"]["kind"] == "fallback"
    assert by_id["synthetic"]["official"] is False
    assert body["configured_keyed"] == ["polygon"]
    assert body["feed_policy"] == "balanced"
    assert body["order"] == "keyed providers -> yahoo -> ccxt -> synthetic"
    assert "crypto" in body["asset_classes"] and "stock" in body["asset_classes"]


def test_sources_endpoint_official_policy_blocks_yahoo(client, auth, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    r = client.get("/api/chart/sources", headers=auth)
    assert r.status_code == 200
    body = r.json()
    by_id = {s["id"]: s for s in body["sources"]}
    assert body["feed_policy"] == "official"
    assert body["order"] == "keyed providers -> ccxt -> synthetic"
    assert body["configured_keyed"] == ["twelvedata", "alpaca"]
    yahoo = by_id["yahoo"]
    assert yahoo["official"] is False
    assert yahoo["policy_blocked"] is True
    assert yahoo["enabled"] is False
    assert "DATA_FEED_POLICY=official" in yahoo["note"]
    assert by_id["twelvedata"]["official"] is True and by_id["twelvedata"]["enabled"] is True
    assert by_id["alpaca"]["official"] is True and by_id["alpaca"]["configured"] is True
    assert by_id["alpaca"]["enabled"] is True
    assert by_id["ccxt"]["official"] is True and by_id["ccxt"]["enabled"] is True
    assert by_id["synthetic"]["official"] is False and by_id["synthetic"]["enabled"] is True


def test_four_hour_chart_asks_providers_for_hourly_bars(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "test-key")
    from app.services import providers

    seen = {}

    async def fake_polygon(symbol, start, end, interval):
        seen["interval"] = interval
        # hourly bars so the 4H resample has something to aggregate
        base = 1700000000
        rows = []
        for i in range(240):
            close = 100.0 + i * 0.05
            rows.append({
                "date": "2024-01-01", "ts": base + i * 3600,
                "open": close - 0.1, "high": close + 0.2, "low": close - 0.2,
                "close": close, "volume": 10.0,
            })
        return rows

    monkeypatch.setattr(providers, "polygon_ohlcv", fake_polygon)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "4h", 50))
    assert seen["interval"] == "1h"
    assert data["source"] == "polygon" and data["live"] is True
    assert all(isinstance(b["time"], int) for b in data["bars"])
    assert len(data["bars"]) == 50


def test_keyed_provider_priority_polygon_then_twelvedata(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    order = []

    async def failing_polygon(symbol, start, end, interval):
        order.append("polygon")
        return None

    async def answering_td(symbol, interval, asset_class=None):
        order.append("twelvedata")
        return _provider_bars(320)

    monkeypatch.setattr(providers, "polygon_ohlcv", failing_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", answering_td)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert order == ["polygon", "twelvedata"]
    assert data["source"] == "twelvedata" and data["live"] is True
    assert data["exchange"] == "TWELVEDATA"


def test_truncated_primary_feed_yields_to_provider_with_longer_history(monkeypatch):
    """A 2-year free-plan slice must not hide a later provider's 10-year history."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    order = []
    now = time.time()

    async def short_polygon(symbol, start, end, interval):
        order.append("polygon")
        return _provider_bars(501, start=now - 730 * 86400)

    async def full_twelvedata(symbol, interval, asset_class=None):
        order.append("twelvedata")
        return _provider_bars(4500, start=now - 4500 * 86400)

    monkeypatch.setattr(providers, "polygon_ohlcv", short_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", full_twelvedata)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert order == ["polygon", "twelvedata"]
    assert data["source"] == "twelvedata" and data["live"] is True
    assert data["exchange"] == "TWELVEDATA"


def test_stale_primary_feed_yields_to_current_later_provider(monkeypatch):
    """An old paginated first page must not be preferred over a current series."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    order = []
    now = time.time()

    async def stale_polygon(symbol, start, end, interval):
        order.append("polygon")
        return _provider_bars(120, start=now - 1000 * 86400)

    async def current_twelvedata(symbol, interval, asset_class=None):
        order.append("twelvedata")
        return _provider_bars(4500, start=now - 4500 * 86400)

    monkeypatch.setattr(providers, "polygon_ohlcv", stale_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", current_twelvedata)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert order == ["polygon", "twelvedata"]
    assert data["source"] == "twelvedata" and data["live"] is True


def test_truncated_primary_feed_kept_when_no_later_provider_answers(monkeypatch):
    """The short slice is real data: keep it rather than dropping to synthetic."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    order = []
    now = time.time()

    async def short_polygon(symbol, start, end, interval):
        order.append("polygon")
        return _provider_bars(501, start=now - 500 * 86400)

    async def missing_td(symbol, interval, asset_class=None):
        order.append("twelvedata")
        return None

    monkeypatch.setattr(providers, "polygon_ohlcv", short_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", missing_td)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert order == ["polygon", "twelvedata"]
    assert data["source"] == "polygon" and data["live"] is True
    assert data["exchange"] == "POLYGON"
    assert len(data["bars"]) == 100


def test_keyed_forex_feed_beats_full_history_yahoo(monkeypatch):
    """A current keyed slice wins outright over a longer keyless Yahoo series."""
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    from app.services import providers

    now = time.time()

    async def short_polygon(symbol, start, end, interval):
        assert symbol == "XAUUSD"
        # ~1.6y of current bars ending today: real, but shorter than Yahoo's 10y.
        return _provider_bars(600, start=now - 599 * 86400)

    async def yahoo_should_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not be used when a keyed feed answers")

    monkeypatch.setattr(providers, "polygon_ohlcv", short_polygon)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", yahoo_should_not_run)

    data = asyncio.run(chart_data.get_chart_ohlcv("XAUUSD", "1d", 100))
    assert data["source"] == "polygon" and data["live"] is True
    assert data["exchange"] == "POLYGON"
    assert data["name"] == "Gold Spot / U.S. Dollar"


def test_twelvedata_routes_by_asset_class_and_labels(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    calls = []

    async def fake_td(symbol, interval, asset_class=None):
        calls.append((symbol, interval, asset_class))
        return _provider_bars(320)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)

    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert data["source"] == "twelvedata" and data["live"] is True
    assert data["exchange"] == "TWELVEDATA"
    assert calls[-1] == ("AAPL", "1d", "stock")

    intl = asyncio.run(chart_data.get_chart_ohlcv("0700.HK", "1d", 50))
    assert intl["source"] == "twelvedata" and intl["live"] is True
    assert calls[-1] == ("0700.HK", "1d", "stock")

    fx = asyncio.run(chart_data.get_chart_ohlcv("EURUSD=X", "1d", 50))
    assert fx["source"] == "twelvedata" and fx["exchange"] == "TWELVEDATA"
    assert calls[-1] == ("EURUSD=X", "1d", "forex")


def test_alpaca_provider_routes_and_labels(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    from app.services import providers

    seen = {}

    async def fake_alpaca(symbol, start, end, interval):
        seen.update(symbol=symbol, start=start, end=end, interval=interval)
        return _provider_bars(320)

    monkeypatch.setattr(providers, "alpaca_ohlcv", fake_alpaca)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert data["source"] == "alpaca" and data["live"] is True
    assert data["exchange"] == "ALPACA"
    assert seen["symbol"] == "AAPL" and seen["interval"] == "1d"
    assert len(seen["start"]) == 10 and len(seen["end"]) == 10


def test_official_policy_skips_yahoo_for_chart_quote_and_screener(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")

    async def yahoo_should_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not be called under DATA_FEED_POLICY=official")

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", yahoo_should_not_run)

    chart = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert chart["source"] == "synthetic" and chart["live"] is False
    assert chart["exchange"] == "SYNTHETIC"

    quote = asyncio.run(chart_data._fetch_quote("MSFT"))
    assert quote is not None and quote["source"] == "synthetic" and quote["live"] is False

    payload = asyncio.run(chart_data._get_screener_payload("NVDA"))
    assert payload["source"] == "synthetic" and payload["live"] is False

    # A configured official provider still answers under the official policy.
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    async def fake_td(symbol, interval, asset_class=None):
        return _provider_bars(320)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    live = asyncio.run(chart_data.get_chart_ohlcv("MSFT", "1d", 100))
    assert live["source"] == "twelvedata" and live["live"] is True


def test_official_policy_keeps_ccxt_for_crypto(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")

    class FakeExchange:
        def __init__(self, name, fail):
            self.name = name
            self.fail = fail

        async def fetch_ohlcv(self, sym, timeframe="1d", since=None, limit=1000):
            if self.fail:
                raise RuntimeError(f"{self.name} unreachable")
            return [[1700000000000 + i * 86400000, 100 + i, 101 + i, 99 + i, 100 + i, 7] for i in range(40)]

    def fake_exchange(exchange_id):
        return FakeExchange(exchange_id, fail=(exchange_id != "kraken"))

    async def yahoo_should_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not be called under DATA_FEED_POLICY=official")

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", yahoo_should_not_run)
    monkeypatch.setattr(chart_data, "_get_ccxt_exchange", fake_exchange)
    data = asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "1d", 30))
    assert data["source"] == "ccxt" and data["live"] is True
    assert data["exchange"] == "KRAKEN"
    assert len(data["bars"]) == 30


def test_balanced_policy_keeps_yahoo_as_keyless_default(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    assert settings.feed_policy == "balanced"

    async def fake_yahoo(yahoo_symbol, yinterval, range_):
        return chart_data.parse_yahoo_chart(_yahoo_payload(
            timestamps=[1700000000 + i * 86400 for i in range(60)],
            opens=[10.0] * 60, highs=[11.0] * 60, lows=[9.0] * 60,
            closes=[10.0 + i * 0.1 for i in range(60)], volumes=[5.0] * 60,
            meta={"shortName": "Yahoo Co", "exchangeName": "NMS"},
        ))

    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", fake_yahoo)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 50))
    assert data["source"] == "yahoo" and data["live"] is True
    assert data["exchange"] == "NMS"


def test_global_symbol_search_merges_providers_and_remembers_names(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "FINNHUB_API_KEY", "fh-test")

    async def fake_polygon_search(q, limit=20):
        return [{
            "ticker": "SAP", "name": "SAP SE Sponsored ADR", "type": "ADRC",
            "primary_exchange": "XNYS", "currency_name": "usd",
        }]

    async def fake_td_search(q, limit=20):
        return [{
            "symbol": "SAP", "instrument_name": "SAP SE", "exchange": "XETR",
            "mic_code": "XETR", "instrument_type": "Common Stock",
            "country": "Germany", "currency": "EUR",
        }]

    async def fake_finnhub_search(q, limit=20):
        return []

    async def fake_yahoo_search(q, limit=20):
        return [{"symbol": "SAP.DE", "shortname": "SAP SE", "quoteType": "EQUITY", "exchDisp": "XETRA"}]

    async def no_reference(*args, **kwargs):
        return None

    monkeypatch.setattr(providers, "polygon_search", fake_polygon_search)
    monkeypatch.setattr(providers, "twelvedata_search", fake_td_search)
    monkeypatch.setattr(providers, "finnhub_search", fake_finnhub_search)
    monkeypatch.setattr(providers, "twelvedata_reference", no_reference)
    monkeypatch.setattr(chart_data, "_yahoo_symbol_search", fake_yahoo_search)

    body = asyncio.run(chart_data.search_symbols("SAP", "all", 50))
    symbols = {row["symbol"] for row in body["results"]}
    assert {"SAP", "SAP.DE"} <= symbols
    assert {"twelvedata", "yahoo"} <= set(body["sources"])
    info = chart_data.describe("SAP.DE")
    assert info["name"] == "SAP SE" and info["category"] == "stocks"
    assert info["asset_class"] == "stock" and info["currency"] == "EUR"


def test_symbol_search_aliases_metal_pairs_and_classifies_forex(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", False)
    from app.services import market_data

    assert market_data.MarketDataService.classify("XAUUSD") == "forex"
    assert market_data.MarketDataService.classify("XAU/USD") == "forex"

    body = asyncio.run(chart_data.search_symbols("XAU/USD", "all", 10))
    assert body["results"][0]["symbol"] == "XAUUSD"
    assert body["results"][0]["category"] == "forex"
    assert "Gold" in body["results"][0]["name"]

    row = chart_data._normalize_td_row({
        "symbol": "XAU/USD", "instrument_type": "Physical Currency",
        "exchange": "PHYSICAL CURRENCY", "currency_base": "Gold",
        "currency_quote": "US Dollar",
    })
    assert row and row["symbol"] == "XAUUSD" and row["category"] == "forex"
    assert chart_data._normalize_td_row(
        {"symbol": "XAU/USD", "exchange": "BINANCE"}, forced_category="crypto"
    ) is None


def test_global_symbol_search_browses_beyond_the_curated_catalog(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")

    async def fake_reference(kind, outputsize=1000, country=None, exchange=None):
        assert kind == "stocks" and country == "United States"
        return {
            "rows": [{
                "symbol": "SAP", "name": "SAP SE", "exchange": "XETR",
                "mic_code": "XETR", "country": "Germany", "currency": "EUR",
            }],
            "count": 20514,
        }

    monkeypatch.setattr(providers, "twelvedata_reference", fake_reference)
    body = asyncio.run(chart_data.search_symbols("", "stocks", 100))
    symbols = {row["symbol"] for row in body["results"]}
    assert "AAPL" in symbols and "SAP.DE" in symbols
    assert body["total"] >= 20514
    assert "twelvedata" in body["sources"]


def test_ccxt_chart_paginates_for_multi_year_crypto_history(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")
    now = int(time.time())

    class PagedExchange:
        def __init__(self):
            self.calls = 0

        async def fetch_ohlcv(self, sym, timeframe="1d", since=None, limit=1000):
            self.calls += 1
            start = int(since if since is not None else (now - 1000) * 1000)
            step = 86400000
            rows = []
            t = start
            while len(rows) < limit and t <= now * 1000:
                rows.append([t, 100.0, 101.0, 99.0, 100.5, 7.0])
                t += step
            return rows

    exchange = PagedExchange()

    def fake_exchange(exchange_id):
        return exchange if exchange_id == "kraken" else None

    async def no_yahoo(*args, **kwargs):
        return None

    monkeypatch.setattr(chart_data, "_get_ccxt_exchange", fake_exchange)
    monkeypatch.setattr(chart_data, "_fetch_yahoo_raw", no_yahoo)
    data = asyncio.run(chart_data.get_chart_ohlcv("BTC/USDT", "1d", 3000))
    assert data["source"] == "ccxt" and data["exchange"] == "KRAKEN"
    assert len(data["bars"]) == 3000
    assert exchange.calls >= 3
    today = datetime.now(timezone.utc).date()
    assert data["bars"][0]["time"] < (today - timedelta(days=2500)).isoformat()
    assert data["bars"][-1]["time"] >= (today - timedelta(days=3)).isoformat()


# --------------------------------------------------------------------------- #
# Quote/screener provider path: bounded windows, short-circuit, single-flight
# --------------------------------------------------------------------------- #
def _current_bars(n: int = 30, base: float = 100.0) -> list:
    """Provider daily bars whose last bar is today (UTC), so freshness passes."""
    today = datetime.now(timezone.utc).date()
    out = []
    for i in range(n):
        day = today - timedelta(days=n - 1 - i)
        close = base + i * 0.5
        ts = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
        out.append({
            "date": day.isoformat(), "ts": ts,
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": 1000.0,
        })
    return out


def _stale_bars(n: int = 30, base: float = 100.0) -> list:
    """Provider daily bars whose last bar is *yesterday* — a delayed/EOD feed
    that has not printed today's bar yet, so the quote would be stale."""
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    out = []
    for i in range(n):
        day = yesterday - timedelta(days=n - 1 - i)
        close = base + i * 0.5
        ts = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
        out.append({
            "date": day.isoformat(), "ts": ts,
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": 1000.0,
        })
    return out


def _window_span_days(start: str, end: str) -> int:
    return (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days


def test_quote_short_circuits_on_realtime_provider_with_bounded_window(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    monkeypatch.setattr(settings, "TIINGO_TOKEN", "tiingo-test")
    monkeypatch.setattr(settings, "ALPHAVANTAGE_KEY", "av-test")
    from app.services import providers

    calls = []
    seen = {}

    async def current_polygon(symbol, start, end, interval):
        calls.append("polygon")
        return _current_bars(30, base=90.0)

    async def fast_twelvedata(symbol, interval, asset_class=None, start=None, end=None):
        calls.append("twelvedata")
        return _current_bars(40, base=100.0)

    async def slow_alpaca(symbol, start, end, interval):
        calls.append("alpaca")
        seen["start"], seen["end"] = start, end
        await asyncio.sleep(0.2)
        return _current_bars(40, base=200.0)

    async def unused_tiingo(*args, **kwargs):
        calls.append("tiingo")
        return _current_bars(30)

    async def unused_av(*args, **kwargs):
        calls.append("alphavantage")
        return _current_bars(30)

    monkeypatch.setattr(providers, "polygon_ohlcv", current_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fast_twelvedata)
    monkeypatch.setattr(providers, "alpaca_ohlcv", slow_alpaca)
    monkeypatch.setattr(providers, "tiingo_ohlcv", unused_tiingo)
    monkeypatch.setattr(providers, "alpha_vantage_ohlcv", unused_av)

    started = time.perf_counter()
    quote = asyncio.run(chart_data._fetch_quote("AAPL"))
    elapsed = time.perf_counter() - started

    assert quote["source"] == "alpaca" and quote["live"] is True
    assert quote["price"] == round(200.0 + 39 * 0.5, 2)
    # US stock/ETF quotes go to Alpaca first. The free-tier Twelve Data key is
    # not even contacted (its 8 credits/minute are reserved for charts such as
    # XAUUSD that Alpaca cannot serve), and delayed providers are never reached.
    assert calls == ["alpaca"]
    assert elapsed < 0.5
    # Bounded quote window (~80 calendar days incl. the 10-day padding), never 10y.
    span = _window_span_days(seen["start"], seen["end"])
    assert chart_data.QUOTE_LOOKBACK_DAYS <= span <= chart_data.QUOTE_LOOKBACK_DAYS + 20


def test_chart_path_skips_twelvedata_for_alpaca_covered_stocks(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(providers, "configured_providers", lambda: ["polygon", "twelvedata", "alpaca"])
    monkeypatch.setattr(
        providers,
        "provider_supports",
        lambda pid, asset_class, symbol: not (pid == "alpaca" and symbol != "AAPL"),
    )
    monkeypatch.setattr(providers, "realtime_providers", lambda: {"twelvedata", "alpaca"})
    monkeypatch.setattr(providers, "rate_limit_remaining", lambda pid: 0.0)
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})
    calls = []

    async def fake_call(pid, symbol, interval, start, end, info, **kwargs):
        calls.append(pid)
        return _current_bars(30, base=100.0 if pid == "alpaca" else 200.0)

    monkeypatch.setattr(chart_data, "_call_provider", fake_call)

    bars, source, _meta = asyncio.run(
        chart_data._provider_chart("AAPL", "1d", lookback_days=370)
    )
    assert bars and source == "alpaca"
    assert "twelvedata" not in calls  # Alpaca covers US stocks; keep TD credits for FX

    # A symbol Alpaca cannot serve (international listing) still tries Twelve Data.
    calls.clear()
    bars, source, _meta = asyncio.run(
        chart_data._provider_chart("0700.HK", "1d", lookback_days=370)
    )
    assert bars and source == "twelvedata"
    assert "twelvedata" in calls


def test_quote_falls_back_to_twelvedata_when_alpaca_has_no_data(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    from app.services import providers

    calls = []

    async def no_alpaca(symbol, start, end, interval):
        calls.append("alpaca")
        return None

    async def real_td(symbol, interval, asset_class=None, start=None, end=None):
        calls.append("twelvedata")
        return _current_bars(40, base=123.0)

    monkeypatch.setattr(providers, "alpaca_ohlcv", no_alpaca)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", real_td)
    quote = asyncio.run(chart_data._fetch_quote("AAPL"))
    assert calls == ["alpaca", "twelvedata"]
    assert quote["source"] == "twelvedata" and quote["live"] is True


def test_quote_falls_back_to_delayed_provider_when_realtime_returns_nothing(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    calls = []

    async def no_td(symbol, interval, asset_class=None, start=None, end=None):
        calls.append("twelvedata")
        return None

    async def current_polygon(symbol, start, end, interval):
        calls.append("polygon")
        return _current_bars(35, base=50.0)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", no_td)
    monkeypatch.setattr(providers, "polygon_ohlcv", current_polygon)
    quote = asyncio.run(chart_data._fetch_quote("MSFT"))
    assert calls == ["twelvedata", "polygon"]
    assert quote["source"] == "polygon" and quote["live"] is True


def test_quote_asks_alpha_vantage_for_compact_window(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "ALPHAVANTAGE_KEY", "av-test")
    from app.services import providers

    seen = {}

    async def fake_av(symbol, interval="1d", compact=False):
        seen.update(symbol=symbol, interval=interval, compact=compact)
        return _current_bars(30, base=200.0)

    monkeypatch.setattr(providers, "alpha_vantage_ohlcv", fake_av)
    quote = asyncio.run(chart_data._fetch_quote("NVDA"))
    assert seen == {"symbol": "NVDA", "interval": "1d", "compact": True}
    assert quote["source"] == "alphavantage" and quote["live"] is True


def test_screener_keyed_window_is_one_year_and_keeps_sma200(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    seen = []

    async def fake_td(symbol, interval, asset_class=None, start=None, end=None):
        seen.append((symbol, start, end))
        return _current_bars(255, base=100.0)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    payload = asyncio.run(chart_data._get_screener_payload("AAPL"))
    assert payload["source"] == "twelvedata" and len(payload["bars"]) == 255
    row = chart_data._screener_row(payload)
    assert row["sma200"] is not None and row["perf_3m"] is not None and row["rsi"] is not None
    assert len(seen) == 1
    sym, start, end = seen[0]
    assert sym == "AAPL" and start and end
    span = _window_span_days(start, end)
    assert chart_data.SCREENER_LOOKBACK_DAYS <= span <= chart_data.SCREENER_LOOKBACK_DAYS + 20


def test_quote_fetch_is_single_flight(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    calls = []

    async def slow_td(symbol, interval, asset_class=None, start=None, end=None):
        calls.append(symbol)
        await asyncio.sleep(0.05)
        return _current_bars(30, base=100.0)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", slow_td)

    async def run():
        return await asyncio.gather(*(chart_data._fetch_quote("AAPL") for _ in range(4)))

    rows = asyncio.run(run())
    assert len(calls) == 1
    assert all(r["symbol"] == "AAPL" and r["price"] == rows[0]["price"] for r in rows)


def test_quote_skips_keyed_providers_for_index_and_commodity(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    monkeypatch.setattr(settings, "TIINGO_TOKEN", "tiingo-test")
    monkeypatch.setattr(settings, "ALPHAVANTAGE_KEY", "av-test")
    from app.services import providers

    async def keyed_should_not_run(*args, **kwargs):
        raise AssertionError("keyed provider must be skipped for indices/futures")

    for name in ("polygon_ohlcv", "twelvedata_ohlcv", "alpaca_ohlcv", "tiingo_ohlcv", "alpha_vantage_ohlcv"):
        monkeypatch.setattr(providers, name, keyed_should_not_run)

    index_quote = asyncio.run(chart_data._fetch_quote("^GSPC"))
    future_quote = asyncio.run(chart_data._fetch_quote("GC=F"))
    assert index_quote["source"] == "synthetic" and index_quote["live"] is False
    assert future_quote["source"] == "synthetic" and future_quote["live"] is False


def test_quote_skips_rate_limited_realtime_provider(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    from app.services import providers

    calls = []

    async def td_should_be_skipped(*args, **kwargs):
        raise AssertionError("rate-limited provider must be skipped")

    async def fake_alpaca(symbol, start, end, interval):
        calls.append(symbol)
        return _current_bars(30, base=150.0)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", td_should_be_skipped)
    monkeypatch.setattr(providers, "alpaca_ohlcv", fake_alpaca)
    providers._note_rate_limit("twelvedata")
    quote = asyncio.run(chart_data._fetch_quote("AAPL"))
    assert quote["source"] == "alpaca" and quote["live"] is True
    assert calls == ["AAPL"]


def test_chart_path_still_queries_all_keyed_providers_with_full_history(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    calls = []
    now = time.time()

    async def current_polygon(symbol, start, end, interval):
        calls.append("polygon")
        return _provider_bars(3200, start=now - 3199 * 86400)

    async def current_td(symbol, interval, asset_class=None):
        # Charts keep the unbounded full-history call shape (no start/end kwargs).
        calls.append("twelvedata")
        return _provider_bars(3200, start=now - 3199 * 86400)

    monkeypatch.setattr(providers, "polygon_ohlcv", current_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", current_td)
    data = asyncio.run(chart_data.get_chart_ohlcv("AAPL", "1d", 100))
    assert set(calls) == {"polygon", "twelvedata"}
    assert data["source"] == "twelvedata" and data["live"] is True


def test_screener_short_circuits_on_realtime_with_enough_bars(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp-key")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "alp-secret")
    monkeypatch.setattr(settings, "TIINGO_TOKEN", "tiingo-test")
    from app.services import providers

    calls = []

    async def short_td(symbol, interval, asset_class=None, start=None, end=None):
        calls.append("twelvedata")
        return _current_bars(120, base=50.0)  # current but < SMA200 bars

    async def good_alpaca(symbol, start, end, interval):
        calls.append("alpaca")
        await asyncio.sleep(0.03)
        return _current_bars(255, base=100.0)

    async def no_polygon(*args, **kwargs):
        calls.append("polygon")
        return _current_bars(260, base=10.0)

    async def no_tiingo(*args, **kwargs):
        calls.append("tiingo")
        return _current_bars(260, base=10.0)

    async def no_av(*args, **kwargs):
        calls.append("alphavantage")
        return _current_bars(260, base=10.0)

    monkeypatch.setattr(providers, "twelvedata_ohlcv", short_td)
    monkeypatch.setattr(providers, "alpaca_ohlcv", good_alpaca)
    monkeypatch.setattr(providers, "polygon_ohlcv", no_polygon)
    monkeypatch.setattr(providers, "tiingo_ohlcv", no_tiingo)
    monkeypatch.setattr(providers, "alpha_vantage_ohlcv", no_av)

    payload = asyncio.run(chart_data._get_screener_payload("AAPL"))
    assert payload["source"] == "alpaca" and len(payload["bars"]) == 255
    assert "polygon" not in calls and "tiingo" not in calls and "alphavantage" not in calls
    row = chart_data._screener_row(payload)
    assert row["sma200"] is not None and row["perf_3m"] is not None


def test_screener_falls_back_to_delayed_when_realtime_history_too_short(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk-test")
    from app.services import providers

    calls = []

    async def short_td(symbol, interval, asset_class=None, start=None, end=None):
        calls.append("twelvedata")
        return _current_bars(120, base=50.0)

    async def full_polygon(symbol, start, end, interval):
        calls.append("polygon")
        return _current_bars(260, base=100.0)

    async def failing(*args, **kwargs):
        return None

    monkeypatch.setattr(providers, "twelvedata_ohlcv", short_td)
    monkeypatch.setattr(providers, "polygon_ohlcv", full_polygon)
    monkeypatch.setattr(providers, "tiingo_ohlcv", failing)
    monkeypatch.setattr(providers, "alpha_vantage_ohlcv", failing)
    payload = asyncio.run(chart_data._get_screener_payload("MSFT"))
    assert calls == ["twelvedata", "polygon"]
    assert payload["source"] == "polygon" and len(payload["bars"]) == 260


def test_quote_skips_finnhub_refinement_for_fresh_bars(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "FINNHUB_API_KEY", "fh-test")
    from app.services import providers

    async def current_td(symbol, interval, asset_class=None, start=None, end=None):
        return _current_bars(30, base=100.0)

    async def finnhub_must_not_run(*args, **kwargs):
        raise AssertionError("Finnhub refinement must be skipped when the base bars are fresh (today)")

    monkeypatch.setattr(providers, "twelvedata_ohlcv", current_td)
    monkeypatch.setattr(providers, "finnhub_quote", finnhub_must_not_run)
    quote = asyncio.run(chart_data._fetch_quote("AAPL"))
    assert quote["source"] == "twelvedata" and quote["live"] is True
    assert quote["price"] == round(100.0 + 29 * 0.5, 2)


def test_quote_uses_finnhub_refinement_when_bars_stale(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    monkeypatch.setattr(settings, "FINNHUB_API_KEY", "fh-test")
    from app.services import providers

    # Yesterday's bars = a delayed/EOD feed; the quote must be overlaid with the
    # live Finnhub price instead of showing yesterday's close.
    async def stale_td(symbol, interval, asset_class=None, start=None, end=None):
        return _stale_bars(30, base=100.0)

    async def fake_finnhub(symbol):
        assert symbol == "AAPL"
        return {
            "symbol": "AAPL", "price": 123.45, "change": 1.25, "change_pct": 1.02,
            "open": 121.0, "high": 124.0, "low": 120.5, "prev_close": 122.2,
        }

    monkeypatch.setattr(providers, "twelvedata_ohlcv", stale_td)
    monkeypatch.setattr(providers, "finnhub_quote", fake_finnhub)
    quote = asyncio.run(chart_data._fetch_quote("AAPL"))
    assert quote["source"] == "twelvedata" and quote["live"] is True
    assert quote["price"] == 123.45 and quote["change"] == 1.25


def test_quote_races_crypto_ccxt_but_keyed_still_wins(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    from app.services import providers

    seen = {}
    ccxt_cancelled = {"flag": False}

    async def keyed_td(symbol, interval, asset_class=None, start=None, end=None):
        await asyncio.sleep(0.05)
        return _current_bars(30, base=100.0)

    async def slow_ccxt(symbol, interval, max_bars=1000):
        seen["max_bars"] = max_bars
        try:
            await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            ccxt_cancelled["flag"] = True
            raise
        return [{"time": 1700000000 + i * 86400, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0} for i in range(30)]

    monkeypatch.setattr(providers, "twelvedata_ohlcv", keyed_td)
    monkeypatch.setattr(chart_data, "_ccxt_chart", slow_ccxt)

    started = time.perf_counter()
    quote = asyncio.run(chart_data._fetch_quote("BTC/USDT"))
    elapsed = time.perf_counter() - started
    assert quote["source"] == "twelvedata" and quote["live"] is True
    assert seen["max_bars"] == chart_data.QUOTE_LOOKBACK_DAYS
    assert ccxt_cancelled["flag"] is True
    # Short CCXT head start + keyed win; does not wait for the 2s race loser.
    assert chart_data.CCXT_QUOTE_HEADSTART <= elapsed < 1.4


# --------------------------------------------------------------------------- #
# CCXT markets load safety + provider gate pacing (round 4)
# --------------------------------------------------------------------------- #
def test_ensure_ccxt_markets_loads_once_across_concurrent_callers(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    class SharedLoadExchange:
        def __init__(self):
            self.markets = {}
            self.load_calls = 0

        async def load_markets(self):
            self.load_calls += 1
            await asyncio.sleep(0.02)
            self.markets = {"BTC/USDT": {"id": "BTCUSDT"}}

    ex = SharedLoadExchange()

    async def run():
        chart_data._reset_shared_clients()
        await asyncio.gather(*(
            chart_data._ensure_ccxt_markets("binance", ex) for _ in range(3)
        ))

    asyncio.run(run())
    assert ex.load_calls == 1
    assert "BTC/USDT" in ex.markets


def test_binance_market_load_filters_to_catalog_and_requested_symbol(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    import json

    class FilteredExchange:
        id = "binance"

        def __init__(self):
            self.markets = {}
            self.calls = []

        async def load_markets(self, reload=False, params=None):
            self.calls.append((reload, dict(params or {})))
            ids = json.loads((params or {}).get("symbols") or "[]")
            self.markets = {
                f"{sym[:3]}/{sym[3:]}": {"id": sym} for sym in ids if sym in ("BTCUSDT", "ETHUSDT", "FOOUSDT")
            }

    ex = FilteredExchange()

    async def run():
        chart_data._reset_shared_clients()
        await chart_data._ensure_ccxt_markets("binance", ex)
        await chart_data._ensure_ccxt_markets("binance", ex, symbol="BTC/USDT")
        await chart_data._ensure_ccxt_markets("binance", ex, symbol="FOO/USDT")

    asyncio.run(run())
    assert len(ex.calls) == 2
    first_reload, first_params = ex.calls[0]
    assert first_reload is False
    first_ids = json.loads(first_params["symbols"])
    assert "BTCUSDT" in first_ids and "ETHUSDT" in first_ids
    assert len(first_ids) <= 60  # curated catalog only, not all ~3800 markets
    second_reload, second_params = ex.calls[1]
    assert second_reload is True
    second_ids = json.loads(second_params["symbols"])
    assert {"BTCUSDT", "ETHUSDT", "FOOUSDT"} <= set(second_ids)
    assert "FOO/USDT" in ex.markets


def test_ccxt_internal_cancellation_falls_through_to_next_exchange(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    class CancelExchange:
        name = "binance"

        async def fetch_ohlcv(self, sym, timeframe="1d", since=None, limit=1000):
            raise asyncio.CancelledError()

    class GoodExchange:
        name = "kraken"

        async def fetch_ohlcv(self, sym, timeframe="1d", since=None, limit=1000):
            return [[1700000000000 + i * 86400000, 100 + i, 101 + i, 99 + i, 100 + i, 7] for i in range(30)]

    def fake_exchange(exchange_id):
        if exchange_id == "binance":
            return CancelExchange()
        if exchange_id == "kraken":
            return GoodExchange()
        return None

    monkeypatch.setattr(chart_data, "_get_ccxt_exchange", fake_exchange)
    bars = asyncio.run(chart_data._ccxt_chart("BTC/USDT", "1d", max_bars=30))
    assert bars and len(bars) == 30
    assert chart_data._LAST_CCXT_EXCHANGE == "KRAKEN"


def test_quote_internal_ccxt_cancellation_degrades_instead_of_raising(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)

    async def cancelling_ccxt(symbol, interval, max_bars=1000):
        raise asyncio.CancelledError()

    monkeypatch.setattr(chart_data, "_ccxt_chart", cancelling_ccxt)
    rows = asyncio.run(chart_data.get_quotes(["BTC/USDT"]))
    assert len(rows) == 1
    assert rows[0]["symbol"] == "BTC/USDT"
    assert rows[0]["source"] == "synthetic" and rows[0]["live"] is False


def test_provider_gate_caps_inflight_calls(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(chart_data, "_PROVIDER_MAX_INFLIGHT", {"alpaca": 2})
    monkeypatch.setattr(chart_data, "_PROVIDER_RATE", {})
    state = {"active": 0, "peak": 0}

    async def fake_alpaca(symbol, start, end, interval):
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await asyncio.sleep(0.02)
            return _current_bars(30, base=100.0)
        finally:
            state["active"] -= 1

    monkeypatch.setattr(providers, "alpaca_ohlcv", fake_alpaca)
    info = chart_data.describe("AAPL")

    async def run():
        chart_data._reset_shared_clients()
        return await asyncio.gather(*(
            chart_data._call_provider_guarded(
                "alpaca", "AAPL", "1d", "2026-01-01", "2026-02-01", info,
                bounded=True, timeout=2.0,
            )
            for _ in range(4)
        ))

    results = asyncio.run(run())
    assert all(results)
    assert state["peak"] == 2


def test_provider_gate_token_bucket_spaces_burst(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(chart_data, "_PROVIDER_MAX_INFLIGHT", {"alpaca": 4})
    monkeypatch.setattr(chart_data, "_PROVIDER_RATE", {"alpaca": (100.0, 1.0)})  # 1 burst, 10ms/token
    starts = []

    async def fake_alpaca(symbol, start, end, interval):
        starts.append(time.monotonic())
        await asyncio.sleep(0.002)
        return _current_bars(30, base=100.0)

    monkeypatch.setattr(providers, "alpaca_ohlcv", fake_alpaca)
    info = chart_data.describe("AAPL")

    async def run():
        chart_data._reset_shared_clients()
        return await asyncio.gather(*(
            chart_data._call_provider_guarded(
                "alpaca", "AAPL", "1d", "2026-01-01", "2026-02-01", info,
                bounded=True, timeout=2.0,
            )
            for _ in range(4)
        ))

    results = asyncio.run(run())
    assert all(results)
    starts.sort()
    assert starts[-1] - starts[0] >= 0.02


def test_provider_gate_timeout_includes_queue_wait_and_does_not_start_call(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(chart_data, "_PROVIDER_MAX_INFLIGHT", {"alpaca": 1})
    monkeypatch.setattr(chart_data, "_PROVIDER_RATE", {})
    calls = []

    async def fake_alpaca(symbol, start, end, interval):
        calls.append((symbol, time.monotonic()))
        await asyncio.sleep(0.18)
        return _current_bars(30, base=100.0)

    monkeypatch.setattr(providers, "alpaca_ohlcv", fake_alpaca)
    info = chart_data.describe("AAPL")

    async def run():
        chart_data._reset_shared_clients()
        holder = asyncio.create_task(chart_data._call_provider_guarded(
            "alpaca", "AAPL", "1d", "2026-01-01", "2026-02-01", info,
            bounded=True, timeout=2.0,
        ))
        # Let the first call acquire the single slot and start its vendor I/O.
        await asyncio.sleep(0.03)
        started = time.monotonic()
        with pytest.raises(chart_data._ProviderGateTimeout):
            await chart_data._call_provider_guarded(
                "alpaca", "MSFT", "1d", "2026-01-01", "2026-02-01", info,
                bounded=True, timeout=0.04,
            )
        queued_for = time.monotonic() - started
        await holder
        return queued_for

    queued_for = asyncio.run(run())
    # The queued call timed out on its total deadline, not after the holder
    # finished and not by waiting for an unbounded slot.
    assert queued_for < 0.12
    assert [symbol for symbol, _ in calls] == ["AAPL"]


def test_provider_gate_timeout_is_skipped_without_cooldown(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(providers, "configured_providers", lambda: ["alpaca", "tiingo"])
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})

    async def fake_guarded(pid, symbol, provider_interval, start_s, end_s, info, **kwargs):
        if pid == "alpaca":
            raise chart_data._ProviderGateTimeout("queue wait exceeded")
        return _current_bars(260, base=100.0)

    monkeypatch.setattr(chart_data, "_call_provider_guarded", fake_guarded)

    async def run():
        return await chart_data._provider_chart(
            "AAPL", "1d", require_full_history=False, lookback_days=370
        )

    bars, source, _meta = asyncio.run(run())
    assert bars and source == "tiingo"
    assert "alpaca" not in chart_data._PROVIDER_COOLDOWN


def test_provider_gate_timeout_in_quote_tier_does_not_cool_provider(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(providers, "configured_providers", lambda: ["alpaca"])
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})

    async def fake_guarded(pid, symbol, provider_interval, start_s, end_s, info, **kwargs):
        raise chart_data._ProviderGateTimeout("queue wait exceeded")

    monkeypatch.setattr(chart_data, "_call_provider_guarded", fake_guarded)

    async def run():
        return await chart_data._provider_chart(
            "AAPL", "1d", lookback_days=70, short_circuit=True
        )

    bars, source, _meta = asyncio.run(run())
    assert bars is None and source == "synthetic"
    assert "alpaca" not in chart_data._PROVIDER_COOLDOWN


def test_provider_real_timeout_after_start_still_cools_provider(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", True)
    from app.services import providers

    monkeypatch.setattr(providers, "configured_providers", lambda: ["alpaca"])
    monkeypatch.setattr(chart_data, "_PROVIDER_COOLDOWN", {})

    async def fake_guarded(pid, symbol, provider_interval, start_s, end_s, info, **kwargs):
        raise asyncio.TimeoutError("vendor call exceeded tier deadline")

    monkeypatch.setattr(chart_data, "_call_provider_guarded", fake_guarded)

    async def run():
        return await chart_data._provider_chart(
            "AAPL", "1d", lookback_days=70, short_circuit=True
        )

    bars, source, _meta = asyncio.run(run())
    assert bars is None and source == "synthetic"
    assert chart_data._PROVIDER_COOLDOWN.get("alpaca", 0.0) > time.monotonic()
