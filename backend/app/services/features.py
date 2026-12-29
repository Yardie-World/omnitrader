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


def adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14):
    """Wilder ADX and directional indicators (causal)."""
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=close.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=close.index)
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    alpha = 1.0 / max(1, int(period))
    atr_ = tr.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    plus_di = 100.0 * plus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / (atr_ + EPS)
    minus_di = 100.0 * minus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / (atr_ + EPS)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di + EPS)
    adx_series = dx.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    return adx_series, plus_di, minus_di


def stochastic(high: pd.Series, low: pd.Series, close: pd.Series, k_period: int = 14, d_period: int = 3):
    ll = low.rolling(k_period, min_periods=k_period).min()
    hh = high.rolling(k_period, min_periods=k_period).max()
    k = 100.0 * (close - ll) / (hh - ll + EPS)
    d = k.rolling(d_period, min_periods=d_period).mean()
    return k, d


def williams_r(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    hh = high.rolling(period, min_periods=period).max()
    ll = low.rolling(period, min_periods=period).min()
    return -100.0 * (hh - close) / (hh - ll + EPS)


def cci(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 20) -> pd.Series:
    tp = (high + low + close) / 3.0
    sma_tp = tp.rolling(period, min_periods=period).mean()
    mad = tp.rolling(period, min_periods=period).apply(
        lambda x: float(np.mean(np.abs(x - x.mean()))), raw=True
    )
    return (tp - sma_tp) / (0.015 * mad + EPS)


def mfi(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series, period: int = 14) -> pd.Series:
    tp = (high + low + close) / 3.0
    raw = tp * volume.fillna(0.0)
    direction = tp.diff()
    pos_flow = raw.where(direction > 0, 0.0)
    neg_flow = raw.where(direction < 0, 0.0)
    pos_sum = pos_flow.rolling(period, min_periods=period).sum()
    neg_sum = neg_flow.rolling(period, min_periods=period).sum()
    ratio = pos_sum / (neg_sum + EPS)
    return 100.0 - (100.0 / (1.0 + ratio))


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff().fillna(0.0))
    return (direction * volume.fillna(0.0)).cumsum()


def donchian(high: pd.Series, low: pd.Series, period: int = 20):
    upper = high.rolling(period, min_periods=period).max()
    lower = low.rolling(period, min_periods=period).min()
    return upper, lower, (upper + lower) / 2.0


def keltner(
    close: pd.Series, high: pd.Series, low: pd.Series,
    ema_period: int = 20, atr_period: int = 10, mult: float = 2.0,
):
    mid = _ema(close, ema_period)
    atr_ = atr(high, low, close, atr_period)
    return mid + mult * atr_, mid, mid - mult * atr_


def supertrend(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 10, multiplier: float = 3.0):
    """ATR trailing-stop trend indicator. Returns (line, direction ±1).

    ``direction`` is 0 during the ATR warm-up, then +1 (uptrend) or -1
    (downtrend). The band ratchets in the trend's favour and flips when price
    closes through it (causal; confirmed on bar close only).
    """
    atr_ = atr(high, low, close, period)
    hl2 = (high + low) / 2.0
    upper_basic = hl2 + multiplier * atr_
    lower_basic = hl2 - multiplier * atr_
    n = len(close)
    final_upper = np.full(n, np.nan, dtype=float)
    final_lower = np.full(n, np.nan, dtype=float)
    direction = np.zeros(n, dtype=float)
    line = np.full(n, np.nan, dtype=float)
    c = close.to_numpy(dtype=float)
    ub = upper_basic.to_numpy(dtype=float)
    lb = lower_basic.to_numpy(dtype=float)
    trend = 1.0
    started = False
    for i in range(n):
        if not (np.isfinite(ub[i]) and np.isfinite(lb[i])):
            continue
        if not started:
            final_upper[i] = ub[i]
            final_lower[i] = lb[i]
            direction[i] = trend
            line[i] = final_lower[i] if trend > 0 else final_upper[i]
            started = True
            continue
        fu_prev = final_upper[i - 1]
        fl_prev = final_lower[i - 1]
        final_upper[i] = ub[i] if (ub[i] < fu_prev or c[i - 1] > fu_prev) else fu_prev
        final_lower[i] = lb[i] if (lb[i] > fl_prev or c[i - 1] < fl_prev) else fl_prev
        if trend > 0:
            if c[i] < final_lower[i]:
                trend = -1.0
        elif c[i] > final_upper[i]:
            trend = 1.0
        direction[i] = trend
        line[i] = final_lower[i] if trend > 0 else final_upper[i]
    return pd.Series(line, index=close.index), pd.Series(direction, index=close.index)


def ichimoku(high: pd.Series, low: pd.Series, tenkan: int = 9, kijun: int = 26, senkou_b: int = 52):
    """Unshifted Ichimoku lines (values are causal at the current bar)."""
    def _mid(period: int) -> pd.Series:
        return (
            high.rolling(period, min_periods=period).max()
            + low.rolling(period, min_periods=period).min()
        ) / 2.0

    tenkan_s = _mid(tenkan)
    kijun_s = _mid(kijun)
    span_a = (tenkan_s + kijun_s) / 2.0
    span_b = _mid(senkou_b)
    return tenkan_s, kijun_s, span_a, span_b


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

    # ---- Extended evidence-based indicator set (all causal) ----------------
    out["sma_5"] = close.rolling(5, min_periods=5).mean()
    out["ema_20"] = _ema(close, 20)
    out["ema_50"] = _ema(close, 50)
    out["rsi_2"] = rsi(close, 2)  # Connors short-term RSI

    adx_s, plus_di, minus_di = adx(high, low, close, 14)
    out["adx_14"] = adx_s
    out["plus_di_14"] = plus_di
    out["minus_di_14"] = minus_di

    k, d = stochastic(high, low, close, 14, 3)
    out["stoch_k_14"] = k
    out["stoch_d_14"] = d
    out["williams_r_14"] = williams_r(high, low, close, 14)
    out["cci_20"] = cci(high, low, close, 20)
    out["mfi_14"] = mfi(high, low, close, volume, 14)

    obv_s = obv(close, volume)
    out["obv"] = obv_s
    out["obv_ema_20"] = _ema(obv_s, 20)

    rolling_pv = (close * volume).rolling(20, min_periods=20).sum()
    rolling_vol = volume.rolling(20, min_periods=20).sum()
    out["vwap_20"] = np.where(rolling_vol > 0, rolling_pv / (rolling_vol + EPS), out["sma_20"])

    du, dl, dm = donchian(high, low, 20)
    out["donchian_upper_20"] = du
    out["donchian_lower_20"] = dl
    out["donchian_mid_20"] = dm
    # Prior-bar channel bounds (for "close breaks above the previous 20-bar
    # high" rules without the current bar's own high entering the threshold).
    out["donchian_upper_20_prev"] = du.shift(1)
    out["donchian_lower_20_prev"] = dl.shift(1)

    ku, km, kl = keltner(close, high, low, 20, 10, 2.0)
    out["keltner_upper_20"] = ku
    out["keltner_mid_20"] = km
    out["keltner_lower_20"] = kl

    st_line, st_dir = supertrend(high, low, close, 10, 3.0)
    out["supertrend"] = st_line
    out["supertrend_dir"] = st_dir

    tenkan_s, kijun_s, span_a, span_b = ichimoku(high, low, 9, 26, 52)
    out["ichi_tenkan_9"] = tenkan_s
    out["ichi_kijun_26"] = kijun_s
    out["ichi_span_a"] = span_a
    out["ichi_span_b"] = span_b

    vol_sma20 = volume.rolling(20, min_periods=20).mean()
    out["volume_sma_20"] = vol_sma20
    out["volume_ratio_20"] = volume / (vol_sma20 + EPS)

    return out


def latest_features(df: pd.DataFrame) -> Optional[dict]:
    """Feature snapshot for the most recent (complete) bar."""
    feats = compute_features(df)
    if feats.empty:
        return None
    row = feats.iloc[-1]
    return {k: (None if pd.isna(v) else float(v)) for k, v in row.items()}
