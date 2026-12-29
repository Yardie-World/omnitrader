"""Vectorized backtesting engine with transaction costs and walk-forward.

* No look-ahead: a signal observed at bar *t* is held over bar *t+1*.
* Realistic frictions: per-trade commission + slippage in basis points.
* Walk-forward: parameter (threshold) selection on an in-sample window, scored
  strictly out-of-sample, so the reported numbers are honest.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services import analytics
from app.services.features import adx, atr, compute_features, macd, rsi, supertrend
from app.services.signal_engine import DEFAULT_THRESHOLD, generate_series

STRATEGY_CATALOG: Dict[str, str] = {
    "hybrid": "Hybrid (technical ensemble + ML meta-model) — flagship",
    "ensemble": "Multi-factor ensemble (trend+momentum+mean-reversion+volume)",
    "ml": "Machine-learning meta-model (purged walk-forward)",
    "ma_cross": "Moving-average crossover (SMA 20/50)",
    "momentum": "20-day time-series momentum",
    "mean_reversion": "Bollinger z-score mean reversion",
    "breakout": "20-day range breakout",
    "supertrend": "Supertrend trend-following (ATR trailing bands)",
    "donchian": "Donchian / Turtle channel breakout (20/10)",
    "rsi2": "Connors RSI-2 pullback in a long-term trend",
    "macd_trend": "MACD crossover with 200-bar trend filter",
    "adx_trend": "ADX/DMI trend-strength following",
    "keltner_breakout": "Keltner channel breakout with EMA20 exit",
    "trend_momentum": "Time-series momentum + 200-bar filter (vol-scaled)",
    "buy_hold": "Buy and hold benchmark",
}

_probs_cache: Dict[str, pd.Series] = {}


def _ml_probabilities(feats: pd.DataFrame, params: Dict[str, Any]) -> pd.Series:
    """OOS P(up) series (causal). Cached by (index-hash, horizon)."""
    from app.services import ml_model

    horizon = int(params.get("ml_horizon", ml_model.DEFAULT_HORIZON))
    splits = int(params.get("ml_splits", ml_model.DEFAULT_SPLITS))
    key = f"{feats.index[0]}-{feats.index[-1]}-{len(feats)}-{horizon}-{splits}"
    if key in _probs_cache:
        return _probs_cache[key]
    probs = ml_model.purged_walk_forward_probabilities(feats, horizon=horizon, n_splits=splits)
    if len(_probs_cache) > 64:
        _probs_cache.clear()
    _probs_cache[key] = probs
    return probs


# --------------------------------------------------------------------------- #
# Strategy position builders (target = -1 / 0 / +1), causal-by-construction.
# --------------------------------------------------------------------------- #
def _positions(feats: pd.DataFrame, strategy: str, params: Dict[str, Any], long_only: bool) -> pd.Series:
    params = params or {}
    if strategy == "buy_hold":
        pos = pd.Series(1.0, index=feats.index)
    elif strategy == "ma_cross":
        fast = max(1, min(int(params.get("fast", 20)), 500))
        slow = max(2, min(int(params.get("slow", 50)), 500))
        if fast >= slow:
            slow = fast + 1
        f = feats["close"].rolling(fast, min_periods=fast).mean()
        s = feats["close"].rolling(slow, min_periods=slow).mean()
        pos = pd.Series(0.0, index=feats.index)
        pos[f > s] = 1.0
        pos[f < s] = -1.0
    elif strategy == "momentum":
        lookback = max(2, min(int(params.get("lookback", 20)), 250))
        mom = feats["close"].pct_change(lookback)
        pos = np.sign(mom).fillna(0.0)
    elif strategy == "mean_reversion":
        z = feats.get("zscore_20")
        z_entry = max(0.1, min(float(params.get("z_entry", 1.0)), 5.0))
        pos = pd.Series(0.0, index=feats.index)
        if z is not None:
            pos[z < -z_entry] = 1.0
            pos[z > z_entry] = -1.0
    elif strategy == "breakout":
        pos = pd.Series(0.0, index=feats.index)
        pr = feats.get("pos_in_range_20")
        upper = max(0.05, min(float(params.get("breakout_upper", 0.85)), 0.95))
        lower = max(0.05, min(float(params.get("breakout_lower", 0.15)), 0.95))
        if lower >= upper:
            lower = max(0.05, upper - 0.1)
        if pr is not None:
            pos[pr > upper] = 1.0
            pos[pr < lower] = -1.0
    elif strategy == "supertrend":
        period = max(2, min(int(params.get("atr_period", 10)), 100))
        mult = max(0.5, min(float(params.get("multiplier", 3.0)), 10.0))
        _, direction = supertrend(feats["high"], feats["low"], feats["close"], period, mult)
        pos = direction
    elif strategy == "donchian":
        entry = max(2, min(int(params.get("entry", 20)), 250))
        exit_n = max(2, min(int(params.get("exit", 10)), 250))
        if exit_n > entry:
            exit_n = entry
        hi_entry = feats["high"].rolling(entry, min_periods=entry).max().shift(1).to_numpy(dtype=float)
        lo_entry = feats["low"].rolling(entry, min_periods=entry).min().shift(1).to_numpy(dtype=float)
        hi_exit = feats["high"].rolling(exit_n, min_periods=exit_n).max().shift(1).to_numpy(dtype=float)
        lo_exit = feats["low"].rolling(exit_n, min_periods=exit_n).min().shift(1).to_numpy(dtype=float)
        c = feats["close"].to_numpy(dtype=float)
        out = np.zeros(len(feats), dtype=float)
        state = 0.0
        for i in range(len(feats)):
            if state == 0.0:
                if np.isfinite(hi_entry[i]) and c[i] > hi_entry[i]:
                    state = 1.0
                elif not long_only and np.isfinite(lo_entry[i]) and c[i] < lo_entry[i]:
                    state = -1.0
            elif state > 0.0:
                if np.isfinite(lo_exit[i]) and c[i] < lo_exit[i]:
                    state = -1.0 if (not long_only and np.isfinite(lo_entry[i]) and c[i] < lo_entry[i]) else 0.0
            else:
                if np.isfinite(hi_exit[i]) and c[i] > hi_exit[i]:
                    state = 1.0 if (np.isfinite(hi_entry[i]) and c[i] > hi_entry[i]) else 0.0
            out[i] = state
        pos = pd.Series(out, index=feats.index)
    elif strategy == "rsi2":
        period = max(2, min(int(params.get("rsi_period", 2)), 14))
        entry_l = max(1.0, min(float(params.get("entry", 10.0)), 45.0))
        exit_l = max(55.0, min(float(params.get("exit", 70.0)), 95.0))
        use_filter = bool(params.get("trend_filter", 1))
        rsi_s = rsi(feats["close"], period).to_numpy(dtype=float)
        c = feats["close"].to_numpy(dtype=float)
        trend = feats["close"].rolling(200, min_periods=200).mean().to_numpy(dtype=float) if use_filter else np.full(len(feats), np.nan)
        out = np.zeros(len(feats), dtype=float)
        state = 0.0
        for i in range(len(feats)):
            r = rsi_s[i]
            up = (not use_filter) or (np.isfinite(trend[i]) and c[i] > trend[i])
            down = (not use_filter) or (np.isfinite(trend[i]) and c[i] < trend[i])
            if state == 0.0:
                if np.isfinite(r) and r < entry_l and up:
                    state = 1.0
                elif not long_only and np.isfinite(r) and r > 100.0 - entry_l and down:
                    state = -1.0
            elif state > 0.0:
                if np.isfinite(r) and r > exit_l:
                    state = 0.0
            else:
                if np.isfinite(r) and r < 100.0 - exit_l:
                    state = 0.0
            out[i] = state
        pos = pd.Series(out, index=feats.index)
    elif strategy == "macd_trend":
        fast = max(2, min(int(params.get("fast", 12)), 100))
        slow = max(3, min(int(params.get("slow", 26)), 200))
        if fast >= slow:
            slow = fast + 1
        signal_n = max(2, min(int(params.get("signal", 9)), 50))
        use_filter = bool(params.get("trend_filter", 1))
        macd_line, signal_line, _ = macd(feats["close"], fast, slow, signal_n)
        c = feats["close"]
        pos = pd.Series(0.0, index=feats.index)
        if use_filter:
            sma200 = c.rolling(200, min_periods=200).mean()
            pos[(macd_line > signal_line) & (c > sma200)] = 1.0
            pos[(macd_line < signal_line) & (c < sma200)] = -1.0
        else:
            pos[macd_line > signal_line] = 1.0
            pos[macd_line < signal_line] = -1.0
    elif strategy == "adx_trend":
        period = max(2, min(int(params.get("adx_period", 14)), 100))
        threshold = max(5.0, min(float(params.get("adx_threshold", 20.0)), 60.0))
        adx_s, plus_di, minus_di = adx(feats["high"], feats["low"], feats["close"], period)
        pos = pd.Series(0.0, index=feats.index)
        pos[(adx_s >= threshold) & (plus_di > minus_di)] = 1.0
        pos[(adx_s >= threshold) & (minus_di > plus_di)] = -1.0
    elif strategy == "keltner_breakout":
        ema_p = max(2, min(int(params.get("ema_period", 20)), 200))
        atr_p = max(2, min(int(params.get("atr_period", 10)), 100))
        mult = max(0.5, min(float(params.get("multiplier", 2.0)), 6.0))
        mid = feats["close"].ewm(span=ema_p, adjust=False, min_periods=ema_p).mean().to_numpy(dtype=float)
        atr_s = atr(feats["high"], feats["low"], feats["close"], atr_p).to_numpy(dtype=float)
        c = feats["close"].to_numpy(dtype=float)
        out = np.zeros(len(feats), dtype=float)
        state = 0.0
        for i in range(len(feats)):
            if not (np.isfinite(mid[i]) and np.isfinite(atr_s[i])):
                out[i] = state
                continue
            upper = mid[i] + mult * atr_s[i]
            lower = mid[i] - mult * atr_s[i]
            if state == 0.0:
                if c[i] > upper:
                    state = 1.0
                elif not long_only and c[i] < lower:
                    state = -1.0
            elif state > 0.0:
                if c[i] < mid[i]:
                    state = 0.0
            else:
                if c[i] > mid[i]:
                    state = 0.0
            out[i] = state
        pos = pd.Series(out, index=feats.index)
    elif strategy == "trend_momentum":
        lookback = max(5, min(int(params.get("lookback", 60)), 250))
        vol_target = max(0.02, min(float(params.get("vol_target", 0.15)), 0.60))
        c = feats["close"]
        mom = c.pct_change(lookback)
        sma200 = c.rolling(200, min_periods=200).mean()
        direction = pd.Series(0.0, index=feats.index)
        direction[(mom > 0) & (c > sma200)] = 1.0
        direction[(mom < 0) & (c < sma200)] = -1.0
        realized = c.pct_change().rolling(20, min_periods=20).std() * np.sqrt(252)
        scale = (vol_target / realized.clip(lower=0.05)).clip(lower=0.25, upper=1.0).fillna(0.0)
        pos = direction * scale
    elif strategy in ("ml", "hybrid"):
        probs = _ml_probabilities(feats, params)
        ml_score = (probs * 2.0 - 1.0).reindex(feats.index).fillna(0.0)
        threshold = float(params.get("threshold", DEFAULT_THRESHOLD))
        if strategy == "ml":
            combined = ml_score
            threshold = float(params.get("ml_threshold", 0.05))
        else:
            tech = generate_series(
                feats,
                weights=params.get("weights"),
                threshold=threshold,
                long_only=False,
                sentiment=params.get("sentiment"),
            )["score"]
            w = float(params.get("ml_weight", 0.5))
            combined = (1.0 - w) * tech + w * ml_score
        direction = pd.Series(0.0, index=feats.index)
        direction[combined > threshold] = 1.0
        direction[combined < -threshold] = -1.0
        realized = feats.get("vol_20")
        if realized is not None:
            vt = float(params.get("vol_target", 0.15))
            vol_scale = (vt / realized.clip(lower=0.05)).clip(lower=0.25, upper=1.0).fillna(0.25)
        else:
            vol_scale = pd.Series(1.0, index=feats.index)
        pos = direction * vol_scale
    else:  # ensemble
        weights = params.get("weights")
        threshold = float(params.get("threshold", DEFAULT_THRESHOLD))
        sent = params.get("sentiment")
        series = generate_series(feats, weights=weights, threshold=threshold, long_only=long_only, sentiment=sent)
        pos = series["position"]

    if long_only:
        pos = pos.clip(lower=0.0)
    return pos.fillna(0.0)


def _extract_trades(net_returns: pd.Series, direction: pd.Series) -> List[float]:
    """Compounded net return for each contiguous directional holding segment.

    The transition bar that closes a position carries the exit transaction cost;
    it is attributed to the trade being closed so win-rate/profit-factor reflect
    round-trip frictions.
    """

    def _compound(values: List[float]) -> float:
        return float(np.prod([1.0 + v for v in values]) - 1.0)

    trades: List[float] = []
    current: List[float] = []
    prev = 0.0
    for (_, r), (_, d) in zip(net_returns.items(), direction.items()):
        d = 0.0 if not np.isfinite(d) else float(np.sign(d))
        if d != prev:
            if prev != 0.0 and current:
                current.append(r)  # exit bar: include its cost, then close
                trades.append(_compound(current))
                current = []
            if d != 0.0:
                current = [r]
        elif d != 0.0:
            current.append(r)
        prev = d
    if current:
        trades.append(_compound(current))
    return trades


def _equity_points(index: pd.Index, equity: pd.Series, benchmark: pd.Series, max_points: int = 400) -> List[Dict[str, Any]]:
    step = max(1, len(equity) // max_points)
    pts = []
    for i in range(0, len(equity), step):
        pts.append(
            {
                "date": str(index[i])[:10],
                "equity": round(float(equity.iloc[i]), 2),
                "benchmark": round(float(benchmark.iloc[i]), 2),
            }
        )
    if pts and pts[-1]["date"] != str(index[-1])[:10]:
        pts.append(
            {
                "date": str(index[-1])[:10],
                "equity": round(float(equity.iloc[-1]), 2),
                "benchmark": round(float(benchmark.iloc[-1]), 2),
            }
        )
    return pts


def run_backtest(
    df: pd.DataFrame,
    strategy: str = "hybrid",
    params: Optional[Dict[str, Any]] = None,
    initial_capital: float = 100_000.0,
    fee_bps: float = 1.0,
    slippage_bps: float = 1.0,
    long_only: bool = False,
    include_curve: bool = True,
) -> Dict[str, Any]:
    params = params or {}
    feats = compute_features(df)
    ret = feats["close"].pct_change().fillna(0.0)

    target = _positions(feats, strategy, params, long_only)
    position = target.shift(1).fillna(0.0)  # execute next bar — no look-ahead

    gross = position * ret
    turnover = (position - position.shift(1)).abs().fillna(0.0)
    cost = turnover * (fee_bps + slippage_bps) / 10_000.0
    net = gross - cost

    equity = initial_capital * (1.0 + net).cumprod()
    bench = initial_capital * (1.0 + ret).cumprod()

    trade_returns = _extract_trades(net, position.apply(np.sign))
    exposure = float((position != 0.0).mean())

    stats = analytics.summarize(net, equity, trade_returns, exposure)
    stats.update(
        {
            "strategy": strategy,
            "strategy_label": STRATEGY_CATALOG.get(strategy, strategy),
            "initial_capital": initial_capital,
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
            "long_only": long_only,
            "period": {"start": str(feats.index[0])[:10], "end": str(feats.index[-1])[:10], "bars": int(len(feats))},
            "benchmark_return_pct": round((float(bench.iloc[-1] / initial_capital) - 1.0) * 100, 2),
        }
    )
    if include_curve:
        stats["equity_curve"] = _equity_points(feats.index, equity, bench)
    return stats


def walk_forward(
    df: pd.DataFrame,
    strategy: str = "hybrid",
    params: Optional[Dict[str, Any]] = None,
    n_splits: int = 5,
    initial_capital: float = 100_000.0,
    fee_bps: float = 1.0,
    slippage_bps: float = 1.0,
    long_only: bool = False,
    threshold_grid: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """Anchored walk-forward. Threshold is chosen in-sample, scored out-of-sample."""
    feats = compute_features(df)
    ret = feats["close"].pct_change().fillna(0.0)
    n = len(feats)
    if n < 200 or n_splits < 2:
        return {"error": "insufficient data for walk-forward", "bars": n}

    fold = n // n_splits
    grid = threshold_grid or [0.05, 0.08, 0.12, 0.16, 0.20]

    oos_returns = pd.Series(0.0, index=feats.index)
    oos_dir = pd.Series(0.0, index=feats.index)
    folds: List[Dict[str, Any]] = []
    chosen: List[float] = []

    for k in range(1, n_splits):
        train_end = k * fold
        test_end = (k + 1) * fold if k < n_splits - 1 else n
        train = feats.iloc[:train_end]
        test = feats.iloc[train_end:test_end]
        if len(test) < 30:
            continue

        best_thr = float((params or {}).get("threshold", DEFAULT_THRESHOLD))
        if strategy == "ensemble":
            best_sharpe = -1e9
            for thr in grid:
                p = {**(params or {}), "threshold": thr}
                pos = _positions(train, strategy, p, long_only).shift(1).fillna(0.0)
                turn = (pos - pos.shift(1)).abs().fillna(0.0)
                r = pos * train["close"].pct_change().fillna(0.0) - turn * (fee_bps + slippage_bps) / 10_000.0
                s = analytics.sharpe(r)
                if s > best_sharpe:
                    best_sharpe, best_thr = s, thr
        chosen.append(best_thr)

        p = {**(params or {}), "threshold": best_thr}
        pos = _positions(test, strategy, p, long_only).shift(1).fillna(0.0)
        # Apply the same per-trade frictions as run_backtest so the reported
        # out-of-sample numbers are net of fees and slippage.
        turn = (pos - pos.shift(1)).abs().fillna(0.0)
        r = pos * ret.iloc[train_end:test_end] - turn * (fee_bps + slippage_bps) / 10_000.0
        oos_returns.iloc[train_end:test_end] = r.values
        oos_dir.iloc[train_end:test_end] = np.sign(pos.values)

        fold_equity = initial_capital * (1 + r).cumprod()
        folds.append(
            {
                "fold": k,
                "train": [str(train.index[0])[:10], str(train.index[-1])[:10]],
                "test": [str(test.index[0])[:10], str(test.index[-1])[:10]],
                "threshold": best_thr,
                "return_pct": round(float(fold_equity.iloc[-1] / initial_capital - 1) * 100, 2),
                "sharpe": round(analytics.sharpe(r), 3),
                "max_drawdown_pct": round(analytics.max_drawdown(fold_equity) * 100, 2),
            }
        )

    active = oos_returns[oos_returns.index >= feats.index[fold]]
    active_dir = oos_dir[oos_dir.index >= feats.index[fold]]
    equity = initial_capital * (1 + active).cumprod()
    stats = analytics.summarize(active, equity, _extract_trades(active, active_dir))
    stats.update(
        {
            "mode": "walk_forward",
            "strategy": strategy,
            "n_splits": n_splits,
            "fold_size": fold,
            "folds": folds,
            "chosen_thresholds": chosen,
            "oos_sharpe": round(analytics.sharpe(active), 3),
            "oos_return_pct": stats["total_return_pct"],
            "equity_curve": _equity_points(active.index, equity, initial_capital * (1 + ret.reindex(active.index)).cumprod()),
        }
    )
    return stats


def run_portfolio_backtest(
    frames: Dict[str, pd.DataFrame],
    strategy: str = "hybrid",
    params: Optional[Dict[str, Any]] = None,
    initial_capital: float = 100_000.0,
    fee_bps: float = 1.0,
    slippage_bps: float = 1.0,
    long_only: bool = False,
) -> Dict[str, Any]:
    """Equal-weight allocation across several assets, rebalanced daily."""
    if not frames:
        return {"error": "no data"}
    per_asset_returns = []
    for symbol, df in frames.items():
        feats = compute_features(df)
        ret = feats["close"].pct_change().fillna(0.0)
        pos = _positions(feats, strategy, params or {}, long_only).shift(1).fillna(0.0)
        turnover = (pos - pos.shift(1)).abs().fillna(0.0)
        cost = turnover * (fee_bps + slippage_bps) / 10_000.0
        per_asset_returns.append((pos * ret - cost).rename(symbol))

    combined = pd.concat(per_asset_returns, axis=1).fillna(0.0)
    port_ret = combined.mean(axis=1)
    equity = initial_capital * (1 + port_ret).cumprod()
    stats = analytics.summarize(port_ret, equity, [], float((combined != 0).mean().mean()))
    stats.update(
        {
            "mode": "portfolio",
            "strategy": strategy,
            "assets": list(frames.keys()),
            "equity_curve": _equity_points(equity.index, equity, equity),
        }
    )
    return stats
