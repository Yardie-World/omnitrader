"""Ensemble signal engine.

Blends four orthogonal, interpretable alpha components — trend, momentum,
mean-reversion and volume confirmation — into a single directional score and a
calibrated confidence.  The engine is deterministic, vectorized and free of
look-ahead, which makes it directly usable both for live signals and for
walk-forward backtesting.

It is deliberately *honest*: it produces a modest, risk-controlled edge rather
than promising implausible accuracy.  The value is in precision, risk filtering
and position sizing, not in a magic accuracy number.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from app.services.features import compute_features

DEFAULT_WEIGHTS: Dict[str, float] = {
    "trend": 0.40,
    "momentum": 0.40,
    "mean_reversion": 0.10,
    "volume": 0.10,
}

# |score| below this is treated as no-edge (HOLD).
DEFAULT_THRESHOLD = 0.12
# Annualised volatility target used to scale position size (risk control).
DEFAULT_VOL_TARGET = 0.15
MIN_VOL_SCALE = 0.25


def _tanh(x: pd.Series, scale: float) -> pd.Series:
    return np.tanh(x / scale)


def _component_frame(f: pd.DataFrame) -> pd.DataFrame:
    """Compute each component in [-1, 1]."""
    close = f["close"]

    # --- Trend ---------------------------------------------------------
    dist50 = f.get("dist_sma50")
    slope20 = f.get("trend_slope_20")
    sma200 = f.get("sma_200")
    t1 = _tanh(dist50 * 15, 1.0) if dist50 is not None else 0.0
    t2 = _tanh(slope20 * 400, 1.0) if slope20 is not None else 0.0
    t3 = _tanh(((close - sma200) / (sma200 + 1e-9)) * 15, 1.0) if sma200 is not None else 0.0
    trend = (t1 + t2 + t3) / 3.0

    # --- Momentum ------------------------------------------------------
    atr = f.get("atr_14", close * 0.02)
    m1 = _tanh(f["mom_20"] * 10, 1.0)
    m2 = _tanh(f["mom_60"] * 6, 1.0)
    m3 = _tanh(f["macd_hist"] / (atr + 1e-9), 1.0)
    momentum = (m1 + m2 + m3) / 3.0

    # --- Mean reversion (counter-trend) --------------------------------
    z = f.get("zscore_20")
    mr1 = _tanh(-z / 2.0, 1.0) if z is not None else 0.0
    rsi = f.get("rsi_14")
    if rsi is not None:
        mr2 = np.where(rsi > 70, -(rsi - 70) / 30.0, np.where(rsi < 30, (30 - rsi) / 30.0, 0.0))
        mr2 = pd.Series(mr2, index=f.index)
    else:
        mr2 = 0.0
    mean_reversion = (mr1 + mr2) / 2.0

    # --- Volume confirmation ------------------------------------------
    vz = f.get("volume_z")
    if vz is not None:
        direction = np.sign(f["roc_5"].fillna(0.0))
        volume = _tanh(vz / 2.0, 1.0) * direction
    else:
        volume = 0.0

    # --- Volatility / risk regime (0.3 .. 2.0 multiplier) --------------
    vol20 = f.get("vol_20")
    if vol20 is not None:
        risk = (vol20 / 0.30).clip(lower=0.3, upper=2.0).fillna(1.0)
    else:
        risk = pd.Series(1.0, index=f.index)

    return pd.DataFrame(
        {
            "trend": trend,
            "momentum": momentum,
            "mean_reversion": mean_reversion,
            "volume": volume,
            "risk": risk,
        },
        index=f.index,
    )


def generate_series(
    df: pd.DataFrame,
    weights: Optional[Dict[str, float]] = None,
    threshold: float = DEFAULT_THRESHOLD,
    long_only: bool = False,
    sentiment: Optional[pd.Series] = None,
    vol_target: float = DEFAULT_VOL_TARGET,
    smooth: int = 3,
) -> pd.DataFrame:
    """Return *df* plus component scores, composite score, confidence and action."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    feats = compute_features(df)
    comp = _component_frame(feats)

    if sentiment is not None:
        # Sentiment is an optional fifth sleeve (weight folded in via renormalise).
        # A scalar is the *current* sentiment and is applied to the latest bar
        # only, so historical bars are never given future information (no
        # look-ahead); pass a per-bar Series for a real history.
        if isinstance(sentiment, pd.Series):
            sent_series = sentiment
        else:
            sent_series = pd.Series(0.0, index=feats.index)
            sent_series.iloc[-1] = float(sentiment)
        comp["sentiment"] = sent_series.reindex(feats.index).fillna(0.0).clip(-1, 1)
        weights = {**weights, "sentiment": 0.15}

    wsum = sum(weights.values())
    score = sum(comp[k].fillna(0.0) * w for k, w in weights.items() if k in comp) / (wsum + 1e-9)
    if smooth and smooth > 1:
        score = score.ewm(span=int(smooth), adjust=False).mean()

    comp_cols = [c for c in comp.columns if c != "risk"]
    dispersion = comp[comp_cols].std(axis=1)
    agreement = (1.0 - dispersion / 1.0).clip(lower=0.0, upper=1.0).fillna(0.0)
    confidence = (np.sqrt(score.abs()) * (0.55 + 0.45 * agreement)).clip(lower=0.0, upper=0.99).fillna(0.0)

    action = pd.Series("HOLD", index=feats.index)
    action[score > threshold] = "BUY"
    action[score < -threshold] = "SELL"
    if long_only:
        action[action == "SELL"] = "HOLD"

    direction = action.map({"BUY": 1.0, "SELL": -1.0, "HOLD": 0.0}).fillna(0.0)

    # Volatility-targeted sizing: riskier assets / regimes get smaller exposure.
    realized = feats.get("vol_20")
    if realized is not None and vol_target:
        vol_scale = (vol_target / realized.clip(lower=0.05)).clip(lower=MIN_VOL_SCALE, upper=1.0).fillna(MIN_VOL_SCALE)
    else:
        vol_scale = pd.Series(1.0, index=feats.index)
    position = (direction * vol_scale).fillna(0.0)

    out = df.copy()
    for c in comp_cols:
        out[f"sig_{c}"] = comp[c]
    out["sig_risk"] = comp["risk"]
    out["score"] = score
    out["confidence"] = confidence
    out["action"] = action
    out["position"] = position
    return out


def _round(x: Any, n: int = 4) -> Optional[float]:
    try:
        v = float(x)
        if np.isnan(v):
            return None
        return round(v, n)
    except (TypeError, ValueError):
        return None


def signal_from_df(
    df: pd.DataFrame,
    weights: Optional[Dict[str, float]] = None,
    threshold: float = DEFAULT_THRESHOLD,
    long_only: bool = False,
    sentiment: Optional[float] = None,
) -> Dict[str, Any]:
    """Latest-bar signal as a JSON-serialisable dict."""
    if df is None or len(df) < 60:
        return {
            "action": "HOLD",
            "confidence": 0.0,
            "score": 0.0,
            "price": _round(df["close"].iloc[-1]) if df is not None and len(df) else None,
            "reason": "insufficient history (need >= 60 bars)",
            "components": {},
            "as_of": None,
        }

    series = generate_series(df, weights=weights, threshold=threshold, long_only=long_only, sentiment=sentiment)
    row = series.iloc[-1]
    components = {
        "trend": _round(row.get("sig_trend")),
        "momentum": _round(row.get("sig_momentum")),
        "mean_reversion": _round(row.get("sig_mean_reversion")),
        "volume": _round(row.get("sig_volume")),
        "risk_regime": _round(row.get("sig_risk")),
    }
    if "sig_sentiment" in row:
        components["sentiment"] = _round(row.get("sig_sentiment"))

    return {
        "action": str(row["action"]),
        "confidence": _round(row["confidence"]),
        "score": _round(row["score"]),
        "price": _round(row["close"]),
        "components": components,
        "threshold": threshold,
        "as_of": str(series.index[-1]),
        "reason": _reason(row),
    }


def _reason(row: pd.Series) -> str:
    parts = []
    for name in ("trend", "momentum", "mean_reversion", "volume"):
        v = row.get(f"sig_{name}")
        if v is None:
            continue
        parts.append(f"{name}={float(v):+.2f}")
    return ", ".join(parts)


class SignalEngine:
    """Thin object wrapper so services can share one configured instance."""

    def __init__(self, weights: Optional[Dict[str, float]] = None, threshold: float = DEFAULT_THRESHOLD):
        self.weights = weights or dict(DEFAULT_WEIGHTS)
        self.threshold = threshold

    def signal(self, df: pd.DataFrame, long_only: bool = False, sentiment: Optional[float] = None) -> Dict[str, Any]:
        return signal_from_df(df, self.weights, self.threshold, long_only, sentiment)

    def series(self, df: pd.DataFrame, long_only: bool = False) -> pd.DataFrame:
        return generate_series(df, self.weights, self.threshold, long_only)
