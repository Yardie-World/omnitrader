"""Keyless real-time tape aggregator for the chart workspace.

Two keyless real-time feeds fill the gaps left by the keyed WebSockets
(Finnhub stocks, Twelve Data FX) without spending any vendor credits:

* **CNBC quote cache** — US stocks/ETFs, global indices, front-month futures
  and FX pairs (majors, crosses and USD-base pairs). One batched request covers
  every symbol currently on screen.
* **gold-api.com** — real-time spot XAU/XAG/XPT/XPD prices (the instrument that
  spot-metal charts actually track, unlike COMEX futures).

Quotes are written into the existing ``live_feed`` tick store (source ``cnbc``
/ ``goldapi``) so the chart's forming candle, header price and watchlist rows
update live through the same tick-overlay path as Binance/Finnhub/Twelve Data.
Only symbols recently viewed in the workspace are polled (bounded LRU), and a
new interest wakes the poller immediately.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import get_settings
from app.services import live_feed, providers
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

CNBC_URL = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
GOLD_API_URL = "https://api.gold-api.com/price/{code}"
POLL_SECONDS = 8.0
MAX_INTERESTS = 80
HTTP_TIMEOUT = 6.0

_INTERESTS: "OrderedDict[str, Optional[str]]" = OrderedDict()
_WAKE: Optional[asyncio.Event] = None
_TASK: Optional[asyncio.Task] = None
_RUNNING = False
_CLIENT: Optional[httpx.AsyncClient] = None
_CLIENT_LOOP: Any = None
_STATE: Dict[str, Any] = {
    "last_poll_at": None,
    "last_ok_at": None,
    "last_error": None,
    "polls": 0,
    "ticks": 0,
    "cnbc_symbols": 0,
    "gold_symbols": 0,
}

# Spot metals use gold-api (spot price), not CNBC/FX proxies.
_SPOT_METALS: Dict[str, str] = {
    "XAUUSD": "XAU", "XAGUSD": "XAG", "XPTUSD": "XPT", "XPDUSD": "XPD",
}
_METAL_BASES = frozenset({"XAU", "XAG", "XPT", "XPD"})

# Verified CNBC quote symbols (front-month futures, indices, 10Y yield).
_INDEX_MAP: Dict[str, str] = {
    "^GSPC": ".SPX", "^IXIC": ".IXIC", "^DJI": ".DJI", "^RUT": ".RUT",
    "^NDX": ".NDX", "^VIX": ".VIX", "^TNX": "US10Y",
    "^FTSE": ".FTSE", "^GDAXI": ".GDAXI", "^FCHI": ".FCHI",
    "^STOXX50E": ".STOXX50E", "^N225": ".N225", "^HSI": ".HSI",
    "^AXJO": ".AXJO", "^KS11": ".KS11", "^NSEI": ".NSEI", "^TWII": ".TWII",
    "^STI": ".STI", "^KLSE": ".KLSE", "^MXX": ".MXX", "^BVSP": ".BVSP",
}
_FUTURES_MAP: Dict[str, str] = {
    "GC=F": "@GC.1", "SI=F": "@SI.1", "PL=F": "@PL.1", "PA=F": "@PA.1",
    "HG=F": "@HG.1", "CL=F": "@CL.1", "BZ=F": "@LCO.1", "NG=F": "@NG.1",
    "HO=F": "@HO.1", "RB=F": "@RB.1", "OJ=F": "@OJ.1", "KC=F": "@KC.1",
    "SB=F": "@SB.1", "CC=F": "@CC.1", "CT=F": "@CT.1",
}
_FX_CCY = set(providers._FX_CODES) | {"CZK", "HUF"}


def _clean_symbol(symbol: Any) -> str:
    return str(symbol or "").strip().upper()


def cnbc_symbol_for(symbol: str, asset_class: Optional[str] = None) -> Optional[str]:
    """Map a platform symbol to its keyless CNBC quote symbol (or None)."""
    sym = _clean_symbol(symbol)
    if not sym or sym in _SPOT_METALS:
        return None
    if sym in _INDEX_MAP:
        return _INDEX_MAP[sym]
    if sym in _FUTURES_MAP:
        return _FUTURES_MAP[sym]
    if "/" in sym:
        return None  # crypto is covered by Binance WebSocket/CCXT already
    ac = (asset_class or "").strip().lower()
    core = sym.replace("=X", "")
    if (
        (ac == "forex" or (ac == "" and len(core) == 6 and core.isalpha()))
        and len(core) == 6
        and core.isalpha()
        and core[:3] in _FX_CCY
        and core[3:] in _FX_CCY
        and core[:3] not in _METAL_BASES
        and core[3:] not in _METAL_BASES
    ):
        base, quote = core[:3], core[3:]
        if base == "USD":
            return f"{quote}="
        if quote == "USD":
            return f"{base}="
        return f"{base}{quote}="
    if ac in ("stock", "etf") or (ac == "" and sym.isalpha() and len(sym) <= 5):
        # Plain US tickers (AAPL, SPY, ...) work directly on CNBC.
        if sym.isalpha() and 1 <= len(sym) <= 5:
            return sym
    return None


def _parse_num(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "").replace("+", "")
    if not text or text.upper() in ("N/A", "NA", "NAN", "--", "-"):
        return None
    try:
        num = float(text)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _parse_time(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        # CNBC sometimes sends offsets without a colon (e.g. -0500).
        try:
            head, _, tail = text.rpartition("-")
            if tail.isdigit() and len(tail) == 4:
                dt = datetime.fromisoformat(f"{head}-{tail[:2]}:{tail[2:]}")
            else:
                return None
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return int(dt.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def parse_cnbc_quote(row: Any) -> Optional[Dict[str, Any]]:
    """Normalize one CNBC FormattedQuote row (returns None for placeholders)."""
    if not isinstance(row, dict):
        return None
    sym = _clean_symbol(row.get("symbol"))
    price = _parse_num(row.get("last"))
    if not sym or price is None or price <= 0:
        return None
    ts = _parse_time(row.get("last_time"))
    if ts is None:
        return None
    return {
        "cnbc_symbol": sym,
        "price": price,
        "ts": ts,
        "open": _parse_num(row.get("open")),
        "high": _parse_num(row.get("high")),
        "low": _parse_num(row.get("low")),
        "change_pct": _parse_num(row.get("change_pct")),
        "volume": _parse_num(row.get("volume")) or 0.0,
        "real_time": str(row.get("realTime") or "").lower() == "true",
    }


def parse_gold_quote(symbol: str, payload: Any) -> Optional[Dict[str, Any]]:
    """Normalize a gold-api.com price response into a tick dict."""
    if not isinstance(payload, dict):
        return None
    price = _parse_num(payload.get("price"))
    if price is None or price <= 0:
        return None
    ts = _parse_time(payload.get("updatedAt")) or int(time.time())
    return {"symbol": _clean_symbol(symbol), "price": price, "ts": ts, "source": "goldapi"}


def _get_client() -> httpx.AsyncClient:
    global _CLIENT, _CLIENT_LOOP
    loop = asyncio.get_running_loop()
    client = _CLIENT
    if client is None or _CLIENT_LOOP is not loop or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(HTTP_TIMEOUT, connect=min(3.0, HTTP_TIMEOUT)),
            follow_redirects=False,
            verify=providers.shared_ssl_context(),
            headers={"User-Agent": "Mozilla/5.0 OmniTrader/1.0", "Accept": "application/json"},
        )
        _CLIENT = client
        _CLIENT_LOOP = loop
    return client


async def _fetch_cnbc(mapping: Dict[str, str]) -> List[Tuple[str, Dict[str, Any]]]:
    """Fetch CNBC quotes for {platform_symbol: cnbc_symbol}; returns parsed rows."""
    if not mapping:
        return []
    reverse = {v: k for k, v in mapping.items()}
    try:
        client = _get_client()
        resp = await asyncio.wait_for(
            client.get(
                CNBC_URL,
                params={
                    "symbols": "|".join(sorted(set(mapping.values()))),
                    "requestMethod": "itv",
                    "noform": "1",
                    "partnerId": "2",
                    "fund": "1",
                    "exthrs": "1",
                    "output": "json",
                },
            ),
            timeout=HTTP_TIMEOUT,
        )
        if resp.status_code != 200:
            logger.debug("CNBC quote cache returned HTTP %s", resp.status_code)
            return []
        payload = resp.json()
    except Exception as exc:
        logger.debug("CNBC quote fetch failed: %s", mask_secret(str(exc)))
        return []
    result = payload.get("FormattedQuoteResult") if isinstance(payload, dict) else None
    rows = result.get("FormattedQuote") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return []
    out: List[Tuple[str, Dict[str, Any]]] = []
    for row in rows:
        parsed = parse_cnbc_quote(row)
        if not parsed:
            continue
        platform_sym = reverse.get(parsed["cnbc_symbol"])
        if platform_sym:
            out.append((platform_sym, parsed))
    return out


async def _fetch_gold(symbol: str) -> Optional[Dict[str, Any]]:
    code = _SPOT_METALS.get(symbol)
    if not code:
        return None
    try:
        client = _get_client()
        resp = await asyncio.wait_for(
            client.get(GOLD_API_URL.format(code=code)), timeout=HTTP_TIMEOUT
        )
        if resp.status_code != 200:
            return None
        return parse_gold_quote(symbol, resp.json())
    except Exception as exc:
        logger.debug("gold-api fetch failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


def note_interest(symbol: Any, asset_class: Optional[str] = None) -> None:
    """Remember a symbol the workspace is showing (bounded LRU; wakes poller)."""
    sym = _clean_symbol(symbol)
    if not sym:
        return
    is_new = sym not in _INTERESTS
    if not is_new:
        _INTERESTS.move_to_end(sym)
        if asset_class:
            _INTERESTS[sym] = str(asset_class)
        return
    _INTERESTS[sym] = str(asset_class) if asset_class else None
    while len(_INTERESTS) > MAX_INTERESTS:
        _INTERESTS.popitem(last=False)
    wake = _WAKE
    if is_new and wake is not None:
        try:
            loop = asyncio.get_running_loop()
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:
            try:
                wake.set()
            except Exception:
                pass


async def poll_once() -> int:
    """Poll every active interest once; returns number of ticks stored."""
    snapshot = list(_INTERESTS.items())
    now = time.time()
    _STATE["last_poll_at"] = int(now)
    _STATE["polls"] = int(_STATE.get("polls") or 0) + 1
    mapping: Dict[str, str] = {}
    gold_syms: List[str] = []
    for sym, ac in snapshot:
        if sym in _SPOT_METALS:
            gold_syms.append(sym)
            continue
        cnbc = cnbc_symbol_for(sym, ac)
        if cnbc:
            mapping[sym] = cnbc
    _STATE["cnbc_symbols"] = len(mapping)
    _STATE["gold_symbols"] = len(gold_syms)

    stored = 0
    if mapping:
        try:
            rows = await _fetch_cnbc(mapping)
        except Exception as exc:  # pragma: no cover - defensive
            rows = []
            _STATE["last_error"] = type(exc).__name__
        for platform_sym, quote in rows:
            tick = live_feed.store_tick(
                platform_sym,
                quote["price"],
                quote["ts"],
                "cnbc",
                open=quote.get("open"),
                high=quote.get("high"),
                low=quote.get("low"),
                volume=quote.get("volume"),
                change_pct=quote.get("change_pct"),
            )
            if tick is not None:
                stored += 1
    if gold_syms:
        results = await asyncio.gather(*(_fetch_gold(s) for s in gold_syms), return_exceptions=True)
        now_ts = int(time.time())
        for result in results:
            if not isinstance(result, dict):
                continue
            sym = result["symbol"]
            existing = live_feed.get_tick(sym)
            if existing and str(existing.get("source") or "") != "goldapi":
                try:
                    age = now_ts - int(existing.get("ts") or 0)
                except (TypeError, ValueError):
                    age = 999
                if 0 <= age <= 100:
                    # Keep the OHLCV provider's own real-time ticks (e.g.
                    # Twelve Data WS) so the forming candle does not mix two
                    # spot venues; gold-api remains the fallback when that feed
                    # is absent or stale.
                    continue
            tick = live_feed.store_tick(
                sym, result["price"], result["ts"], "goldapi"
            )
            if tick is not None:
                stored += 1
    _STATE["ticks"] = int(_STATE.get("ticks") or 0) + stored
    if stored:
        _STATE["last_ok_at"] = int(now)
        _STATE["last_error"] = None
    return stored


async def _run_loop() -> None:
    while _RUNNING:
        try:
            await poll_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            _STATE["last_error"] = type(exc).__name__
            logger.debug("realtime tape poll failed: %s", mask_secret(str(exc)))
        wake = _WAKE
        try:
            if wake is not None:
                await asyncio.wait_for(wake.wait(), timeout=POLL_SECONDS)
                wake.clear()
            else:
                await asyncio.sleep(POLL_SECONDS)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            raise


async def start() -> bool:
    """Start the keyless tape poller (no-op in tests or with live data off)."""
    global _RUNNING, _TASK, _WAKE
    if settings.ENVIRONMENT == "test" or not settings.ENABLE_LIVE_DATA:
        return False
    if _RUNNING and _TASK is not None and not _TASK.done():
        return False
    _RUNNING = True
    _WAKE = asyncio.Event()
    _TASK = asyncio.create_task(_run_loop(), name="realtime-tape")
    logger.info("Keyless real-time tape started (CNBC + gold-api)")
    return True


async def stop() -> None:
    global _RUNNING, _TASK, _WAKE, _CLIENT, _CLIENT_LOOP
    _RUNNING = False
    task = _TASK
    _TASK = None
    if task is not None:
        task.cancel()
        try:
            await asyncio.gather(task, return_exceptions=True)
        except Exception:
            pass
    _WAKE = None
    client = _CLIENT
    _CLIENT = None
    _CLIENT_LOOP = None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception:
            pass


def clear() -> None:
    """Test helper: forget interests, state and ticks (does not close client)."""
    _INTERESTS.clear()
    _STATE.update({
        "last_poll_at": None, "last_ok_at": None, "last_error": None,
        "polls": 0, "ticks": 0, "cnbc_symbols": 0, "gold_symbols": 0,
    })


def status() -> Dict[str, Any]:
    """Secret-free status for diagnostics/UI."""
    return {
        "running": bool(_RUNNING and _TASK is not None and not _TASK.done()),
        "interests": len(_INTERESTS),
        "max_interests": MAX_INTERESTS,
        "poll_seconds": POLL_SECONDS,
        "sources": ["cnbc", "goldapi"],
        "cnbc_symbols": int(_STATE.get("cnbc_symbols") or 0),
        "gold_symbols": int(_STATE.get("gold_symbols") or 0),
        "polls": int(_STATE.get("polls") or 0),
        "ticks": int(_STATE.get("ticks") or 0),
        "last_poll_at": _STATE.get("last_poll_at"),
        "last_ok_at": _STATE.get("last_ok_at"),
        "last_error": _STATE.get("last_error"),
        "note": "Keyless CNBC quote cache + gold-api spot metals; only symbols recently viewed in the chart workspace are polled.",
    }
