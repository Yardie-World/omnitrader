"""Structure-based trade levels, a risk-defined trade plan and session stats.

Everything here is deterministic and computed from OHLCV bars only — there is
no prediction and no magic. It mirrors what discretionary traders draw by hand:

* support / resistance from clustered swing pivots,
* classic pivot points and previous session/week extremes,
* round-number levels,
* an ATR/structure stop with R-multiple targets (entry, stop, TP1, TP2),
* pip distances and position sizing for a chosen account risk,
* historical session activity (the honest version of "best time to trade").

The plan is *structure*, not a forecast: the numbers say "if price holds this
structure, risk is here and the first objective is there". Never a win-rate.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _dt(value: Any) -> Optional[datetime]:
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _f(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _atr(bars: List[Dict[str, Any]], period: int = 14) -> float:
    """Simple average true range over the last ``period`` bars."""
    if not bars:
        return 0.0
    ranges: List[float] = []
    prev_close = _f(bars[0].get("close"))
    for bar in bars[-period - 1:]:
        high = _f(bar.get("high"))
        low = _f(bar.get("low"))
        close = _f(bar.get("close"), prev_close)
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        if math.isfinite(tr) and tr > 0:
            ranges.append(tr)
        prev_close = close
    if not ranges:
        return 0.0
    return sum(ranges) / len(ranges)


def _sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    window = values[-period:]
    return sum(window) / period


def _pip_size(symbol: str, asset_class: str) -> Optional[float]:
    """Pip size for FX/metals; ``None`` for instruments where pips don't apply."""
    s = symbol.upper()
    if asset_class == "forex" or s.endswith("=X") or "/" in s and s.split("/")[-1] in {
        "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD",
    }:
        if "JPY" in s:
            return 0.01
        if s.startswith(("XAU", "XAG", "XPT", "XPD")):
            return 0.01
        return 0.0001
    return None


# --------------------------------------------------------------------------- #
# Support / resistance and key levels
# --------------------------------------------------------------------------- #
def _swing_points(bars: List[Dict[str, Any]], k: int = 2) -> Tuple[List[float], List[float]]:
    highs: List[float] = []
    lows: List[float] = []
    if len(bars) < 2 * k + 1:
        return highs, lows
    for i in range(k, len(bars) - k):
        hi = _f(bars[i].get("high"))
        lo = _f(bars[i].get("low"))
        window = bars[i - k:i + k + 1]
        if hi >= max(_f(b.get("high")) for b in window):
            highs.append(hi)
        if lo <= min(_f(b.get("low")) for b in window):
            lows.append(lo)
    return highs, lows


def _cluster(prices: List[float], tol: float) -> List[Tuple[float, int]]:
    """Group nearby prices; returns (mean_price, touches) sorted by price."""
    if not prices:
        return []
    ordered = sorted(prices)
    clusters: List[List[float]] = [[ordered[0]]]
    for price in ordered[1:]:
        if abs(price - clusters[-1][-1]) <= tol:
            clusters[-1].append(price)
        else:
            clusters.append([price])
    return [(sum(c) / len(c), len(c)) for c in clusters]


def _session_extremes(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Previous day and previous week extremes from the bar series."""
    dated = [(_dt(b.get("time")), b) for b in bars]
    dated = [(d, b) for d, b in dated if d is not None]
    out: Dict[str, Any] = {}
    if not dated:
        return out
    dates = sorted({d.date() for d, _ in dated})
    if len(dates) >= 2:
        prev = dates[-2]
        day_bars = [b for d, b in dated if d.date() == prev]
        if day_bars:
            out["prev_day"] = {
                "date": prev.isoformat(),
                "high": max(_f(b.get("high")) for b in day_bars),
                "low": min(_f(b.get("low")) for b in day_bars),
                "close": _f(day_bars[-1].get("close")),
            }
    # Previous ISO week (strictly before the current week).
    weeks = sorted({d.isocalendar()[:2] for d, _ in dated})
    if len(weeks) >= 2:
        prev_week = weeks[-2]
        week_bars = [
            b for d, b in dated
            if d.isocalendar()[:2] == prev_week
        ]
        if week_bars:
            out["prev_week"] = {
                "year": prev_week[0],
                "week": prev_week[1],
                "high": max(_f(b.get("high")) for b in week_bars),
                "low": min(_f(b.get("low")) for b in week_bars),
            }
    return out


def _round_levels(price: float, count: int = 3) -> List[float]:
    if price <= 0:
        return []
    if price < 1:
        step = 0.01
    elif price < 10:
        step = 0.1
    elif price < 100:
        step = 1.0
    elif price < 1000:
        step = 5.0
    elif price < 10000:
        step = 10.0
    else:
        step = 50.0
    base = math.floor(price / step) * step
    levels = [base + i * step for i in range(-count, count + 2)]
    return sorted({round(x, 6) for x in levels if x > 0})


def build_levels(bars: List[Dict[str, Any]], info: Dict[str, Any], price: float) -> Dict[str, Any]:
    """Clustered S/R + pivot points + session extremes + round numbers."""
    precision = int(info.get("precision") or 2)
    atr = _atr(bars) or max(price * 0.005, 10 ** -precision)
    tol = max(atr * 0.35, price * 0.0015, 10 ** -precision)

    swing_highs, swing_lows = _swing_points(bars)
    high_clusters = _cluster(swing_highs, tol)
    low_clusters = _cluster(swing_lows, tol)

    session = _session_extremes(bars)
    prev_day = session.get("prev_day") or {}

    # Pivot points from the previous session (classic floor-trader pivots).
    pivots: Dict[str, float] = {}
    if prev_day:
        h, l, c = _f(prev_day.get("high")), _f(prev_day.get("low")), _f(prev_day.get("close"))
        if h > 0 and l > 0 and c > 0:
            p = (h + l + c) / 3.0
            pivots = {
                "p": p,
                "r1": 2 * p - l,
                "r2": p + (h - l),
                "s1": 2 * p - h,
                "s2": p - (h - l),
            }

    def _r(x: float) -> float:
        return round(float(x), precision)

    # Candidate supports (below price) and resistances (above price).
    sup: List[Tuple[float, int, str]] = []
    res: List[Tuple[float, int, str]] = []
    for level, touches in low_clusters:
        (sup if level < price else res).append((level, touches, "swing"))
    for level, touches in high_clusters:
        (sup if level < price else res).append((level, touches, "swing"))
    for key in ("s1", "s2"):
        if key in pivots and pivots[key] < price:
            sup.append((pivots[key], 2, "pivot"))
        if key in pivots and pivots[key] > price:
            res.append((pivots[key], 2, "pivot"))
    for key in ("r1", "r2"):
        if key in pivots and pivots[key] > price:
            res.append((pivots[key], 2, "pivot"))
        if key in pivots and pivots[key] < price:
            sup.append((pivots[key], 2, "pivot"))
    if prev_day.get("low"):
        sup.append((_f(prev_day["low"]), 3, "prev_day"))
    if prev_day.get("high"):
        res.append((_f(prev_day["high"]), 3, "prev_day"))
    week = session.get("prev_week") or {}
    if week.get("low"):
        sup.append((_f(week["low"]), 4, "prev_week"))
    if week.get("high"):
        res.append((_f(week["high"]), 4, "prev_week"))

    def _pick(items: List[Tuple[float, int, str]], reverse: bool) -> List[Dict[str, Any]]:
        # Merge duplicates within tolerance, keep the strongest description.
        merged = _cluster([p for p, _, _ in items], tol) if items else []
        by_price = {round(p, 6): (p, t, kind) for p, t, kind in items}
        out: List[Dict[str, Any]] = []
        for mean, touches in merged:
            kind = "structure"
            # attach the label of the nearest original candidate
            nearest = min(items, key=lambda c: abs(c[0] - mean))
            kind = nearest[2]
            out.append({
                "price": _r(mean),
                "touches": int(touches),
                "kind": kind,
                "distance_pct": round((mean - price) / price * 100.0, 3) if price else 0.0,
            })
        out.sort(key=lambda r: r["price"], reverse=reverse)
        return out[:5]

    supports = _pick([c for c in sup if c[0] < price], reverse=True)
    resistances = _pick([c for c in res if c[0] > price], reverse=False)

    return {
        "price": _r(price),
        "supports": supports,
        "resistances": resistances,
        "pivots": {k: _r(v) for k, v in pivots.items()} if pivots else {},
        "prev_day": {k: (_r(v) if isinstance(v, (int, float)) else v) for k, v in prev_day.items()} if prev_day else {},
        "prev_week": {k: (_r(v) if isinstance(v, (int, float)) else v) for k, v in week.items()} if week else {},
        "round_numbers": [_r(x) for x in _round_levels(price)],
        "atr": _r(atr),
    }


# --------------------------------------------------------------------------- #
# Trade plan
# --------------------------------------------------------------------------- #
def build_plan(
    bars: List[Dict[str, Any]],
    levels: Dict[str, Any],
    info: Dict[str, Any],
    price: float,
    account_size: float,
    risk_pct: float,
) -> Dict[str, Any]:
    """A risk-defined long/short plan from current structure (not a forecast)."""
    precision = int(info.get("precision") or 2)
    asset_class = str(info.get("asset_class") or "")
    symbol = str(info.get("symbol") or "")

    def _r(x: float) -> float:
        return round(float(x), precision)

    atr = _f(levels.get("atr"))
    if atr <= 0:
        atr = max(price * 0.01, 10 ** -precision)

    closes = [_f(b.get("close")) for b in bars if _f(b.get("close")) > 0]
    sma20 = _sma(closes, 20)
    sma50 = _sma(closes, 50)
    if sma20 is not None and sma50 is not None and price > sma20 > sma50:
        bias, confidence = "long", "medium"
    elif sma20 is not None and sma50 is not None and price < sma20 < sma50:
        bias, confidence = "short", "medium"
    elif sma20 is not None:
        bias, confidence = ("long" if price >= sma20 else "short"), "low"
    else:
        bias, confidence = "long", "low"

    supports = [s["price"] for s in levels.get("supports") or []]
    resistances = [r["price"] for r in levels.get("resistances") or []]
    nearest_support = supports[0] if supports else None  # closest below
    nearest_resistance = resistances[0] if resistances else None  # closest above

    entry = price
    if bias == "long":
        stop = (nearest_support - 0.5 * atr) if nearest_support else (entry - 1.5 * atr)
        if stop >= entry:
            stop = entry - 1.5 * atr
        risk = entry - stop
        tp1 = nearest_resistance if (nearest_resistance and nearest_resistance > entry + 0.3 * risk) else entry + 2 * risk
        tp2 = (resistances[1] if len(resistances) > 1 and resistances[1] > tp1 else entry + 3 * risk)
    else:
        stop = (nearest_resistance + 0.5 * atr) if nearest_resistance else (entry + 1.5 * atr)
        if stop <= entry:
            stop = entry + 1.5 * atr
        risk = stop - entry
        tp1 = nearest_support if (nearest_support and nearest_support < entry - 0.3 * risk) else entry - 2 * risk
        tp2 = (supports[1] if len(supports) > 1 and supports[1] < tp1 else entry - 3 * risk)

    risk = max(risk, 10 ** -precision)
    reward1 = abs(tp1 - entry)
    rr = reward1 / risk if risk > 0 else 0.0

    pip = _pip_size(symbol, asset_class)
    risk_amount = max(0.0, account_size) * max(0.0, risk_pct) / 100.0
    units = risk_amount / risk if risk > 0 else 0.0
    notional = units * entry

    return {
        "bias": bias,
        "confidence": confidence,
        "entry": _r(entry),
        "stop": _r(stop),
        "tp1": _r(tp1),
        "tp2": _r(tp2),
        "risk_reward": round(rr, 2),
        "risk_per_unit": _r(risk),
        "atr": _r(atr),
        "pip_size": pip,
        "stop_pips": round(risk / pip, 1) if pip else None,
        "tp1_pips": round(abs(tp1 - entry) / pip, 1) if pip else None,
        "tp2_pips": round(abs(tp2 - entry) / pip, 1) if pip else None,
        "stop_pct": round(risk / entry * 100.0, 3) if entry else 0.0,
        "tp1_pct": round(abs(tp1 - entry) / entry * 100.0, 3) if entry else 0.0,
        "account_size": round(account_size, 2),
        "risk_pct": risk_pct,
        "risk_amount": round(risk_amount, 2),
        "position_size": round(units, 6),
        "notional": round(notional, 2),
        "basis": "structure + ATR (not a prediction)",
    }


# --------------------------------------------------------------------------- #
# Session activity ("best time to trade", honestly)
# --------------------------------------------------------------------------- #
def session_stats(bars: List[Dict[str, Any]], interval: str) -> Dict[str, Any]:
    intraday = interval in ("1m", "5m", "15m", "30m", "45m", "1h", "4h")
    buckets: Dict[Any, List[Tuple[float, float]]] = {}
    for bar in bars:
        dt = _dt(bar.get("time"))
        if dt is None:
            continue
        high, low, close = _f(bar.get("high")), _f(bar.get("low")), _f(bar.get("close"))
        if high <= 0 or low <= 0 or close <= 0:
            continue
        key = dt.hour if intraday else dt.weekday()
        buckets.setdefault(key, []).append((high - low, _f(bar.get("volume"))))
    if not buckets:
        return {"basis": "hour" if intraday else "weekday", "buckets": [], "best": [], "note": "not enough history"}
    rows = []
    for key, values in buckets.items():
        avg_range = sum(v[0] for v in values) / len(values)
        avg_vol = sum(v[1] for v in values) / len(values)
        rows.append({"key": key, "avg_range": avg_range, "avg_volume": avg_vol, "count": len(values)})
    max_range = max(r["avg_range"] for r in rows) or 1.0
    for r in rows:
        r["activity"] = round(r["avg_range"] / max_range, 3)
    rows.sort(key=lambda r: r["avg_range"], reverse=True)
    labels = (
        [f"{r['key']:02d}:00 UTC" for r in rows] if intraday
        else [["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][r["key"]] for r in rows]
    )
    for r, label in zip(rows, labels):
        r["label"] = label
    return {
        "basis": "hour" if intraday else "weekday",
        "buckets": [
            {"label": r["label"], "avg_range": round(r["avg_range"], 6),
             "activity": r["activity"], "count": r["count"]}
            for r in rows
        ],
        "best": [r["label"] for r in rows[:3]],
        "note": "historical activity, not a guarantee — higher range = more opportunity and more risk",
    }


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def _resample_daily_bars(bars: List[Dict[str, Any]], interval: str) -> List[Dict[str, Any]]:
    """Aggregate daily bars into Monday-based weekly or calendar-month bars."""
    buckets: Dict[Any, Dict[str, Any]] = {}
    order: List[Any] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        t = b.get("time")
        if isinstance(t, (int, float)):
            d = datetime.fromtimestamp(int(t), tz=timezone.utc).date()
        else:
            dt = _dt(t)
            if dt is None:
                continue
            d = dt.date()
        key = (d - timedelta(days=d.weekday())) if interval == "1w" else (d.year, d.month)
        try:
            o, h, l, c = (float(b[k]) for k in ("open", "high", "low", "close"))
            v = float(b.get("volume") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        cur = buckets.get(key)
        if cur is None:
            cur = {
                "time": d.isoformat() if interval == "1w" else f"{d.year:04d}-{d.month:02d}-01",
                "open": o, "high": h, "low": l, "close": c, "volume": v,
            }
            buckets[key] = cur
            order.append(key)
        else:
            cur["high"] = max(cur["high"], h)
            cur["low"] = min(cur["low"], l)
            cur["close"] = c
            cur["volume"] += v
    return [buckets[k] for k in order]


async def analyze(
    symbol: str,
    interval: str = "1d",
    risk_pct: float = 1.0,
    account_size: float = 100_000.0,
) -> Dict[str, Any]:
    """Build levels + plan + session stats from the chart series."""
    from app.services import chart_data

    def _resampled_from(payload: Dict[str, Any], period_seconds: int) -> List[Dict[str, Any]]:
        raw = [b for b in (payload.get("bars") or []) if isinstance(b.get("time"), (int, float))]
        return chart_data.resample_session_bars(
            raw,
            period_seconds,
            {"symbol": payload.get("symbol") or symbol, "asset_class": payload.get("asset_class") or "stock"},
        )

    if interval == "45m":
        # No free provider serves a native 45-minute series, so build it from
        # the real 15m feed (3 × 15m = 45m). Honest aggregation, not synthetic.
        data = await chart_data.get_chart_ohlcv(symbol, "15m", 1500)
        bars = _resampled_from(data, 2700)
    elif interval == "30m":
        # Build 30m from the same 15m feed (2 × 15m): one provider request
        # serves 15m/30m/45m instead of burning three free-tier credits.
        data = await chart_data.get_chart_ohlcv(symbol, "15m", 1500)
        bars = _resampled_from(data, 1800)
    elif interval == "4h":
        # Build 4h from 1h (4 × 1h): shares the hourly cache with the 1h plan.
        data = await chart_data.get_chart_ohlcv(symbol, "1h", 2000)
        bars = _resampled_from(data, 14400)
    elif interval in ("1w", "1M"):
        # Weekly/monthly structure is aggregated from the daily series: one
        # daily request instead of separate 1w/1M provider calls.
        data = await chart_data.get_chart_ohlcv(symbol, "1d", 3000)
        bars = _resample_daily_bars(data.get("bars") or [], interval)
    else:
        data = await chart_data.get_chart_ohlcv(symbol, interval, 500)
        bars = data.get("bars") or []
    if len(bars) < 10:
        raise ValueError("Not enough history to build a trade plan")
    info = {
        "symbol": data.get("symbol") or symbol,
        "name": data.get("name"),
        "asset_class": data.get("asset_class") or "stock",
        "precision": int(data.get("precision") or 2),
    }
    price = _f((data.get("quote") or {}).get("price")) or _f(bars[-1].get("close"))
    levels = build_levels(bars, info, price)
    plan = build_plan(bars, levels, info, price, account_size, risk_pct)
    sessions = session_stats(bars, interval)
    return {
        "symbol": info["symbol"],
        "name": info["name"],
        "asset_class": info["asset_class"],
        "interval": interval,
        "price": levels["price"],
        "precision": info["precision"],
        "source": data.get("source"),
        "live": bool(data.get("live")),
        "action": "BUY" if plan["bias"] == "long" else "SELL",
        "levels": levels,
        "plan": plan,
        "sessions": sessions,
        "as_of": (data.get("quote") or {}).get("updated_at"),
    }


ALLOWED_INTERVALS = ("1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d", "1w", "1M")
DEFAULT_MULTI_INTERVALS = ("15m", "1h", "4h", "1d")


async def analyze_multi(
    symbol: str,
    intervals: Sequence[str] = DEFAULT_MULTI_INTERVALS,
    risk_pct: float = 1.0,
    account_size: float = 100_000.0,
) -> Dict[str, Any]:
    """Per-timeframe structure plans + a simple, honest confluence vote.

    Each timeframe is analysed independently; the combined signal is the net
    vote of the timeframes (BUY/SELL/HOLD). This is confluence of structure, not
    a prediction and never a guaranteed win rate.
    """
    clean = [iv for iv in intervals if iv in ALLOWED_INTERVALS]
    if not clean:
        clean = list(DEFAULT_MULTI_INTERVALS)
    frames: Dict[str, Any] = {}
    asset_class = ""
    name: Optional[str] = None
    for iv in clean:
        try:
            payload = await analyze(symbol, iv, risk_pct, account_size)
        except Exception:  # pragma: no cover - one bad interval must not kill the rest
            continue
        if not asset_class:
            asset_class = str(payload.get("asset_class") or "")
            name = payload.get("name")
        plan = payload.get("plan") or {}
        frames[iv] = {
            "action": payload.get("action"),
            "confidence": plan.get("confidence"),
            "price": payload.get("price"),
            "entry": plan.get("entry"),
            "stop": plan.get("stop"),
            "tp1": plan.get("tp1"),
            "tp2": plan.get("tp2"),
            "risk_reward": plan.get("risk_reward"),
        }
    buys = sum(1 for f in frames.values() if f.get("action") == "BUY")
    sells = sum(1 for f in frames.values() if f.get("action") == "SELL")
    total = len(frames)
    score = ((buys - sells) / total) if total else 0.0
    if score > 0.15:
        action = "BUY"
    elif score < -0.15:
        action = "SELL"
    else:
        action = "HOLD"
    return {
        "symbol": symbol.upper(),
        "name": name,
        "asset_class": asset_class,
        "timeframes": frames,
        "signal": {
            "action": action,
            "score": round(score, 3),
            "buy": buys,
            "sell": sells,
            "hold": max(0, total - buys - sells),
            "timeframes": total,
        },
        "note": "Multi-timeframe confluence of structure plans — not a prediction.",
    }