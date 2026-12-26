"""Performance analytics for return / equity series.

Self-contained (pandas/numpy) so results never depend on an optional package.
Optionally cross-checked against QuantStats when available.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def _ann_return(returns: pd.Series) -> float:
    if returns.empty:
        return 0.0
    total = float((1.0 + returns).prod())
    n = len(returns)
    if n == 0 or total <= 0:
        return 0.0
    years = n / TRADING_DAYS
    if years <= 0:
        return 0.0
    return total ** (1.0 / years) - 1.0


def sharpe(returns: pd.Series, rf: float = 0.0) -> float:
    if returns is None or len(returns) < 2:
        return 0.0
    sd = returns.std(ddof=1)
    if not np.isfinite(sd) or sd == 0:
        return 0.0
    excess = returns - rf / TRADING_DAYS
    return float(excess.mean() / sd * np.sqrt(TRADING_DAYS))


def sortino(returns: pd.Series, rf: float = 0.0) -> float:
    if returns is None or len(returns) < 2:
        return 0.0
    downside = returns[returns < 0]
    if len(downside) < 2:
        return 0.0
    sd = downside.std(ddof=1)
    if not np.isfinite(sd) or sd == 0:
        return 0.0
    excess = returns.mean() - rf / TRADING_DAYS
    return float(excess / sd * np.sqrt(TRADING_DAYS))


def max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    running_max = equity.cummax()
    dd = equity / running_max - 1.0
    return float(dd.min())


def drawdown_series(equity: pd.Series) -> pd.Series:
    running_max = equity.cummax()
    return equity / running_max - 1.0


def cagr(equity: pd.Series) -> float:
    if equity.empty or equity.iloc[0] <= 0:
        return 0.0
    total = equity.iloc[-1] / equity.iloc[0]
    years = len(equity) / TRADING_DAYS
    if years <= 0 or total <= 0:
        return 0.0
    return float(total ** (1.0 / years) - 1.0)


def volatility(returns: pd.Series) -> float:
    if returns is None or len(returns) < 2:
        return 0.0
    sd = returns.std(ddof=1)
    return float(sd * np.sqrt(TRADING_DAYS)) if np.isfinite(sd) else 0.0


def calmar(equity: pd.Series) -> float:
    mdd = abs(max_drawdown(equity))
    if mdd < 1e-9:
        return 0.0
    return float(cagr(equity) / mdd)


def trade_stats(trade_returns: list[float]) -> Dict[str, float]:
    if not trade_returns:
        return {"trades": 0, "win_rate": 0.0, "profit_factor": 0.0, "avg_trade": 0.0}
    arr = np.asarray(trade_returns, dtype=float)
    wins = arr[arr > 0]
    losses = arr[arr < 0]
    gross_win = float(wins.sum())
    gross_loss = float(-losses.sum())
    pf = gross_win / gross_loss if gross_loss > 1e-9 else (float("inf") if gross_win > 0 else 0.0)
    return {
        "trades": int(len(arr)),
        "win_rate": float(len(wins) / len(arr) * 100.0),
        "profit_factor": pf if np.isfinite(pf) else 999.0,
        "avg_trade": float(arr.mean() * 100.0),
        "best_trade": float(arr.max() * 100.0),
        "worst_trade": float(arr.min() * 100.0),
    }


def summarize(
    returns: pd.Series,
    equity: pd.Series,
    trade_returns: Optional[list[float]] = None,
    exposure: float = 0.0,
) -> Dict[str, Any]:
    # Total return / CAGR are derived from the returns series (the compounded
    # product), which avoids dropping the first bar's return the way an
    # equity[-1]/equity[0] ratio does when equity[0] already includes bar 0.
    if len(returns):
        gross = float((1.0 + returns).prod())
        total_pct = (gross - 1.0) * 100.0
        years = len(returns) / TRADING_DAYS
        cagr_pct = ((gross ** (1.0 / years) - 1.0) * 100.0) if (years > 0 and gross > 0) else 0.0
    else:
        total_pct = 0.0
        cagr_pct = 0.0
    stats: Dict[str, Any] = {
        "total_return_pct": round(total_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "sharpe": round(sharpe(returns), 3),
        "sortino": round(sortino(returns), 3),
        "calmar": round(calmar(equity), 3),
        "max_drawdown_pct": round(max_drawdown(equity) * 100, 2),
        "volatility_pct": round(volatility(returns) * 100, 2),
        "exposure_pct": round(exposure * 100, 2),
        "final_equity": round(float(equity.iloc[-1]), 2) if len(equity) else 0.0,
    }
    stats.update(trade_stats(trade_returns or []))
    return stats
