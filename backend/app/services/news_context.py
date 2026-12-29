"""Optional news sentiment + cross-asset macro tape for the chart edge panel.

Both are *context*, not look-ahead-free historical features, so they are never
folded into the historical hit-rate filter. They are cached briefly and every
failure degrades to ``available: False`` — the chart edge evaluation must keep
working offline and must never spend scarce keyed market-data credits.

* News: Finnhub free-tier headlines (``/news`` or ``/company-news`` when a
  Finnhub key is configured), scored by the existing FinBERT/lexicon pipeline.
* Macro tape: keyless Yahoo Finance daily series for US 10Y yield, VIX, S&P
  500, EUR/USD (USD proxy), gold, WTI and Bitcoin, reduced to a small heuristic
  cross-asset bias for the requested symbol.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from app.services import key_pool, providers
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)

NEWS_TTL_SECONDS = 300.0
MACRO_TTL_SECONDS = 300.0
FOREX_FACTORY_TTL_SECONDS = 900.0
_NEWS_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_MACRO_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_FF_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_NEWS_CACHE_MAX = 64
_MACRO_CACHE_MAX = 64
_FF_URLS: Tuple[str, ...] = (
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
)

_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "XAUUSD": ("gold", "xau", "bullion", "precious metal", "safe haven"),
    "XAGUSD": ("silver", "xag", "bullion", "precious metal"),
    "XPTUSD": ("platinum", "xpt"),
    "XPDUSD": ("palladium", "xpd"),
    "EURUSD": ("euro", "eur", "ecb", "eurozone"),
    "GBPUSD": ("pound", "sterling", "gbp", "boe"),
    "USDJPY": ("yen", "jpy", "boj", "japan"),
    "AUDUSD": ("aussie", "aud", "rba", "australia"),
    "USDCAD": ("loonie", "cad", "boc", "canada"),
    "USDCHF": ("franc", "chf", "snb", "swiss"),
    "BTC/USDT": ("bitcoin", "btc", "crypto"),
    "ETH/USDT": ("ethereum", "eth", "ether", "crypto"),
    "GC=F": ("gold", "bullion", "precious metal"),
    "SI=F": ("silver", "bullion"),
    "CL=F": ("oil", "crude", "wti", "opec", "energy"),
    "BZ=F": ("oil", "brent", "crude", "opec"),
}
_MACRO_KEYWORDS = ("fed", "fomc", "inflation", "cpi", "rate", "yield", "dollar", "treasury", "jobs", "payroll", "risk", "recession")


def clear_cache() -> None:
    _NEWS_CACHE.clear()
    _MACRO_CACHE.clear()
    _FF_CACHE.clear()


def _clip(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _norm(value: Optional[float], scale: float = 2.0) -> float:
    if value is None or not math.isfinite(value):
        return 0.0
    return _clip(value / scale, -1.0, 1.0)


def _safe_http_url(value: Any, limit: int = 300) -> str:
    """Return *value* only when it is an absolute http(s) URL (else "").

    Upstream news feeds are untrusted input and the URL is rendered as an
    anchor in the chart Edge panel: allowing ``javascript:`` / ``data:`` URLs
    would be a clickable-XSS vector (CWE-79 / CWE-601). Mirrors the same guard
    already used by ``osiris_news._safe_http_url``.
    """
    raw = str(value or "").strip()
    if not raw or len(raw) > limit:
        return ""
    if any(ord(ch) < 32 or ch in " \t\r\n" for ch in raw):
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return raw


def _unavailable(reason: str, **extra: Any) -> Dict[str, Any]:
    out = {
        "available": False,
        "status": reason,
        "score": 0.0,
        "sentiment": "neutral",
        "headlines": [],
        "as_of": datetime.now(timezone.utc).isoformat(),
    }
    out.update(extra)
    return out


# --------------------------------------------------------------------------- #
# News (Finnhub free tier + existing FinBERT/lexicon pipeline)
# --------------------------------------------------------------------------- #
def _news_category(symbol: str, asset_class: str) -> Tuple[str, str]:
    """Return (endpoint_kind, category) for a symbol."""
    ac = (asset_class or "").strip().lower()
    sym = (symbol or "").upper()
    if ac == "crypto":
        return "category", "crypto"
    if ac == "forex" or sym in ("GC=F", "SI=F", "PL=F", "PA=F"):
        return "category", "forex"
    if ac in ("stock", "etf") and re.fullmatch(r"[A-Z]{1,5}", sym):
        return "company", sym
    return "category", "general"


def _keywords_for(symbol: str, asset_class: str) -> Tuple[str, ...]:
    sym = (symbol or "").upper()
    if sym in _KEYWORDS:
        return _KEYWORDS[sym]
    base = sym.split("/")[0].split(".")[0]
    if len(base) >= 2:
        return (base.lower(),)
    return ()


def _headline_matches(text: str, keywords: Tuple[str, ...]) -> bool:
    if not keywords:
        return True
    low = (text or "").lower()
    return any(k in low for k in keywords)


async def _finnhub_headlines(kind: str, category: str) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    keys = key_pool.attempt_keys("FINNHUB_API_KEY")
    if not keys:
        return None, "finnhub_key_missing"
    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=7)).isoformat()
    end = today.isoformat()
    for key in keys:
        try:
            async with providers._client() as client:
                if kind == "company":
                    resp = await asyncio.wait_for(
                        client.get(
                            "https://finnhub.io/api/v1/company-news",
                            params={"symbol": category, "from": start, "to": end, "token": key},
                        ),
                        timeout=6.0,
                    )
                else:
                    resp = await asyncio.wait_for(
                        client.get(
                            "https://finnhub.io/api/v1/news",
                            params={"category": category, "token": key},
                        ),
                        timeout=6.0,
                    )
        except Exception as exc:
            logger.debug("Finnhub news fetch failed: %s", mask_secret(str(exc)))
            continue
        if resp.status_code in (401, 403, 429):
            key_pool.note_failure(
                "FINNHUB_API_KEY",
                key,
                status_code=resp.status_code,
                retry_after=resp.headers.get("retry-after"),
                text=(getattr(resp, "text", "") or "")[:200],
            )
            continue
        if resp.status_code != 200:
            logger.debug("Finnhub news returned HTTP %s", resp.status_code)
            return None, f"http_{resp.status_code}"
        try:
            data = resp.json()
        except Exception:
            return None, "invalid_json"
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)], "ok"
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            # Free-tier plans can reject some categories; report it cleanly.
            return None, "api_error"
        return None, "unexpected_shape"
    return None, "rate_limited"


async def get_news_brief(
    symbol: str, asset_class: str, *, limit: int = 6
) -> Dict[str, Any]:
    """Recent relevant headlines + aggregate sentiment (cached, best effort)."""
    sym = (symbol or "").upper()
    kind, category = _news_category(sym, asset_class)
    cache_key = f"{kind}:{category}:{sym}"
    cached = _NEWS_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]

    raw, status = await _finnhub_headlines(kind, category)
    if raw is None:
        out = _unavailable(
            status,
            source="finnhub",
            category=category,
            note="News context unavailable (configure a Finnhub key or try again later).",
        )
    else:
        keywords = _keywords_for(sym, asset_class)
        # Category feeds (forex/crypto/general) are broad; prefer relevant items.
        if kind == "category":
            matched = [
                row for row in raw
                if _headline_matches(
                    f"{row.get('headline', '')} {row.get('summary', '')}", keywords
                )
            ]
            if keywords and matched:
                raw = matched
            elif category == "general" and keywords:
                macro_matched = [
                    row for row in raw
                    if _headline_matches(f"{row.get('headline', '')} {row.get('summary', '')}", _MACRO_KEYWORDS)
                ]
                raw = macro_matched or []
        raw = raw[:20]
        if not raw:
            out = {
                "available": True,
                "status": "ok",
                "source": "finnhub",
                "category": category,
                "count": 0,
                "score": 0.0,
                "sentiment": "neutral",
                "headlines": [],
                "as_of": datetime.now(timezone.utc).isoformat(),
                "note": "No relevant recent headlines found.",
            }
        else:
            texts = [str(row.get("headline") or "")[:300] for row in raw if row.get("headline")]
            try:
                from app.services.finbert_pipeline import get_pipeline

                scored = await asyncio.to_thread(get_pipeline().analyze_batch, texts)
            except Exception:
                scored = {"average_compound": 0.0, "sentiment": "neutral", "details": []}
            details = scored.get("details") or []
            headlines: List[Dict[str, Any]] = []
            for row, detail in zip(raw, details):
                stamp = row.get("datetime")
                try:
                    dt = datetime.fromtimestamp(int(stamp), tz=timezone.utc).isoformat()
                except (TypeError, ValueError, OSError):
                    dt = None
                headlines.append({
                    "headline": str(row.get("headline") or "")[:200],
                    "source": str(row.get("source") or "")[:60],
                    "datetime": dt,
                    "url": _safe_http_url(row.get("url"), 300),
                    "label": detail.get("label"),
                    "compound": detail.get("compound"),
                })
            avg = float(scored.get("average_compound") or 0.0)
            out = {
                "available": True,
                "status": "ok",
                "source": "finnhub",
                "category": category,
                "count": len(headlines),
                "score": round(_clip(avg, -1.0, 1.0), 4),
                "sentiment": "bullish" if avg > 0.15 else "bearish" if avg < -0.15 else "neutral",
                "headlines": headlines[: max(1, limit)],
                "backend": scored.get("backend"),
                "as_of": datetime.now(timezone.utc).isoformat(),
                "note": "Headline sentiment is noisy and lagging; it is context, not part of the historical filter.",
            }
    _NEWS_CACHE[cache_key] = (now + NEWS_TTL_SECONDS, out)
    while len(_NEWS_CACHE) > _NEWS_CACHE_MAX:
        _NEWS_CACHE.pop(next(iter(_NEWS_CACHE)))
    return out


# --------------------------------------------------------------------------- #
# Macro tape (keyless Yahoo daily series, cached)
# --------------------------------------------------------------------------- #
_TAPE_TICKERS: Tuple[Tuple[str, str], ...] = (
    ("tnx", "^TNX"),
    ("vix", "^VIX"),
    ("spx", "^GSPC"),
    ("eurusd", "EURUSD=X"),
    ("gold", "GC=F"),
    ("oil", "CL=F"),
    ("btc", "BTC-USD"),
)
_TAPE_LABELS: Dict[str, str] = {
    "tnx": "US 10Y yield",
    "vix": "VIX",
    "spx": "S&P 500",
    "eurusd": "EUR/USD",
    "gold": "Gold futures",
    "oil": "WTI crude",
    "btc": "Bitcoin",
}


async def _tape_one(key: str, ticker: str) -> Optional[Dict[str, Any]]:
    from app.services import chart_data

    try:
        raw = await asyncio.wait_for(
            chart_data._fetch_yahoo_raw(ticker, "1d", "1mo"), timeout=6.0
        )
    except Exception:
        raw = None
    if not raw:
        return None
    bars, _meta = raw
    closes = [float(b["close"]) for b in bars if isinstance(b, dict) and b.get("close")]
    if len(closes) < 2:
        return None
    last = closes[-1]
    ref_idx = max(0, len(closes) - 6)
    ref = closes[ref_idx]
    change = ((last / ref) - 1.0) * 100.0 if ref > 0 else None
    return {
        "key": key,
        "label": _TAPE_LABELS.get(key, ticker),
        "value": round(last, 4),
        "change_5d_pct": round(change, 3) if change is not None else None,
    }


async def _macro_tape_raw() -> Dict[str, Any]:
    cached = _MACRO_CACHE.get("tape")
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]
    results = await asyncio.gather(
        *(_tape_one(key, ticker) for key, ticker in _TAPE_TICKERS),
        return_exceptions=True,
    )
    items = [r for r in results if isinstance(r, dict)]
    by_key = {item["key"]: item for item in items}
    out = {
        "available": len(items) >= 3,
        "status": "ok" if len(items) >= 3 else "insufficient_data",
        "items": items,
        "changes": {k: item.get("change_5d_pct") for k, item in by_key.items()},
        "as_of": datetime.now(timezone.utc).isoformat(),
    }
    _MACRO_CACHE["tape"] = (now + MACRO_TTL_SECONDS, out)
    while len(_MACRO_CACHE) > _MACRO_CACHE_MAX:
        _MACRO_CACHE.pop(next(iter(_MACRO_CACHE)))
    return out


def _macro_bias_for(symbol: str, asset_class: str, changes: Dict[str, Optional[float]]) -> Tuple[float, str, List[str]]:
    """Small heuristic cross-asset bias in [-1, 1]; informational only."""
    tnx = _norm(changes.get("tnx"), 3.0)
    vix = _norm(changes.get("vix"), 8.0)
    spx = _norm(changes.get("spx"), 2.0)
    eurusd = _norm(changes.get("eurusd"), 1.5)
    oil = _norm(changes.get("oil"), 4.0)
    btc = _norm(changes.get("btc"), 5.0)
    usd_strength = -eurusd  # EUR/USD up = USD weaker
    ac = (asset_class or "").strip().lower()
    sym = (symbol or "").upper()
    drivers: List[str] = []

    if sym in ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD", "GC=F", "SI=F", "PL=F", "PA=F"):
        score = -0.45 * usd_strength - 0.35 * tnx + 0.25 * vix - 0.15 * spx
        if usd_strength:
            drivers.append(f"USD {'stronger' if usd_strength > 0 else 'weaker'}")
        if tnx:
            drivers.append(f"yields {'higher' if tnx > 0 else 'lower'}")
        if vix:
            drivers.append(f"VIX {'higher' if vix > 0 else 'lower'}")
    elif ac == "forex":
        usd_quote = sym.endswith("USD") and not sym.startswith("USD")
        usd_base = sym.startswith("USD")
        if usd_quote or usd_base:
            base_score = -0.5 * usd_strength - 0.2 * tnx + 0.2 * spx - 0.15 * vix
            score = -base_score if usd_base else base_score
            drivers.append(f"USD {'stronger' if usd_strength > 0 else 'weaker'}")
        else:
            score = 0.15 * spx - 0.1 * vix
    elif ac in ("stock", "etf", "index"):
        score = 0.45 * spx - 0.30 * vix - 0.15 * tnx + 0.10 * oil
        if spx:
            drivers.append(f"equities {'up' if spx > 0 else 'down'}")
        if vix:
            drivers.append(f"VIX {'higher' if vix > 0 else 'lower'}")
    elif ac == "crypto":
        score = 0.35 * spx - 0.25 * vix - 0.2 * usd_strength + 0.15 * btc
        if btc:
            drivers.append(f"BTC {'up' if btc > 0 else 'down'}")
        if spx:
            drivers.append(f"equities {'up' if spx > 0 else 'down'}")
    elif ac == "commodity":
        score = 0.30 * spx - 0.45 * usd_strength - 0.15 * tnx
    else:
        score = 0.0
    return round(_clip(score, -1.0, 1.0), 4), "", drivers


async def get_macro_tape(symbol: str, asset_class: str) -> Dict[str, Any]:
    raw = await _macro_tape_raw()
    if not raw.get("available"):
        return {
            "available": False,
            "status": raw.get("status", "unavailable"),
            "score": 0.0,
            "stance": "neutral",
            "drivers": [],
            "items": raw.get("items", []),
            "as_of": raw.get("as_of"),
            "note": "Cross-asset macro tape unavailable (Yahoo data missing).",
        }
    score, _unused, drivers = _macro_bias_for(symbol, asset_class, raw.get("changes") or {})
    stance = "bullish" if score >= 0.15 else "bearish" if score <= -0.15 else "neutral"
    return {
        "available": True,
        "status": "ok",
        "score": score,
        "stance": stance,
        "drivers": drivers,
        "items": raw.get("items", []),
        "as_of": raw.get("as_of"),
        "note": "Heuristic cross-asset tape (5-day changes, keyless Yahoo data). Informational only — not part of the historical hit-rate filter.",
    }


# --------------------------------------------------------------------------- #
# Forex Factory economic calendar (weekly JSON feed, no API key)
# --------------------------------------------------------------------------- #
def _ff_currencies(symbol: str, asset_class: str) -> set:
    sym = (symbol or "").upper()
    if "/" in sym:
        sym = sym.split("/")[0]
    if sym in ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"):
        return {"USD"}
    core = sym.replace("=X", "").replace("=F", "")
    if len(core) == 6 and core.isalpha():
        return {core[:3], core[3:]}
    return {"USD"}


def _parse_ff_date(value: Any) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


async def _ff_fetch_url(url: str) -> List[Dict[str, Any]]:
    try:
        async with providers._client() as client:
            resp = await asyncio.wait_for(
                client.get(url, headers={"Accept": "application/json"}), timeout=6.0
            )
    except Exception as exc:
        logger.debug("Forex Factory fetch failed: %s", mask_secret(str(exc)))
        return []
    if resp.status_code != 200:
        logger.debug("Forex Factory returned HTTP %s", resp.status_code)
        return []
    try:
        data = resp.json()
    except Exception:
        return []
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


async def _ff_raw_events() -> List[Dict[str, Any]]:
    cached = _FF_CACHE.get("raw")
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]
    results = await asyncio.gather(*(_ff_fetch_url(url) for url in _FF_URLS), return_exceptions=True)
    seen: set = set()
    events: List[Dict[str, Any]] = []
    for result in results:
        if not isinstance(result, list):
            continue
        for row in result:
            if not isinstance(row, dict):
                continue
            key = (str(row.get("title") or ""), str(row.get("country") or ""), str(row.get("date") or ""))
            if key in seen:
                continue
            seen.add(key)
            events.append(row)
    _FF_CACHE["raw"] = (now + FOREX_FACTORY_TTL_SECONDS, events)
    return events


async def get_forex_factory_calendar(
    symbol: str, asset_class: str, *, limit: int = 8
) -> Dict[str, Any]:
    """Relevant Forex Factory economic-calendar events and a high-impact warning."""
    now = datetime.now(timezone.utc)
    raw = await _ff_raw_events()
    if not raw:
        return {
            "available": False,
            "status": "unavailable",
            "source": "forex_factory",
            "events": [],
            "next_high_impact": None,
            "high_impact_within_minutes": None,
            "risk_note": None,
            "as_of": now.isoformat(),
            "note": "Forex Factory calendar feed unavailable right now.",
        }
    currencies = _ff_currencies(symbol, asset_class)
    events: List[Dict[str, Any]] = []
    for row in raw:
        impact = str(row.get("impact") or "").strip().lower()
        if impact not in ("high", "medium", "low"):
            continue  # skip holidays / unknown
        country = str(row.get("country") or "").strip().upper()
        if country and country not in currencies:
            continue
        dt = _parse_ff_date(row.get("date"))
        if dt is None:
            continue
        minutes = int((dt - now).total_seconds() // 60)
        if minutes < -120 or minutes > 7 * 24 * 60:
            continue
        events.append({
            "title": str(row.get("title") or "")[:120],
            "currency": country,
            "date": dt.isoformat(),
            "impact": impact,
            "forecast": str(row.get("forecast") or "")[:24],
            "previous": str(row.get("previous") or "")[:24],
            "minutes_until": minutes,
        })
    events.sort(key=lambda e: e["date"])
    upcoming = [e for e in events if e["minutes_until"] >= -5]
    next_high = next(
        (e for e in events if e["impact"] == "high" and e["minutes_until"] >= -5), None
    )
    soon = next_high if next_high and 0 <= next_high["minutes_until"] <= 60 else None
    risk_note = None
    if soon:
        risk_note = (
            f"High-impact {soon['currency']} event in {soon['minutes_until']}m: "
            f"{soon['title']} — expect volatility; avoid new entries just before/after the release."
        )
    return {
        "available": True,
        "status": "ok",
        "source": "forex_factory",
        "currencies": sorted(currencies),
        "events": upcoming[: max(1, int(limit))],
        "next_high_impact": next_high,
        "high_impact_within_minutes": soon["minutes_until"] if soon else None,
        "risk_note": risk_note,
        "as_of": now.isoformat(),
        "note": "Forex Factory weekly economic calendar (faireconomy.media JSON feed). Times in UTC.",
    }
