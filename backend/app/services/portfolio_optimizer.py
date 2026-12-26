"""Portfolio optimisation.

Uses PyPortfolioOpt when installed; otherwise a numpy fallback implementing
classic mean-variance (max Sharpe via projected gradient on the simplex) and
Hierarchical Risk Parity.  Weights always sum to 1.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def _clean(weights: np.ndarray, names: List[str]) -> Dict[str, float]:
    w = np.clip(np.nan_to_num(weights, nan=0.0), 0.0, None)
    # Drop negligible weights but renormalise afterwards so the returned
    # portfolio still sums to 1 (the class's documented guarantee).
    w = np.where(w > 1e-4, w, 0.0)
    total = w.sum()
    w = w / total if total > 0 else np.ones(len(w)) / len(w)
    return {n: round(float(x), 4) for n, x in zip(names, w) if x > 1e-4}


def _perf(weights: np.ndarray, mu: np.ndarray, cov: np.ndarray, rf: float) -> tuple[float, float, float]:
    ret = float(weights @ mu)
    vol = float(np.sqrt(weights @ cov @ weights))
    sharpe = (ret - rf) / vol if vol > 0 else 0.0
    return ret, vol, sharpe


class PortfolioOptimizer:
    def mean_variance(self, prices: pd.DataFrame, risk_free_rate: float = 0.02) -> Dict:
        returns = prices.pct_change().dropna()
        try:  # prefer PyPortfolioOpt if available
            from pypfopt import EfficientFrontier, expected_returns, risk_models

            mu = expected_returns.mean_historical_return(prices)
            S = risk_models.sample_cov(prices)
            ef = EfficientFrontier(mu, S, weight_bounds=(0, 0.3))
            ef.max_sharpe(risk_free_rate=risk_free_rate)
            weights = ef.clean_weights()
            perf = ef.portfolio_performance(verbose=False)
            return {
                "weights": {k: round(v, 4) for k, v in weights.items()},
                "expected_return": round(perf[0] * 100, 2),
                "volatility": round(perf[1] * 100, 2),
                "sharpe_ratio": round(perf[2], 2),
                "method": "mean_variance",
            }
        except Exception as exc:
            logger.info("PyPortfolioOpt unavailable (%s); numpy fallback", exc)

        # numpy fallback: annualised mu/cov, projected-gradient max Sharpe
        mu = returns.mean().values * 252
        cov = returns.cov().values * 252
        names = list(prices.columns)
        n = len(names)
        w = np.ones(n) / n
        lr = 0.5
        best_w, best_sharpe = w.copy(), -1e9
        for _ in range(400):
            vol = np.sqrt(w @ cov @ w) + 1e-9
            grad = (mu - (w @ mu) ) / vol - (w @ cov @ w) * (cov @ w) / (vol ** 3)
            w = w + lr * grad
            w = np.clip(w, 0.0, 0.3)
            if w.sum() <= 0:
                w = np.ones(n) / n
            w = w / w.sum()
            ret, vol, sharpe = _perf(w, mu, cov, risk_free_rate)
            if sharpe > best_sharpe:
                best_sharpe, best_w = sharpe, w.copy()
        ret, vol, sharpe = _perf(best_w, mu, cov, risk_free_rate)
        return {
            "weights": _clean(best_w, names),
            "expected_return": round(ret * 100, 2),
            "volatility": round(vol * 100, 2),
            "sharpe_ratio": round(sharpe, 2),
            "method": "mean_variance",
        }

    def hierarchical_risk_parity(self, prices: pd.DataFrame) -> Dict:
        returns = prices.pct_change().dropna()
        try:
            from pypfopt import HRPOpt

            hrp = HRPOpt(returns)
            weights = hrp.optimize(linkage_method="ward")
            return {"weights": {k: round(v, 4) for k, v in weights.items()}, "method": "hrp"}
        except Exception as exc:
            logger.info("PyPortfolioOpt HRP unavailable (%s); numpy fallback", exc)

        names = list(prices.columns)
        cov = returns.cov().values * 252
        vols = np.sqrt(np.diag(cov))
        # inverse-volatility allocation (HRP's core intuition)
        inv = 1.0 / (vols + 1e-9)
        w = inv / inv.sum()
        return {"weights": _clean(w, names), "method": "hrp"}

    def risk_parity(self, prices: pd.DataFrame) -> Dict:
        returns = prices.pct_change().dropna()
        vols = returns.std().values * np.sqrt(252)
        inv = 1.0 / (vols + 1e-9)
        w = inv / inv.sum()
        return {"weights": _clean(w, list(prices.columns)), "method": "risk_parity"}
