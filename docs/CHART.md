# Chart Terminal

The Chart Terminal is OmniTrader's built-in TradingView-style workspace. It is
part of the same single-page app and the same API process — there is no separate
site, no embedded third-party chart, and no proprietary TradingView assets.

- Route: `/chart` (`/chart?symbol=AAPL` deep-links work and are shareable)
- Charting engine: `lightweight-charts` 5.4.0 (Apache-2.0) + our own canvas
  overlay for drawings, Fibonacci levels, position tools, freehand brush,
  object management and selection handles.
- Data is **read-only**: the workspace never writes orders or positions.

---

## 1. Where the data comes from (global feed chain)

Every response carries a `source` and a `live` flag. The badge in the chart
header and in the top bar shows the **provenance of the series on screen**:

| Badge | Meaning |
|---|---|
| `LIVE · YAHOO` | Bars came from Yahoo Finance's global feed (keyless default; **skipped** when `DATA_FEED_POLICY=official`) |
| `LIVE · POLYGON` | Bars came from Massive (formerly Polygon.io) — the source id and badge stay `POLYGON` |
| `LIVE · TWELVEDATA` | Bars came from Twelve Data (global equities/ETFs, forex, crypto) |
| `LIVE · ALPACA` | Bars came from Alpaca Market Data (US stocks/ETFs, USD crypto) |
| `LIVE · TIINGO` / `LIVE · ALPHAVANTAGE` | Bars came from the configured Tiingo (daily) or Alpha Vantage (native intraday/daily) feed |
| `LIVE · CCXT` | Crypto bars came from a spot exchange via CCXT (direct venue API) |
| `LIVE · SWISSQUOTE` | Streaming ticks came from Swissquote's public BBO (~2 s keyless spot metals + FX; bid/ask mid with ms exchange timestamps) |
| `LIVE · CNBC` / `LIVE · GOLDAPI` | Streaming ticks came from the keyless fallback tape (CNBC quote cache / gold-api.com spot metals) |
| `SYNTHETIC DATA` | No upstream answered — deterministic simulator, **never** live prices |

**Keyless real-time FX + spot metals.** The backend polls Swissquote's public
BBO every 2 s for interested symbols (up to 24 per cycle: XAUUSD, XAGUSD,
XPTUSD, XPDUSD and supported FX pairs) and stores bid/ask + mid in the tick
store. `swissquote` is an explicit pinned source; `keyless` / `auto` include it
first, then CNBC and gold-api as fallbacks. The headline tick is only replaced
by a print with a newer exchange timestamp, so a sparse/stale Twelve Data
print can never freeze gold while spot moves. Twelve Data WebSocket ticks
remain an optional keyed upgrade and Twelve Data continues to serve OHLCV
history. Public third-party quotes are indicative and can differ slightly from
your broker's executable prices.

`LIVE · YAHOO` does **not** mean "only Yahoo exists". It means *this* series was
served by Yahoo. Two policies control the order:

```
balanced (default):  keyed providers  →  Yahoo Finance  →  CCXT exchanges  →  simulator
official policy:     keyed providers  →  CCXT exchanges  →  simulator

keyed providers, in priority order:
  Massive (Polygon.io)  →  Twelve Data  →  Alpaca  →  Tiingo  →  Alpha Vantage
```

Set `DATA_FEED_POLICY=official` in `backend/.env` to drop the unofficial Yahoo
feed (and OpenBB/yfinance in the trading engine). Keyed providers are only
contacted when their credentials exist; with no keys, `official` mode falls
straight to CCXT for crypto and the labelled simulator for everything else.

Notes:

- **No keyless official global stock/ETF/FX/indices/futures feed exists.**
  Stable coverage comes from documented, licensed/keyed APIs or direct exchange
  APIs: Massive (Polygon.io) for US equities/ETFs, **forex + spot metals
  (`C:EURUSD`, `C:XAUUSD`) and crypto**, Twelve Data for global equities/FX,
  Alpaca for US equities/ETFs and `BASE/USD` crypto, Tiingo for end-of-day
  equities and FX (incl. spot metals), Alpha Vantage for equities/FX/crypto, and CCXT for crypto spot
  venues. Every keyed provider is tried in priority order; among keyed feeds the
  one with current bars that best covers the requested lookback wins, so the
  badge and the bars come from the feed that actually produced the series.
  **A current keyed series is authoritative and is never handed off to the
  keyless Yahoo feed** (whose shape, history caps and availability can change):
  Yahoo is consulted only when no keyed feed answered, or its only answer was
  stale. So gold (`XAUUSD`), major FX, US stocks and crypto are served by
  Massive/Alpaca/Twelve Data/CCXT; indices and futures — which have no free
  keyed entitlement — are the main symbols that still reach Yahoo. Free vendor
  plans can still cap history (Massive's delayed tier returns the last ~2 years
  of daily aggregates and paginates hourly results), so the keyed chain keeps
  the longest available keyed slice rather than jumping to a longer Yahoo one.
  Quote and screener lookups accept the first current provider because they need
  only recent bars.
- **Symbol search is global, not a fixed popular list.** `GET /api/chart/search`
  searches the curated catalog plus live provider search (Massive/Polygon
  reference tickers, Twelve Data `symbol_search`, Finnhub, Yahoo) and can browse
  full Twelve Data category reference lists (US stocks, ETFs, forex pairs,
  cryptocurrencies) when a category tab is selected; if those Twelve Data
  credits are exhausted it falls back to Massive/Polygon US listed tickers and
  Finnhub crypto/forex symbol lists, so categories stay browsable. Discovered symbols are
  kept in memory so the chart header shows their real name/category/currency
  (e.g. `SAP.DE` → “SAP SE”), and foreign venues map to the same Yahoo-style
  suffix the chart adapters already use.
- **Spot metals are first-class symbols.** `XAUUSD` (Gold Spot / U.S.
  Dollar), `XAGUSD`, `XPTUSD` and `XPDUSD` are curated and typed as forex
  metal pairs, so Twelve Data is asked for `XAU/USD` before anything else and
  the badge stays `LIVE · TWELVEDATA`. A metal pair can never be typed as
  crypto, even when an exchange's crypto reference list also carries it
  (`XAU/USD`, `XAU-USD`). Yahoo remains a balanced-policy last resort only (and
  has no `XAUUSD=X`; if it is ever reached, the matching futures contract is
  used rather than silently showing nothing).
- **The curated catalog already spans every market family** (236 rows:
  50 stocks, 33 ETFs, 35 crypto, 61 forex incl. metals, 31 indices,
  26 commodities), so the picker tabs — and their counts — stay stable without
  a provider round-trip; live search extends it. Curated names are
  authoritative, so a provider's contract label (Yahoo's “Gold Feb 27” for
  `XAUUSD`) never replaces the canonical instrument name in the chart header.
- **Keyed responses are validated before use.** Each provider client
  (`providers.py`) drops malformed rows (missing fields, non-finite or
  non-positive prices, negative volume), normalizes high/low around open/close,
  de-duplicates by timestamp and sorts ascending. A vendor error payload, an
  HTML/JSON shape change or an HTTP error returns `None` so the chain falls
  through cleanly instead of drawing corrupt candles.
- **Provider coverage is honest:** Alpaca covers US-listed stocks/ETFs
  (`ALPACA_DATA_FEED=iex` by default — the free IEX feed; `sip` only if your
  Alpaca data plan includes it) and USD crypto pairs only. Tiingo is used for
  daily charts only (`1d`). Alpha Vantage is only asked for native intervals
  (`1m`…`1h`, `1d`). Twelve Data maps US tickers as-is, international listings
  as `symbol=<local>&exchange=<venue>` (e.g. `0700.HK` → `0700` on `HKEX`,
  `SAP.DE` → `SAP` on `XETR`), FX as `EUR/USD` and crypto with a slash; indices
  and futures return no mapping and fall through. Massive requests
  `https://api.massive.com` first and falls back to `https://api.polygon.io`;
  existing Polygon keys keep working.
- **`4h` is built from hourly bars** upstream (resampled client-side to 4-hour
  buckets), the same way for every provider and for Yahoo. **`45m`** is built
  the same way from 15-minute bars (3 × 15m, UTC buckets; 09:30 ET session
  anchor for US equities).
- **Yahoo is genuinely global** (keyless, balanced policy only): equities/ETFs
  on worldwide exchanges via suffixes (`.L`, `.DE`, `.PA`, `.T`, `.HK`, `.SS`,
  `.AX`, …), indices (`^GSPC`, `^N225`, `^FTSE`), futures (`GC=F`, `CL=F`),
  FX (`EURUSD=X`) and crypto.
- **CCXT is multi-venue** and calls each venue's public exchange API directly:
  Binance, Kraken, Coinbase, Bybit, OKX, KuCoin are tried in turn until one
  answers, and the badge shows the venue that produced the bars (e.g.
  `exchange: KRAKEN`). Chart requests page forward across the venue's 1000-bar
  response cap so daily crypto charts can also expose multi-year history instead
  of stopping at the most recent ~1000 candles.
- **Quotes and screener rows follow the same chain** as charts (compact
  1-month / 1-year ranges for speed; keyed providers first, Yahoo only when the
  policy allows it, then CCXT crypto, then synthetic). When Finnhub is
  configured it refines the quote's last price for US-style tickers; the OHLCV
  series is untouched.
- The **simulator** is seeded per symbol and reproducible, so backtests and UI
  demos work offline. It is always labelled synthetic.

### Feed inventory API

`GET /api/chart/sources` returns the feeds this install can actually use:

```json
{
  "order": "keyed providers -> yahoo -> ccxt -> synthetic",
  "feed_policy": "balanced",
  "configured_keyed": ["polygon"],
  "live_data_enabled": true,
  "sources": [
    {"id": "polygon", "label": "Massive (formerly Polygon.io)", "kind": "keyed", "configured": true, "enabled": true,
     "official": true, "policy_blocked": false,
     "asset_classes": ["stock", "etf", "index", "forex", "crypto"], "coverage": "...", "note": ""},
    {"id": "twelvedata", "label": "Twelve Data", "kind": "keyed", "configured": false, "enabled": false,
     "official": true, "policy_blocked": false, "...": "..."},
    {"id": "alpaca", "label": "Alpaca Market Data", "kind": "keyed", "configured": false, "enabled": false,
     "official": true, "policy_blocked": false, "...": "..."},
    {"id": "yahoo", "label": "Yahoo Finance (unofficial)", "kind": "keyless", "configured": true, "enabled": true,
     "official": false, "policy_blocked": false,
     "note": "Unofficial keyless endpoint — can rate-limit or change shape; configure a keyed feed for stability", "...": "..."},
    {"id": "ccxt", "label": "CCXT crypto exchanges", "kind": "keyless", "configured": true, "enabled": true,
     "official": true, "policy_blocked": false, "...": "..."},
    {"id": "synthetic", "label": "Deterministic simulator", "kind": "fallback", "configured": true, "enabled": true,
     "official": false, "policy_blocked": false, "...": "..."}
  ]
}
```

After the historical providers the response also appends the live streaming
venues (`binance`, `bybit`, `okx` and `keyless_tape`, labelled **Keyless tape
(Swissquote + CNBC + gold-api)**) that power the multi-chart live source
selector.

Under `DATA_FEED_POLICY=official` the response reports `"feed_policy":
"official"`, `"order": "keyed providers -> ccxt -> synthetic"`, and Yahoo has
`"enabled": false`, `"policy_blocked": true` with a note explaining why. The UI
turns that into an amber `blocked · Excluded by DATA_FEED_POLICY=official` chip
in the symbol picker and Watchlist → Details instead of implying Yahoo is in use.

The UI reads this once per session and renders it in:

- the symbol picker footer (`Global feeds` chips),
- the badge tooltip (provenance + fallback chain),
- **Watchlist → Details → Global data feeds** (per-feed status).

To add a credentialed feed: open **Settings → Data & Brokers**, paste the key
into the masked field and press **Save**. The API writes it to `backend/.env`,
hot-reloads the shared settings and `/api/chart/sources` immediately shows the
feed as `enabled`. Each card also has a **Test** button that runs a read-only
probe (one AAPL request for data vendors, account summary for brokers).

CLI alternative:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_api_keys.ps1 -Prompt
# or: .\scripts\setup_api_keys.ps1 -TwelveDataKey "..."
```

Raw keys are never returned by the API — only `••••1234`-style masks. The
paper-only / live-trading locks are never modified by this flow.

| Feed | Env var | Covered classes / notes |
|---|---|---|
| Massive (formerly Polygon.io) | `POLYGON_API_KEY` | stock, ETF, index, forex, crypto; `api.massive.com` with `api.polygon.io` fallback |
| Twelve Data | `TWELVEDATA_API_KEY` | global stock/ETF (exchange-qualified), forex, crypto; free plan is credit-limited |
| Alpaca Market Data | `ALPACA_API_KEY` + `ALPACA_SECRET`, `ALPACA_DATA_FEED` (default `iex`) | US stock/ETF (`iex` free / `sip` paid), `BASE/USD` crypto; reuses the broker keys |
| Tiingo | `TIINGO_TOKEN` | stock, ETF (daily only) |
| Alpha Vantage | `ALPHAVANTAGE_KEY` | stock, ETF, forex, crypto (native intraday `1m`…`1h` + daily only) |
| Finnhub | `FINNHUB_API_KEY` | real-time quote refinement (US-style tickers) |
| Yahoo Finance (unofficial) | none (default; skipped with `DATA_FEED_POLICY=official`) | stock, ETF, index, commodity, forex, crypto |
| CCXT exchanges | none | crypto spot OHLCV via direct exchange APIs |
| OpenBB Platform | `ENABLE_OPENBB=true`, `OPENBB_URL` | self-hosted aggregator (trading engine only; skipped under official policy) |
| Deterministic simulator | always available | offline fallback; never badged live |

| Setting | Default | Meaning |
|---|---|---|
| `ENABLE_LIVE_DATA` | `true` | `false` disables all network feeds (synthetic only) |
| `DATA_FEED_POLICY` | `balanced` | `balanced` = keyed → Yahoo → CCXT → synthetic; `official` = keyed → CCXT → synthetic (Yahoo/OpenBB skipped) |
| `ALPACA_DATA_FEED` | `iex` | Alpaca US-equity data feed: `iex` (free) or `sip` (paid) |

---

## 2. API

All endpoints require a bearer token and are rate limited
(`RATE_LIMIT_PER_MINUTE`, default 60/min per IP).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/chart/catalog` | Categories, symbols, intervals |
| GET | `/api/chart/ohlcv?symbol=&interval=&limit=` | Bars + quote + provenance |
| GET | `/api/chart/quotes?symbols=a,b,c` | Batch quotes (≤40) with sparklines |
| GET | `/api/chart/screener?category=&limit=` | Screener rows (≤60) |
| GET | `/api/chart/sources` | Global feed inventory |

Wire format (`ohlcv`):

```jsonc
{
  "symbol": "AAPL", "name": "Apple Inc.", "exchange": "NMS",
  "interval": "1d", "source": "yahoo", "live": true,
  "precision": 2,
  "bars": [{"time": "2026-12-15", "open": 332.21, "high": 333.37, "low": 327.63, "close": 327.68, "volume": 39660000}],
  "quote": {"price": 327.68, "change": -4.99, "change_pct": -1.5, "prev_close": 332.67, "...": "..."},
  "fetched_at": 1797378000
}
```

- `time` is `YYYY-MM-DD` for `1d`/`1w`/`1M` and a **unix seconds integer** for
  every intraday interval (including `45m` and `4h`).
- `prev_close` is the previous **session** close: Yahoo's meta value when valid,
  otherwise the prior UTC day's close, otherwise the prior bar. Yahoo's
  `chartPreviousClose` (the close before the requested range starts) is never
  used — that bug produced −70 % "daily changes" on 10-year ranges.
- Intervals: `1m 5m 15m 30m 45m 1h 4h 1d 1w 1M` (`45m` is resampled from `15m`,
  `4h` from `1h`).
- `source` is the true upstream id (`polygon`, `twelvedata`, `alpaca`, `tiingo`,
  `alphavantage`, `yahoo`, `ccxt`, `synthetic`); `live` is `true` only when the
  bars are genuine upstream data (never for the simulator). `exchange` carries
  the venue/upstream label (`TWELVEDATA`, `ALPACA`, `POLYGON`, `KRAKEN`, `NMS`, …).
- Symbols are validated against `^[A-Z0-9^][A-Z0-9./=\-^]{0,23}$` (no path or
  query injection); invalid symbols return `400`, unknown intervals `400`,
  out-of-range limits `422`.

---

## 3. Workspace

- **Top bar**: symbol picker, timeframes, chart type (candles / bars / line /
  area), indicators, alert shortcut, live price + badge, refresh, snapshot,
  fullscreen. The timeframe strip keeps its full width (scrolls only when the
  row itself is narrower than the buttons) and secondary readouts collapse or
  wrap onto a second row on narrow screens instead of hiding the timeframes.
- **Drawing toolbar** (left, scrollable groups): cursor, trend, ray, extended
  line, horizontal ray, arrow, horizontal, vertical, rectangle, ellipse,
  parallel channel, Andrew's pitchfork, Fib retracement, trend Fib extension,
  Fib channel, freehand brush, long/short position, measure, text. Magnet mode,
  colour, line width, undo, redo, clear, and an object-tree toggle with a count.
- **Object tree** (`O`): every drawing on the current symbol/timeframe, with
  show/hide, lock/unlock, select and delete. Locked objects cannot be dragged or
  deleted from the canvas; hidden objects stay persisted but are not rendered.
- **Chart**: candlesticks + volume overlay, indicator overlays and sub-panes,
  alert price lines, drawings, crosshair legend with OHLC/volume and live
  indicator values.
- **Bottom panel**: Screener · Technicals · Alerts (technicals open by default).
- **Watchlist** (right, ≥lg): quotes with sparklines, details tab with feed
  status, add/remove (max 40).

### Indicators

Registry-driven (own math, no vendor code): SMA, EMA, WMA, HMA, VWMA, Bollinger,
Keltner, Donchian, ATR, RSI, MACD, Stochastic, Stoch RSI, KDJ, CCI, Williams %R,
ROC, momentum, ADX/DMI, OBV, volume MA, VWAP, Supertrend, Ichimoku, PSAR,
pivots, and more. Defaults: EMA 20, SMA 50, RSI 14. Adding/removing/parameter
edits update the badge count, legend, overlays and sub-panes live.

The **Technicals** tab is a fixed 22-indicator evaluation set (moving averages,
oscillators, pivots) with a TradingView-style gauge and Buy/Neutral/Sell
counts. It is labelled a heuristic, not investment advice.

### Alerts

- Create with **Crossing above** (price must be above current) or **Crossing
  below** (price must be below current); invalid levels show a toast and are
  rejected.
- Evaluated every 15 s against the latest quote; a hit stamps `triggeredAt` /
  `triggeredPrice`, fires an in-app toast and (if granted) a browser notification.
- Triggered alerts are kept for review; **Clear triggered** removes only those.
- Persisted in `localStorage` under `omnitrader_chart_alerts_v1`.

### Drawings

- Anchors are stored as `{offset, price}` where `offset = logical bar index −
  last bar`, so drawings stay pinned to price/time while you pan, zoom, change
  timeframe data, or reload.
- Persisted per symbol + interval:
  `omnitrader_chart_drawings_v1:{symbol}:{interval}`.
- Select (cursor tool), drag to move, double-click text to edit, delete, undo /
  redo (100 steps), clear all.
- Tools: trend/ray/extended/horizontal-ray/arrow, hline/vline, rectangle,
  ellipse, parallel channel, pitchfork, Fib retracement (0–1.618), Fib extension
  (0–2.618 from the C point), Fib channel (7 levels), freehand brush (click &
  drag), long/short position boxes with entry/target/stop percentages and R:R,
  measure (Δprice, Δ%, bar count), and text notes.
- Fib/extension/channel tools shade alternating bands and label each level with
  its price. Position tools colour reward green and risk red.
- Visibility/lock live on the drawing object and are toggled from the object
  tree; both survive reloads. Locked objects are skipped by hit-testing and by
  the Delete shortcut.

### Persistence keys

| Key | Content |
|---|---|
| `omnitrader_chart_state_v1` | `{symbol, interval, chartType}` |
| `omnitrader_watchlist_v1` | Symbol list (max 40) |
| `omnitrader_chart_alerts_v1` | Alerts incl. triggered state |
| `omnitrader_chart_drawings_v1:{symbol}:{interval}` | Drawings per view |

### Keyboard

| Key | Action |
|---|---|
| `Ctrl+Z` / `Ctrl+Shift+Z` / `Ctrl+Y` | Undo / redo / redo |
| `Delete` / `Backspace` | Delete selected drawing (refused when locked) |
| `Esc` | Cancel tool / clear selection / close modal |
| `O` | Toggle the object tree |
| `F` | Toggle fullscreen |
| `↑` `↓` `Enter` `Esc` | Symbol picker navigation / open / close |

---

## 4. Performance & caching

- Upstream clients are shared per event loop (one `httpx` client for Yahoo, one
  CCXT client per exchange), so keep-alive TLS is reused (~0.8 s vs ~5 s per
  request under concurrency). `close_chart_clients()` runs on shutdown.
- Keyed provider calls use `DATA_TIMEOUT_SECONDS` (default 10 s), disable HTTP
  redirects, and return `None` on any HTTP/shape failure so the next feed in the
  chain is tried; results are cached by symbol + interval like Yahoo.
- Caches: bars 30 s – 15 min by interval (synthetic 120 s), quotes 20 s live /
  60 s synthetic, screener rows 60 s live / 240 s synthetic, screener series
  cached separately under `screener-series:{symbol}` using a 1-year range.
- The symbol picker, quotes and alerts poll every 20 s / 15 s and skip while the
  tab is hidden.

## 5. Known limitations

- **No keyless official global market-data feed exists** for stocks/ETFs,
  indices, FX and futures. Yahoo is an unofficial endpoint and can rate-limit or
  change shape. For stable coverage configure a documented keyed provider
  (Twelve Data, Massive/Polygon, Alpaca, Tiingo, Alpha Vantage) and set
  `DATA_FEED_POLICY=official` if you want Yahoo to be excluded entirely; the
  chain then falls through keyed providers → CCXT → the labelled simulator.
- **Keyed coverage is vendor-specific.** Alpaca covers US-listed stocks/ETFs
  and `BASE/USD` crypto only; Tiingo is end-of-day only; Alpha Vantage is only
  requested for its native `1m…1h` and daily series; Twelve Data's free plan is
  credit-limited and indices/futures aren't mapped. Unsupported symbols or
  intervals simply fall through to the next feed.
- Alpaca's default `iex` feed is IEX venue data, not the full consolidated SIP
  tape; set `ALPACA_DATA_FEED=sip` only if your Alpaca data plan includes SIP.
- Under `DATA_FEED_POLICY=official` with no keyed provider configured,
  stock/ETF/FX/index/futures charts show `SYNTHETIC DATA` (crypto still uses
  CCXT exchanges). The badge always states which one is on screen.
- Alpha Vantage's free tier is heavily limited (25 requests/day at time of
  writing) and treats `outputsize=full` as a premium feature; the client falls
  back to the latest 100 `compact` bars when the API reports that limit, so
  expect shorter history or fallbacks unless you have a paid plan.
- Yahoo intraday history is limited (1 m ≈ 5 days, 15 m/30 m ≈ 1 month), so the
  earliest bars for those intervals are shorter than the bar cap.
- Fullscreen uses the browser Fullscreen API and needs a real user gesture
  (headless automation cannot enter it).
- The workspace is analysis-only; trading stays in Execution with paper mode
  default and triple-locked live trading.