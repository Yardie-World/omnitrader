"""Chart workspace data service (TradingView-style terminal backend).

Provides interval-aware OHLCV candles, a searchable multi-asset symbol
catalog, batch quotes and screener rows for the in-app chart workspace.

Data-source order (each response carries an explicit ``source`` / ``live``
flag so the UI can badge live market data vs deterministic offline data):

1. Configured keyed providers (Massive/Polygon, Twelve Data, Alpaca, Tiingo,
   Alpha Vantage), in priority order.
2. Yahoo Finance public chart endpoint (stocks, ETFs, indices, futures,
   forex and crypto) — skipped when ``DATA_FEED_POLICY=official``.
3. CCXT (Binance, Kraken, Coinbase, Bybit, OKX, KuCoin) for crypto.
4. Deterministic synthetic generator seeded by symbol + interval, anchored
   to a plausible base price, so the workspace is always usable offline and
   reproducible for tests.

Nothing here executes trades or touches account state - it is read-only
market data.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote
from zoneinfo import ZoneInfo

import numpy as np

from app.config import get_settings
from app.services import key_pool, live_feed, providers
from app.services.market_data import MarketDataService
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
YAHOO_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 OmniTrader/1.0"
)
MAX_CHART_BARS = 3000
# Hard bounds on the keyed-provider chain so a slow/rate-limited vendor can never
# make a single chart request run for minutes (client timeouts + DB pool
# starvation). A provider call is capped and the whole chain has a budget.
PROVIDER_CALL_TIMEOUT = 8.0
# Quotes must feel live: a single provider call is capped tighter and the
# first current real-time answer wins (see _provider_chart short_circuit).
QUOTE_PROVIDER_CALL_TIMEOUT = 5.0
# Delayed-tier fallback (Polygon/Tiingo/Alpha Vantage) is only a safety net for
# quotes/screener; fail fast so a throttled delayed vendor does not stall a poll.
QUOTE_DELAYED_CALL_TIMEOUT = 3.5
QUOTE_CCXT_TIMEOUT = 6.0
# Crypto quotes give the keyless exchange feed (CCXT) a brief head start so a
# warm response (~0.3-0.4s) never fires a parallel request on a scarce keyed
# provider (Twelve Data free = 8 credits/minute, needed for FX/spot metals).
# A cold CCXT market load still falls through to the keyed chain quickly.
CCXT_QUOTE_HEADSTART = 0.9
PROVIDER_BUDGET_SECONDS = 15.0
PROVIDER_COOLDOWN_SECONDS = 60.0
YAHOO_TIMEOUT = 6.0
CCXT_TIMEOUT = 18.0
FINNHUB_TIMEOUT = 2.0
# How many quotes a single /quotes batch resolves concurrently.
QUOTE_CONCURRENCY = 10
# Bounded provider windows: quotes only need the last few weeks (22-bar spark +
# previous close), while the screener needs a year for SMA200/_perf_3m. Asking
# vendors for a 10-year series on every quote poll burned quotas and stalled the
# event loop parsing megabyte payloads.
QUOTE_LOOKBACK_DAYS = 70
SCREENER_LOOKBACK_DAYS = 370
# Per-provider gates keep quote polls, charts and a full screener build from
# stampeding one vendor. Free tiers are tight (Alpaca ~200 req/min; Twelve Data
# 8 credits/min), and a burst that trips HTTP 429 puts the provider into a 60s
# cooldown that degrades quotes for every symbol.
_PROVIDER_MAX_INFLIGHT: Dict[str, int] = {
    "polygon": 2,
    "twelvedata": 2,
    "alpaca": 4,
    "tiingo": 2,
    "alphavantage": 1,
}
# Optional client-side token bucket per provider: (tokens per second, burst
# capacity). 2.8/s = 168/min with a 20-call burst stays below Alpaca's 200/min
# free-tier ceiling in any 60s window (20 + 168 = 188) while letting an idle
# bucket serve the first wave of a cold batch immediately.
_PROVIDER_RATE: Dict[str, Tuple[float, float]] = {
    "alpaca": (2.8, 20.0),
}


def _record_provider_failure(pid: str) -> None:
    try:
        from app.utils import metrics

        metrics.track_provider_failure(pid)
    except Exception:  # pragma: no cover - metrics must never break a request
        pass
MAX_QUOTE_SYMBOLS = 40
MAX_SCREENER_SYMBOLS = 60
SYNTH_BARS = MAX_CHART_BARS

# Strict, path-safe symbol pattern. ``^`` supports Yahoo index tickers
# (^GSPC, ^VIX, ^TNX); ``/`` supports crypto pairs (BTC/USDT); ``=`` supports
# Yahoo futures/forex suffixes (GC=F, EURUSD=X). Upstream symbols are always
# URL-encoded before being placed in a request path.
CHART_SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9./=\-^]{0,23}\Z")

# interval -> (yahoo interval, yahoo range, seconds per bar, cache ttl, provider window)
CHART_INTERVALS: Dict[str, Dict[str, Any]] = {
    "1m": {"label": "1m", "yahoo": "1m", "range": "5d", "seconds": 60, "ttl": 4, "range_days": 5},
    "5m": {"label": "5m", "yahoo": "5m", "range": "1mo", "seconds": 300, "ttl": 8, "range_days": 35},
    "15m": {"label": "15m", "yahoo": "15m", "range": "1mo", "seconds": 900, "ttl": 12, "range_days": 35},
    "30m": {"label": "30m", "yahoo": "30m", "range": "1mo", "seconds": 1800, "ttl": 15, "range_days": 35},
    "45m": {"label": "45m", "yahoo": "15m", "range": "1mo", "seconds": 2700, "ttl": 18, "resample": 3, "range_days": 35},
    "1h": {"label": "1H", "yahoo": "60m", "range": "6mo", "seconds": 3600, "ttl": 20, "range_days": 190},
    "4h": {"label": "4H", "yahoo": "60m", "range": "2y", "seconds": 14400, "ttl": 30, "resample": 4, "range_days": 760},
    "1d": {"label": "1D", "yahoo": "1d", "range": "10y", "seconds": 86400, "ttl": 60, "range_days": 3700},
    "1w": {"label": "1W", "yahoo": "1wk", "range": "10y", "seconds": 604800, "ttl": 300, "range_days": 3700},
    "1M": {"label": "1M", "yahoo": "1mo", "range": "max", "seconds": 2592000, "ttl": 600, "range_days": 12000},
}
DAILY_INTERVALS = ("1d", "1w", "1M")

# Explicit live-source preference supported by chart panels (multi-chart split
# view). "auto" keeps the default best-source behaviour; Binance/Bybit/OKX use
# that venue's own stream + CCXT history; Twelve Data / Finnhub use their
# vendor WebSockets; "swissquote" pins the keyless real-time BBO (~2 s) for
# spot metals/FX; "keyless" uses the full Swissquote + CNBC + gold-api tape.
CHART_SOURCE_CHOICES = ("auto", "binance", "bybit", "okx", "twelvedata", "finnhub", "swissquote", "keyless")


def _normalize_source_choice(source: Any) -> str:
    src = str(source or "auto").strip().lower() or "auto"
    if src not in CHART_SOURCE_CHOICES:
        raise ValueError("Unsupported source. Use one of: " + ", ".join(CHART_SOURCE_CHOICES))
    return src

CATEGORY_LABELS: Dict[str, str] = {
    "stocks": "Stocks",
    "etf": "ETFs",
    "crypto": "Crypto",
    "forex": "Forex",
    "indices": "Indices",
    "commodities": "Commodities",
}

# (symbol, display name)
CATALOG_GROUPS: Dict[str, List[Tuple[str, str]]] = {
    "stocks": [
        ("AAPL", "Apple Inc."), ("MSFT", "Microsoft Corp."), ("NVDA", "NVIDIA Corp."),
        ("TSLA", "Tesla Inc."), ("AMZN", "Amazon.com Inc."), ("GOOGL", "Alphabet Inc. Class A"),
        ("META", "Meta Platforms Inc."), ("AVGO", "Broadcom Inc."), ("NFLX", "Netflix Inc."),
        ("AMD", "Advanced Micro Devices"), ("JPM", "JPMorgan Chase & Co."), ("V", "Visa Inc."),
        ("MA", "Mastercard Inc."), ("COST", "Costco Wholesale"), ("WMT", "Walmart Inc."),
        ("XOM", "Exxon Mobil Corp."), ("JNJ", "Johnson & Johnson"), ("ORCL", "Oracle Corp."),
        ("CRM", "Salesforce Inc."), ("PLTR", "Palantir Technologies"), ("INTC", "Intel Corp."),
        ("KO", "Coca-Cola Co."), ("DIS", "Walt Disney Co."), ("PFE", "Pfizer Inc."),
        ("BAC", "Bank of America"), ("UBER", "Uber Technologies"), ("SHOP", "Shopify Inc."),
        ("COIN", "Coinbase Global"), ("MSTR", "MicroStrategy Inc."), ("TSM", "Taiwan Semiconductor"),
        ("BABA", "Alibaba Group"), ("ASML", "ASML Holding"), ("ARM", "Arm Holdings"),
        ("QCOM", "Qualcomm Inc."), ("MU", "Micron Technology"), ("ABNB", "Airbnb Inc."),
        ("GS", "Goldman Sachs Group"), ("MS", "Morgan Stanley"), ("LLY", "Eli Lilly & Co."),
        ("UNH", "UnitedHealth Group"), ("HD", "Home Depot Inc."), ("PG", "Procter & Gamble"),
        ("PEP", "PepsiCo Inc."), ("CSCO", "Cisco Systems"), ("ADBE", "Adobe Inc."),
        ("TXN", "Texas Instruments"), ("IBM", "IBM Corp."), ("GE", "GE Aerospace"),
        ("NKE", "Nike Inc."), ("BA", "Boeing Co."), ("GOLD", "Barrick Gold Corp."),
    ],
    "etf": [
        ("SPY", "SPDR S&P 500 ETF Trust"), ("QQQ", "Invesco QQQ Trust"), ("DIA", "SPDR Dow Jones ETF"),
        ("IWM", "iShares Russell 2000 ETF"), ("VTI", "Vanguard Total Stock Market ETF"),
        ("VOO", "Vanguard S&P 500 ETF"), ("GLD", "SPDR Gold Shares"), ("SLV", "iShares Silver Trust"),
        ("USO", "United States Oil Fund"), ("TLT", "iShares 20+ Year Treasury Bond ETF"),
        ("HYG", "iShares iBoxx High Yield Corporate Bond ETF"), ("XLF", "Financial Select Sector SPDR"),
        ("XLK", "Technology Select Sector SPDR"), ("XLE", "Energy Select Sector SPDR"),
        ("XLV", "Health Care Select Sector SPDR"), ("XLI", "Industrial Select Sector SPDR"),
        ("XLY", "Consumer Discretionary Select Sector SPDR"), ("XLP", "Consumer Staples Select Sector SPDR"),
        ("XLU", "Utilities Select Sector SPDR"), ("XLB", "Materials Select Sector SPDR"),
        ("XLRE", "Real Estate Select Sector SPDR"), ("XLC", "Communication Services Select Sector SPDR"),
        ("SMH", "VanEck Semiconductor ETF"), ("ARKK", "ARK Innovation ETF"),
        ("EEM", "iShares MSCI Emerging Markets ETF"), ("VWO", "Vanguard FTSE Emerging Markets ETF"),
        ("EWJ", "iShares MSCI Japan ETF"), ("FXI", "iShares China Large-Cap ETF"),
        ("KWEB", "KraneShares CSI China Internet ETF"), ("SOXL", "Direxion Daily Semiconductor Bull 3X"),
        ("TQQQ", "ProShares UltraPro QQQ"), ("UVXY", "ProShares Ultra VIX Short-Term Futures"),
        ("BITO", "ProShares Bitcoin Strategy ETF"),
    ],
    "crypto": [
        ("BTC/USDT", "Bitcoin"), ("ETH/USDT", "Ethereum"), ("SOL/USDT", "Solana"),
        ("BNB/USDT", "BNB"), ("XRP/USDT", "XRP"), ("ADA/USDT", "Cardano"),
        ("DOGE/USDT", "Dogecoin"), ("AVAX/USDT", "Avalanche"), ("DOT/USDT", "Polkadot"),
        ("LINK/USDT", "Chainlink"), ("LTC/USDT", "Litecoin"), ("MATIC/USDT", "Polygon"),
        ("ATOM/USDT", "Cosmos"), ("UNI/USDT", "Uniswap"), ("ARB/USDT", "Arbitrum"),
        ("OP/USDT", "Optimism"), ("NEAR/USDT", "NEAR Protocol"), ("APT/USDT", "Aptos"),
        ("INJ/USDT", "Injective"), ("SUI/USDT", "Sui"), ("FIL/USDT", "Filecoin"),
        ("TRX/USDT", "TRON"), ("SHIB/USDT", "Shiba Inu"), ("PEPE/USDT", "Pepe"),
        ("TON/USDT", "Toncoin"), ("AAVE/USDT", "Aave"), ("ETC/USDT", "Ethereum Classic"),
        ("XLM/USDT", "Stellar"), ("ALGO/USDT", "Algorand"), ("ICP/USDT", "Internet Computer"),
        ("BCH/USDT", "Bitcoin Cash"), ("HBAR/USDT", "Hedera"), ("VET/USDT", "VeChain"),
        ("RNDR/USDT", "Render"), ("WIF/USDT", "dogwifhat"),
    ],
    "forex": [
        ("XAUUSD", "Gold Spot / U.S. Dollar"), ("XAGUSD", "Silver Spot / U.S. Dollar"),
        ("XPTUSD", "Platinum Spot / U.S. Dollar"), ("XPDUSD", "Palladium Spot / U.S. Dollar"),
        ("EURUSD", "EUR/USD"), ("GBPUSD", "GBP/USD"), ("USDJPY", "USD/JPY"),
        ("USDCHF", "USD/CHF"), ("AUDUSD", "AUD/USD"), ("USDCAD", "USD/CAD"),
        ("NZDUSD", "NZD/USD"), ("EURGBP", "EUR/GBP"), ("EURJPY", "EUR/JPY"),
        ("GBPJPY", "GBP/JPY"), ("AUDJPY", "AUD/JPY"), ("CADJPY", "CAD/JPY"),
        ("CHFJPY", "CHF/JPY"), ("NZDJPY", "NZD/JPY"), ("EURAUD", "EUR/AUD"),
        ("EURNZD", "EUR/NZD"), ("EURCAD", "EUR/CAD"), ("EURCHF", "EUR/CHF"),
        ("EURSEK", "EUR/SEK"), ("EURNOK", "EUR/NOK"), ("EURDKK", "EUR/DKK"),
        ("EURPLN", "EUR/PLN"), ("EURCZK", "EUR/CZK"), ("EURHUF", "EUR/HUF"),
        ("EURTRY", "EUR/TRY"), ("GBPCHF", "GBP/CHF"), ("GBPAUD", "GBP/AUD"),
        ("GBPCAD", "GBP/CAD"), ("GBPNZD", "GBP/NZD"), ("GBPSEK", "GBP/SEK"),
        ("GBPNOK", "GBP/NOK"), ("AUDNZD", "AUD/NZD"), ("AUDCAD", "AUD/CAD"),
        ("AUDCHF", "AUD/CHF"), ("NZDCAD", "NZD/CAD"), ("NZDCHF", "NZD/CHF"),
        ("CADCHF", "CAD/CHF"), ("USDSEK", "USD/SEK"), ("USDNOK", "USD/NOK"),
        ("USDDKK", "USD/DKK"), ("USDPLN", "USD/PLN"), ("USDCZK", "USD/CZK"),
        ("USDHUF", "USD/HUF"), ("USDTRY", "USD/TRY"), ("USDZAR", "USD/ZAR"),
        ("USDMXN", "USD/MXN"), ("USDCNY", "USD/CNY"), ("USDCNH", "USD/CNH"),
        ("USDHKD", "USD/HKD"), ("USDSGD", "USD/SGD"), ("USDINR", "USD/INR"),
        ("USDTHB", "USD/THB"), ("USDKRW", "USD/KRW"), ("USDBRL", "USD/BRL"),
        ("USDILS", "USD/ILS"), ("ZARJPY", "ZAR/JPY"), ("TRYJPY", "TRY/JPY"),
    ],
    "indices": [
        ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq Composite"), ("^DJI", "Dow Jones Industrial Average"),
        ("^RUT", "Russell 2000"), ("^NDX", "Nasdaq 100"), ("^MID", "S&P 400 MidCap"),
        ("^DJT", "Dow Jones Transportation Average"), ("^SOX", "PHLX Semiconductor"),
        ("^VIX", "CBOE Volatility Index"), ("^TNX", "US 10-Year Treasury Yield"),
        ("^FTSE", "FTSE 100"), ("^GDAXI", "DAX"), ("^FCHI", "CAC 40"),
        ("^STOXX50E", "Euro Stoxx 50"), ("^IBEX", "IBEX 35"), ("^AEX", "AEX"),
        ("^SSMI", "Swiss Market Index"), ("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"),
        ("^AXJO", "S&P/ASX 200"), ("^NZ50", "NZX 50"), ("^KS11", "KOSPI"),
        ("^TWII", "Taiwan Weighted"), ("^NSEI", "NIFTY 50"), ("^BSESN", "BSE SENSEX"),
        ("^STI", "Straits Times"), ("^KLSE", "FTSE Bursa Malaysia KLCI"),
        ("^JKSE", "Jakarta Composite"), ("^MXX", "IPC Mexico"), ("^BVSP", "Bovespa"),
        ("^TA125.TA", "TA-125"),
    ],
    "commodities": [
        ("GC=F", "Gold Futures"), ("SI=F", "Silver Futures"), ("PL=F", "Platinum Futures"),
        ("PA=F", "Palladium Futures"), ("HG=F", "Copper Futures"), ("CL=F", "Crude Oil WTI Futures"),
        ("BZ=F", "Brent Crude Oil Futures"), ("NG=F", "Natural Gas Futures"), ("HO=F", "Heating Oil Futures"),
        ("RB=F", "RBOB Gasoline Futures"), ("ZC=F", "Corn Futures"), ("ZW=F", "Wheat Futures"),
        ("ZS=F", "Soybean Futures"), ("ZM=F", "Soybean Meal Futures"), ("ZL=F", "Soybean Oil Futures"),
        ("KE=F", "Kansas City Wheat Futures"), ("ZR=F", "Rough Rice Futures"), ("ZO=F", "Oat Futures"),
        ("OJ=F", "Orange Juice Futures"), ("KC=F", "Coffee Futures"), ("SB=F", "Sugar Futures"),
        ("CC=F", "Cocoa Futures"), ("CT=F", "Cotton Futures"), ("LE=F", "Live Cattle Futures"),
        ("GF=F", "Feeder Cattle Futures"), ("HE=F", "Lean Hogs Futures"),
    ],
}

_CATEGORY_BY_SYMBOL: Dict[str, str] = {}
_NAME_BY_SYMBOL: Dict[str, str] = {}
for _cat, _rows in CATALOG_GROUPS.items():
    for _sym, _name in _rows:
        _CATEGORY_BY_SYMBOL[_sym] = _cat
        _NAME_BY_SYMBOL[_sym] = _name

# Metadata discovered through live global search (kept in memory so a symbol
# opened from search keeps its real name/category on the chart header).
_REMOTE_META: Dict[str, Dict[str, Any]] = {}
_REMOTE_META_MAX = 20000

# Exchange MIC -> Yahoo-style platform suffix used by chart_data/providers.
# Unknown non-US venues are skipped instead of guessing a conflicting ticker.
_TD_MIC_SUFFIX: Dict[str, str] = {
    # United States
    "XNYS": "", "XNAS": "", "XNGS": "", "XNCM": "", "XNMS": "", "XASE": "",
    "ARCX": "", "BATS": "", "IEXG": "", "PINX": "", "OTCM": "", "OOTC": "",
    # Germany
    "XETR": ".DE", "XFRA": ".F", "XSTU": ".SG", "XMUN": ".MU", "XBER": ".BE",
    "XDUS": ".DU", "XHAM": ".HM", "XHAN": ".HA",
    # Europe
    "XLON": ".L", "XPAR": ".PA", "XAMS": ".AS", "XBRU": ".BR", "XLIS": ".LS",
    "XMIL": ".MI", "XMAD": ".MC", "XSTO": ".ST", "XOSL": ".OL", "XCSE": ".CO",
    "XHEL": ".HE", "XSWX": ".SW", "XWBO": ".VI", "XICE": ".IR", "XIST": ".IS",
    "XWAR": ".WA", "XTAE": ".TA",
    # Asia-Pacific
    "XHKG": ".HK", "XNSE": ".NS", "XBOM": ".BO", "XJPX": ".T", "XTKS": ".T",
    "XSHG": ".SS", "XSHE": ".SZ", "XASX": ".AX", "XNZE": ".NZ", "XKRX": ".KS",
    "XKOS": ".KQ", "XTAI": ".TW", "XTPE": ".TWO", "XSES": ".SI", "XIDX": ".JK",
    "XKLS": ".KL", "XSET": ".BK",
    # Americas / Africa
    "XTSE": ".TO", "XTSX": ".V", "XNEO": ".NE", "BVMF": ".SA", "XMEX": ".MX",
    "XJSE": ".JSE",
}

_TD_EXCHANGE_SUFFIX: Dict[str, str] = {
    "NYSE": "", "NASDAQ": "", "NYSE AMERICAN": "", "NYSE ARCA": "", "OTC": "",
    "XETR": ".DE", "FSX": ".F", "XSTU": ".SG", "MUNICH": ".MU", "XBER": ".BE",
    "XDUS": ".DU", "XHAM": ".HM", "XHAN": ".HA", "HKEX": ".HK", "LSE": ".L",
    "NSE": ".NS", "BSE": ".BO", "TSX": ".TO", "TSXV": ".V", "NEO": ".NE",
    "JPX": ".T", "SSE": ".SS", "SZSE": ".SZ", "ASX": ".AX", "NZX": ".NZ",
    "KRX": ".KS", "KOSDAQ": ".KQ", "TWSE": ".TW", "TPEX": ".TWO",
    "BOVESPA": ".SA", "BMV": ".MX", "SGX": ".SI", "IDX": ".JK", "MYX": ".KL",
    "SET": ".BK", "JSE": ".JSE", "TASE": ".TA", "ISE": ".IS", "BIST": ".IS",
    "GPW": ".WA", "SIX": ".SW", "VSE": ".VI",
}

_FX_USD_VALUE = {
    "USD": 1.0, "EUR": 1.085, "GBP": 1.27, "AUD": 0.66, "NZD": 0.61,
    "JPY": 1.0 / 156.5, "CHF": 1.0 / 0.90, "CAD": 1.0 / 1.37, "SEK": 1.0 / 10.5,
    "NOK": 1.0 / 10.7, "MXN": 1.0 / 17.0, "CNY": 1.0 / 7.25,
}

_SYNTH_BASE_PRICES: Dict[str, float] = {
    "BTC": 67400.0, "ETH": 3520.0, "SOL": 152.0, "BNB": 585.0, "XRP": 0.52,
    "ADA": 0.45, "DOGE": 0.14, "AVAX": 36.0, "DOT": 7.2, "LINK": 14.8, "LTC": 84.0,
    "MATIC": 0.72, "ATOM": 8.5, "UNI": 9.4, "ARB": 1.05, "OP": 2.3, "NEAR": 5.6,
    "APT": 8.9, "INJ": 24.0, "SUI": 1.05, "FIL": 5.8, "TRX": 0.12, "SHIB": 0.000022,
    "PEPE": 0.0000095, "TON": 7.1, "AAVE": 95.0, "ETC": 26.0, "XLM": 0.11,
    "ALGO": 0.18, "ICP": 11.5, "BCH": 380.0, "HBAR": 0.08, "VET": 0.035,
    "RNDR": 8.2, "WIF": 2.4,
    "XAUUSD": 3600.0, "XAGUSD": 42.0, "XPTUSD": 1000.0, "XPDUSD": 980.0,
    "AAPL": 195.0, "MSFT": 425.0, "NVDA": 122.0, "TSLA": 245.0, "AMZN": 185.0,
    "GOOGL": 172.0, "META": 495.0, "AVGO": 165.0, "NFLX": 650.0, "AMD": 160.0,
    "GOLD": 37.63,
    "SPY": 545.0, "QQQ": 470.0, "DIA": 395.0, "IWM": 205.0, "VOO": 500.0,
    "VTI": 268.0, "GLD": 218.0, "SLV": 27.5, "USO": 72.0, "TLT": 92.0,
    "HYG": 77.0, "SMH": 230.0, "ARKK": 46.0, "SOXL": 48.0, "TQQQ": 68.0,
    "GC=F": 2350.0, "SI=F": 30.5, "CL=F": 78.0, "BZ=F": 82.5, "NG=F": 2.6,
    "HG=F": 4.5, "PL=F": 1000.0, "PA=F": 980.0, "ZC=F": 450.0, "ZW=F": 610.0,
    "ZS=F": 1180.0, "KC=F": 230.0, "SB=F": 19.5, "CT=F": 72.0, "CC=F": 7800.0,
    "LE=F": 178.0, "HO=F": 2.45, "RB=F": 2.55,
    "^GSPC": 5480.0, "^IXIC": 17800.0, "^DJI": 38800.0, "^RUT": 2030.0,
    "^VIX": 13.5, "^TNX": 4.25, "^FTSE": 8180.0, "^GDAXI": 18200.0, "^FCHI": 7600.0,
    "^STOXX50E": 4950.0, "^N225": 38500.0, "^HSI": 17900.0, "^AXJO": 7750.0,
    "^KS11": 2710.0, "^NSEI": 23400.0, "^BSESN": 76800.0,
}

# --------------------------------------------------------------------------- #
# Module-level TTL cache (bounded; cheap and process-local)
# --------------------------------------------------------------------------- #
_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_MAX = 320
# Per (symbol, interval) locks so concurrent identical chart requests share a
# single upstream fetch (single-flight) instead of multiplying vendor load.
_LOCKS: Dict[str, asyncio.Lock] = {}
# Keyed providers that recently failed/timed out are skipped for a cooldown so a
# hung vendor cannot keep costing every request its full timeout.
_PROVIDER_COOLDOWN: Dict[str, float] = {}
# Shared per-provider concurrency/pace gates (recreated lazily per event loop).
_PROVIDER_GATES: Dict[str, Any] = {}
_PROVIDER_GATES_LOOP: Any = None
# Last genuine upstream series per "SYMBOL:interval". When every live feed is
# briefly unavailable (per-minute rate limit, cooldown, timeout) the chart keeps
# showing the last real candles — flagged stale/delayed — instead of dropping to
# the deterministic simulator at a made-up price level.
_LAST_GOOD: Dict[str, Dict[str, Any]] = {}
_LAST_GOOD_MAX = 512
_LAST_GOOD_INTRADAY_MAX_AGE = 12 * 3600.0
_LAST_GOOD_DAILY_MAX_AGE = 7 * 86400.0
# Last genuine price seen per symbol. Used ONLY to anchor the offline simulator
# near the real market on a cold start that coincides with a feed outage.
_LAST_REAL_PRICE: Dict[str, float] = {}


def clear_cache() -> None:
    _CACHE.clear()
    _REMOTE_META.clear()
    _LOCKS.clear()
    _PROVIDER_COOLDOWN.clear()
    _LAST_GOOD.clear()
    _LAST_REAL_PRICE.clear()
    providers.clear_rate_limits()
    live_feed.clear_ticks()
    # Drop loop-bound shared clients; they are recreated lazily on next use.
    _reset_shared_clients()


def _remember_last_good(
    symbol: str, interval: str, bars: Any, source: str, meta: Any
) -> None:
    """Remember a genuine upstream series so brief feed outages never blank it."""
    if source not in LIVE_SOURCES or not isinstance(bars, list) or not bars:
        return
    clean = [dict(b) for b in bars if isinstance(b, dict)]
    if not clean:
        return
    try:
        last_price = float(clean[-1].get("close") or 0.0)
    except (TypeError, ValueError):
        last_price = 0.0
    if math.isfinite(last_price) and last_price > 0:
        _LAST_REAL_PRICE.pop(symbol, None)
        _LAST_REAL_PRICE[symbol] = last_price
        while len(_LAST_REAL_PRICE) > _LAST_GOOD_MAX:
            _LAST_REAL_PRICE.pop(next(iter(_LAST_REAL_PRICE)))
    key = f"{symbol}:{interval}"
    _LAST_GOOD.pop(key, None)
    _LAST_GOOD[key] = {
        "saved_at": time.time(),
        "bars": clean,
        "source": source,
        "meta": dict(meta) if isinstance(meta, dict) else {},
    }
    while len(_LAST_GOOD) > _LAST_GOOD_MAX:
        _LAST_GOOD.pop(next(iter(_LAST_GOOD)))


def _last_good_series(
    symbol: str, interval: str
) -> Optional[Tuple[List[Dict[str, Any]], str, Dict[str, Any], int]]:
    """Return (bars, source, meta, age_seconds) for the last real series, if fresh enough."""
    key = f"{symbol}:{interval}"
    entry = _LAST_GOOD.get(key)
    if not isinstance(entry, dict):
        return None
    bars = entry.get("bars")
    if not isinstance(bars, list) or not bars:
        _LAST_GOOD.pop(key, None)
        return None
    try:
        saved_at = float(entry.get("saved_at") or 0.0)
    except (TypeError, ValueError):
        saved_at = 0.0
    age = max(0, int(time.time() - saved_at)) if saved_at > 0 else None
    max_age = (
        _LAST_GOOD_DAILY_MAX_AGE
        if interval in DAILY_INTERVALS
        else _LAST_GOOD_INTRADAY_MAX_AGE
    )
    if age is None or age > max_age:
        _LAST_GOOD.pop(key, None)
        return None
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    return [dict(b) for b in bars], str(entry.get("source") or ""), dict(meta), age


def _fallback_base_price(symbol: str) -> Optional[float]:
    """Latest known real price for a symbol (never invented) to anchor synthetic data."""
    tick = live_feed.get_tick(symbol)
    if isinstance(tick, dict):
        try:
            px = float(tick.get("price") or 0.0)
        except (TypeError, ValueError):
            px = 0.0
        if math.isfinite(px) and px > 0:
            return px
    px = _LAST_REAL_PRICE.get(symbol)
    if isinstance(px, (int, float)) and math.isfinite(px) and px > 0:
        return float(px)
    return None


def _prefer_last_good_series(
    good: Tuple[List[Dict[str, Any]], str, Dict[str, Any], int],
    fresh_bars: List[Dict[str, Any]],
) -> bool:
    """Keep a recent full-history series over a shorter/staler provider slice.

    Free tiers can answer with a tiny recent window (e.g. a few days of hourly
    bars) while a provider is cooling. If the last genuine series fetched
    moments ago is fuller AND at least as fresh, prefer it (flagged stale).
    """
    good_bars, _good_source, _good_meta, good_age = good
    if good_age > 1800:
        return False
    gb = _series_bounds(good_bars)
    fb = _series_bounds(fresh_bars)
    if gb is None or fb is None:
        return False
    # Only when the cached series is strictly fresher as well as much fuller;
    # an equally fresh provider answer is authoritative and refreshes the cache.
    if gb[1] <= fb[1]:
        return False
    return len(good_bars) >= max(len(fresh_bars) + 5, int(len(fresh_bars) * 1.5))


def _cache_get(key: str) -> Any:
    item = _CACHE.get(key)
    if not item:
        return None
    expires, value = item
    if expires <= time.time():
        _CACHE.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: Any, ttl: float) -> None:
    if key not in _CACHE and len(_CACHE) >= _CACHE_MAX:
        now = time.time()
        for k in [k for k, v in _CACHE.items() if v[0] <= now]:
            _CACHE.pop(k, None)
        while len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = (time.time() + max(1.0, float(ttl)), value)


# --------------------------------------------------------------------------- #
# Symbols / catalog
# --------------------------------------------------------------------------- #
def validate_symbol(symbol: str) -> str:
    """Normalize and validate a chart symbol. Raises ValueError."""
    s = (symbol or "").strip().upper()
    if not s or len(s) > 24 or ".." in s or not CHART_SYMBOL_RE.match(s):
        raise ValueError("Invalid symbol")
    return s


def _price_precision(asset_class: str, symbol: str, price: Optional[float] = None) -> int:
    if asset_class == "forex":
        base = symbol.replace("/", "")[:3]
        if base in ("XAU", "XPT", "XPD"):
            return 2
        if base == "XAG":
            return 3
        return 3 if symbol.replace("/", "")[-3:] == "JPY" else 5
    if asset_class == "crypto":
        p = price if price and price > 0 else 1.0
        if p < 0.01:
            return 6
        if p < 1:
            return 5
        if p < 100:
            return 4
        return 2
    return 2


def _currency_for(asset_class: str, symbol: str) -> str:
    if asset_class == "forex":
        q = symbol.replace("/", "")[-3:]
        return q if q.isalpha() else "USD"
    if asset_class == "crypto":
        return symbol.split("/")[1] if "/" in symbol else "USD"
    return "USD"


# Spot metals are quoted in USD on FX feeds.  Yahoo Finance has no spot
# XAU/USD symbol; never substitute COMEX futures (``GC=F``) because that is a
# different instrument (different price level and contract roll dates).
_SPOT_METAL_SYMBOLS = frozenset({"XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"})
_FUTURES_VENUES = frozenset({"CMX", "COMEX", "NYMEX", "CBOT", "ICE", "CCOM"})


def _is_futures_proxy_for_spot(info: Dict[str, Any], exchange: Any) -> bool:
    """True when a futures bar series is being presented as a spot metal."""
    symbol = str(info.get("symbol") or "").replace("/", "").replace("-", "").upper()
    asset_class = str(info.get("asset_class") or "").strip().lower()
    return (
        asset_class == "forex"
        and symbol in _SPOT_METAL_SYMBOLS
        and str(exchange or "").strip().upper() in _FUTURES_VENUES
    )


def _yahoo_symbol_for(symbol: str, asset_class: str) -> str:
    if asset_class in ("index", "commodity"):
        return symbol
    if asset_class == "etf":
        return symbol
    return MarketDataService._yahoo_symbol(symbol, asset_class)


def _yahoo_covers(info: Dict[str, Any]) -> bool:
    """Yahoo has no spot-metal pairs (``XAUUSD=X`` etc. return HTTP 404).

    Skip that guaranteed miss so spot metals resolve straight to the keyed FX
    feeds (or the last genuine series) without an extra round-trip.
    """
    return str((info or {}).get("symbol") or "").strip().upper() not in _SPOT_METAL_SYMBOLS


def _note_tape_interest(info: Dict[str, Any]) -> None:
    """Register the symbol with the keyless Swissquote/CNBC/gold-api real-time tape."""
    try:
        from app.services import realtime_tape

        realtime_tape.note_interest((info or {}).get("symbol"), (info or {}).get("asset_class"))
    except Exception:  # pragma: no cover - tape is best-effort
        pass


def describe(symbol: str) -> Dict[str, Any]:
    """Resolve a (possibly custom) symbol into catalog metadata."""
    s = validate_symbol(symbol)
    # Curated names/categories are authoritative; remote discovery metadata is
    # only for symbols that are not in the built-in catalog (so a provider's
    # short label can never overwrite e.g. "Gold Spot / U.S. Dollar").
    if s in _CATEGORY_BY_SYMBOL:
        category = _CATEGORY_BY_SYMBOL[s]
        asset_class = {
            "stocks": "stock", "etf": "etf", "crypto": "crypto",
            "forex": "forex", "indices": "index", "commodities": "commodity",
        }[category]
        name = _NAME_BY_SYMBOL[s]
    elif s in _REMOTE_META:
        return {k: v for k, v in _REMOTE_META[s].items() if k != "exchange"}
    elif s.startswith("^"):
        category, asset_class, name = "indices", "index", s
    elif s.endswith("=F"):
        category, asset_class, name = "commodities", "commodity", s
    else:
        asset_class = MarketDataService.classify(s)
        if asset_class == "crypto":
            category = "crypto"
        elif asset_class == "forex":
            category = "forex"
        else:
            asset_class, category = "stock", "stocks"
        name = s
    return {
        "symbol": s,
        "name": name,
        "category": category,
        "asset_class": asset_class,
        "currency": _currency_for(asset_class, s),
        "yahoo": _yahoo_symbol_for(s, asset_class),
        "precision": _price_precision(asset_class, s),
    }


def get_catalog() -> Dict[str, Any]:
    symbols: List[Dict[str, Any]] = []
    categories: List[Dict[str, Any]] = []
    for cid, rows in CATALOG_GROUPS.items():
        categories.append({"id": cid, "label": CATEGORY_LABELS[cid], "count": len(rows)})
        for sym, _name in rows:
            info = describe(sym)
            symbols.append({
                "symbol": info["symbol"],
                "name": info["name"],
                "category": info["category"],
                "asset_class": info["asset_class"],
                "currency": info["currency"],
                "precision": info["precision"],
            })
    return {
        "categories": categories,
        "symbols": symbols,
        "intervals": [{"value": k, "label": v["label"]} for k, v in CHART_INTERVALS.items()],
    }


# --------------------------------------------------------------------------- #
# Global symbol search / category browse
# --------------------------------------------------------------------------- #
_CATEGORY_ASSET_CLASS = {
    "stocks": "stock", "etf": "etf", "crypto": "crypto", "forex": "forex",
    "indices": "index", "commodities": "commodity",
}
_CATEGORY_TD_REFERENCE = {
    "stocks": ("stocks", 1000, "United States"),
    "etf": ("etf", 1000, "United States"),
    "forex": ("forex", 1000, None),
    "crypto": ("crypto", 1000, None),
}
YAHOO_SEARCH_BASE = "https://query1.finance.yahoo.com/v1/finance/search"
_METAL_BASES = {"XAU", "XAG", "XPT", "XPD"}


def _metal_fiat_pair(raw: str) -> Optional[str]:
    """Map a spot-metal/fiat pair (``XAU/USD``, ``XAU-USD``) to its FX ticker.

    Gold/silver spot is an FX-style metal pair, so it must never be typed as
    crypto just because a venue's crypto list also carries the pair.
    """
    s = str(raw).upper().replace("-", "/")
    base, sep, quote = s.partition("/")
    if sep and base in _METAL_BASES and quote in providers._FX_CODES:
        return f"{base}{quote}"
    return None

_PLATFORM_SUFFIXES = {s for s in _TD_MIC_SUFFIX.values() if s} | {".JSE"}
_CURRENCY_BY_SUFFIX = {
    ".DE": "EUR", ".F": "EUR", ".SG": "EUR", ".MU": "EUR", ".BE": "EUR",
    ".DU": "EUR", ".HM": "EUR", ".HA": "EUR", ".PA": "EUR", ".AS": "EUR",
    ".BR": "EUR", ".LS": "EUR", ".MI": "EUR", ".MC": "EUR", ".HE": "EUR",
    ".VI": "EUR", ".IR": "EUR", ".L": "GBP", ".SW": "CHF", ".ST": "SEK",
    ".OL": "NOK", ".CO": "DKK", ".T": "JPY", ".HK": "HKD", ".NS": "INR",
    ".BO": "INR", ".TO": "CAD", ".V": "CAD", ".NE": "CAD", ".AX": "AUD",
    ".NZ": "NZD", ".KS": "KRW", ".KQ": "KRW", ".TW": "TWD", ".TWO": "TWD",
    ".SS": "CNY", ".SZ": "CNY", ".SI": "SGD", ".JK": "IDR", ".KL": "MYR",
    ".BK": "THB", ".SA": "BRL", ".MX": "MXN", ".JSE": "ZAR", ".TA": "ILS",
    ".IS": "TRY", ".WA": "PLN",
}


def _symbol_suffix_ok(sym: str) -> bool:
    if "." not in sym:
        return True
    suffix = f".{sym.rsplit('.', 1)[1]}"
    # A single letter is a US share class (BRK.B); longer suffixes must map to a
    # venue our provider adapters can resolve.
    return len(suffix) == 2 or suffix in _PLATFORM_SUFFIXES


def _remember_symbol(
    symbol: str, name: str, category: str, exchange: str = "", currency: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Persist a discovered instrument so chart headers keep its real metadata."""
    if category not in _CATEGORY_ASSET_CLASS:
        return None
    try:
        sym = validate_symbol(symbol)
    except ValueError:
        return None
    if category in ("stocks", "etf") and not _symbol_suffix_ok(sym):
        return None
    asset_class = _CATEGORY_ASSET_CLASS[category]
    clean_name = re.sub(r"\s+", " ", str(name or sym)).strip()[:180] or sym
    suffix_currency = _CURRENCY_BY_SUFFIX.get(f".{sym.rsplit('.', 1)[1]}") if "." in sym else None
    entry = {
        "symbol": sym,
        "name": clean_name,
        "category": category,
        "asset_class": asset_class,
        "currency": (suffix_currency or currency or _currency_for(asset_class, sym)).upper()[:8],
        "yahoo": _yahoo_symbol_for(sym, asset_class),
        "precision": _price_precision(asset_class, sym),
        "exchange": str(exchange or "")[:40],
    }
    _REMOTE_META[sym] = entry
    if len(_REMOTE_META) > _REMOTE_META_MAX:
        _REMOTE_META.pop(next(iter(_REMOTE_META)))
    return entry


def _search_row(entry: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not entry:
        return None
    return {
        "symbol": entry["symbol"],
        "name": entry["name"],
        "category": entry["category"],
        "asset_class": entry["asset_class"],
        "currency": entry["currency"],
        "precision": entry["precision"],
        "exchange": entry.get("exchange", ""),
    }


def _normalize_td_row(
    row: Dict[str, Any], forced_category: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    raw = str(row.get("symbol") or "").strip().upper()
    if not raw:
        return None
    exchange = str(row.get("exchange") or "")
    mic = str(row.get("mic_code") or "").upper()
    instrument = str(row.get("instrument_type") or row.get("type") or "").strip()
    low = instrument.lower()
    base0, _, quote0 = raw.partition("/")
    is_metal_pair = base0 in _METAL_BASES and len(quote0) == 3 and quote0.isalpha()
    if is_metal_pair:
        # Gold/silver spot (XAU/USD) is an FX-style metal pair, not crypto,
        # even when a venue's crypto reference list happens to carry it.
        if forced_category and forced_category != "forex":
            return None
        category = "forex"
    else:
        category = forced_category
    if category is None:
        if "physical currency" in exchange.lower() or mic == "PHYSICAL_CURRENCY":
            category = "forex"
        elif "/" in raw and re.fullmatch(r"[A-Z0-9]{2,10}/[A-Z0-9]{2,10}", raw):
            category = "crypto"
        elif "etf" in low or "fund" in low or "trust" in low:
            category = "etf"
        elif any(k in low for k in ("common stock", "depositary", "adr", "preferred", "reit", "reg shrs")):
            category = "stocks"
        else:
            return None
    if category == "forex":
        sym = raw.replace("/", "")
        if len(sym) != 6 or not sym.isalpha():
            return None
        base = str(row.get("currency_base") or raw.split("/")[0])
        quote = str(row.get("currency_quote") or raw.split("/")[-1])
        name = f"{base} / {quote}" if base and quote else f"{sym[:3]}/{sym[3:]}"
        return _search_row(_remember_symbol(sym, name, "forex", exchange, sym[3:]))
    if category == "crypto":
        if "/" not in raw:
            return None
        base, _, quote = raw.partition("/")
        bname = str(row.get("currency_base") or base)
        qname = str(row.get("currency_quote") or quote)
        name = f"{bname} / {qname}" if bname and qname else raw
        return _search_row(_remember_symbol(raw, name, "crypto", exchange, quote))
    if category not in ("stocks", "etf"):
        return None
    # Yahoo-style tickers only; skip venues/classes we cannot resolve reliably.
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,23}", raw):
        return None
    suffix = _TD_MIC_SUFFIX.get(mic)
    if suffix is None:
        suffix = _TD_EXCHANGE_SUFFIX.get(exchange.upper())
    if suffix is None:
        country = str(row.get("country") or "")
        if country and country != "United States":
            return None
        suffix = ""
    if suffix and "." in raw:
        return None
    sym = raw if (suffix and raw.endswith(suffix)) else f"{raw}{suffix}"
    name = str(row.get("name") or row.get("instrument_name") or sym)
    currency = str(row.get("currency") or ("USD" if not suffix else ""))
    return _search_row(_remember_symbol(sym, name, category, exchange or mic, currency))


def _normalize_polygon_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ticker = str(row.get("ticker") or "").strip().upper()
    if not ticker or ":" in ticker or not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,23}", ticker):
        return None
    typ = str(row.get("type") or "").upper()
    if typ in ("ETF", "ETN", "ETS") or "ETF" in typ or "FUND" in typ or "TRUST" in typ:
        category = "etf"
    elif typ in ("CS", "ADRC", "ADRP", "PFD", "UNIT", "REIT", "SP") or "COMMON" in typ:
        category = "stocks"
    else:
        return None
    name = str(row.get("name") or ticker)
    return _search_row(_remember_symbol(
        ticker, name, category, str(row.get("primary_exchange") or ""),
        str(row.get("currency_name") or "USD"),
    ))


def _normalize_finnhub_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    sym = str(row.get("displaySymbol") or row.get("symbol") or "").strip().upper()
    if not sym or ":" in sym or not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,23}", sym):
        return None
    typ = str(row.get("type") or "").lower()
    if any(k in typ for k in ("etf", "etp", "fund", "trust")):
        category = "etf"
    elif any(k in typ for k in ("stock", "adr", "depositary", "equity", " dr", "reg shrs", "reit")):
        category = "stocks"
    else:
        return None
    suffix = sym.split(".", 1)[1] if "." in sym else "US"
    name = str(row.get("description") or sym)
    return _search_row(_remember_symbol(sym, name, category, suffix, "USD" if suffix == "US" else None))


def _normalize_yahoo_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    sym = str(row.get("symbol") or "").strip().upper()
    if not sym:
        return None
    quote_type = str(row.get("quoteType") or "").upper()
    name = str(row.get("longname") or row.get("shortname") or sym)
    exchange = str(row.get("exchDisp") or row.get("exchange") or "")
    if quote_type == "CRYPTOCURRENCY":
        metal = _metal_fiat_pair(sym)
        if metal:
            # Some venues list spot gold (XAU/USD) in their crypto feed; it is
            # an FX-style metal pair, not a cryptocurrency.
            return _search_row(_remember_symbol(metal, name, "forex", exchange, metal[3:]))
        if "-" not in sym:
            return None
        base, _, quote = sym.partition("-")
        return _search_row(_remember_symbol(f"{base}/{quote}", name, "crypto", exchange, quote))
    if quote_type == "CURRENCY":
        raw = sym.replace("=X", "")
        if len(raw) != 6 or not raw.isalpha():
            return None
        return _search_row(_remember_symbol(raw, name, "forex", exchange, raw[3:]))
    if quote_type == "INDEX":
        if not sym.startswith("^"):
            sym = f"^{sym}"
        return _search_row(_remember_symbol(sym, name, "indices", exchange, "USD"))
    if quote_type == "FUTURE":
        if "=" not in sym:
            return None
        return _search_row(_remember_symbol(sym, name, "commodities", exchange, "USD"))
    if quote_type in ("EQUITY", "ETF", "ETFS"):
        category = "etf" if "ETF" in quote_type else "stocks"
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,23}", sym):
            return None
        return _search_row(_remember_symbol(
            sym, name, category, exchange, str(row.get("currency") or ""),
        ))
    return None


async def _yahoo_symbol_search(query: str, limit: int = 20) -> Optional[List[Dict[str, Any]]]:
    try:
        client = _get_yahoo_client()
        resp = await client.get(
            YAHOO_SEARCH_BASE,
            params={
                "q": query,
                "quotesCount": str(max(1, min(int(limit), 50))),
                "newsCount": "0",
                "enableFuzzyQuery": "true",
            },
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        rows = payload.get("quotes") if isinstance(payload, dict) else None
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None
    except Exception as exc:  # pragma: no cover - network dependent
        logger.debug("Yahoo symbol search failed: %s", mask_secret(str(exc)))
        return None


async def _remote_symbol_search(query: str, limit: int = 20) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Fan out one query across configured search-capable feeds."""
    if not settings.ENABLE_LIVE_DATA:
        return [], []
    tasks: List[Any] = []
    labels: List[str] = []
    if key_pool.has_keys("POLYGON_API_KEY"):
        tasks.append(providers.polygon_search(query, limit))
        labels.append("polygon")
    if key_pool.has_keys("TWELVEDATA_API_KEY"):
        tasks.append(providers.twelvedata_search(query, limit))
        labels.append("twelvedata")
    if key_pool.has_keys("FINNHUB_API_KEY"):
        tasks.append(providers.finnhub_search(query, limit))
        labels.append("finnhub")
    if yahoo_allowed():
        tasks.append(_yahoo_symbol_search(query, limit))
        labels.append("yahoo")
    if not tasks:
        return [], []
    gathered = await asyncio.gather(
        *(asyncio.wait_for(task, timeout=7) for task in tasks),
        return_exceptions=True,
    )
    normalizers = {
        "polygon": _normalize_polygon_row,
        "twelvedata": _normalize_td_row,
        "finnhub": _normalize_finnhub_row,
        "yahoo": _normalize_yahoo_row,
    }
    rows: List[Dict[str, Any]] = []
    used: List[str] = []
    for label, result in zip(labels, gathered):
        if isinstance(result, Exception) or not result:
            continue
        used.append(label)
        for raw in result:
            if isinstance(raw, dict):
                row = normalizers[label](raw)
                if row:
                    rows.append(row)
    return rows, used


async def _category_symbols(category: str) -> Dict[str, Any]:
    """Browse a category through Twelve Data reference lists (cached)."""
    if not settings.ENABLE_LIVE_DATA:
        return {"rows": [], "total": 0, "sources": []}
    key = f"symbols:{category}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    spec = _CATEGORY_TD_REFERENCE.get(category)
    if spec is None:
        return {"rows": [], "total": 0, "sources": []}
    kind, outputsize, country = spec
    try:
        reference = await asyncio.wait_for(
            providers.twelvedata_reference(kind, outputsize=outputsize, country=country),
            timeout=12,
        )
    except (asyncio.TimeoutError, Exception):
        reference = None
    rows: List[Dict[str, Any]] = []
    total = 0
    used: List[str] = []
    if reference:
        for raw in reference.get("rows", []):
            if not isinstance(raw, dict):
                continue
            row = _normalize_td_row(raw, forced_category=category)
            if row:
                rows.append(row)
        total = max(len(rows), int(reference.get("count") or len(rows)))
        used.append("twelvedata")
    elif kind in ("stocks", "etf"):
        # Twelve Data reference calls are credit-limited; Polygon's US
        # listed-ticker reference keeps stocks/ETFs browsable when spent.
        try:
            fallback = await asyncio.wait_for(providers.polygon_reference(kind, limit=outputsize), timeout=12)
        except (asyncio.TimeoutError, Exception):
            fallback = None
        for raw in fallback or []:
            row = _normalize_polygon_row(raw)
            if row and row["category"] == kind:
                rows.append(row)
        if rows:
            total = len(rows)
            used.append("polygon")
    elif kind in ("forex", "crypto"):
        # Twelve Data reference calls are credit-limited; Finnhub's public
        # symbol lists keep the category tabs useful when that budget is spent.
        try:
            fallback = await asyncio.wait_for(providers.finnhub_reference(kind), timeout=12)
        except (asyncio.TimeoutError, Exception):
            fallback = None
        for raw in (fallback or [])[:outputsize]:
            sym = str(raw.get("displaySymbol") or raw.get("symbol") or "").strip().upper()
            name = str(raw.get("description") or sym)
            if kind == "crypto":
                base = sym.split("/")[0]
                if "/" not in sym or base in _METAL_BASES:
                    continue
                row = _search_row(_remember_symbol(sym, name, "crypto", "FINNHUB", sym.split("/")[-1]))
            else:
                raw_sym = sym.replace("/", "")
                if len(raw_sym) != 6 or not raw_sym.isalpha():
                    continue
                row = _search_row(_remember_symbol(raw_sym, name, "forex", "FINNHUB", raw_sym[3:]))
            if row:
                rows.append(row)
        if rows:
            total = len(rows)
            used.append("finnhub")
    if not rows:
        return {"rows": [], "total": 0, "sources": []}
    merged = _merge_rows(rows)
    payload = {"rows": merged, "total": max(len(merged), total), "sources": used}
    _cache_set(key, payload, 1800.0)
    return payload


def _alnum(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def _row_matches(row: Dict[str, Any], q: str) -> bool:
    query = _alnum(q)
    if not query:
        return True
    return query in _alnum(row["symbol"]) or query in _alnum(row["name"])


def _merge_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sym = row["symbol"]
        current = merged.get(sym)
        if current is None:
            merged[sym] = dict(row)
            continue
        if not current.get("exchange") and row.get("exchange"):
            current["exchange"] = row["exchange"]
        if not current.get("currency") and row.get("currency"):
            current["currency"] = row["currency"]
        if row["name"] != sym and (
            current["name"] == sym or len(row["name"]) > len(current["name"])
        ):
            current["name"] = row["name"]
        if current.get("category") in ("stocks", "etf") and row.get("category") in ("stocks", "etf"):
            current["category"] = row["category"]
    return list(merged.values())


def _search_score(row: Dict[str, Any], q: str) -> int:
    query = _alnum(q)
    sym = _alnum(row["symbol"])
    name = _alnum(row["name"])
    base = _alnum(re.split(r"[./=]", row["symbol"].upper())[0])
    if name == query or sym == query:
        score = 0
    elif base == query:
        score = 1
    elif name.startswith(query):
        score = 2
    elif sym.startswith(query):
        score = 3
    elif query in sym:
        score = 4
    elif query in name:
        score = 5
    else:
        score = 9
    # Curated/popular instruments (NVDA, AAPL, BTC/USDT ...) should outrank
    # obscure foreign listings when several names contain the query.
    if sym in _CATEGORY_BY_SYMBOL:
        score = max(0, score - 2)
    return score


async def search_symbols(q: str = "", category: str = "all", limit: int = 200) -> Dict[str, Any]:
    """Search the curated catalog plus live global provider search/reference lists."""
    category = category if category in ("all", *CATALOG_GROUPS) else "all"
    query = (q or "").strip()[:80]
    q_upper = query.upper()
    cap = max(1, min(int(limit), 1000))
    cache_key = f"search:{category}:{q_upper}:{cap}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    local = get_catalog()["symbols"]
    rows: List[Dict[str, Any]] = []
    sources: List[str] = ["catalog"]
    total_available = 0

    for row in local:
        if category != "all" and row["category"] != category:
            continue
        if q_upper and not _row_matches(row, q_upper):
            continue
        rows.append(dict(row, exchange=""))

    if not query:
        if category != "all":
            category_payload = await _category_symbols(category)
            rows.extend(category_payload["rows"])
            sources.extend(category_payload["sources"])
            total_available = int(category_payload["total"])
    elif len(query) >= 2:
        remote_rows, used = await _remote_symbol_search(query, limit=20)
        rows.extend(remote_rows)
        sources.extend(used)
        # Currency/crypto pairs are named rather than ticker-like, so a
        # category-specific query may need the reference list to match by name.
        if category in ("forex", "crypto"):
            cached = _cache_get(f"symbols:{category}")
            if cached is None and key_pool.has_keys("TWELVEDATA_API_KEY"):
                cached = await _category_symbols(category)
            if cached:
                sources.extend(cached.get("sources", []))
                rows.extend(r for r in cached.get("rows", []) if _row_matches(r, q_upper))
        # If the user already browsed a category, search that cached slice too.
        for cid in CATALOG_GROUPS:
            if category != "all" and cid != category:
                continue
            cached = _cache_get(f"symbols:{cid}")
            if cached:
                rows.extend(r for r in cached.get("rows", []) if _row_matches(r, q_upper))

    merged = _merge_rows(rows)
    curated = set(_CATEGORY_BY_SYMBOL)
    if q_upper:
        # Popular curated instruments first, then exact/prefix/name relevance.
        merged.sort(key=lambda r: (
            0 if r["symbol"] in curated else 1,
            _search_score(r, q_upper),
            r["symbol"],
        ))
    else:
        # Keep curated symbols first, then the provider list order.
        merged.sort(key=lambda r: (0 if r["symbol"] in curated else 1, r["symbol"]))
    total = max(len(merged), total_available)
    payload = {
        "query": query,
        "category": category,
        "results": merged[:cap],
        "total": total,
        "sources": list(dict.fromkeys(sources)),
        "catalog_total": len(local),
    }
    _cache_set(cache_key, payload, 300.0)
    return payload


# --------------------------------------------------------------------------- #
# Yahoo Finance parsing
# --------------------------------------------------------------------------- #
def parse_yahoo_chart(payload: Any) -> Optional[Tuple[List[Dict[str, Any]], Dict[str, Any]]]:
    """Normalize a Yahoo ``/v8/finance/chart`` payload into sorted unix-ts bars."""
    if not isinstance(payload, dict):
        return None
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        return None
    results = chart.get("result")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return None
    result = results[0]
    ts = result.get("timestamp") or []
    indicators = result.get("indicators") or {}
    quotes = indicators.get("quote") or []
    if not isinstance(ts, list) or not ts or not isinstance(quotes, list) or not quotes:
        return None
    q = quotes[0]
    if not isinstance(q, dict):
        return None
    opens = q.get("open") or []
    highs = q.get("high") or []
    lows = q.get("low") or []
    closes = q.get("close") or []
    vols = q.get("volume") or []
    n = min(len(ts), len(opens), len(highs), len(lows), len(closes))
    by_time: Dict[int, Dict[str, Any]] = {}
    for i in range(n):
        t, o, h, l, c = ts[i], opens[i], highs[i], lows[i], closes[i]
        if t is None or o is None or h is None or l is None or c is None:
            continue
        try:
            t_i, o_f, h_f, l_f, c_f = int(t), float(o), float(h), float(l), float(c)
            v_f = float(vols[i]) if i < len(vols) and vols[i] is not None else 0.0
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (o_f, h_f, l_f, c_f, v_f)):
            continue
        if o_f <= 0 or c_f <= 0:
            continue
        # Guard against occasional vendor glitches where high/low are inconsistent.
        h_f = max(h_f, o_f, l_f, c_f)
        l_f = min(l_f, o_f, h_f, c_f)
        by_time[t_i] = {
            "time": t_i, "open": o_f, "high": h_f, "low": l_f, "close": c_f,
            "volume": max(v_f, 0.0),
        }
    if not by_time:
        return None
    bars = [by_time[k] for k in sorted(by_time)]
    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    return bars, meta


_YAHOO_INTRADAY_SECONDS: Dict[str, int] = {
    "1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800,
    "60m": 3600, "90m": 5400, "1h": 3600,
}


def _normalize_yahoo_intraday_tail(
    bars: List[Dict[str, Any]],
    meta: Dict[str, Any],
    yahoo_interval: str,
) -> List[Dict[str, Any]]:
    """Merge Yahoo's trailing quote-only bar into the regular candle series.

    Yahoo appends a zero-volume snapshot bar stamped at ``regularMarketTime``
    (for example 05:43:36) after the real 05:00 hourly candle.  Left as-is it
    looks like an extra candle at an arbitrary minute, shifts the time axis and
    breaks tick-overlay bucket math.  Merge it into the candle whose interval
    it belongs to (or re-stamp it to the next grid boundary when it genuinely
    starts a new bucket).
    """
    secs = _YAHOO_INTRADAY_SECONDS.get(str(yahoo_interval or "").strip().lower())
    if not secs or len(bars) < 2 or not isinstance(meta, dict):
        return bars
    try:
        meta_ts = int(meta.get("regularMarketTime"))
        prev = bars[-2]
        last = bars[-1]
        prev_ts = int(prev["time"])
        last_ts = int(last["time"])
        o, h, l, c = (float(last[k]) for k in ("open", "high", "low", "close"))
        vol = float(last.get("volume") or 0.0)
    except (KeyError, TypeError, ValueError):
        return bars
    if last_ts <= prev_ts or abs(last_ts - meta_ts) > 5 or vol > 0:
        return bars
    eps = max(1e-9, abs(c) * 1e-9)
    flat = max(abs(o - c), abs(h - c), abs(l - c)) <= eps
    price_match = False
    try:
        meta_price = float(meta.get("regularMarketPrice"))
        price_match = math.isfinite(meta_price) and abs(c - meta_price) <= max(
            1e-9, abs(meta_price) * 1e-6
        )
    except (TypeError, ValueError):
        pass
    if not flat and not price_match:
        return bars
    prev_close = float(prev["close"])
    if last_ts - prev_ts < secs:
        merged = dict(prev)
        merged["high"] = max(float(prev["high"]), h, o, c)
        merged["low"] = min(float(prev["low"]), l, o, c)
        merged["close"] = c
        merged["volume"] = max(0.0, float(prev.get("volume") or 0.0)) + max(0.0, vol)
        return [*bars[:-2], merged]
    # The snapshot is the first print of a new interval: keep it, but snap its
    # timestamp to the cadence established by the previous regular bar.
    bucket = prev_ts + ((last_ts - prev_ts) // secs) * secs
    snapped = dict(last)
    snapped["time"] = int(bucket)
    return [*bars[:-1], snapped]


_ET = ZoneInfo("America/New_York")
_US_SESSION_INDEX_SYMBOLS = frozenset({
    "^GSPC", "^IXIC", "^DJI", "^RUT", "^NDX", "^MID", "^DJT", "^SOX",
    "^VIX", "^TNX",
})


def _is_us_session_asset(info: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(info, dict):
        return False
    ac = str(info.get("asset_class") or "").strip().lower()
    sym = str(info.get("symbol") or "").strip().upper()
    if ac == "index":
        return sym in _US_SESSION_INDEX_SYMBOLS
    return ac in ("stock", "etf")


def _bars_look_regular_us_session(
    bars: List[Dict[str, Any]], info: Optional[Dict[str, Any]]
) -> bool:
    """Whether >=75% of raw bars fall on weekday 09:30-16:00 ET.

    Only then should resampling anchor to the 09:30 ET session open; UTC/global
    series (and delayed fixtures outside NYSE hours) keep UTC-aligned buckets.
    """
    if not _is_us_session_asset(info):
        return False
    total = 0
    in_session = 0
    for bar in bars or []:
        t = bar.get("time") if isinstance(bar, dict) else None
        if not isinstance(t, (int, float)):
            continue
        total += 1
        dt = datetime.fromtimestamp(int(t), tz=_ET)
        secs = dt.hour * 3600 + dt.minute * 60 + dt.second
        if dt.weekday() < 5 and (9 * 3600 + 30 * 60) <= secs <= 16 * 3600:
            in_session += 1
    return total > 0 and (in_session / total) >= 0.75


def _us_session_anchor_ts(t: int) -> int:
    dt = datetime.fromtimestamp(int(t), tz=_ET)
    return int(datetime(dt.year, dt.month, dt.day, 9, 30, tzinfo=_ET).timestamp())


def resample_bars(
    bars: List[Dict[str, Any]],
    period_seconds: int,
    anchor_fn: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Aggregate unix-ts bars into fixed buckets.

    With ``anchor_fn`` buckets start at the anchor returned for each bar
    (e.g. 09:30 ET for US equities); otherwise buckets are UTC-aligned.
    """
    buckets: Dict[int, Dict[str, Any]] = {}
    for b in bars:
        t = int(b["time"])
        anchor = anchor_fn(t) if anchor_fn is not None else None
        if anchor is None:
            bucket = t - (t % period_seconds)
        else:
            anchor = int(anchor)
            bucket = anchor + ((t - anchor) // period_seconds) * period_seconds
        cur = buckets.get(bucket)
        if cur is None:
            buckets[bucket] = {
                "time": bucket, "open": b["open"], "high": b["high"],
                "low": b["low"], "close": b["close"], "volume": b["volume"],
            }
        else:
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] += b["volume"]
    return [buckets[k] for k in sorted(buckets)]


def resample_session_bars(
    bars: List[Dict[str, Any]],
    period_seconds: int,
    info: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Resample with a 09:30 ET anchor when the input is US-session-shaped."""
    anchor_fn = (
        _us_session_anchor_ts
        if _bars_look_regular_us_session(bars, info)
        else None
    )
    return resample_bars(bars, period_seconds, anchor_fn=anchor_fn)


def _shape_bars(
    bars: List[Dict[str, Any]],
    interval: str,
    spec: Dict[str, Any],
    info: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Convert unix-ts bars to the wire format for ``interval``."""
    out = bars
    factor = spec.get("resample")
    if factor:
        if interval in ("4h", "45m") and _is_spot_gold(info):
            anchor_fn = _spot_gold_resample_anchor
        else:
            anchor_fn = (
                _us_session_anchor_ts
                if _bars_look_regular_us_session(out, info)
                else None
            )
        out = resample_bars(out, int(spec["seconds"]), anchor_fn=anchor_fn)
    if interval in DAILY_INTERVALS:
        by_date: Dict[str, Dict[str, Any]] = {}
        for b in out:
            d = datetime.fromtimestamp(int(b["time"]), tz=timezone.utc).strftime("%Y-%m-%d")
            by_date[d] = {**b, "time": d}
        return [by_date[k] for k in sorted(by_date)]
    return [dict(b) for b in out]


# Upstream connections are shared per event loop. Opening a new httpx client
# (fresh TLS handshake) for every Yahoo request made concurrent fetches 5-10x
# slower (~5s each vs ~0.8s on a reused keep-alive connection), and creating a
# new ccxt exchange per call reloaded Binance markets every time.
_YAHOO_CLIENT: Any = None
_YAHOO_CLIENT_LOOP: Any = None
_CCXT_EXCHANGES: Dict[str, Any] = {}
_CCXT_EXCHANGE_LOOP: Any = None
# Per-exchange locks so concurrent callers never await ccxt's shared
# ``markets_loading`` future directly (see _ensure_ccxt_markets).
_CCXT_LOCKS: Dict[str, asyncio.Lock] = {}
# Exchange that produced the most recent successful CCXT fetch (badge honesty).
_LAST_CCXT_EXCHANGE: Optional[str] = None

# Global crypto coverage: try major spot venues in order until one answers.
# Keys are CCXT exchange ids, values are the label surfaced in the UI badge.
CCXT_EXCHANGES: Tuple[Tuple[str, str], ...] = (
    ("binance", "BINANCE"),
    ("kraken", "KRAKEN"),
    ("coinbase", "COINBASE"),
    ("bybit", "BYBIT"),
    ("okx", "OKX"),
    ("kucoin", "KUCOIN"),
)

# Sources whose bars are genuine upstream data (everything else is simulated).
LIVE_SOURCES = frozenset({
    "yahoo", "ccxt", "polygon", "twelvedata", "alpaca", "tiingo", "alphavantage", "openbb",
})


def _reset_shared_clients() -> None:
    global _YAHOO_CLIENT, _YAHOO_CLIENT_LOOP, _CCXT_EXCHANGES, _CCXT_EXCHANGE_LOOP
    global _CCXT_LOCKS, _LAST_CCXT_EXCHANGE
    global _PROVIDER_GATES, _PROVIDER_GATES_LOOP
    _YAHOO_CLIENT = None
    _YAHOO_CLIENT_LOOP = None
    _CCXT_EXCHANGES = {}
    _CCXT_EXCHANGE_LOOP = None
    _CCXT_LOCKS = {}
    _LAST_CCXT_EXCHANGE = None
    _PROVIDER_GATES = {}
    _PROVIDER_GATES_LOOP = None


def _get_yahoo_client() -> Any:  # pragma: no cover - network dependent
    import httpx

    global _YAHOO_CLIENT, _YAHOO_CLIENT_LOOP
    loop = asyncio.get_running_loop()
    client = _YAHOO_CLIENT
    if client is None or _YAHOO_CLIENT_LOOP is not loop or client.is_closed:
        client = httpx.AsyncClient(
            timeout=settings.DATA_TIMEOUT_SECONDS,
            follow_redirects=False,
            verify=providers.shared_ssl_context(),
            limits=httpx.Limits(
                max_connections=24, max_keepalive_connections=16, keepalive_expiry=30.0
            ),
            headers={"User-Agent": YAHOO_USER_AGENT, "Accept": "application/json"},
        )
        _YAHOO_CLIENT = client
        _YAHOO_CLIENT_LOOP = loop
    return client


def _get_ccxt_exchange(exchange_id: str = "binance") -> Any:  # pragma: no cover - network dependent
    import ccxt.async_support as ccxt

    global _CCXT_EXCHANGES, _CCXT_EXCHANGE_LOOP, _CCXT_LOCKS
    loop = asyncio.get_running_loop()
    if _CCXT_EXCHANGE_LOOP is not loop:
        # ccxt clients bind to the loop that created them.
        _CCXT_EXCHANGES = {}
        _CCXT_LOCKS = {}
        _CCXT_EXCHANGE_LOOP = loop
    ex = _CCXT_EXCHANGES.get(exchange_id)
    if ex is None:
        factory = getattr(ccxt, exchange_id, None)
        if factory is None:  # pragma: no cover - unknown exchange id
            return None
        ex = factory({
            "enableRateLimit": True,
            "timeout": int(settings.DATA_TIMEOUT_SECONDS * 1000),
            # Only the spot market table is needed for crypto pairs; ccxt's
            # default also fetches linear + inverse futures exchangeInfo on the
            # first call (3x exchanges requests / payload and latency).
            "options": {"fetchMarkets": {"types": ["spot"]}},
        })
        _CCXT_EXCHANGES[exchange_id] = ex
    return ex


async def _ensure_ccxt_markets(
    exchange_id: str, ex: Any, symbol: Optional[str] = None
) -> None:
    """Load an exchange's markets once, under a per-exchange lock.

    ccxt shares a single ``markets_loading`` future between concurrent callers.
    If one quote times out while awaiting it, cancelling that waiter cancels
    the shared future too, raising ``CancelledError`` inside every other quote
    awaiting the same load (which used to surface as a 500 on the batch
    endpoint). Waiting callers queue on this lock instead of on ccxt's shared
    task, so a timeout only affects its own symbol; the next caller retries.

    Binance is asked only for the curated crypto pairs (plus any extra requested
    symbol) via its server-side ``symbols`` filter. Loading all ~3,800 spot
    markets parsed megabytes of JSON and ran ccxt's ``set_markets`` on the
    event loop, freezing every concurrent quote/screener request and health
    probe for seconds during cold start.
    """
    markets = getattr(ex, "markets", None) or {}
    if not hasattr(ex, "load_markets"):
        return
    if markets and (not symbol or symbol in markets):
        return
    lock = _CCXT_LOCKS.get(exchange_id)
    if lock is None:
        lock = asyncio.Lock()
        _CCXT_LOCKS[exchange_id] = lock
    async with lock:
        markets = getattr(ex, "markets", None) or {}
        if markets and (not symbol or symbol in markets):
            return
        if getattr(ex, "id", None) == "binance":
            wanted = {s for s, _ in CATALOG_GROUPS["crypto"]}
            if symbol:
                wanted.add(symbol)
            if markets:
                wanted.update(markets.keys())
            ids = sorted({
                str(s).replace("/", "").upper()
                for s in wanted
                if "/" in str(s)
            })
            params = {"symbols": json.dumps(ids, separators=(",", ":"))}
            if markets:
                await ex.load_markets(reload=True, params=params)
            else:
                await ex.load_markets(params=params)
        else:
            await ex.load_markets()


def preload_chart_clients() -> None:  # pragma: no cover - optional dependency
    """Import the optional ccxt package during startup, before serving.

    Importing ccxt is CPU-heavy (~1.5-4 s in this environment). Doing it in a
    background thread while requests are being served contends for the GIL and
    can stall the event loop (and supervisor health probes) for seconds, so it
    runs synchronously while the app is still starting instead.
    """
    if not settings.ENABLE_LIVE_DATA or not CCXT_EXCHANGES:
        return
    try:
        import importlib

        importlib.import_module("ccxt.async_support")
    except Exception as exc:  # pragma: no cover - optional dependency
        logger.debug("CCXT import preload skipped: %s", mask_secret(str(exc)))


async def warm_chart_clients() -> None:  # pragma: no cover - network dependent
    """Preload the keyless crypto fallback in the background after startup.

    The first CCXT call otherwise pays Binance's spot market metadata load
    inside the first crypto quote/chart request. Only the curated pairs are
    fetched, and parsing them is tiny, so the warm-up doesn't stall the loop.
    """
    if not settings.ENABLE_LIVE_DATA or not CCXT_EXCHANGES:
        return
    try:
        import importlib

        await asyncio.to_thread(importlib.import_module, "ccxt.async_support")
    except Exception as exc:  # pragma: no cover - optional dependency
        logger.debug("CCXT import warm-up skipped: %s", mask_secret(str(exc)))
        return
    exchange_id, label = CCXT_EXCHANGES[0]
    try:
        ex = _get_ccxt_exchange(exchange_id)
        if ex is None:
            return
        await asyncio.wait_for(_ensure_ccxt_markets(exchange_id, ex), timeout=30.0)
        logger.info("CCXT %s markets warmed (%d markets)", label, len(getattr(ex, "markets", None) or {}))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("CCXT market warm-up skipped: %s", mask_secret(str(exc)))


async def close_chart_clients() -> None:
    """Close shared upstream clients (called on API shutdown)."""
    client = _YAHOO_CLIENT
    exchanges = list(_CCXT_EXCHANGES.values())
    _reset_shared_clients()
    if client is not None:
        try:
            await client.aclose()
        except Exception:  # pragma: no cover - best effort
            pass
    for ex in exchanges:
        try:
            await ex.close()
        except Exception:  # pragma: no cover - best effort
            pass


async def _fetch_yahoo_raw(
    yahoo_symbol: str, yahoo_interval: str, range_: str
) -> Optional[Tuple[List[Dict[str, Any]], Dict[str, Any]]]:
    if not settings.ENABLE_LIVE_DATA:
        return None
    try:
        import httpx  # noqa: F401  (core dependency; imported for clarity)
    except Exception:  # pragma: no cover - httpx is a core dependency
        return None
    url = f"{YAHOO_CHART_BASE}/{quote(yahoo_symbol, safe='')}"
    params = {
        "interval": yahoo_interval,
        "range": range_,
        "includePrePost": "false",
        "events": "div,splits",
    }
    try:
        client = _get_yahoo_client()
        resp = await client.get(url, params=params)
        if resp.status_code != 200:
            logger.debug("Yahoo chart %s returned HTTP %s", yahoo_symbol, resp.status_code)
            return None
        payload = resp.json()
    except Exception as exc:  # pragma: no cover - network dependent
        logger.debug("Yahoo chart fetch failed for %s: %s", yahoo_symbol, mask_secret(str(exc)))
        return None
    parsed = parse_yahoo_chart(payload)
    if parsed is None:
        return None
    bars, meta = parsed
    return _normalize_yahoo_intraday_tail(bars, meta, yahoo_interval), meta


async def _ccxt_chart(
    symbol: str, interval: str, max_bars: int = 1000, prefer_exchange: Optional[str] = None
) -> Optional[List[Dict[str, Any]]]:
    global _LAST_CCXT_EXCHANGE
    if not settings.ENABLE_LIVE_DATA:
        return None
    sym = symbol.upper().replace("-", "/")
    if "/" not in sym:
        for suffix in ("USDT", "USDC", "USD"):
            if sym.endswith(suffix) and len(sym) > len(suffix):
                sym = f"{sym[: -len(suffix)]}/USDT"
                break
        else:
            sym = f"{sym}/USDT"
    # Exchanges do not offer a native 45-minute timeframe: fetch 15m candles
    # and aggregate them 3-at-a-time into 45m bars below.
    fetch_interval = "15m" if interval == "45m" else interval
    tf = fetch_interval if fetch_interval in ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w", "1M") else "1d"
    target = max(1, min(int(max_bars or 1000), MAX_CHART_BARS))
    tf_ms = int(CHART_INTERVALS.get(fetch_interval, CHART_INTERVALS["1d"])["seconds"]) * 1000
    exchanges = list(CCXT_EXCHANGES)
    if prefer_exchange:
        wanted = str(prefer_exchange).strip().lower()
        # Try the requested venue first; other exchanges remain as a fallback
        # so a single venue outage still yields a chart.
        exchanges.sort(key=lambda item: 0 if item[0] == wanted else 1)
    for exchange_id, label in exchanges:
        try:  # pragma: no cover - network dependent
            ex = _get_ccxt_exchange(exchange_id)
            if ex is None:
                continue
            await _ensure_ccxt_markets(exchange_id, ex, symbol=sym)
            if target <= 1000:
                rows = await ex.fetch_ohlcv(sym, timeframe=tf, limit=max(2, min(1000, target)))
            else:
                # Most exchanges cap one OHLCV request at 1000 candles. Walk
                # forward from roughly `target` bars ago until we reach now,
                # so daily crypto charts can expose multi-year history too.
                now_ms = int(time.time() * 1000)
                since = now_ms - int(target * tf_ms * 1.15)
                by_time: Dict[int, list] = {}
                for _page in range(6):
                    page_rows = await ex.fetch_ohlcv(sym, timeframe=tf, since=since, limit=1000)
                    if not page_rows:
                        break
                    added = 0
                    last_ms = since
                    for r in page_rows:
                        if not r or len(r) < 5 or r[1] is None:
                            continue
                        stamp = int(r[0])
                        last_ms = max(last_ms, stamp)
                        if stamp not in by_time:
                            by_time[stamp] = r
                            added += 1
                    if added == 0:
                        break
                    if last_ms >= now_ms - tf_ms * 2:
                        break
                    next_since = last_ms + tf_ms
                    if next_since <= since:
                        break
                    since = next_since
                rows = [by_time[k] for k in sorted(by_time)] if by_time else []
            bars: List[Dict[str, Any]] = []
            for r in rows or []:
                if not r or len(r) < 5 or r[1] is None:
                    continue
                bars.append({
                    "time": int(r[0] // 1000), "open": float(r[1]), "high": float(r[2]),
                    "low": float(r[3]), "close": float(r[4]), "volume": float(r[5] or 0.0),
                })
            if bars and interval == "45m":
                bars = resample_bars(bars, int(CHART_INTERVALS["45m"]["seconds"]))
            if bars:
                _LAST_CCXT_EXCHANGE = label
                return bars
        except asyncio.CancelledError:
            # A genuine cancellation (request timeout/disconnect) must
            # propagate; a stray cancellation sourced from shared ccxt state
            # (current task not cancelling) should just fail this exchange.
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            logger.debug("CCXT %s chart fetch internally cancelled for %s", exchange_id, symbol)
            continue
        except Exception as exc:  # pragma: no cover - network dependent
            logger.debug("CCXT %s chart fetch failed for %s: %s", exchange_id, symbol, mask_secret(str(exc)))
            continue
    return None


def yahoo_allowed() -> bool:
    """Whether the unofficial Yahoo Finance endpoint may be called.

    ``DATA_FEED_POLICY=official`` excludes Yahoo (and OpenBB/yfinance in the
    trading engine) so only documented keyed APIs, direct exchange APIs (CCXT)
    and the deterministic simulator remain.
    """
    return settings.feed_policy != "official"


def _history_is_current(
    latest_ts: int, end, bar_seconds: int, *, reference_ts: Optional[int] = None
) -> bool:
    """Whether the newest bar is recent enough to be a live chart series.

    When ``reference_ts`` is supplied it is the session-aware timestamp the
    newest bar should be near (see ``live_feed.freshness_reference``): crypto
    uses now, US equities use now during the regular session and the latest
    trading-day close otherwise, FX/futures account for weekend/maintenance
    breaks. The tolerance is one bar plus a small grace window, so a 1-minute
    bar ten minutes old is always stale while a weekend's last Friday bar is
    still current.

    Without ``reference_ts`` the legacy end-of-day rule is retained for
    callers/tests that invoke this helper directly.
    """
    if reference_ts is not None:
        return live_feed.history_is_current(
            latest_ts, end, bar_seconds, reference_ts=reference_ts
        )
    end_ts = int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp()) + 86400
    if int(bar_seconds or 0) >= 86400:
        max_stale = 86400
    else:
        max_stale = max(int(2 * (bar_seconds or 0)), 600)
    return end_ts - latest_ts <= max_stale


def _bar_time_seconds(value: Any) -> Optional[int]:
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(
            datetime.strptime(str(value)[:10], "%Y-%m-%d")
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
    except (TypeError, ValueError):
        return None


def _series_bounds(bars: List[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    times = [t for t in (_bar_time_seconds(b.get("time")) for b in bars) if t is not None]
    if not times:
        return None
    return min(times), max(times)


def _intraday_cadence_ok(bars: List[Dict[str, Any]], step_seconds: int) -> bool:
    """Reject vendor slices that are not really intraday bars.

    Some free tiers answer an hourly FX request with a handful of bars days
    apart (or a single sample bar). Accepting that as the chart series produced
    huge gaps and near-empty charts. A genuine intraday series has a median
    spacing close to its own bar interval — weekends and session breaks are
    outliers, not the median.
    """
    if step_seconds <= 0:
        return True
    if len(bars) < 2:
        return False
    times = sorted(int(b["time"]) for b in bars)
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not gaps:
        return False
    gaps.sort()
    median = gaps[len(gaps) // 2]
    return median <= step_seconds * 3.5


def _covers_requested_history(earliest_ts: int, end, range_days: int) -> bool:
    """Whether a provider response spans most of the chart's requested window.

    Free vendor plans can cap history (Massive/Polygon's delayed tier returns
    only the last two years of daily aggregates, and its hourly first page can
    be a short paginated slice). A short or stale slice is still real data, but
    it should not stop the chain when the chart asked for a longer lookback and
    a later provider can supply it. The 10-year cap keeps monthly ``max``
    charts from requiring decades of coverage before the first provider is
    accepted.
    """
    target = min(int(range_days or 0), 3700)
    if target <= 0:
        return True
    cutoff = datetime(end.year, end.month, end.day, tzinfo=timezone.utc) - timedelta(
        days=int(target * 0.8)
    )
    return earliest_ts <= int(cutoff.timestamp())


# --------------------------------------------------------------------------- #
# Spot gold (XAUUSD): session-aware intraday/daily series from Twelve Data
# --------------------------------------------------------------------------- #
_SPOT_GOLD_TD_INTERVALS = frozenset({"1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d"})
_SPOT_GOLD_RAW_TTL: Dict[str, float] = {
    "1m": 20.0,
    "1h": 30.0,
    "5m": 45.0,
    "15m": 45.0,
    "30m": 45.0,
    "1d": 300.0,
}


def _is_spot_gold(info: Optional[Dict[str, Any]]) -> bool:
    """True for spot XAU/USD on FX feeds (never COMEX futures ``GC=F``)."""
    if not isinstance(info, dict):
        return False
    sym = str(info.get("symbol") or "").replace("/", "").replace("-", "").upper()
    ac = str(info.get("asset_class") or "").strip().lower()
    return ac == "forex" and sym == "XAUUSD"


def _spot_gold_session_key_open(ts: int) -> Optional[str]:
    """XAUUSD session key for ``ts``, or ``None`` while the market is closed.

    Spot-gold trading days follow the 17:00-17:00 ET session used by
    TradingView: trading day D opens at 18:00 ET on D-1 (after the 17:00-18:00
    ET maintenance break) and runs to 17:00 ET on D. The session key is the
    evening date D-1, which matches TradingView's daily-bar timestamp (17:00
    ET on D-1) and the wire date of our daily bars. The market is closed on
    weekends and on FX full-day holidays (New Year's Day, Good Friday,
    Christmas Day), so no session opens on the eve of a holiday.
    """
    dt = datetime.fromtimestamp(int(ts), tz=_ET)
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    if 17 * 3600 <= secs < 18 * 3600:
        return None
    trading_day = (dt + timedelta(hours=6)).date()
    if not live_feed.is_fx_trading_day(trading_day):
        return None
    return (trading_day - timedelta(days=1)).isoformat()


def _spot_gold_session_open_ts(key: Any) -> Optional[int]:
    """Epoch seconds for 18:00 ET on a session-key date."""
    try:
        d = date.fromisoformat(str(key)[:10])
    except ValueError:
        return None
    return int(datetime(d.year, d.month, d.day, 18, 0, tzinfo=_ET).timestamp())


def _spot_gold_session_anchor_ts(key: Any) -> Optional[int]:
    """Epoch seconds for 17:00 ET on a session-key date (TV 1700-1700 start)."""
    try:
        d = date.fromisoformat(str(key)[:10])
    except ValueError:
        return None
    return int(datetime(d.year, d.month, d.day, 17, 0, tzinfo=_ET).timestamp())


def _bar_day_key(value: Any) -> Optional[str]:
    """Date key of a daily bar (ISO string prefix or UTC calendar date)."""
    if isinstance(value, str):
        text = value.strip()
        return text[:10] if len(text) >= 10 else None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(int(value), tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _canonical_td_raw_rows(rows: Any, interval: str) -> Optional[List[Dict[str, Any]]]:
    """Validate/normalise raw Twelve Data rows before caching or shaping."""
    if not isinstance(rows, list) or not rows:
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
        if o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
            continue
        entry: Dict[str, Any] = {
            "ts": ts,
            "open": o,
            "high": max(h, o, l, c),
            "low": min(l, o, h, c),
            "close": c,
            "volume": v,
        }
        if interval == "1d":
            d = str(row.get("date") or "")[:10]
            if not d:
                d = datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
            entry["date"] = d
        by_ts[ts] = entry
    if len(by_ts) < 2:
        return None
    out = [by_ts[k] for k in sorted(by_ts)]
    if interval == "1d":
        dates: List[date] = []
        for b in out:
            try:
                dates.append(datetime.strptime(b["date"], "%Y-%m-%d").date())
            except (TypeError, ValueError):
                return None
        if any(b <= a for a, b in zip(dates, dates[1:])):
            return None
        gaps = sorted((b - a).days for a, b in zip(dates, dates[1:]))
        if not gaps or gaps[len(gaps) // 2] > 7:
            return None
        return out
    step = int(CHART_INTERVALS[interval]["seconds"])
    if not _intraday_cadence_ok([{"time": b["ts"]} for b in out], step):
        return None
    return out


async def _fetch_raw_td_spot_gold(
    symbol: str, interval: str, *, allow_fetch: bool = True
) -> Optional[List[Dict[str, Any]]]:
    """Fetch (unbounded 5000 rows) and cache a validated raw Twelve Data series."""
    key = f"raw:td:xau:{symbol}:{interval}"
    cached = _cache_get(key)
    if isinstance(cached, list) and cached:
        return cached
    if not allow_fetch:
        return None
    try:
        rows = await providers.twelvedata_ohlcv(symbol, interval, asset_class="forex")
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    canonical = _canonical_td_raw_rows(rows, interval)
    if not canonical:
        return None
    _cache_set(key, canonical, _SPOT_GOLD_RAW_TTL.get(interval, 45.0))
    return canonical


def _spot_gold_aligned_1m(raw_1m: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Twelve Data 1m bars re-stamped to bar-open time (ts - 60s) minus break.

    Rows stamped while the market is closed (weekend, Friday evening,
    Mon-Thu maintenance break) are dropped, matching the spot-gold session
    schedule TradingView uses. The aligned 18:00 bucket (raw 18:01) is also
    dropped: the reopen minute is the last break print and showed a recurring
    price spike; the bucket is rebuilt from the kept 18:01+ minutes.
    """
    out: List[Dict[str, Any]] = []
    for r in raw_1m:
        t = int(r["ts"]) - 60
        if _spot_gold_session_key_open(t) is None:
            continue
        dt = datetime.fromtimestamp(t, tz=_ET)
        mins = dt.hour * 60 + dt.minute
        if 17 * 60 <= mins < 18 * 60 + 1:
            continue
        out.append({
            "time": t,
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
            "volume": float(r.get("volume") or 0.0),
        })
    out.sort(key=lambda b: b["time"])
    return out


def _spot_gold_native_intraday(
    raw_rows: List[Dict[str, Any]], bucket_seconds: int = 60
) -> List[Dict[str, Any]]:
    """Native TD intraday bars restricted to open-market session bars.

    ``_spot_gold_session_key_open`` drops the Mon-Thu 17:00-17:59 maintenance
    hour, Friday >=17:00 and the weekend; the 18:00 reopen bars are real and
    kept (verified against TradingView 5m/15m/1h bars, which include them).
    """
    out: List[Dict[str, Any]] = []
    for r in raw_rows:
        t = int(r["ts"])
        if _spot_gold_session_key_open(t) is None:
            continue
        out.append({
            "time": t,
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
            "volume": float(r.get("volume") or 0.0),
        })
    out.sort(key=lambda b: b["time"])
    return out


def _spot_gold_resample_anchor(ts: int) -> Optional[int]:
    """17:00 ET session-boundary anchor for spot-gold 4h/45m resampling.

    TradingView aligns OANDA:XAUUSD 240m candles to its 17:00 ET session
    boundary (17:00, 21:00, 01:00, 05:00, 09:00, 13:00 ET) and its 45m
    candles likewise to 17:00 ET (17:00, 17:45, 18:30, ... ET). The 17:00
    bucket is empty during the 17:00-18:00 ET break (resample_bars skips
    empty buckets) and the first bucket carries only the open hours from
    18:00 ET, matching TradingView exactly.
    """
    t = int(ts)
    dt = datetime.fromtimestamp(t, tz=_ET)
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    if 17 * 3600 <= secs < 18 * 3600:
        # A bar stamped inside the 17:00-18:00 ET break belongs to the
        # session that opens at 18:00 ET the same date (its 4h bucket starts
        # at 17:00 ET), provided the next trading day is a real session.
        d = dt.date()
        if live_feed.is_fx_trading_day(d + timedelta(days=1)):
            return int(datetime(d.year, d.month, d.day, 17, 0, tzinfo=_ET).timestamp())
        return None
    key = _spot_gold_session_key_open(t)
    if key is None:
        return None
    return _spot_gold_session_anchor_ts(key)


def _spot_gold_merge_intraday(
    native: List[Dict[str, Any]], aligned_1m: List[Dict[str, Any]], step: int
) -> List[Dict[str, Any]]:
    """Keep older native bars, append aligned-1m tail from the first tail bucket."""
    tail = resample_bars(aligned_1m, step)
    if not tail:
        return native
    first_tail = int(tail[0]["time"])
    older = [b for b in native if int(b["time"]) < first_tail]
    merged = older + tail
    merged.sort(key=lambda b: int(b["time"]))
    return merged


def _spot_gold_1h_sessions(raw_1h: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    sessions: Dict[str, Dict[str, Any]] = {}
    for r in raw_1h:
        t = int(r["ts"])
        key = _spot_gold_session_key_open(t)
        if key is None:
            continue
        if datetime.fromtimestamp(t, tz=_ET).hour == 18:
            continue
        cur = sessions.get(key)
        if cur is None:
            sessions[key] = {
                "open": float(r["open"]),
                "high": float(r["high"]),
                "low": float(r["low"]),
                "close": float(r["close"]),
                "volume": float(r.get("volume") or 0.0),
                "n": 1,
            }
        else:
            cur["high"] = max(cur["high"], float(r["high"]))
            cur["low"] = min(cur["low"], float(r["low"]))
            cur["close"] = float(r["close"])
            cur["volume"] += float(r.get("volume") or 0.0)
            cur["n"] += 1
    return sessions


def _spot_gold_1m_sessions(aligned_1m: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    sessions: Dict[str, Dict[str, Any]] = {}
    for b in aligned_1m:
        t = int(b["time"])
        dt = datetime.fromtimestamp(t, tz=_ET)
        key = (dt - timedelta(hours=18)).date().isoformat()
        cur = sessions.get(key)
        if cur is None:
            sessions[key] = {
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": float(b.get("volume") or 0.0),
                "n": 1,
                "first_secs": dt.hour * 3600 + dt.minute * 60 + dt.second,
            }
        else:
            cur["high"] = max(cur["high"], float(b["high"]))
            cur["low"] = min(cur["low"], float(b["low"]))
            cur["close"] = float(b["close"])
            cur["volume"] += float(b.get("volume") or 0.0)
            cur["n"] += 1
    return sessions


def _spot_gold_daily_eligible(
    key: str,
    sessions_1m: Dict[str, Dict[str, Any]],
    latest_1m_key: Optional[str],
) -> bool:
    src = sessions_1m.get(key)
    if not src:
        return False
    if int(src.get("n") or 0) >= 1300:
        return True
    if key == latest_1m_key:
        first_secs = int(src.get("first_secs") or 0)
        return 18 * 3600 <= first_secs <= 18 * 3600 + 15 * 60
    return False


def _spot_gold_hybrid_daily(
    raw_1h: List[Dict[str, Any]],
    raw_1m: Optional[List[Dict[str, Any]]],
    raw_1d: Optional[List[Dict[str, Any]]],
) -> Optional[List[Dict[str, Any]]]:
    """Session daily bars: native 1h base patched with aligned 1m, plus older 1d."""
    sessions_1h = _spot_gold_1h_sessions(raw_1h)
    if not sessions_1h:
        return None
    aligned = _spot_gold_aligned_1m(raw_1m) if raw_1m else []
    sessions_1m = _spot_gold_1m_sessions(aligned) if aligned else {}
    latest_1m_key = max(sessions_1m) if sessions_1m else None
    oldest_1h_key = min(sessions_1h)

    native_old: Dict[str, Dict[str, Any]] = {}
    if raw_1d:
        for r in raw_1d:
            d = str(r.get("date") or "")[:10]
            try:
                day = datetime.strptime(d, "%Y-%m-%d").date()
            except ValueError:
                continue
            if not live_feed.is_fx_trading_day(day):
                # Twelve Data's 24/7 feed emits flat/indicative rows on FX
                # holidays; they are not real spot-gold sessions.
                continue
            key = (day - timedelta(days=1)).isoformat()
            if key >= oldest_1h_key:
                continue
            open_ts = _spot_gold_session_open_ts(key)
            if open_ts is None:
                continue
            native_old[key] = {
                "ts": open_ts,
                "open": float(r["open"]),
                "high": float(r["high"]),
                "low": float(r["low"]),
                "close": float(r["close"]),
                "volume": float(r.get("volume") or 0.0),
            }

    keys = sorted(set(native_old) | set(sessions_1h))
    rows: List[Dict[str, Any]] = []
    prev_close: Optional[float] = None
    for key in keys:
        if key in sessions_1h:
            h = sessions_1h[key]
            open_ts = _spot_gold_session_open_ts(key)
            if open_ts is None:
                continue
            if _spot_gold_daily_eligible(key, sessions_1m, latest_1m_key):
                src = sessions_1m[key]
                o = float(src["open"])
                hh = float(src["high"])
                ll = float(src["low"])
                c = float(src["close"])
                vol = float(src.get("volume") or 0.0)
            else:
                hh = float(h["high"])
                ll = float(h["low"])
                # Unpatched sessions use the prior close for continuity, but
                # the 18:00 ET reopen hour is excluded from the 1h base (TD's
                # opening hour carries a break-price spike), so a gap can put
                # prev_close outside this session's range. Clamp it into
                # [low, high] so every OHLC bar stays internally consistent.
                o = (
                    min(max(float(prev_close), ll), hh)
                    if prev_close is not None
                    else float(h["open"])
                )
                c = float(h["close"])
                vol = float(h.get("volume") or 0.0)
            bar = {
                "ts": open_ts,
                "open": o,
                "high": hh,
                "low": ll,
                "close": c,
                "volume": vol,
            }
        else:
            bar = dict(native_old[key])
        rows.append(bar)
        prev_close = float(bar["close"])
    return rows or None


async def _spot_gold_td_chart(
    symbol: str, chart_interval: str, provider_interval: str, *, bounded: bool = False
) -> Optional[List[Dict[str, Any]]]:
    if chart_interval not in _SPOT_GOLD_TD_INTERVALS:
        return None
    if chart_interval == "1m":
        raw_1m = await _fetch_raw_td_spot_gold(symbol, "1m")
        if not raw_1m:
            return None
        aligned = _spot_gold_aligned_1m(raw_1m)
        return aligned or None
    if chart_interval in ("5m", "15m", "30m", "45m", "1h", "4h"):
        native_interval = {"45m": "15m", "4h": "1h"}.get(chart_interval, chart_interval)
        step = int(CHART_INTERVALS[provider_interval]["seconds"])
        raw_1m, native_raw = await asyncio.gather(
            _fetch_raw_td_spot_gold(symbol, "1m"),
            _fetch_raw_td_spot_gold(symbol, native_interval),
        )
        if not raw_1m:
            return None
        aligned = _spot_gold_aligned_1m(raw_1m)
        if not aligned:
            return None
        native = _spot_gold_native_intraday(native_raw, step) if native_raw else []
        merged = _spot_gold_merge_intraday(native, aligned, step)
        return merged or None
    if chart_interval == "1d":
        if bounded:
            raw_1m = await _fetch_raw_td_spot_gold(symbol, "1m", allow_fetch=False)
            raw_1h, raw_1d = await asyncio.gather(
                _fetch_raw_td_spot_gold(symbol, "1h"),
                _fetch_raw_td_spot_gold(symbol, "1d"),
            )
        else:
            raw_1m, raw_1h, raw_1d = await asyncio.gather(
                _fetch_raw_td_spot_gold(symbol, "1m"),
                _fetch_raw_td_spot_gold(symbol, "1h"),
                _fetch_raw_td_spot_gold(symbol, "1d"),
            )
        if not raw_1h:
            return None
        return _spot_gold_hybrid_daily(raw_1h, raw_1m, raw_1d)
    return None


async def _call_provider(
    pid: str,
    symbol: str,
    provider_interval: str,
    start_s: str,
    end_s: str,
    info: Dict[str, Any],
    *,
    bounded: bool = False,
    compact: bool = False,
    chart_interval: Optional[str] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Dispatch one keyed provider call (kept separate so it can be time-boxed).

    ``bounded`` forwards the quote/screener window to Twelve Data (which
    otherwise defaults to its 5000-row maximum); ``compact`` asks Alpha Vantage
    for its free 100-point window instead of ``outputsize=full``. Chart calls
    keep the previous full-history request shapes.
    """
    from app.services import providers

    if pid == "polygon":
        return await providers.polygon_ohlcv(symbol, start_s, end_s, provider_interval)
    if pid == "twelvedata":
        if chart_interval in _SPOT_GOLD_TD_INTERVALS and _is_spot_gold(info):
            special = await _spot_gold_td_chart(
                symbol, chart_interval, provider_interval, bounded=bounded
            )
            if special:
                return special
        if bounded:
            return await providers.twelvedata_ohlcv(
                symbol, provider_interval, asset_class=info["asset_class"], start=start_s, end=end_s
            )
        return await providers.twelvedata_ohlcv(symbol, provider_interval, asset_class=info["asset_class"])
    if pid == "alpaca":
        return await providers.alpaca_ohlcv(symbol, start_s, end_s, provider_interval)
    if pid == "tiingo":
        return await providers.tiingo_ohlcv(symbol, start_s, end_s)
    if pid == "alphavantage":
        if compact:
            return await providers.alpha_vantage_ohlcv(symbol, provider_interval, compact=True)
        return await providers.alpha_vantage_ohlcv(symbol, provider_interval)
    return None


class _ProviderGate:
    """Concurrency + token-bucket gate shared across all request paths."""

    __slots__ = ("sem", "rate", "capacity", "tokens", "updated", "lock")

    def __init__(self, max_inflight: int, rate: float = 0.0, capacity: float = 0.0):
        self.sem = asyncio.Semaphore(max(1, int(max_inflight)))
        self.rate = max(0.0, float(rate))
        self.capacity = max(0.0, float(capacity))
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self.lock = asyncio.Lock()

    @property
    def paced(self) -> bool:
        return self.rate > 0.0 and self.capacity > 0.0

    async def _take_token(self) -> None:
        while True:
            async with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                wait = (1.0 - self.tokens) / self.rate
            await asyncio.sleep(max(0.005, min(wait, 1.0)))

    async def __aenter__(self) -> "_ProviderGate":
        await self.sem.acquire()
        try:
            if self.paced:
                await self._take_token()
        except BaseException:
            self.sem.release()
            raise
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.sem.release()


def _get_provider_gate(pid: str) -> _ProviderGate:
    global _PROVIDER_GATES, _PROVIDER_GATES_LOOP
    loop = asyncio.get_running_loop()
    if _PROVIDER_GATES_LOOP is not loop:
        _PROVIDER_GATES = {}
        _PROVIDER_GATES_LOOP = loop
    gate = _PROVIDER_GATES.get(pid)
    if gate is None:
        rate, capacity = _PROVIDER_RATE.get(pid, (0.0, 0.0))
        gate = _ProviderGate(_PROVIDER_MAX_INFLIGHT.get(pid, 8), rate, capacity)
        _PROVIDER_GATES[pid] = gate
    return gate


class _ProviderGateTimeout(asyncio.TimeoutError):
    """The call expired while still queued for a provider slot.

    This is an internal scheduling timeout, not a vendor failure: the provider
    was never contacted, so it must not be cooled down or counted against it.
    """


async def _call_provider_guarded(
    pid: str,
    symbol: str,
    provider_interval: str,
    start_s: str,
    end_s: str,
    info: Dict[str, Any],
    *,
    bounded: bool = False,
    compact: bool = False,
    timeout: float,
    chart_interval: Optional[str] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Call a keyed provider behind its shared gate with a total deadline.

    ``timeout`` bounds the whole operation, including time spent waiting for a
    provider slot or pace token, so queued calls in a large batch cannot stack
    past the caller's tier deadline. A timeout that fires before the vendor is
    contacted raises ``_ProviderGateTimeout`` so callers can skip that provider
    quietly instead of putting a healthy vendor into the 60s cooldown. Once
    the call has started, normal provider timeouts count as failures.
    """
    gate = _get_provider_gate(pid)
    started = False

    async def _run() -> Optional[List[Dict[str, Any]]]:
        nonlocal started
        async with gate:
            started = True
            return await _call_provider(
                pid, symbol, provider_interval, start_s, end_s, info,
                bounded=bounded, compact=compact, chart_interval=chart_interval,
            )

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except asyncio.TimeoutError:
        if not started:
            raise _ProviderGateTimeout(f"provider {pid} gate wait exceeded {timeout:.2f}s")
        raise


async def _provider_chart(
    symbol: str,
    interval: str,
    require_full_history: bool = True,
    *,
    lookback_days: Optional[int] = None,
    short_circuit: bool = False,
    short_circuit_min_bars: int = 2,
) -> Tuple[Optional[List[Dict[str, Any]]], str, Dict[str, Any]]:
    """Try operator-configured keyed providers, in priority order.

    Only providers whose credentials are present, that are not cooling down or
    rate-limited, and that can actually serve the instrument's asset class are
    contacted. For charts (the default), every eligible provider is queried
    concurrently and the best series wins: a current provider whose bars cover
    the requested lookback, then a real-time feed over a delayed one, then the
    freshest and longest history. A truncated or stale response is held as a
    fallback while later providers are tried for a fuller history.

    Quote/screener callers pass an explicit ``lookback_days`` so vendors are
    asked for a small recent window instead of the full 10-year chart range.
    With ``short_circuit=True`` (quotes) real-time providers are tried first
    and the first current series wins immediately; delayed providers are only
    contacted when no real-time feed answered with current bars. That keeps
    quote polling fast and avoids burning every vendor's quota per refresh.
    Returns provider bars already shaped for this interval.
    """
    if not settings.ENABLE_LIVE_DATA:
        return None, "synthetic", {}
    try:
        from app.services import providers
    except Exception:  # pragma: no cover - import guard
        return None, "synthetic", {}
    configured = providers.configured_providers()
    if not configured:
        return None, "synthetic", {}
    info = describe(symbol)
    spec = CHART_INTERVALS[interval]
    if lookback_days is None and not require_full_history:
        lookback_days = SCREENER_LOOKBACK_DAYS
    bounded = lookback_days is not None
    days = int(lookback_days) if lookback_days is not None else int(spec.get("range_days") or 3650)
    now_ts = int(time.time())
    end = datetime.now(timezone.utc).date()
    reference_ts = live_feed.freshness_reference(info, now_ts)
    start = end - timedelta(days=days + 10)
    start_s, end_s = start.isoformat(), end.isoformat()
    priority = {pid: idx for idx, pid in enumerate(configured)}
    # 4H is built by resampling 1H upstream data and 45m from 15m upstream data;
    # Tiingo only serves daily bars and Alpha Vantage is only requested for
    # native intraday/daily series.
    provider_interval = {"4h": "1h", "45m": "15m"}.get(interval, interval)
    # Providers whose data is genuinely real-time (vs delayed free tiers): quote
    # polls prefer them outright and charts use them as the freshness tie-break.
    realtime = providers.realtime_providers()
    deadline = time.monotonic() + PROVIDER_BUDGET_SECONDS

    now_mono = time.monotonic()
    # Chart path: US stocks/ETFs are served by Alpaca's official, generously
    # limited feed, so do not spend a scarce free-tier Twelve Data credit in
    # parallel (Twelve Data free = 8 credits/minute, shared with the FX/spot
    # metal charts and background plans that only it can serve). Quote calls
    # keep Twelve Data as a fallback for these symbols.
    skip_twelvedata = (
        not short_circuit
        and info["asset_class"] in ("stock", "etf")
        and "alpaca" in configured
        and providers.provider_supports("alpaca", info["asset_class"], symbol)
    )
    wanted: List[str] = []
    for pid in configured:
        if pid == "tiingo" and interval != "1d":
            continue
        if pid == "alphavantage" and provider_interval not in ("1d", "1m", "5m", "15m", "30m", "1h"):
            continue
        if pid == "twelvedata" and skip_twelvedata:
            continue
        if not providers.provider_supports(pid, info["asset_class"], symbol):
            continue
        if _PROVIDER_COOLDOWN.get(pid, 0.0) > now_mono:
            logger.debug("Provider %s in cooldown; skipping for %s/%s", pid, symbol, interval)
            continue
        if providers.rate_limit_remaining(pid) > 0:
            logger.debug("Provider %s rate-limited; skipping for %s/%s", pid, symbol, interval)
            continue
        wanted.append(pid)

    def _note_failure(pid: str, exc: BaseException) -> None:
        logger.debug("Provider %s failed/timed out for %s/%s: %s", pid, symbol, interval, type(exc).__name__)
        _PROVIDER_COOLDOWN[pid] = time.monotonic() + PROVIDER_COOLDOWN_SECONDS
        _record_provider_failure(pid)

    def _make_candidate(pid: str, raw: Any) -> Optional[Tuple[Tuple[int, int, int, int, int, int, int], List[Dict[str, Any]], str, Dict[str, Any], bool]]:
        if not raw or not isinstance(raw, list):
            return None
        shaped_input: List[Dict[str, Any]] = []
        for b in raw:
            if not isinstance(b, dict):
                continue
            try:
                close = float(b["close"])
            except (KeyError, TypeError, ValueError):
                continue
            ts = b.get("ts")
            if ts is None:
                # Spot-gold intraday helpers already emit bar-open ``time``
                # epochs; prefer that over treating the bar as a date row.
                ts = b.get("time")
            if ts is None:
                try:
                    ts = int(
                        datetime.strptime(str(b.get("date"))[:10], "%Y-%m-%d")
                        .replace(tzinfo=timezone.utc)
                        .timestamp()
                    )
                except (TypeError, ValueError):
                    continue
            shaped_input.append({
                "time": int(ts),
                "open": float(b.get("open", close)),
                "high": float(b.get("high", close)),
                "low": float(b.get("low", close)),
                "close": close,
                "volume": float(b.get("volume", 0) or 0),
            })
        if interval not in DAILY_INTERVALS and not _intraday_cadence_ok(
            shaped_input, int(CHART_INTERVALS[provider_interval]["seconds"])
        ):
            logger.debug(
                "Provider %s returned a sparse intraday series for %s/%s; ignoring",
                pid, symbol, interval,
            )
            return None
        bars = _shape_bars(shaped_input, interval, spec, info)
        if not bars:
            return None
        earliest = min(item["time"] for item in shaped_input)
        latest = max(item["time"] for item in shaped_input)
        is_current = _history_is_current(
            latest, end, int(spec.get("seconds") or 0), reference_ts=reference_ts
        )
        covers = _covers_requested_history(earliest, end, days)
        meta = {"providerName": pid, "shortName": info["name"]}
        # Score (descending): current first (a live feed beats any stale/EOD
        # series), then real-time tier among current feeds, then coverage of
        # the requested window. When nothing is current the freshest tail wins
        # over longer stale history; coverage/earliest/configured priority
        # only break ties after that.
        score = (
            1 if is_current else 0,
            1 if (is_current and pid in realtime) else 0,
            1 if (is_current and covers) else 0,
            int(latest),
            1 if covers else 0,
            -int(earliest),
            -int(priority.get(pid, len(priority))),
        )
        return score, bars, pid, meta, is_current

    candidates: List[Tuple[Tuple[int, int, int, int, int, int, int], List[Dict[str, Any]], str, Dict[str, Any], bool]] = []

    def _finish() -> Tuple[Optional[List[Dict[str, Any]]], str, Dict[str, Any]]:
        if not candidates:
            return None, "synthetic", {}
        candidates.sort(key=lambda c: c[0], reverse=True)
        _score, bars, pid, meta, _current = candidates[0]
        logger.debug("Selected provider %s for %s/%s", pid, symbol, interval)
        return bars, pid, meta

    if not short_circuit:
        # Charts/screener: fetch every eligible provider CONCURRENTLY (each
        # time-boxed within the overall budget) so the request costs roughly the
        # slowest single provider instead of the sum of them. Scoring above
        # still honours coverage, real-time freshness and configured priority.
        calls = []
        for pid in wanted:
            per_call = max(0.05, min(PROVIDER_CALL_TIMEOUT, deadline - time.monotonic()))
            calls.append(_call_provider_guarded(
                pid, symbol, provider_interval, start_s, end_s, info,
                bounded=bounded, timeout=per_call, chart_interval=interval,
            ))
        gathered = await asyncio.gather(*calls, return_exceptions=True) if calls else []
        for pid, raw in zip(wanted, gathered):
            if isinstance(raw, _ProviderGateTimeout):
                logger.debug("Provider %s gate wait expired; skipping for %s/%s", pid, symbol, interval)
                continue
            if isinstance(raw, BaseException):
                _note_failure(pid, raw)
                continue
            cand = _make_candidate(pid, raw)
            if cand:
                candidates.append(cand)
        return _finish()

    # Quote path: real-time tier first (configurable order), short-circuiting
    # on the first current series; only fall through to delayed providers when
    # no real-time feed produced a current quote.
    realtime_wanted = [pid for pid in wanted if pid in realtime]
    tiers: List[List[str]] = []
    if info["asset_class"] in ("stock", "etf") and "alpaca" in realtime_wanted:
        # Alpaca covers US stocks/ETFs on an official, generously limited feed.
        # Firing a parallel request from a scarce free keyed tier (Twelve Data
        # free = 8 credits/minute) for every watchlist quote burned the credits
        # charts need for forex/spot metals. Alpaca goes first on its own;
        # Twelve Data remains the fallback if Alpaca returns nothing.
        tiers.append(["alpaca"])
        tiers.append([pid for pid in realtime_wanted if pid != "alpaca"])
    else:
        tiers.append(realtime_wanted)
    tiers.append([pid for pid in wanted if pid not in realtime])
    for tier_idx, tier in enumerate(tiers):
        if not tier:
            continue
        budget = deadline - time.monotonic()
        if budget <= 0.05:
            logger.debug("Provider budget exhausted for %s/%s", symbol, interval)
            break
        tier_timeout = QUOTE_PROVIDER_CALL_TIMEOUT if tier_idx == 0 else QUOTE_DELAYED_CALL_TIMEOUT
        timeout = max(0.05, min(tier_timeout, PROVIDER_CALL_TIMEOUT, budget))
        order = {pid: idx for idx, pid in enumerate(tier)}
        tasks: Dict[asyncio.Task, str] = {}
        for pid in tier:
            task = asyncio.create_task(_call_provider_guarded(
                pid, symbol, provider_interval, start_s, end_s, info,
                bounded=bounded, compact=True, timeout=timeout,
                chart_interval=interval,
            ))
            tasks[task] = pid
        pending = set(tasks)
        tier_candidates: List[Tuple[Tuple[int, int, int, int, int, int, int], List[Dict[str, Any]], str, Dict[str, Any], bool]] = []
        winner = None
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in sorted(done, key=lambda t: order.get(tasks[t], 0)):
                pid = tasks[task]
                try:
                    raw = task.result()
                except asyncio.CancelledError:
                    continue
                except _ProviderGateTimeout:
                    logger.debug("Provider %s gate wait expired; skipping quote for %s", pid, symbol)
                    continue
                except BaseException as exc:  # timeout / transport error
                    _note_failure(pid, exc)
                    continue
                cand = _make_candidate(pid, raw)
                if not cand:
                    continue
                tier_candidates.append(cand)
                if (
                    winner is None
                    and cand[4]
                    and len(cand[1]) >= max(2, int(short_circuit_min_bars))
                ):
                    winner = cand
            if winner is not None:
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                break
        candidates.extend(tier_candidates)
        if winner is not None:
            _score, bars, pid, meta, _current = winner
            logger.debug("Selected real-time provider %s for quote %s", pid, symbol)
            return bars, pid, meta
    return _finish()


async def _fetch_series(
    symbol: str, interval: str, prefer_exchange: Optional[str] = None
) -> Tuple[Optional[List[Dict[str, Any]]], str, Dict[str, Any]]:
    """Resolve bars for a symbol/interval across the global feed chain.

    Crypto tries keyless CCXT first (direct exchange APIs, zero delay) and
    returns immediately when current. Otherwise the configured keyed providers
    are tried; a *current* keyed series wins over stale/longer keyless data.
    If nothing answered with a current series, the freshest tail kept in
    ``best`` wins (stale candidates remain valid fallbacks), then keyless Yahoo
    (skipped when ``DATA_FEED_POLICY=official``) and finally the deterministic
    simulator. The returned ``source`` is the true provenance and drives the
    UI badge.
    """
    global _LAST_CCXT_EXCHANGE
    info = describe(symbol)
    spec = CHART_INTERVALS[interval]
    days = int(spec.get("range_days") or 3650)
    seconds = int(spec.get("seconds") or 86400)
    now_ts = int(time.time())
    end = datetime.now(timezone.utc).date()
    reference_ts = live_feed.freshness_reference(info, now_ts)
    _LAST_CCXT_EXCHANGE = None

    best: Optional[Tuple[Tuple[int, int, int, int, int, int], List[Dict[str, Any]], str, Dict[str, Any]]] = None

    def consider(
        bars: Optional[List[Dict[str, Any]]],
        source: str,
        meta: Dict[str, Any],
        priority_idx: int = 0,
    ) -> Optional[Tuple[int, int, int, int, int, int]]:
        nonlocal best
        if not bars:
            return None
        bounds = _series_bounds(bars)
        if bounds is None:
            return None
        earliest, latest = bounds
        current = _history_is_current(latest, end, seconds, reference_ts=reference_ts)
        covers = _covers_requested_history(earliest, end, days)
        score = (
            1 if current else 0,
            1 if (current and covers) else 0,
            int(latest),
            1 if covers else 0,
            -int(earliest),
            -int(priority_idx),
        )
        if best is None or score > best[0]:
            best = (score, bars, source, meta)
        return score

    # Crypto: keyless CCXT first; if current, skip the vendor chain entirely.
    if info["asset_class"] == "crypto":
        try:
            if prefer_exchange:
                c_bars = await asyncio.wait_for(
                    _ccxt_chart(symbol, interval, max_bars=MAX_CHART_BARS, prefer_exchange=prefer_exchange),
                    timeout=CCXT_TIMEOUT,
                )
            else:
                c_bars = await asyncio.wait_for(
                    _ccxt_chart(symbol, interval, max_bars=MAX_CHART_BARS), timeout=CCXT_TIMEOUT
                )
        except asyncio.TimeoutError:
            c_bars = None
        if c_bars:
            shaped = _shape_bars(
                c_bars, interval,
                {k: v for k, v in spec.items() if k != "resample"},
                info,
            )
            c_score = consider(
                shaped, "ccxt", {"ccxtExchange": _LAST_CCXT_EXCHANGE}, 0
            )
            if c_score and c_score[0] == 1:
                return best[1], best[2], best[3]  # type: ignore[index]

    # Keyed feeds: a current series wins outright (even over a longer stale
    # keyless answer); a stale one stays in ``best`` as a fallback.
    p_bars, p_source, p_meta = await _provider_chart(symbol, interval)
    if p_bars:
        p_score = consider(p_bars, p_source, p_meta, 1)
        if p_score and p_score[0] == 1:
            return best[1], best[2], best[3]  # type: ignore[index]

    if yahoo_allowed() and _yahoo_covers(info):
        try:
            raw = await asyncio.wait_for(
                _fetch_yahoo_raw(info["yahoo"], spec["yahoo"], spec["range"]), timeout=YAHOO_TIMEOUT
            )
        except asyncio.TimeoutError:
            raw = None
        if raw:
            raw_bars, meta = raw
            bars = _shape_bars(raw_bars, interval, spec, info)
            y_score = consider(bars, "yahoo", meta, 2)
            if y_score and y_score[0] == 1:
                return best[1], best[2], best[3]  # type: ignore[index]
    if best is not None:
        return best[1], best[2], best[3]
    return None, "synthetic", {}


# --------------------------------------------------------------------------- #
# Deterministic synthetic generator
# --------------------------------------------------------------------------- #
def _synthetic_base_price(symbol: str, asset_class: str, seed: int) -> float:
    if symbol in _SYNTH_BASE_PRICES:
        return _SYNTH_BASE_PRICES[symbol]
    if asset_class == "crypto":
        base = symbol.split("/")[0].split("-")[0]
        if base in _SYNTH_BASE_PRICES:
            return _SYNTH_BASE_PRICES[base]
        return 0.5 + (seed % 50000) / 100.0
    if asset_class == "forex":
        raw = symbol.replace("/", "").replace("=X", "")
        if len(raw) >= 6:
            base, quote = raw[:3], raw[3:6]
            if base in _FX_USD_VALUE and quote in _FX_USD_VALUE:
                return _FX_USD_VALUE[base] / _FX_USD_VALUE[quote]
        return 1.0 + (seed % 40) / 100.0
    if asset_class in ("index", "commodity"):
        return 500.0 + (seed % 4500) + (seed % 100) / 100.0
    return 30.0 + (seed % 470) + (seed % 100) / 100.0


def _synthetic_times(interval: str, count: int, end_ts: Optional[int] = None) -> List[Any]:
    now = int(end_ts if end_ts is not None else time.time())
    if interval in DAILY_INTERVALS:
        today = datetime.fromtimestamp(now, tz=timezone.utc).date()
        if interval == "1d":
            return [(today - timedelta(days=i)).isoformat() for i in range(count - 1, -1, -1)]
        if interval == "1w":
            monday = today - timedelta(days=today.weekday())
            return [(monday - timedelta(weeks=i)).isoformat() for i in range(count - 1, -1, -1)]
        months: List[date] = []
        y, m = today.year, today.month
        for _ in range(count):
            months.append(date(y, m, 1))
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        months.reverse()
        return [d.isoformat() for d in months]
    step = int(CHART_INTERVALS[interval]["seconds"])
    end = now - (now % step)
    return [end - step * (count - 1 - i) for i in range(count)]


def synthetic_chart_bars(
    symbol: str,
    interval: str,
    count: int,
    end_ts: Optional[int] = None,
    base_price: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Deterministic mean-reverting OHLCV series anchored to a base price.

    ``base_price`` optionally overrides the static seed with a known real
    market level (last genuine price / live tick) so an offline fallback never
    sits at a stale hard-coded level far from the actual instrument.
    """
    symbol = validate_symbol(symbol)
    if interval not in CHART_INTERVALS:
        raise ValueError("Unsupported interval")
    count = max(2, int(count))
    info = describe(symbol)
    asset_class = info["asset_class"]
    step_seconds = int(CHART_INTERVALS[interval]["seconds"])
    times = _synthetic_times(interval, count, end_ts)

    seed = int(hashlib.sha1(f"{symbol}|{interval}".encode(), usedforsecurity=False).hexdigest()[:8], 16)
    price_seed = int(hashlib.sha1(f"px|{symbol}".encode(), usedforsecurity=False).hexdigest()[:8], 16)
    anchor = None
    if isinstance(base_price, (int, float)) and math.isfinite(base_price) and base_price > 0:
        anchor = float(base_price)
    base_price = anchor if anchor is not None else _synthetic_base_price(symbol, asset_class, price_seed)
    rng = np.random.default_rng(seed)

    daily_vol = 0.004 if asset_class == "forex" else 0.018 if asset_class == "crypto" else 0.012
    scale = math.sqrt(step_seconds / 86400.0)
    vol = daily_vol * scale
    kappa = min(0.08, 0.02 * scale)

    regime_len = max(12, int(round(7 * 86400 / step_seconds)))
    blocks = int(math.ceil(count / regime_len)) + 1
    regimes = rng.choice([1.0, -0.9, 0.0], size=blocks, p=[0.38, 0.27, 0.35])
    drift = np.repeat(regimes, regime_len)[:count] * vol * 0.22
    noise = rng.standard_normal(count) * vol * (0.65 + 0.7 * rng.random(count))
    ar = np.zeros(count)
    for i in range(1, count):
        ar[i] = 0.16 * ar[i - 1] + noise[i]

    log_base = math.log(base_price)
    logp = np.empty(count)
    logp[0] = log_base
    for i in range(1, count):
        logp[i] = logp[i - 1] + drift[i] + ar[i] - kappa * (logp[i - 1] - log_base)
    close = np.exp(logp)
    open_ = np.empty(count)
    open_[0] = base_price
    open_[1:] = close[:-1]
    wick = np.abs(rng.standard_normal(count)) * vol * 0.55 + vol * 0.08
    high = np.maximum(open_, close) * (1.0 + wick)
    low = np.minimum(open_, close) * (1.0 - wick)

    if asset_class == "forex":
        volume = np.zeros(count)
    else:
        base_vol = {"crypto": 1200.0, "stock": 3.0e6, "etf": 1.2e7, "index": 0.0, "commodity": 2.5e5}.get(asset_class, 1.0e6)
        volume = base_vol * (step_seconds / 86400.0) * rng.lognormal(mean=0.0, sigma=0.35, size=count)
        volume = volume * (1.0 + 3.0 * np.minimum(1.0, np.abs(np.diff(logp, prepend=log_base)) / max(vol, 1e-9)))

    precision = _price_precision(asset_class, symbol, float(close[-1]))
    bars: List[Dict[str, Any]] = []
    for i in range(count):
        bars.append({
            "time": times[i],
            "open": round(float(open_[i]), precision),
            "high": round(float(max(high[i], open_[i], close[i])), precision),
            "low": round(float(min(low[i], open_[i], close[i])), precision),
            "close": round(float(close[i]), precision),
            "volume": round(float(volume[i]), 4) if asset_class != "forex" else 0.0,
        })
    return bars


# --------------------------------------------------------------------------- #
# Payload building
# --------------------------------------------------------------------------- #
def _previous_session_close(bars: List[Dict[str, Any]]) -> Optional[float]:
    """Close of the last bar in the session before the final bar's session.

    Used to derive the daily change for intraday series (UTC calendar days).
    Returns ``None`` when the bars do not span two sessions.
    """
    if len(bars) < 2:
        return None

    def _day(bar: Dict[str, Any]) -> str:
        t = bar["time"]
        if isinstance(t, str):
            return t[:10]
        return datetime.fromtimestamp(int(t), tz=timezone.utc).strftime("%Y-%m-%d")

    last_day = _day(bars[-1])
    for i in range(len(bars) - 2, -1, -1):
        if _day(bars[i]) != last_day:
            return float(bars[i]["close"])
    return None


def _build_payload(
    info: Dict[str, Any], interval: str, bars: List[Dict[str, Any]], source: str,
    meta: Dict[str, Any],
) -> Dict[str, Any]:
    live = source in LIVE_SOURCES
    last = bars[-1]
    last_close = float(last["close"])

    prev_close: Optional[float] = None
    price: Optional[float] = None
    intraday = interval not in DAILY_INTERVALS
    if live and isinstance(meta, dict):
        # Yahoo's ``chartPreviousClose`` is the close *before the first bar of
        # the requested range* (e.g. ~10 years ago for range=10y), so it must
        # never be used as the previous session close for the daily change.
        # Yahoo exposes the real previous-session close as ``previousClose`` on
        # intraday ranges; for daily+ ranges the previous bar is authoritative.
        for key in ("previousClose", "regularMarketPreviousClose"):
            v = meta.get(key)
            if isinstance(v, (int, float)) and math.isfinite(v) and v > 0:
                prev_close = float(v)
                break
        mp = meta.get("regularMarketPrice")
        if isinstance(mp, (int, float)) and math.isfinite(mp) and mp > 0:
            price = float(mp)
    if prev_close is None and intraday:
        prev_close = _previous_session_close(bars)
    if prev_close is None:
        prev_close = float(bars[-2]["close"]) if len(bars) > 1 else float(last["open"])
    if price is None:
        price = last_close
    change = price - prev_close
    change_pct = (change / prev_close * 100.0) if prev_close else 0.0

    precision = _price_precision(info["asset_class"], info["symbol"], price)
    provider_name = (meta or {}).get("shortName") or (meta or {}).get("longName")
    if info["symbol"] in _CATEGORY_BY_SYMBOL:
        # The curated catalog is authoritative for its own symbols, so a
        # provider's contract label (e.g. Yahoo's "Gold Feb 27" for XAUUSD)
        # never replaces the canonical instrument name.
        chosen_name = info["name"]
    else:
        chosen_name = provider_name or info["name"] or info["symbol"]
    name = re.sub(r"\s+", " ", str(chosen_name)).strip()[:80]
    exchange = str(
        (meta or {}).get("exchangeName")
        or (meta or {}).get("ccxtExchange")
        or {
            "ccxt": "CCXT",
            "polygon": "POLYGON",
            "twelvedata": "TWELVEDATA",
            "alpaca": "ALPACA",
            "tiingo": "TIINGO",
            "alphavantage": "ALPHAVANTAGE",
            "openbb": "OPENBB",
        }.get(source, "SYNTHETIC")
    )[:40]
    currency = str((meta or {}).get("currency") or info["currency"])[:12]
    quote = {
        "price": round(price, precision),
        "change": round(change, precision),
        "change_pct": round(change_pct, 4),
        "open": round(float(last["open"]), precision),
        "high": round(float(last["high"]), precision),
        "low": round(float(last["low"]), precision),
        "prev_close": round(prev_close, precision),
        "volume": float(last["volume"]),
        "updated_at": int(time.time()),
    }
    # Freshness: how old the newest bar is, and whether that is beyond what the
    # interval should be (used by the UI to show LIVE vs DELAYED honestly).
    try:
        raw_time = last["time"]
        latest_ts = (
            int(raw_time)
            if isinstance(raw_time, (int, float))
            else int(datetime.strptime(str(raw_time)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        )
    except (TypeError, ValueError):
        latest_ts = int(time.time())
    if interval == "1d" and _is_spot_gold(info):
        # Spot-gold daily bars are sessions keyed by their 18:00 ET open; the
        # wire format only carries the session-key date, so recover the real
        # session-open timestamp for the freshness comparison below. Using UTC
        # midnight of the key date made the live session look ~10-24h older
        # than it is and falsely flagged it delayed.
        last_key = _bar_day_key(last.get("time"))
        session_open_ts = _spot_gold_session_open_ts(last_key) if last_key else None
        if session_open_ts is not None:
            latest_ts = session_open_ts
    now_ts = int(time.time())
    age_seconds = max(0, now_ts - latest_ts)
    bar_seconds = int(CHART_INTERVALS.get(interval, {}).get("seconds") or 86400)
    reference_ts = live_feed.freshness_reference(info, now_ts)
    delayed = not _history_is_current(
        latest_ts,
        datetime.fromtimestamp(now_ts, tz=timezone.utc).date(),
        bar_seconds,
        reference_ts=reference_ts,
    )
    market_closed = bool(reference_ts != now_ts)
    return {
        "symbol": info["symbol"],
        "name": name,
        "category": info["category"],
        "asset_class": info["asset_class"],
        "exchange": exchange,
        "currency": currency,
        "precision": precision,
        "interval": interval,
        "source": source,
        "live": live,
        "bars": bars,
        "quote": quote,
        "fetched_at": now_ts,
        "age_seconds": age_seconds,
        "delayed": bool(delayed),
        "market_closed": market_closed,
        "freshness_reference_at": int(reference_ts),
    }


async def _refine_quote_with_finnhub(payload: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Refine the last price with Finnhub's real-time quote when available.

    Only US-style equity/ETF tickers are refined: Finnhub uses its own symbol
    mapping for other venues, and sending ``0700.HK`` there would return zeroes.
    The OHLCV series is untouched — only the quote block is updated.
    """
    if not key_pool.has_keys("FINNHUB_API_KEY") or not payload.get("live"):
        return
    if providers.rate_limit_remaining("finnhub") > 0:
        return
    # Skip the extra round-trip only when the base series is genuinely fresh
    # for its interval (e.g. an intraday bar updated moments ago by a real-time
    # feed). When the newest bar is stale — a delayed/EOD free tier serving
    # yesterday's close — overlay Finnhub's real-time price so the quote never
    # shows yesterday's market.
    age = int(payload.get("age_seconds") or 0)
    interval = str(payload.get("interval") or "1d")
    bar_seconds = int(CHART_INTERVALS.get(interval, {}).get("seconds") or 86400)
    if bar_seconds >= 86400:
        # A daily+ bar from *today* means the feed is updating in real time
        # (e.g. Alpaca IEX). Anything older is a completed previous session,
        # exactly the case where the live price overlay is needed.
        if age < 86400:
            return
    elif age <= max(2 * bar_seconds, 600):
        return
    if info.get("asset_class") not in ("stock", "etf"):
        return
    symbol = str(info.get("symbol") or "")
    if not re.fullmatch(r"[A-Z]{1,5}(\.[AB])?", symbol):
        return
    try:
        quote = await asyncio.wait_for(providers.finnhub_quote(symbol), timeout=FINNHUB_TIMEOUT)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Finnhub refinement failed for %s: %s", symbol, mask_secret(str(exc)))
        return
    if not quote:
        return
    try:
        price = float(quote.get("price") or 0)
    except (TypeError, ValueError):
        return
    if not math.isfinite(price) or price <= 0:
        return
    precision = int(payload.get("precision") or 2)
    q = payload.get("quote") or {}
    change = float(quote.get("change") or 0)
    change_pct = float(quote.get("change_pct") or 0)
    q["price"] = round(price, precision)
    q["change"] = round(change, precision)
    q["change_pct"] = round(change_pct, 4)
    q["prev_close"] = round(price - change, precision)
    for key in ("open", "high", "low"):
        value = quote.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            q[key] = round(float(value), precision)
    q["updated_at"] = int(time.time())
    q["source"] = "finnhub"
    payload["quote"] = q


async def _live_session_quote(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One real-time session source for the *current* trading day.

    Finnhub for US stocks/ETFs (quote o/h/l/c), Binance 1d kline for crypto
    (real today's bar with volume). Returns the feed payload or ``None``.
    """
    asset_class = str(info.get("asset_class") or "")
    symbol = str(info.get("symbol") or "")
    try:
        if asset_class in ("stock", "etf"):
            if not key_pool.has_keys("FINNHUB_API_KEY") or providers.rate_limit_remaining("finnhub") > 0:
                return None
            return await asyncio.wait_for(providers.finnhub_quote(symbol), timeout=FINNHUB_TIMEOUT)
        if asset_class == "crypto":
            return await asyncio.wait_for(providers.binance_daily_bar(symbol), timeout=FINNHUB_TIMEOUT)
    except Exception:
        return None
    return None


async def _ensure_current_session_bar(
    payload: Dict[str, Any], info: Dict[str, Any], now: Optional[datetime] = None
) -> None:
    """Make a 1d chart end on *today* — the way TradingView draws the session.

    Delayed/EOD feeds (Twelve Data free, Tiingo, ...) serve yesterday as their
    newest daily bar, and before the market opens every feed legitimately has no
    completed day yet. In both cases the last visible candle is dated yesterday
    even though the header price is live. This appends today's bar built from
    the real-time session source (Finnhub OHLC for stocks/ETFs, Binance 1d
    kline for crypto): real feed values, honest labels, volume left as the feed
    provides it. Purely current series (last bar already today) are untouched.

    ``now`` defaults to the current UTC time; tests pass a fixed timestamp so
    the weekend/holiday skip logic does not depend on the calendar date.
    """
    bars = payload.get("bars") or []
    if str(payload.get("interval") or "1d") != "1d" or not bars:
        return
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    if _is_spot_gold(info):
        # Spot gold daily bars are 18:00 ET sessions: append the live session's
        # forming bar from the latest real tick when the feed has not printed
        # the new session yet. Closed/break periods leave the series untouched.
        now_ts = int(now.timestamp())
        session_key = _spot_gold_session_key_open(now_ts)
        if session_key is None:
            return
        last_key = _bar_day_key(bars[-1].get("time"))
        if last_key is None or last_key >= session_key:
            return
        tick = live_feed.get_tick_for_source(info.get("symbol") or "", None)
        if not isinstance(tick, dict):
            return
        try:
            price = float(tick.get("price") or 0.0)
            tick_ts = int(tick.get("ts") or 0)
        except (TypeError, ValueError):
            return
        if not math.isfinite(price) or price <= 0 or tick_ts <= 0:
            return
        if not live_feed.is_tick_usable(tick, info, 86400, now_ts):
            return
        if _spot_gold_session_key_open(tick_ts) != session_key:
            return
        precision = int(payload.get("precision") or 2)
        old_close = _positive_float(bars[-1].get("close")) or price
        open_px = round(old_close, precision)
        tick_high = _positive_float(tick.get("high"))
        tick_low = _positive_float(tick.get("low"))
        high_px = round(max(open_px, price, tick_high or 0.0), precision)
        low_px = round(min(open_px, price, tick_low or price), precision)
        try:
            vol = float(tick.get("volume") or 0.0)
        except (TypeError, ValueError):
            vol = 0.0
        if not math.isfinite(vol) or vol < 0:
            vol = 0.0
        new_last = {
            "time": session_key,
            "open": open_px,
            "high": high_px,
            "low": low_px,
            "close": round(price, precision),
            "volume": vol,
        }
        payload["bars"] = [*bars, new_last]
        q = dict(payload.get("quote") or {})
        q["price"] = new_last["close"]
        q["prev_close"] = open_px
        q["change"] = round(price - old_close, precision)
        q["change_pct"] = round((price - old_close) / old_close * 100.0, 4) if old_close else 0.0
        q["open"] = open_px
        q["high"] = high_px
        q["low"] = low_px
        q["volume"] = vol
        q["source"] = str(tick.get("source") or q.get("source") or "live")
        q["updated_at"] = tick_ts
        payload["quote"] = q
        payload["live_session_bar"] = True
        payload["age_seconds"] = 0
        payload["delayed"] = False
        return
    asset_class = str(info.get("asset_class") or "")
    # US/global equities have no session on weekends: a "today" bar would be a
    # fabricated flat candle TradingView does not draw either. Crypto trades
    # 24/7, so its today kline is real and always valid.
    if asset_class != "crypto" and (
        now.weekday() >= 5 or live_feed.is_us_holiday(now.date())
    ):
        return
    last = bars[-1]
    last_ts = _bar_time_seconds(last.get("time"))
    today_ts = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    if last_ts is not None and last_ts >= today_ts:
        return  # series already ends today

    quote = payload.get("quote") or {}
    src = str(quote.get("source") or "")
    if src not in ("finnhub", "binance"):
        live = await _live_session_quote(info)
        if not live:
            return
        src = str(live.get("source") or "live")
    else:
        live = quote
    price = float(live.get("price") or live.get("close") or 0.0)
    if not math.isfinite(price) or price <= 0:
        return
    precision = int(payload.get("precision") or 2)
    open_ = float(live.get("open") or price) or price
    high = float(live.get("high") or price) or price
    low = float(live.get("low") or price) or price
    open_ = max(min(open_, high), low)
    change = float(live.get("change") or 0.0)
    prev_close = price - change
    change_pct = float(live.get("change_pct") or 0.0)
    if change_pct == 0.0 and prev_close > 0:
        change_pct = change / prev_close * 100.0

    today_iso = now.strftime("%Y-%m-%d")
    if last_ts is None or last_ts < today_ts:
        bars = [*bars, {
            "time": today_iso,
            "open": round(open_, precision),
            "high": round(max(high, open_), precision),
            "low": round(min(low, open_), precision),
            "close": round(price, precision),
            "volume": float(live.get("volume") or 0.0),
        }]
        payload["bars"] = bars
    # Keep the quote block consistent with the live session bar.
    q = payload.get("quote") or {}
    q["price"] = round(price, precision)
    q["open"] = round(open_, precision)
    q["high"] = round(max(high, open_), precision)
    q["low"] = round(min(low, open_), precision)
    q["prev_close"] = round(prev_close, precision)
    q["change"] = round(change, precision)
    q["change_pct"] = round(change_pct, 4)
    q["volume"] = float(live.get("volume") or 0.0)
    q["source"] = src
    q["updated_at"] = int(time.time())
    payload["quote"] = q
    payload["live_session_bar"] = True
    payload["age_seconds"] = 0
    payload["delayed"] = False


def _positive_float(value: Any) -> Optional[float]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) and num > 0 else None


def _apply_live_tick(
    payload: Dict[str, Any],
    info: Dict[str, Any],
    now_ts: Optional[int] = None,
    source: Optional[str] = None,
) -> Dict[str, Any]:
    """Overlay a fresh streaming tick onto a live chart payload (never mutates).

    The cached provider payload stays untouched (base bars/quote); each
    request gets a shallow copy with the current forming candle/quote updated
    from the real-time tick when a tick source covers this instrument and the
    market is open. Synthetic payloads are never overlaid.
    """
    if not isinstance(payload, dict) or not payload.get("live"):
        return payload
    if _is_futures_proxy_for_spot(info, payload.get("exchange")):
        return payload  # never overlay spot ticks onto futures bars
    bars = payload.get("bars")
    if not isinstance(bars, list) or not bars:
        return payload
    interval = str(payload.get("interval") or "")
    spec = CHART_INTERVALS.get(interval)
    if spec is None:
        return payload
    bar_seconds = int(spec.get("seconds") or 86400)
    now = int(now_ts if now_ts is not None else time.time())
    tick = live_feed.get_tick_for_source(info["symbol"], source)
    if not live_feed.is_tick_usable(tick, info, bar_seconds, now):
        return payload
    try:
        price = float((tick or {}).get("price") or 0.0)
        tick_ts = int((tick or {}).get("ts") or 0)
    except (TypeError, ValueError):
        return payload
    if not math.isfinite(price) or price <= 0 or tick_ts <= 0:
        return payload
    precision = int(payload.get("precision") or 2)
    px = round(price, precision)
    tick_source = str((tick or {}).get("source") or "live")
    base_quote = payload.get("quote") or {}
    quote = dict(base_quote)
    old_last = bars[-1]
    new_bars = list(bars)
    new_last = dict(old_last)
    old_last_close = _positive_float(old_last.get("close")) or px
    prev_close = _positive_float(quote.get("prev_close"))
    spot_gold_new_session_vol: Optional[float] = None

    if interval not in DAILY_INTERVALS:
        last_open = _bar_time_seconds(old_last.get("time"))
        if last_open is None or tick_ts < last_open:
            return payload
        if tick_ts < last_open + bar_seconds:
            new_last["high"] = round(
                max(_positive_float(old_last.get("high")) or px, px), precision
            )
            new_last["low"] = round(
                min(_positive_float(old_last.get("low")) or px, px), precision
            )
            new_last["close"] = px
            new_bars[-1] = new_last
        else:
            if _is_us_session_asset(info) and _bars_look_regular_us_session(bars, info):
                anchor = _us_session_anchor_ts(tick_ts)
                bucket = anchor + ((tick_ts - anchor) // bar_seconds) * bar_seconds
            else:
                bucket = tick_ts - (tick_ts % bar_seconds)
            if bucket <= last_open:
                return payload
            # A newly forming candle opens at the previous close (standard
            # continuity, same as TradingView); using the first tick price as
            # the open produced a visibly different open whenever the first
            # tick arrived late or from a different venue.
            open_px = round(old_last_close, precision)
            new_last = {
                "time": int(bucket),
                "open": open_px,
                "high": round(max(open_px, px), precision),
                "low": round(min(open_px, px), precision),
                "close": px,
                "volume": 0.0,
            }
            new_bars.append(new_last)
    elif interval == "1d" and _is_spot_gold(info):
        # Spot-gold daily bars are sessions keyed by their 18:00 ET open. Ignore
        # ticks from a closed/break window or another session; update the
        # forming session bar in place or open the new session from the prior
        # session close (with the tick's high/low/volume when provided).
        now_key = _spot_gold_session_key_open(now)
        if now_key is None:
            return payload
        tick_key = _spot_gold_session_key_open(tick_ts)
        if tick_key is None or tick_key != now_key:
            return payload
        last_key = _bar_day_key(old_last.get("time"))
        if last_key is None or tick_key < last_key:
            return payload
        tick_high = _positive_float((tick or {}).get("high"))
        tick_low = _positive_float((tick or {}).get("low"))
        try:
            tick_vol = float((tick or {}).get("volume") or 0.0)
        except (TypeError, ValueError):
            tick_vol = 0.0
        if not math.isfinite(tick_vol) or tick_vol < 0:
            tick_vol = 0.0
        if tick_key == last_key:
            new_last["high"] = round(
                max(_positive_float(old_last.get("high")) or px, px, tick_high or 0.0),
                precision,
            )
            new_last["low"] = round(
                min(_positive_float(old_last.get("low")) or px, px, tick_low or px),
                precision,
            )
            new_last["close"] = px
            new_bars[-1] = new_last
            if prev_close is None or prev_close <= 0:
                if len(bars) >= 2:
                    prev_close = _positive_float(bars[-2].get("close"))
                if prev_close is None or prev_close <= 0:
                    prev_close = _positive_float(old_last.get("open"))
        else:
            open_px = round(old_last_close, precision)
            new_last = {
                "time": tick_key,
                "open": open_px,
                "high": round(max(open_px, px, tick_high or 0.0), precision),
                "low": round(min(open_px, px, tick_low or px), precision),
                "close": px,
                "volume": tick_vol,
            }
            new_bars.append(new_last)
            prev_close = old_last_close
            spot_gold_new_session_vol = tick_vol
    else:
        if interval != "1d":
            return payload
        last_ts = _bar_time_seconds(old_last.get("time"))
        if last_ts is None:
            return payload
        last_date = datetime.fromtimestamp(last_ts, tz=timezone.utc).date()
        tick_date = datetime.fromtimestamp(tick_ts, tz=timezone.utc).date()
        if tick_date == last_date:
            new_last["high"] = round(
                max(_positive_float(old_last.get("high")) or px, px), precision
            )
            new_last["low"] = round(
                min(_positive_float(old_last.get("low")) or px, px), precision
            )
            new_last["close"] = px
            new_bars[-1] = new_last
        elif tick_date > last_date:
            gap_days = (tick_date - last_date).days
            asset_class = str(info.get("asset_class") or "").strip().lower()
            append_ok = False
            if asset_class == "crypto":
                append_ok = gap_days <= 7
            elif asset_class in ("stock", "etf"):
                nxt = last_date + timedelta(days=1)
                while not live_feed.is_us_trading_day(nxt):
                    nxt += timedelta(days=1)
                append_ok = tick_date == nxt
            elif asset_class == "forex" or asset_class == "commodity" or str(
                info.get("symbol") or ""
            ).upper().endswith("=F"):
                append_ok = gap_days <= 4
            if not append_ok:
                return payload
            open_raw = _positive_float((tick or {}).get("open"))
            high_raw = _positive_float((tick or {}).get("high"))
            low_raw = _positive_float((tick or {}).get("low"))
            open_px = round(
                open_raw if open_raw is not None else old_last_close, precision
            )
            high_px = round(
                max(high_raw if high_raw is not None else px, open_px, px), precision
            )
            low_px = round(
                min(low_raw if low_raw is not None else px, open_px, px), precision
            )
            try:
                vol = float((tick or {}).get("volume") or 0.0)
            except (TypeError, ValueError):
                vol = 0.0
            if not math.isfinite(vol) or vol < 0:
                vol = 0.0
            new_last = {
                "time": tick_date.isoformat(),
                "open": open_px,
                "high": high_px,
                "low": low_px,
                "close": px,
                "volume": vol,
            }
            new_bars.append(new_last)
            prev_close = old_last_close
        else:
            return payload

    if prev_close is None or prev_close <= 0:
        prev_close = old_last_close
    change = round(px - prev_close, precision)
    change_pct = round((px - prev_close) / prev_close * 100.0, 4) if prev_close else 0.0
    quote.update({
        "price": px,
        "change": change,
        "change_pct": change_pct,
        "prev_close": round(prev_close, precision),
        "open": round(float(new_last["open"]), precision),
        "high": round(float(new_last["high"]), precision),
        "low": round(float(new_last["low"]), precision),
        "updated_at": tick_ts,
        "source": tick_source,
    })
    if spot_gold_new_session_vol is not None:
        quote["volume"] = spot_gold_new_session_vol
    out = {**payload, "bars": new_bars, "quote": quote}
    out.update({
        "live_tick": True,
        "tick_source": tick_source,
        "tick_at": tick_ts,
        "tick_age_seconds": max(0, now - tick_ts),
        "age_seconds": max(0, now - tick_ts),
        # A fresh streaming tick means the displayed price and forming candle
        # are real-time: clear delayed/stale flags inherited from a lagging
        # historical base (this used to keep XAUUSD/EURUSD showing DELAYED even
        # while live ticks were arriving).
        "delayed": False,
        "stale": False,
        "market_closed": False,
    })
    return out


def _apply_tick_to_quote_row(
    row: Dict[str, Any],
    info: Dict[str, Any],
    now_ts: Optional[int] = None,
    source: Optional[str] = None,
) -> Dict[str, Any]:
    """Overlay a fresh streaming tick onto a cached watchlist quote row."""
    if not isinstance(row, dict) or not row.get("live"):
        return row
    if _is_futures_proxy_for_spot(info, row.get("exchange")):
        return row
    now = int(now_ts if now_ts is not None else time.time())
    sym = str(row.get("symbol") or info.get("symbol") or "")
    tick = live_feed.get_tick_for_source(sym, source)
    if not live_feed.is_tick_usable(tick, info, 86400, now):
        return row
    try:
        price = float((tick or {}).get("price") or 0.0)
        tick_ts = int((tick or {}).get("ts") or 0)
    except (TypeError, ValueError):
        return row
    if not math.isfinite(price) or price <= 0 or tick_ts <= 0:
        return row
    precision = int(row.get("precision") or 2)
    px = round(price, precision)
    tick_source = str((tick or {}).get("source") or "live")
    tick_vol_raw = (tick or {}).get("volume")
    try:
        tick_vol: Optional[float] = (
            float(tick_vol_raw) if tick_vol_raw is not None else None
        )
    except (TypeError, ValueError):
        tick_vol = None
    if tick_vol is not None and (not math.isfinite(tick_vol) or tick_vol < 0):
        tick_vol = None
    spot_gold = _is_spot_gold(info)
    session_key: Optional[str] = None
    rollover = False
    if spot_gold:
        # Spot-gold quotes are daily sessions keyed at 18:00 ET. Closed/break
        # ticks are ignored, a tick from another session than "now" is ignored,
        # and a newer session rolls the daily change over to the prior close.
        now_key = _spot_gold_session_key_open(now)
        if now_key is None:
            return row
        tick_key = _spot_gold_session_key_open(tick_ts)
        if tick_key is None or tick_key != now_key:
            return row
        raw_session = row.get("session_date")
        row_session = raw_session.strip()[:10] if isinstance(raw_session, str) else ""
        if row_session:
            if tick_key < row_session:
                return row
            rollover = tick_key > row_session
        session_key = tick_key
    prev = _positive_float(row.get("prev_close"))
    if spot_gold and rollover:
        prev = _positive_float(row.get("price")) or px
    elif prev is None or prev <= 0:
        prev = _positive_float(row.get("price")) or px
    out = dict(row)
    out.update({
        "price": px,
        "change": round(px - prev, precision),
        "change_pct": round((px - prev) / prev * 100.0, 4) if prev else 0.0,
        "source": tick_source,
        "live": True,
        "delayed": False,
        "stale": False,
        "market_closed": False,
        "updated_at": tick_ts,
        "live_tick": True,
        "tick_source": tick_source,
        "tick_at": tick_ts,
        "tick_age_seconds": max(0, now - tick_ts),
    })
    if spot_gold:
        out["prev_close"] = round(prev, precision)
        out["session_date"] = session_key
        if tick_vol is not None:
            out["volume"] = tick_vol
        elif rollover:
            out["volume"] = 0.0
    spark = list(row.get("spark") or [])
    if spot_gold and rollover:
        spark.append(round(px, 6))
        spark = spark[-22:]
    elif spark:
        spark[-1] = round(px, 6)
    else:
        spark = [round(px, 6)]
    out["spark"] = spark
    return out


async def _get_full_payload(symbol: str, interval: str, source: str = "auto") -> Dict[str, Any]:
    symbol = validate_symbol(symbol)
    if interval not in CHART_INTERVALS:
        raise ValueError(f"Unsupported interval. Use one of: {', '.join(CHART_INTERVALS)}")
    source_pref = _normalize_source_choice(source)
    spec = CHART_INTERVALS[interval]
    info = describe(symbol)
    live_feed.note_interest(info)
    _note_tape_interest(info)
    # Keep the legacy cache key for the default source so existing seeded
    # caches/tests stay valid; explicit sources get their own slot.
    key = (
        f"ohlcv:{symbol}:{interval}"
        if source_pref == "auto"
        else f"ohlcv:{symbol}:{interval}:{source_pref}"
    )
    cached = _cache_get(key)
    if isinstance(cached, dict) and _is_futures_proxy_for_spot(info, cached.get("exchange")):
        cached = None  # discard pre-fix spot-metal cache built from futures
    if cached is not None:
        return _apply_live_tick(cached, info, source=source_pref)
    # Single-flight: concurrent identical requests share one upstream fetch so a
    # chart burst (browser + dashboard + watchlist) cannot multiply vendor load.
    if len(_LOCKS) > 512:
        for stale in [k for k, lock in _LOCKS.items() if not lock.locked()]:
            _LOCKS.pop(stale, None)
    lock = _LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _cache_get(key)
        if isinstance(cached, dict) and _is_futures_proxy_for_spot(info, cached.get("exchange")):
            cached = None
        if cached is not None:
            return _apply_live_tick(cached, info, source=source_pref)
        prefer_exchange = (
            source_pref
            if info["asset_class"] == "crypto" and source_pref in ("binance", "bybit", "okx")
            else None
        )
        if prefer_exchange:
            bars, bars_source, meta = await _fetch_series(
                symbol, interval, prefer_exchange=prefer_exchange
            )
        else:
            bars, bars_source, meta = await _fetch_series(symbol, interval)
        last_good_age: Optional[int] = None
        good = _last_good_series(symbol, interval)
        if bars and good is not None and _prefer_last_good_series(good, bars):
            bars, bars_source, meta, last_good_age = good
        elif bars and bars_source in LIVE_SOURCES:
            _remember_last_good(symbol, interval, bars, bars_source, meta)
        elif not bars:
            # Prefer the last genuine upstream candles (brief rate-limit /
            # cooldown) over a made-up synthetic series. Only a cold symbol
            # with no real history ever reaches the simulator.
            if good is not None:
                bars, bars_source, meta, last_good_age = good
            else:
                bars = synthetic_chart_bars(
                    symbol, interval, SYNTH_BARS, base_price=_fallback_base_price(symbol)
                )
                bars_source = "synthetic"
                meta = {}
        payload = _build_payload(info, interval, bars, bars_source, meta)
        payload["source_preference"] = source_pref
        if last_good_age is not None:
            payload["delayed"] = True
            payload["stale"] = True
            payload["fallback"] = "last_good"
            payload["last_good_age_seconds"] = int(last_good_age)
        await _refine_quote_with_finnhub(payload, info)
        await _ensure_current_session_bar(payload, info)
        # Cache policy: current live series uses the interval TTL (already
        # seconds-short); delayed feeds are capped at 4s, synthetic at 5s, and
        # series carrying a live session bar/live quote (Finnhub/Binance) are
        # capped at 20s so the chart never drifts far from the live market.
        if not payload["live"]:
            ttl = min(float(spec["ttl"]), 5.0)
        elif payload.get("delayed"):
            ttl = min(float(spec["ttl"]), 4.0)
        else:
            ttl = float(spec["ttl"])
            live_quote = str((payload.get("quote") or {}).get("source") or "") in (
                "finnhub", "binance"
            )
            if payload.get("live_session_bar") or live_quote:
                ttl = min(ttl, 20.0)
        _cache_set(key, payload, ttl)
        return _apply_live_tick(payload, info, source=source_pref)


async def get_chart_ohlcv(
    symbol: str, interval: str = "1d", limit: int = 500, source: str = "auto"
) -> Dict[str, Any]:
    symbol = validate_symbol(symbol)
    if interval not in CHART_INTERVALS:
        raise ValueError(f"Unsupported interval. Use one of: {', '.join(CHART_INTERVALS)}")
    _normalize_source_choice(source)  # validate even when the cache hits
    limit = int(limit)
    if limit < 10 or limit > MAX_CHART_BARS:
        raise ValueError(f"limit must be between 10 and {MAX_CHART_BARS}")
    payload = await _get_full_payload(symbol, interval, source=source)
    return {**payload, "bars": payload["bars"][-limit:]}


# --------------------------------------------------------------------------- #
# Quotes
# --------------------------------------------------------------------------- #
async def _fetch_quote(symbol: str, source: str = "auto") -> Optional[Dict[str, Any]]:
    symbol = validate_symbol(symbol)
    source_pref = _normalize_source_choice(source)
    info = describe(symbol)
    live_feed.note_interest(info)
    _note_tape_interest(info)
    key = f"quote:{symbol}" if source_pref == "auto" else f"quote:{symbol}:{source_pref}"
    cached = _cache_get(key)
    if cached is not None:
        return _apply_tick_to_quote_row(cached, info, source=source_pref)
    # Single-flight: overlapping polls for the same symbol share one upstream
    # fetch instead of multiplying vendor calls and rate-limit pressure.
    if len(_LOCKS) > 512:
        for stale in [k for k, lock in _LOCKS.items() if not lock.locked()]:
            _LOCKS.pop(stale, None)
    lock = _LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _cache_get(key)
        if cached is not None:
            return _apply_tick_to_quote_row(cached, info, source=source_pref)
        prefer_exchange = (
            source_pref
            if info["asset_class"] == "crypto" and source_pref in ("binance", "bybit", "okx")
            else None
        )
        # Crypto quotes try the keyless exchange feed (CCXT) first with a short
        # head start. A cold CCXT call loads exchange markets (~3s), so when it
        # has not answered quickly the keyed providers still race it and a
        # current keyed series wins (cancelling the pending CCXT task).
        ccxt_task: Optional[asyncio.Task] = None
        if info["asset_class"] == "crypto":
            async def _ccxt_quote_bars() -> Optional[Tuple[List[Dict[str, Any]], Optional[str]]]:
                if prefer_exchange:
                    c_bars = await asyncio.wait_for(
                        _ccxt_chart(symbol, "1d", max_bars=QUOTE_LOOKBACK_DAYS, prefer_exchange=prefer_exchange),
                        timeout=QUOTE_CCXT_TIMEOUT,
                    )
                else:
                    c_bars = await asyncio.wait_for(
                        _ccxt_chart(symbol, "1d", max_bars=QUOTE_LOOKBACK_DAYS),
                        timeout=QUOTE_CCXT_TIMEOUT,
                    )
                return (c_bars, _LAST_CCXT_EXCHANGE) if c_bars else None

            ccxt_task = asyncio.create_task(_ccxt_quote_bars())
        try:
            bars: Optional[List[Dict[str, Any]]] = None
            source, meta = "synthetic", {}
            if ccxt_task is not None:
                # Head start for the keyless exchange feed: a warm CCXT quote
                # (~0.4s) answers without spending a keyed-provider credit. A
                # cold CCXT load still falls through to the keyed chain fast.
                done, _ = await asyncio.wait({ccxt_task}, timeout=CCXT_QUOTE_HEADSTART)
                if done:
                    try:
                        ccxt_result = ccxt_task.result()
                    except asyncio.CancelledError:
                        current = asyncio.current_task()
                        if current is not None and current.cancelling():
                            raise
                        ccxt_result = None
                    except Exception:  # pragma: no cover - defensive
                        ccxt_result = None
                    ccxt_task = None
                    if ccxt_result:
                        c_bars, exchange = ccxt_result
                        bars, source, meta = c_bars, "ccxt", {"ccxtExchange": exchange}
            if not bars:
                bars, source, meta = await _provider_chart(
                    symbol,
                    "1d",
                    lookback_days=QUOTE_LOOKBACK_DAYS,
                    short_circuit=True,
                )
            if not bars and ccxt_task is not None:
                # Same fallback order as the chart series: keyed -> CCXT -> Yahoo -> synthetic.
                try:
                    ccxt_result = await ccxt_task
                except asyncio.CancelledError:
                    # Only re-raise a real cancellation of this request; a stray
                    # CancelledError from shared ccxt state degrades to no-CCXT.
                    current = asyncio.current_task()
                    if current is not None and current.cancelling():
                        raise
                    logger.debug("CCXT fallback internally cancelled for %s", symbol)
                    ccxt_result = None
                except Exception:  # pragma: no cover - defensive
                    ccxt_result = None
                ccxt_task = None
                if ccxt_result:
                    c_bars, exchange = ccxt_result
                    bars, source, meta = c_bars, "ccxt", {"ccxtExchange": exchange}
        finally:
            if ccxt_task is not None and not ccxt_task.done():
                ccxt_task.cancel()
                try:
                    await asyncio.gather(ccxt_task, return_exceptions=True)
                except Exception:  # pragma: no cover - defensive
                    pass
        if not bars and yahoo_allowed() and _yahoo_covers(info):
            try:
                raw = await asyncio.wait_for(
                    _fetch_yahoo_raw(info["yahoo"], "1d", "1mo"), timeout=YAHOO_TIMEOUT
                )
            except Exception:
                raw = None
            if raw:
                raw_bars, ymeta = raw
                shaped = _shape_bars(raw_bars, "1d", {}, info)
                if shaped:
                    bars, source, meta = shaped, "yahoo", ymeta
        used_last_good = False
        good = _last_good_series(symbol, "1d")
        if bars and good is not None and _prefer_last_good_series(good, bars):
            bars, source, meta, _age = good
            used_last_good = True
        elif bars and source in LIVE_SOURCES:
            _remember_last_good(symbol, "1d", bars, source, meta)
        elif not bars:
            if good is not None:
                bars, source, meta, _age = good
                used_last_good = True
            else:
                bars = synthetic_chart_bars(
                    symbol, "1d", 22, base_price=_fallback_base_price(symbol)
                )
                meta = {}
        live = source in LIVE_SOURCES
        payload = _build_payload(info, "1d", bars, source, meta)
        if used_last_good:
            payload["delayed"] = True
            payload["stale"] = True
            payload["fallback"] = "last_good"
        await _refine_quote_with_finnhub(payload, info)
        await _ensure_current_session_bar(payload, info)
        q = payload["quote"]
        # Yahoo's free futures/commodity prints (GC=F, CL=F) are delayed. Daily
        # bars still carry today's date, so the day-level freshness check alone
        # cannot reveal that lag on quote rows.
        is_yahoo_futures = source == "yahoo" and info.get("asset_class") == "commodity"
        row = {
            "symbol": symbol,
            "name": payload["name"],
            "category": payload["category"],
            "asset_class": payload["asset_class"],
            "price": q["price"],
            "change": q["change"],
            "change_pct": q["change_pct"],
            "prev_close": q["prev_close"],
            "volume": q["volume"],
            "source": payload["source"],
            "live": live,
            "delayed": bool(payload.get("delayed") or is_yahoo_futures),
            "stale": bool(payload.get("stale")),
            "market_closed": bool(payload.get("market_closed")),
            "updated_at": int(q.get("updated_at") or payload.get("fetched_at") or time.time()),
            "spark": [round(float(b["close"]), 6) for b in payload["bars"][-22:]],
            "precision": payload["precision"],
            "currency": payload["currency"],
            "source_preference": source_pref,
        }
        if _is_spot_gold(info):
            last_key = _bar_day_key(payload["bars"][-1].get("time")) if payload["bars"] else None
            if last_key:
                row["session_date"] = last_key
        if not live:
            quote_ttl = 5.0
        elif row["delayed"]:
            quote_ttl = 4.0
        else:
            # Live rows are refreshed by the streaming tick overlay on every
            # poll, so the underlying daily bars can be cached longer. This
            # keeps watchlist quote polls from burning a free keyed feed's
            # per-minute credit budget (Twelve Data free = 8 credits/minute)
            # that charts need.
            quote_ttl = 45.0
        _cache_set(key, row, quote_ttl)
        return _apply_tick_to_quote_row(row, info, source=source_pref)


async def get_quotes(symbols: List[str], source: str = "auto") -> List[Dict[str, Any]]:
    clean: List[str] = []
    for raw in symbols:
        try:
            sym = validate_symbol(raw)
        except ValueError:
            continue
        if sym not in clean:
            clean.append(sym)
    source_pref = _normalize_source_choice(source)
    clean = clean[:MAX_QUOTE_SYMBOLS]
    if not clean:
        return []
    sem = asyncio.Semaphore(QUOTE_CONCURRENCY)

    async def _one(sym: str) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                return await _fetch_quote(sym, source=source_pref)
            except asyncio.CancelledError:
                # Never let an internal cancellation escape into the batch:
                # Starlette turns an endpoint CancelledError into an opaque
                # "No response returned." 500. A real request cancel re-raises.
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                logger.debug("quote internally cancelled for %s", sym)
                return None
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("quote failed for %s: %s", sym, mask_secret(str(exc)))
                return None

    results = await asyncio.gather(*(_one(s) for s in clean))
    return [r for r in results if r]


# --------------------------------------------------------------------------- #
# Screener
# --------------------------------------------------------------------------- #
def _sma_last(closes: List[float], period: int) -> Optional[float]:
    if len(closes) < period or period <= 0:
        return None
    return sum(closes[-period:]) / period


def _rsi_last(closes: List[float], period: int = 14) -> Optional[float]:
    """Wilder RSI of the latest close."""
    if len(closes) <= period:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + (d if d >= 0 else 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + (-d if d < 0 else 0.0)) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _pct_change(closes: List[float], lookback: int) -> Optional[float]:
    if len(closes) <= lookback:
        return None
    base = closes[-1 - lookback]
    if base == 0:
        return None
    return (closes[-1] / base - 1.0) * 100.0


def _screener_row(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    bars = payload.get("bars") or []
    if len(bars) < 30:
        return None
    closes = [float(b["close"]) for b in bars]
    volumes = [float(b.get("volume") or 0.0) for b in bars]
    price = float(payload["quote"]["price"])
    sma20 = _sma_last(closes, 20)
    sma50 = _sma_last(closes, 50)
    sma200 = _sma_last(closes, 200)
    rsi = _rsi_last(closes, 14)
    avg_vol = sum(volumes[-21:-1]) / 20.0 if len(volumes) >= 21 else 0.0
    vol_ratio = (volumes[-1] / avg_vol) if avg_vol > 0 else None

    trend = "sideways"
    if sma20 is not None and sma50 is not None:
        if price > sma20 > sma50:
            trend = "up"
        elif price < sma20 < sma50:
            trend = "down"

    def _r(v: Optional[float], nd: int = 4) -> Optional[float]:
        return round(v, nd) if v is not None else None

    return {
        "symbol": payload["symbol"],
        "name": payload["name"],
        "category": payload["category"],
        "price": payload["quote"]["price"],
        "change": payload["quote"]["change"],
        "change_pct": payload["quote"]["change_pct"],
        "perf_1w": _r(_pct_change(closes, 5), 2),
        "perf_1m": _r(_pct_change(closes, 21), 2),
        "perf_3m": _r(_pct_change(closes, 63), 2),
        "volume": volumes[-1],
        "vol_ratio": _r(vol_ratio, 2),
        "rsi": _r(rsi, 1),
        "sma20": _r(sma20),
        "sma50": _r(sma50),
        "sma200": _r(sma200),
        "trend": trend,
        "source": payload["source"],
        "live": bool(payload["live"]),
        "precision": payload["precision"],
    }


SCREENER_YAHOO_RANGE = "1y"  # >=250 daily bars: enough for SMA200 and 3M performance
SCREENER_CONCURRENCY = 8


async def _get_screener_payload(symbol: str) -> Dict[str, Any]:
    """Compact daily payload for screener rows.

    Uses a 1-year Yahoo range instead of the 10-year chart range: the response
    and parse are ~10x smaller, which keeps an uncached 50-symbol screener
    build fast, while still covering every lookback the screener computes
    (SMA200, 3-month performance, RSI14, 20-day volume average).
    """
    symbol = validate_symbol(symbol)
    info = describe(symbol)
    live_feed.note_interest(info)
    _note_tape_interest(info)
    key = f"screener-series:{symbol}"
    cached = _cache_get(key)
    if cached is not None:
        return _apply_live_tick(cached, info)
    bars, source, meta = await _provider_chart(
        symbol,
        "1d",
        lookback_days=SCREENER_LOOKBACK_DAYS,
        # Screener rows only need ~1 year of daily bars for SMA200/3M/RSI, so
        # the first current real-time series with enough bars (>= SMA200) wins
        # instead of fanning out to every delayed vendor (and dead hosts) per symbol.
        short_circuit=True,
        short_circuit_min_bars=200,
    )
    if not bars and yahoo_allowed() and _yahoo_covers(info):
        try:
            raw = await asyncio.wait_for(
                _fetch_yahoo_raw(info["yahoo"], "1d", SCREENER_YAHOO_RANGE), timeout=YAHOO_TIMEOUT
            )
        except Exception:
            raw = None
        if raw:
            raw_bars, ymeta = raw
            shaped = _shape_bars(raw_bars, "1d", {}, info)
            if shaped:
                bars, source, meta = shaped, "yahoo", ymeta
    if not bars and info["asset_class"] == "crypto":
        try:
            c_bars = await asyncio.wait_for(
                _ccxt_chart(symbol, "1d", max_bars=SCREENER_LOOKBACK_DAYS), timeout=CCXT_TIMEOUT
            )
        except Exception:  # pragma: no cover - defensive
            c_bars = None
        if c_bars:
            bars, source, meta = c_bars, "ccxt", {"ccxtExchange": _LAST_CCXT_EXCHANGE}
    used_last_good = False
    good = _last_good_series(symbol, "1d")
    if bars and good is not None and _prefer_last_good_series(good, bars):
        bars, source, meta, _age = good
        used_last_good = True
    elif bars and source in LIVE_SOURCES:
        _remember_last_good(symbol, "1d", bars, source, meta)
    elif not bars:
        if good is not None:
            bars, source, meta, _age = good
            used_last_good = True
        else:
            bars = synthetic_chart_bars(
                symbol, "1d", SYNTH_BARS, base_price=_fallback_base_price(symbol)
            )
            source, meta = "synthetic", {}
    payload = _build_payload(info, "1d", bars, source, meta)
    if used_last_good:
        payload["delayed"] = True
        payload["stale"] = True
        payload["fallback"] = "last_good"
    await _refine_quote_with_finnhub(payload, info)
    await _ensure_current_session_bar(payload, info)
    if not payload["live"]:
        series_ttl = 5.0
    elif payload.get("delayed"):
        series_ttl = 4.0
    else:
        series_ttl = 30.0
    _cache_set(key, payload, series_ttl)
    return _apply_live_tick(payload, info)


async def get_screener(category: str = "stocks", limit: int = 40) -> Dict[str, Any]:
    category = (category or "stocks").strip().lower()
    if category not in CATALOG_GROUPS:
        raise ValueError(f"Unknown category. Use one of: {', '.join(CATEGORY_LABELS)}")
    limit = int(limit)
    if limit < 1 or limit > MAX_SCREENER_SYMBOLS:
        raise ValueError(f"limit must be between 1 and {MAX_SCREENER_SYMBOLS}")
    key = f"screener:{category}"
    cached = _cache_get(key)
    if cached is None:
        symbols = [s for s, _ in CATALOG_GROUPS[category]][:MAX_SCREENER_SYMBOLS]
        sem = asyncio.Semaphore(SCREENER_CONCURRENCY)

        async def _row(sym: str) -> Optional[Dict[str, Any]]:
            async with sem:
                try:
                    payload = await _get_screener_payload(sym)
                    return _screener_row(payload)
                except Exception as exc:  # pragma: no cover - defensive
                    logger.debug("screener row failed for %s: %s", sym, mask_secret(str(exc)))
                    return None

        rows = [r for r in await asyncio.gather(*(_row(s) for s in symbols)) if r]
        live_any = any(r["live"] for r in rows)
        cached = {
            "category": category,
            "label": CATEGORY_LABELS[category],
            "rows": rows,
            "generated_at": int(time.time()),
        }
        final_ttl = 15.0 if live_any else 5.0
        _cache_set(key, cached, final_ttl)
    return {**cached, "rows": cached["rows"][:limit], "total": len(cached["rows"])}
