"""Portfolio risk analytics: historical VaR/CVaR, correlation, concentration."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def historical_var(returns: pd.Series, alpha: float = 0.95) -> float:
    if returns is None or len(returns) < 5:
        return 0.0
    return float(-np.percentile(returns.dropna().values, (1 - alpha) * 100))


def historical_cvar(returns: pd.Series, alpha: float = 0.95) -> float:
    if returns is None or len(returns) < 5:
        return 0.0
    r = returns.dropna()
    var = historical_var(r, alpha)
    tail = r[r <= -var]
    return float(-tail.mean()) if len(tail) else var


def portfolio_risk(returns_df: pd.DataFrame, weights: Optional[Dict[str, float]] = None, alpha: float = 0.95) -> Dict[str, Any]:
    """Returns annualised vol, VaR/CVaR (1-day and 1-year scaling) and Sharpe."""
    returns_df = returns_df.dropna(how="all").fillna(0.0)
    cols = list(returns_df.columns)
    if not cols:
        return {}
    if weights is None:
        w = np.ones(len(cols)) / len(cols)
    else:
        w = np.array([weights.get(c, 0.0) for c in cols], dtype=float)
        w = w / w.sum() if w.sum() > 0 else np.ones(len(cols)) / len(cols)

    port = returns_df.values @ w
    port = pd.Series(port, index=returns_df.index)
    var95 = historical_var(port, 0.95)
    cvar95 = historical_cvar(port, 0.95)
    vol = float(port.std(ddof=1) * np.sqrt(TRADING_DAYS))
    ann_ret = float(port.mean() * TRADING_DAYS)
    sharpe = ann_ret / vol if vol > 0 else 0.0

    corr = returns_df.corr().round(3).to_dict() if len(cols) > 1 else {}

    return {
        "assets": cols,
        "weights": {c: round(float(x), 4) for c, x in zip(cols, w)},
        "annual_return_pct": round(ann_ret * 100, 2),
        "annual_volatility_pct": round(vol * 100, 2),
        "sharpe": round(sharpe, 3),
        "var_95_daily_pct": round(var95 * 100, 3),
        "cvar_95_daily_pct": round(cvar95 * 100, 3),
        "var_95_annual_pct": round(var95 * np.sqrt(TRADING_DAYS) * 100, 2),
        "max_drawdown_pct": round(_max_dd(port) * 100, 2),
        "correlation": corr,
    }


def concentration(values: List[float]) -> float:
    """Herfindahl-Hirschman index of exposure weights (0..1)."""
    arr = np.abs(np.array([v for v in values if v], dtype=float))
    if arr.sum() <= 0:
        return 0.0
    w = arr / arr.sum()
    return float((w ** 2).sum())


def _max_dd(returns: pd.Series) -> float:
    equity = (1 + returns).cumprod()
    return float((equity / equity.cummax() - 1).min())
