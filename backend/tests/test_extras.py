import numpy as np
import pandas as pd

from app.services.prediction_markets import _norm_kalshi, _norm_polymarket
from app.services.risk_advanced import concentration, historical_cvar, historical_var, portfolio_risk


def test_var_cvar_known():
    rng = np.random.default_rng(0)
    returns = pd.Series(rng.normal(0, 0.01, 2000))
    var = historical_var(returns, 0.95)
    cvar = historical_cvar(returns, 0.95)
    assert var > 0
    assert cvar >= var  # CVaR is at least VaR by construction


def test_portfolio_risk_fields():
    rng = np.random.default_rng(1)
    returns = pd.DataFrame(
        {s: rng.normal(0.0003, 0.012, 500) for s in ["A", "B", "C"]}
    )
    rep = portfolio_risk(returns, {"A": 0.5, "B": 0.3, "C": 0.2})
    for key in ("annual_volatility_pct", "var_95_daily_pct", "cvar_95_daily_pct", "sharpe", "correlation"):
        assert key in rep
    assert abs(sum(rep["weights"].values()) - 1.0) < 0.01


def test_concentration_bounds():
    assert concentration([1, 1, 1, 1]) < 0.3
    assert concentration([100, 0, 0, 0]) == 1.0
    assert concentration([]) == 0.0


def test_polymarket_normalizer():
    rows = [{"id": "1", "question": "Q?", "outcomePrices": '["0.6","0.4"]', "outcomes": '["Yes","No"]', "volumeNum": 100}]
    out = _norm_polymarket(rows)
    assert out[0]["yes_price"] == 0.6
    assert out[0]["no_price"] == 0.4


def test_kalshi_normalizer():
    rows = [{"ticker": "ABC", "title": "Q?", "yes_bid": 62, "volume": 10}]
    out = _norm_kalshi(rows)
    assert abs(out[0]["yes_price"] - 0.62) < 1e-9
    assert abs(out[0]["no_price"] - 0.38) < 1e-9
