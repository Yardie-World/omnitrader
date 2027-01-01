"""Real-time streaming ticks and strict market-session freshness helpers.

The chart workspace used to rely only on REST polls of delayed free feeds
(Yahoo Finance, free vendor tiers), which made candles lag 10-15 minutes behind
live markets.  This module keeps a small, process-local store of genuine
real-time ticks pushed over public exchange/vendor WebSockets:

* crypto  -> Binance public combined ticker stream (keyless)
* stocks/ETFs (US) -> Finnhub WebSocket (uses the configured key)
* forex / spot metals -> Twelve Data WebSocket (uses the configured key)

Futures (e.g. ``GC=F``) have no free real-time WebSocket; they intentionally
stay on the configured provider chain and are labelled DELAYED when stale.
No tick source is ever substituted for a different instrument.

The module is also the single source of truth for session-aware freshness:
weekends, US market hours/holidays and futures maintenance breaks are handled
explicitly so a closed market is not mislabelled as a delayed feed, while a
genuinely delayed feed (e.g. Yahoo GC=F) is never labelled live.

Secrets (vendor tokens, WebSocket URLs) are never logged or returned by
``status()``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.services import key_pool

logger = logging.getLogger(__name__)
settings = get_settings()

ET = ZoneInfo("America/New_York")

# NYSE full-day holidays 2024-2027 (regular session closed all day).
NYSE_HOLIDAYS = frozenset({
    # 2024
    date(2024, 1, 1), date(2024, 1, 15), date(2024, 2, 19), date(2024, 3, 29),
    date(2024, 5, 27), date(2024, 6, 19), date(2024, 7, 4), date(2024, 9, 2),
    date(2024, 11, 28), date(2024, 12, 25),
    # 2025
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
    date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 4), date(2025, 9, 1),
    date(2025, 11, 27), date(2025, 12, 25),
    # 2026
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
    # 2027
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
    date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
    date(2027, 11, 25), date(2027, 12, 24),
})

# FX / spot-metal full-day holidays (no spot-gold session on these dates):
# New Year's Day, Good Friday and Christmas Day. Cross-checked against
# TradingView OANDA:XAUUSD daily sessions 2024-2026, where the missing
# session keys fall exactly on the eves of these dates. US-only holidays
# (MLK, Presidents, Memorial, Independence, Labor, Thanksgiving) do not
# close the OTC spot-gold market and are intentionally absent.
FX_HOLIDAYS = frozenset({
    # 2024
    date(2024, 1, 1), date(2024, 3, 29), date(2024, 12, 25),
    # 2025
    date(2025, 1, 1), date(2025, 4, 18), date(2025, 12, 25),
    # 2026
    date(2026, 1, 1), date(2026, 4, 3), date(2026, 12, 25),
    # 2027
    date(2027, 1, 1), date(2027, 3, 26), date(2027, 12, 25),
    # 2028
    date(2028, 1, 1), date(2028, 4, 14), date(2028, 12, 25),
})

US_INDEX_SYMBOLS = frozenset({
    "^GSPC", "^IXIC", "^DJI", "^RUT", "^NDX", "^MID", "^DJT", "^SOX",
    "^VIX", "^TNX",
})

_US_TICKER_RE = re.compile(r"^[A-Z]{1,5}(\.[AB])?$")
_US_EQUITY_RE = re.compile(r"^[A-Z]{1,6}(\.[AB])?$")

# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #
def _et_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=ET)


def _et_seconds(dt: datetime) -> int:
    return dt.hour * 3600 + dt.minute * 60 + dt.second


def _et_at(d: date, hour: int, minute: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, hour, minute, tzinfo=ET).timestamp())


def is_us_holiday(d: date) -> bool:
    return d in NYSE_HOLIDAYS


def is_us_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in NYSE_HOLIDAYS


def _previous_us_trading_day(d: date) -> date:
    d = d - timedelta(days=1)
    while not is_us_trading_day(d):
        d -= timedelta(days=1)
    return d


def us_regular_session(now_ts: Optional[int] = None) -> bool:
    """True during the NYSE/Nasdaq regular session (09:30-16:00 ET)."""
    ts = int(now_ts if now_ts is not None else time.time())
    dt = _et_dt(ts)
    secs = _et_seconds(dt)
    return is_us_trading_day(dt.date()) and (9 * 3600 + 30 * 60) <= secs < 16 * 3600


def is_fx_trading_day(d: date) -> bool:
    """True when the OTC FX/spot-metal market holds a session on ``d``."""
    return d.weekday() < 5 and d not in FX_HOLIDAYS


def fx_market_open(now_ts: Optional[int] = None) -> bool:
    """FX/spot metals: closed Fri 17:00 ET-Sun 17:00 ET (early Sunday reopen
    for Monday's session), Mon-Fri 17:00-18:00 ET maintenance breaks and on
    FX full-day holidays (New Year's Day, Good Friday, Christmas Day)."""
    ts = int(now_ts if now_ts is not None else time.time())
    dt = _et_dt(ts)
    wd = dt.weekday()
    secs = _et_seconds(dt)
    # Daily maintenance break 17:00-18:00 ET. Sunday's 17:00-18:00 window is
    # the early FX reopen for Monday's trading day, so it falls through.
    if 17 * 3600 <= secs < 18 * 3600 and wd != 6:
        return False
    if wd == 4 and secs >= 17 * 3600:
        return False
    if wd == 5:
        return False
    if wd == 6 and secs < 17 * 3600:
        return False
    if wd == 6 and secs < 18 * 3600:
        trading_day = dt.date() + timedelta(days=1)
    else:
        trading_day = (dt + timedelta(hours=6)).date()
    return is_fx_trading_day(trading_day)


def futures_market_open(now_ts: Optional[int] = None) -> bool:
    """CME-style futures: weekend Fri 17:00 ET-Sun 18:00 ET plus Mon-Thu
    17:00-18:00 ET daily maintenance breaks."""
    ts = int(now_ts if now_ts is not None else time.time())
    dt = _et_dt(ts)
    wd = dt.weekday()
    secs = _et_seconds(dt)
    if wd == 4 and secs >= 17 * 3600:
        return False
    if wd == 5:
        return False
    if wd == 6 and secs < 18 * 3600:
        return False
    if wd in (0, 1, 2, 3) and 17 * 3600 <= secs < 18 * 3600:
        return False
    return True


def _is_us_equity(info: Dict[str, Any]) -> bool:
    ac = str(info.get("asset_class") or "").strip().lower()
    sym = str(info.get("symbol") or "").strip().upper()
    if ac == "index":
        return sym in US_INDEX_SYMBOLS
    if ac in ("stock", "etf"):
        # Plain US-listed symbols (and class A/B shares). International
        # suffixes like .HK/.DE follow their local session instead of NYSE.
        return bool(_US_EQUITY_RE.match(sym))
    return False


def _is_futures(info: Dict[str, Any]) -> bool:
    ac = str(info.get("asset_class") or "").strip().lower()
    sym = str(info.get("symbol") or "").strip().upper()
    return ac == "commodity" or sym.endswith("=F")


def freshness_tolerance(bar_seconds: int) -> int:
    """Allowed age of the newest bar relative to its session reference.

    One extra interval plus a small grace window: 1m -> 120s, 5m -> 600s,
    1h -> 3900s, 1d -> 86700s.  A 1m bar 10 minutes old is always stale.
    """
    bar = max(0, int(bar_seconds or 0))
    return bar + max(60, min(bar, 300))


def freshness_reference(info: Dict[str, Any], now_ts: Optional[int] = None) -> int:
    """Timestamp the newest bar is expected to be near, session-aware.

    * crypto trades 24/7 -> now
    * FX / spot metals -> now while open, else Friday 17:00 ET close
    * futures -> now while open, else the last maintenance/weekend break start
    * US stocks/ETFs and US indices -> now during the regular session, else
      the most recent trading day's 16:00 ET close (NYSE holidays included)
    * global indices / international listings -> now (their local session
      hours are not modelled here, so never falsely label them delayed)
    """
    ts = int(now_ts if now_ts is not None else time.time())
    ac = str(info.get("asset_class") or "").strip().lower()
    sym = str(info.get("symbol") or "").strip().upper()

    if ac == "crypto":
        return ts

    if ac == "forex":
        if fx_market_open(ts):
            return ts
        # Closed: the reference is the most recent trading day's 17:00 ET
        # close (weekends and FX full-day holidays roll back to the last open
        # trading day, e.g. New Year's Day -> Dec 31 17:00 ET).
        d = _et_dt(ts).date()
        while True:
            if is_fx_trading_day(d):
                close_ts = _et_at(d, 17)
                if close_ts <= ts:
                    return close_ts
            d -= timedelta(days=1)

    if _is_futures(info):
        dt = _et_dt(ts)
        wd = dt.weekday()
        secs = _et_seconds(dt)
        if wd == 4 and secs >= 17 * 3600:
            return _et_at(dt.date(), 17)
        if wd == 5:
            return _et_at(dt.date() - timedelta(days=1), 17)
        if wd == 6 and secs < 18 * 3600:
            return _et_at(dt.date() - timedelta(days=2), 17)
        if wd in (0, 1, 2, 3) and 17 * 3600 <= secs < 18 * 3600:
            return _et_at(dt.date(), 17)
        return ts

    if _is_us_equity(info):
        dt = _et_dt(ts)
        d = dt.date()
        secs = _et_seconds(dt)
        if is_us_trading_day(d) and (9 * 3600 + 30 * 60) <= secs < 16 * 3600:
            return ts
        if is_us_trading_day(d) and secs >= 16 * 3600:
            return _et_at(d, 16)
        return _et_at(_previous_us_trading_day(d), 16)

    return ts


def market_is_closed(info: Dict[str, Any], now_ts: Optional[int] = None) -> bool:
    ts = int(now_ts if now_ts is not None else time.time())
    return freshness_reference(info, ts) != ts


def history_is_current(
    latest_ts: int, end: Any, bar_seconds: int, *, reference_ts: Optional[int] = None
) -> bool:
    """Whether ``latest_ts`` is current relative to a session-aware reference."""
    if reference_ts is None:
        return True
    return int(latest_ts) >= int(reference_ts) - freshness_tolerance(bar_seconds)


def us_session_anchor(ts: int) -> int:
    """09:30 ET on the ET calendar day containing ``ts`` (for resampling)."""
    dt = _et_dt(ts)
    return _et_at(dt.date(), 9, 30)


def tick_market_open(info: Dict[str, Any], now_ts: Optional[int] = None) -> bool:
    ts = int(now_ts if now_ts is not None else time.time())
    ac = str(info.get("asset_class") or "").strip().lower()
    if ac == "crypto":
        return True
    if ac in ("stock", "etf"):
        return us_regular_session(ts)
    if ac == "forex":
        return fx_market_open(ts)
    if ac == "index":
        # Global indices trade in different sessions; tick freshness (<=120s)
        # is the gate here, so a closed market's stale quote is never overlaid.
        return True
    if _is_futures(info):
        return futures_market_open(ts)
    return False


# --------------------------------------------------------------------------- #
# In-memory tick store
# --------------------------------------------------------------------------- #
_ticks: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
# Per-(source, symbol) ticks so several venues (Binance / Bybit / OKX) and
# keyed providers can be shown side by side in multi-source charts.
_SOURCE_TICKS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_SOURCE_TICKS_MAX = 2048
_TICKS_MAX = 512
_TICK_MAX_AGE = 300.0
_TICK_FUTURE_SKEW = 5.0


def _to_epoch_seconds(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            v = float(text)
        except ValueError:
            # ISO-8601 timestamps (e.g. CNBC "-0500" offsets, gold-api "Z").
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            v = dt.timestamp()
    else:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
    if not math.isfinite(v) or v <= 0:
        return None
    if v > 10_000_000_000:  # milliseconds
        v /= 1000.0
    return int(v)


def _clean_symbol(symbol: Any) -> str:
    return str(symbol or "").strip().upper().replace("-", "/")


def _lookup_keys(symbol: Any) -> List[str]:
    s = _clean_symbol(symbol)
    if not s:
        return []
    keys = [s]
    if "/" in s:
        compact = s.replace("/", "")
        if compact != s:
            keys.append(compact)
    else:
        for suffix in ("USDT", "USDC", "USD"):
            if s.endswith(suffix) and len(s) > len(suffix):
                keys.append(f"{s[:-len(suffix)]}/{suffix}")
                break
    return keys


def _store_tick(
    symbol: str,
    price: Any,
    ts: Any,
    source: str,
    **extra: Any,
) -> Optional[Dict[str, Any]]:
    sym = _clean_symbol(symbol)
    if not sym:
        return None
    try:
        px = float(price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(px) or px <= 0:
        return None
    stamp = _to_epoch_seconds(ts)
    if stamp is None:
        return None
    now = time.time()
    if stamp > now + _TICK_FUTURE_SKEW or now - stamp > _TICK_MAX_AGE:
        return None
    source_name = str(source or "live")
    tick: Dict[str, Any] = {
        "symbol": sym,
        "price": px,
        "ts": int(stamp),
        "source": source_name,
        "received_at": now,
    }
    for key in ("open", "high", "low", "bid", "ask"):
        value = extra.get(key)
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num) and num > 0:
            tick[key] = num
    for key in ("volume",):
        value = extra.get(key)
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num) and num >= 0:
            tick[key] = num
    for key in ("change_pct",):
        value = extra.get(key)
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num):
            tick[key] = num

    # The same instrument can be addressed as a pair (BTC/USDT) or compact
    # (BTCUSDT). Collapse aliases to one canonical key so an older print can
    # never shadow a newer one through a different spelling.
    aliases = _lookup_keys(sym)
    canonical = next((k for k in aliases if "/" in k), aliases[0])

    # Per-source store: reject only an older print from the *same* source so
    # each venue/provider keeps its own latest quote even when another source
    # is ahead by a second.
    src_aliases = [f"{source_name}|{k}" for k in aliases]
    prev_src_ts = max(
        (int((_SOURCE_TICKS.get(k) or {}).get("ts") or 0) for k in src_aliases),
        default=0,
    )
    if prev_src_ts > int(stamp):
        return None
    for key in src_aliases:
        _SOURCE_TICKS.pop(key, None)
    src_key = f"{source_name}|{canonical}"
    _SOURCE_TICKS[src_key] = dict(tick)
    _SOURCE_TICKS.move_to_end(src_key)
    while len(_SOURCE_TICKS) > _SOURCE_TICKS_MAX:
        _SOURCE_TICKS.popitem(last=False)

    # Headline tick: an older print from another venue is kept in the
    # per-source store above but never regresses the shared primary tick.
    if any(
        int((_ticks.get(key) or {}).get("ts") or 0) > int(stamp)
        for key in aliases
    ):
        return None
    for key in aliases:
        _ticks.pop(key, None)
    _ticks[sym] = tick
    _ticks.move_to_end(sym)
    while len(_ticks) > _TICKS_MAX:
        _ticks.popitem(last=False)
    return dict(tick)


store_tick = _store_tick


def get_tick(symbol: str, source: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if source:
        src = str(source).strip().lower()
        if src not in ("", "auto"):
            for key in _lookup_keys(symbol):
                tick = _SOURCE_TICKS.get(f"{src}|{key}")
                if tick is not None:
                    return dict(tick)
            return None
    for key in _lookup_keys(symbol):
        tick = _ticks.get(key)
        if tick is not None:
            return dict(tick)
    return None


# Sources that can be requested explicitly for charts/multi-chart panels.
SOURCE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "binance": ("binance",),
    "bybit": ("bybit",),
    "okx": ("okx",),
    "twelvedata": ("twelvedata",),
    "finnhub": ("finnhub",),
    # Keyless tape: Swissquote public BBO (spot metals + FX, ~2s) is the
    # fastest source, with gold-api and CNBC as always-on fallbacks.
    "keyless": ("swissquote", "goldapi", "cnbc"),
    "tape": ("swissquote", "goldapi", "cnbc"),
    "swissquote": ("swissquote",),
    "cnbc": ("cnbc",),
    "goldapi": ("goldapi",),
}


def get_tick_for_source(symbol: str, source: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Latest tick for a requested source ('auto' = headline across venues).

    Keyless requests pick the newest of Swissquote (spot metals + FX), gold-api
    (spot metals) and CNBC (FX/indices/futures/stocks). Explicit venues return
    only their own tick so a Binance panel and a Bybit panel never silently
    show each other's price.
    """
    src = str(source or "").strip().lower()
    if src in ("", "auto"):
        return get_tick(symbol)
    names = SOURCE_ALIASES.get(src)
    if not names:
        return get_tick(symbol)
    best: Optional[Dict[str, Any]] = None
    for name in names:
        tick = get_tick(symbol, name)
        if tick is not None and (
            best is None or int(tick.get("ts") or 0) > int(best.get("ts") or 0)
        ):
            best = tick
    return best


def clear_ticks() -> None:
    _ticks.clear()
    _SOURCE_TICKS.clear()


def tick_is_fresh(
    tick: Optional[Dict[str, Any]],
    info: Dict[str, Any],
    bar_seconds: int = 60,
    now_ts: Optional[int] = None,
) -> bool:
    if not isinstance(tick, dict):
        return False
    try:
        price = float(tick.get("price") or 0.0)
        stamp = int(tick.get("ts") or 0)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(price) or price <= 0 or stamp <= 0:
        return False
    now = int(now_ts if now_ts is not None else time.time())
    if stamp > now + _TICK_FUTURE_SKEW:
        return False
    max_age = max(15, min(120, int(bar_seconds or 0)))
    # OTC FX / spot-metal feeds (Swissquote BBO, Twelve Data, gold-api, CNBC)
    # can pause between prints in quiet periods; keep overlaying their last
    # tick for up to 3 minutes instead of flipping the chart to DELAYED on 1m bars.
    if str((info or {}).get("asset_class") or "").strip().lower() == "forex":
        max_age = max(max_age, 180)
    if now - stamp > max_age:
        return False
    return tick_market_open(info, now)


def is_tick_usable(
    tick: Optional[Dict[str, Any]],
    info: Dict[str, Any],
    bar_seconds: int = 60,
    now_ts: Optional[int] = None,
) -> bool:
    return tick_is_fresh(tick, info, bar_seconds, now_ts)


# --------------------------------------------------------------------------- #
# WebSocket interest tracking (LRU bounded per feed)
# --------------------------------------------------------------------------- #
_FEED_CAPS = {"crypto": 60, "stocks": 50, "forex": 12}
# Crypto: Binance public WebSocket is primary (keyless, deepest ticker stream).
# If it is geo-blocked/unreachable or goes silent, rotate to these keyless
# venues automatically so charts keep streaming.
CRYPTO_PROVIDERS = ("binance", "bybit", "okx")
CRYPTO_STALE_SECONDS = 75.0
_INTERESTS: Dict[str, "OrderedDict[str, bool]"] = {
    "crypto": OrderedDict(),
    "stocks": OrderedDict(),
    "forex": OrderedDict(),
}
_FEED_TASKS: List[asyncio.Task] = []
_RUNNING = False
_FEED_STATE: Dict[str, Dict[str, Any]] = {
    "crypto": {
        "connected": False,
        "last_tick_at": None,
        "last_error": None,
        "reconnects": 0,
        "provider": "binance",
        "failovers": 0,
    },
    "crypto_bybit": {
        "connected": False,
        "last_tick_at": None,
        "last_error": None,
        "reconnects": 0,
        "provider": "bybit",
    },
    "crypto_okx": {
        "connected": False,
        "last_tick_at": None,
        "last_error": None,
        "reconnects": 0,
        "provider": "okx",
    },
    "stocks": {
        "connected": False,
        "last_tick_at": None,
        "last_error": None,
        "reconnects": 0,
        "provider": "finnhub",
        "failovers": 0,
    },
    "forex": {
        "connected": False,
        "last_tick_at": None,
        "last_error": None,
        "reconnects": 0,
        "provider": "twelvedata",
        "failovers": 0,
    },
}


def _crypto_canonical(symbol: str) -> str:
    s = _clean_symbol(symbol)
    if "/" in s:
        return s
    for suffix in ("USDT", "USDC", "USD"):
        if s.endswith(suffix) and len(s) > len(suffix):
            return f"{s[:-len(suffix)]}/{suffix}"
    return s


def _fx_canonical(symbol: str) -> str:
    return str(symbol or "").strip().upper().replace("/", "")


def _fx_wire(canonical: str) -> str:
    s = str(canonical or "").strip().upper()
    if "/" in s:
        return s
    if len(s) == 6:
        return f"{s[:3]}/{s[3:]}"
    return s


def _interest_lru(feed: str, key: str) -> bool:
    if not key:
        return False
    store = _INTERESTS[feed]
    if key in store:
        store.move_to_end(key)
        return False
    store[key] = True
    cap = _FEED_CAPS[feed]
    while len(store) > cap:
        store.popitem(last=False)
    return True


def note_interest(info_or_symbol: Any) -> Optional[str]:
    """Record that a chart/quote/screener is showing this instrument.

    Moves the symbol to the MRU end of its feed's bounded subscription set and
    returns the feed bucket (or ``None`` when the instrument has no streaming
    source, e.g. futures ``GC=F``).
    """
    if isinstance(info_or_symbol, dict):
        info = info_or_symbol
    else:
        sym = str(info_or_symbol or "").strip().upper()
        try:
            from app.services import chart_data

            info = chart_data.describe(sym)
        except Exception:
            ac = "crypto" if "/" in sym else "commodity" if sym.endswith("=F") else "index" if sym.startswith("^") else "stock"
            info = {"symbol": sym, "asset_class": ac}
    ac = str(info.get("asset_class") or "").strip().lower()
    sym = str(info.get("symbol") or "").strip().upper()
    if ac == "crypto":
        _interest_lru("crypto", _crypto_canonical(sym))
        return "crypto"
    if ac in ("stock", "etf"):
        if _US_TICKER_RE.match(sym):
            _interest_lru("stocks", sym)
            return "stocks"
        return None
    if ac == "forex":
        _interest_lru("forex", _fx_canonical(sym))
        return "forex"
    # Commodity futures and indices have no free real-time stream here.
    return None


def _interest_bucket(feed: str) -> str:
    """All crypto venue feeds share the same symbol interest set."""
    return "crypto" if str(feed).startswith("crypto") else feed


def _desired(feed: str) -> Tuple[str, ...]:
    return tuple(sorted(_INTERESTS[_interest_bucket(feed)].keys()))


# --------------------------------------------------------------------------- #
# Pure message handlers (easy to unit-test without network)
# --------------------------------------------------------------------------- #
def _load_json(message: Any) -> Any:
    if isinstance(message, (bytes, bytearray)):
        message = message.decode("utf-8", "replace")
    if isinstance(message, str):
        try:
            return json.loads(message)
        except (TypeError, ValueError):
            return None
    return message


def _crypto_pair_to_symbol(pair: Any) -> Optional[str]:
    raw = re.sub(r"[^A-Z0-9]", "", str(pair or "").upper())
    if not raw:
        return None
    for suffix in ("USDT", "USDC", "USD"):
        if raw.endswith(suffix) and len(raw) > len(suffix):
            return f"{raw[:-len(suffix)]}/{suffix}"
    return raw


def _handle_binance_message(message: Any) -> Optional[Dict[str, Any]]:
    payload = _load_json(message)
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    stream = str(payload.get("stream") or "")
    pair = data.get("s")
    if not pair and stream:
        pair = stream.split("@")[0]
    symbol = _crypto_pair_to_symbol(pair)
    if not symbol:
        return None
    price = data.get("c")
    stamp_raw = data.get("E") or data.get("T")
    stamp = _to_epoch_seconds(stamp_raw)
    return _store_tick(
        symbol,
        price,
        stamp,
        "binance",
        open=data.get("o"),
        high=data.get("h"),
        low=data.get("l"),
        volume=data.get("v"),
        change_pct=data.get("P"),
    )


def _handle_finnhub_message(message: Any) -> List[Dict[str, Any]]:
    payload = _load_json(message)
    if not isinstance(payload, dict) or payload.get("type") != "trade":
        return []
    out: List[Dict[str, Any]] = []
    data = payload.get("data")
    if not isinstance(data, list):
        return out
    for item in data:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("s") or "").strip().upper()
        if not sym:
            continue
        tick = _store_tick(sym, item.get("p"), item.get("t"), "finnhub")
        if tick is not None:
            out.append(tick)
    return out


def _handle_twelvedata_message(message: Any) -> Optional[Dict[str, Any]]:
    payload = _load_json(message)
    if not isinstance(payload, dict) or payload.get("event") != "price":
        return None
    sym = _fx_canonical(str(payload.get("symbol") or ""))
    if not sym:
        return None
    stamp = payload.get("timestamp")
    if stamp is None:
        stamp = payload.get("ts")
    return _store_tick(sym, payload.get("price"), stamp, "twelvedata")


def _handle_bybit_message(message: Any) -> List[Dict[str, Any]]:
    """Bybit v5 public ticker push -> live_feed tick store (keyless fallback)."""
    payload = _load_json(message)
    if not isinstance(payload, dict):
        return []
    topic = str(payload.get("topic") or "")
    if not topic.startswith("tickers."):
        return []
    data = payload.get("data")
    rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    stamp_raw = payload.get("ts")
    out: List[Dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        raw_sym = item.get("symbol") or topic.split(".", 1)[1]
        symbol = _crypto_pair_to_symbol(raw_sym)
        if not symbol:
            continue
        price = item.get("lastPrice") or item.get("markPrice")
        if price in (None, ""):
            continue
        extra: Dict[str, Any] = {}
        # Spot tickers expose prevPrice24h/price24hPcnt; derivatives expose
        # highPrice24h/lowPrice24h and volume24h too.
        for src, dst in (
            ("prevPrice24h", "open"),
            ("highPrice24h", "high"),
            ("lowPrice24h", "low"),
            ("volume24h", "volume"),
        ):
            if item.get(src) not in (None, ""):
                extra[dst] = item.get(src)
        pct = item.get("price24hPcnt")
        if pct not in (None, ""):
            try:
                extra["change_pct"] = float(pct) * 100.0
            except (TypeError, ValueError):
                pass
        tick = _store_tick(symbol, price, item.get("ts") or stamp_raw, "bybit", **extra)
        if tick is not None:
            out.append(tick)
    return out


def _handle_okx_message(message: Any) -> List[Dict[str, Any]]:
    """OKX v5 public ticker push -> live_feed tick store (keyless fallback)."""
    payload = _load_json(message)
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    stamp_raw = payload.get("ts")
    out: List[Dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        raw_sym = item.get("instId")
        if not raw_sym:
            continue
        symbol = _crypto_pair_to_symbol(raw_sym)
        if not symbol:
            continue
        price = item.get("last")
        if price in (None, ""):
            continue
        extra: Dict[str, Any] = {}
        for src, dst in (
            ("open24h", "open"),
            ("high24h", "high"),
            ("low24h", "low"),
            ("vol24h", "volume"),
        ):
            if item.get(src) not in (None, ""):
                extra[dst] = item.get(src)
        open_px = item.get("open24h")
        try:
            if open_px not in (None, "") and float(open_px) > 0 and price not in (None, ""):
                extra["change_pct"] = (float(price) / float(open_px) - 1.0) * 100.0
        except (TypeError, ValueError):
            pass
        tick = _store_tick(symbol, price, item.get("ts") or stamp_raw, "okx", **extra)
        if tick is not None:
            out.append(tick)
    return out


# --------------------------------------------------------------------------- #
# WebSocket feed loops
# --------------------------------------------------------------------------- #
async def _open_ws(url: str, **kwargs: Any) -> Any:
    """Open a WebSocket client (indirection point for tests)."""
    import websockets

    return await websockets.connect(
        url,
        ping_interval=20,
        ping_timeout=20,
        close_timeout=2,
        max_size=2 ** 20,
        **kwargs,
    )


def _binance_url(desired: Tuple[str, ...]) -> str:
    streams = []
    for symbol in desired:
        pair = str(symbol).replace("/", "").lower()
        if pair:
            streams.append(f"{pair}@ticker")
    return "wss://stream.binance.com:9443/stream?streams=" + "/".join(streams)


def _static_ws_key(base: str) -> str:
    keys = key_pool.keys_for(base)
    return keys[0] if keys else str(getattr(settings, base, "") or "")


def _finnhub_url(token: Optional[str] = None) -> str:
    key = token if token is not None else _static_ws_key("FINNHUB_API_KEY")
    return f"wss://ws.finnhub.io?token={key}"


def _twelvedata_url(token: Optional[str] = None) -> str:
    key = token if token is not None else _static_ws_key("TWELVEDATA_API_KEY")
    return f"wss://ws.twelvedata.com/v1/quotes/price?apikey={key}"


def _bybit_url() -> str:
    # Keyless public spot ticker stream (Bybit v5).
    return "wss://stream.bybit.com/v5/public/spot"


def _bybit_subscribe(desired: Tuple[str, ...]) -> str:
    args = [f"tickers.{str(s).replace('/', '').upper()}" for s in desired if s]
    return json.dumps({"op": "subscribe", "args": args})


def _okx_url() -> str:
    # Keyless public ticker channel (OKX v5).
    return "wss://ws.okx.com:8443/ws/v5/public"


def _okx_subscribe(desired: Tuple[str, ...]) -> str:
    args = [{"channel": "tickers", "instId": str(s).replace("/", "-").upper()} for s in desired if s]
    return json.dumps({"op": "subscribe", "args": args})


def _ws_failure_status(exc: BaseException) -> Optional[int]:
    """Extract an HTTP handshake status from a WebSocket connect failure."""
    for value in (
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
        getattr(getattr(exc, "response", None), "status", None),
    ):
        if isinstance(value, int) and value in (401, 403, 429):
            return value
    return None


def _ws_retry_after(exc: BaseException) -> Optional[str]:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    try:
        return headers.get("retry-after") if headers is not None else None
    except Exception:
        return None


async def _close_ws(ws: Any) -> None:
    try:
        close = getattr(ws, "close", None)
        if close is not None:
            result = close()
            if asyncio.iscoroutine(result):
                await result
    except Exception:
        pass


async def _pump_feed(
    feed: str,
    ws: Any,
    snapshot: Tuple[str, ...],
    handler: Any,
) -> bool:
    """Receive messages until the connection fails or the subscription changes.

    Returns ``True`` when the desired subscription set changed (caller should
    reconnect and resubscribe), otherwise propagates the connection error.
    """
    state = _FEED_STATE[feed]
    recv_task: Optional[asyncio.Task] = asyncio.create_task(ws.recv())
    last_message_at = time.time()
    try:
        while _RUNNING:
            done, _ = await asyncio.wait({recv_task}, timeout=2.0)
            if _desired(feed) != snapshot:
                return True
            if recv_task in done:
                message = recv_task.result()
                last_message_at = time.time()
                result = handler(message)
                if result:
                    state["last_tick_at"] = int(time.time())
                recv_task = asyncio.create_task(ws.recv())
            elif _interest_bucket(feed) == "crypto" and time.time() - last_message_at > CRYPTO_STALE_SECONDS:
                # Connected but silent for over a minute: reconnect (and, after
                # repeated silence, rotate to the next keyless venue).
                raise TimeoutError(f"{feed} stream silent for >{int(CRYPTO_STALE_SECONDS)}s")
        return False
    finally:
        if not recv_task.done():
            recv_task.cancel()
            await asyncio.gather(recv_task, return_exceptions=True)


async def _run_feed(feed: str) -> None:
    state = _FEED_STATE[feed]
    backoff = 1.0
    has_connected = False
    while _RUNNING:
        desired = _desired(feed)
        if not desired:
            state["connected"] = False
            await asyncio.sleep(0.5)
            backoff = 1.0
            continue
        key_base = "FINNHUB_API_KEY" if feed == "stocks" else "TWELVEDATA_API_KEY"
        key: Optional[str] = None
        if feed in ("stocks", "forex"):
            key = key_pool.next_key(key_base)
            if not key:
                state["connected"] = False
                await asyncio.sleep(2.0)
                continue
        provider = str(state.get("provider") or "")
        if feed == "crypto":
            if provider not in CRYPTO_PROVIDERS:
                provider = CRYPTO_PROVIDERS[0]
            state["provider"] = provider
        elif feed in ("crypto_bybit", "crypto_okx"):
            provider = "bybit" if feed == "crypto_bybit" else "okx"
            state["provider"] = provider
        ws: Any = None
        intentional = False
        try:
            if feed in ("crypto", "crypto_bybit", "crypto_okx"):
                if provider == "binance":
                    ws = await _open_ws(_binance_url(desired))
                    handler = _handle_binance_message
                elif provider == "bybit":
                    ws = await _open_ws(_bybit_url())
                    await ws.send(_bybit_subscribe(desired))
                    handler = _handle_bybit_message
                else:
                    ws = await _open_ws(_okx_url())
                    await ws.send(_okx_subscribe(desired))
                    handler = _handle_okx_message
            elif feed == "stocks":
                ws = await _open_ws(_finnhub_url(key))
                for sym in desired:
                    await ws.send(json.dumps({"type": "subscribe", "symbol": sym}))
                handler = _handle_finnhub_message
            else:
                ws = await _open_ws(_twelvedata_url(key))
                await ws.send(json.dumps({
                    "action": "subscribe",
                    "params": {"symbols": ",".join(_fx_wire(s) for s in desired)},
                }))
                handler = _handle_twelvedata_message
            state["connected"] = True
            state["last_error"] = None
            if has_connected:
                state["reconnects"] = int(state.get("reconnects") or 0) + 1
            has_connected = True
            backoff = 1.0
            logger.debug("Live feed %s connected (%d interests)", feed, len(desired))
            changed = await _pump_feed(feed, ws, desired, handler)
            if changed:
                intentional = True
                state["reconnects"] = int(state.get("reconnects") or 0) + 1
                logger.debug("Live feed %s subscriptions changed; reconnecting", feed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never log URLs/tokens
            state["connected"] = False
            state["last_error"] = type(exc).__name__
            if feed == "crypto":
                # Rotate to the next keyless venue when a provider fails to
                # connect or goes silent (e.g. geo-blocked Binance endpoint).
                idx = CRYPTO_PROVIDERS.index(provider) if provider in CRYPTO_PROVIDERS else 0
                next_provider = CRYPTO_PROVIDERS[(idx + 1) % len(CRYPTO_PROVIDERS)]
                if not intentional:
                    state["provider"] = next_provider
                    state["failovers"] = int(state.get("failovers") or 0) + 1
                logger.debug(
                    "Crypto feed %s failed (%s); next provider %s",
                    provider, type(exc).__name__, next_provider,
                )
            elif key and feed in ("stocks", "forex"):
                handshake_status = _ws_failure_status(exc)
                if handshake_status is not None:
                    key_pool.note_failure(
                        key_base,
                        key,
                        status_code=handshake_status,
                        retry_after=_ws_retry_after(exc),
                    )
            logger.debug("Live feed %s disconnected: %s", feed, type(exc).__name__)
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2.0)
        finally:
            state["connected"] = False
            if ws is not None:
                await _close_ws(ws)
        if intentional:
            await asyncio.sleep(0.05)
    state["connected"] = False


async def start() -> bool:
    """Start the streaming feeds. Lazy/no-op in tests or when live data is off."""
    global _RUNNING, _FEED_TASKS
    if settings.ENVIRONMENT == "test" or not settings.ENABLE_LIVE_DATA:
        return False
    if _RUNNING and any(not task.done() for task in _FEED_TASKS):
        return False
    _RUNNING = True
    _FEED_TASKS = [
        asyncio.create_task(_run_feed(feed), name=f"live-feed-{feed}")
        for feed in ("crypto", "crypto_bybit", "crypto_okx", "stocks", "forex")
    ]
    logger.info("Live tick feeds started (binance+bybit+okx crypto venues, stocks, forex)")
    return True


async def stop() -> None:
    global _RUNNING, _FEED_TASKS
    _RUNNING = False
    tasks = list(_FEED_TASKS)
    _FEED_TASKS = []
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    for state in _FEED_STATE.values():
        state["connected"] = False


def status() -> Dict[str, Any]:
    """Secret-free live feed health snapshot for /api/chart/live/status."""
    enabled = bool(settings.ENABLE_LIVE_DATA and settings.ENVIRONMENT != "test")
    feeds: Dict[str, Any] = {}
    key_envs = {"stocks": "FINNHUB_API_KEY", "forex": "TWELVEDATA_API_KEY"}
    for feed, label in (("crypto", "binance"), ("stocks", "finnhub"), ("forex", "twelvedata")):
        state = _FEED_STATE.get(feed) or {}
        key_env = key_envs.get(feed)
        provider = str(state.get("provider") or label)
        entry: Dict[str, Any] = {
            "provider": provider,
            "connected": bool(state.get("connected")),
            "interests": len(_INTERESTS.get(feed) or {}),
            "cap": _FEED_CAPS[feed],
            "keys_configured": len(key_pool.keys_for(key_env)) if key_env else 0,
            "keys_available": key_pool.available_count(key_env) if key_env else 0,
            "last_tick_at": state.get("last_tick_at"),
            "last_error": state.get("last_error"),
            "reconnects": int(state.get("reconnects") or 0),
        }
        if feed == "crypto":
            entry["primary"] = CRYPTO_PROVIDERS[0]
            entry["fallbacks"] = [p for p in CRYPTO_PROVIDERS if p != provider]
            entry["failovers"] = int(state.get("failovers") or 0)
            venues: Dict[str, Any] = {}
            for venue, state_key in (
                ("binance", "crypto"),
                ("bybit", "crypto_bybit"),
                ("okx", "crypto_okx"),
            ):
                st = _FEED_STATE.get(state_key) or {}
                is_primary_state = state_key == "crypto"
                connected = bool(st.get("connected")) and (provider == venue if is_primary_state else True)
                if not is_primary_state and provider == venue and state.get("connected"):
                    connected = True
                venues[venue] = {
                    "connected": connected,
                    "last_tick_at": st.get("last_tick_at"),
                    "last_error": st.get("last_error"),
                    "reconnects": int(st.get("reconnects") or 0),
                }
            entry["venues"] = venues
        feeds[feed] = entry
    return {
        "enabled": enabled,
        "running": bool(_RUNNING and any(not t.done() for t in _FEED_TASKS)),
        "feeds": feeds,
        "tick_count": len(_ticks),
    }
