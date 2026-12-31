"""Floating AI Analyzer: one compact, honest multi-timeframe read per symbol.

Powers the browser-extension overlay (``omnitrader/extension``) that floats on
top of third-party trading sites (TradingView, HFM, Exness, MT5 WebTrader,
etc.).  It reuses the exact engines that power the OmniTrader app:

* the live tick store + chart OHLCV pipeline (``chart_data``), so the overlay's
  price comes from the backend's own real-time feeds (Swissquote BBO, CNBC,
  gold-api, Twelve Data, Binance/Bybit/OKX, Finnhub) regardless of how laggy
  the host page's chart is;
* the ensemble ``SignalEngine`` via ``edge_engine.analyze_bars`` on several
  timeframes (raw directional lean + strict high-conviction filter with
  historical hit-rate evidence);
* structure levels and an illustrative ATR plan from ``trade_plan``;
* news sentiment, macro tape and economic-calendar context from
  ``news_context``.

It is read-only and paper-only.  It never places orders, never promises a win
rate and never claims certainty: the high-conviction filter deliberately stays
on HOLD most of the time, historical frequencies are reported with sample
sizes, and every payload carries an explicit "not investment advice" note.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.services import chart_data, edge_engine, live_feed, news_context, trade_plan
from app.services.market_data import CRYPTO_BASES
from app.utils.security import mask_secret

DEFAULT_TIMEFRAMES: Tuple[str, ...] = ("15m", "1h", "4h", "1d")
MAX_TIMEFRAMES = 5
ALLOWED_TIMEFRAMES: Tuple[str, ...] = ("1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d", "1w", "1M")
FRAME_BARS = 500
MAX_HORIZON = 30
FRESH_TICK_SECONDS = 15

DISCLAIMER = (
    "Educational paper-only analysis, not investment advice and not an order. "
    "Markets are probabilistic: directional leans, confidence scores and "
    "historical frequencies are estimates from recent data, not predictions or "
    "guarantees of future results. Never risk money you cannot afford to lose."
)

# Weight of each timeframe in the consensus vote. Higher timeframes carry more
# weight because they are slower-moving and less noisy, but the focus timeframe
# still contributes so a 15m overlay is not blind to intraday swings.
_TF_WEIGHTS: Dict[str, float] = {
    "1m": 0.5, "5m": 0.75, "15m": 1.0, "30m": 1.0, "45m": 1.0,
    "1h": 1.25, "4h": 1.5, "1d": 1.5, "1w": 1.25, "1M": 1.0,
}

_FX_CODES = frozenset({
    "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SEK", "NOK",
    "DKK", "PLN", "MXN", "CNY", "HKD", "SGD", "ZAR", "TRY", "INR", "BRL",
    "KRW", "CZK", "HUF", "XAU", "XAG", "XPT", "XPD",
})

_METAL_ALIASES: Dict[str, str] = {
    "GOLD": "XAUUSD", "GOLDUSD": "XAUUSD", "XAU": "XAUUSD",
    "SILVER": "XAGUSD", "SILVERUSD": "XAGUSD", "XAG": "XAGUSD",
    "PLATINUM": "XPTUSD", "PLATINUMUSD": "XPTUSD",
    "PALLADIUM": "XPDUSD", "PALLADIUMUSD": "XPDUSD",
}
_INDEX_ALIASES: Dict[str, str] = {
    "US30": "^DJI", "DOW": "^DJI", "DJI": "^DJI", "WS30": "^DJI",
    "US500": "^GSPC", "SPX500": "^GSPC", "SPX": "^GSPC", "SPX500USD": "^GSPC",
    "NAS100": "^NDX", "USTEC": "^NDX", "NDX100": "^NDX", "US100": "^NDX",
    "GER40": "^GDAXI", "DAX40": "^GDAXI", "DAX": "^GDAXI", "DE40": "^GDAXI",
    "UK100": "^FTSE", "FTSE100": "^FTSE",
    "JP225": "^N225", "JPN225": "^N225", "NIKKEI": "^N225",
    "HK50": "^HSI", "AUS200": "^AXJO",
}


def normalize_symbol(raw: Any) -> str:
    """Normalize broker/page spellings into the app's chart symbol.

    Handles exchange prefixes (``FX:XAUUSD``), metal/index aliases (``GOLD``),
    FX separators (``XAU/USD``), broker suffixes (``XAUUSDm``, ``EURUSD.pro``)
    and compact crypto pairs (``BTCUSDT`` -> ``BTC/USDT``).  Raises ValueError
    for anything that is not a valid chart symbol.
    """
    s = str(raw or "").strip().upper()
    if not s:
        raise ValueError("Symbol is required")
    # Strip a venue prefix such as OANDA:XAUUSD / FX:EURUSD / NASDAQ:AAPL.
    if ":" in s:
        s = s.rsplit(":", 1)[-1].strip()
    s = s.replace(" ", "").replace("\t", "")
    if not s:
        raise ValueError("Symbol is required")
    if s in _METAL_ALIASES:
        return _METAL_ALIASES[s]
    if s in _INDEX_ALIASES:
        return _INDEX_ALIASES[s]

    # Broker suffixes on OTC pairs: XAUUSDm, EURUSD.pro, GBPUSD_raw, ...
    head = s.split(".", 1)[0].split("_", 1)[0].split("-", 1)[0]
    if head.endswith("=X"):
        head = head[:-2]
    compact = head.replace("/", "")
    if (
        len(compact) > 6
        and compact.isalpha()
        and compact[:3] in _FX_CODES
        and compact[3:6] in _FX_CODES
    ):
        return compact[:6]
    if (
        len(compact) == 6
        and compact.isalpha()
        and compact[:3] in _FX_CODES
        and compact[3:6] in _FX_CODES
    ):
        return compact

    # Compact crypto pairs used by exchanges/brokers (BTCUSDT, ETHUSD, ...).
    for suffix in ("USDT", "USDC", "USD"):
        if head.endswith(suffix):
            base = head[: -len(suffix)]
            if base in CRYPTO_BASES:
                return f"{base}/USDT"

    # Preserve explicit crypto pairs like BTC/USDT, and other valid symbols
    # (stocks, ETFs, ^indices, =F futures).
    candidate = head if "/" in s else s.split(".", 1)[0]
    return chart_data.validate_symbol(candidate)


def _clean_timeframes(raw: Optional[str], focus: str) -> List[str]:
    wanted: List[str] = []
    if raw:
        for part in str(raw).split(","):
            iv = part.strip()
            if iv in ALLOWED_TIMEFRAMES and iv not in wanted:
                wanted.append(iv)
    if not wanted:
        wanted = list(DEFAULT_TIMEFRAMES)
    if focus in ALLOWED_TIMEFRAMES and focus not in wanted:
        wanted.append(focus)
    ordered = [iv for iv in ALLOWED_TIMEFRAMES if iv in wanted]
    if len(ordered) > MAX_TIMEFRAMES:
        keep = {focus} if focus in ordered else set()
        for iv in ordered:
            if len(keep) >= MAX_TIMEFRAMES:
                break
            keep.add(iv)
        ordered = [iv for iv in ALLOWED_TIMEFRAMES if iv in keep]
    return ordered


def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _round(value: Any, digits: int = 4) -> Optional[float]:
    num = _num(value)
    return round(num, digits) if num is not None else None


async def _load_timeframe(
    symbol: str,
    interval: str,
    source: str,
    horizon: int,
) -> Tuple[str, Optional[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Load bars and run the ensemble + high-conviction filter for one timeframe."""
    try:
        payload = await chart_data.get_chart_ohlcv(symbol, interval, FRAME_BARS, source=source)
    except Exception:
        return interval, None, [], None
    bars = payload.get("bars") or []
    try:
        edge = edge_engine.analyze_bars(symbol, interval, bars, horizon=horizon, meta=payload)
    except Exception:
        edge = None
    return interval, payload, bars, edge


def _timeframe_summary(
    interval: str,
    payload: Optional[Dict[str, Any]],
    bars: List[Dict[str, Any]],
    edge: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if payload is None or not bars:
        return {
            "interval": interval,
            "available": False,
            "error": "data_unavailable",
            "action": "HOLD",
            "score": 0.0,
            "confidence": 0.0,
            "note": "No chart history could be loaded for this timeframe.",
        }
    raw = (edge or {}).get("raw") or {}
    hc = (edge or {}).get("high_conviction") or {}
    indicators = (edge or {}).get("indicators") or {}
    historical = (edge or {}).get("historical") or {}
    hc_hist = historical.get("high_conviction") or {}
    htf = indicators.get("higher_timeframes") or []
    source = str(payload.get("source") or "unknown")
    live = bool(payload.get("live")) and source in chart_data.LIVE_SOURCES
    last_close = _num(bars[-1].get("close")) if bars else None
    summary: Dict[str, Any] = {
        "interval": interval,
        "available": True,
        "bars": len(bars),
        "as_of": (edge or {}).get("as_of"),
        "price": _round((edge or {}).get("price") or last_close, 6),
        "action": str(raw.get("action") or "HOLD"),
        "score": _round(raw.get("score") or 0.0, 4) or 0.0,
        "confidence": _round(raw.get("confidence") or 0.0, 4) or 0.0,
        "high_conviction": {
            "action": str(hc.get("action") or "HOLD"),
            "passed": bool(hc.get("passed")),
            "checks_passed": int(hc.get("checks_passed") or 0),
            "checks_total": int(hc.get("checks_total") or 0),
            "checks": hc.get("checks") or [],
        },
        "indicators": {
            "rsi": _round(indicators.get("rsi"), 2),
            "adx": _round(indicators.get("adx"), 2),
            "atr": _round(indicators.get("atr"), 6),
            "atr_pct": _round(indicators.get("atr_pct"), 3),
            "higher_timeframes": htf,
        },
        "historical": {
            "signals": int(hc_hist.get("signals") or 0),
            "hits": int(hc_hist.get("hits") or 0),
            "hit_rate": hc_hist.get("hit_rate"),
            "low_sample": bool(hc_hist.get("low_sample", True)),
            "horizon_bars": int(historical.get("horizon_bars") or 0),
            "bars_tested": int(historical.get("bars_tested") or 0),
        },
        "insufficient_history": bool((edge or {}).get("insufficient_history")),
        "source": source,
        "live": live,
        "delayed": bool(payload.get("delayed")),
        "stale": bool(payload.get("stale")),
    }
    if not edge:
        summary["note"] = "Analysis engine could not evaluate this timeframe."
    return summary


def _consensus(frames: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Weighted multi-timeframe vote with an explicit agreement measure."""
    available = {iv: f for iv, f in frames.items() if f.get("available")}
    total_weight = sum(_TF_WEIGHTS.get(iv, 1.0) for iv in available)
    buy = sum(1 for f in available.values() if f.get("action") == "BUY")
    sell = sum(1 for f in available.values() if f.get("action") == "SELL")
    hold = sum(1 for f in available.values() if f.get("action") == "HOLD")
    hc_passed = sum(1 for f in available.values() if (f.get("high_conviction") or {}).get("passed"))
    hc_buy = sum(
        1 for f in available.values()
        if (f.get("high_conviction") or {}).get("passed") and (f.get("high_conviction") or {}).get("action") == "BUY"
    )
    hc_sell = sum(
        1 for f in available.values()
        if (f.get("high_conviction") or {}).get("passed") and (f.get("high_conviction") or {}).get("action") == "SELL"
    )
    if total_weight <= 0:
        return {
            "action": "HOLD", "bias": "neutral", "direction": "neutral",
            "score": 0.0, "confidence": 0.0, "agreement": 0.0, "label": "No data",
            "summary": "No timeframe could be analysed right now.",
            "timeframes": {"buy": 0, "sell": 0, "hold": 0, "total": 0},
            "high_conviction": {"buy": 0, "sell": 0, "passed": 0, "total": 0},
        }

    weighted_score = sum(
        _TF_WEIGHTS.get(iv, 1.0) * _num(f.get("score")) for iv, f in available.items()
        if _num(f.get("score")) is not None
    ) / total_weight
    weighted_conf = sum(
        _TF_WEIGHTS.get(iv, 1.0) * (_num(f.get("confidence")) or 0.0)
        for iv, f in available.items()
    ) / total_weight
    vote_score = (buy - sell) / max(1, len(available))
    # Blend the continuous ensemble score with the discrete timeframe vote.
    score = max(-1.0, min(1.0, 0.6 * weighted_score + 0.4 * vote_score))
    direction_sign = 1 if score > 0 else -1 if score < 0 else 0
    aligned_weight = sum(
        _TF_WEIGHTS.get(iv, 1.0) for iv, f in available.items()
        if direction_sign and (1 if (_num(f.get("score")) or 0.0) > 0 else -1 if (_num(f.get("score")) or 0.0) < 0 else 0) == direction_sign
    )
    agreement = aligned_weight / total_weight if direction_sign else 0.0
    action = "BUY" if score > 0.12 else "SELL" if score < -0.12 else "HOLD"
    if buy + sell == 0 or (action == "BUY" and buy == 0) or (action == "SELL" and sell == 0):
        action = "HOLD"
    # Confidence rewards both ensemble confidence and cross-timeframe agreement.
    confidence = min(0.95, weighted_conf * (0.55 + 0.45 * agreement)) if action != "HOLD" else min(0.5, weighted_conf * agreement)
    direction = "bullish" if action == "BUY" else "bearish" if action == "SELL" else "neutral"
    bias = "long" if action == "BUY" else "short" if action == "SELL" else "neutral"
    label = (
        "Bullish lean" if action == "BUY"
        else "Bearish lean" if action == "SELL"
        else "Neutral / wait"
    )
    tf_bits = []
    for iv in ALLOWED_TIMEFRAMES:
        if iv in available:
            tf_bits.append(f"{iv} {available[iv].get('action', 'HOLD')}")
    summary = (
        f"{label}: {buy} buy / {sell} sell / {hold} hold across {len(available)} timeframes "
        f"({', '.join(tf_bits)}). Agreement {agreement * 100:.0f}%, weighted score {score:+.2f}. "
        f"Strict high-conviction filter passed on {hc_passed}/{len(available)} timeframes."
    )
    return {
        "action": action,
        "bias": bias,
        "direction": direction,
        "score": round(score, 4),
        "confidence": round(max(0.0, confidence), 4),
        "agreement": round(agreement, 4),
        "weighted_score": round(weighted_score, 4),
        "weighted_confidence": round(weighted_conf, 4),
        "label": label,
        "summary": summary,
        "timeframes": {"buy": buy, "sell": sell, "hold": hold, "total": len(available)},
        "high_conviction": {"buy": hc_buy, "sell": hc_sell, "passed": hc_passed, "total": len(available)},
    }


def _live_block(
    symbol: str,
    source: str,
    quote: Optional[Dict[str, Any]],
    tick: Optional[Dict[str, Any]],
    fallback_price: Optional[float],
) -> Dict[str, Any]:
    """Price/freshness summary from the live tick store + quote overlay."""
    now = int(time.time())
    if quote:
        price = _num(quote.get("price"))
        updated_at = int(quote.get("updated_at") or now)
        tick_source = str(quote.get("tick_source") or quote.get("source") or "unknown")
        tick_ts = int(quote.get("tick_at") or 0) or None
        live = bool(quote.get("live"))
        delayed = bool(quote.get("delayed"))
        stale = bool(quote.get("stale"))
        market_closed = bool(quote.get("market_closed"))
        # The quote row is fetched at request start while timeframe/news loads
        # can take a few seconds. If the live tick store has a newer print for
        # this preferred source, report that fresher price/age at response time.
        store_ts = int((tick or {}).get("ts") or 0)
        store_price = _num((tick or {}).get("price"))
        if tick and store_ts and store_price is not None and store_ts > (tick_ts or 0):
            price = store_price
            tick_ts = store_ts
            updated_at = store_ts
            tick_source = str(tick.get("source") or tick_source)
            live = True
            stale = False
    else:
        price = _num((tick or {}).get("price")) if tick else None
        updated_at = int((tick or {}).get("ts") or now)
        tick_source = str((tick or {}).get("source") or "unknown")
        tick_ts = int((tick or {}).get("ts") or 0) or None
        live = tick is not None
        delayed = False
        stale = False
        market_closed = False
    tick_age = max(0, now - tick_ts) if tick_ts else None
    quote_age = max(0, now - updated_at) if updated_at else None
    fresh = bool(tick_age is not None and tick_age <= FRESH_TICK_SECONDS and not market_closed and live)
    if market_closed:
        status = "closed"
    elif fresh:
        status = "live"
    elif delayed:
        status = "delayed"
    elif tick_age is not None and tick_age <= 120 and live:
        status = "recent"
    else:
        status = "stale"
    if price is None:
        price = _num((tick or {}).get("price")) if tick else None
    if price is None:
        price = _num(fallback_price)
    bid = _num((tick or {}).get("bid")) if fresh else None
    ask = _num((tick or {}).get("ask")) if fresh else None
    return {
        "price": round(price, 6) if price is not None else None,
        "bid": round(bid, 6) if bid is not None else None,
        "ask": round(ask, 6) if ask is not None else None,
        "change": round(_num(quote.get("change")) or 0.0, 6) if quote else None,
        "change_pct": round(_num(quote.get("change_pct")) or 0.0, 4) if quote else None,
        "prev_close": round(_num(quote.get("prev_close")), 6) if quote and _num(quote.get("prev_close")) is not None else None,
        "source": tick_source,
        "quote_source": (quote or {}).get("source"),
        "tick_source": tick_source,
        "live": bool(live),
        "delayed": bool(delayed),
        "stale": bool(stale),
        "market_closed": bool(market_closed),
        "fresh": fresh,
        "status": status,
        "updated_at": updated_at,
        "tick_at": tick_ts,
        "tick_age_seconds": tick_age,
        "age_seconds": quote_age,
        "currency": (quote or {}).get("currency"),
        "precision": int((quote or {}).get("precision") or 2),
        "source_preference": source,
    }


def _trim_news(news: Any) -> Dict[str, Any]:
    if not isinstance(news, dict):
        return {"available": False, "status": "error", "headlines": []}
    heads = []
    for row in (news.get("headlines") or [])[:5]:
        if not isinstance(row, dict):
            continue
        heads.append({
            "headline": str(row.get("headline") or "")[:200],
            "source": str(row.get("source") or "")[:60],
            "datetime": row.get("datetime"),
            "url": row.get("url"),
            "label": row.get("label"),
            "compound": _round(row.get("compound"), 3),
        })
    return {
        "available": bool(news.get("available")),
        "status": news.get("status"),
        "sentiment": news.get("sentiment", "neutral"),
        "score": _round(news.get("score"), 3) or 0.0,
        "count": int(news.get("count") or len(heads)),
        "headlines": heads,
        "as_of": news.get("as_of"),
        "note": news.get("note"),
    }


def _trim_macro(macro: Any) -> Dict[str, Any]:
    if not isinstance(macro, dict):
        return {"available": False, "status": "error", "stance": "neutral", "score": 0.0}
    return {
        "available": bool(macro.get("available")),
        "status": macro.get("status"),
        "stance": macro.get("stance", "neutral"),
        "score": _round(macro.get("score"), 3) or 0.0,
        "drivers": [str(d)[:140] for d in (macro.get("drivers") or [])[:4]],
        "as_of": macro.get("as_of"),
        "note": macro.get("note"),
    }


def _trim_calendar(ff: Any) -> Dict[str, Any]:
    if not isinstance(ff, dict):
        return {"available": False, "status": "error", "events": [], "risk_note": None}
    events = []
    for ev in (ff.get("events") or [])[:5]:
        if not isinstance(ev, dict):
            continue
        events.append({
            "title": str(ev.get("title") or "")[:120],
            "currency": ev.get("currency"),
            "date": ev.get("date"),
            "impact": ev.get("impact"),
            "minutes_until": ev.get("minutes_until"),
        })
    return {
        "available": bool(ff.get("available")),
        "status": ff.get("status"),
        "currencies": ff.get("currencies") or [],
        "events": events,
        "risk_note": ff.get("risk_note"),
        "as_of": ff.get("as_of"),
        "note": ff.get("note"),
    }


def _insights(
    symbol: str,
    live: Dict[str, Any],
    consensus: Dict[str, Any],
    frames: Dict[str, Dict[str, Any]],
    focus: str,
    levels: Optional[Dict[str, Any]],
    context: Dict[str, Any],
    precision: int,
) -> List[str]:
    """Plain-language, data-grounded bullets for the floating panel."""
    out: List[str] = []
    price = live.get("price")
    fmt = lambda x: f"{x:,.{precision}f}" if isinstance(x, (int, float)) else "n/a"
    if price is not None:
        src = live.get("source") or "feed"
        age = live.get("tick_age_seconds")
        state = "live" if live.get("fresh") else live.get("status", "delayed")
        if age is not None and state in ("live", "recent"):
            out.append(
                f"Independent price {fmt(price)} ({src}, tick {age}s old, {state}) — "
                "from OmniTrader's own feed, not the host page."
            )
        elif live.get("market_closed"):
            out.append(f"Market closed — last price {fmt(price)} ({src}).")
        else:
            out.append(f"Price {fmt(price)} via {src} ({state}); treat intraday reads with caution.")
        if live.get("bid") is not None and live.get("ask") is not None:
            out.append(f"Live BBO {fmt(live['bid'])} / {fmt(live['ask'])} (mid {fmt(price)}).")

    out.append(consensus.get("summary") or "No consensus available.")
    focus_frame = frames.get(focus) or {}
    if focus_frame.get("available"):
        ind = focus_frame.get("indicators") or {}
        rsi, adx = ind.get("rsi"), ind.get("adx")
        if rsi is not None:
            zone = (
                "overbought" if rsi >= 70 else "oversold" if rsi <= 30
                else "strong" if rsi >= 55 else "weak" if rsi <= 45 else "neutral"
            )
            adx_txt = f", ADX {adx:.1f} ({'trending' if adx and adx >= 20 else 'choppy'})" if adx is not None else ""
            out.append(f"{focus} RSI {rsi:.1f} ({zone}){adx_txt}.")
        hist = focus_frame.get("historical") or {}
        if hist.get("signals"):
            rate = hist.get("hit_rate")
            if rate is not None:
                caveat = " — small sample, weak evidence" if hist.get("low_sample") else ""
                horizon_bars = hist.get("horizon_bars")
                unit = "hits" if horizon_bars == 1 else f"{horizon_bars}-bar hits"
                out.append(
                    f"Strict filter on {focus}: {hist.get('hits')}/{hist.get('signals')} historical "
                    f"{unit} ({rate * 100:.0f}%) over {hist.get('bars_tested', 0)} bars{caveat}. "
                    "Past frequency, not a guarantee."
                )
        else:
            out.append(
                f"Strict high-conviction filter has no qualifying setups on {focus} history yet — "
                "the lean above is the raw ensemble only."
            )

    if levels:
        sup = (levels.get("supports") or [None])[0]
        res = (levels.get("resistances") or [None])[0]
        bits = []
        if sup:
            bits.append(f"support {fmt(sup['price'])} ({sup['kind']})")
        if res:
            bits.append(f"resistance {fmt(res['price'])} ({res['kind']})")
        if bits:
            out.append("Nearest " + " · ".join(bits) + f". ATR {fmt(levels.get('atr'))}.")
    news = context.get("news") or {}
    if news.get("available") and news.get("count"):
        out.append(
            f"News sentiment {news.get('sentiment')} ({news.get('score', 0):+.2f}) across "
            f"{news.get('count')} recent headlines — noisy, context only."
        )
    macro = context.get("macro") or {}
    if macro.get("available") and abs(macro.get("score") or 0) >= 0.15:
        out.append(f"Cross-asset macro tape: {macro.get('stance')} ({macro.get('score'):+.2f}), context only.")
    cal = context.get("forex_factory") or {}
    if cal.get("risk_note"):
        out.append(str(cal["risk_note"]))
    return out


async def analyze(
    raw_symbol: str,
    interval: str = "15m",
    *,
    timeframes: Optional[str] = None,
    source: str = "auto",
    horizon: int = 5,
    include_news: bool = True,
) -> Dict[str, Any]:
    """Run the multi-timeframe analyzer for ``raw_symbol`` (read-only)."""
    symbol = normalize_symbol(raw_symbol)
    focus = str(interval or "15m").strip()
    if focus not in ALLOWED_TIMEFRAMES:
        raise ValueError("Unsupported interval. Use one of: " + ", ".join(ALLOWED_TIMEFRAMES))
    horizon = max(1, min(MAX_HORIZON, int(horizon or 5)))
    source_pref = chart_data._normalize_source_choice(source)
    info = chart_data.describe(symbol)
    asset_class = str(info.get("asset_class") or "stock")
    precision = int(info.get("precision") or 2)
    tfs = _clean_timeframes(timeframes, focus)

    # Kick off the independent loads together: quote overlay, per-timeframe
    # series/analysis and (optionally) the context feeds.
    quote_task = asyncio.create_task(chart_data.get_quotes([symbol], source=source_pref))
    frame_tasks = [asyncio.create_task(_load_timeframe(symbol, iv, source_pref, horizon)) for iv in tfs]
    if include_news:
        news_task = asyncio.create_task(news_context.get_news_brief(symbol, asset_class))
        macro_task = asyncio.create_task(news_context.get_macro_tape(symbol, asset_class))
        cal_task = asyncio.create_task(news_context.get_forex_factory_calendar(symbol, asset_class))
    else:
        news_task = macro_task = cal_task = None

    try:
        quote_rows = await quote_task
    except Exception:
        quote_rows = []
    quote = quote_rows[0] if quote_rows else None

    frames: Dict[str, Dict[str, Any]] = {}
    focus_bars: List[Dict[str, Any]] = []
    focus_payload: Optional[Dict[str, Any]] = None
    for task, iv in zip(frame_tasks, tfs):
        try:
            _, payload, bars, edge = await task
        except Exception:
            payload, bars, edge = None, [], None
        frames[iv] = _timeframe_summary(iv, payload, bars, edge)
        if iv == focus:
            focus_bars, focus_payload = bars, payload

    if include_news:
        try:
            news = await news_task
        except Exception:
            news = None
        try:
            macro = await macro_task
        except Exception:
            macro = None
        try:
            ff = await cal_task
        except Exception:
            ff = None
    else:
        news = macro = ff = None
    context = {
        "news": _trim_news(news),
        "macro": _trim_macro(macro),
        "forex_factory": _trim_calendar(ff),
    }

    consensus = _consensus(frames)
    tick = None
    try:
        tick = live_feed.get_tick_for_source(symbol, source_pref)
    except Exception:
        tick = None
    live = _live_block(symbol, source_pref, quote, tick, frames.get(focus, {}).get("price"))

    # Structure levels + illustrative levels on the focus timeframe, anchored
    # to the freshest live price when one exists.
    levels: Optional[Dict[str, Any]] = None
    paper_plan: Optional[Dict[str, Any]] = None
    anchor_price = _num(live.get("price")) or _num(frames.get(focus, {}).get("price"))
    if focus_bars and anchor_price and anchor_price > 0:
        try:
            levels = trade_plan.build_levels(focus_bars, info, anchor_price)
            raw_plan = trade_plan.build_plan(focus_bars, levels, info, anchor_price, 100_000.0, 1.0)
            paper_plan = {
                "bias": raw_plan.get("bias"),
                "entry": raw_plan.get("entry"),
                "stop": raw_plan.get("stop"),
                "tp1": raw_plan.get("tp1"),
                "tp2": raw_plan.get("tp2"),
                "risk_reward": raw_plan.get("risk_reward"),
                "risk_per_unit": raw_plan.get("risk_per_unit"),
                "atr": raw_plan.get("atr"),
                "stop_pct": raw_plan.get("stop_pct"),
                "tp1_pct": raw_plan.get("tp1_pct"),
                "basis": "structure + ATR levels (illustrative, not a prediction or order)",
                "paper_only": True,
            }
        except Exception:
            levels, paper_plan = None, None

    insights = _insights(symbol, live, consensus, frames, focus, levels, context, precision)
    focus_ind = (frames.get(focus) or {}).get("indicators") or {}
    rsi_val = focus_ind.get("rsi")
    rsi_note = None
    if rsi_val is not None:
        rsi_note = "overbought" if rsi_val >= 70 else "oversold" if rsi_val <= 30 else "neutral"
    adx_val = focus_ind.get("adx")
    adx_note = None if adx_val is None else ("trending" if adx_val >= 20 else "choppy")
    # `bar` is a signed -1..1 value for bar-style display; RSI/ADX use their
    # own bounded scales so they carry a null bar and a plain value + note.
    factors = [
        {"label": "Multi-timeframe trend", "value": consensus.get("score"), "bar": consensus.get("score"), "direction": consensus.get("direction")},
        {"label": f"{focus} RSI", "value": rsi_val, "bar": None, "direction": rsi_note or "neutral"},
        {"label": f"{focus} ADX", "value": adx_val, "bar": None, "direction": adx_note or "neutral"},
        {"label": "News sentiment", "value": context["news"].get("score"), "bar": context["news"].get("score"), "direction": context["news"].get("sentiment", "neutral")},
        {"label": "Macro tape", "value": context["macro"].get("score"), "bar": context["macro"].get("score"), "direction": context["macro"].get("stance", "neutral")},
    ]

    available_frames = [f for f in frames.values() if f.get("available")]
    sources = sorted({str(f.get("source")) for f in available_frames if f.get("source")})
    notes: List[str] = []
    if any(str(f.get("source") or "").startswith("synthetic") for f in available_frames):
        notes.append("Some timeframes returned synthetic/offline bars — those leans are not live market data.")
    if any(f.get("insufficient_history") for f in available_frames):
        notes.append("At least one timeframe has insufficient history for the strict filter.")
    if live.get("delayed") or live.get("stale"):
        notes.append("The live quote is currently flagged delayed/stale; check the live data settings.")
    if not available_frames:
        notes.append("No timeframe data was available; try again shortly or check the backend connection.")

    return {
        "symbol": symbol,
        "requested_symbol": str(raw_symbol or "").strip(),
        "name": info.get("name") or symbol,
        "asset_class": asset_class,
        "category": info.get("category"),
        "currency": info.get("currency") or "USD",
        "precision": precision,
        "exchange": focus_payload.get("exchange") if focus_payload else info.get("exchange"),
        "interval": focus,
        "timeframes_requested": tfs,
        "horizon_bars": horizon,
        "as_of": datetime.now(timezone.utc).isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "paper_only": True,
        "not_investment_advice": True,
        "disclaimer": DISCLAIMER,
        "live": live,
        "signal": consensus,
        "timeframes": frames,
        "levels": levels,
        "paper_plan": paper_plan,
        "context": context,
        "factors": factors,
        "insights": insights,
        "sources": {
            "price": live.get("source"),
            "chart_sources": sources,
            "source_preference": source_pref,
        },
        "notes": notes,
    }
