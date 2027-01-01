# Floating AI Analyzer (browser extension)

The floating analyzer is a Manifest V3 Chrome/Edge extension in
[`extension/`](../extension). It overlays a draggable panel on third-party
chart pages and analyzes the **host chart page's own live feed** for the
instrument on screen: the quote and OHLCV bars that the page itself loads.

> **Paper-only, educational, not investment advice.** No profit is promised,
> no orders are placed, and the extension cannot touch accounts or execution.
> The backend keeps its safety locks (`BROKER=paper`, `PAPER_ONLY=true`,
> `LIVE_TRADING_ENABLED=false`, `EXECUTION_DRY_RUN=true`).

---

## 1. Why it exists and what it does

The panel should show what the chart page actually shows, labelled honestly.
Earlier versions asked the backend for OmniTrader's own live feed and only
detected the symbol on the page. The extension now does the opposite:

1. A **MAIN-world capture bridge** (`content/hostbridge.js`, loaded at
   `document_start` before the page's own scripts) non-blockingly wraps the
   page's `WebSocket`, `fetch` and `XMLHttpRequest` and reads the page's own
   market feed:
   - TradingView's framed `~m~` WebSocket protocol (`qsd`, `du`,
     `timescale_update`, `series_completed`, `series`,
     `quote_fast_symbols`, `symbol_resolved`; outgoing `resolve_symbol`,
     `create_series`/`modify_series`, `quote_create_session`/
     `quote_add_symbols`/`quote_fast_symbols` map session ids to
     symbols/timeframes);
   - generic JSON WebSocket payloads (bar arrays, bar objects, columnar
     `t/o/h/l/c` arrays, quote objects) with symbol/timeframe hints read from
     the payload, URL query or request body, and timeframe inference from bar
     spacing when no hint exists;
   - JSON `fetch`/`XMLHttpRequest` responses (e.g. UDF-style columnar
     history) with URL/body hints.
2. The isolated **content controller** detects the symbol on screen
   (TradingView, HFM, Exness, MT5 WebTrader, HeatCharting adapters plus
   URL/query/DOM/title heuristics, or a manual symbol), asks the bridge for a
   snapshot over `window.postMessage`, keeps **only** the capture group for
   that symbol (preferring the chart symbol), re-validates every bar/quote
   field, caps the payload size, and sends the snapshot to your local
   OmniTrader backend.
3. The backend **`POST /api/analyzer/host-analyze`** validates the snapshot
   strictly and runs the paper-only ensemble/levels engines on the host quote
   and host bars **only**. OmniTrader's own market data is never read for the
   analysis, and news/macro/calendar context is omitted in host mode.

If the page exposes no usable feed, the panel shows a clear error such as
`Host feed missing for XAUUSD: no live quote or chart bars were captured from
the host page. OmniTrader's own market feed is not used.` and never substitutes
backend data. If the chart is showing a different instrument than the panel's
target symbol, it reports
`Host feed missing for XAUUSD: the host page chart is showing EURUSD, not
XAUUSD.` instead of mixing data across symbols.

A **DOM/title price fallback** exists for pages whose feed cannot be read: if
no bridge quote exists and the visible page text is for the same symbol, the
panel sends that price with `via: "dom"`. The backend marks it
`unverified: true`, never `live`/`fresh`, and the panel ignores it for the
page-text delta and labels it "unverified". No timestamp is fabricated and no
bars are invented.

---

## 2. Backend endpoints

All endpoints require the normal OmniTrader bearer token
(`Authorization: Bearer <token>` from `POST /api/auth/login`). They are
read-only and return no secrets.

### `GET /api/analyzer/status`

Lightweight auth/capability probe used by the extension popup.

```json
{
  "ready": true,
  "paper_only": true,
  "not_investment_advice": true,
  "timeframes": ["1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d", "1w", "1M"],
  "default_timeframes": ["15m", "1h", "4h", "1d"],
  "max_timeframes": 5,
  "horizon_bars": {"default": 5, "min": 1, "max": 30},
  "endpoint": "/api/analyzer/analyze",
  "host_endpoint": "/api/analyzer/host-analyze",
  "host_feed_only": true,
  "disclaimer": "Educational paper-only analysis, not investment advice ..."
}
```

### `POST /api/analyzer/host-analyze`

Request body: `{"snapshot": {...}, "interval": "15m", "horizon": 5,
"timeframes": ["15m", "1h", ...]}`. `horizon` (1–30, default 5) and
`timeframes` are optional; the extension sends `snapshot` + `interval`.

**Snapshot schema** (produced by `content/main.js`):

| Field | Notes |
| --- | --- |
| `version` | `1` |
| `captured_at` | capture time in milliseconds (accepted as s/ms/ISO; clamped) |
| `adapter` | `tradingview`, `hfm`, `exness`, `mt5`, `omnitrader`, `heatcharting` or `generic`; anything else becomes `generic` |
| `page_host` / `page_url` | host and URL with query stripped; sanitized and length-limited |
| `symbol` | normalized symbol (e.g. `XAUUSD`) |
| `display_symbol` | label shown on the page (e.g. `OANDA:XAUUSD`) |
| `quote` | optional object: `price`, `bid`, `ask`, `open`, `high`, `low`, `prev_close`, `change`, `change_pct`, `volume`, `ts`, `updated_at`, `via`, `source_text` |
| `timeframes` | map of timeframe → `{bars, via, source_text, updated_at}` |

Quote validation: invalid/non-positive prices are ignored; if `price` is
absent but valid `bid`+`ask` exist the mid is used; inverted bid/ask are
dropped; missing `change`/`change_pct` are derived from `prev_close` when
possible; invalid or future `updated_at`/`ts` become "age unknown". Quote
`via` is normalized to a small allowlist (`websocket`, `fetch`, `xhr`, `dom`,
`unknown`, …); `via: "dom"` can never be `live`/`fresh` (`unverified: true`).

Bars validation: each timeframe accepts an array of `[ts, o, h, l, c, v?]`
rows or objects; max 2000 raw rows per timeframe (last 1000 kept); `ts` must
be between 2000-01-01 and `now + 300 s`; OHLC must be positive with
consistent high/low; missing/empty volume becomes 0, negative/non-finite
volume is rejected; timestamps must be strictly increasing; at most 32
timeframe entries and max 2000 bars raw per entry; unknown/duplicate timeframe
keys raise; empty-bar timeframes are skipped.

**What is analyzed**:

- **Timeframe selection**: the requested `interval` (focus) first, then the
  requested list, then defaults `15m, 1h, 4h, 1d`, then any other host-provided
  timeframes, capped at 5 (focus always included).
- **Higher-timeframe derivation** happens only from finer host bars where the
  target seconds is an integer multiple of the source seconds (finest source
  preferred; `1M` is never derived). Spot-gold `4h` uses 18:00 ET session
  anchoring; spot-gold `1d` groups by the 18:00 ET session key while generic
  instruments use UTC days; `1w` groups by Monday UTC. Derived frames carry
  `origin: "host_derived"` and `derived_from`.
- **Unavailable frames** are returned with `available: false`,
  `error: "not_provided_by_host"` and an explanatory `note`; the panel shows
  `not on page`.
- **Levels and paper plan** are computed only when the focus timeframe itself
  has host bars; no other timeframe is silently substituted.
- **Live block**: `source: "host_page"`, `host_source` (captured feed label),
  `feed_origin: "host_chart_page"`, `backend_feed_used: false`,
  `price_from: "host_quote" | "host_bars_last_close"`. Status is `live` when
  age ≤ 15 s, `recent` ≤ 120 s, otherwise `stale`; unknown/missing age stays
  `unknown`/stale. `market_closed` is never claimed. If no quote was captured,
  the price is the last close of the host bars (`price_from:
  "host_bars_last_close"`). Bid/ask are included when valid.
- **Signal/consensus, per-timeframe indicators, factors** (multi-timeframe
  trend, focus RSI, focus ADX), **insights**, **notes** and the same panel
  shape as the app analyzer plus `feed_source: "host_page"`,
  `backend_market_data_used: false` and `host_feed` metadata (adapter, page
  host/URL, captured_at, quote meta, per-timeframe origin/bar counts, missing
  frames). The first note always states:
  "Feed source: host chart page only (validated snapshot). OmniTrader's own
  market data was not used for price, bars or levels."
- **Context** (`news`, `macro`, `forex_factory`) is returned unavailable with
  `status: "host_mode"` so only host data drives the read.

**Errors**:

| Condition | HTTP | Detail |
| --- | --- | --- |
| Missing/malformed snapshot, bad interval/horizon/symbol, invalid bars/timeframes | `422` | Short validation message (`detail`, max 240 chars) |
| Snapshot contains no usable quote or bars for a valid request | `422` | `Host feed missing: the page snapshot contained no usable live quote or chart bars. The analyzer will not substitute OmniTrader's own feed.` |
| Serialized payload over 1,500,000 bytes | `413` | `Host snapshot is too large. Limit bars or capture fewer timeframes.` |
| Unexpected internal failure | `502` | Generic `Host analyzer service unavailable` (details only in server logs, masked) |

The legacy `GET /api/analyzer/analyze` endpoint remains available for the
OmniTrader app and API clients (own-feed analysis). The extension **never**
calls it and never falls back to it; the background worker also rejects any
response that is not `feed_source: "host_page"` with
`backend_market_data_used: false`.

---

## 3. Extension architecture

| File | Role |
| --- | --- |
| `manifest.json` | MV3; permissions `storage` + `activeTab` + `scripting`; required host permission only for `http://127.0.0.1:8000/*` and `http://localhost:8000/*`; optional host permissions for custom backends; three top-frame content-script entries on http/https (MAIN-world `content/hostbridge.js` at `document_start`; isolated UI bundle at `document_idle`; isolated live-mirror relay `content/mirror.js` at `document_idle`) |
| `content/hostbridge.js` | MAIN-world capture bridge: non-blocking WebSocket/fetch/XHR hooks, TradingView framed protocol parser, generic JSON bar/quote walker, bounded stores, snapshot responses over `window.postMessage`, and live `__otHostBridge: "live"` quote/bar batches for the chart symbol. No network requests, no `chrome.*` access, no DOM writes |
| `content/mirror.js` | Isolated-world live-mirror relay: forwards host-bridge live batches from chart tabs to the background stream hub (`ot-mirror-source` port) and relays the live stream to the OmniTrader app `/mirror` tab (`ot-mirror-viewer` port). No token, no storage, no backend calls |
| `background.js` | Service worker: the only code that holds the bearer token (in `chrome.storage.session`, in-memory for the browser session) and the only code that calls the backend. Allowed endpoints: `POST /api/auth/login`, `GET /api/health`, `GET /api/analyzer/status`, `POST /api/analyzer/host-analyze`. Refuses non-host responses; no backend-feed fallback; no response cache. Also hosts the in-memory live-mirror stream hub for source/viewer ports (`ot-mirror-source`, `ot-mirror-viewer`) |
| `content/format.js` | Formatting + safe DOM helpers; `safeHttpUrl` allows only http/https; `host_page` source label |
| `content/styles.js` | Shadow-DOM CSS (isolated from host page styles) |
| `content/detect.js` | Symbol normalization (mirrors backend `normalize_symbol`) + site adapters for TradingView, HFM, Exness, MT5 WebTrader, HeatCharting, OmniTrader itself and a generic URL/title heuristic |
| `content/panel.js` | Shadow-DOM floating panel UI (draggable, collapsible, remembers position, refresh countdown, error/auth/loading states); shows "Feed: Host chart page · source · tick", "Host chart page feed only · OmniTrader market feed not used", `not on page` frames |
| `content/main.js` | Per-tab controller: auto-detect (SPA URL/title watcher), manual override, focus timeframe, host-bridge snapshot request + symbol filtering + bar/quote validation + size cap, DOM fallback, refresh loop, storage sync, popup commands |
| `popup.html` / `popup.css` / `popup.js` | Toolbar popup: backend URL + Test connection, sign in/out, show/hide panel on the active tab, preferences (focus timeframe, refresh 8–120 s, auto-detect, show on all websites), permissions request for custom backends. On a `Receiving end does not exist` failure (orphaned content script after extension reload/update, or a tab open before install), it auto-injects the MAIN-world bridge (only if absent) and the isolated UI bundle into the active http/https tab via `chrome.scripting` + the `activeTab` grant, removes stale panel roots, and retries; restricted schemes/web stores show the real error |
| `icons/` | Generated PNG icons (16/32/48/128) |
| `README.md` | Install, usage, troubleshooting, privacy, limitations |

**Host bridge protocol** (same window, top frame only):

- Request: `window.postMessage({__otHostBridge: "request", op: "snapshot",
  requestId}, "*")`.
- Response: `window.postMessage({__otHostBridge: "response", requestId, ok,
  payload}, "*")`. Payload: `{bridge: "ot-hostbridge", version: 1, adapter,
  adapter_label, page_host, page_url, captured_at, chart: {symbol, tf},
  symbols: [...], quotes: [{symbol, price?, bid, ask, open, high, low,
  prev_close, change, change_pct, volume, ts, updated_at, via, source_text,
  priority}], series: [{symbol, tf, bars: [[ts, o, h, l, c, v]], via,
  source_text, updated_at}], stats}`.
- The bridge is guarded by `window.__otHostFeedBridgeV1`; it skips the
  extension's own backend origin (`127.0.0.1`/`localhost` ports 8000/5173),
  non-JSON/event-stream responses, response bodies over ~800 KB and socket
  frames over 1.5 MB, and bounds stored bars (1200 rows per series, 900
  output), series entries (96), quotes (64), symbols (100), JSON nodes
  (6000 per payload) and traversal depth (12).

**Symbol filtering in `content/main.js`**:

- Only quotes/series whose raw symbol normalizes to the panel's target
  symbol are kept; the bridge's `chart.symbol` is authoritative for the chart
  (a chart showing another symbol yields the mismatch error).
- Symbol-less (`""`) capture groups are accepted **only** in auto mode when
  the bridge has no chart symbol and no symbol-tagged capture matched the
  target symbol.
- Quotes prefer the exact chart symbol spelling, then priority and freshness;
  bars from multiple matching sources are merged by timestamp (sorted,
  strictly increasing, latest timestamp wins), with invalid rows removed.
- The snapshot is capped at 1.2 MB (bar history is trimmed newest-first if
  ever needed), below the backend's 1.5 MB limit.

**Live mirror streaming (strictly live feed, `/mirror` app tab)**:

- The app sidebar entry **Extension Live Mirror** routes to `/mirror` (and the
  panel footer links to it as **Live Mirror**). The page has no backend API
  calls and renders only live streamed host-page updates — no snapshots or
  analyzer results.
- `content/hostbridge.js` emits `window.postMessage({__otHostBridge: "live",
  adapter, adapter_label, page_host, page_url, chart_symbol, chart_tf, ts,
  events}, "*")` batched every ~120 ms. Events are
  `{kind: "quote", symbol, quote: {price?, bid, ask, open, high, low,
  prev_close, change, change_pct, volume, ts, updated_at, via, source_text}}`
  or `{kind: "bars", symbol, tf, rows: [[ts, o, h, l, c, v], ...], via,
  source_text}`. Only updates for `store.chart.symbol` are emitted; identical
  consecutive updates are de-duplicated; watchlist/auxiliary symbols are
  ignored. Unlabelled payloads are attributed to `store.chart.symbol` or the
  page-URL fallback symbol (`/chart/CF:XAUUSD` → `XAUUSD`), so HeatCharting
  style unlabelled OHLCV/quote payloads stream correctly.
- Because a host page may stream over a transport the bridge cannot parse
  (binary frames, workers, custom formats), `content/main.js` also samples the
  visible DOM price (~700 ms) and sends changed prices as `ot:mirrorDomTick`.
  The background accepts those honest `via: "dom"` ticks only when no bridge
  live event arrived in the last 3 s, marking the source connected while DOM
  ticks flow; no fake live/bar data is invented.
- The MAIN-world bridge is marked `__otHostFeedBridgeLive` when it supports
  live mirror events. On popup recovery, if the tab still carries an older
  bridge (V1 only, no live marker), the popup reloads the tab once so the
  current bridge is installed at `document_start` and can hook page sockets
  from the start; new tabs/content-script injection preserve a live bridge.
- `content/mirror.js` forwards batches from the chart tab over the
  `ot-mirror-source` port. On the app tab it listens for the page's
  `window.postMessage({__otMirror: "subscribe"})`, opens the
  `ot-mirror-viewer` port, and posts the stream back as
  `{__otMirror: "stream", stream: {sources: [...]}}`; it reconnects and
  reports `{__otMirror: "disconnected"}` when the worker restarts.
- The background stream hub keeps a bounded in-memory live buffer per source
  tab (last 120 quote ticks, last 60 live bar updates, latest bar per
  timeframe, metadata/event counters; source TTL 15 min, max 8 sources),
  throttles viewer broadcasts to ~180 ms, and clears a source on tab close or
  when a fresh page port replaces it. No live data is persisted to storage.
- The `/mirror` UI shows the live quote/BBO, a live tick price chart, live
  quote tape, and live host-bar updates. Its badge is `LIVE STREAM` only when
  the host tab port is connected and an update arrived within 5 s; otherwise
  it honestly shows `IDLE · WAITING FOR HOST UPDATES` or `HOST TAB OFFLINE`;
  without the extension it shows explicit connection steps. No backend feed
  is ever used as fallback.

### Security properties

- **Credentials never touch the page or content scripts.** The password is
  typed only in the popup, forwarded once to the background worker for
  `POST /api/auth/login`, and the field is cleared immediately. The token is
  kept in `chrome.storage.session` (trusted contexts only, cleared when the
  browser closes; removed on Sign out or 401). Content scripts never read the
  auth store and never see `Authorization`.
- **MAIN-world bridge is isolated from extension privileges.** It has no
  `chrome.*` access, cannot use `chrome.storage`, and receives nothing from
  the background worker; it only observes the page's own traffic and answers
  snapshot requests with data that already belongs to the page. It never
  blocks or modifies page requests/responses.
- **No HTML injection.** All dynamic text uses `textContent`/DOM APIs; no
  `innerHTML`, `eval` or inline scripts/handlers (Manifest V3 CSP compliant).
- **Untrusted page input** is re-validated in the content script and again
  strictly in the backend (string/length/number/order/consistency checks)
  before it can reach indicators or the UI. Page strings never become HTML.
- **Read-only allowlist.** The background worker can only call the four
  endpoints above; static tests assert no trading/execution/order/transfer
  endpoint appears anywhere in the extension and that the extension contains
  no reference to the backend-feed analyzer endpoint or its message.
- **Least privilege.** `storage` + `activeTab` only; required host permission
  only for the default local backend. Custom backends require an explicit
  runtime permission grant from the popup.
- **Error hygiene.** HTTP errors are mapped to short generic messages (413,
  422 detail truncated to 180 chars, 401 clears the token); no tokens or raw
  backend payloads are surfaced.

---

## 4. Mounting rules

- The content scripts load on http/https pages (top frame only). The panel
  **mounts automatically only** when the page is a known trading site
  (TradingView, HFM, Exness, MT5 WebTrader, HeatCharting, the OmniTrader chart
  page) or has an explicit URL symbol parameter (`?symbol=EURUSD`).
- On any other site, the panel stays dormant until the user clicks **Show
  panel** in the popup or enables **Show on all websites**.
- The ✕ button hides the panel for that page load; the popup's **Show panel**
  restores it.
- Manual symbol entry locks the panel to that symbol (button shows `MANUAL`);
  clicking **AUTO** returns to page detection. With a manual lock, the host
  chart must still be showing that symbol and the captured data must be
  labelled with it (symbol-less captures are restricted to auto mode);
  otherwise the mismatch/missing error is shown.
- When the host page changes symbol (SPA navigation on TradingView etc.), the
  panel detects the new symbol and re-analyzes. Title-only price ticks are
  collected silently and refresh the page-text delta on the next analysis
  (skipped for unverified DOM prices).

---

## 5. Install & use

See [`extension/README.md`](../extension/README.md) for the step-by-step
unpacked install in Chrome/Edge, troubleshooting and limitations.

Quick version:

1. Start the OmniTrader backend (default `http://127.0.0.1:8000`) and create
   or use a local account.
2. `chrome://extensions` → enable Developer mode → **Load unpacked** →
   select `omnitrader/extension`.
3. Open a trading chart, click the extension icon, **Test connection**, sign
   in, optionally adjust preferences and save.
4. **Reload the trading tab** (the MAIN-world bridge must load at
   `document_start` before the page's scripts); the floating panel appears
   top-right. Drag by the header, collapse with `–`, hide with `✕`.

---

## 6. Limitations (honest)

- **Host feed coverage is page-dependent.** Only JSON text frames/responses
  from `WebSocket`, `fetch` and `XMLHttpRequest` on the top frame are read.
  Binary sockets, Web Workers, `EventSource`/SSE streams, WebTransport, or
  sockets opened before the bridge runs cannot be captured; such pages yield
  only the DOM price fallback (unverified, quote-only) or the "Host feed
  missing" message.
- **Chart bars depend on what the page loaded.** Frames the page did not load
  are `not on page`; derived frames require an integer-multiple finer host
  timeframe and `1M` is never derived; very short history can leave indicators
  or the strict filter unavailable.
- **DOM fallback is approximate and unverified.** It reflects displayed page
  text (DOM selectors or title), has no feed timestamp, is never considered
  fresh/live, and may be missing on sites with unreadable prices.
- **HeatCharting requires a login**, so its adapter is best-effort and has
  not been validated against a logged-in session; selectors/URL patterns may
  need adjustment, and manual symbol entry remains available.
- **DOM detection on broker web terminals is best-effort** because their
  markup changes; manual entry is always available.
- **No news, macro or economic-calendar context** in host-feed mode; the read
  is driven only by the page's price and bars. Analysis inherits the same
  probabilistic limits as the app: the strict high-conviction filter mostly
  returns HOLD, historical hit-rates can be based on small samples (flagged
  `low_sample`), and no profit is promised.
- The panel is interval-refreshed (minimum 8 s); it is not a tick-by-tick
  order-flow terminal.
- Not investment advice; paper-only; no profit promises.
