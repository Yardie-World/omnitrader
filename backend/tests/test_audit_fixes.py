"""Regression tests for the block-by-block service-layer audit fixes.

Each test pins one root cause fixed in this pass so it cannot silently return.
"""
import asyncio
import logging
import time

import numpy as np
import pandas as pd
import pytest

from app.services import analytics, chart_data, llm_client, ml_model
from app.services import llm_providers
from app.services.backtest_engine import _extract_trades, walk_forward
from app.services.execution import manager as exec_manager
from app.services.execution.base import Broker
from app.services.market_data import MarketDataService
from app.services.portfolio_optimizer import _clean
from app.services.provider_secrets import SecretDecryptError
from app.services.signal_engine import generate_series
from app.utils.logging import _RedactFilter


def _frame(n: int = 400, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2021-01-04", periods=n, freq="B")
    close = 100.0 + np.cumsum(rng.normal(0, 1.0, n))
    return pd.DataFrame(
        {
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": rng.integers(1_000, 5_000, n).astype(float),
        },
        index=idx,
    )


def test_analytics_single_sample_is_finite_not_nan():
    one = pd.Series([0.01])
    # NaN must never escape to JSON (Starlette serialises with allow_nan=False).
    assert analytics.sharpe(one) == 0.0
    assert analytics.volatility(one) == 0.0
    stats = analytics.summarize(one, pd.Series([100.0]))
    assert np.isfinite(stats["sharpe"])
    assert np.isfinite(stats["volatility_pct"])
    assert np.isfinite(stats["sortino"])


def test_build_dataset_drops_unrealised_tail_rows():
    df = _frame(300)
    horizon = 5
    X, y = ml_model.build_dataset(df, horizon)
    assert len(X) > 0 and len(X) == len(y)
    # No fabricated labels: labels are clean and the last usable row must leave
    # at least `horizon` tail bars (previously they were labelled as "down").
    assert not y.isna().any()
    last_pos = df.index.get_loc(X.index[-1])
    assert last_pos <= len(df) - 1 - horizon


def test_walk_forward_applies_transaction_costs():
    df = _frame(700)
    free = walk_forward(df, strategy="ensemble", n_splits=5, fee_bps=0.0, slippage_bps=0.0)
    costly = walk_forward(df, strategy="ensemble", n_splits=5, fee_bps=50.0, slippage_bps=50.0)
    assert costly["oos_return_pct"] <= free["oos_return_pct"] + 1e-9


def test_clean_weights_sum_to_one_and_drop_tiny():
    weights = _clean(np.array([0.5, 0.3, 0.00001]), ["a", "b", "c"])
    assert "c" not in weights
    assert abs(sum(weights.values()) - 1.0) < 0.01


def test_log_filter_redacts_lazy_arguments():
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "token=%s", ("sk-abcdefghijklmnop1234",), None
    )
    _RedactFilter().filter(record)
    rendered = record.getMessage()
    assert "sk-abcdefghijklmnop1234" not in rendered
    assert "REDACTED" in rendered


@pytest.mark.asyncio
async def test_market_data_memory_cache_is_bounded(monkeypatch):
    svc = MarketDataService()

    async def _no_redis():
        return None

    monkeypatch.setattr(svc, "_get_redis", _no_redis)
    monkeypatch.setattr(svc, "_MEM_MAX", 10)
    for i in range(60):
        await svc._cache_set(f"k{i}", i, 60)
    assert len(svc._mem) <= 10


# --------------------------------------------------------------------------- #
# C1 — SSRF DNS-rebinding protection (connection pinning)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_resolve_validated_ip_pins_public_and_blocks_private(monkeypatch):
    import httpx  # noqa: F401  (ensures httpx import path is exercised)

    async def public(host, port):
        return ["93.184.216.34"]

    monkeypatch.setattr(llm_client, "_resolve_host_ips", public)
    monkeypatch.setattr(llm_client.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    assert await llm_client.resolve_validated_ip("https://api.example.test/v1") == "93.184.216.34"

    async def private(host, port):
        return ["10.0.0.5"]

    monkeypatch.setattr(llm_client, "_resolve_host_ips", private)
    with pytest.raises(llm_client.LLMError):
        await llm_client.resolve_validated_ip("https://api.example.test/v1")

    # Literal IP hosts are validated without DNS and return None (nothing to pin).
    async def unexpected(host, port):
        raise AssertionError("DNS must not be called for literal IP hosts")

    monkeypatch.setattr(llm_client, "_resolve_host_ips", unexpected)
    monkeypatch.setattr(llm_client.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)
    assert await llm_client.resolve_validated_ip("https://93.184.216.34/v1") is None


@pytest.mark.asyncio
async def test_pinned_transport_connects_to_validated_ip(monkeypatch):
    import httpx

    captured = {}

    async def fake_super(self, request):
        captured["host"] = request.url.host
        captured["host_header"] = request.headers.get("host")
        captured["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, json={})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_super)
    transport = llm_client._PinnedTransport("api.example.com", "93.184.216.34")
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions", json={"a": 1})
    resp = await transport.handle_async_request(request)
    assert resp.status_code == 200
    # The socket connects to the validated IP while Host/SNI stay the hostname.
    assert captured["host"] == "93.184.216.34"
    assert captured["host_header"] == "api.example.com"
    assert captured["sni"] == "api.example.com"
    # A literal-IP base URL yields no transport to pin.
    assert llm_client._pinned_transport("https://93.184.216.34/v1", "93.184.216.34") is None


# --------------------------------------------------------------------------- #
# A5 — live broker client lifecycle
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_get_broker_is_cached_and_closed(monkeypatch):
    created = {"n": 0}

    class FakeBroker(Broker):
        name = "alpaca"

        def __init__(self):
            created["n"] += 1
            self.closed = False

        async def submit_order(self, req):  # pragma: no cover - unused
            raise AssertionError("unused")

        async def cancel_order(self, order_id):
            return True

        async def get_account(self):  # pragma: no cover - unused
            raise AssertionError("unused")

        async def get_positions(self):
            return []

        async def close(self):
            self.closed = True

    monkeypatch.setattr(exec_manager, "AlpacaBroker", FakeBroker)
    monkeypatch.setattr(exec_manager, "_BROKER_CACHE", {})
    first = exec_manager.get_broker("alpaca")
    second = exec_manager.get_broker("alpaca")
    assert first is second and created["n"] == 1
    await exec_manager.close_brokers()
    assert first.closed is True
    assert exec_manager._BROKER_CACHE == {}


# --------------------------------------------------------------------------- #
# B4 — synthetic series stable per calendar date
# --------------------------------------------------------------------------- #
def test_synthetic_bars_are_stable_per_date():
    wide = MarketDataService.synthetic_bars("AAPL", "2023-01-02", "2024-03-01", "1d")
    narrow = MarketDataService.synthetic_bars("AAPL", "2024-01-02", "2024-03-01", "1d")
    wide_by_date = {b["date"]: b["close"] for b in wide}
    narrow_by_date = {b["date"]: b["close"] for b in narrow}
    common = set(wide_by_date) & set(narrow_by_date)
    assert common
    assert all(wide_by_date[d] == narrow_by_date[d] for d in common)


# --------------------------------------------------------------------------- #
# B5 — scalar sentiment is applied to the latest bar only (no look-ahead)
# --------------------------------------------------------------------------- #
def test_scalar_sentiment_is_latest_bar_only():
    df = _frame(200)
    out = generate_series(df, sentiment=0.9)
    assert "sig_sentiment" in out.columns
    assert out["sig_sentiment"].iloc[:-1].abs().sum() == 0
    assert out["sig_sentiment"].iloc[-1] == pytest.approx(0.9)


# --------------------------------------------------------------------------- #
# B6 — predict_latest is available and bounded on a normal series
# --------------------------------------------------------------------------- #
def test_predict_latest_available_and_bounded():
    df = _frame(400)
    out = ml_model.predict_latest(df, horizon=5)
    assert out["available"] is True
    assert 0.0 <= out["probability"] <= 1.0


# --------------------------------------------------------------------------- #
# A6 — total return uses the full compounded returns (not equity[0])
# --------------------------------------------------------------------------- #
def test_summarize_total_return_uses_full_returns():
    rets = pd.Series([0.10, 0.0, 0.0])
    equity = 100.0 * (1 + rets).cumprod()
    stats = analytics.summarize(rets, equity, [])
    assert stats["total_return_pct"] == pytest.approx(10.0, abs=0.01)


# --------------------------------------------------------------------------- #
# A10 — trade stats include the exit transaction cost
# --------------------------------------------------------------------------- #
def test_extract_trades_includes_exit_cost():
    net = pd.Series([0.01, 0.02, -0.005])
    direction = pd.Series([1.0, 1.0, 0.0])
    trades = _extract_trades(net, direction)
    assert len(trades) == 1
    assert trades[0] == pytest.approx((1.01 * 1.02 * 0.995) - 1, rel=1e-9)


# --------------------------------------------------------------------------- #
# B9 — inline background tasks keep a strong reference
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_spawn_inline_keeps_reference_then_discards():
    from app.workers import tasks as worker_tasks

    ran = []

    async def work():
        ran.append(1)

    before = len(worker_tasks._inline_tasks)
    worker_tasks._spawn_inline(work())
    assert len(worker_tasks._inline_tasks) == before + 1
    await asyncio.sleep(0.05)
    assert ran == [1]
    assert len(worker_tasks._inline_tasks) == before


# --------------------------------------------------------------------------- #
# C5 — undecryptable stored headers surface instead of being silently dropped
# --------------------------------------------------------------------------- #
def test_corrupted_headers_surface_as_secret_error():
    class Row:
        name = "x"
        kind = "openai_compatible"
        base_url = "https://api.example.com/v1"
        model = "m"
        auth_style = "bearer"
        auth_header = ""
        auth_prefix = ""
        api_key_enc = ""
        key_hint = ""
        headers_enc = "v1:not-a-real-token"

    with pytest.raises(SecretDecryptError):
        llm_providers.row_to_config(Row())


# --------------------------------------------------------------------------- #
# Latency — the keyed-provider chain is hard time-bounded
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_provider_chain_is_time_bounded(monkeypatch):
    from app.services import providers as prov

    monkeypatch.setattr(chart_data.settings, "ENABLE_LIVE_DATA", True)
    monkeypatch.setattr(prov, "configured_providers", lambda: ["twelvedata"])
    monkeypatch.setattr(chart_data, "PROVIDER_CALL_TIMEOUT", 0.05)
    monkeypatch.setattr(chart_data, "PROVIDER_BUDGET_SECONDS", 0.2)

    async def _hang(*args, **kwargs):
        await asyncio.sleep(5)
        return None

    monkeypatch.setattr(prov, "twelvedata_ohlcv", _hang)

    started = time.perf_counter()
    bars, source, _meta = await chart_data._provider_chart("XAUUSD", "1d")
    elapsed = time.perf_counter() - started
    assert bars is None
    assert elapsed < 2.0  # a hanging provider cannot stall the chain

