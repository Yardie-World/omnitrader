"""Autonomous Desk — multi-market paper trading engine with an AI council.

The desk is a persistent paper-trading loop: seven agent roles (SCOUT,
GUARDIAN, COUNCIL, ALLOCATOR, ROUTER, SCRIBE, LEDGER) scan a broad multi-asset
universe on public market data, deliberate before acting, size every paper
position risk-first and mark it to market until an exit fires.

Universe: crypto majors and memecoins (Binance 24/7 quotes) plus forex,
metals, energy, indices and US stocks/ETFs (Yahoo Finance public charts).
Closed, stale or synthetic feeds are shown in the watch list but never traded.

Decision stack:
* SCOUT      multi-timeframe momentum (1m / 3m / 15m / 60m) + ATR + liquidity
* GUARDIAN   quant gate: trend alignment, cost edge, liquidity, volatility,
              no chasing, freshness of the quote
* COUNCIL    configurable AI model roster (auto ranking, manual primary,
              automatic failover when a model errors, times out or runs out of
              credit); deterministic quant rules only if every model fails
* ALLOCATOR  risk-based size (<= 2% of equity lost at the stop, leverage cap)
* ROUTER     paper fill model (class-specific fee + slippage)
* SCRIBE     every scan, veto, fill and exit journalled with its reason
* LEDGER     marks, breakeven/trailing stops and the running paper account

Paper only: the engine never calls a broker client and never places live
orders.  The target is a goal, not a promise — leveraged trading can lose
everything, and no model can guarantee profits.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
import weakref
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.desk import DeskEvent, DeskSession, DeskTrade
from app.models.types import utcnow

logger = logging.getLogger(__name__)
settings = get_settings()

# --------------------------------------------------------------------------- #
# Desk parameters
# --------------------------------------------------------------------------- #
DEFAULT_CAPITAL = 1.0
DEFAULT_TARGET = 300.0
MAX_CAPITAL = 10_000_000.0
MAX_TARGET = 10_000_000.0

RISK_PER_TRADE_PCT = 2.0        # max % of equity lost if the stop is hit
TAKE_PROFIT_RR = 2.0            # target distance = 2 x stop distance
TRAIL_BREAKEVEN_R = 1.0         # move stop to breakeven after +1R
TRAIL_LOCK_R = 1.5              # trail one R behind price after +1.5R
MIN_QUANT_SCORE = 60.0          # GUARDIAN minimum composite score
COUNCIL_FALLBACK_MARGIN = 2.0   # quant-only approval needs score >= min + margin
COOLDOWN_SECONDS = 45           # pause between trades
SYMBOL_LOSS_COOLDOWN_SECONDS = 300  # step back from a symbol after a loss
COUNCIL_CACHE_SECONDS = 120     # reuse a fresh AI review for the same setup
COUNCIL_REJECT_COOLDOWN = 45    # short desk-wide pause after an AI veto
COUNCIL_REJECT_SYMBOL_COOLDOWN = 300  # pause the rejected symbol; other setups may still be reviewed
COUNCIL_WAIT_COOLDOWN = 60      # wait after an AI "wait"
MAX_HOLD_SECONDS = 1800         # time stop for a stalled position
SCAN_LOG_EVERY = 30.0           # SCOUT scan summary cadence
MARK_LOG_EVERY = 60.0           # LEDGER mark cadence while a position is open
TICK_SECONDS = 2.0              # engine cadence with at least one running session
IDLE_SECONDS = 6.0              # quote refresh cadence while no desk is running
KLINE_REFRESH_SECONDS = 600.0   # re-seed historical bars every 10 minutes
YAHOO_REFRESH_SECONDS = 15.0    # Yahoo spark throttle (avoids rate limits)
MAX_CURVE_POINTS = 720
MIN_EQUITY_FRACTION = 0.02      # stop the desk if equity falls to 2% of start

BINANCE = "https://api.binance.com/api/v3"
YAHOO_SPARK = "https://query1.finance.yahoo.com/v8/finance/spark"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

ASSET_CLASS_LABELS: Dict[str, str] = {
    "crypto": "Crypto majors",
    "memecoin": "Memecoins",
    "forex": "Forex",
    "metal": "Metals",
    "energy": "Energy",
    "index": "Indices",
    "stock": "Stocks & ETFs",
}


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    asset_class: str
    feed: str
    feed_symbol: str
    leverage_cap: float
    fee_rate: float
    slippage_bps: float
    stale_after: float
    min_volume: float
    min_move_3m_pct: float
    min_move_15m_pct: float
    vol_floor_pct: float
    vol_cap_pct: float
    default_atr_pct: float
    min_stop_pct: float
    max_stop_pct: float

    @property
    def base(self) -> str:
        return self.symbol.split("/")[0]

    @property
    def round_trip_cost_pct(self) -> float:
        return 2.0 * (self.fee_rate + self.slippage_bps / 10_000.0) * 100.0


_CLASS_DEFAULTS: Dict[str, Dict[str, float]] = {
    "crypto": dict(leverage_cap=5.0, fee_rate=0.0004, slippage_bps=1.0, stale_after=180.0,
                   min_volume=5_000_000.0, min_move_3m_pct=0.10, min_move_15m_pct=0.30,
                   vol_floor_pct=0.08, vol_cap_pct=4.0, default_atr_pct=0.45,
                   min_stop_pct=0.35, max_stop_pct=2.5),
    "memecoin": dict(leverage_cap=3.0, fee_rate=0.0008, slippage_bps=3.0, stale_after=180.0,
                     min_volume=500_000.0, min_move_3m_pct=0.22, min_move_15m_pct=0.65,
                     vol_floor_pct=0.20, vol_cap_pct=9.0, default_atr_pct=1.10,
                     min_stop_pct=0.80, max_stop_pct=5.0),
    "forex": dict(leverage_cap=10.0, fee_rate=0.00005, slippage_bps=0.5, stale_after=1800.0,
                  min_volume=0.0, min_move_3m_pct=0.02, min_move_15m_pct=0.07,
                  vol_floor_pct=0.02, vol_cap_pct=1.2, default_atr_pct=0.12,
                  min_stop_pct=0.08, max_stop_pct=0.8),
    "metal": dict(leverage_cap=5.0, fee_rate=0.00006, slippage_bps=0.8, stale_after=900.0,
                  min_volume=0.0, min_move_3m_pct=0.06, min_move_15m_pct=0.20,
                  vol_floor_pct=0.08, vol_cap_pct=3.0, default_atr_pct=0.35,
                  min_stop_pct=0.25, max_stop_pct=1.8),
    "energy": dict(leverage_cap=4.0, fee_rate=0.00008, slippage_bps=1.0, stale_after=900.0,
                   min_volume=0.0, min_move_3m_pct=0.10, min_move_15m_pct=0.32,
                   vol_floor_pct=0.12, vol_cap_pct=4.0, default_atr_pct=0.55,
                   min_stop_pct=0.40, max_stop_pct=2.5),
    "index": dict(leverage_cap=5.0, fee_rate=0.00005, slippage_bps=0.6, stale_after=600.0,
                  min_volume=0.0, min_move_3m_pct=0.04, min_move_15m_pct=0.14,
                  vol_floor_pct=0.05, vol_cap_pct=2.5, default_atr_pct=0.28,
                  min_stop_pct=0.20, max_stop_pct=1.2),
    "stock": dict(leverage_cap=4.0, fee_rate=0.00007, slippage_bps=0.8, stale_after=600.0,
                  min_volume=0.0, min_move_3m_pct=0.07, min_move_15m_pct=0.22,
                  vol_floor_pct=0.08, vol_cap_pct=3.5, default_atr_pct=0.45,
                  min_stop_pct=0.30, max_stop_pct=2.0),
}


def _inst(symbol: str, name: str, asset_class: str, feed: str, feed_symbol: str) -> Instrument:
    return Instrument(symbol=symbol, name=name, asset_class=asset_class, feed=feed,
                      feed_symbol=feed_symbol, **_CLASS_DEFAULTS[asset_class])


_INSTRUMENT_LIST: List[Instrument] = [
    # Crypto majors / large caps (Binance spot, 24/7)
    _inst("BTC/USDT", "Bitcoin", "crypto", "binance", "BTCUSDT"),
    _inst("ETH/USDT", "Ethereum", "crypto", "binance", "ETHUSDT"),
    _inst("BNB/USDT", "BNB", "crypto", "binance", "BNBUSDT"),
    _inst("SOL/USDT", "Solana", "crypto", "binance", "SOLUSDT"),
    _inst("XRP/USDT", "XRP", "crypto", "binance", "XRPUSDT"),
    _inst("ADA/USDT", "Cardano", "crypto", "binance", "ADAUSDT"),
    _inst("AVAX/USDT", "Avalanche", "crypto", "binance", "AVAXUSDT"),
    _inst("LINK/USDT", "Chainlink", "crypto", "binance", "LINKUSDT"),
    _inst("LTC/USDT", "Litecoin", "crypto", "binance", "LTCUSDT"),
    _inst("DOT/USDT", "Polkadot", "crypto", "binance", "DOTUSDT"),
    _inst("BCH/USDT", "Bitcoin Cash", "crypto", "binance", "BCHUSDT"),
    _inst("SUI/USDT", "Sui", "crypto", "binance", "SUIUSDT"),
    _inst("NEAR/USDT", "NEAR Protocol", "crypto", "binance", "NEARUSDT"),
    _inst("UNI/USDT", "Uniswap", "crypto", "binance", "UNIUSDT"),
    _inst("HBAR/USDT", "Hedera", "crypto", "binance", "HBARUSDT"),
    # Memecoins (Binance spot, 24/7)
    _inst("DOGE/USDT", "Dogecoin", "memecoin", "binance", "DOGEUSDT"),
    _inst("SHIB/USDT", "Shiba Inu", "memecoin", "binance", "SHIBUSDT"),
    _inst("PEPE/USDT", "Pepe", "memecoin", "binance", "PEPEUSDT"),
    _inst("BONK/USDT", "Bonk", "memecoin", "binance", "BONKUSDT"),
    _inst("WIF/USDT", "dogwifhat", "memecoin", "binance", "WIFUSDT"),
    _inst("FLOKI/USDT", "Floki", "memecoin", "binance", "FLOKIUSDT"),
    _inst("PENGU/USDT", "Pudgy Penguins", "memecoin", "binance", "PENGUUSDT"),
    _inst("TRUMP/USDT", "Official Trump", "memecoin", "binance", "TRUMPUSDT"),
    # Forex majors and crosses (Yahoo Finance)
    _inst("EUR/USD", "Euro / US Dollar", "forex", "yahoo", "EURUSD=X"),
    _inst("GBP/USD", "British Pound / US Dollar", "forex", "yahoo", "GBPUSD=X"),
    _inst("USD/JPY", "US Dollar / Japanese Yen", "forex", "yahoo", "USDJPY=X"),
    _inst("AUD/USD", "Australian Dollar / US Dollar", "forex", "yahoo", "AUDUSD=X"),
    _inst("USD/CAD", "US Dollar / Canadian Dollar", "forex", "yahoo", "USDCAD=X"),
    _inst("USD/CHF", "US Dollar / Swiss Franc", "forex", "yahoo", "USDCHF=X"),
    _inst("NZD/USD", "New Zealand Dollar / US Dollar", "forex", "yahoo", "NZDUSD=X"),
    _inst("EUR/GBP", "Euro / British Pound", "forex", "yahoo", "EURGBP=X"),
    _inst("EUR/JPY", "Euro / Japanese Yen", "forex", "yahoo", "EURJPY=X"),
    _inst("GBP/JPY", "British Pound / Japanese Yen", "forex", "yahoo", "GBPJPY=X"),
    # Metals and energy (Yahoo Finance futures)
    _inst("XAU/USD", "Gold futures", "metal", "yahoo", "GC=F"),
    _inst("XAG/USD", "Silver futures", "metal", "yahoo", "SI=F"),
    _inst("WTI/USD", "Crude Oil WTI futures", "energy", "yahoo", "CL=F"),
    # Indices (Yahoo Finance)
    _inst("SPX500", "S&P 500 Index", "index", "yahoo", "^GSPC"),
    _inst("NAS100", "Nasdaq Composite", "index", "yahoo", "^IXIC"),
    _inst("DOW30", "Dow Jones Industrial Average", "index", "yahoo", "^DJI"),
    _inst("DAX40", "DAX Index", "index", "yahoo", "^GDAXI"),
    # Stocks and ETFs (Yahoo Finance)
    _inst("SPY", "SPDR S&P 500 ETF", "stock", "yahoo", "SPY"),
    _inst("QQQ", "Invesco QQQ Trust", "stock", "yahoo", "QQQ"),
    _inst("AAPL", "Apple Inc.", "stock", "yahoo", "AAPL"),
    _inst("NVDA", "NVIDIA Corp.", "stock", "yahoo", "NVDA"),
    _inst("TSLA", "Tesla Inc.", "stock", "yahoo", "TSLA"),
    _inst("MSFT", "Microsoft Corp.", "stock", "yahoo", "MSFT"),
    _inst("META", "Meta Platforms", "stock", "yahoo", "META"),
]

INSTRUMENTS: Dict[str, Instrument] = {i.symbol: i for i in _INSTRUMENT_LIST}
UNIVERSE: List[str] = [i.symbol for i in _INSTRUMENT_LIST]
PAIRS: Dict[str, str] = {i.symbol: i.feed_symbol for i in _INSTRUMENT_LIST if i.feed == "binance"}
BINANCE_SYMBOLS: List[str] = [i.symbol for i in _INSTRUMENT_LIST if i.feed == "binance"]
YAHOO_SYMBOLS: List[str] = [i.symbol for i in _INSTRUMENT_LIST if i.feed == "yahoo"]

# --------------------------------------------------------------------------- #
# In-memory market cache (quotes + rolling price history + 1m bars)
# --------------------------------------------------------------------------- #
_QUOTES: Dict[str, Dict[str, Any]] = {}
_HISTORY: Dict[str, Deque[Tuple[float, float]]] = {}
_BARS: Dict[str, Deque[Tuple[float, float]]] = {}
_CLIENT: Optional[httpx.AsyncClient] = None
_CLIENT_LOOP: Optional[asyncio.AbstractEventLoop] = None
_LAST_BARS_SEED: float = 0.0
_LAST_YAHOO_REFRESH: float = 0.0
_LAST_REFRESH_AT: float = 0.0
_LAST_ERROR: Optional[str] = None
_LAST_UNIVERSE_SOURCE: str = "none"

_REVIEW_CACHE: Dict[str, Dict[str, Any]] = {}

_RUNNING = False
_TASK: Optional[asyncio.Task] = None
_WAKE: Optional[asyncio.Event] = None

_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[str, asyncio.Lock]]" = weakref.WeakKeyDictionary()


def _mutex(key: Optional[str] = None) -> asyncio.Lock:
    """Per-user mutex for desk session mutations.

    A single global lock meant one user's slow AI-council review (the tick holds
    the lock across the LLM call) froze every other user's desk and API actions.
    Each user now gets an independent lock; ``key=None`` falls back to a shared
    lock for callers that do not have a user id.
    """
    loop = asyncio.get_running_loop()
    locks = _LOCKS.get(loop)
    if locks is None:
        locks = {}
        _LOCKS[loop] = locks
    name = str(key) if key else "_global"
    lock = locks.get(name)
    if lock is None:
        if len(locks) > 4096:
            for k in [k for k, existing in locks.items() if not existing.locked()]:
                locks.pop(k, None)
        lock = asyncio.Lock()
        locks[name] = lock
    return lock


# --------------------------------------------------------------------------- #
# Small formatting helpers
# --------------------------------------------------------------------------- #
def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _local_clock(dt_utc_naive: datetime) -> str:
    try:
        return dt_utc_naive.replace(tzinfo=timezone.utc).astimezone().strftime("%H:%M")
    except Exception:
        return "--:--"


def _fmt_price(p: float) -> str:
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:,.4f}"
    return f"{p:.6f}"


def _fmt_qty(q: float) -> str:
    if q >= 1000:
        return f"{q:,.2f}"
    if q >= 1:
        return f"{q:.4f}"
    return f"{q:.6f}"


def _fmt_pct(v: Optional[float], digits: int = 2) -> str:
    if v is None:
        return "n/a"
    return f"{v:+.{digits}f}%"


def _fnum(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _base(symbol: str) -> str:
    inst = INSTRUMENTS.get(symbol)
    if inst is not None:
        return inst.base
    return symbol.split("/")[0]


def _asset_class(symbol: str) -> str:
    inst = INSTRUMENTS.get(symbol)
    return inst.asset_class if inst is not None else "crypto"


def _end_of_day_utc() -> datetime:
    """Local 23:59:59 today, expressed as naive UTC (the DB's convention)."""
    local_now = datetime.now().astimezone()
    end_local = local_now.replace(hour=23, minute=59, second=59, microsecond=0)
    return end_local.astimezone(timezone.utc).replace(tzinfo=None)


# --------------------------------------------------------------------------- #
# Market data: live Binance tickers + Yahoo Finance spark bars.
# Closed, stale or unavailable markets are reported honestly and never traded.
# --------------------------------------------------------------------------- #
def _get_client() -> httpx.AsyncClient:
    global _CLIENT, _CLIENT_LOOP
    loop = asyncio.get_running_loop()
    if _CLIENT is None or _CLIENT.is_closed or _CLIENT_LOOP is not loop:
        _CLIENT = httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=5.0),
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=20, keepalive_expiry=60.0),
            headers={"User-Agent": BROWSER_UA, "Accept": "application/json"},
        )
        _CLIENT_LOOP = loop
    return _CLIENT
def _append_history(symbol: str, ts: float, price: float) -> None:
    if not math.isfinite(price) or price <= 0:
        return
    hist = _HISTORY.setdefault(symbol, deque(maxlen=1500))
    if not hist or ts > hist[-1][0]:
        hist.append((ts, price))


async def _fetch_binance_tickers(
    client: httpx.AsyncClient, insts: List[Instrument], now: float
) -> Dict[str, Dict[str, Any]]:
    """Batch 24h tickers (compact JSON; Binance rejects whitespace in symbols)."""
    out: Dict[str, Dict[str, Any]] = {}
    chunks = [insts[i:i + 8] for i in range(0, len(insts), 8)]

    async def _one(chunk: List[Instrument]) -> Dict[str, Dict[str, Any]]:
        local: Dict[str, Dict[str, Any]] = {}
        try:
            params = {"symbols": json.dumps([i.feed_symbol for i in chunk], separators=(",", ":"))}
            resp = await client.get(f"{BINANCE}/ticker/24hr", params=params)
            if resp.status_code != 200:
                return local
            data = resp.json()
            if not isinstance(data, list):
                return local
            by_feed = {str(x.get("symbol")): x for x in data if isinstance(x, dict)}
            for inst in chunk:
                row = by_feed.get(inst.feed_symbol)
                if not row:
                    continue
                price = _fnum(row.get("lastPrice"))
                if price <= 0:
                    continue
                local[inst.symbol] = {
                    "symbol": inst.symbol,
                    "price": price,
                    "change_pct": _fnum(row.get("priceChangePercent")),
                    "high": _fnum(row.get("highPrice"), price),
                    "low": _fnum(row.get("lowPrice"), price),
                    "quote_volume": _fnum(row.get("quoteVolume")),
                    "source": "binance",
                    "feed": "binance",
                    "ts": now,
                    "quote_ts": now,
                    "live": True,
                    "delayed": False,
                    "synthetic": False,
                }
        except Exception:
            return local
        return local

    results = await asyncio.gather(*(_one(c) for c in chunks), return_exceptions=True)
    for res in results:
        if isinstance(res, dict):
            out.update(res)
    return out


async def _fetch_binance_klines(
    client: httpx.AsyncClient, inst: Instrument, limit: int = 121
) -> List[Tuple[float, float]]:
    """Closed 1m candles → [(close_time_epoch, close_price)] for momentum/ATR."""
    try:
        resp = await client.get(
            f"{BINANCE}/klines",
            params={"symbol": inst.feed_symbol, "interval": "1m", "limit": limit},
        )
        if resp.status_code != 200:
            return []
        rows = resp.json()
        if not isinstance(rows, list):
            return []
        now = time.time()
        out: List[Tuple[float, float]] = []
        for row in rows[:-1]:  # drop the still-forming candle
            try:
                close_ts = int(row[0]) / 1000.0 + 60.0
                close_px = float(row[4])
            except (TypeError, ValueError, IndexError):
                continue
            if close_px > 0 and close_ts <= now:
                out.append((close_ts, close_px))
        return out
    except Exception:
        return []


async def _refresh_yahoo(
    client: httpx.AsyncClient, now: float, *, force: bool = False
) -> Dict[str, Dict[str, Any]]:
    """Fetch 1m spark bars for forex / metals / energy / indices / stocks."""
    global _LAST_YAHOO_REFRESH
    if not force and now - _LAST_YAHOO_REFRESH < YAHOO_REFRESH_SECONDS:
        return {}
    _LAST_YAHOO_REFRESH = now
    insts = [INSTRUMENTS[s] for s in YAHOO_SYMBOLS]
    chunks = [insts[i:i + 10] for i in range(0, len(insts), 10)]

    async def _one(chunk: List[Instrument]) -> Dict[str, Dict[str, Any]]:
        local: Dict[str, Dict[str, Any]] = {}
        try:
            resp = await client.get(
                YAHOO_SPARK,
                params={
                    "symbols": ",".join(i.feed_symbol for i in chunk),
                    "range": "1d",
                    "interval": "1m",
                },
            )
            if resp.status_code != 200:
                return local
            payload = resp.json()
            if not isinstance(payload, dict):
                return local
        except Exception:
            return local
        for inst in chunk:
            block = payload.get(inst.feed_symbol)
            if not isinstance(block, dict):
                continue
            ts_arr = block.get("timestamp") or []
            cl_arr = block.get("close") or []
            pairs: List[Tuple[float, float]] = []
            for t_raw, c_raw in zip(ts_arr, cl_arr):
                if c_raw is None:
                    continue
                tf = _fnum(t_raw)
                cf = _fnum(c_raw)
                if tf > 0 and cf > 0:
                    pairs.append((tf, cf))
            if not pairs:
                continue
            pairs.sort(key=lambda x: x[0])
            bars: List[Tuple[float, float]] = []
            for tf, cf in pairs:
                if bars and tf <= bars[-1][0]:
                    continue
                bars.append((tf, cf))
            bars = bars[-120:]
            last_ts, last_price = bars[-1]
            prev = _fnum(block.get("previousClose") or block.get("chartPreviousClose"))
            closes = [p for _, p in bars]
            age = max(0.0, now - last_ts)
            quote = {
                "symbol": inst.symbol,
                "price": last_price,
                "change_pct": ((last_price / prev - 1.0) * 100.0) if prev > 0 else 0.0,
                "high": max(closes),
                "low": min(closes),
                "quote_volume": 0.0,
                "source": "yahoo",
                "feed": "yahoo",
                "ts": now,
                "quote_ts": last_ts,
                "live": age <= inst.stale_after,
                "delayed": age > 90.0,
                "synthetic": False,
            }
            _QUOTES[inst.symbol] = quote
            # Merge bars into the existing series instead of replacing it, and keep
            # appending each refresh's live price.  Yahoo spark bars are sparse
            # (FX can arrive every 1-2 min, some feeds are delayed), so replacing
            # history on every refresh left 1m/3m/15m/60m lookbacks empty and
            # non-crypto symbols stayed "warming up multi-timeframe history" forever.
            merged_bars: Dict[float, float] = {
                float(ts): float(px) for ts, px in (list(_BARS.get(inst.symbol) or []) + bars)
            }
            ordered_bars = sorted(merged_bars.items(), key=lambda x: x[0])[-240:]
            _BARS[inst.symbol] = deque(ordered_bars, maxlen=240)

            hist = _HISTORY.setdefault(inst.symbol, deque(maxlen=1500))
            merged_hist: Dict[float, float] = {float(ts): float(px) for ts, px in hist}
            for ts, px in bars:
                merged_hist[float(ts)] = float(px)
            merged_hist[float(now)] = float(last_price)
            ordered_hist = sorted(merged_hist.items(), key=lambda x: x[0])[-1500:]
            hist.clear()
            hist.extend(ordered_hist)
            local[inst.symbol] = quote
        return local

    results = await asyncio.gather(*(_one(c) for c in chunks), return_exceptions=True)
    merged: Dict[str, Dict[str, Any]] = {}
    for res in results:
        if isinstance(res, dict):
            merged.update(res)
    return merged


async def _seed_bars() -> None:
    """Warm multi-timeframe history for every feed (throttled by the loop)."""
    now = time.time()
    client = _get_client()
    insts = [INSTRUMENTS[s] for s in BINANCE_SYMBOLS]
    results = await asyncio.gather(
        *(_fetch_binance_klines(client, inst) for inst in insts), return_exceptions=True
    )
    for inst, rows in zip(insts, results):
        if not isinstance(rows, list) or not rows:
            continue
        _BARS[inst.symbol] = deque(rows[-150:], maxlen=150)
        hist = _HISTORY.setdefault(inst.symbol, deque(maxlen=1500))
        merged = sorted([*hist, *rows], key=lambda item: item[0])
        hist.clear()
        hist.extend(merged[-1500:])
    try:
        await _refresh_yahoo(client, now, force=True)
    except Exception as exc:  # pragma: no cover - network dependent
        logger.debug("desk yahoo seed failed: %s", type(exc).__name__)


async def _refresh_quotes() -> Dict[str, Dict[str, Any]]:
    """Fetch fresh quotes for every feed; stale symbols keep their last quote."""
    global _LAST_REFRESH_AT, _LAST_UNIVERSE_SOURCE
    now = time.time()
    client = _get_client()
    insts = [INSTRUMENTS[s] for s in BINANCE_SYMBOLS]
    bin_res, yah_res = await asyncio.gather(
        _fetch_binance_tickers(client, insts, now),
        _refresh_yahoo(client, now, force=False),
        return_exceptions=True,
    )
    fresh: Dict[str, Dict[str, Any]] = {}
    if isinstance(bin_res, dict):
        for sym, quote in bin_res.items():
            _QUOTES[sym] = quote
            _append_history(sym, now, float(quote["price"]))
            fresh[sym] = quote
    if isinstance(yah_res, dict):
        fresh.update(yah_res)
    if fresh:
        _LAST_REFRESH_AT = now
        sources = {q.get("source") for q in _QUOTES.values() if q.get("source")}
        if len(sources) > 1:
            _LAST_UNIVERSE_SOURCE = "binance+yahoo"
        elif sources:
            _LAST_UNIVERSE_SOURCE = next(iter(sources))
        else:
            _LAST_UNIVERSE_SOURCE = "none"
    return fresh


# --------------------------------------------------------------------------- #
# Momentum / volatility / freshness helpers
# --------------------------------------------------------------------------- #
def _price_ago(symbol: str, seconds: float, now: float) -> Optional[float]:
    hist = _HISTORY.get(symbol)
    if not hist:
        return None
    target = now - seconds
    inst = INSTRUMENTS.get(symbol)
    if inst is not None and inst.feed == "yahoo":
        # Yahoo 1m bars for FX/indices can be sparse (1-2 min gaps) and delayed;
        # live prices are appended every refresh, so this tolerance only bridges
        # the initial warm-up or feed gaps.
        tolerance = max(150.0, min(420.0, seconds * 0.35))
    else:
        tolerance = max(75.0, min(180.0, seconds * 0.25))
    for ts, price in reversed(hist):
        if ts <= target:
            if target - ts > tolerance:
                return None
            return price
    return None


def _momentum(symbol: str, now: float) -> Optional[Dict[str, Optional[float]]]:
    quote = _QUOTES.get(symbol)
    if not quote or not quote.get("price"):
        return None
    price = float(quote["price"])
    p1 = _price_ago(symbol, 60.0, now)
    p3 = _price_ago(symbol, 180.0, now)
    p15 = _price_ago(symbol, 900.0, now)
    if not p1 or not p3 or not p15 or p1 <= 0 or p3 <= 0 or p15 <= 0:
        return None
    p60 = _price_ago(symbol, 3600.0, now)
    return {
        "r_1m": price / p1 - 1.0,
        "r_3m": price / p3 - 1.0,
        "r_15m": price / p15 - 1.0,
        "r_60m": (price / p60 - 1.0) if p60 and p60 > 0 else None,
    }


def _atr_pct(symbol: str, inst: Instrument) -> float:
    """Expected 15-minute range in % from recent 1m closes (fallback: class default)."""
    bars = _BARS.get(symbol)
    default = inst.default_atr_pct
    if not bars or len(bars) < 8:
        return default
    closes = [p for _, p in list(bars)[-31:]]
    moves: List[float] = []
    for prev, cur in zip(closes, closes[1:]):
        if prev > 0:
            moves.append(abs(cur / prev - 1.0) * 100.0)
    if not moves:
        return default
    mean_abs = sum(moves) / len(moves)
    atr = mean_abs * math.sqrt(15.0)
    if atr <= 0:
        return default
    return round(_clamp(atr, default * 0.25, default * 4.0), 3)


def _market_session_open(inst: Instrument, now: float) -> bool:
    """Crypto trades 24/7; every other class is weekday-only (UTC)."""
    if inst.feed == "binance":
        return True
    return datetime.fromtimestamp(now, tz=timezone.utc).weekday() < 5


def _quote_status(inst: Instrument, quote: Optional[Dict[str, Any]], now: float) -> Dict[str, Any]:
    if not quote or not quote.get("price"):
        return {
            "status": "no data", "note": "no quote yet", "age_seconds": None,
            "stale": True, "market_open": False, "tradable": False,
        }
    quote_ts = _fnum(quote.get("quote_ts") or quote.get("ts"))
    age = max(0.0, now - quote_ts) if quote_ts > 0 else None
    day_open = _market_session_open(inst, now)
    stale = age is None or age > inst.stale_after
    if bool(quote.get("synthetic")):
        return {"status": "synthetic", "note": "synthetic feed is never traded", "age_seconds": age,
                "stale": True, "market_open": False, "tradable": False}
    if not day_open:
        return {"status": "market closed", "note": "market closed (weekend)", "age_seconds": age,
                "stale": stale, "market_open": False, "tradable": False}
    if stale:
        return {"status": "stale", "note": "quote is stale — market closed or feed delayed",
                "age_seconds": age, "stale": True, "market_open": False, "tradable": False}
    return {"status": "live", "note": "live", "age_seconds": age,
            "stale": False, "market_open": True, "tradable": True}
# --------------------------------------------------------------------------- #
# SCOUT + GUARDIAN: multi-timeframe evaluation, scoring and risk plan
# --------------------------------------------------------------------------- #
def _plan_for(inst: Instrument, atr_pct: float) -> Dict[str, float]:
    cost = inst.round_trip_cost_pct
    stop_pct = _clamp(max(atr_pct * 0.85, 2.5 * cost), inst.min_stop_pct, inst.max_stop_pct)
    tp_pct = stop_pct * TAKE_PROFIT_RR
    leverage = _clamp(RISK_PER_TRADE_PCT / stop_pct, 0.1, inst.leverage_cap)
    return {
        "stop_pct": round(stop_pct, 3),
        "take_profit_pct": round(tp_pct, 3),
        "rr": round(tp_pct / stop_pct, 2) if stop_pct > 0 else 0.0,
        "leverage": round(leverage, 2),
        "risk_pct": round(leverage * stop_pct, 2),
    }


def _base_eval(inst: Instrument, quote: Optional[Dict[str, Any]], status: Dict[str, Any],
               atr_pct: float, now: float) -> Dict[str, Any]:
    price = float(quote["price"]) if quote and quote.get("price") else None
    return {
        "symbol": inst.symbol,
        "name": inst.name,
        "asset_class": inst.asset_class,
        "side": None,
        "score": 0.0,
        "price": price,
        "source": quote.get("source") if quote else None,
        "status": status["status"],
        "note": status["note"],
        "market_open": status["market_open"],
        "stale": status["stale"],
        "tradable": status["tradable"],
        "age_seconds": round(status["age_seconds"], 1) if status.get("age_seconds") is not None else None,
        "quote_volume": float(quote.get("quote_volume") or 0.0) if quote else 0.0,
        "atr_pct": round(atr_pct, 3),
        "round_trip_cost_pct": round(inst.round_trip_cost_pct, 4),
        "r_1m_pct": None,
        "r_3m_pct": None,
        "r_15m_pct": None,
        "r_60m_pct": None,
        "stop_pct": None,
        "take_profit_pct": None,
        "rr": None,
        "leverage": None,
        "risk_pct": None,
        "eligible": False,
        "blocked": False,
        "reason": status["note"],
    }


def _evaluate(inst: Instrument, quote: Optional[Dict[str, Any]], now: float) -> Dict[str, Any]:
    """Full deliberation for one instrument. Never raises; always returns an eval."""
    status = _quote_status(inst, quote, now)
    atr_pct = _atr_pct(inst.symbol, inst) if quote else inst.default_atr_pct
    out = _base_eval(inst, quote, status, atr_pct, now)
    if not status["tradable"]:
        return out

    mom = _momentum(inst.symbol, now)
    if not mom:
        out["reason"] = "warming up multi-timeframe history"
        return out
    r1 = mom["r_1m"] * 100.0
    r3 = mom["r_3m"] * 100.0
    r15 = mom["r_15m"] * 100.0
    r60 = (mom["r_60m"] * 100.0) if mom.get("r_60m") is not None else None
    out.update({"r_1m_pct": round(r1, 3), "r_3m_pct": round(r3, 3),
                "r_15m_pct": round(r15, 3), "r_60m_pct": round(r60, 3) if r60 is not None else None})
    cost = inst.round_trip_cost_pct
    plan = _plan_for(inst, atr_pct)
    out.update({"stop_pct": plan["stop_pct"], "take_profit_pct": plan["take_profit_pct"],
                "rr": plan["rr"], "leverage": plan["leverage"], "risk_pct": plan["risk_pct"]})
    out["deliberation"] = {}

    # 1) Trend alignment across 3m / 15m and, when available, 60m.
    core = [r3, r15] + ([r60] if r60 is not None else [])
    side = "long" if sum(core) > 0 else "short"
    sign = 1.0 if side == "long" else -1.0
    out["side"] = side
    if any(c * sign <= 0 for c in core):
        out["reason"] = "timeframes conflict (3m / 15m / 60m not aligned)"
        return out

    # 2) Minimum move thresholds by asset class.
    if abs(r3) < inst.min_move_3m_pct or abs(r15) < inst.min_move_15m_pct:
        out["reason"] = (
            f"move too small: 3m {r3:+.2f}% (needs {inst.min_move_3m_pct:.2f}%) / "
            f"15m {r15:+.2f}% (needs {inst.min_move_15m_pct:.2f}%)"
        )
        return out

    # 3) Anti-chasing and reversal checks on the 1m timeframe.
    if abs(r1) > 2.5 * abs(r15) and abs(r1) > 1.5 * inst.min_move_3m_pct:
        out["reason"] = f"overextended 1m spike {r1:+.2f}% vs 15m {r15:+.2f}% — not chasing"
        out["side"] = None
        return out
    if r1 * sign < 0 and abs(r1) > max(0.75 * abs(r3), 0.5 * inst.min_move_3m_pct):
        out["reason"] = f"sharp 1m reversal {r1:+.2f}% against the {side} setup — waiting"
        out["side"] = None
        return out

    # 4) Volatility regime.
    if atr_pct < inst.vol_floor_pct:
        out["reason"] = f"volatility {atr_pct:.2f}% too low for the cost/stop model"
        return out
    if atr_pct > inst.vol_cap_pct:
        out["reason"] = f"volatility {atr_pct:.2f}% too extreme (cap {inst.vol_cap_pct:.1f}%)"
        return out

    # 5) Cost edge: the 15m move must pay for a round trip several times over.
    if abs(r15) < 2.5 * cost:
        out["reason"] = f"15m move {abs(r15):.3f}% does not cover round-trip cost ({cost:.3f}%)"
        return out

    # 6) Liquidity (where the feed provides volume: Binance).
    vol = out["quote_volume"]
    if inst.min_volume > 0 and vol < inst.min_volume:
        out["reason"] = (
            f"24h liquidity ${vol / 1e6:,.1f}M below ${inst.min_volume / 1e6:,.0f}M floor"
            if vol > 0 else "24h liquidity unavailable for an exchange symbol"
        )
        return out

    # Composite score 0-100 (alignment 45, magnitude 20, volatility 10, cost 15, liquidity 10).
    align_pts = 30.0 + (10.0 if r60 is not None else 0.0) + (5.0 if r1 * sign > 0 else 0.0)
    mag_pts = min(20.0, 20.0 * abs(r15) / (2.5 * inst.min_move_15m_pct))
    ratio = atr_pct / inst.default_atr_pct
    vol_pts = 10.0 if 0.6 <= ratio <= 1.8 else (7.0 if 0.4 <= ratio <= 2.5 else 4.0)
    cost_pts = min(15.0, 15.0 * abs(r15) / (6.0 * cost))
    if inst.min_volume > 0:
        liq_pts = min(10.0, 10.0 * vol / (5.0 * inst.min_volume))
    else:
        liq_pts = 8.0
    score = round(_clamp(align_pts + mag_pts + vol_pts + cost_pts + liq_pts, 0.0, 100.0), 1)
    out["score"] = score
    out["deliberation"] = {
        "alignment": round(align_pts, 1), "magnitude": round(mag_pts, 1),
        "volatility": round(vol_pts, 1), "cost_edge": round(cost_pts, 1),
        "liquidity": round(liq_pts, 1),
    }
    if score < MIN_QUANT_SCORE:
        out["reason"] = f"composite score {score:.1f} below {MIN_QUANT_SCORE:.0f} gate"
        return out

    parts = [f"3m {_fmt_pct(r3)}", f"15m {_fmt_pct(r15)}",
             f"60m {_fmt_pct(r60) if r60 is not None else 'n/a'}"]
    out["eligible"] = True
    out["reason"] = (
        f"{' / '.join(parts)} aligned {side} · ATR {atr_pct:.2f}% · "
        f"cost {cost:.3f}% · score {score:.1f}"
    )
    return out


def _evaluations(now: Optional[float] = None) -> List[Dict[str, Any]]:
    now = time.time() if now is None else now
    return [_evaluate(inst, _QUOTES.get(inst.symbol), now) for inst in _INSTRUMENT_LIST]


def _scan(now: float, blocked: Optional[Dict[str, float]] = None) -> List[Dict[str, Any]]:
    """Evaluate the whole universe, apply per-symbol cooldowns, best first."""
    blocked = blocked or {}
    evals = _evaluations(now)
    for item in evals:
        until = float(blocked.get(item["symbol"]) or 0.0)
        if until > now:
            item["blocked"] = True
            if item["eligible"]:
                item["eligible"] = False
                item["reason"] = f"cooling down after a recent loss ({int(until - now)}s left)"
    evals.sort(
        key=lambda e: (1 if e["eligible"] else 0, e["score"], e.get("r_15m_pct") or 0.0),
        reverse=True,
    )
    return evals


def _pick_candidate(
    now: float,
    blocked: Optional[Dict[str, float]] = None,
    *,
    evals: Optional[List[Dict[str, Any]]] = None,
    state: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Pick the next entry, rotating across asset classes.

    Every class with at least one gate-cleared setup competes using its best
    candidate.  Classes are ordered by how long ago they were last traded
    (never-traded first, then the oldest), with score as the tie-breaker.  A
    class that just produced a trade therefore steps back whenever another
    market has an eligible setup, so the desk spreads across crypto, memecoins,
    forex, metals, energy, indices and stocks instead of piling into one market.
    If only one class is eligible it is still picked normally.
    """
    rows = evals if evals is not None else _scan(now, blocked)
    eligible = [e for e in rows if e.get("eligible")]
    if not eligible:
        return None
    last_by_class = dict((state or {}).get("class_last_entry") or {})
    best_by_class: Dict[str, Dict[str, Any]] = {}
    for item in eligible:
        cls = str(item.get("asset_class") or "crypto")
        cur = best_by_class.get(cls)
        if cur is None or float(item.get("score") or 0.0) > float(cur.get("score") or 0.0):
            best_by_class[cls] = item
    ordered = sorted(
        best_by_class.items(),
        key=lambda kv: (float(last_by_class.get(kv[0]) or 0.0), -float(kv[1].get("score") or 0.0)),
    )
    return ordered[0][1]


def _scan_snapshot(evals: List[Dict[str, Any]], now: float) -> Dict[str, Any]:
    live = [e for e in evals if e["status"] == "live"]
    eligible = [e for e in evals if e["eligible"]]
    counts: Dict[str, int] = {}
    live_counts: Dict[str, int] = {}
    eligible_counts: Dict[str, int] = {}
    for e in evals:
        cls = e["asset_class"]
        counts[cls] = counts.get(cls, 0) + 1
        if e["status"] == "live":
            live_counts[cls] = live_counts.get(cls, 0) + 1
        if e["eligible"]:
            eligible_counts[cls] = eligible_counts.get(cls, 0) + 1

    def _rank(e: Dict[str, Any]) -> Tuple[int, int, float, float]:
        return (
            1 if e.get("eligible") else 0,
            1 if e.get("status") == "live" else 0,
            float(e.get("score") or 0.0),
            abs(float(e.get("r_15m_pct") or 0.0)),
        )

    # One best row per asset class so the radar always shows every market (not
    # only whichever class currently has the most eligible symbols).  Cleared
    # and live classes sort first; closed/stale markets stay visible below.
    best_by_class: Dict[str, Dict[str, Any]] = {}
    for e in evals:
        cls = e["asset_class"]
        cur = best_by_class.get(cls)
        if cur is None or _rank(e) > _rank(cur):
            best_by_class[cls] = e
    selected = sorted(best_by_class.values(), key=_rank, reverse=True)
    top = [
        {
            "symbol": e["symbol"], "asset_class": e["asset_class"], "side": e["side"],
            "score": e["score"], "r_15m_pct": e.get("r_15m_pct"),
            "atr_pct": e["atr_pct"], "status": e["status"], "eligible": e["eligible"],
            "reason": e["reason"],
        }
        for e in selected
    ]
    return {
        "at": _iso(datetime.fromtimestamp(now, tz=timezone.utc).replace(tzinfo=None)),
        "universe": len(evals),
        "live": len(live),
        "eligible": len(eligible),
        "counts": counts,
        "live_counts": live_counts,
        "eligible_counts": eligible_counts,
        "top": top,
    }


# --------------------------------------------------------------------------- #
# COUNCIL: structured AI review with cache + deterministic fallback
# --------------------------------------------------------------------------- #
def _council_context(session: DeskSession, cand: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "symbol": cand["symbol"],
        "name": cand.get("name"),
        "asset_class": cand.get("asset_class"),
        "side": cand["side"],
        "score": cand["score"],
        "price": cand["price"],
        "r_1m_pct": cand.get("r_1m_pct"),
        "r_3m_pct": cand.get("r_3m_pct"),
        "r_15m_pct": cand.get("r_15m_pct"),
        "r_60m_pct": cand.get("r_60m_pct"),
        "atr_pct": cand.get("atr_pct"),
        "quote_volume": cand.get("quote_volume"),
        "round_trip_cost_pct": cand.get("round_trip_cost_pct"),
        "stop_pct": cand.get("stop_pct"),
        "take_profit_pct": cand.get("take_profit_pct"),
        "rr": cand.get("rr"),
        "leverage": cand.get("leverage"),
        "trades_count": int(session.trades_count or 0),
        "wins": int(session.wins or 0),
        "losses": int(session.losses or 0),
        "equity": round(float(session.equity or session.cash or 0.0), 6),
        "starting_capital": float(session.starting_capital or 0.0),
        "target_equity": float(session.target_equity or 0.0),
    }


async def _run_council_review(
    db: AsyncSession, user_id: str, context: Dict[str, Any], threshold: float
) -> Dict[str, Any]:
    """Indirection so tests can stub the council without any network call."""
    from app.services import desk_ai

    return await desk_ai.review_candidate(db, user_id, context, fallback_threshold=threshold)


def invalidate_council_cache(user_id: Optional[str] = None) -> None:
    if not user_id:
        _REVIEW_CACHE.clear()
        return
    prefix = f"{user_id}:"
    for key in [k for k in _REVIEW_CACHE if k.startswith(prefix)]:
        _REVIEW_CACHE.pop(key, None)


async def _council_review_cached(
    db: AsyncSession, session: DeskSession, cand: Dict[str, Any], now: float
) -> Dict[str, Any]:
    key = f"{session.user_id}:{cand['symbol']}:{cand['side']}"
    cached = _REVIEW_CACHE.get(key)
    if cached:
        age = now - float(cached.get("ts") or 0.0)
        ref_price = float(cached.get("price") or 0.0)
        drift = abs(cand["price"] / ref_price - 1.0) if ref_price > 0 else 1.0
        if age <= COUNCIL_CACHE_SECONDS and drift <= 0.003:
            result = dict(cached["result"])
            result["cached"] = True
            return result
    context = _council_context(session, cand)
    result = await _run_council_review(
        db, session.user_id, context, MIN_QUANT_SCORE + COUNCIL_FALLBACK_MARGIN
    )
    if not isinstance(result, dict):
        result = {"verdict": "WAIT", "confidence": 0.0, "thesis": "", "risk": "council returned no verdict",
                  "provider": "none", "label": "none", "model": "none", "fallback": True}
    _REVIEW_CACHE[key] = {"ts": now, "price": cand["price"], "result": result}
    if len(_REVIEW_CACHE) > 500:
        cutoff = now - COUNCIL_CACHE_SECONDS * 4
        for k in [k for k, v in _REVIEW_CACHE.items() if float(v.get("ts") or 0.0) < cutoff]:
            _REVIEW_CACHE.pop(k, None)
    return result
# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #
def _trim(text: str, limit: int = 390) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _event(db: AsyncSession, session: DeskSession, agent: str, tag: str, message: str,
           level: str = "info", ts: Optional[datetime] = None) -> None:
    db.add(DeskEvent(
        session_id=session.id,
        user_id=session.user_id,
        ts=ts or utcnow(),
        agent=agent,
        tag=tag,
        message=_trim(message, 400),
        level=level,
    ))


def _mark(session: DeskSession, quotes: Optional[Dict[str, Dict[str, Any]]] = None) -> Tuple[float, float, Optional[float]]:
    """Return (equity, unrealized_pnl, mark_price) using the freshest quote."""
    pos = session.position or None
    cash = float(session.cash or 0.0)
    if not pos:
        return max(0.0, cash), 0.0, None
    source = quotes if quotes is not None else _QUOTES
    quote = source.get(pos["symbol"]) or _QUOTES.get(pos["symbol"])
    mark = float(quote["price"]) if quote and quote.get("price") else float(pos.get("mark_price") or pos["entry_price"])
    sign = 1.0 if pos.get("side") == "long" else -1.0
    upnl = sign * (mark - float(pos["entry_price"])) * float(pos["quantity"])
    return max(0.0, cash + upnl), upnl, mark


def _finalize(db: AsyncSession, session: DeskSession, status: str, now_dt: datetime, reason: str) -> None:
    equity = float(session.equity or session.cash or 0.0)
    target = float(session.target_equity or 0.0)
    session.status = status
    session.ended_at = now_dt
    session.state = {**(session.state or {}), "end_reason": reason}
    if status == "goal_hit":
        msg = (
            f"GOAL HIT — equity ${equity:,.2f} cleared the ${target:,.2f} target. Desk stopped; "
            f"{int(session.trades_count or 0)} trades, {int(session.wins or 0)}W/{int(session.losses or 0)}L."
        )
        level = "success"
    else:
        pnl = equity - float(session.starting_capital or 0.0)
        msg = (
            f"Desk closed — final equity ${equity:,.2f} ({pnl:+,.2f} USD) vs ${target:,.2f} target "
            f"· {reason}."
        )
        level = "info" if status == "stopped" else "warning" if equity < float(session.starting_capital or 0.0) else "info"
    _event(db, session, "LEDGER", "CLOSE", msg, level, ts=now_dt)


def _open_position(db: AsyncSession, session: DeskSession, cand: Dict[str, Any],
                   review: Dict[str, Any], quotes: Dict[str, Dict[str, Any]],
                   now: float, now_dt: datetime) -> None:
    symbol = cand["symbol"]
    inst = INSTRUMENTS.get(symbol)
    if inst is None:
        return
    quote = quotes.get(symbol) or _QUOTES.get(symbol)
    price = float(quote["price"]) if quote and quote.get("price") else float(cand.get("price") or 0.0)
    side = cand["side"]
    equity = max(0.0, float(session.cash or 0.0))
    if equity <= 0 or price <= 0:
        return
    stop_pct = float(cand["stop_pct"])
    tp_pct = float(cand["take_profit_pct"])
    lev_eff = float(cand["leverage"])
    notional = equity * lev_eff
    if notional < 0.005:
        return
    slip = inst.slippage_bps / 10_000.0
    fill = price * (1.0 + slip) if side == "long" else price * (1.0 - slip)
    quantity = notional / fill
    fee = notional * inst.fee_rate
    margin = min(equity, notional / inst.leverage_cap)
    stop_frac = stop_pct / 100.0
    tp_frac = tp_pct / 100.0
    if side == "long":
        take_profit = fill * (1.0 + tp_frac)
        stop_loss = fill * (1.0 - stop_frac)
        liq_dist = margin / quantity if quantity > 0 else 0.0
        liquidation_price = max(0.0, fill - liq_dist)
    else:
        take_profit = fill * (1.0 - tp_frac)
        stop_loss = fill * (1.0 + stop_frac)
        liq_dist = margin / quantity if quantity > 0 else 0.0
        liquidation_price = fill + liq_dist

    session.cash = max(0.0, equity - fee)
    session.fees_paid = float(session.fees_paid or 0.0) + fee
    reason = str(cand.get("reason") or "")
    session.position = {
        "symbol": symbol,
        "name": inst.name,
        "asset_class": inst.asset_class,
        "side": side,
        "quantity": quantity,
        "entry_price": fill,
        "mark_price": price,
        "notional": notional,
        "leverage": lev_eff,
        "leverage_cap": inst.leverage_cap,
        "margin": margin,
        "take_profit": take_profit,
        "stop_loss": stop_loss,
        "initial_stop_loss": stop_loss,
        "trailing": False,
        "liquidation_price": liquidation_price,
        "opened_at": _iso(now_dt),
        "opened_ts": now,
        "reason": reason,
        "entry_fee": fee,
        "fee_rate": inst.fee_rate,
        "slippage_bps": inst.slippage_bps,
        "source": quote.get("source") if quote else None,
        "atr_pct": cand.get("atr_pct"),
        "round_trip_cost_pct": cand.get("round_trip_cost_pct"),
        "score": cand.get("score"),
        "council_verdict": review.get("verdict"),
        "council_confidence": review.get("confidence"),
        "council_label": review.get("label"),
        "council_model": review.get("model"),
        "council_provider": review.get("provider_label") or review.get("provider"),
        "council_thesis": review.get("thesis"),
        "council_risk": review.get("risk"),
        "council_fallback": bool(review.get("fallback")),
    }
    state = dict(session.state or {})
    state["entries"] = int(state.get("entries") or 0) + 1
    entry_no = state["entries"]
    # Remember when each asset class last produced an entry so the allocator
    # rotates across markets instead of repeatedly picking the same class.
    class_last = dict(state.get("class_last_entry") or {})
    class_last[inst.asset_class] = now
    state["class_last_entry"] = class_last
    session.state = state

    base = inst.base
    council_txt = ""
    if review.get("verdict") == "APPROVE":
        council_txt = f" · AI {review.get('label') or 'council'} {review.get('confidence', 0):.0f}%"
    db.add(DeskTrade(
        session_id=session.id, user_id=session.user_id, ts=now_dt, symbol=symbol,
        side="buy" if side == "long" else "sell", action="open", quantity=quantity,
        price=fill, notional=notional, leverage=lev_eff, fee=fee, pnl=0.0,
        reason=_trim(f"{reason}{council_txt}", 400), agent="ROUTER",
        source=quote.get("source") if quote else None,
    ))
    _event(db, session, "ALLOCATOR", "SIZE",
           f"Risk-first size ${notional:,.2f} notional ({lev_eff:.2f}x equity) · margin ${margin:,.2f} · "
           f"stop -{stop_pct:.2f}% risks {cand.get('risk_pct', 0):.2f}% of equity · "
           f"target +{tp_pct:.2f}% ({cand.get('rr', 0):.1f}R).", "info")
    _event(db, session, "ROUTER", "FILL",
           f"Paper {'buy' if side == 'long' else 'sell'} {_fmt_qty(quantity)} {base} @ ${_fmt_price(fill)} · "
           f"fee ${fee:,.4f} · slippage {inst.slippage_bps:.1f} bp.", "info")
    _event(db, session, "SCRIBE", "LOG",
           f"Journal #{entry_no} — {side.upper()} {symbol} entry logged: {reason}{council_txt}.", "info")


def _close_position(db: AsyncSession, session: DeskSession, quotes: Dict[str, Dict[str, Any]],
                    now: float, now_dt: datetime, reason: str) -> Optional[Dict[str, Any]]:
    pos = session.position or None
    if not pos:
        return None
    symbol = pos["symbol"]
    inst = INSTRUMENTS.get(symbol)
    quote = quotes.get(symbol) or _QUOTES.get(symbol)
    mark = float(quote["price"]) if quote and quote.get("price") else float(pos.get("mark_price") or pos.get("entry_price") or 0.0)
    side = pos.get("side", "long")
    entry = float(pos["entry_price"])
    quantity = float(pos["quantity"])
    fee_rate = float(pos.get("fee_rate") if pos.get("fee_rate") is not None else (inst.fee_rate if inst else 0.0004))
    slip_bps = float(pos.get("slippage_bps") if pos.get("slippage_bps") is not None else (inst.slippage_bps if inst else 1.0))
    slip = slip_bps / 10_000.0
    exit_fill = mark * (1.0 - slip) if side == "long" else mark * (1.0 + slip)
    gross = (exit_fill - entry) * quantity if side == "long" else (entry - exit_fill) * quantity
    exit_notional = exit_fill * quantity
    fee = exit_notional * fee_rate
    net = gross - fee
    session.cash = max(0.0, float(session.cash or 0.0) + net)
    session.fees_paid = float(session.fees_paid or 0.0) + fee
    session.realized_pnl = float(session.realized_pnl or 0.0) + net
    session.trades_count = int(session.trades_count or 0) + 1
    if net > 0:
        session.wins = int(session.wins or 0) + 1
    else:
        session.losses = int(session.losses or 0) + 1
    session.position = None
    session.equity = round(float(session.cash), 6)
    state = dict(session.state or {})
    state["cooldown_until"] = now + COOLDOWN_SECONDS
    state["exits"] = int(state.get("exits") or 0) + 1
    exit_no = state["exits"]
    if net < 0:
        sym_cd = dict(state.get("symbol_cooldown") or {})
        sym_cd[symbol] = now + SYMBOL_LOSS_COOLDOWN_SECONDS
        state["symbol_cooldown"] = sym_cd
    session.state = state

    base = _base(symbol)
    margin = float(pos.get("margin") or 0.0)
    pnl_pct = (net / max(margin, 1e-9)) * 100.0
    level = "success" if net > 0 else "warning"
    db.add(DeskTrade(
        session_id=session.id, user_id=session.user_id, ts=now_dt, symbol=symbol,
        side="sell" if side == "long" else "buy", action="close", quantity=quantity,
        price=exit_fill, notional=exit_notional, leverage=float(pos.get("leverage") or 1.0),
        fee=fee, pnl=net, reason=_trim(reason, 400), agent="ROUTER",
        source=quote.get("source") if quote else pos.get("source"),
    ))
    _event(db, session, "ROUTER", "EXIT",
           f"Paper {'sell' if side == 'long' else 'buy'} close {_fmt_qty(quantity)} {base} @ ${_fmt_price(exit_fill)} · "
           f"fee ${fee:,.4f} · {reason}.", level)
    _event(db, session, "SCRIBE", "LOG",
           f"Journal #{exit_no} — exit logged: {reason}; net {net:+,.4f} USD ({pnl_pct:+.1f}% on margin).", level)
    _event(db, session, "LEDGER", "MARK",
           f"{base} {side.upper()} closed {net:+,.4f} USD · equity ${float(session.cash):,.4f} · "
           f"{int(session.trades_count)} trades, {int(session.wins)}W/{int(session.losses)}L.", level)
    return {"symbol": symbol, "net": net, "reason": reason}


# --------------------------------------------------------------------------- #
# Public session operations (used by the API router)
# --------------------------------------------------------------------------- #
async def get_active_session(db: AsyncSession, user_id: str) -> Optional[DeskSession]:
    return (
        await db.execute(
            select(DeskSession)
            .where(DeskSession.user_id == user_id, DeskSession.archived == False)  # noqa: E712
            .order_by(DeskSession.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def start_session(db: AsyncSession, user_id: str, capital: float = DEFAULT_CAPITAL,
                        target: float = DEFAULT_TARGET) -> DeskSession:
    capital = float(capital)
    target = float(target)
    if not math.isfinite(capital) or capital < 1.0 or capital > MAX_CAPITAL:
        raise ValueError(f"capital must be between $1 and ${MAX_CAPITAL:,.0f}")
    if not math.isfinite(target) or target <= capital or target > MAX_TARGET:
        raise ValueError(f"target must be greater than capital and at most ${MAX_TARGET:,.0f}")
    async with _mutex(user_id):
        existing = (
            await db.execute(
                select(DeskSession).where(DeskSession.user_id == user_id, DeskSession.archived == False)  # noqa: E712
            )
        ).scalars().all()
        for row in existing:
            if row.status in ("running", "paused"):
                raise ValueError("A desk session is already active — pause/reset it first.")
            row.archived = True
        now_dt = utcnow()
        day_end = _end_of_day_utc()
        session = DeskSession(
            user_id=user_id, status="running", starting_capital=capital, target_equity=target,
            cash=capital, equity=capital, peak_equity=capital, realized_pnl=0.0, fees_paid=0.0,
            trades_count=0, wins=0, losses=0, position=None,
            state={"cooldown_until": 0.0, "entries": 0, "exits": 0, "symbol_cooldown": {}},
            equity_curve=[[int(time.time() * 1000), capital]],
            started_at=now_dt, day_end_at=day_end, updated_at=now_dt,
        )
        db.add(session)
        await db.flush()
        _event(
            db, session, "LEDGER", "FUND",
            f"Desk funded with ${capital:,.2f} paper capital · target ${target:,.2f} by {_local_clock(day_end)} local. "
            "Paper only — no live orders reach a broker.",
            "success", now_dt,
        )
        _event(
            db, session, "SCOUT", "SCAN",
            f"Scanning {len(UNIVERSE)} instruments across {len(ASSET_CLASS_LABELS)} asset classes — crypto and memecoins (Binance), "
            "forex incl. EUR/USD, metals, energy, indices and stocks (Yahoo). Closed or stale markets are never traded.",
            "info", now_dt,
        )
        await db.commit()
        await db.refresh(session)
    invalidate_council_cache(str(user_id))
    wake()
    return session


async def pause_session(db: AsyncSession, user_id: str) -> DeskSession:
    async with _mutex(user_id):
        session = await get_active_session(db, user_id)
        if not session:
            raise ValueError("No desk session to pause.")
        if session.status == "paused":
            return session
        if session.status != "running":
            raise ValueError("This desk session has already finished.")
        now_dt = utcnow()
        session.status = "paused"
        session.state = {**(session.state or {}), "paused_at": _iso(now_dt)}
        held = f" Open paper position in {_base(session.position['symbol'])} is held at mark." if session.position else " Desk is flat."
        _event(db, session, "SYSTEM", "PAUSE", f"Desk paused by operator.{held}", "info", now_dt)
        await db.commit()
        await db.refresh(session)
        return session


async def resume_session(db: AsyncSession, user_id: str) -> DeskSession:
    async with _mutex(user_id):
        session = await get_active_session(db, user_id)
        if not session:
            raise ValueError("No desk session to resume.")
        if session.status == "running":
            return session
        if session.status != "paused":
            raise ValueError("This desk session has already finished.")
        now_dt = utcnow()
        if session.day_end_at and now_dt >= session.day_end_at:
            _finalize(db, session, "ended", now_dt, "End of day reached while paused")
            await db.commit()
            await db.refresh(session)
            return session
        session.status = "running"
        _event(db, session, "SYSTEM", "RESUME", "Desk resumed by operator — agents back online.", "info", now_dt)
        await db.commit()
        await db.refresh(session)
    wake()
    return session


async def flatten_session(db: AsyncSession, user_id: str) -> DeskSession:
    async with _mutex(user_id):
        session = await get_active_session(db, user_id)
        if not session:
            raise ValueError("No desk session found.")
        if session.status not in ("running", "paused"):
            raise ValueError("This desk session has already finished.")
        if session.position:
            now_dt = utcnow()
            _close_position(db, session, dict(_QUOTES), time.time(), now_dt, "manual flatten by operator")
            equity, _, _ = _mark(session, _QUOTES)
            session.equity = round(equity, 6)
            session.peak_equity = round(max(float(session.peak_equity or 0.0), equity), 6)
            _event(db, session, "SYSTEM", "FLATTEN", "Operator flattened the open paper position at mark.", "info", now_dt)
            await db.commit()
            await db.refresh(session)
    wake()
    return session


async def reset_session(db: AsyncSession, user_id: str) -> Optional[DeskSession]:
    """Close any open paper position, stop the active session and archive it."""
    async with _mutex(user_id):
        session = await get_active_session(db, user_id)
        if not session:
            return None
        now_dt = utcnow()
        if session.status in ("running", "paused"):
            if session.position:
                _close_position(db, session, dict(_QUOTES), time.time(), now_dt, "reset by operator — position closed")
            equity, _, _ = _mark(session, _QUOTES)
            session.equity = round(equity, 6)
            session.peak_equity = round(max(float(session.peak_equity or 0.0), equity), 6)
            _finalize(db, session, "stopped", now_dt, "Reset by operator")
        session.archived = True
        invalidate_council_cache(str(user_id))
        await db.commit()
        await db.refresh(session)
        return session
# --------------------------------------------------------------------------- #
# Tick loop
# --------------------------------------------------------------------------- #
async def _tick_session(session_id: str, quotes: Dict[str, Dict[str, Any]], user_id: Optional[str] = None) -> None:
    async with _mutex(user_id):
        async with AsyncSessionLocal() as db:
            session = await db.get(DeskSession, session_id)
            if not session or session.archived or session.status != "running":
                return
            now_dt = utcnow()
            now = time.time()
            state = dict(session.state or {})
            start_capital = float(session.starting_capital or 0.0)
            target = float(session.target_equity or 0.0)
            # Backfill rotation history for a position opened before class
            # rotation existed, so the next entry still favours another market.
            if session.position and not state.get("class_last_entry"):
                held_class = str(session.position.get("asset_class") or _asset_class(session.position.get("symbol") or ""))
                state["class_last_entry"] = {held_class: float(session.position.get("opened_ts") or now)}
                session.state = state

            # 1) End of local day → flatten and finalize.
            if session.day_end_at and now_dt >= session.day_end_at:
                if session.position:
                    _close_position(db, session, quotes, now, now_dt, "end of day — position flattened")
                equity, _, _ = _mark(session, quotes)
                session.equity = round(equity, 6)
                session.peak_equity = round(max(float(session.peak_equity or 0.0), equity), 6)
                state = dict(session.state or {})
                state["last_tick_at"] = _iso(now_dt)
                session.state = state
                _finalize(db, session, "ended", now_dt, "End of day reached")
                await db.commit()
                return

            # 2) Manage an open paper position: breakeven/trailing stop, TP/SL/time stop.
            pos = session.position or None
            if pos:
                quote = quotes.get(pos["symbol"]) or _QUOTES.get(pos["symbol"])
                if quote and quote.get("price"):
                    mark = float(quote["price"])
                    side = pos.get("side", "long")
                    sign = 1.0 if side == "long" else -1.0
                    entry = float(pos["entry_price"])
                    qty = float(pos["quantity"])
                    upnl = sign * (mark - entry) * qty
                    margin = float(pos.get("margin") or max(float(session.cash or 0.0), 1e-9))
                    inst = INSTRUMENTS.get(pos["symbol"])
                    fee_rate = float(pos.get("fee_rate") if pos.get("fee_rate") is not None else (inst.fee_rate if inst else 0.0004))
                    slip_bps = float(pos.get("slippage_bps") if pos.get("slippage_bps") is not None else (inst.slippage_bps if inst else 1.0))
                    base = _base(pos["symbol"])
                    pos2 = dict(pos)
                    stop = float(pos.get("stop_loss") or 0.0)
                    init_stop = float(pos.get("initial_stop_loss") or stop)
                    R = abs(entry - init_stop)
                    if R > 0 and stop > 0:
                        fav = (mark - entry) if side == "long" else (entry - mark)
                        cost_buf = entry * (fee_rate * 2.0 + 2.0 * slip_bps / 10_000.0)
                        new_stop = stop
                        if fav >= R * TRAIL_BREAKEVEN_R:
                            be = entry + cost_buf if side == "long" else entry - cost_buf
                            new_stop = max(new_stop, be) if side == "long" else min(new_stop, be)
                        if fav >= R * TRAIL_LOCK_R:
                            lock = mark - R if side == "long" else mark + R
                            new_stop = max(new_stop, lock) if side == "long" else min(new_stop, lock)
                        if new_stop > 0 and abs(new_stop - stop) > max(1e-12, abs(stop) * 1e-9):
                            pos2["stop_loss"] = new_stop
                            pos2["trailing"] = True
                            session.position = pos2
                            mode = "breakeven" if fav < R * TRAIL_LOCK_R else "trailing 1R lock"
                            _event(
                                db, session, "LEDGER", "TRAIL",
                                f"{base} {side.upper()} stop raised ${_fmt_price(stop)} → ${_fmt_price(new_stop)} "
                                f"({mode}) · mark ${_fmt_price(mark)} · uPnL {upnl:+,.4f} USD.",
                                "info", now_dt,
                            )
                    stop_now = float(pos2.get("stop_loss") or 0.0)
                    tp = float(pos.get("take_profit") or 0.0)
                    hit_tp = tp > 0 and (mark >= tp if side == "long" else mark <= tp)
                    hit_sl = stop_now > 0 and (mark <= stop_now if side == "long" else mark >= stop_now)
                    held = now - float(pos.get("opened_ts") or now)
                    wiped = upnl <= -margin or (float(session.cash or 0.0) + upnl) <= 0.0
                    if hit_tp or hit_sl or wiped or held >= MAX_HOLD_SECONDS:
                        if hit_tp:
                            reason, level = "take-profit hit", "success"
                        elif hit_sl:
                            reason = "trailing stop hit" if pos2.get("trailing") else "stop-loss hit"
                            level = "success" if (pos2.get("trailing") and upnl > 0) else "warning"
                        elif wiped:
                            reason, level = "margin exhausted", "danger"
                        else:
                            reason, level = "max hold time reached", "info"
                        _close_position(db, session, quotes, now, now_dt, reason)
                    else:
                        session.position = {**pos2, "mark_price": mark}
            # A close above rewrote state (cooldown / exits / symbol cooldown).
            state = dict(session.state or {})

            # 3) When flat: scan the whole universe and deliberate before any entry.
            equity, upnl, mark = _mark(session, quotes)
            cooldown_until = float(state.get("cooldown_until") or 0.0)
            evals: List[Dict[str, Any]] = []
            if not session.position:
                blocked = {
                    k: float(v) for k, v in dict(state.get("symbol_cooldown") or {}).items()
                    if _fnum(v) > now
                }
                evals = _scan(now, blocked)
                state = dict(session.state or {})
                state["scan"] = _scan_snapshot(evals, now)
                session.state = state
                pick = _pick_candidate(now, blocked, evals=evals, state=state)
                if pick and now >= cooldown_until:
                    # SCOUT and GUARDIAN publish their reasoning first.
                    _event(
                        db, session, "SCOUT", "SIGNAL",
                        f"{_base(pick['symbol'])} {pick['side'].upper()} setup — 3m {_fmt_pct(pick.get('r_3m_pct'))} / "
                        f"15m {_fmt_pct(pick.get('r_15m_pct'))} / 60m {_fmt_pct(pick.get('r_60m_pct'))}; "
                        f"score {pick['score']:.1f}/100 · {pick['asset_class']} · {pick['source']}.",
                        "info", now_dt,
                    )
                    _event(
                        db, session, "GUARDIAN", "GATE",
                        f"{_base(pick['symbol'])} clears the quant gate — {pick['status']} feed, ATR {pick['atr_pct']:.2f}%, "
                        f"round-trip cost {pick['round_trip_cost_pct']:.3f}% vs 15m move {abs(pick['r_15m_pct']):.2f}%, "
                        f"stop {pick['stop_pct']:.2f}% / target {pick['take_profit_pct']:.2f}% ({pick['rr']:.1f}R), "
                        f"vol ${pick['quote_volume'] / 1e6:,.1f}M." if pick["quote_volume"] else
                        f"{_base(pick['symbol'])} clears the quant gate — {pick['status']} feed, ATR {pick['atr_pct']:.2f}%, "
                        f"round-trip cost {pick['round_trip_cost_pct']:.3f}% vs 15m move {abs(pick['r_15m_pct']):.2f}%, "
                        f"stop {pick['stop_pct']:.2f}% / target {pick['take_profit_pct']:.2f}% ({pick['rr']:.1f}R).",
                        "info", now_dt,
                    )
                    # COUNCIL: configurable model roster with failover (or quant fallback).
                    review = await _council_review_cached(db, session, pick, now)
                    verdict = str(review.get("verdict") or "WAIT").upper()
                    label = str(review.get("label") or review.get("provider_label") or "council")
                    conf = _fnum(review.get("confidence"))
                    thesis = str(review.get("thesis") or "").strip()
                    risk = str(review.get("risk") or "").strip()
                    fallback = bool(review.get("fallback"))
                    state = dict(session.state or {})
                    state["last_council"] = {
                        "at": _iso(now_dt), "symbol": pick["symbol"], "side": pick["side"],
                        "score": pick["score"], "verdict": verdict, "confidence": conf,
                        "label": label, "model": review.get("model"), "provider": review.get("provider"),
                        "thesis": thesis, "risk": risk, "fallback": fallback,
                        "fallback_reason": review.get("fallback_reason"),
                        "cached": bool(review.get("cached")),
                    }
                    session.state = state
                    base = _base(pick["symbol"])
                    if verdict == "APPROVE":
                        fb = " (quant fallback — no AI model replied)" if fallback else ""
                        _event(
                            db, session, "COUNCIL", "VERDICT",
                            f"APPROVE {conf:.0f}% via {label}{fb} — {thesis} Risk: {risk}",
                            "success", now_dt,
                        )
                        _open_position(db, session, pick, review, quotes, now, now_dt)
                    else:
                        wait = COUNCIL_REJECT_COOLDOWN if verdict == "REJECT" else COUNCIL_WAIT_COOLDOWN
                        state = dict(session.state or {})
                        state["cooldown_until"] = now + wait
                        symbol_note = ""
                        if verdict == "REJECT":
                            # Pause the rejected symbol specifically, not every market, so the
                            # desk can keep deliberating on other gate-cleared setups.
                            sc = {
                                k: float(v) for k, v in dict(state.get("symbol_cooldown") or {}).items()
                                if _fnum(v) > now
                            }
                            sc[pick["symbol"]] = now + COUNCIL_REJECT_SYMBOL_COOLDOWN
                            state["symbol_cooldown"] = sc
                            symbol_note = f"; {base} paused {int(COUNCIL_REJECT_SYMBOL_COOLDOWN)}s"
                        session.state = state
                        _event(
                            db, session, "COUNCIL", "VERDICT",
                            f"{verdict} {conf:.0f}% via {label} — {thesis or 'setup not approved'} "
                            f"Risk: {risk or 'n/a'}",
                            "warning", now_dt,
                        )
                        _event(
                            db, session, "SCRIBE", "LOG",
                            f"Journal — stood aside on {base} {pick['side'].upper()} for {wait}s after council "
                            f"{verdict.lower()}{symbol_note}; no paper order sent.",
                            "info", now_dt,
                        )
                    equity, upnl, mark = _mark(session, quotes)
                    state = dict(session.state or {})

            # 4) Mark to market, check the goal and the capital floor.
            equity = max(0.0, equity)
            if session.position and equity >= target:
                _close_position(db, session, quotes, now, now_dt, "target reached — position closed")
                equity, upnl, mark = _mark(session, quotes)
                state = dict(session.state or {})
            session.equity = round(equity, 6)
            session.peak_equity = round(max(float(session.peak_equity or 0.0), equity), 6)

            if equity >= target:
                state = dict(session.state or {})
                state["last_tick_at"] = _iso(now_dt)
                state["quote_source"] = _LAST_UNIVERSE_SOURCE
                session.state = state
                _finalize(db, session, "goal_hit", now_dt, "Target reached")
                await db.commit()
                return

            floor = max(0.02, start_capital * MIN_EQUITY_FRACTION)
            if equity <= floor:
                if session.position:
                    _close_position(db, session, quotes, now, now_dt, "capital floor — position closed")
                    equity, upnl, mark = _mark(session, quotes)
                    state = dict(session.state or {})
                    session.equity = round(equity, 6)
                if float(session.cash or 0.0) <= floor:
                    state = dict(session.state or {})
                    if not state.get("scan"):
                        state["scan"] = _scan_snapshot(_scan(now, state.get("symbol_cooldown") or {}), now)
                    state["last_tick_at"] = _iso(now_dt)
                    state["quote_source"] = _LAST_UNIVERSE_SOURCE
                    session.state = state
                    _finalize(db, session, "ended", now_dt, "Desk capital exhausted")
                    await db.commit()
                    return

            # 5) Equity curve + heartbeats.
            state = dict(session.state or {})
            now_ms = int(now * 1000)
            curve = list(session.equity_curve or [])
            if not curve or now_ms - int(curve[-1][0]) >= 2000:
                curve.append([now_ms, round(equity, 6)])
                while len(curve) > MAX_CURVE_POINTS:
                    last = curve[-1]
                    curve = curve[::2]
                    if curve[-1] is not last:
                        curve.append(last)
                session.equity_curve = curve
            state["last_tick_at"] = _iso(now_dt)
            state["quote_source"] = _LAST_UNIVERSE_SOURCE

            if now - float(state.get("last_scan_log") or 0.0) >= SCAN_LOG_EVERY:
                state["last_scan_log"] = now
                if not evals:
                    blocked = {
                        k: float(v) for k, v in dict(state.get("symbol_cooldown") or {}).items()
                        if _fnum(v) > now
                    }
                    evals = _scan(now, blocked)
                    state["scan"] = _scan_snapshot(evals, now)
                snap = state["scan"]
                live_n = int(snap.get("live") or 0)
                elig_n = int(snap.get("eligible") or 0)
                if session.position:
                    pbase = _base(session.position["symbol"])
                    lead = next((e for e in evals if e["symbol"] != session.position["symbol"] and e["score"] > 0), None)
                    lead_txt = (
                        f"next best {lead['symbol']} {lead['score']:.1f}" if lead else "no other live candidate"
                    )
                    msg = (
                        f"Scanned {len(evals)} instruments across {len(ASSET_CLASS_LABELS)} classes — {live_n} live, "
                        f"{elig_n} clear all gates; {lead_txt}; holding {pbase} {session.position.get('side', 'long')}."
                    )
                elif elig_n:
                    best = next((e for e in evals if e["eligible"]), None)
                    if best:
                        msg = (
                            f"Scanned {len(evals)} instruments — {live_n} live, {elig_n} eligible; best {best['symbol']} "
                            f"{best['side']} score {best['score']:.1f} ({best['reason']})."
                        )
                    else:
                        msg = f"Scanned {len(evals)} instruments — {live_n} live, {elig_n} eligible."
                else:
                    live_eval = next((e for e in evals if e["status"] == "live"), None)
                    if live_eval:
                        msg = (
                            f"Scanned {len(evals)} instruments — {live_n} live, none clear every gate. Strongest live: "
                            f"{live_eval['symbol']} score {live_eval['score']:.1f} — {live_eval['reason']}."
                        )
                    else:
                        closed = sum(1 for e in evals if e["status"] in ("stale", "market closed"))
                        msg = (
                            f"Scanned {len(evals)} instruments — {live_n} live; {closed} closed/stale "
                            "(markets shut or feed delayed). Waiting for fresh, aligned setups."
                        )
                _event(db, session, "SCOUT", "SCAN", msg, "info", now_dt)

            if session.position and mark is not None and now - float(state.get("last_mark_log") or 0.0) >= MARK_LOG_EVERY:
                state["last_mark_log"] = now
                pbase = _base(session.position["symbol"])
                _event(
                    db, session, "LEDGER", "MARK",
                    f"Marking {pbase} {session.position.get('side', 'long')} @ ${_fmt_price(mark)} · uPnL {upnl:+,.4f} USD · "
                    f"equity ${equity:,.4f}.",
                    "info", now_dt,
                )

            session.state = state
            await db.commit()


async def tick_once(quotes: Optional[Dict[str, Dict[str, Any]]] = None) -> int:
    """Run one pass over every running session (also used by tests)."""
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(DeskSession.id, DeskSession.user_id).where(
                    DeskSession.status == "running", DeskSession.archived == False  # noqa: E712
                )
            )
        ).all()
    snapshot = dict(quotes) if quotes is not None else dict(_QUOTES)
    for session_id, user_id in rows:
        try:
            await _tick_session(session_id, snapshot, user_id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("desk tick failed for session %s: %s", session_id, type(exc).__name__)
    return len(rows)


async def _run_loop() -> None:
    global _LAST_BARS_SEED, _LAST_ERROR
    while _RUNNING:
        started = time.time()
        try:
            if started - _LAST_BARS_SEED >= KLINE_REFRESH_SECONDS:
                try:
                    await _seed_bars()
                except Exception as exc:  # pragma: no cover - network dependent
                    logger.debug("desk bar seed failed: %s", type(exc).__name__)
                _LAST_BARS_SEED = started
            await _refresh_quotes()
            running = await tick_once()
            _LAST_ERROR = None
            interval = TICK_SECONDS if running else IDLE_SECONDS
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            _LAST_ERROR = f"{type(exc).__name__}: {str(exc)[:160]}"
            running = 0
            interval = TICK_SECONDS
            logger.warning("desk engine loop error: %s", _LAST_ERROR)
        wake_evt = _WAKE
        try:
            if wake_evt is not None:
                await asyncio.wait_for(wake_evt.wait(), timeout=interval)
                wake_evt.clear()
            else:
                await asyncio.sleep(interval)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            raise


def wake() -> None:
    wake_evt = _WAKE
    if wake_evt is not None:
        try:
            wake_evt.set()
        except Exception:
            pass


async def start() -> bool:
    """Start the background desk loop (no-op in tests / already running)."""
    global _RUNNING, _TASK, _WAKE
    if settings.ENVIRONMENT == "test":
        return False
    if _RUNNING and _TASK is not None and not _TASK.done():
        return False
    _RUNNING = True
    _WAKE = asyncio.Event()
    _TASK = asyncio.create_task(_run_loop(), name="autonomous-desk")
    logger.info("Autonomous Desk engine started (%d instruments, paper only)", len(UNIVERSE))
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


def clear_for_tests() -> None:
    """Test helper: reset in-memory caches (never touches the database)."""
    global _LAST_BARS_SEED, _LAST_YAHOO_REFRESH, _LAST_REFRESH_AT, _LAST_ERROR, _LAST_UNIVERSE_SOURCE
    _QUOTES.clear()
    _HISTORY.clear()
    _BARS.clear()
    _REVIEW_CACHE.clear()
    _LAST_BARS_SEED = 0.0
    _LAST_YAHOO_REFRESH = 0.0
    _LAST_REFRESH_AT = 0.0
    _LAST_ERROR = None
    _LAST_UNIVERSE_SOURCE = "none"
# --------------------------------------------------------------------------- #
# Serialization for the API
# --------------------------------------------------------------------------- #
def serialize_session(session: DeskSession) -> Dict[str, Any]:
    start = float(session.starting_capital or 0.0)
    target = float(session.target_equity or 0.0)
    cash = float(session.cash or 0.0)
    pos = session.position or None
    upnl = 0.0
    pos_out: Optional[Dict[str, Any]] = None
    if pos:
        symbol = pos["symbol"]
        inst = INSTRUMENTS.get(symbol)
        quote = _QUOTES.get(symbol)
        mark = float(quote["price"]) if quote and quote.get("price") else float(pos.get("mark_price") or pos["entry_price"])
        sign = 1.0 if pos.get("side") == "long" else -1.0
        entry = float(pos["entry_price"])
        qty = float(pos["quantity"])
        upnl = sign * (mark - entry) * qty
        leverage = float(pos.get("leverage") or 1.0)
        notional = float(pos.get("notional") or 0.0)
        cap = float(pos.get("leverage_cap") or (inst.leverage_cap if inst else 1.0))
        margin = float(pos.get("margin") if pos.get("margin") is not None else notional / max(leverage, 1e-9))
        liq = pos.get("liquidation_price")
        if liq is None and qty > 0:
            dist = margin / qty
            liq = max(0.0, entry - dist) if pos.get("side") == "long" else entry + dist
        pos_out = {
            "symbol": symbol,
            "name": pos.get("name") or (inst.name if inst else symbol),
            "asset_class": pos.get("asset_class") or (inst.asset_class if inst else "crypto"),
            "side": pos.get("side", "long"),
            "quantity": qty,
            "entry_price": entry,
            "mark_price": mark,
            "notional": notional,
            "leverage": leverage,
            "leverage_cap": cap,
            "margin": margin,
            "unrealized_pnl": upnl,
            "unrealized_pct": (upnl / margin * 100.0) if margin > 0 else 0.0,
            "take_profit": float(pos.get("take_profit") or 0.0),
            "stop_loss": float(pos.get("stop_loss") or 0.0),
            "initial_stop_loss": float(pos.get("initial_stop_loss") or pos.get("stop_loss") or 0.0),
            "trailing": bool(pos.get("trailing")),
            "liquidation_price": float(liq or 0.0),
            "opened_at": pos.get("opened_at"),
            "reason": pos.get("reason") or "",
            "source": pos.get("source"),
            "atr_pct": pos.get("atr_pct"),
            "score": pos.get("score"),
            "council": {
                "verdict": pos.get("council_verdict"),
                "confidence": pos.get("council_confidence"),
                "label": pos.get("council_label"),
                "model": pos.get("council_model"),
                "provider": pos.get("council_provider"),
                "thesis": pos.get("council_thesis"),
                "risk": pos.get("council_risk"),
                "fallback": bool(pos.get("council_fallback")),
            } if pos.get("council_verdict") else None,
        }
    equity = max(0.0, cash + upnl)
    pnl = equity - start
    progress = 0.0 if target <= start else max(0.0, min(100.0, (equity - start) / (target - start) * 100.0))
    state = session.state or {}
    return {
        "id": str(session.id),
        "status": session.status,
        "starting_capital": start,
        "target_equity": target,
        "cash": cash,
        "equity": equity,
        "peak_equity": max(float(session.peak_equity or 0.0), equity),
        "realized_pnl": float(session.realized_pnl or 0.0),
        "unrealized_pnl": upnl,
        "fees_paid": float(session.fees_paid or 0.0),
        "pnl": pnl,
        "pnl_pct": (pnl / start * 100.0) if start > 0 else 0.0,
        "progress_pct": progress,
        "trades_count": int(session.trades_count or 0),
        "wins": int(session.wins or 0),
        "losses": int(session.losses or 0),
        "win_rate": (float(session.wins or 0) / float(session.trades_count) * 100.0) if int(session.trades_count or 0) > 0 else 0.0,
        "position": pos_out,
        "equity_curve": session.equity_curve or [],
        "started_at": _iso(session.started_at),
        "day_end_at": _iso(session.day_end_at),
        "ended_at": _iso(session.ended_at),
        "updated_at": _iso(session.updated_at),
        "last_tick_at": state.get("last_tick_at"),
        "end_reason": state.get("end_reason"),
        "quote_source": state.get("quote_source"),
        "scan": state.get("scan"),
        "last_council": state.get("last_council"),
        "cooldown_seconds": round(max(0.0, float(state.get("cooldown_until") or 0.0) - time.time()), 1),
    }


def serialize_trade(trade: DeskTrade) -> Dict[str, Any]:
    return {
        "id": str(trade.id),
        "ts": _iso(trade.ts),
        "symbol": trade.symbol,
        "side": trade.side,
        "action": trade.action,
        "quantity": float(trade.quantity or 0.0),
        "price": float(trade.price or 0.0),
        "notional": float(trade.notional or 0.0),
        "leverage": float(trade.leverage or 1.0),
        "fee": float(trade.fee or 0.0),
        "pnl": float(trade.pnl or 0.0),
        "reason": trade.reason or "",
        "agent": trade.agent or "ROUTER",
        "source": trade.source or "",
        "asset_class": _asset_class(trade.symbol),
    }


def serialize_event(event: DeskEvent) -> Dict[str, Any]:
    return {
        "id": str(event.id),
        "ts": _iso(event.ts),
        "agent": event.agent,
        "tag": event.tag or "",
        "message": event.message,
        "level": event.level or "info",
    }


def quote_rows() -> List[Dict[str, Any]]:
    """Market-watch rows: every instrument with freshness, momentum and tradability."""
    now = time.time()
    rows: List[Dict[str, Any]] = []
    for inst in _INSTRUMENT_LIST:
        quote = _QUOTES.get(inst.symbol)
        status = _quote_status(inst, quote, now)
        atr_pct = _atr_pct(inst.symbol, inst) if quote else inst.default_atr_pct
        mom = _momentum(inst.symbol, now) if status["tradable"] else None
        rows.append({
            "symbol": inst.symbol,
            "name": inst.name,
            "asset_class": inst.asset_class,
            "feed": inst.feed,
            "price": float(quote["price"]) if quote and quote.get("price") else None,
            "change_pct": round(float(quote.get("change_pct") or 0.0), 3) if quote else None,
            "source": (quote.get("source") or "unknown") if quote else None,
            "live": status["status"] == "live",
            "delayed": bool(quote.get("delayed")) if quote else True,
            "synthetic": bool(quote.get("synthetic")) if quote else False,
            "quote_volume": float(quote.get("quote_volume") or 0.0) if quote else 0.0,
            "mom_1m": round(mom["r_1m"] * 100.0, 3) if mom and mom.get("r_1m") is not None else None,
            "mom_3m": round(mom["r_3m"] * 100.0, 3) if mom and mom.get("r_3m") is not None else None,
            "mom_15m": round(mom["r_15m"] * 100.0, 3) if mom and mom.get("r_15m") is not None else None,
            "mom_60m": round(mom["r_60m"] * 100.0, 3) if mom and mom.get("r_60m") is not None else None,
            "age_seconds": round(status["age_seconds"], 1) if status.get("age_seconds") is not None else None,
            "stale": status["stale"],
            "market_open": status["market_open"],
            "tradable": status["tradable"],
            "status": status["status"],
            "note": status["note"],
            "atr_pct": round(atr_pct, 3),
            "round_trip_cost_pct": round(inst.round_trip_cost_pct, 4),
            "leverage_cap": inst.leverage_cap,
            "stale_after": inst.stale_after,
        })
    return rows


def meta() -> Dict[str, Any]:
    classes: Dict[str, Dict[str, Any]] = {}
    for inst in _INSTRUMENT_LIST:
        entry = classes.setdefault(inst.asset_class, {
            "id": inst.asset_class, "label": ASSET_CLASS_LABELS.get(inst.asset_class, inst.asset_class),
            "count": 0, "symbols": [], "leverage_cap": inst.leverage_cap,
        })
        entry["count"] += 1
        entry["symbols"].append(inst.symbol)
    return {
        "default_capital": DEFAULT_CAPITAL,
        "default_target": DEFAULT_TARGET,
        "max_capital": MAX_CAPITAL,
        "max_target": MAX_TARGET,
        "risk_per_trade_pct": RISK_PER_TRADE_PCT,
        "take_profit_rr": TAKE_PROFIT_RR,
        "min_quant_score": MIN_QUANT_SCORE,
        "cooldown_seconds": COOLDOWN_SECONDS,
        "max_hold_seconds": MAX_HOLD_SECONDS,
        "tick_seconds": TICK_SECONDS,
        "max_leverage": max(i.leverage_cap for i in _INSTRUMENT_LIST),
        "leverage_caps": {c["id"]: c["leverage_cap"] for c in classes.values()},
        "universe": list(UNIVERSE),
        "universe_size": len(UNIVERSE),
        "asset_classes": list(classes.values()),
        "instruments": [
            {
                "symbol": i.symbol, "name": i.name, "asset_class": i.asset_class, "feed": i.feed,
                "leverage_cap": i.leverage_cap, "fee_bps": round(i.fee_rate * 10_000.0, 2),
                "slippage_bps": i.slippage_bps, "stale_after": i.stale_after,
                "round_trip_cost_pct": round(i.round_trip_cost_pct, 4),
            }
            for i in _INSTRUMENT_LIST
        ],
        "paper_only": True,
        "broker": "desk-paper",
        "council_enabled": True,
        "engine_running": bool(_RUNNING and _TASK is not None and not _TASK.done()),
        "last_quote_at": _iso(datetime.fromtimestamp(_LAST_REFRESH_AT, tz=timezone.utc).replace(tzinfo=None)) if _LAST_REFRESH_AT else None,
        "quote_source": _LAST_UNIVERSE_SOURCE,
        "last_error": _LAST_ERROR,
        "disclaimer": (
            "Paper-only simulation. The desk trades a simulated account on public market quotes and never places live orders "
            "or touches real funds. Targets are goals, not promises — leveraged trading can lose everything and no AI model "
            "can guarantee profits. Real-money trading requires a separately configured, explicitly armed live brokerage "
            "account outside this paper engine."
        ),
    }





