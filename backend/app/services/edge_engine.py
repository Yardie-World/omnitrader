"""High-conviction signal filter with honest historical hit-rate evidence.

The chart's 22-indicator technical rating is a lagging snapshot.  This module
builds a stricter, multi-timeframe confluence signal on top of the existing
ensemble ``SignalEngine`` and *measures* how that exact rule performed on the
same series (no look-ahead) instead of promising a made-up accuracy number.

Confluence checks (all must pass for a "high-conviction" signal):

* directional ensemble signal (trend / momentum / mean-reversion / volume),
* minimum ensemble confidence,
* higher-timeframe trend alignment (e.g. 4H + 1D for a 1H chart) using only
  completed higher-timeframe bars,
* RSI in a continuation zone (not chasing an exhausted move),
* ADX trend strength above a floor (avoid chop).

The historical hit rate is reported per confidence bucket with sample sizes.
It is historical frequency, not a guarantee; no method can honestly promise
80% or 98% accuracy on short-term market direction.
"""
from __future__ import annotations

import asyncio
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.services import features as feature_lib
from app.services.signal_engine import SignalEngine

# 5-bar directional horizon by default; UI/API can request 1..30 bars.
DEFAULT_HORIZON = 5
MIN_BARS = 80
MIN_CONFIDENCE = 0.35
MIN_ADX = 20.0
RSI_BUY_MIN, RSI_BUY_MAX = 45.0, 70.0
RSI_SELL_MIN, RSI_SELL_MAX = 30.0, 55.0
BUCKET_THRESHOLDS: Tuple[float, ...] = (0.25, 0.35, 0.45, 0.55)
MIN_BUCKET_SAMPLE = 10
MAX_ANALYSIS_BARS = 2000

_INTERVAL_SECONDS: Dict[str, int] = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800, "45m": 2700, "1h": 3600,
    "4h": 14400, "1d": 86400, "1w": 604800, "1M": 2592000,
}
_HTF_MAP: Dict[str, Tuple[str, ...]] = {
    "1m": ("5m", "15m"),
    "5m": ("15m", "1h"),
    "15m": ("1h", "4h"),
    "30m": ("1h", "4h"),
    "45m": ("1h", "4h"),
    "1h": ("4h", "1d"),
    "4h": ("1d", "1w"),
    "1d": ("1w", "1M"),
    "1w": ("1M",),
    "1M": (),
}

_engine = SignalEngine()


def _num(value: Any) -> Optional[float]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _round(value: Any, digits: int = 4) -> Optional[float]:
    num = _num(value)
    return round(num, digits) if num is not None else None


def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ADX (trend strength, 0..100) — causal, no look-ahead."""
    high, low, close = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = pd.concat(
        [(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1
    ).max(axis=1)
    alpha = 1.0 / period
    atr = tr.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    plus_di = 100.0 * plus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / (atr + 1e-9)
    minus_di = 100.0 * minus_dm.ewm(alpha=alpha, adjust=False, min_periods=period).mean() / (atr + 1e-9)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9)
    return dx.ewm(alpha=alpha, adjust=False, min_periods=period).mean()


def _bucket_keys(index: pd.DatetimeIndex, interval: str) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(index)
    naive = idx.tz_convert("UTC").tz_localize(None) if idx.tz is not None else idx
    if interval == "1M":
        keys = naive.to_period("M").to_timestamp()
    elif interval == "1w":
        keys = (naive - pd.to_timedelta(naive.weekday, unit="D")).normalize()
    elif interval == "1d":
        keys = naive.normalize()
    else:
        secs = int(_INTERVAL_SECONDS.get(interval, 3600))
        keys = naive.floor(f"{secs}s")
    return pd.DatetimeIndex(keys).tz_localize("UTC")


def _resample_ohlcv(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    keys = _bucket_keys(df.index, interval)
    grouped = df.groupby(keys).agg({
        "open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
    })
    return grouped.dropna()


def _htf_trend(
    base_df: pd.DataFrame, htf_interval: str
) -> Tuple[pd.Series, float, Optional[float]]:
    """Direction of the last *completed* higher-timeframe bar, mapped to base bars.

    ``raw_dir`` is computed per higher-timeframe bucket and shifted by one
    bucket before being forward-filled onto the base index, so a base bar never
    sees an unfinished higher-timeframe candle (no look-ahead).
    """
    htf = _resample_ohlcv(base_df, htf_interval)
    if len(htf) < 3:
        return pd.Series(0.0, index=base_df.index), 0.0, None
    close = htf["close"].astype(float)
    fast = close.ewm(span=20, adjust=False, min_periods=min(10, len(close))).mean()
    slow = close.ewm(span=50, adjust=False, min_periods=min(20, len(close))).mean()
    atr_h = feature_lib.atr(htf["high"], htf["low"], close, 14).bfill().fillna(close * 0.001)
    spread = (fast - slow) / (atr_h + 1e-9)
    raw_dir = pd.Series(0.0, index=htf.index)
    raw_dir[spread > 0.15] = 1.0
    raw_dir[spread < -0.15] = -1.0
    completed = raw_dir.shift(1).ffill().fillna(0.0)
    aligned = completed.reindex(base_df.index, method="ffill").fillna(0.0)
    last_dir = float(aligned.iloc[-1]) if len(aligned) else 0.0
    completed_spread = spread.shift(1).ffill()
    last_spread = _num(completed_spread.iloc[-1]) if len(completed_spread) else None
    return aligned.astype(float), last_dir, last_spread


def _frame_from_bars(bars: Any) -> pd.DataFrame:
    rows: List[Tuple[pd.Timestamp, float, float, float, float, float]] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        t = b.get("time")
        try:
            if isinstance(t, (int, float)) and not isinstance(t, bool):
                ts = pd.Timestamp(int(t), unit="s", tz="UTC")
            else:
                ts = pd.Timestamp(str(t)[:10], tz="UTC")
            o, h, l, c = (float(b[k]) for k in ("open", "high", "low", "close"))
            v = float(b.get("volume") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (o, h, l, c, v)):
            continue
        if min(o, h, l, c) <= 0 or v < 0:
            continue
        rows.append((ts, o, h, l, c, v))
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).set_index("ts")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def _stats(mask: pd.Series, has_fwd: pd.Series, hit: pd.Series) -> Dict[str, Any]:
    m = (mask & has_fwd).fillna(False)
    n = int(m.sum())
    if n <= 0:
        return {"signals": 0, "hits": 0, "hit_rate": None, "low_sample": True}
    hits = int((m & hit.fillna(False)).sum())
    return {
        "signals": n,
        "hits": hits,
        "hit_rate": round(hits / n, 4),
        "low_sample": n < MIN_BUCKET_SAMPLE,
    }


def _base_response(symbol: str, interval: str, horizon: int, meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    meta = meta or {}
    return {
        "symbol": str(symbol or "").upper(),
        "interval": interval,
        "horizon_bars": int(horizon),
        "asset_class": meta.get("asset_class"),
        "source": meta.get("source"),
        "live": bool(meta.get("live")),
        "delayed": bool(meta.get("delayed")),
        "insufficient_history": False,
    }


def analyze_bars(
    symbol: str,
    interval: str,
    bars: Any,
    *,
    horizon: int = DEFAULT_HORIZON,
    meta: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate the high-conviction filter and its historical hit rate on ``bars``."""
    horizon = max(1, int(horizon))
    out = _base_response(symbol, interval, horizon, meta)
    if interval not in _INTERVAL_SECONDS:
        raise ValueError("Unsupported interval")
    df = _frame_from_bars(bars)
    if len(df) > MAX_ANALYSIS_BARS:
        df = df.iloc[-MAX_ANALYSIS_BARS:]

    if len(df) < MIN_BARS:
        out.update({
            "insufficient_history": True,
            "raw": {"action": "HOLD", "score": 0.0, "confidence": 0.0},
            "high_conviction": {
                "action": "HOLD", "passed": False, "checks": [],
                "checks_passed": 0, "checks_total": 0,
            },
            "indicators": {},
            "historical": {},
            "context": context or {},
            "notes": [f"Need at least {MIN_BARS} bars for a reliable evaluation (have {len(df)})."],
            "disclaimer": "Historical frequency is not a guarantee of future results.",
        })
        return out

    # ---- Base ensemble series (vectorised, causal) ------------------------
    series = _engine.series(df)
    feats = feature_lib.compute_features(df)
    rsi_series = feats["rsi_14"]
    atr_series = feats["atr_14"]
    atr_pct_series = feats["atr_pct"]
    adx_series = _adx(df)

    dirs = pd.Series(0.0, index=df.index)
    dirs[series["action"] == "BUY"] = 1.0
    dirs[series["action"] == "SELL"] = -1.0

    # ---- Higher-timeframe trend alignment (completed HTF bars only) -------
    htf_list: List[Dict[str, Any]] = []
    for htf_iv in _HTF_MAP.get(interval, ()):
        aligned, last_dir, last_spread = _htf_trend(df, htf_iv)
        htf_list.append({
            "interval": htf_iv,
            "series": aligned,
            "direction": last_dir,
            "spread_atr": last_spread,
        })

    # ---- Strict high-conviction mask (vectorised, no look-ahead) ----------
    rsi_ok = (
        ((dirs > 0) & (rsi_series >= RSI_BUY_MIN) & (rsi_series <= RSI_BUY_MAX))
        | ((dirs < 0) & (rsi_series >= RSI_SELL_MIN) & (rsi_series <= RSI_SELL_MAX))
    ).fillna(False)
    strict = (
        (dirs != 0)
        & (series["confidence"] >= MIN_CONFIDENCE)
        & (adx_series >= MIN_ADX)
        & rsi_ok
    ).fillna(False)
    if htf_list:
        strict &= (htf_list[0]["series"] == dirs)
        for h in htf_list[1:]:
            hd = h["series"]
            strict &= (hd == dirs) | (hd == 0)
    strict = strict.fillna(False)

    # ---- Historical hit-rate evaluation ------------------------------------
    fwd = df["close"].shift(-horizon) / df["close"] - 1.0
    has_fwd = fwd.notna()
    hit = ((dirs > 0) & (fwd > 0)) | ((dirs < 0) & (fwd < 0))

    eval_mask = (series["score"].notna() & has_fwd).fillna(False)
    n_eval = int(eval_mask.sum())
    baseline_up = (
        round(float((eval_mask & (fwd > 0)).sum()) / n_eval, 4) if n_eval > 0 else None
    )
    raw_stats = _stats(dirs != 0, has_fwd, hit)
    strict_stats = _stats(strict, has_fwd, hit)
    buckets: List[Dict[str, Any]] = []
    for threshold in BUCKET_THRESHOLDS:
        bucket = _stats(strict & (series["confidence"] >= threshold), has_fwd, hit)
        bucket["min_confidence"] = threshold
        buckets.append(bucket)

    # ---- Current bar snapshot ----------------------------------------------
    last_idx = df.index[-1]
    last_close = float(df["close"].iloc[-1])
    last_action = str(series["action"].iloc[-1])
    last_score = _round(series["score"].iloc[-1]) or 0.0
    last_conf = _round(series["confidence"].iloc[-1]) or 0.0
    last_rsi = _num(rsi_series.iloc[-1])
    last_adx = _num(adx_series.iloc[-1])
    last_atr = _num(atr_series.iloc[-1])
    last_atr_pct = _num(atr_pct_series.iloc[-1])
    bias_dir = 1 if last_action == "BUY" else -1 if last_action == "SELL" else 0

    checks: List[Dict[str, Any]] = []

    def _add_check(key: str, label: str, passed: bool, detail: str) -> None:
        checks.append({"key": key, "label": label, "passed": bool(passed), "detail": detail})

    _add_check("ensemble", "Directional ensemble signal", bias_dir != 0, last_action)
    _add_check(
        "confidence",
        f"Confidence ≥ {MIN_CONFIDENCE:.0%}",
        bias_dir != 0 and last_conf >= MIN_CONFIDENCE,
        f"{last_conf:.0%}",
    )
    for i, h in enumerate(htf_list):
        hd = h["direction"]
        if i == 0:
            passed = bias_dir != 0 and hd == bias_dir
            label = f"{h['interval']} trend aligned"
        else:
            passed = bias_dir != 0 and (hd == bias_dir or hd == 0)
            label = f"{h['interval']} not opposing"
        direction_txt = "UP" if hd > 0 else "DOWN" if hd < 0 else "NEUTRAL"
        spread_txt = (
            f" (spread {h['spread_atr']:+.2f} ATR)" if h["spread_atr"] is not None else ""
        )
        _add_check(f"htf_{h['interval']}", label, passed, f"{direction_txt}{spread_txt}")

    rsi_pass = False
    if bias_dir != 0 and last_rsi is not None:
        if bias_dir > 0:
            rsi_pass = RSI_BUY_MIN <= last_rsi <= RSI_BUY_MAX
        else:
            rsi_pass = RSI_SELL_MIN <= last_rsi <= RSI_SELL_MAX
    _add_check(
        "rsi",
        "RSI in continuation zone (not exhausted)",
        rsi_pass,
        f"RSI {last_rsi:.1f}" if last_rsi is not None else "—",
    )
    _add_check(
        "adx",
        f"Trend strength ADX ≥ {MIN_ADX:.0f}",
        bias_dir != 0 and last_adx is not None and last_adx >= MIN_ADX,
        f"ADX {last_adx:.1f}" if last_adx is not None else "—",
    )

    checks_passed = sum(1 for c in checks if c["passed"])
    passed_all = bool(checks) and checks_passed == len(checks)
    hc_action = last_action if passed_all else "HOLD"

    # Historical evidence for the current confidence bucket (if enough samples).
    evidence_bucket: Optional[Dict[str, Any]] = None
    if bias_dir != 0:
        for bucket in buckets:
            if last_conf >= float(bucket["min_confidence"]):
                evidence_bucket = bucket
        if evidence_bucket is None or evidence_bucket["signals"] == 0:
            evidence_bucket = strict_stats

    notes: List[str] = []
    if strict_stats["signals"] < MIN_BUCKET_SAMPLE:
        notes.append(
            f"Only {strict_stats['signals']} high-conviction setups in this window — "
            "the historical hit rate is low-confidence evidence."
        )
    if passed_all:
        rate_txt = (
            f"{evidence_bucket['hit_rate'] * 100:.0f}% ({evidence_bucket['hits']}/"
            f"{evidence_bucket['signals']})"
            if evidence_bucket and evidence_bucket.get("hit_rate") is not None
            else "not enough history"
        )
        notes.append(
            f"All {len(checks)} checks aligned. Historical hit rate for this setup on "
            f"this {interval} window (next {horizon} bars): {rate_txt}. Not a guarantee."
        )
    else:
        failed = [c["label"] for c in checks if not c["passed"]]
        notes.append(
            "No high-conviction setup right now — HOLD. "
            + ("Not met: " + "; ".join(failed) if failed else "Waiting for a directional signal.")
        )
    notes.append(
        "The filter deliberately trades less often to avoid late/exhausted entries. "
        "Historical frequency is not a promise; no method guarantees 80% or 98% accuracy."
    )

    # Context overlays (news / macro tape / Forex Factory calendar) are shown
    # for judgement only — they are not in the historical hit-rate calculation.
    ctx = context or {}
    news = ctx.get("news") if isinstance(ctx.get("news"), dict) else {}
    macro = ctx.get("macro") if isinstance(ctx.get("macro"), dict) else {}
    ff = ctx.get("forex_factory") if isinstance(ctx.get("forex_factory"), dict) else {}
    direction = hc_action if hc_action in ("BUY", "SELL") else last_action
    if direction in ("BUY", "SELL"):
        n_score = _num(news.get("score")) or 0.0
        if news.get("available") and abs(n_score) >= 0.15:
            if (direction == "BUY" and n_score < 0) or (direction == "SELL" and n_score > 0):
                notes.append(
                    f"News sentiment is {news.get('sentiment', 'against')} ({n_score:+.2f}) "
                    f"against the {direction} bias — headline risk (context only)."
                )
            else:
                notes.append(
                    f"News sentiment ({news.get('sentiment', 'neutral')}, {n_score:+.2f}) "
                    f"leans with the {direction} bias (context only)."
                )
        m_score = _num(macro.get("score")) or 0.0
        if macro.get("available") and abs(m_score) >= 0.15:
            if (direction == "BUY" and m_score < 0) or (direction == "SELL" and m_score > 0):
                notes.append(
                    f"Macro tape is a headwind ({macro.get('stance', 'bearish')} {m_score:+.2f}) "
                    f"for the {direction} bias — context only."
                )
            else:
                notes.append(
                    f"Macro tape is a tailwind ({macro.get('stance', 'bullish')} {m_score:+.2f}) "
                    f"for the {direction} bias — context only."
                )
    if ff.get("available") and ff.get("risk_note"):
        notes.append(str(ff["risk_note"]))

    out.update({
        "context": ctx,
        "as_of": last_idx.isoformat(),
        "price": last_close,
        "raw": {
            "action": last_action,
            "score": last_score,
            "confidence": last_conf,
        },
        "high_conviction": {
            "action": hc_action,
            "passed": passed_all,
            "checks": checks,
            "checks_passed": checks_passed,
            "checks_total": len(checks),
            "historical_evidence": evidence_bucket,
        },
        "indicators": {
            "rsi": _round(last_rsi, 2),
            "adx": _round(last_adx, 2),
            "atr": _round(last_atr, 6),
            "atr_pct": _round(last_atr_pct * 100.0, 3) if last_atr_pct is not None else None,
            "higher_timeframes": [
                {
                    "interval": h["interval"],
                    "direction": "UP" if h["direction"] > 0 else "DOWN" if h["direction"] < 0 else "NEUTRAL",
                    "spread_atr": _round(h["spread_atr"], 3),
                }
                for h in htf_list
            ],
        },
        "historical": {
            "bars_tested": int(len(df)),
            "evaluated_bars": n_eval,
            "horizon_bars": horizon,
            "baseline_up_rate": baseline_up,
            "raw": raw_stats,
            "high_conviction": strict_stats,
            "buckets": buckets,
        },
        "notes": notes,
        "disclaimer": (
            "Historical frequency on the loaded series only. Markets are probabilistic; "
            "this is not financial advice and no accuracy level (including 80% or 98%) is guaranteed."
        ),
    })
    return out


async def analyze(
    symbol: str, interval: str = "1h", *, horizon: int = DEFAULT_HORIZON
) -> Dict[str, Any]:
    """Chart-workspace helper: load the series (cached), context and run the filter."""
    from app.services import chart_data, news_context

    payload = await chart_data.get_chart_ohlcv(symbol, interval, MAX_ANALYSIS_BARS)
    asset_class = str(payload.get("asset_class") or "")
    news, macro, ff = await asyncio.gather(
        news_context.get_news_brief(symbol, asset_class),
        news_context.get_macro_tape(symbol, asset_class),
        news_context.get_forex_factory_calendar(symbol, asset_class),
        return_exceptions=True,
    )
    context = {
        "news": news if isinstance(news, dict) else {"available": False, "status": "error"},
        "macro": macro if isinstance(macro, dict) else {"available": False, "status": "error"},
        "forex_factory": ff if isinstance(ff, dict) else {"available": False, "status": "error"},
    }
    return analyze_bars(
        symbol,
        interval,
        payload.get("bars") or [],
        horizon=horizon,
        meta=payload,
        context=context,
    )
