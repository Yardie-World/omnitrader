"""Event-driven backtester with realistic execution and risk management.

Unlike the vectorised engine in ``backtest_engine.py`` (kept for fast legacy
runs), this engine walks bar by bar and models the mechanics of an actual
strategy:

* Signals observed at bar *t* close are executed at bar *t+1* **open** (no
  look-ahead).
* Per-side commission, slippage, half-spread and an optional square-root market
  impact term scaled by order size vs. bar dollar volume.
* Optional liquidity cap (max % of bar dollar volume) applied at entry.
* Intrabar stop-loss, trailing stop, take-profit and time stops — if a bar
  touches both the stop and the target, the **stop is assumed to fill first**
  (conservative).
* Position sizing: signal weight, fixed fraction, volatility target, fixed
  risk-per-trade or fractional Kelly (causal trailing statistics).
* Drawdown circuit breaker (flatten + pause), cooldown after stop-outs, max
  position cap, long-only mode and full short support.
* Honest closed-trade ledger, equity/drawdown series, benchmark-relative
  metrics and monthly returns.

Everything is deterministic and works on any OHLCV frame.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.services import analytics
from app.services import robustness
from app.services.backtest_engine import STRATEGY_CATALOG, _positions
from app.services.features import compute_features
from app.services.strategy_rules import describe_rules, evaluate_rules, validate_rules

TRADING_DAYS = 252
SIZING_MODES = ("signal", "fixed_fraction", "vol_target", "risk_per_trade", "kelly")

CONFIG_DEFAULTS: Dict[str, Any] = {
    # costs (bps unless noted)
    "fee_bps": 1.0,
    "slippage_bps": 1.0,
    "spread_bps": 0.0,
    "impact_coef": 0.0,
    "max_participation_pct": 0.0,
    # exits
    "stop_loss_pct": 0.0,
    "trailing_stop_pct": 0.0,
    "take_profit_pct": 0.0,
    "time_stop_bars": 0,
    # sizing
    "sizing": "fixed_fraction",
    "fixed_fraction_pct": 20.0,
    "vol_target_pct": 15.0,
    "risk_per_trade_pct": 1.0,
    "kelly_fraction": 0.5,
    "kelly_lookback": 252,
    "max_position_pct": 100.0,
    # risk controls
    "max_drawdown_pct": 0.0,
    "dd_pause_bars": 0,
    "cooldown_bars": 0,
    "long_only": False,
}

CONFIG_BOUNDS: Dict[str, Tuple[float, float]] = {
    "fee_bps": (0.0, 200.0),
    "slippage_bps": (0.0, 200.0),
    "spread_bps": (0.0, 200.0),
    "impact_coef": (0.0, 2.0),
    "max_participation_pct": (0.0, 100.0),
    "stop_loss_pct": (0.0, 90.0),
    "trailing_stop_pct": (0.0, 90.0),
    "take_profit_pct": (0.0, 500.0),
    "time_stop_bars": (0, 1000),
    "fixed_fraction_pct": (1.0, 100.0),
    "vol_target_pct": (1.0, 100.0),
    "risk_per_trade_pct": (0.1, 10.0),
    "kelly_fraction": (0.0, 1.0),
    "kelly_lookback": (30, 1000),
    "max_position_pct": (1.0, 100.0),
    "max_drawdown_pct": (0.0, 90.0),
    "dd_pause_bars": (0, 500),
    "cooldown_bars": (0, 100),
}


def normalize_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate/merge backtest config against defaults and bounds."""
    cfg = dict(CONFIG_DEFAULTS)
    if raw is None:
        return cfg
    if not isinstance(raw, dict):
        raise ValueError("config must be an object")
    if not raw:
        return cfg
    unknown = set(raw.keys()) - set(CONFIG_DEFAULTS.keys())
    if unknown:
        raise ValueError(f"unknown config field(s): {', '.join(sorted(unknown))}")
    for key, value in raw.items():
        if value is None:
            continue
        default = CONFIG_DEFAULTS[key]
        if key == "sizing":
            if value not in SIZING_MODES:
                raise ValueError(f"sizing must be one of: {', '.join(SIZING_MODES)}")
            cfg[key] = value
        elif key == "long_only":
            if not isinstance(value, bool):
                raise ValueError("long_only must be a boolean")
            cfg[key] = value
        elif isinstance(default, int) and not isinstance(default, bool):
            if isinstance(value, bool):
                raise ValueError(f"{key} must be a number")
            try:
                num = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number")
            if not math.isfinite(num):
                raise ValueError(f"{key} must be finite")
            lo, hi = CONFIG_BOUNDS[key]
            if num < lo or num > hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            cfg[key] = int(round(num))
        else:
            if isinstance(value, bool):
                raise ValueError(f"{key} must be a number")
            try:
                num = float(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number")
            if not math.isfinite(num):
                raise ValueError(f"{key} must be finite")
            lo, hi = CONFIG_BOUNDS[key]
            if num < lo or num > hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            cfg[key] = num
    return cfg


def _direction_series(
    feats: pd.DataFrame,
    strategy: str,
    params: Optional[Dict[str, Any]],
    rules: Optional[Dict[str, Any]],
    long_only: bool,
) -> Tuple[np.ndarray, np.ndarray, Optional[str]]:
    if strategy == "rules":
        if not rules:
            raise ValueError("rules are required when strategy is 'rules'")
        validated = validate_rules(rules)
        direction = evaluate_rules(feats, validated, long_only=long_only)
        arr = direction.to_numpy(dtype=float)
        return arr, np.abs(arr), describe_rules(validated)
    if strategy not in STRATEGY_CATALOG:
        raise ValueError(f"Unknown strategy: {strategy}")
    pos = _positions(feats, strategy, params or {}, long_only)
    pos = pd.Series(pos, index=feats.index, dtype=float).fillna(0.0)
    direction = np.sign(pos.to_numpy(dtype=float))
    weight = np.clip(np.abs(pos.to_numpy(dtype=float)), 0.0, 1.0)
    return direction, weight, None


def _monthly_returns(returns: pd.Series) -> List[Dict[str, Any]]:
    if not isinstance(returns.index, pd.DatetimeIndex) or returns.empty:
        return []
    frame = pd.DataFrame({"r": returns.to_numpy(dtype=float)}, index=returns.index)
    frame["y"] = frame.index.year
    frame["m"] = frame.index.month
    grouped = frame.groupby(["y", "m"])["r"].apply(lambda x: float((1.0 + x).prod() - 1.0))
    out: List[Dict[str, Any]] = []
    for year in sorted(frame["y"].unique()):
        months: List[Optional[float]] = []
        for month in range(1, 13):
            try:
                value = float(grouped.loc[(year, month)])
                months.append(round(value * 100.0, 2))
            except KeyError:
                months.append(None)
        year_ret = float((1.0 + frame.loc[frame["y"] == year, "r"]).prod() - 1.0)
        out.append({"year": int(year), "months": months, "total_pct": round(year_ret * 100.0, 2)})
    return out


def _equity_points(
    index: pd.Index,
    equity: pd.Series,
    benchmark: pd.Series,
    drawdown: pd.Series,
    rolling_sharpe: pd.Series,
    max_points: int = 400,
) -> List[Dict[str, Any]]:
    if len(equity) == 0:
        return []
    step = max(1, len(equity) // max_points)
    positions = list(range(0, len(equity), step))
    if positions[-1] != len(equity) - 1:
        positions.append(len(equity) - 1)
    pts: List[Dict[str, Any]] = []
    for i in positions:
        rs = float(rolling_sharpe.iloc[i]) if rolling_sharpe is not None and len(rolling_sharpe) > i else float("nan")
        pts.append(
            {
                "date": str(index[i])[:10],
                "equity": round(float(equity.iloc[i]), 2),
                "benchmark": round(float(benchmark.iloc[i]), 2),
                "drawdown_pct": round(float(drawdown.iloc[i]) * 100.0, 2),
                "rolling_sharpe_63": round(rs, 3) if math.isfinite(rs) else None,
            }
        )
    return pts


def _relative_metrics(returns: pd.Series, bench: pd.Series) -> Dict[str, Any]:
    r = returns.to_numpy(dtype=float)
    b = bench.reindex(returns.index).fillna(0.0).to_numpy(dtype=float)
    out: Dict[str, Any] = {
        "alpha_annual_pct": 0.0,
        "beta": 0.0,
        "tracking_error_pct": 0.0,
        "information_ratio": 0.0,
        "up_capture_pct": 0.0,
        "down_capture_pct": 0.0,
        "excess_return_pct": 0.0,
    }
    if len(r) < 3:
        return out
    var_b = float(np.var(b, ddof=1))
    if var_b > 1e-18:
        beta = float(np.cov(r, b, ddof=1)[0, 1] / var_b)
    else:
        beta = 0.0
    alpha = (float(np.mean(r)) - beta * float(np.mean(b))) * TRADING_DAYS
    active = r - b
    te = float(np.std(active, ddof=1) * math.sqrt(TRADING_DAYS))
    ir = float(np.mean(active) * TRADING_DAYS / te) if te > 1e-12 else 0.0
    up = b > 0
    down = b < 0
    up_cap = 0.0
    down_cap = 0.0
    if up.any() and float(np.mean(b[up])) > 1e-12:
        up_cap = float(np.mean(r[up]) / np.mean(b[up])) * 100.0
    if down.any() and float(np.mean(b[down])) < -1e-12:
        down_cap = float(np.mean(r[down]) / np.mean(b[down])) * 100.0
    total_r = float(np.prod(1.0 + r) - 1.0)
    total_b = float(np.prod(1.0 + b) - 1.0)
    out.update(
        {
            "alpha_annual_pct": round(alpha * 100.0, 2),
            "beta": round(beta, 3),
            "tracking_error_pct": round(te * 100.0, 2),
            "information_ratio": round(ir, 3),
            "up_capture_pct": round(up_cap, 1),
            "down_capture_pct": round(down_cap, 1),
            "excess_return_pct": round((total_r - total_b) * 100.0, 2),
        }
    )
    return out


def _trade_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades:
        return {
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "payoff_ratio": 0.0,
            "expectancy_pct": 0.0,
            "avg_bars_held": 0.0,
            "max_consecutive_losses": 0,
            "avg_mfe_pct": 0.0,
            "avg_mae_pct": 0.0,
            "stop_exits": 0,
            "target_exits": 0,
            "signal_exits": 0,
            "time_exits": 0,
            "halt_exits": 0,
        }
    rets = np.array([t["return_pct"] for t in trades], dtype=float)
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
    payoff = (avg_win / abs(avg_loss)) if avg_loss < -1e-12 else 0.0
    worst_streak = cur = 0
    for r in rets:
        if r <= 0:
            cur += 1
            worst_streak = max(worst_streak, cur)
        else:
            cur = 0
    reasons = [t.get("exit_reason", "") for t in trades]
    return {
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "payoff_ratio": round(payoff, 2),
        "expectancy_pct": round(float(rets.mean()), 2),
        "avg_bars_held": round(float(np.mean([t.get("bars_held", 0) for t in trades])), 1),
        "max_consecutive_losses": int(worst_streak),
        "avg_mfe_pct": round(float(np.mean([t.get("mfe_pct", 0.0) for t in trades])), 2),
        "avg_mae_pct": round(float(np.mean([t.get("mae_pct", 0.0) for t in trades])), 2),
        "stop_exits": int(sum(1 for x in reasons if x in ("stop_loss", "trailing_stop"))),
        "target_exits": int(sum(1 for x in reasons if x == "take_profit")),
        "signal_exits": int(sum(1 for x in reasons if x == "signal")),
        "time_exits": int(sum(1 for x in reasons if x == "time_stop")),
        "halt_exits": int(sum(1 for x in reasons if x == "drawdown_halt")),
    }


def _run_on_features(
    feats: pd.DataFrame,
    strategy: str,
    params: Optional[Dict[str, Any]] = None,
    rules: Optional[Dict[str, Any]] = None,
    initial_capital: float = 100_000.0,
    config: Optional[Dict[str, Any]] = None,
    include_curve: bool = True,
    monte_carlo_enabled: bool = True,
    symbol: Optional[str] = None,
    include_returns: bool = False,
) -> Dict[str, Any]:
    """Core simulation on a pre-computed (causal) feature frame."""
    n = len(feats)
    if n < 30:
        return {"error": "Not enough data for an advanced backtest (need >= 30 bars)"}
    cfg = normalize_config(config)
    capital = float(max(initial_capital, 1.0))

    # --- clean OHLCV ------------------------------------------------------
    ohlc = feats[["open", "high", "low", "close"]].astype(float).ffill().bfill()
    o = ohlc["open"].to_numpy(dtype=float)
    h = ohlc["high"].to_numpy(dtype=float)
    l = ohlc["low"].to_numpy(dtype=float)
    c = ohlc["close"].to_numpy(dtype=float)
    vol = (
        pd.to_numeric(feats["volume"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        if "volume" in feats.columns
        else np.zeros(n, dtype=float)
    )
    vol = np.where(np.isfinite(vol) & (vol > 0), vol, 0.0)
    vol20 = (
        pd.to_numeric(feats["vol_20"], errors="coerce").to_numpy(dtype=float)
        if "vol_20" in feats.columns
        else np.full(n, np.nan)
    )
    h = np.maximum(np.maximum(h, o), c)
    l = np.minimum(np.minimum(l, o), c)
    o = np.maximum(o, 1e-9)
    h = np.maximum(h, 1e-9)
    l = np.maximum(l, 1e-9)
    c = np.maximum(c, 1e-9)

    # --- desired direction & weight (causal) ------------------------------
    direction_raw, sig_weight, rules_desc = _direction_series(feats, strategy, params, rules, bool(cfg["long_only"]))
    direction = np.sign(np.nan_to_num(direction_raw, nan=0.0, posinf=0.0, neginf=0.0))
    if cfg["long_only"]:
        direction = np.clip(direction, 0.0, 1.0)
    sig_weight = np.clip(np.nan_to_num(sig_weight, nan=0.0, posinf=0.0, neginf=0.0), 0.0, 1.0)
    if strategy == "rules":
        sig_weight = np.where(direction != 0, 1.0, 0.0)
    else:
        # Strategies whose positive signals carry no magnitude (e.g. buy & hold
        # or a pure sign series) size at 100% of the configured cap.
        sig_weight = np.where((direction != 0) & (sig_weight <= 1e-12), 1.0, sig_weight)

    close_ret = np.zeros(n, dtype=float)
    close_ret[1:] = c[1:] / c[:-1] - 1.0
    # Return of the strategy's *previous* signal, used for causal Kelly sizing.
    strat_lag_ret = np.zeros(n, dtype=float)
    strat_lag_ret[1:] = direction[:-1] * close_ret[1:]

    commission_rate = cfg["fee_bps"] / 10_000.0
    slip_rate = cfg["slippage_bps"] / 10_000.0
    half_spread = cfg["spread_bps"] / 20_000.0
    sizing = cfg["sizing"]
    max_pos_frac = cfg["max_position_pct"] / 100.0

    def _exec_price(raw: float, buy: bool, notional_ref: float, idx: int) -> Tuple[float, float]:
        sign = 1.0 if buy else -1.0
        impact = 0.0
        if cfg["impact_coef"] > 0 and vol[idx] > 0 and notional_ref > 0:
            dollar_vol = max(vol[idx] * raw, 1e-9)
            participation = notional_ref / dollar_vol
            sigma = vol20[idx] / math.sqrt(TRADING_DAYS) if math.isfinite(vol20[idx]) and vol20[idx] > 0 else 0.02
            sigma = min(max(float(sigma), 1e-4), 1.0)
            impact = min(0.05, cfg["impact_coef"] * sigma * math.sqrt(max(participation, 0.0)))
        fill = raw * (1.0 + sign * (slip_rate + half_spread + impact))
        return max(fill, 1e-9), impact

    cash = capital
    pos = 0.0
    entry_price = 0.0
    entry_idx = 0
    entry_fee = 0.0
    entry_notional = 0.0
    entry_dir = 0.0
    stop_level = 0.0
    target_level = 0.0
    trail_level: Optional[float] = None
    trade_high = 0.0
    trade_low = 0.0
    next_allowed_idx = 1
    peak_equity = capital
    total_fees = 0.0
    total_slippage_cost = 0.0
    total_impact_cost = 0.0
    halted_entries = 0
    liquidity_capped = 0

    trades: List[Dict[str, Any]] = []
    risk_events: List[Dict[str, Any]] = []
    eq_values: List[float] = [capital]
    exposure_values: List[float] = [0.0]
    entry_bar_idx = -1  # index into eq_values of last flat bar (for drawdown-halt accounting)

    def _set_exits(sign: float, fill: float) -> None:
        nonlocal stop_level, target_level, trail_level
        stop_level = 0.0
        target_level = 0.0
        trail_level = None
        if sign > 0:
            if cfg["stop_loss_pct"] > 0:
                stop_level = fill * (1.0 - cfg["stop_loss_pct"] / 100.0)
            if cfg["trailing_stop_pct"] > 0:
                trail_level = fill * (1.0 - cfg["trailing_stop_pct"] / 100.0)
            if cfg["take_profit_pct"] > 0:
                target_level = fill * (1.0 + cfg["take_profit_pct"] / 100.0)
        else:
            if cfg["stop_loss_pct"] > 0:
                stop_level = fill * (1.0 + cfg["stop_loss_pct"] / 100.0)
            if cfg["trailing_stop_pct"] > 0:
                trail_level = fill * (1.0 + cfg["trailing_stop_pct"] / 100.0)
            if cfg["take_profit_pct"] > 0:
                target_level = fill * (1.0 - cfg["take_profit_pct"] / 100.0)

    def _effective_stop() -> Tuple[float, str]:
        levels: List[Tuple[float, str]] = []
        if stop_level > 0:
            levels.append((stop_level, "stop_loss"))
        if trail_level is not None and trail_level > 0:
            levels.append((trail_level, "trailing_stop"))
        if not levels:
            return 0.0, "stop_loss"
        if pos > 0:
            return max(levels, key=lambda x: x[0])
        return min(levels, key=lambda x: x[0])

    def _exit(raw_price: float, idx: int, reason: str) -> None:
        nonlocal cash, pos, entry_price, entry_fee, entry_notional, entry_dir
        nonlocal total_fees, total_slippage_cost, total_impact_cost, next_allowed_idx
        nonlocal stop_level, target_level, trail_level
        qty = abs(pos)
        if qty <= 0:
            return
        is_long = pos > 0
        raw_price = max(float(raw_price), 1e-9)
        fill, impact = _exec_price(raw_price, buy=not is_long, notional_ref=qty * raw_price, idx=idx)
        notional = qty * fill
        fee = notional * commission_rate
        if is_long:
            cash += notional - fee
            gross = (fill - entry_price) * qty
        else:
            cash -= notional + fee
            gross = (entry_price - fill) * qty
        total_fees += fee
        total_slippage_cost += abs(fill - raw_price) * qty
        total_impact_cost += impact * notional
        net = gross - entry_fee - fee
        ret_pct = (net / entry_notional * 100.0) if entry_notional > 0 else 0.0
        if is_long:
            mfe = (trade_high - entry_price) / entry_price * 100.0
            mae = (trade_low - entry_price) / entry_price * 100.0
        else:
            mfe = (entry_price - trade_low) / entry_price * 100.0
            mae = (entry_price - trade_high) / entry_price * 100.0
        trades.append(
            {
                "side": "long" if is_long else "short",
                "entry_date": str(feats.index[entry_idx])[:10],
                "exit_date": str(feats.index[idx])[:10],
                "entry_price": round(float(entry_price), 6),
                "exit_price": round(float(fill), 6),
                "quantity": round(float(qty), 8),
                "notional": round(float(entry_notional), 2),
                "pnl": round(float(net), 2),
                "return_pct": round(float(ret_pct), 2),
                "bars_held": int(idx - entry_idx),
                "exit_reason": reason,
                "fees": round(float(entry_fee + fee), 2),
                "mfe_pct": round(float(mfe), 2),
                "mae_pct": round(float(mae), 2),
            }
        )
        if reason in ("stop_loss", "trailing_stop", "drawdown_halt"):
            next_allowed_idx = max(next_allowed_idx, idx + 1 + (cfg["dd_pause_bars"] if reason == "drawdown_halt" else cfg["cooldown_bars"]))
        pos = 0.0
        entry_price = 0.0
        entry_fee = 0.0
        entry_notional = 0.0
        entry_dir = 0.0
        stop_level = 0.0
        target_level = 0.0
        trail_level = None

    def _entry_target_notional(idx: int, weight: float) -> float:
        nonlocal halted_entries, liquidity_capped
        equity = max(cash, 0.0)
        if equity <= 0:
            return 0.0
        mode = sizing
        if mode == "signal":
            frac = weight * max_pos_frac
        elif mode == "fixed_fraction":
            frac = cfg["fixed_fraction_pct"] / 100.0
        elif mode == "vol_target":
            v = float(vol20[idx]) if math.isfinite(vol20[idx]) and vol20[idx] > 0 else 0.20
            frac = min((cfg["vol_target_pct"] / 100.0) / max(v, 0.01), max_pos_frac)
        elif mode == "risk_per_trade":
            stop_pct = 0.0
            if cfg["stop_loss_pct"] > 0:
                stop_pct = cfg["stop_loss_pct"] / 100.0
            elif cfg["trailing_stop_pct"] > 0:
                stop_pct = cfg["trailing_stop_pct"] / 100.0
            if stop_pct <= 0:
                frac = cfg["fixed_fraction_pct"] / 100.0
            else:
                frac = min((cfg["risk_per_trade_pct"] / 100.0) / stop_pct, max_pos_frac)
        else:  # kelly
            if idx < 31:
                return 0.0
            window = strat_lag_ret[max(1, idx - int(cfg["kelly_lookback"])):idx]
            if len(window) < 20:
                return 0.0
            var = float(np.var(window, ddof=1))
            mean = float(np.mean(window))
            kelly_f = (mean / var) if var > 1e-18 and mean > 0 else 0.0
            frac = min(max(kelly_f, 0.0), 1.0) * cfg["kelly_fraction"] * max_pos_frac
        frac = max(0.0, min(frac, max_pos_frac))
        target = equity * frac
        if cfg["max_participation_pct"] > 0 and vol[idx] > 0 and o[idx] > 0:
            cap = cfg["max_participation_pct"] / 100.0 * vol[idx] * o[idx]
            if target > cap:
                target = cap
                liquidity_capped += 1
        return max(target, 0.0)

    for i in range(1, n):
        desired = float(direction[i - 1])
        if not math.isfinite(desired):
            desired = 0.0
        closed_dir = 0.0

        # --- 1) protective exits at the open (gap handling) ----------------
        if pos != 0:
            eff, eff_reason = _effective_stop()
            if pos > 0:
                if eff > 0 and o[i] <= eff:
                    closed_dir = 1.0
                    _exit(o[i], i, eff_reason)
                elif target_level > 0 and o[i] >= target_level:
                    closed_dir = 1.0
                    _exit(o[i], i, "take_profit")
            else:
                if eff > 0 and o[i] >= eff:
                    closed_dir = -1.0
                    _exit(o[i], i, eff_reason)
                elif target_level > 0 and o[i] <= target_level:
                    closed_dir = -1.0
                    _exit(o[i], i, "take_profit")

        # --- 2) signal exit / flip at the open ------------------------------
        if pos != 0:
            cur_dir = 1.0 if pos > 0 else -1.0
            if desired != cur_dir:
                closed_dir = cur_dir
                _exit(o[i], i, "signal")

        # --- 3) entry at the open -------------------------------------------
        if (
            pos == 0
            and desired != 0
            and i >= next_allowed_idx
            and closed_dir != desired
        ):
            weight = float(sig_weight[i - 1]) if math.isfinite(sig_weight[i - 1]) else 0.0
            target_notional = _entry_target_notional(i, weight)
            if target_notional > 0:
                raw = o[i]
                fill, impact = _exec_price(raw, buy=desired > 0, notional_ref=target_notional, idx=i)
                qty = target_notional / fill
                notional = qty * fill
                fee = notional * commission_rate
                if desired > 0:
                    if notional + fee > cash:
                        qty = max(0.0, (cash / (1.0 + commission_rate)) / fill)
                        notional = qty * fill
                        fee = notional * commission_rate
                    if qty > 1e-12:
                        cash -= notional + fee
                        pos = qty
                    else:
                        qty = 0.0
                else:
                    if qty > 1e-12:
                        cash += notional - fee
                        pos = -qty
                    else:
                        qty = 0.0
                if qty > 1e-12:
                    entry_price = fill
                    entry_idx = i
                    entry_fee = fee
                    entry_notional = notional
                    entry_dir = desired
                    total_fees += fee
                    total_slippage_cost += abs(fill - raw) * qty
                    total_impact_cost += impact * notional
                    _set_exits(desired, fill)
                    trade_high = max(h[i], fill)
                    trade_low = min(l[i], fill)
                    # An entry can only happen on a flat book; guard against a
                    # zero-equity fluke leaving cash negative.
                    if cash < -1e-6:
                        cash = 0.0

        # --- 4) intrabar protective exits (stop checked before target) -----
        if pos != 0:
            if h[i] > trade_high:
                trade_high = h[i]
            if l[i] < trade_low:
                trade_low = l[i]
            eff, eff_reason = _effective_stop()
            if pos > 0:
                if eff > 0 and l[i] <= eff:
                    raw = o[i] if o[i] < eff else eff
                    _exit(raw, i, eff_reason)
                elif target_level > 0 and h[i] >= target_level:
                    raw = o[i] if o[i] > target_level else target_level
                    _exit(raw, i, "take_profit")
            else:
                if eff > 0 and h[i] >= eff:
                    raw = o[i] if o[i] > eff else eff
                    _exit(raw, i, eff_reason)
                elif target_level > 0 and l[i] <= target_level:
                    raw = o[i] if o[i] < target_level else target_level
                    _exit(raw, i, "take_profit")

        # --- 5) time stop at the close --------------------------------------
        if pos != 0 and cfg["time_stop_bars"] > 0 and (i - entry_idx) >= cfg["time_stop_bars"]:
            _exit(c[i], i, "time_stop")

        # --- 6) ratchet trailing stop on the close --------------------------
        if pos != 0 and cfg["trailing_stop_pct"] > 0:
            pct = cfg["trailing_stop_pct"] / 100.0
            if pos > 0:
                candidate = c[i] * (1.0 - pct)
                trail_level = candidate if trail_level is None else max(trail_level, candidate)
            else:
                candidate = c[i] * (1.0 + pct)
                trail_level = candidate if trail_level is None else min(trail_level, candidate)

        # --- 7) mark to market and drawdown circuit breaker -----------------
        equity = cash + pos * c[i]
        if equity > peak_equity:
            peak_equity = equity
        dd = (equity / peak_equity - 1.0) if peak_equity > 0 else 0.0
        if pos != 0 and cfg["max_drawdown_pct"] > 0 and dd <= -cfg["max_drawdown_pct"] / 100.0:
            if len(risk_events) < 100:
                risk_events.append(
                    {
                        "date": str(feats.index[i])[:10],
                        "event": "drawdown_halt",
                        "drawdown_pct": round(float(dd) * 100.0, 2),
                        "equity": round(float(equity), 2),
                        "pause_bars": int(cfg["dd_pause_bars"]),
                    }
                )
            _exit(c[i], i, "drawdown_halt")
            equity = cash
            if equity > peak_equity:
                peak_equity = equity
        eq_values.append(equity)
        exposure_values.append(abs(pos * c[i]) / equity if equity > 0 else 0.0)

    # --- series & metrics --------------------------------------------------
    index = feats.index
    equity_series = pd.Series(eq_values, index=index, dtype=float)
    returns = equity_series.pct_change().fillna(0.0)
    bench_series = pd.Series(c, index=index, dtype=float)
    bench_returns = bench_series.pct_change().fillna(0.0)
    benchmark_equity = capital * bench_series / float(c[0])
    drawdown_series = equity_series / equity_series.cummax() - 1.0
    trade_returns = [t["return_pct"] / 100.0 for t in trades]
    exposure_mean = float(np.mean(exposure_values)) if exposure_values else 0.0

    stats: Dict[str, Any] = analytics.summarize(returns, equity_series, trade_returns, exposure_mean)
    stats.update(_relative_metrics(returns, bench_returns))
    stats.update(_trade_metrics(trades))
    stats.update(
        {
            "benchmark_return_pct": round(float(bench_series.iloc[-1] / bench_series.iloc[0] - 1.0) * 100.0, 2),
            "turnover_annual_pct": round(float(np.mean(np.abs(np.diff(np.r_[0.0, exposure_values]))) * TRADING_DAYS * 100.0), 1),
            "fees_paid": round(float(total_fees), 2),
            "longest_drawdown_bars": int(_longest_drawdown(drawdown_series)),
            "best_month_pct": 0.0,
            "worst_month_pct": 0.0,
            "costs": {
                "fees_paid": round(float(total_fees), 2),
                "slippage_estimate": round(float(total_slippage_cost), 2),
                "impact_estimate": round(float(total_impact_cost), 2),
                "total_friction_estimate": round(float(total_fees + total_slippage_cost), 2),
            },
            "open_position": None
            if pos == 0
            else {
                "side": "long" if pos > 0 else "short",
                "quantity": round(float(abs(pos)), 8),
                "entry_price": round(float(entry_price), 6),
                "entry_date": str(index[entry_idx])[:10],
                "marked_price": round(float(c[-1]), 6),
                "unrealized_pnl": round(float((float(c[-1]) - entry_price) * pos), 2),
            },
        }
    )

    monthly = _monthly_returns(returns)
    if monthly:
        all_months = [m for row in monthly for m in row["months"] if m is not None]
        if all_months:
            stats["best_month_pct"] = round(max(all_months), 2)
            stats["worst_month_pct"] = round(min(all_months), 2)
    stats["monthly_returns"] = monthly

    rolling = returns.rolling(63, min_periods=40).apply(
        lambda x: float(np.mean(x) / np.std(x, ddof=1) * math.sqrt(TRADING_DAYS)) if np.std(x, ddof=1) > 0 else 0.0,
        raw=True,
    )

    result: Dict[str, Any] = {
        "mode": "advanced",
        "engine": "event_driven",
        "strategy": strategy,
        "strategy_label": "Custom rules (Strategy Lab)" if strategy == "rules" else STRATEGY_CATALOG.get(strategy, strategy),
        "symbol": symbol,
        "initial_capital": capital,
        "config": cfg,
        "period": {"start": str(index[0])[:10], "end": str(index[-1])[:10], "bars": int(n)},
        "rules_description": rules_desc,
        "data_quality": {
            "bars": int(n),
            "liquidity_capped_entries": int(liquidity_capped),
            "risk_events": len(risk_events),
        },
        "trade_log": trades,
        "risk_events": risk_events,
    }
    if strategy == "rules" and rules is not None:
        result["rules"] = rules
    result.update(stats)
    result["metrics"] = stats
    if include_curve:
        result["equity_curve"] = _equity_points(index, equity_series, benchmark_equity, drawdown_series, rolling)
    if monte_carlo_enabled:
        result["monte_carlo"] = robustness.monte_carlo(returns, initial_capital=capital, dd_limit_pct=20.0)
    if include_returns:
        # Internal hand-off for the optimizer / robustness analytics; the API
        # endpoints never request this (it is stripped before returning).
        result["_returns"] = [float(x) for x in returns.to_numpy(dtype=float)]
    result["warnings"] = _warnings(stats, strategy, cfg)
    return result


def _longest_drawdown(drawdown: pd.Series) -> int:
    longest = cur = 0
    for v in drawdown.to_numpy(dtype=float):
        if v < -1e-12:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0
    return longest


def _warnings(stats: Dict[str, Any], strategy: str, cfg: Dict[str, Any]) -> List[str]:
    notes: List[str] = []
    if stats.get("trades", 0) < 5:
        notes.append("Fewer than 5 closed trades — performance statistics are not statistically meaningful yet.")
    if cfg.get("impact_coef", 0.0) <= 0 and cfg.get("max_participation_pct", 0.0) <= 0:
        notes.append("Market impact and liquidity caps are off; enable them for large orders or thin markets.")
    notes.append("Backtest results are hypothetical, exclude taxes/borrow costs unless modelled, and do not guarantee future results.")
    return notes


def run_advanced_backtest(
    df: pd.DataFrame,
    strategy: str = "ensemble",
    params: Optional[Dict[str, Any]] = None,
    rules: Optional[Dict[str, Any]] = None,
    initial_capital: float = 100_000.0,
    config: Optional[Dict[str, Any]] = None,
    include_curve: bool = True,
    monte_carlo: bool = True,
    symbol: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the event-driven backtester on an OHLCV frame."""
    if df is None or df.empty:
        return {"error": "No price data available"}
    try:
        feats = compute_features(df)
        return _run_on_features(
            feats,
            strategy=strategy,
            params=params,
            rules=rules,
            initial_capital=initial_capital,
            config=config,
            include_curve=include_curve,
            monte_carlo_enabled=monte_carlo,
            symbol=symbol,
        )
    except ValueError as exc:
        # Config, unknown strategy and rule validation errors are reported as
        # structured errors rather than escaping to callers.
        return {"error": str(exc)}
