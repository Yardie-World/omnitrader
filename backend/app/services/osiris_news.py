"""OSIRIS global news & world-intelligence feeds (osirisai.live).

OSIRIS is an MIT-licensed open-source intelligence platform that exposes a
keyless public API. This module proxies only the fixed, read-only news feeds
that OmniTrader's "World News" tab renders:

* ``/api/news``         - Telegram OSINT posts with declared source lean,
                          media, cross-posts and a per-source health report.
* ``/api/gdelt``        - geocoded world events (GDACS/GDELT disasters,
                          severe weather, wildfires, earthquakes).
* ``/api/conflicts``    - curated conflict zones with recent headlines.
* ``/api/live-news``    - 24/7 broadcast streams grouped by category.
* ``/api/country-risk`` - per-country risk scoring + market session state.

Safety / honesty notes
----------------------
* Only the fixed upstream host + fixed paths are called; no URL is accepted
  from the client (no open proxy / SSRF surface).
* Upstream text is normalised and truncated, hyperlinks are restricted to
  ``http(s)``, and media thumbnails are restricted to Telegram CDN hosts
  (matching the app's CSP ``img-src`` allow-list).
* Risk scores are keyword counts and coordinates may be country anchors, as
  declared by OSIRIS - they are labelled as heuristics, not model output.
* Every section degrades to ``available: False`` on failure, or serves the
  last good cached copy marked ``stale: True``. No API keys are involved.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

OSIRIS_BASE = "https://osirisai.live"
OSIRIS_TIMEOUT_SECONDS = 12.0
OSIRIS_NEWS_LIMIT = 500
OSIRIS_USER_AGENT = "OmniTrader-WorldNews/1.1 (+https://osirisai.live)"
OSIRIS_MAX_RESPONSE_BYTES = 8 * 1024 * 1024

NEWS_TTL_SECONDS = 60.0
EVENTS_TTL_SECONDS = 180.0
CONFLICTS_TTL_SECONDS = 180.0
BROADCASTS_TTL_SECONDS = 300.0
RISK_TTL_SECONDS = 300.0
# After a failed refresh, serve the last good copy (or an honest empty section)
# for this long instead of hammering the upstream on every page load.
FAILURE_COOLDOWN_SECONDS = 10.0

ATTRIBUTION: Dict[str, str] = {
    "name": "OSIRIS",
    "url": "https://osirisai.live",
    "license": "MIT",
    "note": (
        "OSIRIS open-source intelligence platform — public, keyless API. "
        "Risk scores are keyword counts and coordinates may be country anchors, "
        "not model analysis. Verify before acting."
    ),
}

# Telegram CDN hosts observed in OSIRIS media payloads; kept in sync with the
# CSP img-src allow-list in app/middleware.py and infra/nginx/nginx.conf.
_MEDIA_HOST_SUFFIXES: Tuple[str, ...] = (
    "telesco.pe",
    "telegram-cdn.org",
    "cdn-telegram.org",
    "telegram.org",
)

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")

# cache_key -> (expires_at_monotonic, payload). Async event-loop only, no threads.
_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
# cache_key -> in-flight lock (single-flight: one upstream fetch per section).
_LOCKS: Dict[str, asyncio.Lock] = {}
# cache_key -> (cooldown_until_monotonic, last_error).
_FAILURES: Dict[str, Tuple[float, str]] = {}


def clear_cache() -> None:
    """Drop cached upstream payloads (used by tests and manual refresh)."""
    _CACHE.clear()
    _LOCKS.clear()
    _FAILURES.clear()


# --------------------------------------------------------------------------- #
# Small normalisation helpers
# --------------------------------------------------------------------------- #
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clean_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = _CONTROL_RE.sub(" ", str(value))
    text = _SPACE_RE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _as_int(value: Any, default: int = 0, lo: Optional[int] = None, hi: Optional[int] = None) -> int:
    num = _as_float(value)
    if num is None:
        out = default
    else:
        out = int(round(num))
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _parse_dt(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_or_empty(value: Any) -> str:
    dt = _parse_dt(value)
    if dt is None:
        return ""
    return dt.isoformat().replace("+00:00", "Z")


def _safe_http_url(value: Any, limit: int = 800) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or len(raw) > limit:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    if parts.username or parts.password:
        return ""
    return raw


def _safe_media_url(value: Any) -> str:
    url = _safe_http_url(value, 1200)
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme.lower() != "https":
        return ""
    host = (parts.hostname or "").lower()
    if any(host == suffix or host.endswith("." + suffix) for suffix in _MEDIA_HOST_SUFFIXES):
        return url
    return ""


def _coords(value: Any) -> Optional[List[float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    lat = _as_float(value[0])
    lng = _as_float(value[1])
    if lat is None or lng is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    return [round(lat, 5), round(lng, 5)]


def _fallback_id(prefix: str, *parts: Any) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return f"{prefix}-{hashlib.sha1(raw.encode('utf-8'), usedforsecurity=False).hexdigest()[:16]}"


# --------------------------------------------------------------------------- #
# Upstream fetch + TTL cache with stale-on-error fallback
# --------------------------------------------------------------------------- #
async def _fetch_json(
    path: str, params: Optional[Dict[str, Any]] = None
) -> Tuple[Optional[Dict[str, Any]], str]:
    """GET a fixed OSIRIS path and return (dict, status); never raises.

    The response body is streamed and capped at ``OSIRIS_MAX_RESPONSE_BYTES``
    so a misbehaving upstream cannot exhaust process memory (CWE-770).
    """
    url = f"{OSIRIS_BASE}{path}"
    headers = {"Accept": "application/json", "User-Agent": OSIRIS_USER_AGENT}
    try:
        timeout = httpx.Timeout(OSIRIS_TIMEOUT_SECONDS, connect=5.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=headers) as client:
            async with client.stream("GET", url, params=params) as resp:
                if resp.status_code != 200:
                    return None, f"http_{resp.status_code}"
                declared = resp.headers.get("content-length")
                if declared:
                    try:
                        if int(declared) > OSIRIS_MAX_RESPONSE_BYTES:
                            return None, "too_large"
                    except ValueError:
                        pass
                chunks: List[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > OSIRIS_MAX_RESPONSE_BYTES:
                        return None, "too_large"
                    chunks.append(chunk)
                body = b"".join(chunks)
    except httpx.TimeoutException:
        return None, "timeout"
    except Exception as exc:  # network / TLS failure
        logger.debug("OSIRIS fetch %s failed: %s", path, type(exc).__name__)
        return None, "unreachable"
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return None, "invalid_json"
    if not isinstance(data, dict):
        return None, "unexpected_shape"
    return data, "ok"


def _degraded_section(
    cached: Optional[Tuple[float, Dict[str, Any]]],
    error: str,
    empty: Callable[[str], Dict[str, Any]],
) -> Dict[str, Any]:
    if cached is not None:
        stale = dict(cached[1])
        stale["stale"] = True
        stale["status"] = "stale"
        stale["error"] = f"Upstream refresh failed ({error}); showing the last good copy."
        return stale
    return empty(error)


async def _cached_section(
    cache_key: str,
    ttl: float,
    path: str,
    params: Optional[Dict[str, Any]],
    normalize: Callable[[Dict[str, Any]], Dict[str, Any]],
    empty: Callable[[str], Dict[str, Any]],
) -> Dict[str, Any]:
    now = time.monotonic()
    cached = _CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]

    failure = _FAILURES.get(cache_key)
    if failure and failure[0] > now:
        return _degraded_section(cached, failure[1], empty)

    lock = _LOCKS.get(cache_key)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[cache_key] = lock
    async with lock:
        # Another request may have refreshed (or failed) while we waited.
        now = time.monotonic()
        cached = _CACHE.get(cache_key)
        if cached and cached[0] > now:
            return cached[1]
        failure = _FAILURES.get(cache_key)
        if failure and failure[0] > now:
            return _degraded_section(cached, failure[1], empty)

        data, error = await _fetch_json(path, params)
        if data is not None:
            try:
                payload = normalize(data)
            except Exception:
                logger.warning("OSIRIS %s normalisation failed", cache_key, exc_info=True)
                payload = None
                error = "normalisation_error"
            if payload is not None:
                _FAILURES.pop(cache_key, None)
                # TTL starts when the fetch finishes, not when it began.
                _CACHE[cache_key] = (time.monotonic() + ttl, payload)
                return payload

        _FAILURES[cache_key] = (time.monotonic() + FAILURE_COOLDOWN_SECONDS, error)
        return _degraded_section(cached, error, empty)


# --------------------------------------------------------------------------- #
# Global news (/api/news)
# --------------------------------------------------------------------------- #
def _normalize_source(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    handle = _clean_text(raw.get("handle"), 64)
    name = _clean_text(raw.get("name") or handle, 80)
    if not handle and not name:
        return None
    return {
        "handle": handle or name,
        "name": name or handle,
        "lean": _clean_text(raw.get("lean"), 120),
        "bloc": _clean_text(raw.get("bloc"), 32).lower() or "other",
        "kind": _clean_text(raw.get("kind"), 24) or "telegram",
        "count": _as_int(raw.get("count"), 0, 0, 1_000_000),
        "latest": _iso_or_empty(raw.get("latest")),
    }


def _normalize_also_reported(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for row in raw[:6]:
        if not isinstance(row, dict):
            continue
        name = _clean_text(row.get("source_name") or row.get("source"), 80)
        link = _safe_http_url(row.get("link"))
        if not name and not link:
            continue
        out.append({
            "source_name": name,
            "source": _clean_text(row.get("source"), 120),
            "lean": _clean_text(row.get("lean"), 120),
            "bloc": _clean_text(row.get("bloc"), 32).lower() or "other",
            "link": link,
            "published": _iso_or_empty(row.get("published")),
        })
    return out


def _normalize_news_item(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    title = _clean_text(raw.get("title"), 300)
    description = _clean_text(raw.get("description") or raw.get("summary"), 1200)
    if not title and not description:
        return None
    if not title:
        title = description[:180].rstrip() + ("…" if len(description) > 180 else "")
    link = _safe_http_url(raw.get("link"))
    dt = _parse_dt(raw.get("published"))

    media_raw = raw.get("media") if isinstance(raw.get("media"), dict) else None
    media: Optional[Dict[str, str]] = None
    if media_raw:
        thumb = _safe_media_url(media_raw.get("thumb"))
        kind = _clean_text(media_raw.get("kind"), 16).lower() or "photo"
        if thumb or kind:
            media = {
                "kind": kind,
                "thumb": thumb,
                "duration": _clean_text(media_raw.get("duration"), 12),
            }

    place_raw = raw.get("place")
    place = ""
    if isinstance(place_raw, dict):
        place = _clean_text(place_raw.get("label") or place_raw.get("name"), 120)
    elif isinstance(place_raw, str):
        place = _clean_text(place_raw, 120)

    keywords_raw = raw.get("risk_keywords")
    keywords: List[str] = []
    if isinstance(keywords_raw, list):
        for kw in keywords_raw[:8]:
            cleaned = _clean_text(kw, 40)
            if cleaned and cleaned not in keywords:
                keywords.append(cleaned)

    forwarded_raw = raw.get("forwarded_from")
    forwarded = (
        _clean_text(forwarded_raw, 80)
        if isinstance(forwarded_raw, str)
        else (_clean_text(forwarded_raw.get("name"), 80) if isinstance(forwarded_raw, dict) else "")
    )

    item_id = _clean_text(raw.get("id"), 64) or _fallback_id("n", link, title)
    return {
        "id": item_id,
        "title": title,
        "description": description,
        "link": link,
        "published": dt.isoformat().replace("+00:00", "Z") if dt else "",
        "published_ts": int(dt.timestamp()) if dt else 0,
        "source": _clean_text(raw.get("source"), 120),
        "source_name": _clean_text(raw.get("source_name") or raw.get("source"), 80) or "Unknown source",
        "lean": _clean_text(raw.get("lean"), 120),
        "bloc": _clean_text(raw.get("bloc"), 32).lower() or "other",
        "flag": _clean_text(raw.get("flag"), 24),
        "alert_kind": _clean_text(raw.get("alert_kind"), 24).lower() or "news",
        "risk_score": _as_int(raw.get("risk_score"), 0, 0, 10),
        "risk_method": _clean_text(raw.get("risk_method"), 40),
        "risk_keywords": keywords,
        "keyword_assessment": _clean_text(raw.get("keyword_assessment"), 400),
        "media": media,
        "coords": _coords(raw.get("coords")),
        "coords_default": bool(raw.get("coords_default")),
        "location_precision": _clean_text(raw.get("location_precision"), 32),
        "coords_anchor": _clean_text(raw.get("coords_anchor"), 40),
        "place": place,
        "views": _as_int(raw.get("views"), 0, 0, 1_000_000_000),
        "forwarded_from": forwarded,
        "also_reported_by": _normalize_also_reported(raw.get("also_reported_by")),
    }


def _empty_news(error: str) -> Dict[str, Any]:
    return {
        "available": False,
        "status": error,
        "stale": False,
        "error": "OSIRIS global news feed is unavailable right now.",
        "items": [],
        "sources": [],
        "summary": {
            "total": 0,
            "sources": 0,
            "high_risk": 0,
            "with_media": 0,
            "with_coords": 0,
            "by_bloc": {},
            "by_alert_kind": {},
        },
        "upstream_updated_at": "",
        "fetched_at": _now_iso(),
        "source": "osiris",
        "attribution": dict(ATTRIBUTION),
    }


def _normalize_news_payload(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw_items = data.get("news")
    if not isinstance(raw_items, list):
        return None
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in raw_items:
        item = _normalize_news_item(raw)
        if item is None:
            continue
        if item["id"] in seen:
            item["id"] = _fallback_id("n", item["link"], item["title"], item["published"])
        seen.add(item["id"])
        items.append(item)
    items.sort(key=lambda i: (i["published_ts"], i["risk_score"]), reverse=True)

    raw_sources = data.get("sources")
    sources: List[Dict[str, Any]] = []
    if isinstance(raw_sources, list):
        for raw_source in raw_sources:
            source = _normalize_source(raw_source)
            if source is not None:
                sources.append(source)
    sources.sort(key=lambda s: (-s["count"], s["name"].lower()))

    by_bloc = Counter(item["bloc"] for item in items)
    by_alert = Counter(item["alert_kind"] for item in items)
    return {
        "available": True,
        "status": "ok",
        "stale": False,
        "error": "",
        "items": items,
        "sources": sources,
        "summary": {
            "total": len(items),
            "sources": len(sources),
            "high_risk": sum(1 for item in items if item["risk_score"] >= 7),
            "with_media": sum(1 for item in items if item["media"]),
            "with_coords": sum(1 for item in items if item["coords"]),
            "by_bloc": dict(by_bloc.most_common()),
            "by_alert_kind": dict(by_alert.most_common()),
        },
        "upstream_updated_at": _iso_or_empty(data.get("timestamp")),
        "fetched_at": _now_iso(),
        "source": "osiris",
        "attribution": dict(ATTRIBUTION),
    }


async def get_news_feed() -> Dict[str, Any]:
    return await _cached_section(
        "news",
        NEWS_TTL_SECONDS,
        "/api/news",
        {"limit": OSIRIS_NEWS_LIMIT},
        _normalize_news_payload,
        _empty_news,
    )


# --------------------------------------------------------------------------- #
# World events (/api/gdelt - GDACS/GDELT geocoded disaster + weather events)
# --------------------------------------------------------------------------- #
_EVENT_ALERT_RANK = {"red": 0, "orange": 1, "green": 2}


def _normalize_event(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("name"), 300)
    if not name:
        return None
    etype = _clean_text(raw.get("type"), 32).lower() or "event"
    alert = _clean_text(raw.get("alert"), 16).lower() or "green"
    url = _safe_http_url(raw.get("url"))
    return {
        "id": _clean_text(raw.get("id"), 64) or _fallback_id("e", name, raw.get("eventName"), raw.get("country")),
        "name": name,
        "type": etype,
        "alert": alert,
        "severity": _clean_text(raw.get("severity"), 200),
        "description": _clean_text(raw.get("description"), 600),
        "country": _clean_text(raw.get("country"), 80),
        "event_name": _clean_text(raw.get("eventName"), 80),
        "coords": _coords([raw.get("lat"), raw.get("lng")]),
        "url": url,
        "population": _clean_text(raw.get("population"), 200),
        "population_value": _as_int(raw.get("populationValue"), 0, 0, 10**12),
        "from": _clean_text(raw.get("from"), 32),
        "to": _clean_text(raw.get("to"), 32),
    }


def _empty_events(error: str) -> Dict[str, Any]:
    return {
        "available": False,
        "status": error,
        "stale": False,
        "error": "OSIRIS world-events feed is unavailable right now.",
        "items": [],
        "summary": {"total": 0, "by_type": {}, "by_alert": {}, "orange_or_higher": 0},
        "upstream_source": "",
        "upstream_updated_at": "",
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


def _normalize_events_payload(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw_events = data.get("events")
    if not isinstance(raw_events, list):
        return None
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in raw_events:
        event = _normalize_event(raw)
        if event is None:
            continue
        if event["id"] in seen:
            event["id"] = _fallback_id("e", event["name"], event["country"], len(items))
        seen.add(event["id"])
        items.append(event)
    items.sort(
        key=lambda e: (
            _EVENT_ALERT_RANK.get(e["alert"], 3),
            0 if e["type"] in ("earthquake", "flood", "wildfire", "weather") else 1,
            e["name"].lower(),
        )
    )
    by_type = Counter(item["type"] for item in items)
    by_alert = Counter(item["alert"] for item in items)
    return {
        "available": True,
        "status": "ok",
        "stale": False,
        "error": "",
        "items": items,
        "summary": {
            "total": len(items),
            "by_type": dict(by_type.most_common()),
            "by_alert": dict(by_alert.most_common()),
            "orange_or_higher": sum(1 for item in items if item["alert"] in ("orange", "red")),
        },
        "upstream_source": _clean_text(data.get("source"), 80),
        "upstream_updated_at": _iso_or_empty(data.get("timestamp")),
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


async def get_world_events() -> Dict[str, Any]:
    return await _cached_section(
        "events",
        EVENTS_TTL_SECONDS,
        "/api/gdelt",
        None,
        _normalize_events_payload,
        _empty_events,
    )


# --------------------------------------------------------------------------- #
# Conflict zones (/api/conflicts)
# --------------------------------------------------------------------------- #
def _normalize_zone(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    label = _clean_text(raw.get("label"), 120)
    if not label:
        return None
    headlines: List[Dict[str, str]] = []
    raw_headlines = raw.get("headlines")
    if isinstance(raw_headlines, list):
        for row in raw_headlines[:12]:
            if not isinstance(row, dict):
                continue
            title = _clean_text(row.get("title"), 240)
            if not title:
                continue
            headlines.append({
                "title": title,
                "url": _safe_http_url(row.get("url")),
                "source": _clean_text(row.get("source"), 80),
            })
    return {
        "id": _clean_text(raw.get("id"), 64) or _fallback_id("z", label),
        "label": label,
        "severity": _clean_text(raw.get("severity"), 32).lower() or "conflict",
        "coords": _coords([raw.get("lat"), raw.get("lng")]),
        "description": _clean_text(raw.get("description"), 600),
        "source_url": _safe_http_url(raw.get("sourceUrl")),
        "region": _clean_text(raw.get("region"), 80),
        "headlines": headlines,
        "headline_count": _as_int(raw.get("headlineCount"), len(headlines), 0, 1000),
    }


def _empty_conflicts(error: str) -> Dict[str, Any]:
    return {
        "available": False,
        "status": error,
        "stale": False,
        "error": "OSIRIS conflict-zone feed is unavailable right now.",
        "items": [],
        "summary": {
            "total": 0,
            "active_warzones": 0,
            "total_headlines": 0,
            "by_severity": {},
        },
        "sources": [],
        "upstream_updated_at": "",
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


def _normalize_conflicts_payload(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw_zones = data.get("zones")
    if not isinstance(raw_zones, list):
        return None
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in raw_zones:
        zone = _normalize_zone(raw)
        if zone is None:
            continue
        if zone["id"] in seen:
            zone["id"] = _fallback_id("z", zone["label"], len(items))
        seen.add(zone["id"])
        items.append(zone)
    severity_rank = {"war": 0, "conflict": 1, "crisis": 2, "tension": 3}
    items.sort(key=lambda z: (severity_rank.get(z["severity"], 4), z["label"].lower()))

    by_severity = Counter(item["severity"] for item in items)
    sources: List[str] = []
    raw_sources = data.get("sources")
    if isinstance(raw_sources, list):
        for raw_source in raw_sources:
            name = _clean_text(raw_source, 80)
            if name and name not in sources:
                sources.append(name)
    if not sources:
        for zone in items:
            for headline in zone["headlines"]:
                if headline["source"] and headline["source"] not in sources:
                    sources.append(headline["source"])
    return {
        "available": True,
        "status": "ok",
        "stale": False,
        "error": "",
        "items": items,
        "summary": {
            "total": len(items),
            "active_warzones": by_severity.get("war", 0),
            "total_headlines": sum(len(z["headlines"]) for z in items),
            "by_severity": dict(by_severity.most_common()),
        },
        "sources": sources[:20],
        "upstream_updated_at": _iso_or_empty(data.get("timestamp")),
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


async def get_conflict_zones() -> Dict[str, Any]:
    return await _cached_section(
        "conflicts",
        CONFLICTS_TTL_SECONDS,
        "/api/conflicts",
        None,
        _normalize_conflicts_payload,
        _empty_conflicts,
    )


# --------------------------------------------------------------------------- #
# Live broadcasts (/api/live-news)
# --------------------------------------------------------------------------- #
def _normalize_broadcast(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("name"), 120)
    url = _safe_http_url(raw.get("url"))
    if not name and not url:
        return None
    return {
        "id": _clean_text(raw.get("id"), 64) or _fallback_id("b", name, url),
        "name": name or url,
        "city": _clean_text(raw.get("city"), 80),
        "country": _clean_text(raw.get("country"), 60),
        "coords": _coords([raw.get("lat"), raw.get("lng")]),
        "url": url,
        "embed_allowed": bool(raw.get("embed_allowed")),
        "category": _clean_text(raw.get("category"), 32).lower() or "other",
        "language": _clean_text(raw.get("language"), 16).lower(),
    }


def _empty_broadcasts(error: str) -> Dict[str, Any]:
    return {
        "available": False,
        "status": error,
        "stale": False,
        "error": "OSIRIS live-broadcast feed is unavailable right now.",
        "items": [],
        "categories": [],
        "summary": {"total": 0, "by_category": {}, "embeddable": 0},
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


def _normalize_broadcasts_payload(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw_feeds = data.get("feeds")
    if not isinstance(raw_feeds, list):
        return None
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in raw_feeds:
        feed = _normalize_broadcast(raw)
        if feed is None:
            continue
        if feed["id"] in seen:
            feed["id"] = _fallback_id("b", feed["name"], feed["url"], len(items))
        seen.add(feed["id"])
        items.append(feed)
    items.sort(key=lambda f: (f["category"], f["name"].lower()))

    categories: List[str] = []
    raw_categories = data.get("categories")
    if isinstance(raw_categories, list):
        for raw_category in raw_categories:
            category = _clean_text(raw_category, 32).lower()
            if category and category not in categories:
                categories.append(category)
    for feed in items:
        if feed["category"] not in categories:
            categories.append(feed["category"])
    by_category = Counter(item["category"] for item in items)
    return {
        "available": True,
        "status": "ok",
        "stale": False,
        "error": "",
        "items": items,
        "categories": categories,
        "summary": {
            "total": len(items),
            "by_category": dict(by_category.most_common()),
            "embeddable": sum(1 for item in items if item["embed_allowed"] and item["url"]),
        },
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


async def get_live_broadcasts() -> Dict[str, Any]:
    return await _cached_section(
        "broadcasts",
        BROADCASTS_TTL_SECONDS,
        "/api/live-news",
        None,
        _normalize_broadcasts_payload,
        _empty_broadcasts,
    )


# --------------------------------------------------------------------------- #
# Country risk (/api/country-risk)
# --------------------------------------------------------------------------- #
def _normalize_country(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    code = _clean_text(raw.get("code"), 3).upper()
    if not code:
        return None
    tags: List[str] = []
    raw_tags = raw.get("tags")
    if isinstance(raw_tags, list):
        for tag in raw_tags[:8]:
            cleaned = _clean_text(tag, 40)
            if cleaned and cleaned not in tags:
                tags.append(cleaned)
    return {
        "code": code,
        "base_risk": _as_int(raw.get("base_risk"), 0, 0, 100),
        "quake_magnitude": round(_as_float(raw.get("quake_magnitude")) or 0.0, 2),
        "risk_score": _as_int(raw.get("risk_score"), 0, 0, 100),
        "risk_level": _clean_text(raw.get("risk_level"), 16).upper() or "UNKNOWN",
        "tags": tags,
        "basis": _clean_text(raw.get("basis"), 32) or "editorial",
    }


def _normalize_exchange(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("name"), 40)
    if not name:
        return None
    return {
        "name": name,
        "country": _clean_text(raw.get("country"), 8).upper(),
        "open": bool(raw.get("open")),
    }


def _empty_risk(error: str) -> Dict[str, Any]:
    return {
        "available": False,
        "status": error,
        "stale": False,
        "error": "OSIRIS country-risk feed is unavailable right now.",
        "items": [],
        "methodology": {},
        "exchanges": [],
        "open_exchanges": 0,
        "total_exchanges": 0,
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


def _normalize_risk_payload(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw_countries = data.get("countries")
    if not isinstance(raw_countries, list):
        return None
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for raw in raw_countries:
        country = _normalize_country(raw)
        if country is None or country["code"] in seen:
            continue
        seen.add(country["code"])
        items.append(country)
    items.sort(key=lambda c: (-c["risk_score"], c["code"]))

    raw_methodology = data.get("methodology") if isinstance(data.get("methodology"), dict) else {}
    methodology = {
        "basis": _clean_text(raw_methodology.get("basis"), 32),
        "summary": _clean_text(raw_methodology.get("summary"), 600),
        "baseline_reviewed": _clean_text(raw_methodology.get("baseline_reviewed"), 24),
        "countries_covered": _as_int(raw_methodology.get("countries_covered"), len(items), 0, 500),
        "observed_component": _clean_text(raw_methodology.get("observed_component"), 300),
        "quakes_available": bool(raw_methodology.get("quakes_available")),
    }

    exchanges: List[Dict[str, Any]] = []
    raw_exchanges = data.get("exchanges")
    if isinstance(raw_exchanges, list):
        for raw_exchange in raw_exchanges:
            exchange = _normalize_exchange(raw_exchange)
            if exchange is not None:
                exchanges.append(exchange)
    return {
        "available": True,
        "status": "ok",
        "stale": False,
        "error": "",
        "items": items,
        "methodology": methodology,
        "exchanges": exchanges,
        "open_exchanges": sum(1 for e in exchanges if e["open"]),
        "total_exchanges": len(exchanges),
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
    }


async def get_country_risk() -> Dict[str, Any]:
    return await _cached_section(
        "country_risk",
        RISK_TTL_SECONDS,
        "/api/country-risk",
        None,
        _normalize_risk_payload,
        _empty_risk,
    )


# --------------------------------------------------------------------------- #
# Overview (single round-trip for the UI)
# --------------------------------------------------------------------------- #
async def get_overview() -> Dict[str, Any]:
    """Fetch every World News section in parallel; partial failures degrade."""
    results = await asyncio.gather(
        get_news_feed(),
        get_world_events(),
        get_conflict_zones(),
        get_live_broadcasts(),
        get_country_risk(),
        return_exceptions=True,
    )
    specs = (
        ("news", _empty_news),
        ("events", _empty_events),
        ("conflicts", _empty_conflicts),
        ("broadcasts", _empty_broadcasts),
        ("country_risk", _empty_risk),
    )
    sections: Dict[str, Dict[str, Any]] = {}
    for (key, empty), result in zip(specs, results):
        if isinstance(result, Exception):
            logger.warning("OSIRIS overview section %s failed: %s", key, type(result).__name__)
            sections[key] = empty("section_error")
        else:
            sections[key] = result
    return {
        "available": any(bool(section.get("available")) for section in sections.values()),
        "stale": any(bool(section.get("stale")) for section in sections.values()),
        "fetched_at": _now_iso(),
        "attribution": dict(ATTRIBUTION),
        **sections,
    }
