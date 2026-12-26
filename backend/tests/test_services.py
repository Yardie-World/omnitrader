from datetime import datetime, timedelta

from app.services.analytics import max_drawdown, sharpe, sortino, summarize
from app.services.finbert_pipeline import FinBERTPipeline
from app.services.portfolio_optimizer import PortfolioOptimizer
from app.services.risk_manager import RiskManager
import numpy as np
import pandas as pd


def test_risk_manager_position_cap():
    rm = RiskManager(portfolio_value=100_000, preferences={"max_position_pct": 5})
    # 10% of book -> rejected
    bad = rm.validate_trade("AAPL", "stock", "long", quantity=100, price=100)
    assert not bad.approved
    # 2% -> approved
    ok = rm.validate_trade("AAPL", "stock", "long", quantity=20, price=100)
    assert ok.approved


def test_risk_manager_leverage_limit():
    rm = RiskManager(portfolio_value=100_000)
    res = rm.validate_trade("EURUSD", "forex", "long", quantity=1, price=1.1, leverage=100)
    assert not res.approved
    assert "leverage" in res.reason


def test_kill_switch():
    rm = RiskManager(portfolio_value=100_000, realized_pnl_today=-2500, preferences={"daily_loss_limit": 2000})
    assert rm.kill_switch_triggered()
    res = rm.validate_trade("AAPL", "stock", "long", quantity=10, price=100)
    assert not res.approved


def test_sizing_scales_with_confidence():
    rm = RiskManager(portfolio_value=100_000)
    low = rm.size_position(price=100, confidence=0.2)
    high = rm.size_position(price=100, confidence=0.9)
    assert high > low


def test_analytics_metrics_finite():
    rng = np.random.default_rng(0)
    returns = pd.Series(rng.normal(0.0005, 0.01, 500))
    equity = 100_000 * (1 + returns).cumprod()
    s = summarize(returns, equity, [0.01, -0.005, 0.02])
    assert np.isfinite(s["sharpe"])
    assert s["max_drawdown_pct"] <= 0
    assert 0 <= s["win_rate"] <= 100


def test_max_drawdown_known():
    equity = pd.Series([100, 120, 90, 130])
    assert round(max_drawdown(equity), 4) == round(90 / 120 - 1, 4)


def test_sentiment_lexicon_fallback():
    pipe = FinBERTPipeline()
    pos = pipe.analyze_text("Company beats estimates, raises guidance and posts record profit")
    neg = pipe.analyze_text("Stock plunges after missed earnings and downgrade")
    assert pos["compound"] > 0
    assert neg["compound"] < 0


def test_portfolio_optimizer_weights_sum_to_one():
    rng = np.random.default_rng(1)
    prices = pd.DataFrame(
        {s: 100 * np.cumprod(1 + rng.normal(0.0004, 0.012, 400)) for s in ["A", "B", "C"]}
    )
    opt = PortfolioOptimizer()
    for method in (opt.mean_variance, opt.hierarchical_risk_parity, opt.risk_parity):
        res = method(prices)
        assert abs(sum(res["weights"].values()) - 1.0) < 0.01
