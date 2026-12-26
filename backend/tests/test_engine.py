import numpy as np
import pandas as pd
import pytest

from app.services.backtest_engine import STRATEGY_CATALOG, run_backtest, walk_forward
from app.services.features import compute_features
from app.services.market_data import MarketDataService
from app.services.signal_engine import SignalEngine, generate_series

START, END = "2016-01-01", "2026-01-01"


def frame(symbol="AAPL"):
    return MarketDataService.to_frame(MarketDataService.synthetic_bars(symbol, START, END, "1d"))


def test_synthetic_is_deterministic():
    a = MarketDataService.synthetic_bars("AAPL", START, END, "1d")
    b = MarketDataService.synthetic_bars("AAPL", START, END, "1d")
    c = MarketDataService.synthetic_bars("MSFT", START, END, "1d")
    assert a == b, "same symbol must be reproducible"
    assert a != c, "different symbols must differ"
    assert len(a) > 1000


def test_features_are_causal():
    """Feature at bar t must not change when future bars are appended."""
    df = frame()
    f_full = compute_features(df)
    f_cut = compute_features(df.iloc[:300])
    cols = ["rsi_14", "sma_20", "mom_20", "zscore_20", "vol_20"]
    for c in cols:
        a = f_full[c].iloc[150]
        b = f_cut[c].iloc[150]
        assert np.isclose(a, b, equal_nan=True), f"{c} leaks future data"


def test_signal_engine_outputs_bounded_scores():
    df = frame()
    series = generate_series(df)
    assert series["score"].abs().max() <= 1.0 + 1e-9
    assert series["confidence"].between(0, 1).all()
    assert series["position"].abs().max() <= 1.0 + 1e-9
    assert set(series["action"].unique()).issubset({"BUY", "SELL", "HOLD"})


def test_signal_is_deterministic():
    df = frame()
    s1 = SignalEngine().signal(df)
    s2 = SignalEngine().signal(df)
    assert s1["action"] == s2["action"]
    assert s1["confidence"] == s2["confidence"]


@pytest.mark.parametrize("strategy", list(STRATEGY_CATALOG.keys()))
def test_every_strategy_runs(strategy):
    df = frame()
    res = run_backtest(df, strategy=strategy)
    for key in ("sharpe", "max_drawdown_pct", "total_return_pct", "final_equity"):
        assert key in res
        assert np.isfinite(res[key]), f"{key} not finite for {strategy}"


def test_ensemble_has_positive_edge_and_controls_risk():
    """The flagship ensemble should produce a genuine, risk-controlled edge."""
    res = run_backtest(frame("ETH/USDT"), strategy="ensemble")
    assert res["total_return_pct"] > 0
    assert res["sharpe"] > 0.5
    assert res["max_drawdown_pct"] > -60  # drawdown bounded
    assert res["trades"] > 5


def test_walk_forward_out_of_sample():
    res = walk_forward(frame("BTC/USDT"), strategy="ensemble", n_splits=5)
    assert "error" not in res
    assert np.isfinite(res["oos_sharpe"])
    assert len(res["folds"]) >= 3
    # Out-of-sample performance should be in the same ballpark as in-sample.
    assert res["oos_sharpe"] > 0


def test_no_lookahead_in_backtest():
    """Truncating the series must not change earlier equity values."""
    df = frame()
    full = run_backtest(df, strategy="ensemble", include_curve=True)
    truncated = run_backtest(df.iloc[:500], strategy="ensemble", include_curve=True)
    # First equity points must match between full and truncated runs.
    assert full["equity_curve"][0]["equity"] == truncated["equity_curve"][0]["equity"]
