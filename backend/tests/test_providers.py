"""Tests for keyed market-data providers and the shared feed chain.

All HTTP is mocked with ``httpx.MockTransport`` injected through the
``providers._client`` seam, so these tests are fast, offline and verify the
exact request shape each vendor receives (URL, params, headers) plus the
validation applied to whatever comes back.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import get_settings
from app.services import market_data as market_data_module
from app.services import providers


@pytest.fixture(autouse=True)
def _isolated_provider_settings(monkeypatch):
    settings = get_settings()
    providers.clear_rate_limits()
    for attr, value in {
        "ENABLE_LIVE_DATA": True,
        "POLYGON_API_KEY": "",
        "TWELVEDATA_API_KEY": "",
        "ALPACA_API_KEY": "",
        "ALPACA_SECRET": "",
        "ALPACA_DATA_FEED": "iex",
        "TIINGO_TOKEN": "",
        "ALPHAVANTAGE_KEY": "",
        "FINNHUB_API_KEY": "",
        "DATA_FEED_POLICY": "balanced",
        "ENABLE_OPENBB": False,
        "OPENBB_URL": "",
        "MARKET_DATA_DB_CACHE": False,
    }.items():
        monkeypatch.setattr(settings, attr, value)
    yield
    providers.clear_rate_limits()


def _install_mock(monkeypatch, handler):
    """Route ``providers._client()`` through an in-memory MockTransport."""
    requests = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    def client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(wrapped))

    monkeypatch.setattr(providers, "_client", client_factory)
    return requests


def _no_client():
    raise AssertionError("HTTP client must not be created for this call")


def _service():
    """A MarketDataService with Redis disabled (pure in-memory, offline)."""
    svc = market_data_module.MarketDataService()
    svc._redis_tried = True
    svc._redis = None
    return svc


# --------------------------------------------------------------------------- #
# Shared validation helpers
# --------------------------------------------------------------------------- #
def test_parse_dt_handles_vendor_timestamp_shapes():
    assert providers._parse_dt("2024-01-02") == 1704153600
    assert providers._parse_dt("2024-01-02 15:30:00") == 1704209400
    assert providers._parse_dt("2024-01-02T15:30:00Z") == 1704209400
    assert providers._parse_dt("2024-01-02T15:30:00+02:00") == 1704202200
    assert providers._parse_dt("") is None
    assert providers._parse_dt("not-a-date") is None
    assert providers._parse_dt(None) is None


def test_clean_bars_validates_sorts_dedupes_and_repairs_high_low():
    rows = [
        {"ts": 200, "open": 10, "high": 9, "low": 11, "close": 12, "volume": 5},
        {"ts": 100, "open": "8", "high": "9", "low": "7", "close": "8.5", "volume": "2"},
        {"ts": 250, "open": 20, "high": 21, "low": 19, "close": 20.5, "volume": 1},
        {"ts": 250, "open": 20, "high": 22, "low": 19, "close": 21, "volume": 3},
        {"ts": 300, "open": 0, "high": 5, "low": 1, "close": 2, "volume": 1},
        {"ts": 400, "open": 5, "high": 5, "low": 5, "close": 5, "volume": -1},
        {"ts": 500, "open": float("nan"), "high": 5, "low": 1, "close": 2, "volume": 1},
        {"ts": 600, "open": 5, "high": 6, "low": 4, "close": 5},
        {"slow": 1},
        "not-a-row",
    ]
    cleaned = providers._clean_bars(rows)
    assert [b["ts"] for b in cleaned] == [100, 200, 250, 600]
    assert cleaned[0]["close"] == 8.5 and cleaned[0]["volume"] == 2.0
    assert cleaned[0]["date"] == "1970-01-01"  # derived from ts when missing
    # Inverted high/low are normalized to encompass open and close.
    assert cleaned[1]["high"] == 12.0 and cleaned[1]["low"] == 10.0
    # Duplicate timestamps: last valid row wins.
    assert cleaned[2]["close"] == 21.0 and cleaned[2]["volume"] == 3.0
    assert cleaned[3]["volume"] == 0.0
    assert providers._clean_bars([]) is None
    assert providers._clean_bars(None) is None
    assert providers._clean_bars("nope") is None


# --------------------------------------------------------------------------- #
# Provider registry / specs
# --------------------------------------------------------------------------- #
def test_configured_providers_priority_order_and_alpaca_pair(monkeypatch):
    settings = get_settings()
    assert providers.configured_providers() == []
    monkeypatch.setattr(settings, "ALPHAVANTAGE_KEY", "av")
    monkeypatch.setattr(settings, "TIINGO_TOKEN", "tiingo")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "alp")
    # Alpaca requires BOTH the key id and the secret.
    assert providers.configured_providers() == ["tiingo", "alphavantage"]
    monkeypatch.setattr(settings, "ALPACA_SECRET", "secret")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td")
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "poly")
    assert providers.configured_providers() == [
        "polygon", "twelvedata", "alpaca", "tiingo", "alphavantage",
    ]


def test_provider_specs_flags_official_and_policy(monkeypatch):
    settings = get_settings()
    by_id = {x["id"]: x for x in providers.provider_specs()}
    assert set(by_id) == {
        "polygon", "twelvedata", "alpaca", "tiingo", "alphavantage", "finnhub",
        "yahoo", "ccxt", "synthetic",
    }
    assert by_id["yahoo"]["official"] is False and by_id["yahoo"]["policy_blocked"] is False
    assert by_id["yahoo"]["enabled"] is True
    assert by_id["ccxt"]["official"] is True and by_id["ccxt"]["policy_blocked"] is False
    assert by_id["synthetic"]["kind"] == "fallback"
    assert by_id["synthetic"]["official"] is False and by_id["synthetic"]["policy_blocked"] is False
    for pid in ("polygon", "twelvedata", "alpaca", "tiingo", "alphavantage", "finnhub"):
        assert by_id[pid]["official"] is True
        assert by_id[pid]["policy_blocked"] is False
        assert by_id[pid]["configured"] is False
    assert by_id["alpaca"]["configured"] is False

    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk")
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "ak")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "sk")
    monkeypatch.setattr(settings, "ALPACA_DATA_FEED", "sip")
    by_id = {x["id"]: x for x in providers.provider_specs()}
    assert by_id["yahoo"]["enabled"] is False
    assert by_id["yahoo"]["policy_blocked"] is True
    assert "DATA_FEED_POLICY=official" in by_id["yahoo"]["note"]
    assert by_id["polygon"]["enabled"] is True
    assert by_id["alpaca"]["configured"] is True and by_id["alpaca"]["enabled"] is True
    assert "feed=sip" in by_id["alpaca"]["coverage"]
    assert by_id["ccxt"]["enabled"] is True
    assert by_id["synthetic"]["enabled"] is True

    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", False)
    by_id = {x["id"]: x for x in providers.provider_specs()}
    assert by_id["polygon"]["enabled"] is False
    assert by_id["ccxt"]["enabled"] is False
    assert by_id["synthetic"]["enabled"] is True


# --------------------------------------------------------------------------- #
# Twelve Data
# --------------------------------------------------------------------------- #
def test_twelvedata_symbol_mapping():
    assert providers._twelvedata_symbol("AAPL", "stock") == ("AAPL", None)
    assert providers._twelvedata_symbol("aapl") == ("AAPL", None)
    assert providers._twelvedata_symbol("0700.HK", "stock") == ("0700", "HKEX")
    assert providers._twelvedata_symbol("SAP.DE", "stock") == ("SAP", "XETR")
    assert providers._twelvedata_symbol("EURUSD=X", "forex") == ("EUR/USD", None)
    assert providers._twelvedata_symbol("EUR/USD", "forex") == ("EUR/USD", None)
    assert providers._twelvedata_symbol("EURGBP=X") == ("EUR/GBP", None)
    assert providers._twelvedata_symbol("EUR-USD") == ("EUR/USD", None)
    assert providers._twelvedata_symbol("BTC/USDT", "crypto") == ("BTC/USDT", None)
    assert providers._twelvedata_symbol("BTCUSDT", "crypto") == ("BTC/USDT", None)
    assert providers._twelvedata_symbol("BTC-USD") == ("BTC/USD", None)
    assert providers._twelvedata_symbol("^GSPC", "index") is None
    assert providers._twelvedata_symbol("^GSPC") is None
    assert providers._twelvedata_symbol("GC=F", "commodity") is None
    assert providers._twelvedata_symbol("GC=F") is None
    assert providers._twelvedata_symbol("FOO.XYZ", "stock") is None
    assert providers._twelvedata_symbol("ABCDEF", "stock") is None


def test_twelvedata_request_params_and_parsing(monkeypatch):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    payload = {
        "meta": {"symbol": "AAPL", "interval": "1day", "exchange": "NASDAQ"},
        "status": "ok",
        "values": [
            {"datetime": "2024-01-03", "open": "102.0", "high": "103.0", "low": "101.0", "close": "102.5", "volume": "1000"},
            {"datetime": "2024-01-02 16:00:00", "open": "100", "high": "101", "low": "99", "close": "100.5", "volume": "900"},
            {"datetime": "2024-01-02 16:00:00", "open": "100", "high": "101", "low": "99", "close": "100.75", "volume": "950"},
            {"datetime": "garbage", "open": "1", "high": "1", "low": "1", "close": "1", "volume": "1"},
            {"datetime": "2024-01-04", "open": "-1", "high": "1", "low": "1", "close": "1", "volume": "1"},
        ],
    }

    def handler(request):
        assert f"{request.url.scheme}://{request.url.host}{request.url.path}" == "https://api.twelvedata.com/time_series"
        assert dict(request.url.params) == {
            "symbol": "AAPL",
            "interval": "1day",
            "outputsize": "5000",
            "order": "asc",
            "timezone": "UTC",
            "adjust": "all",
            "apikey": "td-key",
        }
        return httpx.Response(200, json=payload)

    requests = _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock"))
    assert len(requests) == 1
    assert [b["ts"] for b in bars] == [1704211200, 1704240000]
    assert bars[0]["date"] == "2024-01-02"
    assert bars[0]["close"] == 100.75 and bars[0]["volume"] == 950.0  # dup ts: last wins
    assert bars[1]["close"] == 102.5


def test_twelvedata_symbol_variants_and_no_adjust_for_fx_crypto(monkeypatch):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    seen = []

    def handler(request):
        params = dict(request.url.params)
        seen.append(params)
        return httpx.Response(200, json={"status": "ok", "values": [
            {"datetime": "2024-01-02", "open": "1.1", "high": "1.2", "low": "1.0", "close": "1.15", "volume": "0"},
        ]})

    _install_mock(monkeypatch, handler)
    fx = asyncio.run(providers.twelvedata_ohlcv("EURUSD=X", "1d", asset_class="forex"))
    assert fx and fx[0]["close"] == 1.15
    hk = asyncio.run(providers.twelvedata_ohlcv("0700.HK", "1d", asset_class="stock"))
    assert hk and len(hk) == 1
    crypto = asyncio.run(providers.twelvedata_ohlcv("BTC/USDT", "4h", asset_class="crypto"))
    assert crypto and len(crypto) == 1

    assert seen[0]["symbol"] == "EUR/USD"
    assert "adjust" not in seen[0] and seen[0]["interval"] == "1day"
    assert seen[1]["symbol"] == "0700" and seen[1]["exchange"] == "HKEX"
    assert seen[1]["adjust"] == "all"
    assert seen[2]["symbol"] == "BTC/USDT"
    assert "adjust" not in seen[2] and seen[2]["interval"] == "4h"


def test_twelvedata_unconfigured_unmapped_and_unsupported_never_hit_network(monkeypatch):
    monkeypatch.setattr(providers, "_client", _no_client)
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")) is None

    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    requests = _install_mock(monkeypatch, lambda request: httpx.Response(200, json={"status": "ok", "values": []}))
    assert asyncio.run(providers.twelvedata_ohlcv("GC=F", "1d", asset_class="commodity")) is None
    assert asyncio.run(providers.twelvedata_ohlcv("^GSPC", "1d", asset_class="index")) is None
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "2h", asset_class="stock")) is None
    assert asyncio.run(providers.twelvedata_ohlcv("FOO.XYZ", "1d", asset_class="stock")) is None
    assert requests == []
    # Empty values list is a valid 200 response but yields no bars.
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")) is None
    assert len(requests) == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"status": "error", "message": "bad key"}),
        httpx.Response(429, json={"status": "error", "code": 429, "message": "rate limit"}),
        httpx.Response(200, json={"status": "error", "code": 400, "message": "symbol not found"}),
        httpx.Response(200, content=b"<html>not json</html>"),
    ],
)
def test_twelvedata_rejects_vendor_errors(monkeypatch, response):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    _install_mock(monkeypatch, lambda request: response)
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")) is None


def test_twelvedata_network_error_returns_none(monkeypatch):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")

    def handler(request):
        raise httpx.ConnectError("dns failure", request=request)

    _install_mock(monkeypatch, handler)
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")) is None


# --------------------------------------------------------------------------- #
# Alpaca Market Data
# --------------------------------------------------------------------------- #
def test_alpaca_requires_both_key_and_secret(monkeypatch):
    monkeypatch.setattr(providers, "_client", _no_client)
    settings = providers.settings
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-04")) is None
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "key-only")
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-04")) is None
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "secret-only")
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-04")) is None


def test_alpaca_stock_bars_request_headers_and_parsing(monkeypatch):
    monkeypatch.setattr(providers.settings, "ALPACA_API_KEY", "APCA-KEY-ID")
    monkeypatch.setattr(providers.settings, "ALPACA_SECRET", "APCA-SECRET")
    payload = {"bars": {"AAPL": [
        {"t": "2024-01-03T05:00:00Z", "o": 102.0, "h": 103.0, "l": 101.0, "c": 102.5, "v": 1500},
        {"t": "2024-01-02T05:00:00Z", "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 1200},
        {"t": "bad", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
    ]}}

    def handler(request):
        assert f"{request.url.scheme}://{request.url.host}{request.url.path}" == "https://data.alpaca.markets/v2/stocks/bars"
        assert request.headers["APCA-API-KEY-ID"] == "APCA-KEY-ID"
        assert request.headers["APCA-API-SECRET-KEY"] == "APCA-SECRET"
        assert dict(request.url.params) == {
            "symbols": "AAPL",
            "timeframe": "1Day",
            "start": "2024-01-02T00:00:00Z",
            "end": "2024-01-05T00:00:00Z",
            "limit": "10000",
            "sort": "asc",
            "adjustment": "all",
            "feed": "iex",
        }
        return httpx.Response(200, json=payload)

    requests = _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-04", "1d"))
    assert len(requests) == 1
    assert [b["ts"] for b in bars] == [1704171600, 1704258000]
    assert bars[0]["date"] == "2024-01-02"
    assert bars[0]["close"] == 100.5 and bars[0]["volume"] == 1200.0
    assert bars[1]["close"] == 102.5


def test_alpaca_feed_timeframe_and_symbol_guards(monkeypatch):
    settings = providers.settings
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "k")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "s")
    seen = []

    def handler(request):
        params = dict(request.url.params)
        seen.append(params)
        sym = params["symbols"]
        return httpx.Response(200, json={"bars": {sym: [
            {"t": "2024-01-02T05:00:00Z", "o": 10, "h": 11, "l": 9, "c": 10.5, "v": 1},
        ]}})

    _install_mock(monkeypatch, handler)
    monkeypatch.setattr(settings, "ALPACA_DATA_FEED", "sip")
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-02", "1h"))
    assert seen[-1]["feed"] == "sip" and seen[-1]["timeframe"] == "1Hour"
    assert seen[-1]["end"] == "2024-01-03T00:00:00Z"

    monkeypatch.setattr(settings, "ALPACA_DATA_FEED", "bogus")
    assert asyncio.run(providers.alpaca_ohlcv("MSFT", "2024-01-02", "2024-01-02", "1w"))
    assert seen[-1]["feed"] == "iex" and seen[-1]["timeframe"] == "1Week"

    before = len(seen)
    assert asyncio.run(providers.alpaca_ohlcv("0700.HK", "2024-01-02", "2024-01-02", "1d")) is None
    assert asyncio.run(providers.alpaca_ohlcv("ABCDEF", "2024-01-02", "2024-01-02", "1d")) is None
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-02", "2h")) is None
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "not-a-date", "2024-01-02", "1d")) is None
    assert len(seen) == before


def test_alpaca_crypto_bars_only_usd_pairs(monkeypatch):
    settings = providers.settings
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "k")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "s")
    payload = {"bars": {"BTC/USD": [
        {"t": "2024-01-02T05:00:00Z", "o": 42000, "h": 43000, "l": 41000, "c": 42500, "v": 12.5},
    ]}}

    def handler(request):
        assert f"{request.url.scheme}://{request.url.host}{request.url.path}" == "https://data.alpaca.markets/v1beta3/crypto/us/bars"
        assert dict(request.url.params) == {
            "symbols": "BTC/USD",
            "timeframe": "1Day",
            "start": "2024-01-02T00:00:00Z",
            "end": "2024-01-03T00:00:00Z",
            "limit": "10000",
            "sort": "asc",
        }
        return httpx.Response(200, json=payload)

    requests = _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.alpaca_ohlcv("BTC/USD", "2024-01-02", "2024-01-02", "1d"))
    assert len(requests) == 1 and bars and bars[0]["close"] == 42500.0
    before = len(requests)
    assert asyncio.run(providers.alpaca_ohlcv("ETH/EUR", "2024-01-02", "2024-01-02", "1d")) is None
    assert asyncio.run(providers.alpaca_ohlcv("BTC/USDT", "2024-01-02", "2024-01-02", "1d")) is None
    assert len(requests) == before


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"message": "unauthorized"}),
        httpx.Response(429, json={"message": "rate limit"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"bars": {}}),
        httpx.Response(200, json={"bars": []}),
        httpx.Response(200, json={"bars": {"AAPL": []}}),
        httpx.Response(200, json={"bars": {"AAPL": [{"t": "2024-01-02T05:00:00Z", "o": 0, "h": 1, "l": 1, "c": 1, "v": 1}]}}),
        httpx.Response(200, json={"bars": {"MSFT": [{"t": "2024-01-02T05:00:00Z", "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 1}], "AAPL": []}}),
    ],
)
def test_alpaca_rejects_error_and_malformed_responses(monkeypatch, response):
    settings = providers.settings
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "k")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "s")
    _install_mock(monkeypatch, lambda request: response)
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-02", "1d")) is None


def test_alpaca_network_error_returns_none(monkeypatch):
    settings = providers.settings
    monkeypatch.setattr(settings, "ALPACA_API_KEY", "k")
    monkeypatch.setattr(settings, "ALPACA_SECRET", "s")

    def handler(request):
        raise httpx.ReadTimeout("slow vendor", request=request)

    _install_mock(monkeypatch, handler)
    assert asyncio.run(providers.alpaca_ohlcv("AAPL", "2024-01-02", "2024-01-02", "1d")) is None


# --------------------------------------------------------------------------- #
# Massive / Polygon
# --------------------------------------------------------------------------- #
def test_polygon_prefers_massive_host_and_validates(monkeypatch):
    monkeypatch.setattr(providers.settings, "POLYGON_API_KEY", "poly-key")
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "api.massive.com":
            assert request.url.path == "/v2/aggs/ticker/AAPL/range/1/day/2024-01-02/2024-01-05"
            assert dict(request.url.params) == {"adjusted": "true", "sort": "desc", "apiKey": "poly-key"}
            return httpx.Response(200, json={"status": "OK", "results": [
                {"t": 1704240000000, "o": 102, "h": 103, "l": 101, "c": 102.5, "v": 10},
                {"t": 1704153600000, "o": 100, "h": 101, "l": 99, "c": 100.5, "v": 12, "vw": 1.0},
                {"t": 1704300000000, "o": 0, "h": 1, "l": 1, "c": 1, "v": 1},
            ]})
        raise AssertionError("legacy host must not be called when the primary answers")

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "1d"))
    assert hosts == ["api.massive.com"]
    assert [b["ts"] for b in bars] == [1704153600, 1704240000]
    assert bars[-1]["close"] == 102.5 and bars[0]["volume"] == 12.0


@pytest.mark.parametrize("primary_failure", ["status", "network"])
def test_polygon_falls_back_to_legacy_polygon_host(monkeypatch, primary_failure):
    monkeypatch.setattr(providers.settings, "POLYGON_API_KEY", "poly-key")
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "api.massive.com":
            if primary_failure == "network":
                raise httpx.ConnectError("primary down", request=request)
            return httpx.Response(502, text="bad gateway")
        assert request.url.host == "api.polygon.io"
        return httpx.Response(200, json={"results": [
            {"t": 1704153600000, "o": 10, "h": 11, "l": 9, "c": 10.5, "v": 5},
        ]})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "1d"))
    assert hosts == ["api.massive.com", "api.polygon.io"]
    assert bars and bars[0]["close"] == 10.5


def test_polygon_unconfigured_interval_map_and_all_host_failures(monkeypatch):
    settings = providers.settings
    monkeypatch.setattr(providers, "_client", _no_client)
    assert asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05")) is None

    monkeypatch.setattr(settings, "POLYGON_API_KEY", "poly-key")
    requests = _install_mock(monkeypatch, lambda request: httpx.Response(401, json={"status": "ERROR"}))
    # Unknown intervals are rejected by the strict map without an HTTP call.
    assert asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "2h")) is None
    assert requests == []
    assert asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "1d")) is None
    assert [r.url.host for r in requests] == ["api.massive.com", "api.polygon.io"]

    requests = _install_mock(monkeypatch, lambda request: httpx.Response(200, json={"status": "ERROR", "error": "bad"}))
    assert asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "1d")) is None
    requests = _install_mock(monkeypatch, lambda request: httpx.Response(200, content=b"<html>nope</html>"))
    assert asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", "1d")) is None


@pytest.mark.parametrize(
    "interval,path_part",
    [
        ("1m", "1/minute"), ("5m", "5/minute"), ("15m", "15/minute"), ("30m", "30/minute"),
        ("1h", "1/hour"), ("1d", "1/day"), ("1w", "1/week"), ("1M", "1/month"),
    ],
)
def test_polygon_interval_map(monkeypatch, interval, path_part):
    monkeypatch.setattr(providers.settings, "POLYGON_API_KEY", "k")
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        return httpx.Response(200, json={"results": [
            {"t": 1704153600000, "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 1},
        ]})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.polygon_ohlcv("AAPL", "2024-01-02", "2024-01-05", interval))
    assert bars is not None
    assert seen["path"] == f"/v2/aggs/ticker/AAPL/range/{path_part}/2024-01-02/2024-01-05"


def test_polygon_maps_forex_and_spot_metals_tickers(monkeypatch):
    monkeypatch.setattr(providers.settings, "POLYGON_API_KEY", "k")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"results": [
            {"t": 1704153600000, "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 0},
        ]})

    _install_mock(monkeypatch, handler)
    # Forex + spot metals live under the C: prefix on Massive/Polygon.
    assert providers._polygon_ticker("EURUSD") == "C:EURUSD"
    assert providers._polygon_ticker("XAUUSD") == "C:XAUUSD"
    assert providers._polygon_ticker("XAU/USD") == "C:XAUUSD"
    assert providers._polygon_ticker("AAPL") == "AAPL"
    # Indices/futures are not entitled on the free tier and must be skipped.
    assert providers._polygon_ticker("^GSPC") is None
    assert providers._polygon_ticker("GC=F") is None

    bars = asyncio.run(providers.polygon_ohlcv("XAUUSD", "2024-01-02", "2024-01-05", "1d"))
    assert bars and seen[-1] == "/v2/aggs/ticker/C:XAUUSD/range/1/day/2024-01-02/2024-01-05"
    assert asyncio.run(providers.polygon_ohlcv("^GSPC", "2024-01-02", "2024-01-05", "1d")) is None


# --------------------------------------------------------------------------- #
# Alpha Vantage
# --------------------------------------------------------------------------- #
def test_alpha_vantage_only_requests_native_intervals(monkeypatch):
    monkeypatch.setattr(providers.settings, "ALPHAVANTAGE_KEY", "av-key")
    seen = []

    def handler(request):
        params = dict(request.url.params)
        seen.append(params)
        if params["function"] == "TIME_SERIES_INTRADAY":
            key = f"Time Series ({params['interval']})"
        else:
            key = "Time Series (Daily)"
        return httpx.Response(200, json={key: {
            "2024-01-03": {"1. open": "102", "2. high": "103", "3. low": "101", "4. close": "102.5", "5. volume": "100"},
            "2024-01-02": {"1. open": "100", "2. high": "101", "3. low": "99", "4. close": "100.5", "5. volume": "90"},
            "2024-01-04": {"1. open": "bad", "2. high": "1", "3. low": "1", "4. close": "1", "5. volume": "1"},
        }})

    _install_mock(monkeypatch, handler)
    # Unsupported intervals never hit the network (no daily mislabeling).
    for bad in ("1w", "1M", "4h", "2h"):
        assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", bad)) is None
    assert seen == []

    daily = asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d"))
    assert [b["ts"] for b in daily] == [1704153600, 1704240000]
    assert seen[-1]["function"] == "TIME_SERIES_DAILY"
    assert seen[-1]["outputsize"] == "full" and seen[-1]["apikey"] == "av-key"

    intraday = asyncio.run(providers.alpha_vantage_ohlcv("MSFT", "5m"))
    assert len(intraday) == 2
    assert seen[-1]["function"] == "TIME_SERIES_INTRADAY" and seen[-1]["interval"] == "5min"


def test_alpha_vantage_falls_back_to_compact_when_full_is_premium(monkeypatch):
    monkeypatch.setattr(providers.settings, "ALPHAVANTAGE_KEY", "av-key")
    seen = []

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(providers.asyncio, "sleep", _no_sleep)

    def handler(request):
        params = dict(request.url.params)
        seen.append(params["outputsize"])
        if params["outputsize"] == "full":
            return httpx.Response(200, json={
                "Information": "The outputsize=full parameter value is a premium feature",
            })
        return httpx.Response(200, json={"Time Series (Daily)": {
            "2024-01-03": {"1. open": "102", "2. high": "103", "3. low": "101", "4. close": "102.5", "5. volume": "100"},
            "2024-01-02": {"1. open": "100", "2. high": "101", "3. low": "99", "4. close": "100.5", "5. volume": "90"},
        }})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d"))
    assert [b["ts"] for b in bars] == [1704153600, 1704240000]
    assert seen == ["full", "compact"]


def test_alpha_vantage_rejects_errors_and_unconfigured(monkeypatch):
    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(providers.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(providers, "_client", _no_client)
    assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d")) is None

    monkeypatch.setattr(providers.settings, "ALPHAVANTAGE_KEY", "av-key")
    _install_mock(monkeypatch, lambda request: httpx.Response(200, json={"Note": "rate limit reached"}))
    assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d")) is None
    _install_mock(monkeypatch, lambda request: httpx.Response(200, json={"Information": "premium endpoint"}))
    assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d")) is None
    _install_mock(monkeypatch, lambda request: httpx.Response(200, content=b"<html>oops</html>"))
    assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d")) is None
    _install_mock(monkeypatch, lambda request: httpx.Response(500))
    assert asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d")) is None


# --------------------------------------------------------------------------- #
# Tiingo
# --------------------------------------------------------------------------- #
def test_tiingo_daily_bars_request_and_validation(monkeypatch):
    monkeypatch.setattr(providers.settings, "TIINGO_TOKEN", "tiingo-token")

    def handler(request):
        assert f"{request.url.scheme}://{request.url.host}{request.url.path}" == "https://api.tiingo.com/tiingo/daily/aapl/prices"
        assert request.headers["Authorization"] == "Token tiingo-token"
        assert dict(request.url.params) == {"startDate": "2024-01-02", "endDate": "2024-01-05"}
        return httpx.Response(200, json=[
            {"date": "2024-01-03T00:00:00.000Z", "open": 102, "high": 103, "low": 101, "close": 102.5, "volume": 100},
            {"date": "2024-01-02T00:00:00.000Z", "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 90},
            {"date": "2024-01-04T00:00:00.000Z", "open": None, "high": 1, "low": 1, "close": 1, "volume": 1},
        ])

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.tiingo_ohlcv("AAPL", "2024-01-02", "2024-01-05"))
    assert [b["ts"] for b in bars] == [1704153600, 1704240000]
    assert bars[0]["close"] == 100.5 and bars[1]["close"] == 102.5


def test_tiingo_rejects_errors_and_unconfigured(monkeypatch):
    monkeypatch.setattr(providers, "_client", _no_client)
    assert asyncio.run(providers.tiingo_ohlcv("AAPL", "2024-01-02", "2024-01-05")) is None

    monkeypatch.setattr(providers.settings, "TIINGO_TOKEN", "tiingo-token")
    for response in (
        httpx.Response(403, json={"detail": "Invalid token"}),
        httpx.Response(200, json={"detail": "unexpected object"}),
        httpx.Response(200, json=[]),
        httpx.Response(200, json=[{"date": "2024-01-02", "open": 0, "high": 1, "low": 1, "close": 1}]),
    ):
        _install_mock(monkeypatch, lambda request, r=response: r)
        assert asyncio.run(providers.tiingo_ohlcv("AAPL", "2024-01-02", "2024-01-05")) is None


# --------------------------------------------------------------------------- #
# Finnhub (quote refinement)
# --------------------------------------------------------------------------- #
def test_finnhub_quote_parsing_and_guards(monkeypatch):
    monkeypatch.setattr(providers, "_client", _no_client)
    assert asyncio.run(providers.finnhub_quote("AAPL")) is None

    monkeypatch.setattr(providers.settings, "FINNHUB_API_KEY", "fh-key")

    def handler(request):
        assert f"{request.url.scheme}://{request.url.host}{request.url.path}" == "https://finnhub.io/api/v1/quote"
        assert dict(request.url.params) == {"symbol": "AAPL", "token": "fh-key"}
        return httpx.Response(200, json={
            "c": 189.5, "d": 1.2, "dp": 0.637, "h": 190.1, "l": 187.2,
            "o": 188.0, "pc": 188.3, "t": 1704200000,
        })

    _install_mock(monkeypatch, handler)
    q = asyncio.run(providers.finnhub_quote("AAPL"))
    assert q["price"] == 189.5 and q["change"] == 1.2 and q["change_pct"] == 0.637
    assert q["open"] == 188.0 and q["high"] == 190.1 and q["low"] == 187.2
    assert q["source"] == "finnhub" and q["symbol"] == "AAPL"

    # Missing/zero price is rejected; zero OHL fields fall back to the price.
    def partial_handler(request):
        return httpx.Response(200, json={"c": 50.0, "d": 0.5, "dp": 1.0, "h": 0, "l": None, "o": "bad"})

    _install_mock(monkeypatch, partial_handler)
    partial = asyncio.run(providers.finnhub_quote("AAPL"))
    assert partial["price"] == 50.0
    assert partial["open"] == partial["high"] == partial["low"] == 50.0

    for bad in (
        httpx.Response(200, json={"c": 0, "d": 0, "dp": 0}),
        httpx.Response(200, json={"d": 1.0}),
        httpx.Response(200, json={"c": "nan"}),
        httpx.Response(401, json={"error": "invalid key"}),
        httpx.Response(200, content=b"not json"),
    ):
        _install_mock(monkeypatch, lambda request, r=bad: r)
        assert asyncio.run(providers.finnhub_quote("AAPL")) is None


# --------------------------------------------------------------------------- #
# Trading-engine market-data chain (MarketDataService)
# --------------------------------------------------------------------------- #
def test_market_data_keyed_order_and_fallthrough(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td")
    poly_bars = [{"date": "2024-01-02", "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 100.0}]
    td_bars = [{"date": "2024-01-02", "open": 20.0, "high": 21.0, "low": 19.0, "close": 20.5, "volume": 200.0}]
    calls = []
    state = {"polygon_ok": True}

    async def fake_polygon(symbol, start, end, interval):
        calls.append("polygon")
        return poly_bars if state["polygon_ok"] else None

    async def fake_td(symbol, interval, asset_class=None):
        calls.append("twelvedata")
        return td_bars

    async def yahoo_must_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not run when a keyed provider answers")

    monkeypatch.setattr(providers, "polygon_ohlcv", fake_polygon)
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_td)
    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_yahoo", yahoo_must_not_run)

    first = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert first["source"] == "polygon" and first["data"] == poly_bars
    assert calls == ["polygon"]

    calls.clear()
    state["polygon_ok"] = False
    second = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert second["source"] == "twelvedata" and second["data"] == td_bars
    assert calls == ["polygon", "twelvedata"]


def test_market_data_tiingo_only_daily_and_provider_exception_falls_through(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "TIINGO_TOKEN", "tiingo-token")
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td")
    tiingo_bars = [{"date": "2024-01-02", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}]
    yahoo_bars = [{"date": "2024-01-02", "open": 2.0, "high": 2.0, "low": 2.0, "close": 2.0, "volume": 1.0}]
    calls = []

    async def failing_td(symbol, interval, asset_class=None):
        calls.append("twelvedata")
        raise RuntimeError("vendor down")

    async def fake_tiingo(symbol, start, end):
        calls.append("tiingo")
        return tiingo_bars

    async def fake_yahoo(self, symbol, interval, start, end):
        calls.append("yahoo")
        return yahoo_bars

    monkeypatch.setattr(providers, "twelvedata_ohlcv", failing_td)
    monkeypatch.setattr(providers, "tiingo_ohlcv", fake_tiingo)
    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_yahoo", fake_yahoo)

    intraday = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1h"))
    assert intraday["source"] == "yahoo" and intraday["data"] == yahoo_bars
    # Twelve Data was tried (raised; chain caught it), Tiingo skipped for
    # intraday, Yahoo answered.
    assert calls == ["twelvedata", "yahoo"]

    calls.clear()
    daily = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert daily["source"] == "tiingo" and daily["data"] == tiingo_bars
    assert calls == ["twelvedata", "tiingo"]


def test_market_data_balanced_falls_through_to_yahoo_after_provider_failure(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td")
    yahoo_bars = [{"date": "2024-01-02", "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 100.0}]

    async def failing_td(symbol, interval, asset_class=None):
        raise RuntimeError("vendor down")

    async def fake_yahoo(self, symbol, interval, start, end):
        return yahoo_bars

    monkeypatch.setattr(providers, "twelvedata_ohlcv", failing_td)
    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_yahoo", fake_yahoo)
    result = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert result["source"] == "yahoo" and result["data"] == yahoo_bars


def test_market_data_official_policy_skips_yahoo_and_openbb(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")
    monkeypatch.setattr(settings, "ENABLE_OPENBB", True)
    monkeypatch.setattr(settings, "OPENBB_URL", "http://openbb.invalid")

    async def must_not_run(*args, **kwargs):
        raise AssertionError("unofficial feed must not be called under DATA_FEED_POLICY=official")

    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_yahoo", must_not_run)
    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_openbb", must_not_run)
    result = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert result["source"] == "synthetic"
    assert len(result["data"]) >= 2
    assert {"date", "open", "high", "low", "close", "volume"} <= set(result["data"][0])


def test_market_data_official_policy_crypto_uses_ccxt(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "DATA_FEED_POLICY", "official")
    bars = [{"date": "2024-01-02", "open": 42000.0, "high": 43000.0, "low": 41000.0, "close": 42500.0, "volume": 12.0}]

    async def must_not_run(*args, **kwargs):
        raise AssertionError("Yahoo must not be called under DATA_FEED_POLICY=official")

    async def fake_ccxt(self, symbol, interval, start, end):
        assert symbol == "BTC/USDT"
        return bars

    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_yahoo", must_not_run)
    monkeypatch.setattr(market_data_module.MarketDataService, "_fetch_ccxt", fake_ccxt)
    result = asyncio.run(_service().get_ohlcv("BTC/USDT", "2024-01-01", "2024-01-05", "1d"))
    assert result["source"] == "ccxt" and result["data"] == bars


def test_market_data_live_data_disabled_returns_synthetic_without_network(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ENABLE_LIVE_DATA", False)
    monkeypatch.setattr(settings, "POLYGON_API_KEY", "pk")

    async def must_not_run(*args, **kwargs):
        raise AssertionError("No provider call when ENABLE_LIVE_DATA=false")

    monkeypatch.setattr(providers, "polygon_ohlcv", must_not_run)
    result = asyncio.run(_service().get_ohlcv("AAPL", "2024-01-01", "2024-01-05", "1d"))
    assert result["source"] == "synthetic"
    assert len(result["data"]) >= 2


def test_twelvedata_crypto_usdt_retries_usd_pair(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "TWELVEDATA_API_KEY", "td-test")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/time_series"
        symbol = request.url.params.get("symbol")
        calls.append(symbol)
        if symbol == "BTC/USDT":
            return httpx.Response(200, json={"status": "error", "message": "not found"})
        return httpx.Response(200, json={
            "status": "ok",
            "values": [{
                "datetime": "2024-01-02", "open": "100", "high": "110",
                "low": "90", "close": "105", "volume": "10",
            }],
        })

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.twelvedata_ohlcv("BTC/USDT", "1d", asset_class="crypto"))
    assert calls == ["BTC/USDT", "BTC/USD"]
    assert bars and bars[0]["close"] == 105.0


def test_twelvedata_bounded_window_sends_dates_and_bounded_outputsize(monkeypatch):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"status": "ok", "values": [
            {"datetime": "2024-01-09", "open": "1", "high": "2", "low": "0.5", "close": "1.5", "volume": "10"},
        ]})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.twelvedata_ohlcv(
        "AAPL", "1d", asset_class="stock", start="2024-01-02", end="2024-01-09"
    ))
    assert bars and bars[0]["close"] == 1.5
    assert seen[0]["start_date"] == "2024-01-02" and seen[0]["end_date"] == "2024-01-09"
    # Tiny bounded window: nowhere near the 5000-row default.
    assert 30 <= int(seen[0]["outputsize"]) < 100

    # A one-year screener window stays well under 5000 but covers ~250 trading days.
    bars2 = asyncio.run(providers.twelvedata_ohlcv(
        "AAPL", "1d", asset_class="stock", start="2024-01-01", end="2024-12-31"
    ))
    assert bars2
    assert 250 <= int(seen[1]["outputsize"]) <= 320
    assert seen[1]["start_date"] == "2024-01-01" and seen[1]["end_date"] == "2024-12-31"


def test_twelvedata_rate_limit_records_backoff_and_skips_usd_retry(monkeypatch):
    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    requests = _install_mock(
        monkeypatch,
        lambda request: httpx.Response(429, json={"status": "error", "code": 429}),
    )
    assert asyncio.run(providers.twelvedata_ohlcv("BTC/USDT", "1d", asset_class="crypto")) is None
    assert len(requests) == 1  # throttled: do not retry the BTC/USD candidate
    assert providers.rate_limit_remaining("twelvedata") > 0


def test_twelvedata_error_body_rate_limit_marks_backoff(monkeypatch):
    from app.services import key_pool

    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-key")
    requests = _install_mock(
        monkeypatch,
        lambda request: httpx.Response(200, json={
            "status": "error", "code": 429,
            "message": (
                "You have run out of API credits for the current minute. "
                "9 API credits were used, with the current limit being 8. "
                "Wait for the next minute or consider switching to a higher tier plan."
            ),
        }),
    )
    assert asyncio.run(providers.twelvedata_ohlcv("BTC/USDT", "1d", asset_class="crypto")) is None
    assert len(requests) == 1  # throttled: USD-pair retry must be skipped too
    assert providers.rate_limit_remaining("twelvedata") > 0
    # Per-minute throttle: a short cooldown, never a lockout until UTC midnight.
    state = key_pool.cooldown_state("TWELVEDATA_API_KEY", "td-key")
    assert state["cooldown_reason"] == "rate_limit"
    assert 0 < state["cooldown_seconds"] <= 60


def test_extra_only_key_marks_provider_configured(monkeypatch):
    monkeypatch.setattr(providers.settings, "POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY_2", "poly-extra-only")
    assert providers.configured_providers() == ["polygon"]


def test_twelvedata_rotates_to_next_key_and_skips_only_when_all_cool(monkeypatch):
    from app.services import key_pool

    monkeypatch.setattr(providers.settings, "TWELVEDATA_API_KEY", "td-primary")
    monkeypatch.setenv("TWELVEDATA_API_KEY_2", "td-second")
    seen = []

    def handler(request):
        key = request.url.params.get("apikey")
        seen.append(key)
        if key == "td-primary":
            return httpx.Response(200, json={
                "status": "error", "code": 429,
                "message": "You have run out of API credits for the day.",
            })
        return httpx.Response(200, json={"status": "ok", "values": [
            {"datetime": "2024-01-02", "open": "100", "high": "101", "low": "99", "close": "100.5", "volume": "10"},
        ]})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock"))
    assert bars and bars[0]["close"] == 100.5
    assert seen == ["td-primary", "td-second"]
    assert key_pool.cooldown_state("TWELVEDATA_API_KEY", "td-primary")["cooldown_reason"] == "quota"
    assert key_pool.cooldown_state("TWELVEDATA_API_KEY", "td-second")["cooldown_seconds"] == 0

    # Throttle the remaining key too: the provider must be skipped without HTTP.
    seen.clear()
    key_pool.note_failure("TWELVEDATA_API_KEY", "td-second", status_code=429, text="rate limit")
    assert asyncio.run(providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")) is None
    assert seen == []
    assert providers.rate_limit_remaining("twelvedata") > 0
    assert providers._provider_keys("twelvedata") == []


def test_alpha_vantage_compact_requests_free_window_directly(monkeypatch):
    monkeypatch.setattr(providers.settings, "ALPHAVANTAGE_KEY", "av-key")
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"Time Series (Daily)": {
            "2024-01-03": {"1. open": "102", "2. high": "103", "3. low": "101", "4. close": "102.5", "5. volume": "100"},
        }})

    _install_mock(monkeypatch, handler)
    bars = asyncio.run(providers.alpha_vantage_ohlcv("AAPL", "1d", compact=True))
    assert len(seen) == 1 and seen[0]["outputsize"] == "compact"
    assert bars and bars[0]["close"] == 102.5


def test_provider_supports_mirrors_vendor_guards():
    assert providers.provider_supports("twelvedata", "stock", "AAPL")
    assert providers.provider_supports("twelvedata", "forex", "XAUUSD")
    assert not providers.provider_supports("twelvedata", "index", "^GSPC")
    assert not providers.provider_supports("polygon", "commodity", "GC=F")
    assert providers.provider_supports("polygon", "forex", "XAUUSD")
    assert not providers.provider_supports("polygon", "crypto", "BTC/USDT")
    assert not providers.provider_supports("alpaca", "forex", "EURUSD")
    assert not providers.provider_supports("alpaca", "crypto", "BTC/USDT")
    assert providers.provider_supports("alpaca", "crypto", "BTC/USD")
    assert providers.provider_supports("alpaca", "stock", "AAPL")
    assert not providers.provider_supports("alpaca", "stock", "0700.HK")
    assert not providers.provider_supports("tiingo", "index", "^GSPC")
    assert not providers.provider_supports("alphavantage", "crypto", "BTC/USDT")
    assert providers.provider_supports("alphavantage", "stock", "AAPL")


def test_provider_client_caps_connect_timeout(monkeypatch):
    async def check(data_timeout):
        monkeypatch.setattr(providers.settings, "DATA_TIMEOUT_SECONDS", data_timeout)
        client = providers._client()
        try:
            assert client.timeout.connect <= 3.0
            assert client.timeout.connect <= data_timeout
            assert client.timeout.read == data_timeout
        finally:
            await client.aclose()

    asyncio.run(check(10.0))
    asyncio.run(check(1.5))


def test_provider_client_is_shared_per_loop_and_preload_builds_tls_once(monkeypatch):
    import ssl

    context = ssl.create_default_context()
    calls = {"ssl": 0, "client": 0}

    def fake_create_ssl_context(*args, **kwargs):
        calls["ssl"] += 1
        return context

    real_async_client = providers.httpx.AsyncClient

    def counting_async_client(*args, **kwargs):
        calls["client"] += 1
        return real_async_client(*args, **kwargs)

    for attr, value in {
        "_SSL_CONTEXT": None,
        "_SHARED_CLIENT": None,
        "_SHARED_CLIENT_LOOP": None,
        "_SHARED_CLIENT_TIMEOUT": None,
    }.items():
        monkeypatch.setattr(providers, attr, value)
    monkeypatch.setattr(providers.httpx, "create_ssl_context", fake_create_ssl_context)
    monkeypatch.setattr(providers.httpx, "AsyncClient", counting_async_client)
    monkeypatch.setattr(providers.settings, "DATA_TIMEOUT_SECONDS", 10.0)

    seen = {}

    async def first_loop():
        providers.preload_provider_clients()
        assert providers.shared_ssl_context() is context
        # Entering/exiting provider blocks must reuse one client and must not
        # close it when a block exits.
        async with providers._client() as first:
            pass
        async with providers._client() as second:
            assert first is second
        assert not first.is_closed
        seen["first"] = first

    asyncio.run(first_loop())
    assert calls["ssl"] == 1
    assert calls["client"] == 1

    # A different event loop gets its own client bound to that loop; shutdown
    # closes the shared client.
    async def second_loop():
        providers.preload_provider_clients()
        async with providers._client() as other:
            assert other is not seen["first"]
            assert not other.is_closed
        await providers.close_provider_clients()
        assert other.is_closed

    asyncio.run(second_loop())
    assert calls["ssl"] == 1  # TLS context remains process-wide
    assert calls["client"] == 2

    async def cleanup():
        try:
            await seen["first"].aclose()
        except Exception:
            pass

    asyncio.run(cleanup())


# --------------------------------------------------------------------------- #
# Real-time quote path (Finnhub for stocks/ETFs, Binance for crypto)
# --------------------------------------------------------------------------- #
def test_binance_pair_mapping():
    assert providers._binance_pair("BTC/USDT") == "BTCUSDT"
    assert providers._binance_pair("ethusdt") == "ETHUSDT"
    assert providers._binance_pair("SOL-USDT") == "SOLUSDT"
    assert providers._binance_pair("BTCUSD") == "BTCUSD"
    assert providers._binance_pair("/USDT") is None


@pytest.mark.asyncio
async def test_binance_ticker_maps_symbol_and_parses(monkeypatch):
    requests = _install_mock(
        monkeypatch,
        lambda req: httpx.Response(200, json={
            "symbol": "BTCUSDT", "lastPrice": "97000.0", "priceChange": "500.0",
            "priceChangePercent": "0.517", "openPrice": "96500.0",
            "highPrice": "97500.0", "lowPrice": "96000.0", "volume": "1200.5",
        }),
    )
    q = await providers.binance_ticker("BTC/USDT")
    assert q is not None
    assert q["source"] == "binance"
    assert q["price"] == 97000.0
    assert q["change_pct"] == 0.517
    assert q["volume"] == 1200.5
    assert requests[0].url.path.endswith("/api/v3/ticker/24hr")
    assert requests[0].url.params["symbol"] == "BTCUSDT"


@pytest.mark.asyncio
async def test_binance_ticker_none_when_pair_unmappable(monkeypatch):
    monkeypatch.setattr(providers, "_client", _no_client)
    assert await providers.binance_ticker("/USDT") is None


@pytest.mark.asyncio
async def test_market_quote_prefers_live_finnhub_for_stocks(monkeypatch):
    async def fake_finnhub(symbol):
        assert symbol == "AAPL"
        return {
            "symbol": "AAPL", "price": 226.4, "change": 1.2, "change_pct": 0.53,
            "open": 225.0, "high": 227.0, "low": 224.5, "source": "finnhub",
        }

    async def never_ohlcv(*args, **kwargs):
        raise AssertionError("daily-bar fallback must not run when a live feed answered")

    monkeypatch.setattr(providers, "finnhub_quote", fake_finnhub)
    monkeypatch.setattr(market_data_module.MarketDataService, "get_ohlcv", never_ohlcv)
    q = await _service().get_quote("AAPL")
    assert q["source"] == "finnhub"
    assert q["price"] == round(226.4, 6)
    assert q["change_pct"] == round(0.53, 4)
    assert q["fetched_at"] > 0


@pytest.mark.asyncio
async def test_market_quote_prefers_live_binance_for_crypto(monkeypatch):
    async def fake_binance(symbol):
        assert symbol == "BTC/USDT"
        return {
            "symbol": "BTC/USDT", "price": 97000.0, "change": 500.0, "change_pct": 0.52,
            "open": 96500.0, "high": 97500.0, "low": 96000.0, "volume": 1200.0, "source": "binance",
        }

    monkeypatch.setattr(providers, "binance_ticker", fake_binance)
    q = await _service().get_quote("BTC/USDT")
    assert q["source"] == "binance"
    assert q["price"] == 97000.0


@pytest.mark.asyncio
async def test_market_quote_falls_back_to_daily_bars(monkeypatch):
    async def none_quote(*args, **kwargs):
        return None

    monkeypatch.setattr(providers, "finnhub_quote", none_quote)
    monkeypatch.setattr(providers, "binance_ticker", none_quote)
    svc = _service()

    async def no_network(*args, **kwargs):
        return None

    monkeypatch.setattr(svc, "_fetch_yahoo", no_network)
    monkeypatch.setattr(svc, "_fetch_ccxt", no_network)
    monkeypatch.setattr(svc, "_fetch_openbb", no_network)
    q = await svc.get_quote("AAPL")
    assert q["source"] == "synthetic"
    assert q["price"] > 0


@pytest.mark.asyncio
async def test_market_quote_holds_last_live_when_feed_fails(monkeypatch):
    calls = {"n": 0}

    async def flaky_finnhub(symbol):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "symbol": "AAPL", "price": 226.4, "change": 1.2, "change_pct": 0.53,
                "open": 225.0, "high": 227.0, "low": 224.5, "source": "finnhub",
            }
        return None

    async def never_ohlcv(*args, **kwargs):
        raise AssertionError("delayed daily fallback must not run while a last live quote is held")

    monkeypatch.setattr(providers, "finnhub_quote", flaky_finnhub)
    monkeypatch.setattr(market_data_module.MarketDataService, "get_ohlcv", never_ohlcv)
    svc = _service()
    first = await svc.get_quote("AAPL")
    assert first["source"] == "finnhub" and first["price"] == round(226.4, 6)
    # Expire the short quote cache but keep the held live value.
    svc._mem.pop(svc._key("quote", "AAPL"), None)
    second = await svc.get_quote("AAPL")
    assert second["source"] == "finnhub"
    assert second["price"] == round(226.4, 6)
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_refine_quote_overlays_live_price_when_bars_stale(monkeypatch):
    from app.services import chart_data

    async def fake_finnhub(symbol):
        assert symbol == "AAPL"
        return {
            "symbol": "AAPL", "price": 226.4, "change": 1.2, "change_pct": 0.53,
            "open": 225.0, "high": 227.0, "low": 224.5, "source": "finnhub",
        }

    monkeypatch.setattr(providers, "finnhub_quote", fake_finnhub)
    monkeypatch.setattr(providers.settings, "FINNHUB_API_KEY", "fh-key")
    payload = {
        "live": True, "source": "twelvedata", "interval": "1d", "age_seconds": 90_000,
        "precision": 2,
        "quote": {"price": 224.0, "change": 0.0, "change_pct": 0.0, "prev_close": 224.0,
                  "open": 224.0, "high": 225.0, "low": 223.0, "volume": 0, "updated_at": 0},
    }
    info = {"symbol": "AAPL", "asset_class": "stock"}
    await chart_data._refine_quote_with_finnhub(payload, info)
    assert payload["quote"]["price"] == 226.4
    assert payload["quote"]["source"] == "finnhub"


@pytest.mark.asyncio
async def test_refine_quote_skips_when_bars_fresh(monkeypatch):
    from app.services import chart_data

    calls = {"n": 0}

    async def fake_finnhub(symbol):
        calls["n"] += 1
        return {"price": 999.0, "source": "finnhub"}

    monkeypatch.setattr(providers, "finnhub_quote", fake_finnhub)
    monkeypatch.setattr(providers.settings, "FINNHUB_API_KEY", "fh-key")
    for interval, age in (("1d", 100), ("15m", 60)):
        payload = {
            "live": True, "source": "twelvedata", "interval": interval, "age_seconds": age,
            "precision": 2, "quote": {"price": 224.0, "source": "bars"},
        }
        await chart_data._refine_quote_with_finnhub(payload, {"symbol": "AAPL", "asset_class": "stock"})
        assert payload["quote"]["price"] == 224.0
    assert calls["n"] == 0


# --------------------------------------------------------------------------- #
# Today's session bar (charts must end on TODAY like TradingView)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_binance_daily_bar_returns_current_kline(monkeypatch):
    requests = _install_mock(
        monkeypatch,
        lambda req: httpx.Response(200, json=[
            [1750000000000, "95500.0", "97000.0", "94000.0", "96500.0", "900.0", 1750086399999],
            [1750086400000, "96500.0", "98200.0", "96000.0", "97800.5", "1500.25", 1750172799999],
        ]),
    )
    bar = await providers.binance_daily_bar("BTC/USDT")
    assert bar is not None
    assert bar["source"] == "binance"
    assert bar["close"] == 97800.5
    assert bar["high"] == 98200.0
    assert bar["volume"] == 1500.25
    assert requests[0].url.path.endswith("/api/v3/klines")
    assert requests[0].url.params["symbol"] == "BTCUSDT"
    assert requests[0].url.params["interval"] == "1d"


@pytest.mark.asyncio
async def test_session_bar_appended_when_last_bar_is_yesterday(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.services import chart_data

    async def fake_finnhub(symbol):
        assert symbol == "AAPL"
        return {
            "symbol": "AAPL", "price": 226.4, "change": 1.2, "change_pct": 0.53,
            "open": 225.0, "high": 227.0, "low": 224.5, "source": "finnhub",
        }

    monkeypatch.setattr(providers, "finnhub_quote", fake_finnhub)
    monkeypatch.setattr(providers.settings, "FINNHUB_API_KEY", "fh-key")
    # Fixed regular-session Wednesday: the session-bar logic intentionally
    # skips weekends and US market holidays, so using the real current date
    # made this test fail whenever it ran on a weekend or holiday.
    fixed_now = datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc)
    yesterday_ts = int((fixed_now - timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    payload = {
        "live": True, "source": "twelvedata", "interval": "1d", "age_seconds": 100_000,
        "precision": 2,
        "bars": [{"time": yesterday_ts, "open": 224.0, "high": 225.0, "low": 223.0,
                  "close": 224.0, "volume": 1000.0}],
        "quote": {"price": 224.0, "source": "twelvedata"},
    }
    info = {"symbol": "AAPL", "asset_class": "stock"}
    await chart_data._ensure_current_session_bar(payload, info, now=fixed_now)
    assert payload["bars"][-1]["time"] == "2026-06-10"
    assert payload["bars"][-1]["close"] == 226.4
    assert payload["quote"]["price"] == 226.4
    assert payload["quote"]["source"] == "finnhub"
    assert payload["live_session_bar"] is True
    assert payload["delayed"] is False


@pytest.mark.asyncio
async def test_session_bar_uses_binance_kline_for_crypto(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.services import chart_data

    async def fake_binance_bar(symbol):
        assert symbol == "BTC/USDT"
        return {"symbol": "BTC/USDT", "time": 1750086400, "open": 96500.0, "high": 98200.0,
                "low": 96000.0, "close": 97800.5, "volume": 1500.25, "source": "binance"}

    monkeypatch.setattr(providers, "binance_daily_bar", fake_binance_bar)
    yesterday_ts = int((datetime.now(timezone.utc) - timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    payload = {
        "live": True, "source": "twelvedata", "interval": "1d", "age_seconds": 100_000,
        "precision": 2,
        "bars": [{"time": yesterday_ts, "open": 95000.0, "high": 96000.0, "low": 94000.0,
                  "close": 95000.0, "volume": 800.0}],
        "quote": {"price": 95000.0, "source": "twelvedata"},
    }
    info = {"symbol": "BTC/USDT", "asset_class": "crypto"}
    await chart_data._ensure_current_session_bar(payload, info)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert payload["bars"][-1]["time"] == today
    assert payload["bars"][-1]["close"] == 97800.5
    assert payload["quote"]["source"] == "binance"


@pytest.mark.asyncio
async def test_session_bar_noop_when_series_ends_today(monkeypatch):
    from datetime import datetime, timezone

    from app.services import chart_data

    async def must_not_run(*args, **kwargs):
        raise AssertionError("live session fetch must not run when the series ends today")

    monkeypatch.setattr(providers, "finnhub_quote", must_not_run)
    today_ts = int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    payload = {
        "live": True, "source": "twelvedata", "interval": "1d", "age_seconds": 100,
        "precision": 2,
        "bars": [{"time": today_ts, "open": 224.0, "high": 225.0, "low": 223.0,
                  "close": 224.0, "volume": 1000.0}],
        "quote": {"price": 224.0, "source": "twelvedata"},
    }
    await chart_data._ensure_current_session_bar(payload, {"symbol": "AAPL", "asset_class": "stock"})
    assert len(payload["bars"]) == 1
    assert "live_session_bar" not in payload
