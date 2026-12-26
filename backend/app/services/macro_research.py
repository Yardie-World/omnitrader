"""Cross-market macro research used as a pre-prediction overlay.

This module builds a bounded, provenance-aware snapshot of equities, rates,
credit, FX, volatility, metals, energy and crypto from the platform's existing
quote layer (``chart_data.get_quotes``).  Every instrument keeps its own
``LIVE`` / ``DELAYED`` / ``SYNTHETIC`` label; synthetic rows are never allowed
to influence a bias.  When there is not enough genuine cross-market coverage
the snapshot explicitly reports ``insufficient_macro_data`` and the overlay is
disabled instead of inventing a regime.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services import chart_data

CACHE_TTL_SECONDS = 30.0
MIN_USABLE_INSTRUMENTS = 6
MIN_USABLE_GROUPS = 3
MAX_QUOTE_AGE_SECONDS = 24 * 3600
DEFAULT_MACRO_WEIGHT = 0.15
MAX_MACRO_WEIGHT = 0.35

# Each entry describes how an instrument participates in cross-asset scoring.
# ``risk_sign`` aligns the instrument's direction with risk appetite (+1 means
# up = risk-on, -1 means up = risk-off). ``usd_sign`` aligns it with USD
# strength (+1 = pair/index strengthens when USD rises) and ``yields_sign``
# aligns it with rising sovereign yields.
def _instrument(
    symbol: str,
    label: str,
    group: str,
    *,
    risk_sign: float = 0.0,
    usd_sign: float = 0.0,
    yields_sign: float = 0.0,
    scale: float = 1.0,
) -> Dict[str, Any]:
    return {
        "symbol": symbol,
        "label": label,
        "group": group,
        "risk_sign": float(risk_sign),
        "usd_sign": float(usd_sign),
        "yields_sign": float(yields_sign),
        "scale": max(float(scale), 0.1),
    }


MACRO_UNIVERSE: Tuple[Dict[str, Any], ...] = (
    # Equities
    _instrument("^GSPC", "S&P 500", "equities", risk_sign=1.0, scale=1.0),
    _instrument("^NDX", "Nasdaq 100", "equities", risk_sign=1.0, scale=1.2),
    _instrument("^RUT", "Russell 2000", "equities", risk_sign=1.0, scale=1.4),
    # Volatility (higher VIX = risk-off)
    _instrument("^VIX", "CBOE VIX", "volatility", risk_sign=-1.0, scale=7.0),
    # Rates (yields up = tightening / risk-off pressure; TLT up = yields down)
    _instrument("^TNX", "US 10Y yield", "rates", risk_sign=-1.0, yields_sign=1.0, scale=1.5),
    _instrument("TLT", "20Y+ Treasuries", "rates", risk_sign=1.0, yields_sign=-1.0, scale=1.0),
    # Credit
    _instrument("HYG", "High-yield credit", "credit", risk_sign=1.0, scale=0.5),
    # US dollar and major FX
    _instrument("UUP", "US Dollar Index ETF", "dollar", risk_sign=-1.0, usd_sign=1.0, scale=0.5),
    _instrument("EURUSD", "EUR/USD", "fx", risk_sign=1.0, usd_sign=-1.0, scale=0.5),
    _instrument("GBPUSD", "GBP/USD", "fx", risk_sign=1.0, usd_sign=-1.0, scale=0.6),
    _instrument("AUDUSD", "AUD/USD", "fx", risk_sign=1.0, usd_sign=-1.0, scale=0.7),
    _instrument("USDJPY", "USD/JPY", "fx", risk_sign=1.0, usd_sign=1.0, scale=0.6),
    # Metals and energy
    _instrument("XAUUSD", "Gold spot", "metals", risk_sign=-1.0, scale=1.2),
    _instrument("XAGUSD", "Silver spot", "metals", risk_sign=-1.0, scale=2.2),
    _instrument("CL=F", "WTI crude futures", "energy", risk_sign=1.0, scale=2.5),
    _instrument("HG=F", "Copper futures", "industrial", risk_sign=1.0, scale=2.0),
    # Crypto
    _instrument("BTC/USDT", "Bitcoin", "crypto", risk_sign=1.0, scale=3.5),
    _instrument("ETH/USDT", "Ethereum", "crypto", risk_sign=1.0, scale=4.5),
    _instrument("SOL/USDT", "Solana", "crypto", risk_sign=1.0, scale=6.0),
)

_BY_SYMBOL: Dict[str, Dict[str, Any]] = {row["symbol"]: row for row in MACRO_UNIVERSE}

_GROUP_LABELS: Dict[str, str] = {
    "equities": "Equities",
    "volatility": "Volatility",
    "rates": "Rates",
    "credit": "Credit",
    "dollar": "US dollar",
    "fx": "Major FX",
    "metals": "Precious metals",
    "energy": "Energy",
    "industrial": "Industrial metals",
    "crypto": "Crypto",
}

_GROUP_WEIGHTS: Dict[str, float] = {
    "equities": 0.30,
    "volatility": 0.14,
    "rates": 0.15,
    "credit": 0.10,
    "dollar": 0.10,
    "fx": 0.10,
    "metals": 0.06,
    "energy": 0.04,
    "industrial": 0.04,
    "crypto": 0.07,
}

_SYNTHETIC_SOURCES = frozenset({"synthetic", "simulated", "sample"})
_METAL_ASSETS = frozenset({"XAUUSD", "XAGUSD", "GLD", "SLV", "GC=F", "SI=F"})
_ENERGY_ASSETS = frozenset({"CL=F", "BZ=F", "USO", "XLE", "NG=F", "RB=F", "HO=F"})
_BOND_ASSETS = frozenset({"TLT", "IEF", "SHY", "GOVT", "AGG", "BND"})
_CREDIT_ETFS = frozenset({"HYG", "LQD", "JNK"})
_RATE_SENSITIVE_GROWTH = frozenset({"QQQ", "TQQQ", "ARKK", "SMH", "SOXL", "^NDX", "^SOX"})
_DEFENSIVE_EQUITIES = frozenset({"XLU", "XLP", "XLV", "KO", "PG", "PEP", "JNJ", "WMT", "COST"})
_ENERGY_EQUITIES = frozenset({"XLE", "XOM", "CVX"})

_CACHE: Dict[str, Any] = {"expires": 0.0, "data": None}


def clear_cache() -> None:
    """Reset the short-lived macro snapshot cache (used by tests and refresh)."""
    _CACHE["expires"] = 0.0
    _CACHE["data"] = None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clip(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _provenance(row: Dict[str, Any]) -> Tuple[str, bool, Optional[str]]:
    """Return (label, usable, reason). Synthetic/unknown rows are excluded."""
    source = str(row.get("source") or "unknown").strip().lower()
    live_raw = row.get("live")
    delayed = bool(row.get("delayed"))
    if source in _SYNTHETIC_SOURCES or live_raw is False:
        return "SYNTHETIC", False, "synthetic_or_non_live_source"
    if live_raw is True or source in getattr(chart_data, "LIVE_SOURCES", ()):
        return ("DELAYED" if delayed else "LIVE"), True, None
    return "UNKNOWN", False, "unknown_provenance"


def _quote_age(row: Dict[str, Any], now: float) -> Optional[float]:
    updated = _num(row.get("updated_at"))
    if updated is None:
        return None
    if updated > 1e14:  # milliseconds
        updated /= 1000.0
    if updated <= 0:
        return None
    return max(0.0, now - updated)


def _spark_momentum(spark: Any, price: float) -> Optional[float]:
    if not isinstance(spark, (list, tuple)):
        return None
    values: List[float] = []
    for item in spark:
        value = _num(item)
        if value is not None and value > 0:
            values.append(value)
    if len(values) < 2:
        return None
    base = values[-6] if len(values) >= 6 else values[0]
    if base <= 0:
        return None
    return (price / base - 1.0) * 100.0


def _direction_score(
    daily_pct: Optional[float], momentum_5d_pct: Optional[float], scale: float
) -> Optional[float]:
    if daily_pct is None and momentum_5d_pct is None:
        return None
    daily_norm = math.tanh((daily_pct or 0.0) / scale)
    if momentum_5d_pct is None:
        return _clip(daily_norm)
    trend_norm = math.tanh(momentum_5d_pct / (scale * 2.4))
    return _clip(0.45 * daily_norm + 0.55 * trend_norm)


def _parse_instrument(
    info: Dict[str, Any], raw: Optional[Dict[str, Any]], now: float
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "symbol": info["symbol"],
        "label": info["label"],
        "group": info["group"],
        "price": None,
        "change_pct": None,
        "momentum_5d_pct": None,
        "direction_score": None,
        "source": None,
        "live": False,
        "delayed": False,
        "updated_at": None,
        "age_seconds": None,
        "provenance": "MISSING",
        "usable": False,
        "reason": "missing_quote",
    }
    if not isinstance(raw, dict):
        return out

    source = str(raw.get("source") or "unknown").strip().lower()
    provenance, usable, reason = _provenance(raw)
    price = _num(raw.get("price"))
    out.update({
        "source": source,
        "live": bool(raw.get("live")) if raw.get("live") is not None else False,
        "delayed": bool(raw.get("delayed")),
        "updated_at": raw.get("updated_at"),
        "provenance": provenance,
    })
    age = _quote_age(raw, now)
    out["age_seconds"] = round(age, 2) if age is not None else None

    if not usable:
        out["reason"] = reason
        return out
    if price is None or price <= 0:
        out["reason"] = "invalid_price"
        return out
    if age is not None and age > MAX_QUOTE_AGE_SECONDS:
        out["reason"] = "stale_quote"
        return out

    daily_pct = _num(raw.get("change_pct"))
    spark = raw.get("spark")
    momentum = _spark_momentum(spark, price)
    if daily_pct is None and momentum is None:
        out["reason"] = "missing_price_change"
        return out
    if daily_pct is None and isinstance(spark, (list, tuple)) and len(spark) >= 2:
        prev = _num(spark[-2])
        if prev is not None and prev > 0:
            daily_pct = (price / prev - 1.0) * 100.0
    score = _direction_score(daily_pct, momentum, float(info["scale"]))
    if score is None:
        out["reason"] = "missing_price_change"
        return out

    out.update({
        "price": round(price, 6),
        "change_pct": round(daily_pct, 4) if daily_pct is not None else None,
        "momentum_5d_pct": round(momentum, 4) if momentum is not None else None,
        "direction_score": round(score, 4),
        "usable": True,
        "reason": None,
    })
    return out


def _aggregate(
    rows: Sequence[Dict[str, Any]],
    *,
    sign_key: str,
    members: Callable[[Dict[str, Any]], bool],
    exclude: Optional[str] = None,
) -> Dict[str, Any]:
    eligible = [
        info for info in MACRO_UNIVERSE
        if float(info.get(sign_key) or 0.0) != 0.0 and members(info)
    ]
    if not eligible:
        return {
            "score": 0.0,
            "confidence": 0.0,
            "usable": 0,
            "total": 0,
            "coverage": 0.0,
            "available": False,
        }
    by_symbol = {row["symbol"]: row for row in rows}
    aligned: List[float] = []
    total_abs = 0.0
    for info in eligible:
        if exclude and info["symbol"] == exclude:
            continue
        row = by_symbol.get(info["symbol"])
        if not row or not row.get("usable") or row.get("direction_score") is None:
            continue
        sign = float(info.get(sign_key) or 0.0)
        value = sign * float(row["direction_score"])
        aligned.append(value)
        total_abs += abs(value)
    total_for_coverage = len([i for i in eligible if not (exclude and i["symbol"] == exclude)])
    if not aligned or total_for_coverage <= 0:
        return {
            "score": 0.0,
            "confidence": 0.0,
            "usable": 0,
            "total": total_for_coverage,
            "coverage": 0.0,
            "available": False,
        }
    mean = sum(aligned) / len(aligned)
    agreement = (abs(sum(aligned)) / total_abs) if total_abs > 1e-12 else 0.0
    coverage = len(aligned) / total_for_coverage
    confidence = _clip(coverage * (0.45 + 0.55 * agreement), 0.0, 0.95)
    return {
        "score": round(_clip(mean), 4),
        "confidence": round(confidence, 4),
        "usable": len(aligned),
        "total": total_for_coverage,
        "coverage": round(coverage, 4),
        "available": True,
    }


def _group_stats(
    rows: Sequence[Dict[str, Any]], exclude: Optional[str] = None
) -> Dict[str, Dict[str, Any]]:
    groups: Dict[str, Dict[str, Any]] = {}
    for group, label in _GROUP_LABELS.items():
        agg = _aggregate(
            rows,
            sign_key="risk_sign",
            members=lambda info, g=group: info["group"] == g,
            exclude=exclude,
        )
        groups[group] = {
            "label": label,
            "score": agg["score"],
            "confidence": agg["confidence"],
            "usable": agg["usable"],
            "total": agg["total"],
            "coverage": agg["coverage"],
            "available": agg["available"],
            "risk_on": agg["score"] > 0,
        }
    return groups


def _regime_stats(
    rows: Sequence[Dict[str, Any]], exclude: Optional[str] = None
) -> Dict[str, Any]:
    groups = _group_stats(rows, exclude)
    used = [g for g in groups.values() if g["available"]]
    total_weight = sum(_GROUP_WEIGHTS[g] for g in _GROUP_LABELS)
    used_weight = sum(_GROUP_WEIGHTS[g] for g in _GROUP_LABELS if groups[g]["available"])
    if used_weight <= 0 or not used:
        return {
            "score": 0.0,
            "confidence": 0.0,
            "available_groups": 0,
            "groups": groups,
        }
    weighted_score = sum(
        _GROUP_WEIGHTS[g] * groups[g]["score"]
        for g in _GROUP_LABELS
        if groups[g]["available"]
    ) / used_weight
    weighted_conf = sum(
        _GROUP_WEIGHTS[g] * groups[g]["confidence"]
        for g in _GROUP_LABELS
        if groups[g]["available"]
    ) / used_weight
    abs_sum = sum(
        _GROUP_WEIGHTS[g] * abs(groups[g]["score"])
        for g in _GROUP_LABELS
        if groups[g]["available"]
    )
    agreement = (
        abs(weighted_score) * used_weight / abs_sum if abs_sum > 1e-12 else 0.0
    )
    group_coverage = used_weight / total_weight if total_weight > 0 else 0.0
    confidence = _clip(weighted_conf * (0.55 + 0.45 * agreement) * group_coverage, 0.0, 0.95)
    return {
        "score": round(_clip(weighted_score), 4),
        "confidence": round(confidence, 4),
        "available_groups": len(used),
        "groups": groups,
    }


def _raw_trend(
    rows: Sequence[Dict[str, Any]], symbols: Iterable[str], exclude: Optional[str] = None
) -> Dict[str, Any]:
    wanted = set(symbols)
    by_symbol = {row["symbol"]: row for row in rows}
    values: List[float] = []
    for symbol in wanted:
        if exclude and symbol == exclude:
            continue
        row = by_symbol.get(symbol)
        if row and row.get("usable") and row.get("direction_score") is not None:
            values.append(float(row["direction_score"]))
    if not values:
        return {"score": 0.0, "confidence": 0.0, "usable": 0}
    score = sum(values) / len(values)
    abs_sum = sum(abs(v) for v in values)
    agreement = abs(score) * len(values) / abs_sum if abs_sum > 1e-12 else 0.0
    confidence = _clip((len(values) / max(1, len(wanted))) * (0.45 + 0.55 * agreement), 0.0, 0.95)
    return {"score": round(_clip(score), 4), "confidence": round(confidence, 4), "usable": len(values)}


def _regime_label(score: float, available: bool) -> str:
    if not available:
        return "unknown"
    if score >= 0.25:
        return "risk_on"
    if score <= -0.25:
        return "risk_off"
    return "neutral"


def _drivers(rows: Sequence[Dict[str, Any]], limit: int = 6) -> List[str]:
    usable = [r for r in rows if r.get("usable") and r.get("direction_score") is not None]
    usable.sort(key=lambda r: abs(float(r["direction_score"])), reverse=True)
    drivers: List[str] = []
    for row in usable[:limit]:
        daily = row.get("change_pct")
        mom = row.get("momentum_5d_pct")
        parts = [f"{row['label']} ({row['symbol']})"]
        if daily is not None:
            parts.append(f"{daily:+.2f}% 1d")
        if mom is not None:
            parts.append(f"{mom:+.2f}% 5d")
        parts.append(f"[{row['provenance']}]")
        drivers.append(" ".join(parts))
    return drivers


def _missing_coverage(rows: Sequence[Dict[str, Any]]) -> List[str]:
    unusable = {r["symbol"] for r in rows if not r.get("usable")}
    missing: List[str] = []
    for info in MACRO_UNIVERSE:
        if info["symbol"] not in {r["symbol"] for r in rows if r.get("usable")}:
            missing.append(info["symbol"])
    return missing


async def _build_snapshot() -> Dict[str, Any]:
    now = time.time()
    generated_at = datetime.now(timezone.utc).isoformat()
    try:
        raw_rows = await chart_data.get_quotes([info["symbol"] for info in MACRO_UNIVERSE])
    except Exception as exc:  # defensive: analysis must continue without macro
        return {
            "available": False,
            "status": "macro_data_unavailable",
            "as_of": generated_at,
            "generated_at_epoch": int(now),
            "regime": "unknown",
            "regime_score": 0.0,
            "regime_confidence": 0.0,
            "groups": _group_stats([]),
            "signals": {},
            "instruments": [],
            "coverage": {
                "usable_instruments": 0,
                "universe": len(MACRO_UNIVERSE),
                "usable_pct": 0.0,
                "usable_groups": 0,
                "groups_total": len(_GROUP_LABELS),
                "group_pct": 0.0,
                "missing": [info["symbol"] for info in MACRO_UNIVERSE],
            },
            "provenance": {
                "source": "chart_data.get_quotes",
                "live": 0,
                "delayed": 0,
                "synthetic_excluded": 0,
                "unknown_excluded": 0,
            },
            "drivers": [],
            "notes": ["Macro quote fetch failed; macro overlay disabled."],
            "insufficient_reason": f"quote_fetch_failed:{type(exc).__name__}",
        }

    if not isinstance(raw_rows, list):
        raw_rows = []
    by_symbol: Dict[str, Dict[str, Any]] = {}
    for raw in raw_rows:
        if not isinstance(raw, dict):
            continue
        try:
            sym = chart_data.validate_symbol(str(raw.get("symbol") or ""))
        except ValueError:
            continue
        if sym in _BY_SYMBOL and sym not in by_symbol:
            by_symbol[sym] = raw

    rows = [
        _parse_instrument(info, by_symbol.get(info["symbol"]), now)
        for info in MACRO_UNIVERSE
    ]
    usable_rows = [r for r in rows if r.get("usable")]
    regime = _regime_stats(rows)

    risk_on = _aggregate(
        rows,
        sign_key="risk_sign",
        members=lambda info: True,
    )
    usd_strength = _aggregate(
        rows,
        sign_key="usd_sign",
        members=lambda info: True,
    )
    yields_up = _aggregate(
        rows,
        sign_key="yields_sign",
        members=lambda info: True,
    )
    gold = _raw_trend(rows, ("XAUUSD", "XAGUSD"))
    crypto = _raw_trend(rows, ("BTC/USDT", "ETH/USDT", "SOL/USDT"))

    usable_groups = sum(1 for g in regime["groups"].values() if g["available"])
    available = (
        len(usable_rows) >= MIN_USABLE_INSTRUMENTS
        and usable_groups >= MIN_USABLE_GROUPS
    )
    insufficient_reason = None
    status = "ok"
    notes = [
        "Cross-market snapshot built from chart_data.get_quotes; synthetic rows are excluded from scoring.",
        "Prices and changes are shown with their own LIVE/DELAYED provenance labels.",
    ]
    if not available:
        status = "insufficient_macro_data"
        insufficient_reason = (
            f"usable_macro_coverage_too_low: {len(usable_rows)}/{len(MACRO_UNIVERSE)} instruments "
            f"across {usable_groups}/{len(_GROUP_LABELS)} groups (need {MIN_USABLE_INSTRUMENTS} "
            f"instruments and {MIN_USABLE_GROUPS} groups)"
        )
        notes.append("Macro overlay disabled: insufficient genuine cross-market coverage.")
    elif len(usable_rows) < len(MACRO_UNIVERSE):
        notes.append(
            f"{len(MACRO_UNIVERSE) - len(usable_rows)} of {len(MACRO_UNIVERSE)} macro instruments "
            "were missing, synthetic, stale or unknown and excluded."
        )

    provenance_counts = {"LIVE": 0, "DELAYED": 0, "SYNTHETIC": 0, "UNKNOWN": 0, "MISSING": 0}
    for row in rows:
        key = row.get("provenance") or "UNKNOWN"
        provenance_counts[key] = provenance_counts.get(key, 0) + 1

    return {
        "available": bool(available),
        "status": status,
        "as_of": generated_at,
        "generated_at_epoch": int(now),
        "regime": _regime_label(float(regime["score"]), available),
        "regime_score": float(regime["score"]),
        "regime_confidence": float(regime["confidence"]),
        "groups": regime["groups"],
        "signals": {
            "risk_on": {
                "score": risk_on["score"],
                "confidence": risk_on["confidence"],
                "coverage": risk_on["coverage"],
            },
            "usd_strength": {
                "score": usd_strength["score"],
                "confidence": usd_strength["confidence"],
                "coverage": usd_strength["coverage"],
            },
            "yields_up": {
                "score": yields_up["score"],
                "confidence": yields_up["confidence"],
                "coverage": yields_up["coverage"],
            },
            "precious_metals_trend": gold,
            "crypto_trend": crypto,
        },
        "instruments": rows,
        "coverage": {
            "usable_instruments": len(usable_rows),
            "universe": len(MACRO_UNIVERSE),
            "usable_pct": round(len(usable_rows) / len(MACRO_UNIVERSE), 4),
            "usable_groups": usable_groups,
            "groups_total": len(_GROUP_LABELS),
            "group_pct": round(usable_groups / len(_GROUP_LABELS), 4),
            "missing": _missing_coverage(rows),
        },
        "provenance": {
            "source": "chart_data.get_quotes",
            "live": provenance_counts.get("LIVE", 0),
            "delayed": provenance_counts.get("DELAYED", 0),
            "synthetic_excluded": provenance_counts.get("SYNTHETIC", 0),
            "unknown_excluded": provenance_counts.get("UNKNOWN", 0) + provenance_counts.get("MISSING", 0),
        },
        "drivers": _drivers(rows),
        "notes": notes,
        "insufficient_reason": insufficient_reason,
    }


async def get_macro_snapshot(force: bool = False) -> Dict[str, Any]:
    """Return the cached cross-market snapshot (30s TTL by default)."""
    now = time.time()
    cached = _CACHE.get("data")
    if not force and isinstance(cached, dict) and now < float(_CACHE.get("expires") or 0.0):
        return cached
    data = await _build_snapshot()
    _CACHE["data"] = data
    _CACHE["expires"] = now + CACHE_TTL_SECONDS
    return data


def _bias_context(
    symbol: str,
    snapshot: Dict[str, Any],
    rows: Sequence[Dict[str, Any]],
    *,
    available: bool,
) -> Dict[str, Any]:
    from app.services.market_data import MarketDataService

    sym = (symbol or "").strip().upper()
    asset_class = MarketDataService.classify(sym)
    by_symbol = {row["symbol"]: row for row in rows}
    matched = by_symbol.get(sym)
    own_score = float(matched["direction_score"]) if matched and matched.get("usable") and matched.get("direction_score") is not None else 0.0
    own_available = bool(matched and matched.get("usable"))
    own_conf = 1.0 if own_available else 0.0

    risk = _regime_stats(rows, exclude=sym)
    risk_sig = {
        "score": float(risk["score"]),
        "confidence": float(risk["confidence"]),
        "available": risk["available_groups"] > 0,
    }
    usd_sig = _aggregate(rows, sign_key="usd_sign", members=lambda info: True, exclude=sym)
    yields_sig = _aggregate(rows, sign_key="yields_sign", members=lambda info: True, exclude=sym)
    metals_trend = _raw_trend(rows, ("XAUUSD", "XAGUSD"), exclude=sym)
    energy_trend = _raw_trend(rows, ("CL=F",), exclude=sym)
    crypto_trend = _raw_trend(rows, ("BTC/USDT", "ETH/USDT", "SOL/USDT"), exclude=sym)

    profile = "equity"
    own_weight = 0.15
    # Components are (signal dict or own, coefficient) and are combined linearly.
    components: List[Tuple[str, float, float, Optional[Dict[str, Any]]]] = []

    if sym in _METAL_ASSETS:
        profile = "precious_metals"
        own_weight = 0.25
        components = [
            ("risk_on", -0.45, 1.0, risk_sig),
            ("usd_strength", -0.35, 1.0, usd_sig),
            ("yields_up", -0.35, 1.0, yields_sig),
            ("metals_trend", 0.15, 1.0, metals_trend),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in _ENERGY_ASSETS:
        profile = "energy"
        own_weight = 0.20
        components = [
            ("risk_on", 0.35, 1.0, risk_sig),
            ("usd_strength", -0.25, 1.0, usd_sig),
            ("energy_trend", 0.30, 1.0, energy_trend),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in ("HG=F",):
        profile = "industrial_metals"
        own_weight = 0.20
        components = [
            ("risk_on", 0.45, 1.0, risk_sig),
            ("usd_strength", -0.25, 1.0, usd_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in _BOND_ASSETS:
        profile = "rates"
        own_weight = 0.20
        components = [
            ("risk_on", -0.30, 1.0, risk_sig),
            ("yields_up", -0.55, 1.0, yields_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in _CREDIT_ETFS:
        profile = "credit"
        own_weight = 0.20
        components = [
            ("risk_on", 0.50, 1.0, risk_sig),
            ("yields_up", -0.20, 1.0, yields_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in ("UUP", "DXY", "DX-Y.NYB"):
        profile = "usd"
        own_weight = 0.15
        components = [
            ("usd_strength", 0.65, 1.0, usd_sig),
            ("risk_on", -0.15, 1.0, risk_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym in ("^VIX", "UVXY"):
        profile = "volatility"
        own_weight = 0.20
        components = [
            ("risk_on", -0.65, 1.0, risk_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif sym == "^TNX":
        profile = "yields"
        own_weight = 0.15
        components = [
            ("yields_up", 0.65, 1.0, yields_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif asset_class == "forex":
        profile = "forex"
        own_weight = 0.25
        base, quote = (sym[:3], sym[3:6]) if len(sym) >= 6 else (sym, "")
        if base == "USD":
            usd_coeff = 0.55
            risk_coeff = 0.20
            if quote == "JPY":
                risk_coeff = 0.25  # USD/JPY is a carry/risk-on pair
        elif quote == "USD":
            usd_coeff = -0.55
            risk_coeff = 0.20 if base in ("AUD", "NZD", "CAD") else 0.10
        else:
            usd_coeff = 0.0
            risk_coeff = 0.25 if quote == "JPY" else -0.25 if base == "JPY" else 0.10
        components = [
            ("usd_strength", usd_coeff, 1.0, usd_sig if usd_coeff else None),
            ("risk_on", risk_coeff, 1.0, risk_sig if risk_coeff else None),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif asset_class == "crypto":
        profile = "crypto"
        own_weight = 0.20
        components = [
            ("risk_on", 0.60, 1.0, risk_sig),
            ("usd_strength", -0.30, 1.0, usd_sig),
            ("crypto_trend", 0.15, 1.0, crypto_trend),
            ("own_momentum", own_weight, 0.0, None),
        ]
    elif asset_class in ("stock", "etf", "index"):
        if sym in _DEFENSIVE_EQUITIES:
            profile = "defensive_equity"
            own_weight = 0.20
            components = [
                ("risk_on", 0.35, 1.0, risk_sig),
                ("yields_up", -0.20, 1.0, yields_sig),
                ("own_momentum", own_weight, 0.0, None),
            ]
        elif sym in _ENERGY_EQUITIES:
            profile = "energy_equity"
            own_weight = 0.20
            components = [
                ("risk_on", 0.40, 1.0, risk_sig),
                ("usd_strength", -0.15, 1.0, usd_sig),
                ("energy_trend", 0.20, 1.0, energy_trend),
                ("own_momentum", own_weight, 0.0, None),
            ]
        elif sym in _RATE_SENSITIVE_GROWTH:
            profile = "growth_equity"
            own_weight = 0.15
            components = [
                ("risk_on", 0.85, 1.0, risk_sig),
                ("yields_up", -0.18, 1.0, yields_sig),
                ("own_momentum", own_weight, 0.0, None),
            ]
        else:
            profile = "equity"
            own_weight = 0.15
            components = [
                ("risk_on", 0.80, 1.0, risk_sig),
                ("yields_up", -0.08, 1.0, yields_sig),
                ("own_momentum", own_weight, 0.0, None),
            ]
    else:
        profile = "broad"
        own_weight = 0.15
        components = [
            ("risk_on", 0.50, 1.0, risk_sig),
            ("own_momentum", own_weight, 0.0, None),
        ]

    raw_bias = 0.0
    conf_num = 0.0
    conf_den = 0.0
    used_components: List[str] = []
    for name, coeff, _unused, sig in components:
        if name == "own_momentum":
            conf_den += abs(coeff)
            if own_available:
                raw_bias += coeff * own_score
                conf_num += abs(coeff) * own_conf
                used_components.append("own_momentum")
            continue
        if coeff == 0.0 or not sig:
            continue
        conf_den += abs(coeff)
        if sig.get("available"):
            score = float(sig.get("score") or 0.0)
            raw_bias += coeff * score
            conf_num += abs(coeff) * float(sig.get("confidence") or 0.0)
            used_components.append(name)

    if available:
        bias = round(_clip(raw_bias), 4)
        bias_confidence = round(_clip(conf_num / conf_den if conf_den > 0 else 0.0, 0.0, 0.95), 4)
        if bias_confidence < 0.05:
            bias = 0.0
    else:
        bias = 0.0
        bias_confidence = 0.0

    groups_view = {
        name: {
            "label": data["label"],
            "score": data["score"],
            "confidence": data["confidence"],
            "coverage": data["coverage"],
            "usable": data["usable"],
            "total": data["total"],
        }
        for name, data in (risk.get("groups") or {}).items()
    }
    notes = list(snapshot.get("notes") or [])
    if available:
        notes.append(
            f"Macro bias profile '{profile}' uses only genuine cross-market rows; "
            "the overlay is deliberately bounded and cannot override missing technical history."
        )
    else:
        notes.append("No macro bias was applied because the snapshot is unavailable or insufficient.")
    return {
        "available": bool(available),
        "status": snapshot.get("status", "ok" if available else "insufficient_macro_data"),
        "as_of": snapshot.get("as_of"),
        "regime": snapshot.get("regime", "unknown"),
        "regime_score": snapshot.get("regime_score", 0.0),
        "regime_confidence": snapshot.get("regime_confidence", 0.0),
        "bias": bias,
        "bias_score": bias,
        "bias_confidence": bias_confidence,
        "bias_profile": profile,
        "components": used_components,
        "drivers": list(snapshot.get("drivers") or []),
        "groups": groups_view,
        "signals": snapshot.get("signals") or {},
        "coverage": snapshot.get("coverage") or {},
        "provenance": snapshot.get("provenance") or {},
        "notes": notes,
        "insufficient_reason": snapshot.get("insufficient_reason"),
        "matched_instrument": (
            {
                "symbol": matched["symbol"],
                "change_pct": matched.get("change_pct"),
                "momentum_5d_pct": matched.get("momentum_5d_pct"),
                "provenance": matched.get("provenance"),
                "direction_score": matched.get("direction_score"),
            }
            if matched and matched.get("usable")
            else None
        ),
    }


async def get_macro_bias(symbol: str) -> Dict[str, Any]:
    """Deep cross-market research context and a bounded bias for *symbol*."""
    sym = (symbol or "").strip().upper()
    snapshot = await get_macro_snapshot()
    rows = snapshot.get("instruments") or []
    if not isinstance(rows, list):
        rows = []
    available = bool(snapshot.get("available")) and bool(rows)
    return _bias_context(sym, snapshot, rows, available=available)


__all__ = [
    "CACHE_TTL_SECONDS",
    "DEFAULT_MACRO_WEIGHT",
    "MACRO_UNIVERSE",
    "MAX_MACRO_WEIGHT",
    "MIN_USABLE_GROUPS",
    "MIN_USABLE_INSTRUMENTS",
    "clear_cache",
    "get_macro_bias",
    "get_macro_snapshot",
]
