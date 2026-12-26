"""Local, self-contained analysis engine.

Combines the technical ensemble with a machine-learning meta-model into a
**hybrid** signal, and returns the full multi-sleeve breakdown (fundamental /
technical / sentiment / momentum / risk) plus the ML probability — so the
platform works with no API keys, no network and no GPU.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import numpy as np

from app.services import macro_research
from app.services.features import compute_features
from app.services.macro_research import DEFAULT_MACRO_WEIGHT, MAX_MACRO_WEIGHT
from app.services.market_data import MarketDataService
from app.services.signal_engine import SignalEngine, DEFAULT_THRESHOLD

_engine = SignalEngine()
_market = MarketDataService()

DEFAULT_ML_WEIGHT = 0.5


def _macro_unavailable(reason: str = "macro_data_unavailable") -> Dict[str, Any]:
    return {
        "available": False,
        "status": "macro_data_unavailable",
        "as_of": None,
        "regime": "unknown",
        "regime_score": 0.0,
        "regime_confidence": 0.0,
        "bias": 0.0,
        "bias_score": 0.0,
        "bias_confidence": 0.0,
        "bias_profile": "unknown",
        "components": [],
        "drivers": [],
        "groups": {},
        "signals": {},
        "coverage": {},
        "provenance": {},
        "notes": ["Cross-market macro research was unavailable for this analysis."],
        "insufficient_reason": reason,
        "matched_instrument": None,
    }


async def _macro_context(symbol: str) -> Dict[str, Any]:
    """Load the cross-market research snapshot; never let it break analysis."""
    try:
        macro = await macro_research.get_macro_bias(symbol)
    except Exception:
        return _macro_unavailable("macro_research_failed")
    if not isinstance(macro, dict):
        return _macro_unavailable("macro_research_invalid")
    return macro


def _window_dates(config: Dict[str, Any]) -> tuple[str, str]:
    lookback_days = int(config.get("lookback_days", 730))
    end = datetime.utcnow().strftime("%Y-%m-%d")
    start = (datetime.utcnow() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    return start, end


def _sentiment_from_headlines(headlines, config) -> Optional[float]:
    if not headlines:
        return None
    try:
        from app.services.finbert_pipeline import FinBERTPipeline

        res = FinBERTPipeline().analyze_batch(list(headlines)[:20])
        return float(res.get("average_compound", 0.0))
    except Exception:
        return None


async def analyze_symbol(symbol: str, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Full multi-sleeve hybrid analysis for *symbol*."""
    config = config or {}
    symbol = symbol.upper()
    start, end = _window_dates(config)
    df = await _market.get_history_df(symbol, start, end, config.get("interval", "1d"))
    asset_class = MarketDataService.classify(symbol)
    macro = await _macro_context(symbol)

    if df is None or len(df) < 80:
        return {
            "symbol": symbol,
            "asset_class": asset_class,
            "action": "HOLD",
            "confidence": 0.0,
            "score": 0.0,
            "reason": "insufficient history",
            "source": "hybrid_engine",
            "macro_research": macro,
            "macro_score": 0.0,
            "macro_delta": 0.0,
            "macro_applied": False,
            "macro_weight": 0.0,
        }

    feats = compute_features(df)
    last = feats.iloc[-1]
    price = float(last["close"])

    sentiment = _sentiment_from_headlines(config.get("headlines"), config)
    base = _engine.signal(df, long_only=bool(config.get("long_only", False)), sentiment=sentiment)
    tech_score = float(base.get("score") or 0.0)

    # --- ML meta-model sleeve (fit on all history, predict latest bar) -----
    ml_available = False
    ml_prob = 0.5
    try:
        from app.services.ml_model import predict_latest

        ml = predict_latest(df, horizon=int(config.get("ml_horizon", 5)))
        ml_available = bool(ml.get("available"))
        ml_prob = float(ml.get("probability", 0.5))
    except Exception:
        pass
    ml_score = (ml_prob * 2.0 - 1.0) if ml_available else 0.0

    ml_weight = float(config.get("ml_weight", DEFAULT_ML_WEIGHT))
    hybrid_score = float((1.0 - ml_weight) * tech_score + ml_weight * ml_score)

    # --- Cross-market macro overlay (bounded, only with genuine data) ------
    try:
        macro_weight = float(config.get("macro_weight", DEFAULT_MACRO_WEIGHT))
    except (TypeError, ValueError):
        macro_weight = DEFAULT_MACRO_WEIGHT
    if not np.isfinite(macro_weight):
        macro_weight = DEFAULT_MACRO_WEIGHT
    macro_weight = float(np.clip(macro_weight, 0.0, MAX_MACRO_WEIGHT))
    macro_available = bool(macro.get("available"))
    try:
        macro_bias = float(macro.get("bias") or 0.0)
        macro_bias_conf = float(macro.get("bias_confidence") or 0.0)
    except (TypeError, ValueError):
        macro_bias, macro_bias_conf = 0.0, 0.0
    if not np.isfinite(macro_bias):
        macro_bias = 0.0
    if not np.isfinite(macro_bias_conf):
        macro_bias_conf = 0.0
    macro_bias = float(np.clip(macro_bias, -1.0, 1.0))
    macro_bias_conf = float(np.clip(macro_bias_conf, 0.0, 1.0))
    macro_delta = (
        float(np.clip(macro_weight * macro_bias * macro_bias_conf, -1.0, 1.0))
        if macro_available
        else 0.0
    )
    final_score = float(np.clip(hybrid_score + macro_delta, -1.0, 1.0))

    threshold = float(config.get("threshold", DEFAULT_THRESHOLD))
    if final_score > threshold:
        action = "BUY"
    elif final_score < -threshold:
        action = "SELL"
    else:
        action = "HOLD"

    comp_values = [
        v for k, v in (base.get("components") or {}).items()
        if k != "risk_regime" and isinstance(v, (int, float))
    ]
    agreement = float(np.clip(1.0 - np.std(comp_values), 0.0, 1.0)) if comp_values else 0.5
    confidence = float(np.clip(np.sqrt(abs(final_score)) * (0.55 + 0.45 * agreement), 0.0, 0.99))

    # --- Risk sleeve --------------------------------------------------------
    vol20 = float(last.get("vol_20") or 0.2)
    atr_pct = float(last.get("atr_pct") or 0.0)
    risk_score = float(np.clip(1.0 - vol20 / 0.6, 0.0, 1.0))

    # --- Fundamental sleeve (robust proxy) ----------------------------------
    sma200 = float(last.get("sma_200") or price)
    dist200 = (price - sma200) / (sma200 + 1e-9)
    stability = float(np.clip(1.0 - vol20, 0.0, 1.0))
    fundamental_score = float(np.clip(0.5 + dist200 * 2.0 * stability, 0.0, 1.0))

    components = dict(base.get("components") or {})
    components["ml"] = round(ml_score, 4)
    components["macro"] = round(macro_bias if macro_available else 0.0, 4)

    sub_agents = {
        "technical": {"signal": base.get("action", "HOLD"), "score": round(tech_score, 4), "detail": base.get("components", {})},
        "ml_model": {"probability": round(ml_prob, 4), "score": round(ml_score, 4), "available": ml_available},
        "macro": {
            "available": macro_available,
            "regime": macro.get("regime", "unknown"),
            "status": macro.get("status", "unknown"),
            "bias": round(macro_bias if macro_available else 0.0, 4),
            "bias_confidence": round(macro_bias_conf if macro_available else 0.0, 4),
            "bias_profile": macro.get("bias_profile", "unknown"),
            "score": round(macro_delta, 4),
        },
        "momentum": {"score": base.get("components", {}).get("momentum", 0.0)},
        "mean_reversion": {"score": base.get("components", {}).get("mean_reversion", 0.0)},
        "sentiment": {"score": sentiment if sentiment is not None else 0.0, "available": sentiment is not None},
        "fundamental": {"score": round(fundamental_score, 4)},
        "risk": {
            "score": round(risk_score, 4),
            "volatility_annual_pct": round(vol20 * 100, 2),
            "atr_pct": round(atr_pct * 100, 3),
            "risk_level": "low" if vol20 < 0.25 else "medium" if vol20 < 0.45 else "high",
        },
    }

    macro_note = (
        f" macro={macro_bias:+.3f}x{macro_bias_conf:.2f} delta={macro_delta:+.3f}"
        if macro_available
        else " macro=unavailable(0)"
    )
    reasoning = (
        f"{action} @ {price:.4f} | hybrid={hybrid_score:+.3f} (tech={tech_score:+.3f} ml={ml_score:+.3f})"
        f"{macro_note} score={final_score:+.3f} "
        f"conf={confidence:.0%} | vol={vol20:.1%} risk={sub_agents['risk']['risk_level']}"
    )

    return {
        "symbol": symbol,
        "asset_class": asset_class,
        "action": action,
        "confidence": round(confidence, 4),
        "score": round(final_score, 4),
        "pre_macro_score": round(hybrid_score, 4),
        "price": round(price, 6),
        "components": components,
        "ml_probability": round(ml_prob, 4),
        "ml_available": ml_available,
        "macro_research": macro,
        "macro_score": round(macro_bias if macro_available else 0.0, 4),
        "macro_delta": round(macro_delta, 4),
        "macro_applied": bool(macro_available),
        "macro_weight": round(macro_weight, 4),
        "sub_agents": sub_agents,
        "reasoning": reasoning,
        "as_of": base.get("as_of"),
        "source": "hybrid_engine",
        "generated_at": datetime.utcnow().isoformat(),
    }


async def scan_universe(symbols, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    # Bounded concurrency keeps a scan fast without letting a long symbol list
    # fan out into unbounded network / CPU work.
    unique = list(dict.fromkeys(str(s).strip().upper() for s in (symbols or []) if str(s).strip()))
    semaphore = asyncio.Semaphore(4)

    async def _one(sym: str):
        async with semaphore:
            try:
                return sym, await analyze_symbol(sym, config)
            except Exception as exc:  # pragma: no cover
                return sym, {"symbol": sym, "error": f"analysis_failed:{type(exc).__name__}"}

    pairs = await asyncio.gather(*(_one(sym) for sym in unique)) if unique else []
    results = dict(pairs)
    ranked = sorted(
        (r for r in results.values() if "score" in r),
        key=lambda r: (r.get("confidence", 0), r.get("score", 0)),
        reverse=True,
    )
    return {"count": len(results), "results": results, "top_signals": ranked[:10]}
