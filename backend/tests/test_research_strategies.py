"""Tests for the evidence-based indicator/strategy expansion.

Covers: new causal indicators, Strategy Lab catalog coverage, rules using the
new indicators, every new strategy in the vectorised + event-driven engines,
and optimizer schema/grid integrity for the new strategies.
"""
import numpy as np
import pandas as pd
import pytest

from app.services import strategy_rules
from app.services.advanced_backtest import run_advanced_backtest
from app.services.backtest_engine import STRATEGY_CATALOG, run_backtest
from app.services.backtest_optimizer import MAX_CANDIDATES, PARAM_SCHEMAS, _build_candidates
from app.services.features import compute_features

NEW_STRATEGIES = [
    "supertrend",
    "donchian",
    "rsi2",
    "macd_trend",
    "adx_trend",
    "keltner_breakout",
    "trend_momentum",
]


def _frame(n: int = 520, seed: int = 11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2023-01-02", periods=n, freq="B")
    drift = 0.0004
    ret = rng.normal(drift, 0.018, n)
    close = 100.0 * np.exp(np.cumsum(ret))
    high = close * (1 + np.abs(rng.normal(0, 0.008, n)))
    low = close * (1 - np.abs(rng.normal(0, 0.008, n)))
    open_ = np.r_[close[0], close[:-1]]
    vol = rng.uniform(1e5, 2e6, n)
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum.reduce([open_, close, high]),
            "low": np.minimum.reduce([open_, close, low]),
            "close": close,
            "volume": vol,
        },
        index=idx,
    )


def test_every_rule_indicator_exists_in_feature_frame():
    frame = compute_features(_frame(320))
    missing = set(strategy_rules.INDICATOR_CATALOG) - set(frame.columns)
    assert missing == set()
    # New researched indicators are present and finite on a long enough series.
    for col in (
        "ema_20", "ema_50", "rsi_2", "adx_14", "plus_di_14", "minus_di_14",
        "stoch_k_14", "stoch_d_14", "williams_r_14", "cci_20", "mfi_14",
        "obv", "obv_ema_20", "vwap_20", "donchian_upper_20", "donchian_lower_20",
        "donchian_mid_20", "keltner_upper_20", "keltner_mid_20", "keltner_lower_20",
        "supertrend", "supertrend_dir", "ichi_tenkan_9", "ichi_kijun_26",
        "ichi_span_a", "ichi_span_b", "volume_sma_20", "volume_ratio_20",
    ):
        assert col in frame.columns, col
        assert np.isfinite(frame[col].iloc[-1]), f"{col} not finite"


def test_new_indicators_are_causal():
    """Truncating future bars must not change earlier indicator values."""
    full = compute_features(_frame(360))
    cut = 300
    part = compute_features(_frame(360).iloc[:cut])
    cols = [
        "adx_14", "plus_di_14", "minus_di_14", "rsi_2", "stoch_k_14",
        "mfi_14", "obv", "vwap_20", "donchian_upper_20", "keltner_upper_20",
        "supertrend", "supertrend_dir", "ichi_span_a", "volume_ratio_20",
    ]
    for col in cols:
        a = full[col].iloc[:cut].to_numpy(dtype=float)
        b = part[col].to_numpy(dtype=float)
        np.testing.assert_allclose(a, b, rtol=1e-9, atol=1e-9, equal_nan=True, err_msg=col)


def test_rules_can_use_new_indicators():
    rules = {
        "name": "Supertrend + ADX + RSI-2",
        "long_entry": {
            "all": [
                {"left": "supertrend_dir", "op": "gt", "right": 0},
                {"left": "adx_14", "op": "gte", "right": 20},
                {"left": "close", "op": "gt", "right": "ema_50"},
            ]
        },
        "long_exit": {
            "any": [
                {"left": "supertrend_dir", "op": "lt", "right": 0},
                {"left": "rsi_2", "op": "gt", "right": 80},
            ]
        },
        "allow_short": False,
    }
    normalized = strategy_rules.validate_rules(rules)
    assert "supertrend_dir" in strategy_rules.describe_rules(normalized)
    frame = compute_features(_frame(420))
    directions = strategy_rules.evaluate_rules(frame, normalized)
    assert set(directions.unique()) <= {-1.0, 0.0, 1.0}
    assert float(directions.abs().sum()) > 0


@pytest.mark.parametrize("strategy", NEW_STRATEGIES)
def test_new_strategy_in_catalog_has_optimizer_schema(strategy):
    assert strategy in STRATEGY_CATALOG
    assert strategy in PARAM_SCHEMAS
    schema = PARAM_SCHEMAS[strategy]
    for spec in schema:
        assert spec["default"] in spec["values"]
    candidates = _build_candidates(strategy, {}, None)
    assert 1 <= len(candidates) <= MAX_CANDIDATES
    defaults = {spec["name"]: spec["default"] for spec in schema}
    assert defaults in candidates


@pytest.mark.parametrize("strategy", NEW_STRATEGIES)
def test_new_strategy_runs_vectorized_and_event_driven(strategy):
    df = _frame(520)
    res = run_backtest(df, strategy=strategy, include_curve=True)
    for key in ("sharpe", "max_drawdown_pct", "total_return_pct", "final_equity"):
        assert np.isfinite(res[key]), f"{key} not finite for {strategy}"
    adv = run_advanced_backtest(df, strategy=strategy, monte_carlo=False)
    assert "error" not in adv
    metrics = adv["metrics"]
    assert np.isfinite(metrics["sharpe"])
    assert metrics["trades"] >= 1, f"{strategy} generated no trades on 520 bars"


def test_new_strategy_long_only_respected():
    df = _frame(520)
    for strategy in ("donchian", "supertrend", "rsi2", "keltner_breakout"):
        res = run_backtest(df, strategy=strategy)
        assert np.isfinite(res["sharpe"])
    # Explicit long-only check through the event-driven engine config.
    adv = run_advanced_backtest(
        df, strategy="donchian", config={"long_only": True}, monte_carlo=False
    )
    assert "error" not in adv
    assert adv["config"]["long_only"] is True
    # Every trade in a long-only run must be a long side.
    assert adv.get("trade_log")
    assert all(t.get("side") == "long" for t in adv["trade_log"])
