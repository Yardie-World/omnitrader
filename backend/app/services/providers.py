"""Keyed, documented market-data providers (Massive/Polygon, Twelve Data,
Alpaca, Tiingo, Alpha Vantage) plus Finnhub quote refinement.

Each returns the platform's standard OHLCV/quote shapes, or ``None`` when the
provider is not configured, unreachable, or sends an unexpected payload, so
callers can simply try the next source. Every bar is validated (finite,
positive, OHLC-consistent, sorted, de-duplicated) before it leaves this module
- a vendor shape change produces a clean fallback, never corrupt candles.

Yahoo Finance (unofficial keyless) and CCXT (direct exchange APIs) live in
``market_data.py`` / ``chart_data.py``. ``provider_specs()`` is the single
source of truth for "which global feeds does this install actually have?",
exposed through ``GET /api/chart/sources`` so the UI can be honest about
coverage, and ``DATA_FEED_POLICY=official`` excludes unofficial endpoints.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import get_settings
from app.services import key_pool
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

_SYMBOL_RE = re.compile(r"^[\^A-Z0-9][A-Z0-9./=\-]{0,19}$")

# Alpha Vantage intraday intervals it actually supports (plus "1d" daily).
_AV_INTRADAY = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "60min"}

# Massive (formerly Polygon.io) - new canonical host first, legacy host second.
_MASSIVE_BASES = ("https://api.massive.com", "https://api.polygon.io")
_POLYGON_INTERVALS = {
    "1m": (1, "minute"), "5m": (5, "minute"), "15m": (15, "minute"), "30m": (30, "minute"),
    "1h": (1, "hour"), "1d": (1, "day"), "1w": (1, "week"), "1M": (1, "month"),
}

# Twelve Data interval names (verified against /time_series).
_TWELVEDATA_INTERVALS = {
    "1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h",
    "4h": "4h", "1d": "1day", "1w": "1week", "1M": "1month",
}
_TWELVEDATA_INTERVAL_SECONDS = {
    "1min": 60, "5min": 300, "15min": 900, "30min": 1800, "1h": 3600,
    "4h": 14400, "1day": 86400, "1week": 604800, "1month": 2592000,
}


def _twelvedata_outputsize(td_interval: str, start: str, end: str) -> int:
    """Bar count that covers a bounded date window without requesting 5000 rows."""
    try:
        day0 = date.fromisoformat(str(start)[:10])
        day1 = date.fromisoformat(str(end)[:10])
        span_days = max(1, (day1 - day0).days + 1)
    except ValueError:
        return 500
    seconds = _TWELVEDATA_INTERVAL_SECONDS.get(td_interval, 86400)
    if seconds >= 86400:
        bars = span_days * 5 // 7 + 20  # daily+ bars only print on trading days
    else:
        bars = span_days * 86400 // seconds + 20
    return max(30, min(5000, int(bars)))

# Twelve Data exchange names for common Yahoo-style suffixes. International
# listings are fetched as ``symbol=<local ticker>&exchange=<name>``.
_TWELVEDATA_SUFFIX_EXCHANGE = {
    ".DE": "XETR", ".F": "FSX", ".SG": "XSTU", ".MU": "Munich", ".BE": "XBER",
    ".DU": "XDUS", ".HM": "XHAM", ".HA": "XHAN",
    ".HK": "HKEX",
    ".L": "LSE",
    ".PA": "Euronext", ".AS": "Euronext", ".BR": "Euronext", ".LS": "Euronext",
    ".MI": "MTA", ".MC": "BME",
    ".ST": "OMX", ".OL": "OSE", ".CO": "OMXC", ".HE": "OMXH",
    ".SW": "SIX", ".VI": "VSE",
    ".TO": "TSX", ".V": "TSXV", ".NE": "NEO",
    ".T": "JPX",
    ".SS": "SSE", ".SZ": "SZSE",
    ".AX": "ASX", ".NZ": "NZX",
    ".KS": "KRX", ".KQ": "KOSDAQ",
    ".TW": "TWSE", ".TWO": "TPEX",
    ".NS": "NSE", ".BO": "BSE",
    ".SA": "Bovespa", ".MX": "BMV", ".SI": "SGX", ".JK": "IDX", ".KL": "MYX",
    ".BK": "SET", ".JSE": "JSE", ".TA": "TASE", ".IR": "ISE", ".IS": "BIST",
    ".WA": "GPW",
}
_TWELVEDATA_SUFFIXES_BY_LEN = tuple(sorted(_TWELVEDATA_SUFFIX_EXCHANGE, key=len, reverse=True))
_FX_CODES = frozenset({
    "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SEK", "NOK",
    "DKK", "PLN", "MXN", "CNY", "HKD", "SGD", "ZAR", "TRY", "INR", "BRL", "KRW",
    # Precious metals trade as FX-style spot pairs on the feeds we use.
    "XAU", "XAG", "XPT", "XPD",
})

# Alpaca Market Data timeframes and valid stock feed values.
_ALPACA_TIMEFRAMES = {
    "1m": "1Min", "5m": "5Min", "15m": "15Min", "30m": "30Min",
    "1h": "1Hour", "4h": "4Hour", "1d": "1Day", "1w": "1Week", "1M": "1Month",
}
_ALPACA_FEEDS = frozenset({"iex", "sip", "delayed_sip", "otc", "boats"})


_PROVIDER_KEY_ENV: Dict[str, str] = {
    "polygon": "POLYGON_API_KEY",
    "twelvedata": "TWELVEDATA_API_KEY",
    "tiingo": "TIINGO_TOKEN",
    "alphavantage": "ALPHAVANTAGE_KEY",
    "finnhub": "FINNHUB_API_KEY",
}


def _provider_keys(pid: str) -> List[str]:
    env = _PROVIDER_KEY_ENV.get(pid)
    return key_pool.attempt_keys(env) if env else []


def _provider_has_key(pid: str) -> bool:
    env = _PROVIDER_KEY_ENV.get(pid)
    return key_pool.has_keys(env) if env else False


def _mark_key_failure(
    pid: str,
    key: str,
    *,
    status_code: Optional[int] = None,
    retry_after: Any = None,
    reason: Optional[str] = None,
    text: str = "",
) -> None:
    env = _PROVIDER_KEY_ENV.get(pid)
    if env:
        key_pool.note_failure(
            env,
            key,
            status_code=status_code,
            retry_after=retry_after,
            reason=reason,
            text=text,
        )


def _rate_limit_headers(resp: Any) -> Optional[str]:
    try:
        return resp.headers.get("retry-after")
    except Exception:
        return None


def _key_error_text(payload: Any, *, error_key: str = "message") -> str:
    if not isinstance(payload, dict):
        return ""
    parts = [
        str(payload.get(error_key) or ""),
        str(payload.get("error") or ""),
        str(payload.get("detail") or ""),
        str(payload.get("Note") or ""),
        str(payload.get("Information") or ""),
        str(payload.get("code") or ""),
    ]
    return " ".join(parts)


def configured_providers() -> List[str]:
    """Ids of keyed providers that have credentials configured, in priority order."""
    out: List[str] = []
    if _provider_has_key("polygon"):
        out.append("polygon")
    if _provider_has_key("twelvedata"):
        out.append("twelvedata")
    if settings.ALPACA_API_KEY and settings.ALPACA_SECRET:
        out.append("alpaca")
    if _provider_has_key("tiingo"):
        out.append("tiingo")
    if _provider_has_key("alphavantage"):
        out.append("alphavantage")
    return out


# Providers that deliver near-real-time data (as opposed to delayed free tiers).
# Massive/Polygon's free tier is ~15-min delayed, so it is NOT listed here.
_REALTIME_PROVIDERS = frozenset({"twelvedata", "alpaca"})

# Asset classes each keyed OHLCV feed can actually serve (mirrors the guards in
# the fetch functions below). Used by the chart chain to skip a provider that
# would only return ``None`` after a wasted request slot/timeout.
_PROVIDER_ASSET_CLASSES: Dict[str, frozenset] = {
    "polygon": frozenset({"stock", "etf", "forex", "crypto"}),
    "twelvedata": frozenset({"stock", "etf", "forex", "crypto"}),
    "alpaca": frozenset({"stock", "etf", "crypto"}),
    "tiingo": frozenset({"stock", "etf", "forex"}),
    "alphavantage": frozenset({"stock", "etf", "forex", "crypto"}),
}

# Vendors that answered HTTP 429 (or an explicit rate-limit message) are not
# contacted again until this monotonic deadline; the chart chain checks this
# before scheduling calls so a throttled free key does not stall/duplicate work.
_RATE_LIMIT_UNTIL: Dict[str, float] = {}
RATE_LIMIT_BACKOFF_SECONDS = 60.0


def _note_rate_limit(pid: str, resp: Optional[httpx.Response] = None) -> None:
    """Record a vendor throttle so later chain calls skip it for a while."""
    delay = RATE_LIMIT_BACKOFF_SECONDS
    if resp is not None:
        raw = resp.headers.get("retry-after")
        if raw:
            try:
                parsed = float(raw)
                if math.isfinite(parsed) and parsed > 0:
                    delay = min(max(parsed, 5.0), 3600.0)
            except ValueError:
                pass
    _RATE_LIMIT_UNTIL[pid] = time.monotonic() + delay


def rate_limit_remaining(pid: str) -> float:
    """Seconds until ``pid`` may be called again (0 when not throttled).

    A provider is only skipped when an explicit provider-level backoff is
    active or when every configured key is cooling; if one key is throttled
    the next request rotates to another healthy key instead.
    """
    remaining = max(0.0, _RATE_LIMIT_UNTIL.get(pid, 0.0) - time.monotonic())
    env = _PROVIDER_KEY_ENV.get(pid)
    if env:
        remaining = max(remaining, key_pool.provider_cooldown_remaining(env))
    return remaining


def clear_rate_limits() -> None:
    """Forget throttled providers (called from chart cache reset/tests)."""
    _RATE_LIMIT_UNTIL.clear()
    for env in _PROVIDER_KEY_ENV.values():
        key_pool.clear_cooldowns(env)


def provider_supports(pid: str, asset_class: Optional[str], symbol: Optional[str] = None) -> bool:
    """Cheap no-network check whether a keyed feed can serve this instrument.

    Mirrors the symbol/asset guards inside each provider fetch so the chain
    never spends latency or quota on calls that would return ``None`` (indices
    and futures have no keyed OHLCV coverage; Alpaca crypto is ``BASE/USD``
    only; Alpha Vantage crypto pairs have no symbol mapping here).
    """
    ac = (asset_class or "").strip().lower()
    if ac not in _PROVIDER_ASSET_CLASSES.get(pid, ()):
        return False
    s = (symbol or "").strip().upper()
    if pid == "alpaca":
        if "/" in s:
            base, _, quote = s.partition("/")
            return quote == "USD" and bool(re.fullmatch(r"[A-Z0-9]{2,10}", base))
        return bool(re.fullmatch(r"[A-Z]{1,5}", s))
    if pid == "polygon":
        if "/" in s and not _is_forex_symbol(s):
            return False  # crypto pair: _polygon_ticker has no valid X:/C: mapping
        return _polygon_ticker(s) is not None
    if pid == "tiingo":
        return not s.startswith("^") and not s.endswith("=F")
    if pid == "alphavantage" and ac == "crypto" and "/" in s:
        return False
    return True


def realtime_providers() -> frozenset:
    """Provider ids whose feed is real-time; used to prefer them for intraday."""
    return _REALTIME_PROVIDERS


def provider_specs() -> List[Dict[str, Any]]:
    """Declarative description of every market-data feed this platform can use.

    ``configured`` is credential availability (Yahoo/CCXT/synthetic need none),
    ``enabled`` folds in the live-data master switch and feed policy,
    ``asset_classes`` states what the feed actually covers, ``official`` marks
    documented/licensed APIs and direct exchange APIs (the only upstreams used
    when ``DATA_FEED_POLICY=official``), and ``policy_blocked`` marks a feed
    that exists but is excluded by the active policy.
    """
    live = bool(settings.ENABLE_LIVE_DATA)
    official_only = settings.feed_policy == "official"

    def _spec(
        *,
        id: str,
        label: str,
        kind: str,
        asset_classes: List[str],
        coverage: str,
        configured: bool,
        enabled: bool,
        docs: str,
        official: bool,
        policy_blocked: bool = False,
        note: str = "",
    ) -> Dict[str, Any]:
        return {
            "id": id,
            "label": label,
            "kind": kind,
            "asset_classes": asset_classes,
            "coverage": coverage,
            "configured": configured,
            "enabled": enabled,
            "docs": docs,
            "official": official,
            "policy_blocked": policy_blocked,
            "note": note,
        }

    alpaca_configured = bool(settings.ALPACA_API_KEY and settings.ALPACA_SECRET)
    polygon_configured = _provider_has_key("polygon")
    twelvedata_configured = _provider_has_key("twelvedata")
    tiingo_configured = _provider_has_key("tiingo")
    alphavantage_configured = _provider_has_key("alphavantage")
    finnhub_configured = _provider_has_key("finnhub")
    return [
        _spec(
            id="polygon",
            label="Massive (formerly Polygon.io)",
            kind="keyed",
            asset_classes=["stock", "etf", "forex", "crypto"],
            coverage="US equities/ETFs, forex + spot metals (C:EURUSD, C:XAUUSD) and crypto via ticker mapping (Massive REST API)",
            configured=polygon_configured,
            enabled=live and polygon_configured,
            docs="https://massive.com",
            official=True,
        ),
        _spec(
            id="twelvedata",
            label="Twelve Data",
            kind="keyed",
            asset_classes=["stock", "etf", "forex", "crypto"],
            coverage="Global equities/ETFs on 250+ exchanges (exchange-qualified symbols), forex and crypto",
            configured=twelvedata_configured,
            enabled=live and twelvedata_configured,
            docs="https://twelvedata.com",
            official=True,
        ),
        _spec(
            id="alpaca",
            label="Alpaca Market Data",
            kind="keyed",
            asset_classes=["stock", "etf", "crypto"],
            coverage=(
                "Official Alpaca data API: US stocks/ETFs (feed="
                f"{(settings.ALPACA_DATA_FEED or 'iex').strip().lower() or 'iex'}) and USD crypto pairs"
            ),
            configured=alpaca_configured,
            enabled=live and alpaca_configured,
            docs="https://docs.alpaca.markets/docs/about-market-data-api",
            official=True,
        ),
        _spec(
            id="tiingo",
            label="Tiingo",
            kind="keyed",
            asset_classes=["stock", "etf", "forex"],
            coverage="Global end-of-day equities/ETF and FX (incl. spot metals)",
            configured=tiingo_configured,
            enabled=live and tiingo_configured,
            docs="https://www.tiingo.com",
            official=True,
        ),
        _spec(
            id="alphavantage",
            label="Alpha Vantage",
            kind="keyed",
            asset_classes=["stock", "etf", "forex", "crypto"],
            coverage="Global equities + FX + crypto, intraday and daily",
            configured=alphavantage_configured,
            enabled=live and alphavantage_configured,
            docs="https://www.alphavantage.co",
            official=True,
        ),
        _spec(
            id="finnhub",
            label="Finnhub",
            kind="keyed",
            asset_classes=["stock", "etf", "forex", "crypto"],
            coverage="Real-time quotes (used for quote refinement)",
            configured=finnhub_configured,
            enabled=live and finnhub_configured,
            docs="https://finnhub.io",
            official=True,
        ),
        _spec(
            id="yahoo",
            label="Yahoo Finance (unofficial)",
            kind="keyless",
            asset_classes=["stock", "etf", "index", "commodity", "forex", "crypto"],
            coverage="Global exchanges (.L .DE .PA .T .HK .SS .AX …), indices, futures, FX, crypto",
            configured=True,
            enabled=live and not official_only,
            docs="https://finance.yahoo.com",
            official=False,
            policy_blocked=official_only,
            note=(
                "Unofficial keyless endpoint — excluded by DATA_FEED_POLICY=official"
                if official_only
                else "Unofficial keyless endpoint — can rate-limit or change shape; configure a keyed feed for stability"
            ),
        ),
        _spec(
            id="ccxt",
            label="CCXT crypto exchanges",
            kind="keyless",
            asset_classes=["crypto"],
            coverage="Direct public market-data APIs of Binance, Kraken, Coinbase, Bybit, OKX, KuCoin",
            configured=True,
            enabled=live,
            docs="https://docs.ccxt.com",
            official=True,
            note="Calls each venue's public exchange API through CCXT; the winning venue is shown on the badge",
        ),
        _spec(
            id="synthetic",
            label="Deterministic simulator",
            kind="fallback",
            asset_classes=["stock", "etf", "index", "commodity", "forex", "crypto"],
            coverage="Offline reproducible bars seeded per symbol — never live data",
            configured=True,
            enabled=True,
            docs="",
            official=False,
            note="Offline deterministic fallback — always labelled SYNTHETIC DATA",
        ),
    ]


def _safe_symbol(symbol: str) -> str:
    s = (symbol or "").strip().upper()
    if not _SYMBOL_RE.match(s):
        raise ValueError(f"Invalid symbol: {symbol!r}")
    return s


# --------------------------------------------------------------------------- #
# Shared HTTP transport
# --------------------------------------------------------------------------- #
# Constructing ``httpx.AsyncClient()`` with default TLS loads certifi's CA
# bundle synchronously (~0.8 s on Windows here). Creating a fresh client per
# provider call froze the serving event loop for seconds during a cold quote
# batch, making /api/health time out. One SSL context is built once at
# startup, and one keep-alive AsyncClient is reused per event loop.
_SSL_CONTEXT: Any = None
_SHARED_CLIENT: Optional[httpx.AsyncClient] = None
_SHARED_CLIENT_LOOP: Any = None
_SHARED_CLIENT_TIMEOUT: Optional[float] = None


def shared_ssl_context() -> Any:
    """Return the process-wide TLS context for outbound vendor requests."""
    global _SSL_CONTEXT
    ctx = _SSL_CONTEXT
    if ctx is None:
        ctx = httpx.create_ssl_context()
        _SSL_CONTEXT = ctx
    return ctx


def preload_provider_clients() -> None:  # pragma: no cover - startup path
    """Build provider TLS config synchronously before the app serves traffic."""
    try:
        shared_ssl_context()
    except Exception as exc:
        logger.debug("Provider TLS preload skipped: %s", mask_secret(str(exc)))


class _SharedClientHandle:
    """Async-context handle around the shared client whose exit is a no-op.

    Provider code uses ``async with _client() as client:`` expecting each block
    to own its client. The shared client must outlive the block so its
    keep-alive pool is actually reused: entering hands back the raw
    ``httpx.AsyncClient`` and exiting leaves it open. Timeout/closed/aclose are
    delegated for callers and tests that inspect the factory result directly.
    """

    def __init__(self, client: httpx.AsyncClient):
        self._client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._client

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    @property
    def timeout(self) -> httpx.Timeout:
        return self._client.timeout

    @property
    def is_closed(self) -> bool:
        return self._client.is_closed

    async def aclose(self) -> None:
        await close_provider_clients()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def _shared_client() -> httpx.AsyncClient:
    global _SHARED_CLIENT, _SHARED_CLIENT_LOOP, _SHARED_CLIENT_TIMEOUT
    total = float(settings.DATA_TIMEOUT_SECONDS)
    loop = asyncio.get_running_loop()
    client = _SHARED_CLIENT
    if (
        client is None
        or _SHARED_CLIENT_LOOP is not loop
        or _SHARED_CLIENT_TIMEOUT != total
        or client.is_closed
    ):
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(total, connect=min(3.0, total)),
            follow_redirects=False,
            verify=shared_ssl_context(),
            limits=httpx.Limits(
                max_connections=40, max_keepalive_connections=20, keepalive_expiry=30.0
            ),
        )
        _SHARED_CLIENT = client
        _SHARED_CLIENT_LOOP = loop
        _SHARED_CLIENT_TIMEOUT = total
    return client


def _client() -> Any:
    """HTTP client factory (single seam so tests can inject a mock transport).

    The connect timeout is capped tighter than the read timeout so a vendor
    host that blackholes TCP (DNS resolves, SYN dropped) fails over quickly
    instead of holding a chart/quote request for the full data timeout.

    The returned handle is an async context manager that yields the per-loop
    shared ``httpx.AsyncClient`` and leaves it open on exit.
    """
    return _SharedClientHandle(_shared_client())


async def close_provider_clients() -> None:
    """Close the shared provider client (API shutdown / test cleanup)."""
    global _SHARED_CLIENT, _SHARED_CLIENT_LOOP, _SHARED_CLIENT_TIMEOUT
    client = _SHARED_CLIENT
    _SHARED_CLIENT = None
    _SHARED_CLIENT_LOOP = None
    _SHARED_CLIENT_TIMEOUT = None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception:  # pragma: no cover - best effort
            pass


def _json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return None


def _parse_dt(value: Any) -> Optional[int]:
    """Parse a vendor timestamp (ISO date/time, naive treated as UTC) to unix seconds."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(dt.timestamp())


def _clean_bars(rows: Any) -> Optional[List[Dict[str, Any]]]:
    """Validate/normalize provider bars.

    Drops malformed rows (missing fields, non-finite or non-positive prices,
    negative/invalid volume), normalizes high/low to encompass open/close,
    de-duplicates by timestamp (last wins) and sorts ascending. Returns
    ``None`` when nothing valid remains so callers fall through cleanly.
    """
    if not isinstance(rows, list):
        return None
    by_ts: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            ts = int(row["ts"])
            o = float(row["open"])
            h = float(row["high"])
            l = float(row["low"])
            c = float(row["close"])
            raw_v = row.get("volume", 0.0)
            v = 0.0 if raw_v in (None, "") else float(raw_v)
        except (KeyError, TypeError, ValueError):
            continue
        if ts <= 0 or not all(math.isfinite(x) for x in (o, h, l, c, v)):
            continue
        if min(o, h, l, c) <= 0 or v < 0:
            continue
        h = max(h, o, l, c)
        l = min(l, o, h, c)
        date_s = str(row.get("date") or "")[:10]
        if len(date_s) != 10 or date_s[4] != "-" or date_s[7] != "-":
            date_s = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        by_ts[ts] = {
            "date": date_s, "ts": ts,
            "open": o, "high": h, "low": l, "close": c, "volume": v,
        }
    if not by_ts:
        return None
    return [by_ts[t] for t in sorted(by_ts)]


# --------------------------------------------------------------------------- #
# Massive / Polygon.io
# --------------------------------------------------------------------------- #
def _is_forex_symbol(symbol: str) -> bool:
    """True for 6-letter FX-style pairs, including spot metals (XAUUSD)."""
    core = symbol.replace("/", "").replace("=X", "")
    return (
        len(core) == 6
        and core.isalpha()
        and core[:3] in _FX_CODES
        and core[3:] in _FX_CODES
    )


def _polygon_ticker(symbol: str) -> Optional[str]:
    """Map a platform symbol to a Massive/Polygon aggregate ticker.

    Forex and spot metals live under the ``C:`` prefix (``C:EURUSD``,
    ``C:XAUUSD``); US/other listed instruments are plain tickers. Indices and
    futures (``^``/``=F``) have no entitlement on the free tier and are skipped
    so the chain moves on instead of erroring.
    """
    s = _safe_symbol(symbol)
    if s.startswith("^") or s.endswith("=F") or ":" in s:
        return None
    if _is_forex_symbol(s):
        return f"C:{s.replace('/', '').replace('=X', '')}"
    return s


async def polygon_ohlcv(symbol: str, start: str, end: str, interval: str = "1d") -> Optional[List[Dict[str, Any]]]:
    """Adjusted aggregates from Massive (canonical ``api.massive.com``).

    Falls back to the legacy ``api.polygon.io`` host when the new host is
    unreachable or rejects the request; API keys keep working on the new host.
    """
    keys = _provider_keys("polygon")
    if not keys:
        return None
    ticker = _polygon_ticker(symbol)
    if ticker is None:
        return None
    mult = _POLYGON_INTERVALS.get(interval)
    if mult is None:
        return None
    path = f"/v2/aggs/ticker/{ticker}/range/{mult[0]}/{mult[1]}/{start}/{end}"
    try:
        async with _client() as client:
            for key in keys:
                try_next_key = False
                for base in _MASSIVE_BASES:
                    try:
                        resp = await client.get(
                            f"{base}{path}",
                            params={"adjusted": "true", "sort": "desc", "apiKey": key},
                        )
                    except httpx.HTTPError as exc:
                        logger.debug("Massive/Polygon request failed on %s: %s", base, mask_secret(str(exc)))
                        continue
                    if resp.status_code == 429:
                        _mark_key_failure(
                            "polygon", key, status_code=429,
                            retry_after=_rate_limit_headers(resp),
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        break
                    if resp.status_code in (401, 403):
                        _mark_key_failure(
                            "polygon", key, status_code=resp.status_code,
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        continue
                    if resp.status_code != 200:
                        logger.debug("Massive/Polygon %s returned HTTP %s", base, resp.status_code)
                        continue
                    payload = _json(resp)
                    if not isinstance(payload, dict):
                        return None
                    results = payload.get("results")
                    rows: List[Dict[str, Any]] = []
                    if isinstance(results, list):
                        for r in results:
                            if not isinstance(r, dict):
                                continue
                            try:
                                t = float(r["t"])
                            except (KeyError, TypeError, ValueError):
                                continue
                            if not math.isfinite(t) or t <= 0:
                                continue
                            rows.append({
                                "ts": int(t // 1000),
                                "open": r.get("o"), "high": r.get("h"),
                                "low": r.get("l"), "close": r.get("c"),
                                "volume": r.get("v", 0.0),
                            })
                    return _clean_bars(rows)
                if try_next_key:
                    continue
                return None
    except Exception as exc:
        logger.debug("Massive/Polygon fetch failed: %s", mask_secret(str(exc)))
        return None
    return None


# --------------------------------------------------------------------------- #
# Twelve Data
# --------------------------------------------------------------------------- #
def _twelvedata_symbol(
    symbol: str, asset_class: Optional[str] = None
) -> Optional[Tuple[str, Optional[str]]]:
    """Map a platform symbol to Twelve Data ``(symbol, exchange)``.

    US tickers pass through as-is; international listings with a known exchange
    suffix become ``local_ticker`` + exchange name (e.g. ``0700.HK`` ->
    ``("0700", "HKEX")``); FX pairs become ``BASE/QUOTE``; crypto pairs keep
    their slash form. Indices, futures and unknown suffixes return ``None`` so
    the feed chain falls through honestly.
    """
    s = _safe_symbol(symbol)
    ac = (asset_class or "").strip().lower()
    if not ac:
        if "/" in s or "-" in s:
            sep = "/" if "/" in s else "-"
            a, _, b = s.partition(sep)
            ac = "forex" if len(a) == 3 and len(b) == 3 and a in _FX_CODES and b in _FX_CODES else "crypto"
        elif s.endswith("=X"):
            ac = "forex"
        elif s.endswith("=F") or s.startswith("^"):
            return None
        else:
            ac = "stock"
    if ac == "forex":
        raw = s[:-2] if s.endswith("=X") else s
        raw = raw.replace("/", "").replace("-", "")
        if len(raw) != 6 or not raw.isalpha():
            return None
        base, quote = raw[:3], raw[3:]
        if base == quote or base not in _FX_CODES or quote not in _FX_CODES:
            return None
        return f"{base}/{quote}", None
    if ac == "crypto":
        raw = s.replace("-", "/") if ("-" in s and "/" not in s) else s
        if "/" in raw:
            base, _, quote = raw.partition("/")
            if base and quote and base.isalnum() and quote.isalnum():
                return f"{base}/{quote}", None
            return None
        for suffix in ("USDT", "USDC", "USD", "EUR", "BTC", "ETH", "BNB"):
            if raw.endswith(suffix) and len(raw) > len(suffix):
                return f"{raw[:-len(suffix)]}/{suffix}", None
        return None
    if ac not in ("stock", "etf"):
        return None
    for suffix in _TWELVEDATA_SUFFIXES_BY_LEN:
        if s.endswith(suffix):
            base = s[: -len(suffix)]
            if not base or not re.fullmatch(r"[A-Z0-9]{1,10}", base):
                return None
            return base, _TWELVEDATA_SUFFIX_EXCHANGE[suffix]
    if re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", s):
        return s, None
    return None


async def twelvedata_ohlcv(
    symbol: str,
    interval: str = "1d",
    asset_class: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Twelve Data ``/time_series`` (documented, licensed global market data API).

    When ``start``/``end`` bounds are supplied (quote/screener paths), the
    request asks only for that window with a bounded ``outputsize`` instead of
    the 5000-row default, keeping payloads small and preserving daily quota.
    """
    mapped = _twelvedata_symbol(symbol, asset_class)
    td_interval = _TWELVEDATA_INTERVALS.get(interval)
    if mapped is None or td_interval is None:
        return None
    keys = _provider_keys("twelvedata")
    if not keys:
        return None
    base_symbol, exchange = mapped
    bounded = bool(start and end)
    # Twelve Data's free plan lists major coins as BASE/USD, while our catalog
    # uses BASE/USDT. Retry the USD pair so crypto daily history is not lost.
    candidates = [base_symbol]
    if base_symbol.endswith("/USDT"):
        candidates.append(base_symbol[:-1])

    def _classify_td_failure(
        key: str,
        resp: Any,
        payload: Any = None,
        *,
        status_code: Optional[int] = None,
    ) -> bool:
        """Cool this key and return True when another key may succeed."""
        msg = str(payload.get("message") or "") if isinstance(payload, dict) else ""
        err_code = payload.get("code") if isinstance(payload, dict) else None
        lower = f"{msg} {err_code or ''}".lower()
        code_auth = err_code in (401, "401", 403, "403") or any(
            tok in lower for tok in ("invalid api key", "invalid key", "unauthorized", "forbidden")
        )
        code_rate = err_code in (429, "429") or any(
            tok in lower
            for tok in ("credits", "rate limit", "too many requests", "api limit", "limit reached")
        )
        if status_code is None and isinstance(payload, dict):
            try:
                status_code = int(err_code) if err_code is not None else None
            except (TypeError, ValueError):
                status_code = None
        if code_auth or status_code in (401, 403):
            _mark_key_failure("twelvedata", key, status_code=401 if status_code not in (403,) else 403, reason="auth", text=lower)
            return True
        if code_rate or status_code == 429:
            _mark_key_failure(
                "twelvedata", key, status_code=429,
                retry_after=_rate_limit_headers(resp), text=lower,
            )
            return True
        return False

    try:
        async with _client() as client:
            for key in keys:
                failed_key = False
                for td_symbol in candidates:
                    params: Dict[str, str] = {
                        "symbol": td_symbol,
                        "interval": td_interval,
                        "outputsize": (
                            str(_twelvedata_outputsize(td_interval, str(start), str(end)))
                            if bounded
                            else "5000"
                        ),
                        "order": "asc",
                        "timezone": "UTC",
                        "apikey": key,
                    }
                    if bounded:
                        params["start_date"] = str(start)[:10]
                        params["end_date"] = str(end)[:10]
                    if exchange:
                        params["exchange"] = exchange
                    if "/" not in td_symbol:
                        params["adjust"] = "all"
                    resp = await client.get("https://api.twelvedata.com/time_series", params=params)
                    if resp.status_code != 200:
                        if resp.status_code == 429 or resp.status_code in (401, 403):
                            _classify_td_failure(
                                key, resp,
                                _json(resp),
                                status_code=resp.status_code,
                            )
                            failed_key = True
                            break  # key-specific failure: rotate key, not symbol
                        logger.debug("Twelve Data %s returned HTTP %s", td_symbol, resp.status_code)
                        continue
                    payload = _json(resp)
                    if not isinstance(payload, dict) or payload.get("status") != "ok":
                        msg = payload.get("message") if isinstance(payload, dict) else None
                        # Twelve Data reports exhausted credits / throttling (and
                        # invalid keys) as HTTP 200 with an error body: cool this
                        # key and immediately try the next configured key.
                        if _classify_td_failure(key, resp, payload):
                            failed_key = True
                            break
                        logger.debug("Twelve Data %s rejected: %s", td_symbol, str(msg)[:120])
                        continue
                    values = payload.get("values")
                    if not isinstance(values, list):
                        continue
                    rows: List[Dict[str, Any]] = []
                    for item in values:
                        if not isinstance(item, dict):
                            continue
                        stamp = item.get("datetime")
                        ts = _parse_dt(stamp)
                        if ts is None:
                            continue
                        rows.append({
                            "date": str(stamp)[:10], "ts": ts,
                            "open": item.get("open"), "high": item.get("high"),
                            "low": item.get("low"), "close": item.get("close"),
                            "volume": item.get("volume", 0.0),
                        })
                    cleaned = _clean_bars(rows)
                    if cleaned:
                        return cleaned
                if not failed_key:
                    return None
        return None
    except Exception as exc:
        logger.debug("Twelve Data fetch failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Alpaca Market Data (reuses the Alpaca broker keys)
# --------------------------------------------------------------------------- #
async def alpaca_ohlcv(
    symbol: str, start: str, end: str, interval: str = "1d"
) -> Optional[List[Dict[str, Any]]]:
    """Official Alpaca Market Data bars.

    US stocks/ETFs use ``/v2/stocks/bars`` (plain ``[A-Z]{1,5}`` tickers, IEX
    feed by default, SIP when configured); crypto uses
    ``/v1beta3/crypto/us/bars`` and only ``BASE/USD`` pairs.
    """
    if not (settings.ALPACA_API_KEY and settings.ALPACA_SECRET):
        return None
    symbol = _safe_symbol(symbol)
    timeframe = _ALPACA_TIMEFRAMES.get(interval)
    if timeframe is None:
        return None
    try:
        day0 = date.fromisoformat(str(start)[:10])
        day1 = date.fromisoformat(str(end)[:10]) + timedelta(days=1)
    except ValueError:
        return None
    start_iso = f"{day0.isoformat()}T00:00:00Z"
    end_iso = f"{day1.isoformat()}T00:00:00Z"
    headers = {
        "APCA-API-KEY-ID": settings.ALPACA_API_KEY,
        "APCA-API-SECRET-KEY": settings.ALPACA_SECRET,
        "Accept": "application/json",
    }
    if "/" in symbol:
        base, _, quote = symbol.partition("/")
        if quote != "USD" or not base or not base.isalnum():
            return None
        url = "https://data.alpaca.markets/v1beta3/crypto/us/bars"
        params: Dict[str, str] = {
            "symbols": symbol, "timeframe": timeframe,
            "start": start_iso, "end": end_iso, "limit": "10000", "sort": "asc",
        }
        result_key = symbol
    else:
        if not re.fullmatch(r"[A-Z]{1,5}", symbol):
            return None
        feed = (settings.ALPACA_DATA_FEED or "iex").strip().lower()
        if feed not in _ALPACA_FEEDS:
            feed = "iex"
        url = "https://data.alpaca.markets/v2/stocks/bars"
        params = {
            "symbols": symbol, "timeframe": timeframe,
            "start": start_iso, "end": end_iso, "limit": "10000", "sort": "asc",
            "adjustment": "all", "feed": feed,
        }
        result_key = symbol
    try:
        async with _client() as client:
            resp = await client.get(url, params=params, headers=headers)
        if resp.status_code != 200:
            if resp.status_code == 429:
                _note_rate_limit("alpaca", resp)
            logger.debug("Alpaca bars %s returned HTTP %s", symbol, resp.status_code)
            return None
        payload = _json(resp)
        if not isinstance(payload, dict):
            return None
        bars = payload.get("bars")
        if not isinstance(bars, dict):
            return None
        rows_raw = bars.get(result_key)
        if rows_raw is None and len(bars) == 1:
            rows_raw = next(iter(bars.values()))
        if not isinstance(rows_raw, list):
            return None
        rows: List[Dict[str, Any]] = []
        for item in rows_raw:
            if not isinstance(item, dict):
                continue
            ts = _parse_dt(item.get("t"))
            if ts is None:
                continue
            rows.append({
                "date": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d"),
                "ts": ts,
                "open": item.get("o"), "high": item.get("h"),
                "low": item.get("l"), "close": item.get("c"),
                "volume": item.get("v", 0.0),
            })
        return _clean_bars(rows)
    except Exception as exc:
        logger.debug("Alpaca fetch failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Alpha Vantage
# --------------------------------------------------------------------------- #
async def alpha_vantage_ohlcv(
    symbol: str, interval: str = "1d", compact: bool = False
) -> Optional[List[Dict[str, Any]]]:
    """Alpha Vantage daily/intraday OHLCV (stocks, ETF, FX, crypto).

    Only intervals Alpha Vantage actually serves as a native series are
    requested (``1m..1h`` intraday and ``1d`` daily); other intervals return
    ``None`` so the caller falls through instead of mislabelling daily bars.
    ``compact=True`` asks for the free 100-point window directly (used by the
    quote path so a non-premium key never triggers the full->compact retry).
    """
    symbol = _safe_symbol(symbol)
    if interval != "1d" and interval not in _AV_INTRADAY:
        return None
    keys = _provider_keys("alphavantage")
    if not keys:
        return None
    outsize = "compact" if compact else "full"
    if interval in _AV_INTRADAY:
        base_params = {
            "function": "TIME_SERIES_INTRADAY",
            "symbol": symbol,
            "interval": _AV_INTRADAY[interval],
            "outputsize": outsize,
        }
        series_key = f"Time Series ({_AV_INTRADAY[interval]})"
    else:
        base_params = {
            "function": "TIME_SERIES_DAILY",
            "symbol": symbol,
            "outputsize": outsize,
        }
        series_key = "Time Series (Daily)"

    def _av_info_failure(key: str, resp: Any, info: str) -> bool:
        lower = (info or "").lower()
        if any(tok in lower for tok in ("invalid api key", "invalid key", "unauthorized", "forbidden")):
            _mark_key_failure("alphavantage", key, status_code=401, reason="auth", text=lower)
            return True
        if any(
            tok in lower
            for tok in ("rate limit", "call frequency", "api limit", "limit reached", "credits", "too many requests")
        ):
            _mark_key_failure(
                "alphavantage", key, status_code=429,
                retry_after=_rate_limit_headers(resp), text=lower,
            )
            return True
        return False

    try:
        async with _client() as client:
            for key in keys:
                params = dict(base_params, apikey=key)
                resp = await client.get("https://www.alphavantage.co/query", params=params)
                if resp.status_code in (429, 401, 403):
                    _mark_key_failure(
                        "alphavantage", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                payload = _json(resp)
                series = payload.get(series_key) if isinstance(payload, dict) else None
                if not isinstance(series, dict) and isinstance(payload, dict):
                    # Free-tier keys get an ``Information`` message instead of data
                    # when ``outputsize=full`` is a premium-only feature. Retry once
                    # with the free ``compact`` window (spaced to honor 1 req/sec).
                    info = f"{payload.get('Information') or ''} {payload.get('Note') or ''}".lower()
                    if not compact and ("premium" in info or "outputsize" in info):
                        await asyncio.sleep(1.1)
                        retry = dict(params, outputsize="compact")
                        resp = await client.get("https://www.alphavantage.co/query", params=retry)
                        if resp.status_code in (429, 401, 403):
                            _mark_key_failure(
                                "alphavantage", key, status_code=resp.status_code,
                                retry_after=_rate_limit_headers(resp),
                                text=(getattr(resp, "text", "") or "")[:300],
                            )
                            continue
                        if resp.status_code != 200:
                            return None
                        payload = _json(resp)
                        series = payload.get(series_key) if isinstance(payload, dict) else None
                        if not isinstance(series, dict) and isinstance(payload, dict):
                            info = (
                                f"{payload.get('Information') or ''} "
                                f"{payload.get('Note') or ''}"
                            ).lower()
                            if _av_info_failure(key, resp, info):
                                continue
                    elif _av_info_failure(key, resp, info):
                        continue
                if not isinstance(series, dict):
                    return None
                rows: List[Dict[str, Any]] = []
                for stamp, row in series.items():
                    if not isinstance(row, dict):
                        continue
                    ts = _parse_dt(str(stamp))
                    if ts is None:
                        continue
                    rows.append({
                        "date": str(stamp)[:10], "ts": ts,
                        "open": row.get("1. open"), "high": row.get("2. high"),
                        "low": row.get("3. low"), "close": row.get("4. close"),
                        "volume": row.get("5. volume", 0.0),
                    })
                return _clean_bars(rows)
        return None
    except Exception as exc:
        logger.debug("Alpha Vantage fetch failed: %s", mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Tiingo
# --------------------------------------------------------------------------- #
async def tiingo_ohlcv(symbol: str, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
    """Tiingo end-of-day equity/ETF bars."""
    keys = _provider_keys("tiingo")
    if not keys:
        return None
    symbol = _safe_symbol(symbol)
    url = f"https://api.tiingo.com/tiingo/daily/{symbol.lower()}/prices"
    try:
        async with _client() as client:
            for key in keys:
                headers = {"Content-Type": "application/json", "Authorization": f"Token {key}"}
                resp = await client.get(url, params={"startDate": start, "endDate": end}, headers=headers)
                if resp.status_code != 200:
                    if resp.status_code == 429 or resp.status_code in (401, 403):
                        _mark_key_failure(
                            "tiingo", key, status_code=resp.status_code,
                            retry_after=_rate_limit_headers(resp),
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        continue
                    return None
                rows = _json(resp)
                if not isinstance(rows, list):
                    return None
                raw: List[Dict[str, Any]] = []
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    stamp = str(r.get("date") or "")[:10]
                    ts = _parse_dt(stamp)
                    if ts is None:
                        continue
                    raw.append({
                        "date": stamp, "ts": ts,
                        "open": r.get("open"), "high": r.get("high"),
                        "low": r.get("low"), "close": r.get("close"),
                        "volume": r.get("volume", 0.0),
                    })
                return _clean_bars(raw)
        return None
    except Exception as exc:
        logger.debug("Tiingo fetch failed: %s", mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Finnhub (quote refinement only - not an OHLCV feed)
# --------------------------------------------------------------------------- #
async def finnhub_quote(symbol: str) -> Optional[Dict[str, Any]]:
    keys = _provider_keys("finnhub")
    if not keys:
        return None
    symbol = _safe_symbol(symbol)
    try:
        async with _client() as client:
            for key in keys:
                resp = await client.get(
                    "https://finnhub.io/api/v1/quote",
                    params={"symbol": symbol, "token": key},
                )
                if resp.status_code in (429, 401, 403):
                    _mark_key_failure(
                        "finnhub", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                q = _json(resp)
                if not isinstance(q, dict):
                    return None
                try:
                    price = float(q.get("c") or 0)
                except (TypeError, ValueError):
                    return None
                if not math.isfinite(price) or price <= 0:
                    return None

                def _num(field: str, default: float) -> float:
                    try:
                        val = float(q.get(field))
                    except (TypeError, ValueError):
                        return default
                    return val if math.isfinite(val) else default

                open_ = _num("o", price)
                high = _num("h", price)
                low = _num("l", price)
                if open_ <= 0:
                    open_ = price
                if high <= 0:
                    high = price
                if low <= 0:
                    low = price
                return {
                    "symbol": symbol,
                    "price": price,
                    "change": _num("d", 0.0),
                    "change_pct": _num("dp", 0.0),
                    "open": open_,
                    "high": high,
                    "low": low,
                    "volume": 0,
                    "source": "finnhub",
                }
        return None
    except Exception as exc:
        logger.debug("Finnhub fetch failed: %s", mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Real-time crypto ticker (public Binance REST, no credentials)
# --------------------------------------------------------------------------- #
def _binance_pair(symbol: str) -> Optional[str]:
    """Map a platform symbol to a Binance spot pair (``BTC/USDT`` -> ``BTCUSDT``).

    Returns ``None`` when the symbol has no sensible Binance mapping so the
    caller falls through to the next feed instead of burning a request.
    """
    s = (symbol or "").upper().strip().replace("-", "/")
    if "/" not in s:
        for suffix in ("USDT", "USDC", "USD"):
            if s.endswith(suffix) and len(s) > len(suffix):
                s = f"{s[:-len(suffix)]}/{suffix}"
                break
        else:
            s = f"{s}/USDT"
    base, _, quote = s.partition("/")
    if not base or not quote or len(base) > 12 or len(quote) > 12:
        return None
    return f"{base}{quote}"


async def binance_ticker(symbol: str) -> Optional[Dict[str, Any]]:
    """Public Binance 24h spot ticker — genuinely real-time, no API key.

    Used as the live crypto quote source (the daily-bar fallback below only
    fires for venues Binance does not carry). Returns the platform quote shape
    or ``None`` when Binance has no such pair / is unreachable.
    """
    if not settings.ENABLE_LIVE_DATA:
        return None
    pair = _binance_pair(symbol)
    if pair is None:
        return None
    try:
        async with _client() as client:
            resp = await client.get(
                "https://api.binance.com/api/v3/ticker/24hr",
                params={"symbol": pair},
            )
        if resp.status_code != 200:
            if resp.status_code == 429:
                _note_rate_limit("binance", resp)
            return None
        q = _json(resp)
        if not isinstance(q, dict):
            return None

        def _num(key: str, default: float) -> float:
            try:
                val = float(q.get(key))
            except (TypeError, ValueError):
                return default
            return val if math.isfinite(val) else default

        price = _num("lastPrice", 0.0)
        if price <= 0:
            return None
        change = _num("priceChange", 0.0)
        return {
            "symbol": symbol.upper(),
            "price": price,
            "change": change,
            "change_pct": _num("priceChangePercent", 0.0),
            "open": _num("openPrice", price),
            "high": _num("highPrice", price),
            "low": _num("lowPrice", price),
            "volume": _num("volume", 0.0),
            "source": "binance",
        }
    except Exception as exc:
        logger.debug("Binance ticker failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


async def binance_daily_bar(symbol: str) -> Optional[Dict[str, Any]]:
    """Today's UTC-aligned daily kline from Binance (real session OHLC + volume).

    Used to make crypto daily charts end on *today* when a delayed/EOD feed
    (e.g. Twelve Data free) still serves yesterday as its newest bar. The kline
    is the market's own current-day bar — real values, never fabricated.
    """
    if not settings.ENABLE_LIVE_DATA:
        return None
    pair = _binance_pair(symbol)
    if pair is None:
        return None
    try:
        async with _client() as client:
            resp = await client.get(
                "https://api.binance.com/api/v3/klines",
                params={"symbol": pair, "interval": "1d", "limit": 2},
            )
        if resp.status_code != 200:
            if resp.status_code == 429:
                _note_rate_limit("binance", resp)
            return None
        rows = _json(resp)
        if not isinstance(rows, list) or not rows:
            return None
        k = rows[-1]
        if not isinstance(k, list) or len(k) < 6:
            return None

        def _num(idx: int, default: float) -> float:
            try:
                val = float(k[idx])
            except (TypeError, ValueError):
                return default
            return val if math.isfinite(val) else default

        close = _num(4, 0.0)
        if close <= 0:
            return None
        return {
            "symbol": symbol.upper(),
            "time": int(k[0]) // 1000,  # kline open time (ms -> s)
            "open": _num(1, close),
            "high": _num(2, close),
            "low": _num(3, close),
            "close": close,
            "volume": _num(5, 0.0),
            "source": "binance",
        }
    except Exception as exc:
        logger.debug("Binance kline failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


# --------------------------------------------------------------------------- #
# Symbol discovery / reference data
# --------------------------------------------------------------------------- #
async def polygon_search(query: str, limit: int = 20) -> Optional[List[Dict[str, Any]]]:
    """Massive/Polygon reference-ticker search (US listings; includes ETFs)."""
    keys = _provider_keys("polygon")
    if not keys:
        return None
    q = (query or "").strip()
    if not q:
        return None
    try:
        async with _client() as client:
            for key in keys:
                params = {
                    "search": q,
                    "active": "true",
                    "limit": str(max(1, min(int(limit), 50))),
                    "apiKey": key,
                }
                try_next_key = False
                for base in _MASSIVE_BASES:
                    try:
                        resp = await client.get(f"{base}/v3/reference/tickers", params=params)
                    except httpx.HTTPError:
                        continue
                    if resp.status_code == 429:
                        _mark_key_failure(
                            "polygon", key, status_code=429,
                            retry_after=_rate_limit_headers(resp),
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        break
                    if resp.status_code in (401, 403):
                        _mark_key_failure(
                            "polygon", key, status_code=resp.status_code,
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        continue
                    if resp.status_code != 200:
                        continue
                    payload = _json(resp)
                    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
                        return [r for r in payload["results"] if isinstance(r, dict)]
                if try_next_key:
                    continue
                return None
    except Exception as exc:
        logger.debug("Massive/Polygon symbol search failed: %s", mask_secret(str(exc)))
    return None


def _td_payload_key_failure(key: str, resp: Any, payload: Any) -> bool:
    msg = str(payload.get("message") or "") if isinstance(payload, dict) else ""
    err_code = payload.get("code") if isinstance(payload, dict) else None
    lower = f"{msg} {err_code or ''}".lower()
    if err_code in (401, "401", 403, "403") or any(
        tok in lower for tok in ("invalid api key", "invalid key", "unauthorized", "forbidden")
    ):
        _mark_key_failure("twelvedata", key, status_code=401, reason="auth", text=lower)
        return True
    if err_code in (429, "429") or any(
        tok in lower
        for tok in ("credits", "rate limit", "too many requests", "api limit", "limit reached")
    ):
        _mark_key_failure(
            "twelvedata", key, status_code=429,
            retry_after=_rate_limit_headers(resp), text=lower,
        )
        return True
    return False


async def twelvedata_search(query: str, limit: int = 20) -> Optional[List[Dict[str, Any]]]:
    """Twelve Data global instrument search (stocks, ETFs, ADRs, forex)."""
    q = (query or "").strip()
    if not q:
        return None
    keys = _provider_keys("twelvedata")
    if not keys:
        return None
    try:
        async with _client() as client:
            for key in keys:
                resp = await client.get(
                    "https://api.twelvedata.com/symbol_search",
                    params={
                        "symbol": q,
                        "outputsize": str(max(1, min(int(limit), 120))),
                        "apikey": key,
                    },
                )
                if resp.status_code == 429 or resp.status_code in (401, 403):
                    _mark_key_failure(
                        "twelvedata", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                payload = _json(resp)
                if not isinstance(payload, dict) or payload.get("status") != "ok":
                    if isinstance(payload, dict) and _td_payload_key_failure(key, resp, payload):
                        continue
                    return None
                rows = payload.get("data")
                return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None
        return None
    except Exception as exc:
        logger.debug("Twelve Data symbol search failed: %s", mask_secret(str(exc)))
        return None


async def twelvedata_reference(
    kind: str, outputsize: int = 1000, country: Optional[str] = None, exchange: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Twelve Data reference lists used to browse a category beyond the curated catalog."""
    endpoint = {
        "stocks": "stocks", "etf": "etfs", "forex": "forex_pairs", "crypto": "cryptocurrencies",
    }.get(kind)
    if endpoint is None:
        return None
    keys = _provider_keys("twelvedata")
    if not keys:
        return None
    try:
        async with _client() as client:
            for key in keys:
                params: Dict[str, str] = {
                    "apikey": key,
                    "outputsize": str(max(1, min(int(outputsize), 1000))),
                }
                if country:
                    params["country"] = country
                if exchange:
                    params["exchange"] = exchange
                resp = await client.get(f"https://api.twelvedata.com/{endpoint}", params=params)
                if resp.status_code == 429 or resp.status_code in (401, 403):
                    _mark_key_failure(
                        "twelvedata", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                payload = _json(resp)
                if not isinstance(payload, dict) or payload.get("status") == "error":
                    if isinstance(payload, dict) and _td_payload_key_failure(key, resp, payload):
                        continue
                    return None
                rows = payload.get("data")
                if not isinstance(rows, list):
                    return None
                try:
                    count = int(payload.get("count") or len(rows))
                except (TypeError, ValueError):
                    count = len(rows)
                return {"rows": [r for r in rows if isinstance(r, dict)], "count": count}
        return None
    except Exception as exc:
        logger.debug("Twelve Data reference list failed: %s", mask_secret(str(exc)))
        return None


async def polygon_reference(kind: str, limit: int = 1000) -> Optional[List[Dict[str, Any]]]:
    """Massive/Polygon US listed-ticker lists (stocks or ETFs) for category browse."""
    ticker_type = {"stocks": "CS", "etf": "ETF"}.get(kind)
    if ticker_type is None:
        return None
    keys = _provider_keys("polygon")
    if not keys:
        return None
    try:
        async with _client() as client:
            for key in keys:
                params = {
                    "market": "stocks",
                    "type": ticker_type,
                    "active": "true",
                    "limit": str(max(1, min(int(limit), 1000))),
                    "sort": "ticker",
                    "order": "asc",
                    "apiKey": key,
                }
                try_next_key = False
                for base in _MASSIVE_BASES:
                    try:
                        resp = await client.get(f"{base}/v3/reference/tickers", params=params)
                    except httpx.HTTPError:
                        continue
                    if resp.status_code == 429:
                        _mark_key_failure(
                            "polygon", key, status_code=429,
                            retry_after=_rate_limit_headers(resp),
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        break
                    if resp.status_code in (401, 403):
                        _mark_key_failure(
                            "polygon", key, status_code=resp.status_code,
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        try_next_key = True
                        continue
                    if resp.status_code != 200:
                        continue
                    payload = _json(resp)
                    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
                        return [r for r in payload["results"] if isinstance(r, dict)]
                if try_next_key:
                    continue
                return None
    except Exception as exc:
        logger.debug("Massive/Polygon reference list failed: %s", mask_secret(str(exc)))
    return None


async def finnhub_reference(kind: str) -> Optional[List[Dict[str, Any]]]:
    """Finnhub crypto/forex symbol lists used as a category-browse fallback."""
    endpoint, exchange = {
        "crypto": ("crypto/symbol", "BINANCE"),
        "forex": ("forex/symbol", "OANDA"),
    }.get(kind, (None, None))
    if endpoint is None:
        return None
    keys = _provider_keys("finnhub")
    if not keys:
        return None
    try:
        async with _client() as client:
            for key in keys:
                resp = await client.get(
                    f"https://finnhub.io/api/v1/{endpoint}",
                    params={"exchange": exchange, "token": key},
                )
                if resp.status_code in (429, 401, 403):
                    _mark_key_failure(
                        "finnhub", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                payload = _json(resp)
                if not isinstance(payload, list):
                    return None
                return [r for r in payload if isinstance(r, dict)]
        return None
    except Exception as exc:
        logger.debug("Finnhub reference list failed: %s", mask_secret(str(exc)))
        return None


async def finnhub_search(query: str, limit: int = 20) -> Optional[List[Dict[str, Any]]]:
    """Finnhub global symbol search (US + international listings)."""
    q = (query or "").strip()
    if not q:
        return None
    keys = _provider_keys("finnhub")
    if not keys:
        return None
    try:
        async with _client() as client:
            for key in keys:
                resp = await client.get(
                    "https://finnhub.io/api/v1/search",
                    params={"q": q, "token": key},
                )
                if resp.status_code in (429, 401, 403):
                    _mark_key_failure(
                        "finnhub", key, status_code=resp.status_code,
                        retry_after=_rate_limit_headers(resp),
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    continue
                if resp.status_code != 200:
                    return None
                payload = _json(resp)
                if not isinstance(payload, dict) or not isinstance(payload.get("result"), list):
                    return None
                return [r for r in payload["result"][: max(1, min(int(limit), 50))] if isinstance(r, dict)]
        return None
    except Exception as exc:
        logger.debug("Finnhub symbol search failed: %s", mask_secret(str(exc)))
        return None
