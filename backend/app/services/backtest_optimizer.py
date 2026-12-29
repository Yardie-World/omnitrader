"""Parameter optimizer with strict in-sample / out-of-sample separation.

Methodology (deliberately conservative):

1. Candidate parameter sets are generated from a small, curated grid per
   strategy (never an exhaustive search over noise).
2. Every candidate is evaluated on the **in-sample** prefix of the data using
   the same event-driven engine and cost model as the Simulator.
3. The in-sample winner (best objective value) is selected *without looking at
   the holdout*.
4. The winner is evaluated **once** on the untouched chronological holdout.
   The top-k in-sample candidates are also scored out-of-sample for comparison
   so overfitting is visible rather than hidden.
5. The holdout Sharpe is deflated for the number of trials (Bailey & Lopez de
   Prado, 2014) and the holdout return series is bootstrapped (Monte Carlo) to
   show path dispersion.

No statement here is a forecast or a guarantee of future performance.
"""
from __future__ import annotations

import itertools
import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services import robustness
from app.services.advanced_backtest import _run_on_features, normalize_config
from app.services.backtest_engine import STRATEGY_CATALOG
from app.services.features import compute_features

MAX_CANDIDATES = 36
MAX_GRID_VALUES = 12
MIN_BARS = 120
OBJECTIVES = (
    "sharpe",
    "sortino",
    "calmar",
    "profit_factor",
    "total_return_pct",
    "cagr_pct",
)
OBJECTIVE_LABELS = {
    "sharpe": "Sharpe ratio",
    "sortino": "Sortino ratio",
    "calmar": "Calmar ratio",
    "profit_factor": "Profit factor",
    "total_return_pct": "Total return %",
    "cagr_pct": "CAGR %",
}

# Curated grids. Every grid contains the strategy's default parameters so the
# optimizer can never be worse than the default by construction (in-sample).
PARAM_SCHEMAS: Dict[str, List[Dict[str, Any]]] = {
    "ensemble": [
        {
            "name": "threshold",
            "label": "Signal threshold",
            "values": [0.04, 0.06, 0.08, 0.10, 0.12, 0.15, 0.18, 0.22],
            "default": 0.12,
        },
    ],
    "hybrid": [
        {
            "name": "threshold",
            "label": "Technical threshold",
            "values": [0.06, 0.10, 0.12, 0.14, 0.18],
            "default": 0.12,
        },
        {
            "name": "ml_weight",
            "label": "ML model weight",
            "values": [0.25, 0.5, 0.75],
            "default": 0.5,
        },
    ],
    "ml": [
        {
            "name": "ml_threshold",
            "label": "ML score threshold",
            "values": [0.02, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12, 0.14],
            "default": 0.05,
        },
    ],
    "ma_cross": [
        {
            "name": "fast",
            "label": "Fast SMA (bars)",
            "values": [5, 10, 15, 20, 30, 50],
            "default": 20,
        },
        {
            "name": "slow",
            "label": "Slow SMA (bars)",
            "values": [20, 30, 50, 100, 150, 200],
            "default": 50,
        },
    ],
    "momentum": [
        {
            "name": "lookback",
            "label": "Lookback (bars)",
            "values": [5, 10, 20, 30, 60, 90, 120, 180],
            "default": 20,
        },
    ],
    "mean_reversion": [
        {
            "name": "z_entry",
            "label": "Z-score entry level",
            "values": [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5],
            "default": 1.0,
        },
    ],
    "breakout": [
        {
            "name": "breakout_upper",
            "label": "Upper breakout level",
            "values": [0.75, 0.80, 0.85, 0.90, 0.95],
            "default": 0.85,
        },
        {
            "name": "breakout_lower",
            "label": "Lower breakout level",
            "values": [0.05, 0.10, 0.15, 0.20, 0.25],
            "default": 0.15,
        },
    ],
    "supertrend": [
        {
            "name": "atr_period",
            "label": "ATR period (bars)",
            "values": [7, 10, 14, 20],
            "default": 10,
        },
        {
            "name": "multiplier",
            "label": "ATR multiplier",
            "values": [2.0, 2.5, 3.0, 3.5, 4.0],
            "default": 3.0,
        },
    ],
    "donchian": [
        {
            "name": "entry",
            "label": "Entry channel (bars)",
            "values": [10, 20, 40, 55],
            "default": 20,
        },
        {
            "name": "exit",
            "label": "Exit channel (bars)",
            "values": [5, 10, 20],
            "default": 10,
        },
    ],
    "rsi2": [
        {
            "name": "entry",
            "label": "RSI entry level",
            "values": [5, 10, 15, 20, 25],
            "default": 10,
        },
        {
            "name": "exit",
            "label": "RSI exit level",
            "values": [60, 65, 70, 75, 80],
            "default": 70,
        },
    ],
    "macd_trend": [
        {
            "name": "fast",
            "label": "Fast EMA",
            "values": [8, 12, 16],
            "default": 12,
        },
        {
            "name": "slow",
            "label": "Slow EMA",
            "values": [21, 26, 30, 35],
            "default": 26,
        },
        {
            "name": "signal",
            "label": "Signal EMA",
            "values": [9],
            "default": 9,
        },
    ],
    "adx_trend": [
        {
            "name": "adx_period",
            "label": "ADX period",
            "values": [10, 14, 20],
            "default": 14,
        },
        {
            "name": "adx_threshold",
            "label": "ADX threshold",
            "values": [15, 20, 25, 30],
            "default": 20,
        },
    ],
    "keltner_breakout": [
        {
            "name": "ema_period",
            "label": "EMA period",
            "values": [20, 30, 50],
            "default": 20,
        },
        {
            "name": "atr_period",
            "label": "ATR period",
            "values": [10, 14, 20],
            "default": 10,
        },
        {
            "name": "multiplier",
            "label": "ATR multiplier",
            "values": [1.5, 2.0, 2.5, 3.0],
            "default": 2.0,
        },
    ],
    "trend_momentum": [
        {
            "name": "lookback",
            "label": "Momentum lookback",
            "values": [20, 60, 90, 120, 180],
            "default": 60,
        },
        {
            "name": "vol_target",
            "label": "Volatility target",
            "values": [0.10, 0.15, 0.20],
            "default": 0.15,
        },
    ],
}

_METRIC_KEYS = (
    "total_return_pct",
    "cagr_pct",
    "sharpe",
    "sortino",
    "calmar",
    "max_drawdown_pct",
    "volatility_pct",
    "exposure_pct",
    "final_equity",
    "trades",
    "win_rate",
    "profit_factor",
    "avg_trade",
    "best_trade",
    "worst_trade",
    "benchmark_return_pct",
    "excess_return_pct",
    "alpha_annual_pct",
    "beta",
    "information_ratio",
    "turnover_annual_pct",
    "avg_bars_held",
    "max_consecutive_losses",
)


def optimizer_catalog() -> Dict[str, Any]:
    """Schema for the UI: tunable strategies, grids, objectives and limits."""
    return {
        "strategies": [
            {
                "id": strategy,
                "label": STRATEGY_CATALOG.get(strategy, strategy),
                "params": PARAM_SCHEMAS[strategy],
            }
            for strategy in PARAM_SCHEMAS
        ],
        "objectives": [{"id": k, "label": OBJECTIVE_LABELS[k]} for k in OBJECTIVES],
        "max_candidates": MAX_CANDIDATES,
        "min_bars": MIN_BARS,
        "default_is_fraction": 0.7,
        "notes": [
            "Candidates are scored on the in-sample window only; the winner is then evaluated once on the untouched chronological holdout.",
            "Top-k candidates are also scored out-of-sample for comparison so overfitting is visible.",
            "The holdout Sharpe is deflated for the number of trials and the holdout returns are bootstrapped (Monte Carlo).",
            "Past performance and simulations do not guarantee future results.",
        ],
    }


def _clean_grid_values(name: str, values: Any) -> List[float]:
    if isinstance(values, (int, float)) and not isinstance(values, bool):
        values = [values]
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"grid '{name}' must be a list of numbers")
    if not values:
        raise ValueError(f"grid '{name}' must not be empty")
    if len(values) > MAX_GRID_VALUES:
        raise ValueError(f"grid '{name}' may contain at most {MAX_GRID_VALUES} values")
    out: List[float] = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"grid '{name}' must contain only numbers")
        num = float(v)
        if not math.isfinite(num):
            raise ValueError(f"grid '{name}' must contain finite numbers")
        out.append(num)
    # Preserve order, drop duplicates.
    seen = set()
    unique: List[float] = []
    for v in out:
        if v not in seen:
            seen.add(v)
            unique.append(v)
    return unique


def _build_candidates(
    strategy: str,
    base_params: Dict[str, Any],
    grid: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    schema = PARAM_SCHEMAS[strategy]
    grid = grid or {}
    if not isinstance(grid, dict):
        raise ValueError("grid must be an object mapping parameter names to value lists")
    unknown = set(grid.keys()) - {spec["name"] for spec in schema}
    if unknown:
        raise ValueError(f"unknown grid parameter(s) for {strategy}: {', '.join(sorted(unknown))}")
    axes: List[List[float]] = []
    names: List[str] = []
    for spec in schema:
        name = spec["name"]
        values = _clean_grid_values(name, grid.get(name, spec["values"]))
        names.append(name)
        axes.append(values)

    candidates: List[Dict[str, Any]] = []
    for combo in itertools.product(*axes):
        params = dict(base_params or {})
        for name, value in zip(names, combo):
            if name in ("lookback", "fast", "slow"):
                params[name] = int(round(value))
            else:
                params[name] = float(value)
        if strategy == "ma_cross" and params["fast"] >= params["slow"]:
            continue
        if strategy == "breakout" and params["breakout_lower"] >= params["breakout_upper"] - 0.05:
            continue
        candidates.append(params)
    if not candidates:
        raise ValueError("No valid parameter combinations were generated from the grid")
    # Ensure the default parameters are represented (when compatible with the grid).
    defaults: Dict[str, Any] = {}
    compatible = True
    for spec in schema:
        name = spec["name"]
        if name in (base_params or {}):
            defaults[name] = (base_params or {})[name]
            continue
        allowed = _clean_grid_values(name, grid.get(name, spec["values"]))
        if spec["default"] in allowed:
            defaults[name] = spec["default"]
        else:
            compatible = False
            break
    if compatible and defaults and not any(all(abs(float(c.get(k, 0)) - float(v)) < 1e-12 for k, v in defaults.items()) for c in candidates):
        # Preserve any extra base params (e.g. custom ensemble weights) on the
        # injected default candidate so it is evaluated like the real default.
        candidates.insert(0, {**dict(base_params or {}), **defaults})
    if len(candidates) > MAX_CANDIDATES:
        step = (len(candidates) - 1) / (MAX_CANDIDATES - 1)
        idx = sorted({int(round(i * step)) for i in range(MAX_CANDIDATES)})
        candidates = [candidates[i] for i in idx]
    return candidates


def validate_optimizer_request(
    strategy: str,
    base_params: Optional[Dict[str, Any]] = None,
    grid: Optional[Dict[str, Any]] = None,
    objective: str = "sharpe",
) -> List[Dict[str, Any]]:
    """Validate strategy/objective/grid up front (before any market data fetch).

    Returns the candidate parameter sets; raises ``ValueError`` on invalid input.
    """
    if strategy not in PARAM_SCHEMAS:
        raise ValueError(
            f"Strategy '{strategy}' has no tunable parameters. Choose one of: {', '.join(PARAM_SCHEMAS.keys())}"
        )
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of: {', '.join(OBJECTIVES)}")
    return _build_candidates(strategy, base_params or {}, grid)


def _objective_value(metrics: Dict[str, Any], objective: str) -> float:
    try:
        value = float(metrics.get(objective, 0.0))
    except (TypeError, ValueError):
        return -1e18
    return value if math.isfinite(value) else -1e18


def _sort_key(entry: Dict[str, Any]) -> tuple:
    m = entry["metrics"]
    return (
        entry["objective_value"],
        float(m.get("sharpe", 0.0) or 0.0),
        float(m.get("max_drawdown_pct", -100.0) or -100.0),
        float(m.get("total_return_pct", 0.0) or 0.0),
    )


def _metric_subset(metrics: Dict[str, Any], objective: str) -> Dict[str, Any]:
    out = {k: metrics.get(k) for k in _METRIC_KEYS if k in metrics}
    out["objective_value"] = metrics.get("objective_value", _objective_value(metrics, objective))
    return out


def _public_params(params: Dict[str, Any], schema: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {spec["name"]: params.get(spec["name"], spec["default"]) for spec in schema}


def optimize_strategy(
    df: pd.DataFrame,
    strategy: str = "ensemble",
    base_params: Optional[Dict[str, Any]] = None,
    config: Optional[Dict[str, Any]] = None,
    objective: str = "sharpe",
    is_fraction: float = 0.7,
    top_k: int = 5,
    initial_capital: float = 100_000.0,
    grid: Optional[Dict[str, Any]] = None,
    monte_carlo_paths: int = 1000,
    seed: int = 42,
    symbol: Optional[str] = None,
) -> Dict[str, Any]:
    """Optimise parameters on in-sample data; score the winner once out-of-sample.

    Raises ``ValueError`` for invalid strategy / objective / grid input. Returns
    an ``{"error": ...}`` dict only when the data is too short.
    """
    if strategy not in PARAM_SCHEMAS:
        tunable = ", ".join(PARAM_SCHEMAS.keys())
        raise ValueError(f"Strategy '{strategy}' has no tunable parameters. Choose one of: {tunable}")
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of: {', '.join(OBJECTIVES)}")
    if df is None or len(df) < MIN_BARS:
        return {"error": f"Not enough data for optimization (need >= {MIN_BARS} bars)", "bars": 0 if df is None else int(len(df))}
    try:
        frac = float(is_fraction)
    except (TypeError, ValueError):
        raise ValueError("is_fraction must be a number between 0.5 and 0.9")
    if not math.isfinite(frac) or frac < 0.5 or frac > 0.9:
        raise ValueError("is_fraction must be between 0.5 and 0.9")
    try:
        k = int(top_k)
    except (TypeError, ValueError):
        raise ValueError("top_k must be an integer between 1 and 10")
    if k < 1 or k > 10:
        raise ValueError("top_k must be between 1 and 10")
    try:
        capital = float(initial_capital)
    except (TypeError, ValueError):
        raise ValueError("initial_capital must be a positive number")
    if not math.isfinite(capital) or capital <= 0:
        raise ValueError("initial_capital must be a positive number")
    if base_params is not None and not isinstance(base_params, dict):
        raise ValueError("params must be an object")

    cfg = normalize_config(config)
    schema = PARAM_SCHEMAS[strategy]
    candidates = _build_candidates(strategy, base_params or {}, grid)

    try:
        feats = compute_features(df)
    except ValueError as exc:
        return {"error": str(exc)}
    n = len(feats)
    if n < MIN_BARS:
        return {"error": f"Not enough data for optimization (need >= {MIN_BARS} bars)", "bars": n}

    split = int(round(n * frac))
    split = max(60, min(split, n - 40))
    feats_is = feats.iloc[:split]
    feats_oos = feats.iloc[split:]

    leaderboard: List[Dict[str, Any]] = []
    skipped = 0
    for params in candidates:
        try:
            res = _run_on_features(
                feats_is,
                strategy,
                params=params,
                initial_capital=capital,
                config=cfg,
                include_curve=False,
                monte_carlo_enabled=False,
                include_returns=True,
                symbol=symbol,
            )
        except Exception:  # noqa: BLE001 - one bad candidate must not abort the study
            skipped += 1
            continue
        if not isinstance(res, dict) or res.get("error"):
            skipped += 1
            continue
        metrics = dict(res.get("metrics") or {})
        metrics["objective_value"] = _objective_value(metrics, objective)
        leaderboard.append(
            {
                "params": dict(params),
                "metrics": metrics,
                "objective_value": metrics["objective_value"],
            }
        )
    if not leaderboard:
        return {"error": "No candidate produced a valid backtest", "bars": n}

    leaderboard.sort(key=_sort_key, reverse=True)
    n_trials = len(candidates)
    winner = leaderboard[0]
    winner_params = winner["params"]

    # --- winner: single untouched holdout evaluation ----------------------
    oos_full = _run_on_features(
        feats_oos,
        strategy,
        params=winner_params,
        initial_capital=capital,
        config=cfg,
        include_curve=True,
        monte_carlo_enabled=False,
        include_returns=True,
        symbol=symbol,
    )
    if not isinstance(oos_full, dict) or oos_full.get("error"):
        return {"error": "Holdout evaluation failed", "bars": n}
    oos_returns = oos_full.pop("_returns", [])
    oos_metrics = dict(oos_full.get("metrics") or {})
    oos_metrics["objective_value"] = _objective_value(oos_metrics, objective)
    oos_full["monte_carlo"] = robustness.monte_carlo(
        oos_returns,
        initial_capital=capital,
        n_paths=monte_carlo_paths,
        seed=seed,
        dd_limit_pct=20.0,
    )
    dsr = robustness.deflated_sharpe(oos_returns, n_trials=n_trials)
    oos_full["deflated_sharpe"] = dsr
    oos_full["mode"] = "holdout"
    oos_full["strategy"] = strategy
    oos_full["strategy_label"] = STRATEGY_CATALOG.get(strategy, strategy)
    oos_full["symbol"] = symbol
    oos_full["initial_capital"] = capital
    oos_full["params"] = winner_params

    # --- top-k comparison on the holdout ----------------------------------
    top_oos: List[Dict[str, Any]] = []
    for rank, entry in enumerate(leaderboard[:k], start=1):
        eval_params = dict(entry["params"])
        params = _public_params(eval_params, schema)
        if rank == 1:
            m = oos_metrics
        else:
            try:
                res = _run_on_features(
                    feats_oos,
                    strategy,
                    params=eval_params,
                    initial_capital=capital,
                    config=cfg,
                    include_curve=False,
                    monte_carlo_enabled=False,
                    include_returns=False,
                    symbol=symbol,
                )
            except Exception:  # noqa: BLE001
                res = {"error": "failed"}
            if not isinstance(res, dict) or res.get("error"):
                top_oos.append(
                    {
                        "rank": rank,
                        "params": params,
                        "is_objective": entry["objective_value"],
                        "is_sharpe": entry["metrics"].get("sharpe", 0.0),
                        "is_total_return_pct": entry["metrics"].get("total_return_pct", 0.0),
                        "oos": None,
                        "is_winner": False,
                    }
                )
                continue
            m = dict(res.get("metrics") or {})
            m["objective_value"] = _objective_value(m, objective)
        top_oos.append(
            {
                "rank": rank,
                "params": params,
                "is_objective": entry["objective_value"],
                "is_sharpe": entry["metrics"].get("sharpe", 0.0),
                "is_total_return_pct": entry["metrics"].get("total_return_pct", 0.0),
                "oos": {
                    "objective_value": m.get("objective_value", _objective_value(m, objective)),
                    "sharpe": m.get("sharpe", 0.0),
                    "sortino": m.get("sortino", 0.0),
                    "calmar": m.get("calmar", 0.0),
                    "total_return_pct": m.get("total_return_pct", 0.0),
                    "cagr_pct": m.get("cagr_pct", 0.0),
                    "max_drawdown_pct": m.get("max_drawdown_pct", 0.0),
                    "profit_factor": m.get("profit_factor", 0.0),
                    "trades": m.get("trades", 0),
                    "win_rate": m.get("win_rate", 0.0),
                    "final_equity": m.get("final_equity", 0.0),
                },
                "is_winner": rank == 1,
            }
        )

    is_metrics = winner["metrics"]
    board = []
    for rank, entry in enumerate(leaderboard[:15], start=1):
        board.append(
            {
                "rank": rank,
                "params": _public_params(entry["params"], schema),
                "objective_value": entry["objective_value"],
                "metrics": _metric_subset(entry["metrics"], objective),
            }
        )

    warnings: List[str] = [
        "The winner was chosen on in-sample data only; the holdout was evaluated once and never used for selection.",
        "The holdout Sharpe is deflated for the number of parameter combinations tried; a low probability means the edge is indistinguishable from luck.",
        "Parameter search can overfit. Prefer parameter sets that are stable across neighbouring values and across symbols.",
        "Backtests are hypothetical, exclude taxes and do not guarantee future results. Paper-trade before risking capital.",
    ]
    if oos_metrics.get("trades", 0) < 5:
        warnings.append("The holdout produced fewer than 5 trades — holdout statistics are not meaningful yet.")
    if isinstance(dsr, dict) and dsr.get("available") and float(dsr.get("probability", 0.0)) < 0.9:
        warnings.append(
            f"Deflated Sharpe probability is {float(dsr.get('probability', 0.0)) * 100:.1f}% — below the 90% confidence threshold."
        )

    is_start = str(feats_is.index[0])[:10]
    is_end = str(feats_is.index[-1])[:10]
    oos_start = str(feats_oos.index[0])[:10]
    oos_end = str(feats_oos.index[-1])[:10]

    return {
        "mode": "optimizer",
        "strategy": strategy,
        "strategy_label": STRATEGY_CATALOG.get(strategy, strategy),
        "symbol": symbol,
        "objective": objective,
        "objective_label": OBJECTIVE_LABELS[objective],
        "initial_capital": capital,
        "config": cfg,
        "split": {
            "is_fraction": round(frac, 3),
            "is_start": is_start,
            "is_end": is_end,
            "is_bars": int(len(feats_is)),
            "oos_start": oos_start,
            "oos_end": oos_end,
            "oos_bars": int(len(feats_oos)),
            "bars": n,
        },
        "n_candidates": n_trials,
        "n_valid": len(leaderboard),
        "n_skipped": skipped,
        "leaderboard": board,
        "winner": {
            "params": _public_params(winner_params, schema),
            "objective_value": winner["objective_value"],
            "is_metrics": _metric_subset(is_metrics, objective),
            "oos_metrics": _metric_subset(oos_metrics, objective),
        },
        "holdout": oos_metrics,
        "oos_result": oos_full,
        "top_oos": top_oos,
        "deflated_sharpe": dsr,
        "monte_carlo": oos_full["monte_carlo"],
        "warnings": warnings,
        "method": (
            "Curated grid search scored on in-sample data with the event-driven engine. The in-sample winner is "
            "evaluated once on the untouched chronological holdout; top-k candidates are also scored on the holdout "
            "for comparison. Deflated Sharpe (Bailey & Lopez de Prado 2014) adjusts for the number of trials."
        ),
    }
