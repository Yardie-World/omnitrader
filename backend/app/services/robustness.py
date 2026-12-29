"""Robustness analytics for strategy research: Monte Carlo and Deflated Sharpe.

Both are deterministic and self-contained (numpy / stdlib only) so research
results can be reproduced from the seed and trial count reported alongside them.
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def _clean_returns(returns: Any) -> np.ndarray:
    if returns is None:
        return np.array([], dtype=float)
    if isinstance(returns, pd.Series):
        arr = returns.to_numpy(dtype=float)
    else:
        arr = np.asarray(returns, dtype=float).ravel()
    return arr[np.isfinite(arr)]


def monte_carlo(
    returns: Any,
    initial_capital: float = 100_000.0,
    n_paths: int = 1000,
    seed: int = 42,
    dd_limit_pct: float = 20.0,
) -> Dict[str, Any]:
    """Bootstrap the strategy's periodic returns to estimate path dispersion.

    Each simulated path samples ``len(returns)`` periods with replacement from
    the realised return series (i.i.d. bootstrap) and compounds them. This is a
    distribution of *what could have happened* if the same return process were
    re-ordered/re-sampled — not a forecast and not a guarantee.
    """
    arr = _clean_returns(returns)
    n = int(len(arr))
    if n < 10:
        return {"available": False, "reason": "at least 10 return observations are required"}
    n_paths = int(max(50, min(int(n_paths), 5000)))
    initial = float(max(initial_capital, 1.0))

    rng = np.random.default_rng(int(seed))
    idx = rng.integers(0, n, size=(n_paths, n))
    growth = np.cumprod(1.0 + arr[idx], axis=1)
    paths = initial * growth
    finals = paths[:, -1]
    total_returns = (finals / initial - 1.0) * 100.0

    peak = np.maximum.accumulate(np.concatenate([np.full((n_paths, 1), initial), paths], axis=1), axis=1)
    dd = (paths / peak[:, 1:] - 1.0).min(axis=1) * 100.0  # <= 0
    dd = np.clip(dd, -100.0, 0.0)

    probs = [1, 5, 25, 50, 75, 95, 99]
    eq_pct = {f"p{p}": round(float(np.percentile(finals, p)), 2) for p in probs}
    ret_pct = {f"p{p}": round(float(np.percentile(total_returns, p)), 2) for p in probs}

    # Histogram of total returns (for the UI distribution chart).
    bins = 24
    counts, edges = np.histogram(total_returns, bins=bins)
    centers = [round(float((edges[i] + edges[i + 1]) / 2.0), 2) for i in range(len(counts))]

    return {
        "available": True,
        "method": "I.i.d. bootstrap of the strategy's periodic net returns",
        "paths": n_paths,
        "horizon_bars": n,
        "seed": int(seed),
        "initial_capital": round(initial, 2),
        "final_equity": eq_pct,
        "total_return_pct": ret_pct,
        "max_drawdown_pct": {
            "p5": round(float(np.percentile(dd, 5)), 2),
            "p50": round(float(np.percentile(dd, 50)), 2),
            "p95": round(float(np.percentile(dd, 95)), 2),
            "worst": round(float(dd.min()), 2),
        },
        "prob_profit_pct": round(float((finals > initial).mean() * 100.0), 2),
        "prob_dd_breach_pct": round(float((dd <= -abs(dd_limit_pct)).mean() * 100.0), 2),
        "dd_limit_pct": float(abs(dd_limit_pct)),
        "histogram": {"centers": centers, "counts": [int(c) for c in counts]},
        "note": "Bootstrap dispersion of historical net returns; not a forecast or guarantee.",
    }


def deflated_sharpe(returns: Any, n_trials: int = 1) -> Optional[Dict[str, Any]]:
    """Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014).

    Adjusts an observed Sharpe ratio for (a) the number of strategy
    configurations tried, (b) non-normal skew/kurtosis and (c) sample length.
    Returns ``probability`` in [0, 1]: the probability that the true Sharpe is
    above the expected maximum Sharpe achievable by chance across ``n_trials``
    independent trials under a zero-mean null.

    Implementation notes: the per-period Sharpe uses the sample standard
    deviation; the null variance of the Sharpe estimator is approximated by
    ``1 / (T - 1)``; the expected maximum of N standard normals uses the
    standard extreme-value approximation
    ``(1 - g) * Phi^-1(1 - 1/N) + g * Phi^-1(1 - 1/(N e))`` with Euler's
    constant ``g``.
    """
    r = _clean_returns(returns)
    t = int(len(r))
    trials = int(max(1, n_trials))
    if t < 20:
        return None
    sd = float(np.std(r, ddof=1))
    if not math.isfinite(sd) or sd <= 1e-12:
        return {"available": False, "reason": "returns have zero variance"}
    mean = float(np.mean(r))
    sr = mean / sd  # per-period (non-annualised)
    ann = sr * math.sqrt(TRADING_DAYS)

    series = pd.Series(r)
    skew = float(series.skew()) if t > 2 else 0.0
    kurt = float(series.kurt()) + 3.0 if t > 3 else 3.0  # raw kurtosis (normal = 3)
    if not math.isfinite(skew):
        skew = 0.0
    if not math.isfinite(kurt) or kurt < 1.0:
        kurt = 3.0

    denom_sq = 1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr * sr
    denom = math.sqrt(denom_sq) if denom_sq > 1e-9 else 1.0

    normal = NormalDist()
    if trials > 1:
        gamma = 0.5772156649015329
        z1 = normal.inv_cdf(1.0 - 1.0 / trials)
        z2 = normal.inv_cdf(1.0 - 1.0 / (trials * math.e))
        sr0 = math.sqrt(1.0 / (t - 1.0)) * ((1.0 - gamma) * z1 + gamma * z2)
    else:
        sr0 = 0.0

    z_stat = (sr - sr0) * math.sqrt(t - 1.0) / denom
    probability = float(normal.cdf(z_stat))
    return {
        "available": True,
        "probability": round(probability, 4),
        "deflated_sharpe": round(probability, 4),
        "sharpe_annual": round(ann, 3),
        "sharpe_per_period": round(sr, 5),
        "expected_max_sharpe_annual": round(sr0 * math.sqrt(TRADING_DAYS), 3),
        "n_trials": trials,
        "observations": t,
        "skew": round(skew, 3),
        "kurtosis": round(kurt, 3),
        "z_stat": round(z_stat, 3),
        "method": "Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio",
    }
