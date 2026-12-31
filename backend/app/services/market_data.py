"""Market data service.

Order of preference:
1. Redis / in-memory TTL cache.
2. Configured keyed providers (Massive/Polygon, Twelve Data, Alpaca, Tiingo,
   Alpha Vantage) via ``providers.py``.
3. Yahoo Finance public chart endpoint (stocks/ETF/crypto/forex) via httpx -
   skipped when ``DATA_FEED_POLICY=official``.
4. CCXT (if installed) for crypto via direct exchange APIs.
5. OpenBB (opt-in; skipped when ``DATA_FEED_POLICY=official``).
6. Deterministic, regime-switching synthetic generator so the platform is
   *always* usable offline and reproducible for tests/backtests.

The synthetic generator is seeded by symbol, so the same symbol always yields
the same series — essential for reproducible, verifiable results.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.config import get_settings
from app.services import live_feed
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "ADA", "XRP", "BNB", "DOGE", "AVAX", "DOT", "MATIC",
    "LINK", "LTC", "ATOM", "UNI", "ARB", "OP", "NEAR", "APT", "INJ", "SUI",
}
_FOREX_CCY = {
    "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SEK", "NOK", "MXN", "CNY",
    "XAU", "XAG", "XPT", "XPD", "DKK", "PLN", "CZK", "HUF", "TRY", "ZAR", "HKD", "SGD",
    "INR", "THB", "KRW", "BRL", "ILS",
}
# Mirror of chart_data.CATALOG_GROUPS["etf"] so classify() can tag ETFs without
# importing chart_data (which imports this module).
ETF_SYMBOLS = {
    "SPY", "QQQ", "DIA", "IWM", "VTI", "VOO", "GLD", "SLV", "USO", "TLT",
    "HYG", "XLF", "XLK", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB",
    "XLRE", "XLC", "SMH", "ARKK", "EEM", "VWO", "EWJ", "FXI", "KWEB",
    "SOXL", "TQQQ", "UVXY", "BITO",
}
# Curated futures/commodities (Yahoo continuous-contract symbols).
COMMODITY_SYMBOLS = {
    "GC=F", "SI=F", "PL=F", "PA=F", "HG=F", "CL=F", "BZ=F", "NG=F", "HO=F",
    "RB=F", "ZC=F", "ZW=F", "ZS=F", "ZM=F", "ZL=F", "KE=F", "ZR=F", "ZO=F",
    "OJ=F", "KC=F", "SB=F", "CC=F", "CT=F", "LE=F", "GF=F", "HE=F",
}

# Strict symbol whitelist prevents path/URL injection into upstream data URLs
# (CWE-22 / CWE-918). Symbols look like AAPL, BTC/USDT, EURUSD, XAU-USD, GC=F,
# ^GSPC; max 24 characters (matching the chart workspace validator).
_SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9./=\-^]{0,23}$")

# Strict OHLCV request bounds: prevents huge synthetic date ranges/CPU abuse
# and rejects ambiguous date formats (e.g. compact 20240101) at the service
# boundary before any cache/provider work.
_ALLOWED_OHLCV_INTERVALS = frozenset({"1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d", "1w", "1M"})
_DATE_ONLY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_MIN_OHLCV_DATE = date(1970, 1, 1)
_MAX_OHLCV_DATE = date(2100, 12, 31)
_MAX_OHLCV_SPAN_DAYS = {
    "1m": 7,
    "5m": 30,
    "15m": 60,
    "30m": 90,
    "45m": 60,
    "1h": 366,
    "4h": 731,
    "1d": 365 * 25,
    "1w": 365 * 60,
    "1M": 365 * 150,
}
LEGACY_QUOTE_LIVE_TTL_SECONDS = 30.0

# Fixed origin for the deterministic synthetic generator so daily+ bars are
# stable per calendar date regardless of the requested window.
SYNTH_EPOCH = "2015-01-05"


def _fresh_tick(symbol: str, asset_class: str) -> Optional[Dict[str, Any]]:
    """Return a fresh, tradable streaming tick for the legacy quote path."""
    info = {"symbol": symbol, "asset_class": asset_class}
    tick = live_feed.get_tick(symbol)
    if live_feed.is_tick_usable(tick, info, 60):
        return tick
    return None


@dataclass
class _TTL:
    value: Any
    expires: float


class MarketDataService:
    # Upper bound on the hot in-memory cache entries (see ``_cache_set``).
    _MEM_MAX = 4096

    def __init__(self) -> None:
        self.settings = settings
        self._mem: Dict[str, _TTL] = {}
        self._redis = None
        self._redis_tried = False

    # ------------------------------------------------------------------ #
    # Cache
    # ------------------------------------------------------------------ #
    async def _get_redis(self):
        if self._redis is not None or self._redis_tried:
            return self._redis
        self._redis_tried = True
        try:  # pragma: no cover - depends on env
            import redis.asyncio as redis

            client = redis.from_url(self.settings.REDIS_URL, decode_responses=True)
            await client.ping()
            self._redis = client
            logger.info("Redis cache connected")
        except Exception:
            self._redis = None
        return self._redis

    async def _cache_get(self, key: str) -> Optional[Any]:
        item = self._mem.get(key)
        if item and item.expires > time.time():
            return item.value
        client = await self._get_redis()
        if client:
            try:
                raw = await client.get(key)
                if raw:
                    return json.loads(raw)
            except Exception:
                pass
        return None

    async def _cache_set(self, key: str, value: Any, ttl: int) -> None:
        self._mem[key] = _TTL(value, time.time() + ttl)
        # Bound the hot in-memory cache: evict expired entries, then the
        # soonest-to-expire ones, so a long-running process cannot grow without
        # limit (CWE-770).
        if len(self._mem) > self._MEM_MAX:
            now = time.time()
            for k in [k for k, v in self._mem.items() if v.expires <= now]:
                self._mem.pop(k, None)
            if len(self._mem) > self._MEM_MAX:
                overflow = len(self._mem) - self._MEM_MAX
                for k, _ in sorted(self._mem.items(), key=lambda kv: kv[1].expires)[:overflow]:
                    self._mem.pop(k, None)
        client = await self._get_redis()
        if client:
            try:
                await client.setex(key, ttl, json.dumps(value))
            except Exception:
                pass

    @staticmethod
    def _key(*parts: Any) -> str:
        raw = "|".join(str(p) for p in parts)
        return f"market:{hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()}"

    # ------------------------------------------------------------------ #
    # Persistent DB cache (optional — survives restarts)
    # ------------------------------------------------------------------ #
    async def _db_cache_get(self, symbol: str, interval: str, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
        if not self.settings.MARKET_DATA_DB_CACHE:
            return None
        try:
            from datetime import datetime, timedelta

            from sqlalchemy import select

            from app.database import AsyncSessionLocal
            from app.models.market_data import MarketDataCache

            cutoff = datetime.utcnow() - timedelta(seconds=self.settings.MARKET_DATA_DB_TTL)
            async with AsyncSessionLocal() as db:
                row = (
                    await db.execute(
                        select(MarketDataCache)
                        .where(MarketDataCache.symbol == symbol, MarketDataCache.interval == interval)
                        .order_by(MarketDataCache.fetched_at.desc())
                    )
                ).scalars().first()
                if row and row.fetched_at and row.fetched_at >= cutoff and isinstance(row.data, dict):
                    if row.data.get("start") == start and row.data.get("end") == end:
                        return row.data.get("bars")
        except Exception as exc:  # pragma: no cover - cache is best-effort
            logger.debug("DB cache read failed: %s", mask_secret(str(exc)))
        return None

    async def _db_cache_set(self, symbol: str, asset_class: str, interval: str, start: str, end: str, bars: List[Dict[str, Any]]) -> None:
        if not self.settings.MARKET_DATA_DB_CACHE:
            return
        try:
            from sqlalchemy import delete

            from app.database import AsyncSessionLocal
            from app.models.market_data import MarketDataCache

            payload = {"start": start, "end": end, "bars": bars[-1500:]}
            async with AsyncSessionLocal() as db:
                # Keep a single row per (symbol, interval) so the cache cannot grow
                # without bound (CWE-770).
                await db.execute(
                    delete(MarketDataCache).where(
                        MarketDataCache.symbol == symbol, MarketDataCache.interval == interval
                    )
                )
                db.add(MarketDataCache(symbol=symbol, asset_class=asset_class, interval=interval, data=payload))
                await db.commit()
        except Exception as exc:  # pragma: no cover
            logger.debug("DB cache write failed: %s", mask_secret(str(exc)))

    # ------------------------------------------------------------------ #
    # Symbol helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def validate_symbol(symbol: str) -> str:
        s = (symbol or "").strip().upper()
        if not _SYMBOL_RE.match(s):
            raise ValueError(f"Invalid symbol: {symbol!r}")
        return s

    @staticmethod
    def validate_ohlcv_params(start: str, end: str, interval: str) -> Tuple[str, str, str]:
        """Validate dates/interval strictly and enforce interval-aware span caps."""
        clean_interval = (interval or "").strip()
        if clean_interval not in _ALLOWED_OHLCV_INTERVALS:
            raise ValueError(
                "interval must be one of: 1m, 5m, 15m, 30m, 45m, 1h, 4h, 1d, 1w, 1M"
            )
        start_s = (start or "").strip()
        end_s = (end or "").strip()
        if not _DATE_ONLY_RE.match(start_s) or not _DATE_ONLY_RE.match(end_s):
            raise ValueError("start and end must be dates in YYYY-MM-DD format")
        try:
            start_d = datetime.strptime(start_s, "%Y-%m-%d").date()
            end_d = datetime.strptime(end_s, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("start and end must be valid calendar dates") from exc
        if start_d < _MIN_OHLCV_DATE or end_d > _MAX_OHLCV_DATE:
            raise ValueError("date range is outside supported bounds")
        if start_d > end_d:
            raise ValueError("start date must be on or before end date")
        if (end_d - start_d).days > _MAX_OHLCV_SPAN_DAYS[clean_interval]:
            raise ValueError(f"date range is too large for interval {clean_interval}")
        return start_s, end_s, clean_interval

    @staticmethod
    def classify(symbol: str) -> str:
        raw = (symbol or "").strip().upper()
        if raw.startswith("^"):
            return "index"
        if raw in COMMODITY_SYMBOLS or raw.endswith("=F"):
            return "commodity"
        s = raw.replace("=X", "").replace("-", "/")
        if "/" in s:
            base, _, quote = s.partition("/")
            if base in CRYPTO_BASES:
                return "crypto"
            if base in _FOREX_CCY and quote in _FOREX_CCY:
                return "forex"
            return "crypto"
        # Handle concatenated crypto suffixes: BTCUSDT, ETHUSD, SOLUSDC.
        for suffix in ("USDT", "USDC", "USD"):
            if s.endswith(suffix) and s[: -len(suffix)] in CRYPTO_BASES:
                return "crypto"
        if s in CRYPTO_BASES:
            return "crypto"
        if len(s) == 6 and s[:3] in _FOREX_CCY and s[3:] in _FOREX_CCY:
            return "forex"
        if raw in ETF_SYMBOLS:
            return "etf"
        return "stock"

    @staticmethod
    def _yahoo_symbol(symbol: str, asset_class: str) -> str:
        s = symbol.upper()
        if asset_class == "forex":
            s = s.replace("/", "")
            return s if s.endswith("=X") else f"{s}=X"
        if asset_class == "crypto":
            s = s.replace("/", "-")
            if "-" not in s:
                for suffix in ("USDT", "USDC", "USD"):
                    if s.endswith(suffix) and len(s) > len(suffix):
                        return f"{s[: -len(suffix)]}-USD"
                return f"{s}-USD"
            return s
        # ETFs, indices (^GSPC), commodities (GC=F) and stocks use the raw
        # Yahoo ticker unchanged.
        return s

    # ------------------------------------------------------------------ #
    # Live fetch
    # ------------------------------------------------------------------ #
    async def _fetch_yahoo(self, symbol: str, interval: str, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
        if not self.settings.ENABLE_LIVE_DATA:
            return None
        try:
            import httpx

            asset_class = self.classify(symbol)
            ysym = self._yahoo_symbol(symbol, asset_class)
            yint = {"1d": "1d", "1w": "1wk", "1M": "1mo", "15m": "15m"}.get(interval, "1d")
            p1 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
            p2 = int((datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)).timestamp())
            from urllib.parse import quote as _url_quote

            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{_url_quote(ysym, safe='')}"
            params = {"period1": p1, "period2": p2, "interval": yint, "events": "div,split"}
            async with httpx.AsyncClient(timeout=self.settings.DATA_TIMEOUT_SECONDS) as client:
                resp = await client.get(url, params=params, headers={"User-Agent": "Mozilla/5.0 OmniTrader"})
            if resp.status_code != 200:
                return None
            payload = resp.json()
            result = payload.get("chart", {}).get("result")
            if not result:
                return None
            r = result[0]
            ts = r.get("timestamp") or []
            q = r["indicators"]["quote"][0]
            bars: List[Dict[str, Any]] = []
            for i, t in enumerate(ts):
                o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                if None in (o, h, l, c):
                    continue
                stamp = datetime.utcfromtimestamp(t)
                bars.append(
                    {
                        "date": stamp.strftime("%Y-%m-%dT%H:%M:%S") if interval == "15m" else stamp.strftime("%Y-%m-%d"),
                        "ts": int(t),
                        "open": float(o),
                        "high": float(h),
                        "low": float(l),
                        "close": float(c),
                        "volume": float(q.get("volume", [0] * len(ts))[i] or 0),
                    }
                )
            return bars or None
        except Exception as exc:  # pragma: no cover - network dependent
            logger.debug("Yahoo fetch failed for %s: %s", symbol, mask_secret(str(exc)))
            return None

    async def _fetch_ccxt(self, symbol: str, interval: str, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
        if not self.settings.ENABLE_LIVE_DATA:
            return None
        try:  # pragma: no cover - optional dependency
            import ccxt.async_support as ccxt

            ex = ccxt.binance({"enableRateLimit": True})
            try:
                sym = symbol.upper().replace("-", "/")
                if "/" not in sym:
                    for suffix in ("USDT", "USDC", "USD"):
                        if sym.endswith(suffix) and len(sym) > len(suffix):
                            sym = f"{sym[: -len(suffix)]}/USDT"
                            break
                    else:
                        sym = f"{sym}/USDT"
                since = int(
                    datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000
                )
                rows = await ex.fetch_ohlcv(sym, timeframe="1d", since=since, limit=1000)
            finally:
                # Always release the aiohttp session, including on error, or a
                # failed fetch leaks a connection pool (CWE-772).
                await ex.close()
            bars = [
                {
                    "date": datetime.utcfromtimestamp(r[0] / 1000).strftime("%Y-%m-%d"),
                    "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5],
                }
                for r in rows
            ]
            return bars or None
        except Exception:
            return None

    async def _fetch_openbb(self, symbol: str, interval: str, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
        """Best-effort OpenBB Platform fetch (only when ENABLE_OPENBB=true)."""
        if not (self.settings.ENABLE_LIVE_DATA and settings.ENABLE_OPENBB and settings.OPENBB_URL):
            return None
        try:
            import httpx

            base = settings.OPENBB_URL.rstrip("/")
            # OpenBB 5 exposes provider-specific routes; older OpenBB uses one
            # generic route with a provider parameter. Try the new route first.
            attempts = [
                (f"{base}/api/v1/yfinance/equity/price/historical",
                 {"symbol": symbol.upper(), "start_date": start, "end_date": end, "interval": interval}),
                (f"{base}/api/v1/equity/price/historical",
                 {"symbol": symbol.upper(), "provider": "yfinance",
                  "start_date": start, "end_date": end, "interval": interval}),
            ]
            rows = None
            async with httpx.AsyncClient(timeout=self.settings.DATA_TIMEOUT_SECONDS) as client:
                for url, params in attempts:
                    resp = await client.get(url, params=params)
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                    if isinstance(data, dict):
                        data = data.get("results") or data.get("data") or []
                    if isinstance(data, list) and data:
                        rows = data
                        break
            if not rows:
                return None
            bars = []
            for r in rows:
                d = r.get("date") or r.get("datetime")
                if d is None:
                    continue
                bars.append({
                    "date": str(d)[:10], "open": r.get("open"), "high": r.get("high"),
                    "low": r.get("low"), "close": r.get("close"), "volume": r.get("volume", 0),
                })
            return [b for b in bars if None not in (b["open"], b["high"], b["low"], b["close"])] or None
        except Exception as exc:  # pragma: no cover
            logger.debug("OpenBB fetch failed: %s", mask_secret(str(exc)))
            return None

    async def _fetch_keyed(
        self, symbol: str, asset_class: str, start: str, end: str, interval: str
    ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Try operator-configured keyed providers in the shared priority order."""
        if not self.settings.ENABLE_LIVE_DATA:
            return None, None
        try:
            from app.services import providers
        except Exception:  # pragma: no cover - import guard
            return None, None
        for pid in providers.configured_providers():
            try:
                if pid == "polygon":
                    bars = await providers.polygon_ohlcv(symbol, start, end, interval)
                elif pid == "twelvedata":
                    bars = await providers.twelvedata_ohlcv(symbol, interval, asset_class=asset_class)
                elif pid == "alpaca":
                    bars = await providers.alpaca_ohlcv(symbol, start, end, interval)
                elif pid == "tiingo":
                    if interval != "1d":
                        continue
                    bars = await providers.tiingo_ohlcv(symbol, start, end)
                elif pid == "alphavantage":
                    bars = await providers.alpha_vantage_ohlcv(symbol, interval)
                else:
                    continue
            except Exception as exc:  # pragma: no cover - network dependent
                logger.debug("Provider %s failed for %s: %s", pid, symbol, mask_secret(str(exc)))
                bars = None
            if bars:
                return bars, pid
        return None, None

    @staticmethod
    def _resample_45m(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Aggregate 15m bars into UTC-aligned 45-minute buckets (3 × 15m)."""
        buckets: Dict[int, Dict[str, Any]] = {}
        for b in bars or []:
            if not isinstance(b, dict):
                continue
            ts = b.get("ts")
            if ts is None:
                try:
                    dt = datetime.fromisoformat(str(b.get("date") or "").replace("Z", "+00:00"))
                except ValueError:
                    continue
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts = int(dt.timestamp())
            try:
                ts_i = int(ts)
                o, h, l, c = (float(b[k]) for k in ("open", "high", "low", "close"))
                v = float(b.get("volume") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            bucket = ts_i - (ts_i % 2700)
            cur = buckets.get(bucket)
            if cur is None:
                buckets[bucket] = {"open": o, "high": h, "low": l, "close": c, "volume": v}
            else:
                cur["high"] = max(cur["high"], h)
                cur["low"] = min(cur["low"], l)
                cur["close"] = c
                cur["volume"] += v
        return [
            {
                "date": datetime.fromtimestamp(bucket, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                "ts": bucket,
                "open": buckets[bucket]["open"],
                "high": buckets[bucket]["high"],
                "low": buckets[bucket]["low"],
                "close": buckets[bucket]["close"],
                "volume": buckets[bucket]["volume"],
            }
            for bucket in sorted(buckets)
        ]

    # ------------------------------------------------------------------ #
    # Synthetic generator (deterministic, regime-switching)
    # ------------------------------------------------------------------ #
    @staticmethod
    def synthetic_bars(symbol: str, start: str, end: str, interval: str = "1d") -> List[Dict[str, Any]]:
        symbol = MarketDataService.validate_symbol(symbol)
        seed = int(hashlib.sha1(symbol.upper().encode(), usedforsecurity=False).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)

        freq = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "45m": "45min",
                "1h": "1h", "4h": "4h", "1d": "1D", "1w": "1W", "1M": "1MS"}.get(interval, "1D")
        # Daily+ series are generated from a fixed epoch and then sliced to the
        # requested window, so the same calendar date always yields the same bar
        # (a 10-day quote and a 2-year history agree) instead of shifting with the
        # window.
        anchored = interval in ("1d", "1w", "1M")
        gen_start = SYNTH_EPOCH if anchored else start
        idx = pd.date_range(start=gen_start, end=end, freq=freq)
        n = len(idx)
        if n < 10:
            idx = pd.date_range(end=datetime.fromisoformat(end), periods=250, freq="1D")
            n = len(idx)

        asset_class = MarketDataService.classify(symbol)
        is_forex = asset_class == "forex"
        base = symbol.split("/")[0].upper()
        for suffix in ("USDT", "USDC"):
            if base.endswith(suffix) and len(base) > len(suffix):
                base = base[: -len(suffix)]
        _synth_anchors = {
            "^GSPC": 5480.0, "^IXIC": 17800.0, "^DJI": 38800.0, "^RUT": 2030.0,
            "^NDX": 19700.0, "^VIX": 14.5, "^FTSE": 8250.0, "^GDAXI": 18400.0,
            "^N225": 39500.0, "^HSI": 18000.0,
            "GC=F": 2350.0, "SI=F": 30.5, "PL=F": 1000.0, "PA=F": 980.0,
            "HG=F": 4.5, "CL=F": 78.0, "BZ=F": 82.5, "NG=F": 2.6,
            "ZC=F": 450.0, "ZW=F": 610.0, "ZS=F": 1180.0, "KC=F": 230.0,
            "SB=F": 19.5, "CT=F": 72.0, "CC=F": 7800.0, "LE=F": 178.0,
        }
        if symbol in _synth_anchors:
            start_price = _synth_anchors[symbol]
        elif asset_class == "crypto":
            start_price = {"BTC": 42000.0, "ETH": 2300.0}.get(base, 100.0)
        elif asset_class == "forex":
            start_price = 1.10
        elif asset_class == "index":
            start_price = 1000.0 + (seed % 4000)
        elif asset_class == "commodity":
            start_price = 20.0 + (seed % 280)
        elif asset_class == "etf":
            start_price = 40.0 + (seed % 460)
        else:
            start_price = 100.0 + (seed % 400)

        daily_vol = {
            "forex": 0.004,
            "index": 0.008,
            "commodity": 0.011,
            "etf": 0.010,
        }.get(asset_class, 0.012)
        # Regimes: +1 bull, -1 bear, 0 chop. Autocorrelated so trend/momentum has edge.
        regimes = rng.choice([1, -1, 0], size=max(1, n // 60 + 2), p=[0.4, 0.25, 0.35])
        regime_series = np.repeat(regimes, 60)[:n]
        drift = np.where(regime_series == 1, 1.0, np.where(regime_series == -1, -0.9, 0.0)) * daily_vol * 0.35
        vol = (daily_vol * (0.7 + 0.6 * rng.random(n))).clip(min=daily_vol * 0.4)

        noise = rng.standard_normal(n) * vol
        # AR(1) momentum component.
        ar = np.zeros(n)
        phi = 0.18
        for i in range(1, n):
            ar[i] = phi * ar[i - 1] + noise[i]
        rets = drift + ar
        rets -= np.mean(rets)  # roughly drift-neutral so edge must come from timing

        close = start_price * np.exp(np.cumsum(rets))
        # Build OHLC around close with realistic intrabar range.
        intrabar = np.abs(rng.standard_normal(n)) * vol * 0.6 + 0.0005
        open_ = np.empty(n)
        open_[0] = start_price
        open_[1:] = close[:-1]
        high = np.maximum(open_, close) * (1 + intrabar)
        low = np.minimum(open_, close) * (1 - intrabar)
        volume = (rng.lognormal(mean=12.5, sigma=0.5, size=n)).astype(float)
        if is_forex:
            volume = volume / 1000.0

        bars = [
            {
                "date": idx[i].strftime("%Y-%m-%dT%H:%M:%S" if interval not in ("1d", "1w", "1M") else "%Y-%m-%d"),
                "open": round(float(open_[i]), 6),
                "high": round(float(high[i]), 6),
                "low": round(float(low[i]), 6),
                "close": round(float(close[i]), 6),
                "volume": round(float(volume[i]), 2),
            }
            for i in range(n)
        ]
        if anchored:
            bars = [b for b in bars if str(b["date"])[:10] >= start]
        return bars

    # ------------------------------------------------------------------ #
    # Real-time quotes
    # ------------------------------------------------------------------ #
    async def _get_live_quote(self, symbol: str, asset_class: str) -> Optional[Dict[str, Any]]:
        """A genuine real-time price where a free real-time feed exists:
        Finnhub for US stocks/ETFs and the public Binance ticker for crypto.

        Everything else (forex, commodities, venues Binance does not carry)
        returns ``None`` so the caller falls through to the daily-bar quote.
        The source label stays honest (``finnhub`` / ``binance``), never
        ``synthetic``, and ``fetched_at`` is set so the trading-safety layer
        treats the quote as fresh.
        """
        if not self.settings.ENABLE_LIVE_DATA:
            return None
        try:
            from app.services import providers
        except Exception:  # pragma: no cover - import guard
            return None
        live: Optional[Dict[str, Any]] = None
        timeout = min(float(self.settings.DATA_TIMEOUT_SECONDS), 6.0)
        try:
            if asset_class in ("stock", "etf"):
                live = await asyncio.wait_for(providers.finnhub_quote(symbol), timeout=timeout)
            elif asset_class == "crypto":
                live = await asyncio.wait_for(providers.binance_ticker(symbol), timeout=timeout)
        except Exception:  # pragma: no cover - network dependent
            live = None
        tick = _fresh_tick(symbol, asset_class)
        if tick is not None:
            try:
                tick_price = float(tick.get("price") or 0.0)
            except (TypeError, ValueError):
                tick_price = 0.0
            if math.isfinite(tick_price) and tick_price > 0:
                tick_source = str(tick.get("source") or "live")
                if isinstance(live, dict) and live:
                    base = dict(live)
                    try:
                        base_price = float(base.get("price") or 0.0)
                        base_change = float(base.get("change") or 0.0)
                    except (TypeError, ValueError):
                        base_price, base_change = 0.0, 0.0
                    prev = base_price - base_change if base_price > 0 else tick_price
                    change = tick_price - prev
                    pct = (change / prev * 100.0) if prev > 0 else float(tick.get("change_pct") or 0.0)
                    base.update({
                        "price": tick_price, "change": change,
                        "change_pct": pct, "source": tick_source,
                    })
                else:
                    pct = float(tick.get("change_pct") or 0.0)
                    if pct > -100.0:
                        prev = tick_price / (1.0 + pct / 100.0)
                        change = tick_price - prev
                    else:
                        change = 0.0
                    base = {
                        "price": tick_price, "change": change, "change_pct": pct,
                        "source": tick_source, "volume": float(tick.get("volume") or 0.0),
                    }
                for key in ("open", "high", "low"):
                    value = tick.get(key)
                    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                        base[key] = float(value)
                base.setdefault("open", tick_price)
                base.setdefault("high", tick_price)
                base.setdefault("low", tick_price)
                live = base
        if not live:
            return None
        try:
            price = float(live.get("price") or 0.0)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(price) or price <= 0:
            return None
        change = float(live.get("change") or 0.0)
        prev = price - change
        pct = float(live.get("change_pct") or 0.0)
        if pct == 0.0 and prev > 0:
            pct = change / prev * 100.0
        return {
            "symbol": symbol,
            "price": round(price, 6),
            "change": round(change, 6),
            "change_pct": round(pct, 4),
            "open": round(float(live.get("open") or price), 6),
            "high": round(float(live.get("high") or price), 6),
            "low": round(float(live.get("low") or price), 6),
            "volume": float(live.get("volume") or 0.0),
            "source": str(live.get("source") or "live"),
            "as_of": datetime.utcnow().isoformat(),
            "fetched_at": time.time(),
            "live": True,
            "delayed": False,
            "age_seconds": 0.0,
        }

    @staticmethod
    def _decorate_quote_freshness(
        quote: Dict[str, Any], *, live: Optional[bool] = None, now: Optional[float] = None
    ) -> Dict[str, Any]:
        """Return a copy with honest live/delayed/age metadata (never mutates)."""
        out = dict(quote)
        now_ts = time.time() if now is None else float(now)
        raw_fetched = out.get("fetched_at")
        fetched_at: Optional[float] = None
        if isinstance(raw_fetched, (int, float)) and not isinstance(raw_fetched, bool):
            value = float(raw_fetched)
            if math.isfinite(value) and value > 0:
                fetched_at = value
        if fetched_at is None:
            fetched_at = now_ts
        age = max(0.0, now_ts - fetched_at)
        if live is not None:
            out["live"] = bool(live)
        elif "live" not in out:
            source = str(out.get("source") or "").strip().lower()
            out["live"] = bool(source) and source not in {"synthetic", "yahoo", "simulated", "sample"}
        source_is_delayed = out.get("delayed") is True and not bool(out.get("live"))
        out["fetched_at"] = fetched_at
        out["age_seconds"] = round(age, 2)
        out["delayed"] = bool(
            age > LEGACY_QUOTE_LIVE_TTL_SECONDS
            or source_is_delayed
            or not bool(out.get("live"))
        )
        return out

    def _apply_tick_to_legacy_quote(
        self, symbol: str, quote: Dict[str, Any]
    ) -> Dict[str, Any]:
        if not isinstance(quote, dict):
            return quote
        asset_class = self.classify(symbol)
        tick = _fresh_tick(symbol, asset_class)
        if tick is None:
            return quote
        try:
            tick_price = float(tick.get("price") or 0.0)
        except (TypeError, ValueError):
            return quote
        if not math.isfinite(tick_price) or tick_price <= 0:
            return quote
        out = dict(quote)
        try:
            base_price = float(out.get("price") or 0.0)
            base_change = float(out.get("change") or 0.0)
        except (TypeError, ValueError):
            base_price, base_change = 0.0, 0.0
        prev = base_price - base_change if base_price > 0 else 0.0
        if prev > 0:
            change = tick_price - prev
            pct = change / prev * 100.0
        else:
            pct = float(tick.get("change_pct") or 0.0)
            change = 0.0
        out.update({
            "price": round(tick_price, 6),
            "change": round(change, 6),
            "change_pct": round(pct, 4),
            "source": str(tick.get("source") or "live"),
            "as_of": datetime.utcnow().isoformat(),
            "fetched_at": time.time(),
            "live": True,
            "delayed": False,
            "age_seconds": 0.0,
        })
        for key in ("open", "high", "low"):
            value = tick.get(key)
            if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                out[key] = round(float(value), 6)
        return out

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    async def get_ohlcv(self, symbol: str, start: str, end: str, interval: str = "1d") -> Dict[str, Any]:
        symbol = self.validate_symbol(symbol)
        start, end, interval = self.validate_ohlcv_params(start, end, interval)
        key = self._key("ohlcv", symbol, start, end, interval)
        cached = await self._cache_get(key)
        if cached:
            return cached

        asset_class = self.classify(symbol)
        db_cached = await self._db_cache_get(symbol, interval, start, end)
        if db_cached:
            result = {"symbol": symbol, "asset_class": asset_class, "interval": interval, "source": "db-cache", "data": db_cached}
            await self._cache_set(key, result, 15)
            return result

        official_only = self.settings.feed_policy == "official"
        # No vendor serves native 45m candles: fetch 15m and aggregate 3 × 15m.
        fetch_interval = "15m" if interval == "45m" else interval
        bars, source = await self._fetch_keyed(symbol, asset_class, start, end, fetch_interval)
        if not bars and not official_only:
            bars = await self._fetch_yahoo(symbol, fetch_interval, start, end)
            source = "yahoo" if bars else None
        if not bars and asset_class == "crypto":
            bars = await self._fetch_ccxt(symbol, fetch_interval, start, end)
            source = "ccxt" if bars else None
        if not bars and not official_only and settings.ENABLE_OPENBB:
            bars = await self._fetch_openbb(symbol, fetch_interval, start, end)
            source = "openbb" if bars else None
        if bars and interval == "45m":
            bars = self._resample_45m(bars)
            if not bars:
                source = None
        if not bars:
            bars = self.synthetic_bars(symbol, start, end, interval)
            source = "synthetic"

        result = {"symbol": symbol, "asset_class": asset_class, "interval": interval, "source": source, "data": bars}
        mem_ttl = 60 if interval in ("1d", "1w", "1M") else 15
        await self._cache_set(key, result, mem_ttl)
        if source not in ("db-cache",):
            await self._db_cache_set(symbol, asset_class, interval, start, end, bars)
        return result

    async def get_quote(self, symbol: str) -> Optional[Dict[str, Any]]:
        symbol = self.validate_symbol(symbol)
        key = self._key("quote", symbol)
        cached = await self._cache_get(key)
        if cached:
            refreshed = self._apply_tick_to_legacy_quote(symbol, cached)
            return self._decorate_quote_freshness(refreshed)

        # Prefer a genuine real-time price (Finnhub / Binance) over the
        # daily-bar close so the UI never shows yesterday's market when a
        # live feed is available.
        live = await self._get_live_quote(symbol, self.classify(symbol))
        if live is not None:
            live = self._decorate_quote_freshness(live, live=True)
            # Short cache so polling surfaces fresh ticks; the longer-lived
            # "lastlive" copy below covers brief feed outages.
            await self._cache_set(key, live, 15)
            # Remember the last genuine live quote: if the feed is briefly
            # unavailable (rate limit / outage), serve that last live value
            # instead of silently falling back to a delayed daily close.
            await self._cache_set(self._key("lastlive", symbol), live, 900)
            return live
        held = await self._cache_get(self._key("lastlive", symbol))
        if held is not None:
            refreshed = self._apply_tick_to_legacy_quote(symbol, held)
            return self._decorate_quote_freshness(refreshed)

        end = datetime.utcnow().strftime("%Y-%m-%d")
        start = (datetime.utcnow() - timedelta(days=10)).strftime("%Y-%m-%d")
        ohlcv = await self.get_ohlcv(symbol, start, end, "1d")
        bars = ohlcv.get("data") or []
        if not bars:
            return None
        last = bars[-1]
        prev_close = bars[-2]["close"] if len(bars) > 1 else last["open"]
        change = last["close"] - prev_close
        quote = {
            "symbol": symbol,
            "price": round(last["close"], 6),
            "change": round(change, 6),
            "change_pct": round(change / prev_close * 100, 4) if prev_close else 0.0,
            "open": last["open"],
            "high": last["high"],
            "low": last["low"],
            "volume": int(last["volume"]),
            "source": ohlcv.get("source"),
            "as_of": last["date"],
            "fetched_at": time.time(),
            "live": False,
            "delayed": True,
            "age_seconds": 0.0,
        }
        await self._cache_set(key, quote, 60)
        return quote

    async def get_history_df(
        self, symbol: str, start: str, end: str, interval: str = "1d"
    ) -> pd.DataFrame:
        ohlcv = await self.get_ohlcv(symbol, start, end, interval)
        return self.to_frame(ohlcv["data"], interval)

    @staticmethod
    def to_frame(bars: List[Dict[str, Any]], interval: str = "1d") -> pd.DataFrame:
        if not bars:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = pd.DataFrame(bars)
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").sort_index()
        cols = ["open", "high", "low", "close", "volume"]
        return df[[c for c in cols if c in df.columns]].astype(float)

    async def close(self) -> None:
        if self._redis:
            try:
                await self._redis.aclose()
            except Exception:
                pass
