"""Declarative rule-based strategy language for the Strategy Lab.

A ruleset is plain JSON — never Python code — so it is safe to accept from the
API and evaluate server-side:

    {
      "name": "RSI pullback in uptrend",
      "long_entry": {"all": [
          {"left": "close", "op": "gt", "right": "sma_200"},
          {"left": "rsi_14", "op": "lt", "right": 35}
      ]},
      "long_exit": {"any": [
          {"left": "rsi_14", "op": "gt", "right": 60},
          {"left": "close", "op": "cross_below", "right": "sma_50"}
      ]}
    }

Groups: ``{"all": [...]}``, ``{"any": [...]}``, ``{"not": <group or condition>}``.
Conditions compare an indicator (or price column) to a constant or another
indicator. All indicators are causal (computed from data up to and including the
current bar); a rule state observed at bar *t* is executed at bar *t+1* open by
the backtest engine, so there is no look-ahead.
"""
from __future__ import annotations

import json
import math
from typing import Any, Dict, List

import numpy as np
import pandas as pd

MAX_RULES_BYTES = 16 * 1024
MAX_CONDITIONS = 24
MAX_GROUP_DEPTH = 4
MAX_LIST_ITEMS = 24


class RuleError(ValueError):
    """Raised when a rule strategy is malformed or references unknown fields."""


# key -> metadata. Every key is a column produced by
# ``app.services.features.compute_features``.
INDICATOR_CATALOG: Dict[str, Dict[str, str]] = {
    "close": {"label": "Close price", "category": "Price", "description": "Latest bar close"},
    "open": {"label": "Open price", "category": "Price", "description": "Bar open"},
    "high": {"label": "High price", "category": "Price", "description": "Bar high"},
    "low": {"label": "Low price", "category": "Price", "description": "Bar low"},
    "volume": {"label": "Volume", "category": "Price", "description": "Bar volume"},
    "ret_1": {"label": "1-bar return", "category": "Price", "description": "Close-to-close return (fraction)"},
    "sma_20": {"label": "SMA 20", "category": "Trend", "description": "20-bar simple moving average"},
    "sma_50": {"label": "SMA 50", "category": "Trend", "description": "50-bar simple moving average"},
    "sma_200": {"label": "SMA 200", "category": "Trend", "description": "200-bar simple moving average (partial from 50 bars)"},
    "ema_12": {"label": "EMA 12", "category": "Trend", "description": "12-bar exponential moving average"},
    "ema_26": {"label": "EMA 26", "category": "Trend", "description": "26-bar exponential moving average"},
    "dist_sma50": {"label": "Distance from SMA 50", "category": "Trend", "description": "(close - SMA50) / SMA50"},
    "trend_slope_20": {"label": "Trend slope 20", "category": "Trend", "description": "Rolling 20-bar OLS slope, normalised by price"},
    "rsi_14": {"label": "RSI 14", "category": "Momentum", "description": "Wilder-style RSI, 0-100"},
    "macd": {"label": "MACD line", "category": "Momentum", "description": "EMA12 - EMA26"},
    "macd_signal": {"label": "MACD signal", "category": "Momentum", "description": "9-bar EMA of MACD"},
    "macd_hist": {"label": "MACD histogram", "category": "Momentum", "description": "MACD - signal"},
    "mom_10": {"label": "Momentum 10", "category": "Momentum", "description": "10-bar return (fraction)"},
    "mom_20": {"label": "Momentum 20", "category": "Momentum", "description": "20-bar return (fraction)"},
    "mom_60": {"label": "Momentum 60", "category": "Momentum", "description": "60-bar return (fraction)"},
    "roc_5": {"label": "ROC 5", "category": "Momentum", "description": "5-bar rate of change (fraction)"},
    "zscore_20": {"label": "Z-score 20", "category": "Mean reversion", "description": "(close - SMA20) / rolling std"},
    "bb_upper": {"label": "Bollinger upper", "category": "Mean reversion", "description": "20-bar, 2-sigma upper band"},
    "bb_lower": {"label": "Bollinger lower", "category": "Mean reversion", "description": "20-bar, 2-sigma lower band"},
    "bb_pct_b": {"label": "Bollinger %B", "category": "Mean reversion", "description": "Position inside the Bollinger bands (0-1)"},
    "bb_width": {"label": "Bollinger width", "category": "Volatility", "description": "(upper - lower) / mid"},
    "atr_14": {"label": "ATR 14", "category": "Volatility", "description": "Average true range"},
    "atr_pct": {"label": "ATR %", "category": "Volatility", "description": "ATR / close"},
    "vol_20": {"label": "Volatility 20", "category": "Volatility", "description": "20-bar annualised realised volatility (fraction)"},
    "vol_60": {"label": "Volatility 60", "category": "Volatility", "description": "60-bar annualised realised volatility (fraction)"},
    "volume_z": {"label": "Volume z-score", "category": "Volume", "description": "Volume vs 20-bar mean, in std units"},
    "dollar_vol": {"label": "Dollar volume", "category": "Volume", "description": "Close x volume"},
    "pos_in_range_20": {"label": "Position in 20-bar range", "category": "Range", "description": "0 at 20-bar low, 1 at 20-bar high"},
    # ---- Extended evidence-based indicator set -----------------------------
    "sma_5": {"label": "SMA 5", "category": "Trend", "description": "5-bar simple moving average (classic Connors exit line)"},
    "ema_20": {"label": "EMA 20", "category": "Trend", "description": "20-bar exponential moving average"},
    "ema_50": {"label": "EMA 50", "category": "Trend", "description": "50-bar exponential moving average"},
    "adx_14": {"label": "ADX 14", "category": "Trend", "description": "Trend-strength index (above ~20-25 = trending, below ~20 = range)"},
    "plus_di_14": {"label": "+DI 14", "category": "Trend", "description": "Positive directional indicator (buyers' directional pressure)"},
    "minus_di_14": {"label": "-DI 14", "category": "Trend", "description": "Negative directional indicator (sellers' directional pressure)"},
    "supertrend": {"label": "Supertrend line", "category": "Trend", "description": "ATR trailing-stop trend line (10, 3×)"},
    "supertrend_dir": {"label": "Supertrend direction", "category": "Trend", "description": "+1 uptrend, -1 downtrend, 0 during warm-up"},
    "ichi_tenkan_9": {"label": "Ichimoku Tenkan", "category": "Trend", "description": "9-bar conversion line (midpoint of 9-bar high/low)"},
    "ichi_kijun_26": {"label": "Ichimoku Kijun", "category": "Trend", "description": "26-bar base line (midpoint of 26-bar high/low)"},
    "ichi_span_a": {"label": "Ichimoku Span A", "category": "Trend", "description": "Unshifted (Tenkan + Kijun) / 2 cloud edge"},
    "ichi_span_b": {"label": "Ichimoku Span B", "category": "Trend", "description": "Unshifted 52-bar midpoint cloud edge"},
    "rsi_2": {"label": "RSI 2 (Connors)", "category": "Momentum", "description": "2-bar RSI; <10 oversold, >90 overbought in the classic pullback rule"},
    "stoch_k_14": {"label": "Stochastic %K", "category": "Momentum", "description": "14-bar Stochastic %K (0-100)"},
    "stoch_d_14": {"label": "Stochastic %D", "category": "Momentum", "description": "3-bar SMA of %K (signal line)"},
    "williams_r_14": {"label": "Williams %R 14", "category": "Momentum", "description": "14-bar Williams %R (-100 to 0)"},
    "cci_20": {"label": "CCI 20", "category": "Momentum", "description": "20-bar Commodity Channel Index"},
    "mfi_14": {"label": "MFI 14", "category": "Volume", "description": "14-bar Money Flow Index (volume-weighted RSI, 0-100)"},
    "obv": {"label": "OBV", "category": "Volume", "description": "Cumulative On-Balance Volume"},
    "obv_ema_20": {"label": "OBV EMA 20", "category": "Volume", "description": "20-bar EMA of On-Balance Volume (compare to OBV for flow direction)"},
    "volume_sma_20": {"label": "Volume SMA 20", "category": "Volume", "description": "20-bar average volume"},
    "volume_ratio_20": {"label": "Volume ratio 20", "category": "Volume", "description": "Current volume divided by the 20-bar average volume"},
    "vwap_20": {"label": "VWAP 20", "category": "Volume", "description": "Rolling 20-bar volume-weighted average price"},
    "donchian_upper_20": {"label": "Donchian upper 20", "category": "Range", "description": "Highest high of the last 20 bars"},
    "donchian_lower_20": {"label": "Donchian lower 20", "category": "Range", "description": "Lowest low of the last 20 bars"},
    "donchian_mid_20": {"label": "Donchian mid 20", "category": "Range", "description": "Midpoint of the 20-bar Donchian channel"},
    "donchian_upper_20_prev": {"label": "Donchian upper 20 (prior bar)", "category": "Range", "description": "Previous bar's 20-bar highest high — use for breakout rules"},
    "donchian_lower_20_prev": {"label": "Donchian lower 20 (prior bar)", "category": "Range", "description": "Previous bar's 20-bar lowest low — use for breakdown/exit rules"},
    "keltner_upper_20": {"label": "Keltner upper 20", "category": "Volatility", "description": "EMA20 + 2 × ATR10"},
    "keltner_mid_20": {"label": "Keltner mid 20", "category": "Volatility", "description": "EMA20 (Keltner centre line)"},
    "keltner_lower_20": {"label": "Keltner lower 20", "category": "Volatility", "description": "EMA20 − 2 × ATR10"},
}

OPERATORS: Dict[str, str] = {
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
    "cross_above": "crosses above",
    "cross_below": "crosses below",
}

OPS = tuple(OPERATORS.keys())


def indicator_catalog() -> List[Dict[str, str]]:
    return [{"key": k, **v} for k, v in INDICATOR_CATALOG.items()]


def operator_catalog() -> List[Dict[str, str]]:
    return [{"key": k, "label": v} for k, v in OPERATORS.items()]


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuleError(f"{field} must be a number")
    num = float(value)
    if not math.isfinite(num):
        raise RuleError(f"{field} must be finite")
    return num


def _validate_condition(cond: Any, counter: List[int]) -> Dict[str, Any]:
    if not isinstance(cond, dict):
        raise RuleError("condition must be an object")
    if set(cond.keys()) != {"left", "op", "right"}:
        raise RuleError("condition must have exactly left, op and right")
    left = cond["left"]
    if not isinstance(left, str) or left not in INDICATOR_CATALOG:
        raise RuleError(f"unknown indicator: {left!r}")
    op = cond["op"]
    if op not in OPERATORS:
        raise RuleError(f"unknown operator: {op!r}")
    right = cond["right"]
    if isinstance(right, str):
        if right not in INDICATOR_CATALOG:
            raise RuleError(f"unknown indicator: {right!r}")
        right_norm: Any = right
    else:
        right_norm = _finite_number(right, "condition right value")
    counter[0] += 1
    if counter[0] > MAX_CONDITIONS:
        raise RuleError(f"a ruleset may contain at most {MAX_CONDITIONS} conditions")
    return {"left": left, "op": op, "right": right_norm}


def _validate_group(group: Any, counter: List[int], depth: int = 0) -> Dict[str, Any]:
    if depth > MAX_GROUP_DEPTH:
        raise RuleError(f"rule groups may be nested at most {MAX_GROUP_DEPTH} levels deep")
    if not isinstance(group, dict):
        raise RuleError("rule group must be an object")
    if "left" in group or "op" in group:
        return _validate_condition(group, counter)
    if len(group) != 1:
        raise RuleError("a group must contain exactly one of 'all', 'any' or 'not'")
    key, items = next(iter(group.items()))
    if key in ("all", "any"):
        if not isinstance(items, list) or not items:
            raise RuleError(f"'{key}' must be a non-empty list")
        if len(items) > MAX_LIST_ITEMS:
            raise RuleError(f"'{key}' may contain at most {MAX_LIST_ITEMS} items")
        return {key: [_validate_group(item, counter, depth + 1) for item in items]}
    if key == "not":
        return {"not": _validate_group(items, counter, depth + 1)}
    raise RuleError("a group must contain exactly one of 'all', 'any' or 'not'")


def validate_rules(rules: Any) -> Dict[str, Any]:
    """Validate and normalise a ruleset. Raises :class:`RuleError`."""
    if not isinstance(rules, dict):
        raise RuleError("rules must be an object")
    try:
        encoded = json.dumps(rules, allow_nan=False)
    except (TypeError, ValueError):
        raise RuleError("rules must be JSON-serialisable")
    if len(encoded.encode("utf-8")) > MAX_RULES_BYTES:
        raise RuleError("rules are too large")
    allowed = {"name", "long_entry", "long_exit", "short_entry", "short_exit", "allow_short", "notes"}
    extra = set(rules.keys()) - allowed
    if extra:
        raise RuleError(f"unknown ruleset field(s): {', '.join(sorted(extra))}")

    for required in ("long_entry", "long_exit"):
        if required not in rules:
            raise RuleError(f"ruleset requires '{required}'")

    counter = [0]
    normalized: Dict[str, Any] = {
        "long_entry": _validate_group(rules["long_entry"], counter),
        "long_exit": _validate_group(rules["long_exit"], counter),
    }
    allow_short = bool(rules.get("allow_short", False))
    if allow_short:
        for required in ("short_entry", "short_exit"):
            if required not in rules:
                raise RuleError(f"short rules require '{required}' (or set allow_short=false)")
        normalized["short_entry"] = _validate_group(rules["short_entry"], counter)
        normalized["short_exit"] = _validate_group(rules["short_exit"], counter)
    elif rules.get("short_entry") is not None or rules.get("short_exit") is not None:
        # Keep them out of evaluation when shorting is disabled: validate anyway
        # so a malformed rule isn't silently ignored.
        if rules.get("short_entry") is not None:
            _validate_group(rules["short_entry"], counter)
        if rules.get("short_exit") is not None:
            _validate_group(rules["short_exit"], counter)
    normalized["allow_short"] = allow_short
    name = rules.get("name")
    if name is not None:
        if not isinstance(name, str) or len(name) > 80:
            raise RuleError("name must be a string of at most 80 characters")
        normalized["name"] = name.strip() or "Custom rules"
    return normalized


def _column(feats: pd.DataFrame, name: str) -> pd.Series:
    if name not in INDICATOR_CATALOG:
        raise RuleError(f"unknown indicator: {name!r}")
    if name not in feats.columns:
        raise RuleError(f"indicator not available in feature frame: {name!r}")
    return pd.to_numeric(feats[name], errors="coerce").astype(float)


def _eval_condition(cond: Dict[str, Any], feats: pd.DataFrame) -> pd.Series:
    left = _column(feats, cond["left"])
    right = cond["right"]
    op = cond["op"]
    if isinstance(right, str):
        right_s = _column(feats, right)
        prev_right = right_s.shift(1)
    else:
        right_s = float(right)
        prev_right = float(right)

    if op == "gt":
        res = left > right_s
    elif op == "gte":
        res = left >= right_s
    elif op == "lt":
        res = left < right_s
    elif op == "lte":
        res = left <= right_s
    elif op == "cross_above":
        res = (left.shift(1) <= prev_right) & (left > right_s)
    elif op == "cross_below":
        res = (left.shift(1) >= prev_right) & (left < right_s)
    else:  # pragma: no cover - validated earlier
        raise RuleError(f"unknown operator: {op!r}")
    return res.fillna(False).astype(bool)


def _eval_group(group: Dict[str, Any], feats: pd.DataFrame) -> pd.Series:
    if "left" in group:
        return _eval_condition(group, feats)
    key, items = next(iter(group.items()))
    if key == "all":
        out = pd.Series(True, index=feats.index)
        for item in items:
            out &= _eval_group(item, feats)
        return out
    if key == "any":
        out = pd.Series(False, index=feats.index)
        for item in items:
            out |= _eval_group(item, feats)
        return out
    if key == "not":
        return ~_eval_group(items, feats)
    raise RuleError("invalid rule group")  # pragma: no cover


def evaluate_rules(feats: pd.DataFrame, rules: Dict[str, Any], long_only: bool = False) -> pd.Series:
    """Evaluate a (validated) ruleset into a desired direction series (-1/0/+1).

    State at bar *t* uses only data up to bar *t*; execution happens on bar *t+1*
    in the event-driven backtester.
    """
    n = len(feats)
    if n == 0:
        return pd.Series(dtype=float)
    long_entry = _eval_group(rules["long_entry"], feats).to_numpy(dtype=bool)
    long_exit = _eval_group(rules["long_exit"], feats).to_numpy(dtype=bool)
    allow_short = bool(rules.get("allow_short")) and not long_only
    if allow_short and rules.get("short_entry") is not None and rules.get("short_exit") is not None:
        short_entry = _eval_group(rules["short_entry"], feats).to_numpy(dtype=bool)
        short_exit = _eval_group(rules["short_exit"], feats).to_numpy(dtype=bool)
    else:
        allow_short = False
        short_entry = np.zeros(n, dtype=bool)
        short_exit = np.zeros(n, dtype=bool)

    out = np.zeros(n, dtype=float)
    state = 0.0
    for i in range(n):
        if state == 0.0:
            if long_entry[i]:
                state = 1.0
            elif allow_short and short_entry[i]:
                state = -1.0
        elif state > 0.0:
            if long_exit[i]:
                state = -1.0 if (allow_short and short_entry[i] and not long_entry[i]) else 0.0
        else:
            if short_exit[i]:
                state = 1.0 if (long_entry[i] and not short_entry[i]) else 0.0
        out[i] = state
    return pd.Series(out, index=feats.index, dtype=float)


def _describe_group(group: Dict[str, Any]) -> str:
    if "left" in group:
        return f"{group['left']} {OPERATORS[group['op']]} {group['right']}"
    key, items = next(iter(group.items()))
    if key == "not":
        return f"not({_describe_group(items)})"
    joiner = " AND " if key == "all" else " OR "
    return "(" + joiner.join(_describe_group(item) for item in items) + ")"


def describe_rules(rules: Dict[str, Any]) -> str:
    parts = [f"Long entry: {_describe_group(rules['long_entry'])}", f"Long exit: {_describe_group(rules['long_exit'])}"]
    if rules.get("allow_short") and rules.get("short_entry") and rules.get("short_exit"):
        parts.append(f"Short entry: {_describe_group(rules['short_entry'])}")
        parts.append(f"Short exit: {_describe_group(rules['short_exit'])}")
    if rules.get("name"):
        parts.insert(0, str(rules["name"]))
    return " | ".join(parts)
