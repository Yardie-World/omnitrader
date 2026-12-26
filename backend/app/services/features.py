"""Technical feature engineering (pure pandas/numpy).

No TA-Lib / pandas-ta dependency is required, so the engine always runs.
All functions are vectorized and free of look-ahead: a value at row *t* only
uses data up to and including *t*.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

EPS = 1e-9


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False, min_periods=span).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / (avg_loss + EPS)
    return 100.0 - (100.0 / (1.0 + rs))


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def bollinger(close: pd.Series, period: int = 20, num_std: float = 2.0):
    mid = close.rolling(period, min_periods=period).mean()
    std = close.rolling(period, min_periods=period).std()
    upper = mid + num_std * std
    lower = mid - num_std * std
    pct_b = (close - lower) / (upper - lower + EPS)
    width = (upper - lower) / (mid + EPS)
    return mid, upper, lower, pct_b, width


def _slope(series: pd.Series, window: int) -> pd.Series:
    """Rolling OLS slope of price vs time, normalised by price level."""
    x = np.arange(window, dtype=float)

    def _fit(y: np.ndarray) -> float:
        if np.isnan(y).any():
            return np.nan
        xm = x.mean()
        ym = y.mean()
        denom = ((x - xm) ** 2).sum()
        if denom < EPS:
            return 0.0
        return float(((x - xm) * (y - ym)).sum() / denom)

    raw = series.rolling(window, min_periods=window).apply(_fit, raw=True)
    return raw / (series.abs() + EPS)


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of *df* with a rich set of engineered features.

    Expects columns: open, high, low, close, volume (case-insensitive).
    """
    df = df.copy()
    df.columns = [c.lower() for c in df.columns]
    required = {"open", "high", "low", "close"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing OHLC columns: {missing}")
    if "volume" not in df.columns:
        df["volume"] = 0.0

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    volume = df["volume"].astype(float)

    out = df.copy()
    out["ret_1"] = close.pct_change()
    out["log_ret"] = np.log(close / close.shift(1))

    # Trend
    out["sma_20"] = close.rolling(20, min_periods=20).mean()
    out["sma_50"] = close.rolling(50, min_periods=50).mean()
    out["sma_200"] = close.rolling(200, min_periods=50).mean()
    out["ema_12"] = _ema(close, 12)
    out["ema_26"] = _ema(close, 26)
    out["trend_slope_20"] = _slope(close, 20)
    out["trend_slope_60"] = _slope(close, 60)

    # Momentum
    out["mom_10"] = close.pct_change(10)
    out["mom_20"] = close.pct_change(20)
    out["mom_60"] = close.pct_change(60)
    out["roc_5"] = close.pct_change(5)
    macd_line, signal_line, hist = macd(close)
    out["macd"] = macd_line
    out["macd_signal"] = signal_line
    out["macd_hist"] = hist

    # Mean reversion
    out["rsi_14"] = rsi(close, 14)
    mid, upper, lower, pct_b, width = bollinger(close, 20, 2.0)
    out["bb_mid"] = mid
    out["bb_upper"] = upper
    out["bb_lower"] = lower
    out["bb_pct_b"] = pct_b
    out["bb_width"] = width
    out["zscore_20"] = (close - out["sma_20"]) / (close.rolling(20, min_periods=20).std() + EPS)
    out["dist_sma50"] = (close - out["sma_50"]) / (out["sma_50"] + EPS)

    # Volatility / risk
    out["atr_14"] = atr(high, low, close, 14)
    out["atr_pct"] = out["atr_14"] / (close + EPS)
    out["vol_20"] = out["ret_1"].rolling(20, min_periods=20).std() * np.sqrt(252)
    out["vol_60"] = out["ret_1"].rolling(60, min_periods=20).std() * np.sqrt(252)

    # Volume
    vol_mean = volume.rolling(20, min_periods=20).mean()
    vol_std = volume.rolling(20, min_periods=20).std()
    out["volume_z"] = (volume - vol_mean) / (vol_std + EPS)
    out["dollar_vol"] = close * volume

    # High/low context
    out["high_20"] = high.rolling(20, min_periods=20).max()
    out["low_20"] = low.rolling(20, min_periods=20).min()
    out["pos_in_range_20"] = (close - out["low_20"]) / (out["high_20"] - out["low_20"] + EPS)

    return out


def latest_features(df: pd.DataFrame) -> Optional[dict]:
    """Feature snapshot for the most recent (complete) bar."""
    feats = compute_features(df)
    if feats.empty:
        return None
    row = feats.iloc[-1]
    return {k: (None if pd.isna(v) else float(v)) for k, v in row.items()}
