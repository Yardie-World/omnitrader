"""Host-page feed analysis for the floating browser extension.

The overlay must analyze the **host chart page's own** live feed (the feed
the page received over its WebSocket / fetch / XHR connections or displays
in its DOM), labelled honestly as host-page data.  This module validates a
bounded snapshot captured by the extension and runs the same probabilistic
engines as the app (``edge_engine`` + ``trade_plan``) on the host's bars and
quote.

It never falls back to OmniTrader's backend market data.  When the snapshot
contains no usable host quote or host bars, ``ValueError`` is raised with a
clear "Host feed missing" message and the API returns HTTP 422.

Read-only and paper-only: nothing here can place an order or promise profit.
"""
from __future__ import annotations

import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from app.services import ai_analyzer, chart_data, edge_engine, trade_plan

MAX_RAW_BARS_PER_TF = 2000
MAX_BARS_PER_TF = 1000
MAX_CAPTURE_BYTES = 1_500_000
MIN_TS = 946_684_800  # 2000-01-01T00:00:00Z
MAX_FUTURE_SKEW = 300  # seconds of clock skew tolerated on bar timestamps
_FRESH_SECONDS = 15
_RECENT_SECONDS = 120

_TF_SECONDS: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "45m": 2700,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
    "1w": 604800,
    "1M": 2592000,
}

_TF_ALIASES = {
    "1": "1m", "1m": "1m", "m1": "1m", "1min": "1m",
    "5": "5m", "5m": "5m", "m5": "5m", "5min": "5m",
    "15": "15m", "15m": "15m", "m15": "15m", "15min": "15m",
    "30": "30m", "30m": "30m", "m30": "30m", "30min": "30m",
    "45": "45m", "45m": "45m", "m45": "45m", "45min": "45m",
    "60": "1h", "1h": "1h", "h1": "1h", "60m": "1h", "60min": "1h",
    "240": "4h", "4h": "4h", "h4": "4h", "240m": "4h",
    "1d": "1d", "d": "1d", "d1": "1d", "1day": "1d",
    "1w": "1w", "w": "1w", "w1": "1w", "1week": "1w",
    "1month": "1M", "mn": "1M", "mn1": "1M",
}

_VIA_ALLOWED = frozenset({"websocket", "fetch", "xhr", "dom", "page", "unknown"})
_ADAPTER_ALLOWED = frozenset({
    "tradingview", "hfm", "exness", "mt5", "omnitrader", "heatcharting", "generic",
})


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _pos(value: Any, upper: float = 1e12) -> Optional[float]:
    out = _num(value)
    if out is None or out <= 0 or out > upper:
        return None
    return out


def _nonneg(value: Any, upper: float = 1e15) -> Optional[float]:
    out = _num(value)
    if out is None or out < 0 or out > upper:
        return None
    return out


def _finite_abs(value: Any, upper: float = 1e12) -> Optional[float]:
    out = _num(value)
    if out is None or abs(out) > upper:
        return None
    return out


def _parse_epoch(value: Any) -> Optional[int]:
    """Parse an epoch timestamp (seconds, or milliseconds if clearly ms)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return _parse_epoch(float(text))
        except ValueError:
            pass
        try:
            iso = text.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        value = dt.timestamp()
    if not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    if f > 1e11:  # milliseconds
        f = f / 1000.0
    return int(f)


def _clean_text(value: Any, max_len: int = 80) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch for ch in value if ch >= " " and ch not in "<>")
    return " ".join(cleaned.split())[:max_len]


def _clean_via(value: Any, default: str = "unknown") -> str:
    text = _clean_text(value, 24).lower()
    return text if text in _VIA_ALLOWED else default


def _clean_host(value: Any) -> str:
    text = _clean_text(value, 120).lower()
    if not text or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789.-:" for ch in text):
        return ""
    return text


def _clean_page_url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parts = urlsplit(value.strip()[:500])
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    path = parts.path or "/"
    return (parts.scheme + "://" + parts.netloc + path)[:300]


def _normalize_tf(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text in ("M", "1M", "MN", "MN1"):
        return "1M"
    if text in ("m", "1m", "M1"):
        return "1m"
    return _TF_ALIASES.get(text.lower())


def _parse_timeframes_arg(raw: Any) -> List[str]:
    out: List[str] = []
    if isinstance(raw, str):
        parts = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        parts = [p for p in raw if isinstance(p, str)]
    else:
        return out
    for part in parts:
        tf = _normalize_tf(part)
        if tf in ai_analyzer.ALLOWED_TIMEFRAMES and tf not in out:
            out.append(tf)
    return out


def _parse_quote(raw: Any, now: int) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    price = _pos(raw.get("price"))
    bid = _pos(raw.get("bid"))
    ask = _pos(raw.get("ask"))
    if bid is not None and ask is not None and ask < bid:
        bid = ask = None
    if price is None and bid is not None and ask is not None:
        price = (bid + ask) / 2.0
    if price is None:
        return None
    prev_close = _pos(raw.get("prev_close"))
    change = _finite_abs(raw.get("change"))
    change_pct = _finite_abs(raw.get("change_pct"), upper=1e6)
    if change is None and prev_close is not None:
        change = price - prev_close
    if change_pct is None and prev_close is not None and change is not None:
        change_pct = change / prev_close * 100.0
    updated_raw = _parse_epoch(raw.get("updated_at"))
    if updated_raw is None or updated_raw > now + MAX_FUTURE_SKEW or updated_raw < MIN_TS:
        updated = None
    else:
        updated = updated_raw
    ts = _parse_epoch(raw.get("ts"))
    if ts is not None and (ts > now + MAX_FUTURE_SKEW or ts < MIN_TS):
        ts = None
    via = _clean_via(raw.get("via"), "unknown")
    source_text = _clean_text(raw.get("source_text"), 80)
    return {
        "price": price,
        "bid": bid,
        "ask": ask,
        "open": _pos(raw.get("open")),
        "high": _pos(raw.get("high")),
        "low": _pos(raw.get("low")),
        "prev_close": prev_close,
        "change": change,
        "change_pct": change_pct,
        "volume": _nonneg(raw.get("volume")),
        "updated_at": updated,
        "ts": ts,
        "via": via,
        "source_text": source_text,
        "derived_mid": _pos(raw.get("price")) is None,
    }


def _parse_ts_value(raw: Any) -> Optional[int]:
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        # Date-only strings are calendar days (UTC midnight).
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            try:
                d = date.fromisoformat(text)
            except ValueError:
                return None
            return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
        try:
            return _parse_epoch(float(text))
        except ValueError:
            return _parse_epoch(text)
    return _parse_epoch(raw)


def _validate_bars(raw_bars: Any, now: int, tf: str) -> List[Dict[str, Any]]:
    if not isinstance(raw_bars, list):
        raise ValueError(f"Host bars for {tf} must be a list.")
    if len(raw_bars) > MAX_RAW_BARS_PER_TF:
        raise ValueError(
            f"Host snapshot has too many bars for {tf} (max {MAX_RAW_BARS_PER_TF})."
        )
    out: List[Dict[str, Any]] = []
    prev_ts: Optional[int] = None
    for idx, row in enumerate(raw_bars):
        if isinstance(row, dict):
            ts_raw = row.get("time", row.get("ts", row.get("t")))
            o_raw = row.get("open", row.get("o"))
            h_raw = row.get("high", row.get("h"))
            l_raw = row.get("low", row.get("l"))
            c_raw = row.get("close", row.get("c"))
            v_raw = row.get("volume", row.get("v", 0.0))
        elif isinstance(row, (list, tuple)) and 5 <= len(row) <= 6:
            ts_raw, o_raw, h_raw, l_raw, c_raw = row[:5]
            v_raw = row[5] if len(row) > 5 else 0.0
        else:
            raise ValueError(f"Host bar #{idx} for {tf} is not an OHLCV row.")
        ts = _parse_ts_value(ts_raw)
        if ts is None or ts < MIN_TS or ts > now + MAX_FUTURE_SKEW:
            raise ValueError(f"Host bar #{idx} for {tf} has an invalid timestamp.")
        o, h, l, c = _pos(o_raw), _pos(h_raw), _pos(l_raw), _pos(c_raw)
        if o is None or h is None or l is None or c is None:
            raise ValueError(f"Host bar #{idx} for {tf} has invalid OHLC values.")
        tol = max(1e-9, abs(c) * 1e-9)
        if h + tol < max(o, c, l) or l - tol > min(o, c, h):
            raise ValueError(f"Host bar #{idx} for {tf} has inconsistent high/low values.")
        if v_raw is None or (isinstance(v_raw, str) and not v_raw.strip()):
            volume = 0.0
        else:
            volume = _num(v_raw)
            if volume is None or volume < 0 or volume > 1e15:
                raise ValueError(f"Host bar #{idx} for {tf} has an invalid volume.")
        if prev_ts is not None and ts <= prev_ts:
            raise ValueError(f"Host bars for {tf} must be in strictly increasing time order.")
        prev_ts = ts
        out.append({
            "time": ts,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": volume,
        })
    if len(out) > MAX_BARS_PER_TF:
        out = out[-MAX_BARS_PER_TF:]
    return out


def _parse_snapshot_timeframes(snapshot: Dict[str, Any], now: int) -> Dict[str, Dict[str, Any]]:
    raw = snapshot.get("timeframes")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Host snapshot timeframes must be an object.")
    out: Dict[str, Dict[str, Any]] = {}
    seen: set[str] = set()
    if len(raw) > 32:
        raise ValueError("Host snapshot has too many timeframe entries.")
    for raw_key, raw_series in raw.items():
        if not isinstance(raw_key, str):
            raise ValueError("Host timeframe names must be strings.")
        tf = _normalize_tf(raw_key)
        if tf is None or tf not in ai_analyzer.ALLOWED_TIMEFRAMES:
            raise ValueError(f"Unsupported host timeframe: {_clean_text(raw_key, 16)}")
        if tf in seen:
            raise ValueError(f"Duplicate host timeframe: {tf}")
        seen.add(tf)
        if not isinstance(raw_series, dict):
            raise ValueError(f"Host timeframe {tf} must be an object.")
        raw_bars = raw_series.get("bars")
        if raw_bars is None:
            continue
        bars = _validate_bars(raw_bars, now, tf)
        if not bars:
            continue
        updated_raw = _parse_epoch(raw_series.get("updated_at"))
        if updated_raw is not None and (
            updated_raw > now + MAX_FUTURE_SKEW or updated_raw < MIN_TS
        ):
            updated_raw = None
        out[tf] = {
            "bars": bars,
            "via": _clean_via(raw_series.get("via"), "unknown"),
            "source_text": _clean_text(raw_series.get("source_text"), 80),
            "updated_at": updated_raw,
            "derived_from": None,
            "origin": "host_direct",
        }
    return out


def _aggregate_buckets(
    buckets: Dict[int, Dict[str, Any]], bucket_ts: int, bar: Dict[str, Any]
) -> None:
    cur = buckets.get(bucket_ts)
    if cur is None:
        buckets[bucket_ts] = {
            "time": bucket_ts,
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "volume": bar["volume"],
        }
    else:
        cur["high"] = max(cur["high"], bar["high"])
        cur["low"] = min(cur["low"], bar["low"])
        cur["close"] = bar["close"]
        cur["volume"] += bar["volume"]


def _resample_daily_host(bars: List[Dict[str, Any]], info: Dict[str, Any]) -> List[Dict[str, Any]]:
    buckets: Dict[int, Dict[str, Any]] = {}
    spot_gold = chart_data._is_spot_gold(info)
    for bar in bars:
        ts = int(bar["time"])
        if spot_gold:
            key = chart_data._spot_gold_session_key_open(ts)
            if key is None:
                continue
            bucket_ts = chart_data._spot_gold_session_open_ts(key)
        else:
            bucket_ts = ts - (ts % 86400)
        if bucket_ts is None:
            continue
        _aggregate_buckets(buckets, int(bucket_ts), bar)
    return [buckets[k] for k in sorted(buckets)]


def _resample_weekly_host(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[int, Dict[str, Any]] = {}
    for bar in bars:
        ts = int(bar["time"])
        d = datetime.fromtimestamp(ts, tz=timezone.utc).date()
        monday = d - timedelta(days=d.weekday())
        bucket_ts = int(datetime(monday.year, monday.month, monday.day, tzinfo=timezone.utc).timestamp())
        _aggregate_buckets(buckets, bucket_ts, bar)
    return [buckets[k] for k in sorted(buckets)]


def _derive_timeframe(
    target_tf: str, host_series: Dict[str, Dict[str, Any]], info: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Derive a higher timeframe strictly from finer host-page bars."""
    target_sec = _TF_SECONDS.get(target_tf)
    if not target_sec or target_tf == "1M":
        return None
    candidates: List[Tuple[int, str]] = []
    for src_tf, series in host_series.items():
        src_sec = _TF_SECONDS.get(src_tf)
        if not src_sec or src_sec >= target_sec:
            continue
        if target_sec % src_sec != 0:
            continue
        if len(series["bars"]) < 2:
            continue
        candidates.append((src_sec, src_tf))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    src_tf = candidates[0][1]
    series = host_series[src_tf]
    bars = series["bars"]
    if target_tf == "1d":
        out = _resample_daily_host(bars, info)
    elif target_tf == "1w":
        out = _resample_weekly_host(bars)
    else:
        anchor_fn = None
        if target_tf == "4h" and chart_data._is_spot_gold(info):
            anchor_fn = chart_data._spot_gold_resample_anchor
        out = chart_data.resample_bars(bars, target_sec, anchor_fn=anchor_fn)
    if not out:
        return None
    return {
        "bars": out,
        "via": series["via"],
        "source_text": series["source_text"],
        "updated_at": series["updated_at"],
        "derived_from": src_tf,
        "origin": "host_derived",
    }


def _select_timeframes(
    focus: str,
    requested: List[str],
    host_series: Dict[str, Dict[str, Any]],
) -> List[str]:
    selected: List[str] = []

    def _add(tf: str) -> None:
        if tf in ai_analyzer.ALLOWED_TIMEFRAMES and tf not in selected:
            selected.append(tf)

    _add(focus)
    for tf in requested:
        _add(tf)
    for tf in ai_analyzer.DEFAULT_TIMEFRAMES:
        _add(tf)
    for tf in ai_analyzer.ALLOWED_TIMEFRAMES:
        if tf in host_series:
            _add(tf)
    chosen = set(selected[: ai_analyzer.MAX_TIMEFRAMES])
    chosen.add(focus)
    ordered = [focus] + [
        tf for tf in ai_analyzer.ALLOWED_TIMEFRAMES
        if tf != focus and tf in chosen
    ]
    return ordered[: ai_analyzer.MAX_TIMEFRAMES]


def _unavailable_frame(interval: str, reason: str) -> Dict[str, Any]:
    return {
        "interval": interval,
        "available": False,
        "error": reason,
        "action": "HOLD",
        "score": 0.0,
        "confidence": 0.0,
        "note": (
            "Not provided by the host chart page and not derivable from finer host bars."
            if reason == "not_provided_by_host"
            else "No host chart bars are available for this timeframe."
        ),
        "source": "host_page",
        "live": False,
        "delayed": False,
        "stale": False,
        "origin": "host_missing",
        "derived_from": None,
    }


def _host_live_block(
    symbol: str,
    quote: Optional[Dict[str, Any]],
    host_series: Dict[str, Dict[str, Any]],
    info: Dict[str, Any],
    now: int,
) -> Dict[str, Any]:
    precision = int(info.get("precision") or 2)
    currency = info.get("currency") or "USD"
    price: Optional[float] = None
    bid = ask = None
    open_p = high_p = low_p = prev_close = change = change_pct = volume = None
    updated: Optional[int] = None
    tick_at: Optional[int] = None
    via = "unknown"
    source_text = ""
    price_from = "none"
    if quote:
        price = quote["price"]
        bid, ask = quote.get("bid"), quote.get("ask")
        open_p, high_p, low_p = quote.get("open"), quote.get("high"), quote.get("low")
        prev_close = quote.get("prev_close")
        change, change_pct = quote.get("change"), quote.get("change_pct")
        volume = quote.get("volume")
        updated = quote.get("updated_at")
        tick_at = quote.get("ts") or updated
        via = quote.get("via") or "unknown"
        source_text = quote.get("source_text") or ""
        price_from = "host_quote"
    else:
        # Fall back to the last host bar close (still host-page data).
        best: Optional[Tuple[int, str]] = None
        for tf, series in host_series.items():
            bars = series["bars"]
            if not bars:
                continue
            last_ts = int(bars[-1]["time"])
            if best is None or last_ts > best[0]:
                best = (last_ts, tf)
        if best is not None:
            series = host_series[best[1]]
            bar = series["bars"][-1]
            price = bar["close"]
            volume = bar["volume"]
            updated = series.get("updated_at")
            tick_at = int(bar["time"])
            via = series.get("via") or "unknown"
            source_text = series.get("source_text") or ""
            price_from = "host_bars_last_close"

    age: Optional[int] = None
    if updated is not None:
        age = max(0, now - updated)
    fresh = False
    stale = True
    status = "unknown"
    unverified = False
    if via == "dom" and price_from == "host_quote":
        unverified = True
        if age is not None and age <= _RECENT_SECONDS:
            status = "recent"
            stale = False
        elif age is not None and age > _RECENT_SECONDS:
            status = "stale"
            stale = True
    elif age is not None:
        if age <= _FRESH_SECONDS:
            status = "live"
            fresh = True
            stale = False
        elif age <= _RECENT_SECONDS:
            status = "recent"
            stale = False
        else:
            status = "stale"
            stale = True

    return {
        "price": round(price, 6) if price is not None else None,
        "bid": round(bid, 6) if bid is not None else None,
        "ask": round(ask, 6) if ask is not None else None,
        "derived_mid": bool(quote.get("derived_mid")) if quote else False,
        "open": round(open_p, 6) if open_p is not None else None,
        "high": round(high_p, 6) if high_p is not None else None,
        "low": round(low_p, 6) if low_p is not None else None,
        "change": round(change, 6) if change is not None else None,
        "change_pct": round(change_pct, 4) if change_pct is not None else None,
        "prev_close": round(prev_close, 6) if prev_close is not None else None,
        "volume": round(volume, 6) if volume is not None else None,
        "source": "host_page",
        "host_source": source_text or "Host chart page",
        "quote_source": "host_page",
        "tick_source": "host_page",
        "feed_origin": "host_chart_page",
        "backend_feed_used": False,
        "price_from": price_from,
        "via": via,
        "live": price is not None,
        "fresh": fresh,
        "unverified": unverified,
        "delayed": False,
        "stale": stale,
        "market_closed": False,
        "status": status,
        "updated_at": updated,
        "tick_at": tick_at,
        "tick_age_seconds": age,
        "age_seconds": age,
        "currency": currency,
        "precision": precision,
        "source_preference": "host_page",
    }


def _host_timeframe_summary(
    interval: str,
    payload: Optional[Dict[str, Any]],
    bars: List[Dict[str, Any]],
    edge: Optional[Dict[str, Any]],
    series: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if payload is None or not bars:
        return _unavailable_frame(interval, "no_host_bars")
    summary = ai_analyzer._timeframe_summary(interval, payload, bars, edge)
    summary["source"] = "host_page"
    summary["live"] = True
    summary["delayed"] = False
    summary["stale"] = bool(payload.get("stale"))
    summary["origin"] = (series or {}).get("origin", "host_direct")
    summary["derived_from"] = (series or {}).get("derived_from")
    summary["via"] = (series or {}).get("via", "unknown")
    summary["host_source"] = (series or {}).get("source_text") or "Host chart page"
    summary["feed_origin"] = "host_chart_page"
    return summary


def _host_insights(
    live: Dict[str, Any],
    consensus: Dict[str, Any],
    frames: Dict[str, Dict[str, Any]],
    focus: str,
    levels: Optional[Dict[str, Any]],
    precision: int,
) -> List[str]:
    out: List[str] = []
    price = live.get("price")
    fmt = lambda x: f"{x:,.{precision}f}" if isinstance(x, (int, float)) else "n/a"
    if price is not None:
        src = live.get("host_source") or "host chart page"
        age = live.get("tick_age_seconds")
        age_txt = f", updated {int(age)}s ago" if isinstance(age, (int, float)) else ", update time unknown"
        if live.get("unverified"):
            out.append(
                f"Host page price {fmt(price)} ({src}{age_txt}) — read from the displayed page text; "
                "freshness cannot be verified from an update stream."
            )
        else:
            status = live.get("status", "unknown")
            out.append(
                f"Host page price {fmt(price)} ({src}{age_txt}, {status}) — read from the chart page itself; "
                "OmniTrader's own market feed is not used."
            )
        if live.get("bid") is not None and live.get("ask") is not None:
            basis = "mid used as price" if live.get("derived_mid") else "BBO shown for reference"
            out.append(f"Host page BBO {fmt(live['bid'])} / {fmt(live['ask'])} ({basis}).")
    else:
        out.append("No host-page price was captured from the page.")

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
                    f"{unit} ({rate * 100:.0f}%) over {hist.get('bars_tested', 0)} host bars{caveat}. "
                    "Past frequency, not a guarantee."
                )
        else:
            out.append(
                f"Strict high-conviction filter has no qualifying setups on {focus} host history yet — "
                "the lean above is the raw ensemble only."
            )
    else:
        out.append(
            f"No host bars are available for the focus timeframe {focus}, so no {focus} indicators or levels were computed."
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
            out.append("Nearest " + " · ".join(bits) + f". ATR {fmt(levels.get('atr'))} (host bars).")
    return out


def _snapshot_meta(snapshot: Dict[str, Any], now: int) -> Tuple[str, str, str, int]:
    page_host = _clean_host(snapshot.get("page_host"))
    page_url = _clean_page_url(snapshot.get("page_url"))
    adapter = _clean_text(snapshot.get("adapter"), 32).lower()
    if adapter not in _ADAPTER_ALLOWED:
        adapter = "generic"
    captured = _parse_epoch(snapshot.get("captured_at"))
    if captured is None or captured < MIN_TS:
        captured = now
    return page_host, page_url, adapter, captured


def _display_symbol(snapshot: Dict[str, Any], fallback: str) -> str:
    text = _clean_text(snapshot.get("display_symbol"), 64)
    return text or fallback


def analyze_host_snapshot(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Analyze only the host chart page's captured quote/bars.

    Raises ``ValueError`` with a user-facing message when the snapshot is
    malformed or when the host page exposed no usable quote/bars.  No
    OmniTrader backend market data is ever read here.
    """
    if not isinstance(payload, dict):
        raise ValueError("Host analysis request must be a JSON object.")
    snapshot = payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ValueError("Host feed missing: snapshot object is required.")
    interval_raw = payload.get("interval", "15m")
    focus = _normalize_tf(interval_raw) if isinstance(interval_raw, str) else None
    if focus not in ai_analyzer.ALLOWED_TIMEFRAMES:
        raise ValueError(
            "Unsupported interval. Use one of: " + ", ".join(ai_analyzer.ALLOWED_TIMEFRAMES)
        )
    horizon_raw = payload.get("horizon", 5)
    if isinstance(horizon_raw, bool):
        raise ValueError("horizon must be an integer between 1 and 30.")
    try:
        horizon = int(horizon_raw)
    except (TypeError, ValueError):
        raise ValueError("horizon must be an integer between 1 and 30.")
    if horizon < 1 or horizon > ai_analyzer.MAX_HORIZON:
        raise ValueError("horizon must be an integer between 1 and 30.")
    requested_tfs = _parse_timeframes_arg(payload.get("timeframes"))

    raw_symbol = snapshot.get("symbol")
    if not isinstance(raw_symbol, str) or not raw_symbol.strip():
        raise ValueError("Host snapshot has no symbol.")
    try:
        symbol = ai_analyzer.normalize_symbol(raw_symbol[:40])
    except ValueError:
        raise ValueError("Host snapshot symbol is not valid.")
    info = chart_data.describe(symbol)
    asset_class = str(info.get("asset_class") or "equity")
    precision = int(info.get("precision") or 2)
    currency = info.get("currency") or "USD"
    display_symbol = _display_symbol(snapshot, symbol)
    now = int(time.time())
    page_host, page_url, adapter, captured = _snapshot_meta(snapshot, now)

    quote = _parse_quote(snapshot.get("quote"), now)
    host_series = _parse_snapshot_timeframes(snapshot, now)
    if quote is None and not host_series:
        raise ValueError(
            "Host feed missing: the page snapshot contained no usable live quote or chart bars. "
            "The analyzer will not substitute OmniTrader's own feed."
        )

    selected = _select_timeframes(focus, requested_tfs, host_series)
    live = _host_live_block(symbol, quote, host_series, info, now)
    stale = bool(live.get("stale"))

    resolved: Dict[str, Optional[Dict[str, Any]]] = {}
    for tf in selected:
        if tf in host_series:
            resolved[tf] = host_series[tf]
        else:
            derived = _derive_timeframe(tf, host_series, info)
            resolved[tf] = derived

    frames: Dict[str, Dict[str, Any]] = {}
    focus_bars: List[Dict[str, Any]] = []
    focus_payload: Optional[Dict[str, Any]] = None
    host_feed_tfs: Dict[str, Dict[str, Any]] = {}
    unavailable_tfs: Dict[str, str] = {}
    derived_bits: List[str] = []

    for tf in selected:
        series = resolved.get(tf)
        if series is None:
            frames[tf] = _unavailable_frame(tf, "not_provided_by_host")
            unavailable_tfs[tf] = "not provided by the host page and not derivable from finer host bars"
            continue
        bars = series["bars"]
        payload_meta = {
            "symbol": symbol,
            "interval": tf,
            "asset_class": asset_class,
            "precision": precision,
            "currency": currency,
            "exchange": "HOST_PAGE",
            "source": "host_page",
            "live": True,
            "delayed": False,
            "stale": stale,
            "bars": bars,
            "market_closed": False,
        }
        try:
            edge = edge_engine.analyze_bars(symbol, tf, bars, horizon=horizon, meta=payload_meta)
        except Exception:
            edge = None
        frames[tf] = _host_timeframe_summary(tf, payload_meta, bars, edge, series)
        meta_entry: Dict[str, Any] = {
            "origin": series["origin"],
            "derived_from": series["derived_from"],
            "via": series["via"],
            "source_text": series["source_text"] or "Host chart page",
            "bars": len(bars),
            "first_bar_ts": int(bars[0]["time"]),
            "last_bar_ts": int(bars[-1]["time"]),
            "updated_at": series["updated_at"],
        }
        host_feed_tfs[tf] = meta_entry
        if series["origin"] == "host_derived":
            src = series["derived_from"]
            derived_bits.append(f"{tf} from {src}")
            frames[tf]["note"] = f"Derived strictly from finer host-page {src} bars (UTC/session buckets)."
        if tf == focus:
            focus_bars, focus_payload = bars, payload_meta

    # Levels/plan are only computed when the requested focus timeframe itself
    # has host bars; we never silently substitute a different timeframe.
    consensus = ai_analyzer._consensus(frames)
    anchor_price = _num(live.get("price"))
    if anchor_price is None:
        anchor_price = _num((frames.get(focus) or {}).get("price"))
    levels: Optional[Dict[str, Any]] = None
    paper_plan: Optional[Dict[str, Any]] = None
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
                "basis": "host chart bars structure + ATR levels (illustrative, not a prediction or order)",
                "paper_only": True,
            }
        except Exception:
            levels, paper_plan = None, None

    context = {
        "news": {
            "available": False, "status": "host_mode", "sentiment": "neutral",
            "score": 0.0, "count": 0, "headlines": [],
            "note": "News context is omitted in host-feed mode so only host data drives the read.",
        },
        "macro": {
            "available": False, "status": "host_mode", "stance": "neutral",
            "score": 0.0, "drivers": [],
            "note": "Macro context is omitted in host-feed mode.",
        },
        "forex_factory": {
            "available": False, "status": "host_mode", "currencies": [], "events": [],
            "risk_note": None,
            "note": "Economic-calendar context is omitted in host-feed mode.",
        },
    }
    insights = _host_insights(live, consensus, frames, focus, levels, precision)
    focus_ind = (frames.get(focus) or {}).get("indicators") or {}
    rsi_val = focus_ind.get("rsi")
    rsi_note = None
    if rsi_val is not None:
        rsi_note = "overbought" if rsi_val >= 70 else "oversold" if rsi_val <= 30 else "neutral"
    adx_val = focus_ind.get("adx")
    adx_note = None if adx_val is None else ("trending" if adx_val >= 20 else "choppy")
    factors = [
        {"label": "Multi-timeframe trend", "value": consensus.get("score"),
         "bar": consensus.get("score"), "direction": consensus.get("direction")},
        {"label": f"{focus} RSI", "value": rsi_val, "bar": None, "direction": rsi_note or "neutral"},
        {"label": f"{focus} ADX", "value": adx_val, "bar": None, "direction": adx_note or "neutral"},
    ]

    notes: List[str] = [
        "Feed source: host chart page only (validated snapshot). "
        "OmniTrader's own market data was not used for price, bars or levels.",
    ]
    if not host_series:
        notes.append(
            "No host chart bars were captured from the page; only the host quote is available, "
            "so no timeframe analysis could be computed."
        )
    if quote is None and host_series:
        notes.append("No host quote was captured; price uses the last close of the host-page bars.")
    if live.get("unverified"):
        notes.append(
            "Price was read from the page's displayed text (DOM/title), not from a streaming/network feed; "
            "its freshness cannot be verified."
        )
    if live.get("stale"):
        notes.append("The host-page feed has not updated recently; treat the read as stale.")
    if derived_bits:
        notes.append("Derived strictly from host bars: " + ", ".join(derived_bits) + ".")
    if unavailable_tfs:
        notes.append(
            "Not available from the host page: " + ", ".join(unavailable_tfs.keys()) + "."
        )
    if any(f.get("insufficient_history") for f in frames.values() if f.get("available")):
        notes.append("At least one timeframe has insufficient history for the strict filter.")
    if not any(f.get("available") for f in frames.values()):
        notes.append("No timeframe had enough host bars for an ensemble read; the price shown is still the host quote.")

    now_dt = datetime.now(timezone.utc)
    iso_now = now_dt.isoformat()
    host_feed = {
        "origin": "host_chart_page",
        "adapter": adapter,
        "page_host": page_host,
        "page_url": page_url,
        "captured_at": captured,
        "quote": {
            "present": bool(quote),
            "via": live.get("via"),
            "source_text": live.get("host_source"),
            "updated_at": live.get("updated_at"),
            "age_seconds": live.get("age_seconds"),
            "status": live.get("status"),
            "unverified": bool(live.get("unverified")),
        },
        "timeframes": host_feed_tfs,
        "unavailable_timeframes": unavailable_tfs,
        "backend_market_data_used": False,
    }

    return {
        "symbol": symbol,
        "requested_symbol": display_symbol,
        "name": info.get("name") or symbol,
        "asset_class": asset_class,
        "category": info.get("category"),
        "currency": currency,
        "precision": precision,
        "exchange": "HOST_PAGE",
        "interval": focus,
        "timeframes_requested": selected,
        "horizon_bars": horizon,
        "as_of": iso_now,
        "generated_at": iso_now,
        "paper_only": True,
        "not_investment_advice": True,
        "disclaimer": ai_analyzer.DISCLAIMER,
        "feed_source": "host_page",
        "backend_market_data_used": False,
        "host_feed": host_feed,
        "live": live,
        "signal": consensus,
        "timeframes": frames,
        "levels": levels,
        "paper_plan": paper_plan,
        "context": context,
        "factors": factors,
        "insights": insights,
        "sources": {
            "price": "host_page",
            "price_detail": live.get("host_source"),
            "chart_sources": ["host_page"],
            "host_timeframes": {
                tf: (entry["origin"] if entry["origin"] == "host_direct" else f"host_derived:{entry['derived_from']}")
                for tf, entry in host_feed_tfs.items()
            },
            "derived_from": {tf: entry["derived_from"] for tf, entry in host_feed_tfs.items() if entry["derived_from"]},
            "source_preference": "host_page",
            "backend_market_data_used": False,
        },
        "notes": notes,
    }
