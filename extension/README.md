# OmniTrader Floating AI Analyzer (browser extension)

A Manifest V3 Chrome/Edge extension that floats a draggable, Shadow-DOM panel
over chart pages (TradingView, HFM, Exness, MT5 WebTrader, HeatCharting and
other charting sites) and analyzes the **host chart page's own live feed** for
the instrument on screen: its price quote and OHLCV bars, captured from the
page's WebSocket/fetch/XHR traffic.

Why it exists: the panel should reflect what the chart page actually shows,
labelled honestly. It captures the page's own feed and sends that snapshot to
your local OmniTrader backend for a paper-only multi-timeframe read. It never
silently substitutes OmniTrader's own backend market feed: if the page exposes
no usable quote or bars for the symbol on screen, the panel says
**"Host feed missing for …"** and shows nothing else.

> **Paper-only, educational, not investment advice.** No profit is promised,
> nothing is executed, and the extension cannot place orders or touch
> accounts. The strict high-conviction filter stays on HOLD most of the time
> and historical hit-rates are shown with their sample size and caveats.

## Features

- **Floating panel** (Shadow DOM, isolated from page CSS/JS, draggable,
  collapsible, remembers position) with a gold "Paper only" pill everywhere.
- **Host-page price** with honest provenance: `Feed: Host chart page ·
  <captured source> · tick …` plus `Host chart page feed only · OmniTrader
  market feed not used`. Shows price, change, bid/ask when the page feed has
  them, freshness status (`live` ≤ 15 s, `recent` ≤ 120 s, `stale` > 120 s,
  `unknown` when no timestamp was captured), and the page fan-out.
- **DOM price fallback**: if no streamed/network quote is captured but the
  page displays a readable price for the same symbol, it is used as an
  explicitly **unverified** quote (never shown as live; freshness cannot be
  verified and no timestamp is invented).
- **Multi-timeframe lean from host bars**: the focus timeframe plus the
  consensus frames (`15m`, `1h`, `4h`, `1d` by default, up to 5) built only
  from the page's own bars. Missing frames are labelled **`not on page`**;
  higher frames are derived from finer host bars where mathematically valid
  (integer multiples only) and marked as derived.
- **Structure levels + illustrative paper plan** computed only when the
  requested focus timeframe itself has host bars; nothing is substituted from
  a different timeframe.
- **Plain-language insights** explaining what the numbers do and do not mean,
  including the host feed source and freshness.
- **Site adapters**: TradingView, HFM, Exness, MT5 WebTrader, HeatCharting
  (+ URL/DOM/title heuristics), manual symbol entry (e.g. `GOLD`, `FX:EURUSD`,
  `OANDA:XAUUSD`, `XAUUSDm`, `BTCUSDT`), and an optional "show on all websites"
  switch.
- **Auto-refresh** every 8–120 s (pauses in hidden tabs); manual refresh.

## Install (Chrome / Edge, unpacked)

1. Start the OmniTrader backend locally (default `http://127.0.0.1:8000`):
   from `omnitrader/backend`, run the app the usual way (or launch the
   packaged `release/OmniTrader` app), and make sure you can log in.
2. Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge).
3. Enable **Developer mode**.
4. Click **Load unpacked** and select the `omnitrader/extension` folder.
5. Pin **OmniTrader Floating AI Analyzer** to the toolbar.
6. Open a trading site (e.g. a TradingView chart) and click the extension icon.
7. In the popup:
   - keep the backend URL `http://127.0.0.1:8000` (or enter yours),
   - click **Test connection**,
   - sign in with your local OmniTrader username/password,
   - optionally adjust the focus timeframe, refresh interval, auto-detect and
     "show on all websites" settings and click **Save preferences**.
8. **Reload the trading tab.** The MAIN-world capture script must load before
   the page's own scripts at `document_start`, so tabs that were already open
   before installing/updating the extension will not have a host feed until
   reloaded. The floating panel appears top-right when a symbol is detected;
   drag it by its header.

If your backend runs on another host/port (or over HTTPS), the popup asks
Chrome for permission for that origin (`optional_host_permissions`) the first
time you save/test/sign in. Click **Allow** in the browser prompt.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| "Host feed missing for XAUUSD: no live quote or chart bars were captured from the host page." | The page exposes no readable feed for that symbol yet. Make sure the chart is loaded and streaming, then press ↻. The panel deliberately does not substitute OmniTrader's backend feed. Some sites use binary/encrypted sockets or Web Workers that the bridge cannot read; those pages will only get the DOM fallback quote (if a price is visible) or the missing-feed message. |
| "Host feed missing for XAUUSD: the host page chart is showing EURUSD, not XAUUSD." | The chart on the host page is plotting a different instrument (for example you typed a manual symbol that the page does not show). Switch the chart or clear the manual lock with **AUTO**. |
| "No host bars were captured" / timeframe cells show `not on page` | Only the frames the page actually loaded (or that can be derived from finer host bars) are computed. Switch the chart timeframe once so the page loads that history, or pick another focus timeframe. |
| "Click the OmniTrader extension icon ... to sign in" | Open the popup (toolbar icon) and sign in; the panel itself never asks for passwords. |
| "Cannot reach the OmniTrader backend" | Start the backend; confirm the URL in the popup with **Test connection**; for remote hosts allow access when prompted. The host feed is still read from the page, but analysis runs on your backend. |
| Panel does not appear on a trading site | Reload the tab after installing; or use the popup's **Show panel** button; or enable "Show on all websites". |
| Symbol not detected | Type it in the panel's symbol box and press Enter (e.g. `XAUUSD`, `EURUSD`, `BTC/USDT`). Click **AUTO** to return to page detection. |
| Panel hidden | Click the extension icon → **Show panel** (the ✕ button hides it until reload). |
| Panel vanished / popup says “This page does not allow extensions” after reloading the extension | Chrome orphaned the content script in the already-open tab (`Receiving end does not exist`). Click the extension icon: the popup re-attaches automatically via `activeTab` + `scripting` and restores the panel. If the tab still has an older MAIN-world bridge build without live-mirror support, the popup reloads the tab once to install the current bridge at document_start (so the live mirror receives the host stream). Genuinely restricted pages (`chrome://`, web stores) cannot be scripted. |

## How it works

- `manifest.json` — MV3, permissions `storage` + `activeTab` + `scripting`,
  required host permission only for the local backend `127.0.0.1:8000` /
  `localhost:8000`, optional host permissions for custom backends. Three top-frame content-script
  entries match `http://*/*` and `https://*/*`:
  1. `content/hostbridge.js` in the **MAIN world** at `document_start`
     (hooks the page's WebSocket/fetch/XHR before page scripts run);
  2. the isolated-world UI bundle (`format.js`, `styles.js`, `detect.js`,
     `panel.js`, `main.js`) at `document_idle`;
  3. `content/mirror.js` in the **isolated world** at `document_idle`
     (live-mirror relay: forwards host live batches to the background stream
     hub on chart tabs and relays the hub's live stream to the OmniTrader app
     `/mirror` tab).
  The panel only mounts automatically on known trading sites or pages with an
  explicit URL symbol.
- `content/hostbridge.js` — MAIN-world page-feed capture. Wraps `WebSocket`,
  `fetch` and `XMLHttpRequest` **non-blockingly** (original requests/responses
  are untouched; responses are cloned/read only), understands TradingView's
  framed `~m~` protocol (`qsd`, `du`, `timescale_update`,
  `series_completed`, `resolve_symbol`, `create_series`, …) and generic JSON
  OHLCV / quote payloads (bar arrays, bar objects, columnar UDF-style
  `t/o/h/l/c` arrays), infers the timeframe from bar spacing when no hint
  exists, and keeps bounded in-memory stores. It makes **no network requests**,
  touches no extension storage or token (MAIN-world scripts have no `chrome.*`
  access), and answers same-window snapshot requests via `window.postMessage`
  (`__otHostBridge`). It skips the extension's own backend origin.
- `content/detect.js` — symbol normalization (mirrors backend
  `ai_analyzer.normalize_symbol`) and site adapters. Page data is treated as
  untrusted text.
- `content/main.js` — per-tab controller: asks the bridge for a snapshot,
  keeps only the group matching the symbol on screen (prefers the bridge's
  chart symbol; symbol-less captures are accepted only in auto mode when the
  chart symbol is unknown and nothing symbol-tagged matched), re-validates
  bars/quotes, caps the payload below the backend size limit, applies the DOM
  price fallback only when no bridge quote exists, and sends
  `ot:hostAnalyze` to the background worker. There is no fallback to the
  backend-feed analyzer endpoint.
- `background.js` — service worker. The only place the bearer token is
  handled; it is kept in `chrome.storage.session` (in-memory for the browser
  session, not readable by content scripts by default). Calls only:
  `POST /api/auth/login`, `GET /api/health`, `GET /api/analyzer/status`,
  `POST /api/analyzer/host-analyze`. It refuses any response that is not
  `feed_source: "host_page"` with `backend_market_data_used: false`. Never
  calls any trading, order, portfolio or execution endpoint. No token is ever
  returned to content scripts or pages.
- `content/styles.js`, `content/format.js`, `content/panel.js` — Shadow-DOM
  panel UI. All strings are inserted via `textContent`; news links are
  restricted to http/https and open with `rel="noopener noreferrer nofollow"`.
- `popup.html` / `popup.css` / `popup.js` — connection test, sign-in/out,
  preferences, show/hide panel on the active tab. Passwords are only typed
  here, sent once to your backend, and cleared from the field immediately.
  If the extension was reloaded/updated while a trading tab stayed open
  (Chrome orphans the old content script and `sendMessage` fails with
  `Receiving end does not exist`), opening the popup automatically re-attaches
  the bridge/UI scripts to that tab with the `activeTab` grant + `scripting`
  API, replaces any stale panel root, and retries the command — no manual page
  reload needed. Restricted pages (`chrome://`, web stores, `file://`) still
  report that extensions are not allowed, using the real error detail.
- `icons/` — generated PNG icons.

### Live Mirror tab (strictly live feed)

Open **Extension Live Mirror** in the OmniTrader app sidebar (or click
**Live Mirror** in the floating panel footer). That tab connects to the
extension and shows a live, continuously updating feed of what the extension
is currently seeing on the host chart page:

- `content/hostbridge.js` emits live events for the chart symbol as host-page
  updates arrive (WebSocket quotes/bars, fetch/XHR updates):
  `{__otHostBridge: "live", adapter, page_host, page_url, chart_symbol,
  chart_tf, events: [{kind: "quote", ...} | {kind: "bars", ...}]}`. Watchlist
  and other non-chart symbols are excluded. Unlabelled host payloads (e.g.
  HeatCharting APIs that omit the symbol) are attributed to the chart/page-URL
  symbol (`/chart/CF:XAUUSD` → `XAUUSD`); the HeatCharting adapter also
  normalizes that exchange-prefixed URL correctly.
- If the host page streams over a transport the bridge cannot read (binary
  frames, worker sockets, custom formats), the controller's live DOM price
  sampler watches both the tab title price (e.g. `XAUUSD 3577.028 — HeatCharting`)
  and the visible DOM price, forwarding whichever changes as honest `via: "dom"`
  ticks (`DOM displayed text`) so the mirror shows the page's live price/tape.
  While a mirror tab is subscribing, the background nudges source tabs to
  sample immediately (so hidden/background-throttled chart tabs keep updating);
  the background ignores DOM ticks whenever real bridge quote events flow.
- `content/mirror.js` forwards those batches from the chart tab to the
  background stream hub (`ot-mirror-source` port) and relays the hub's live
  stream to the app tab (`ot-mirror-viewer` port).
- The `/mirror` tab renders only the live stream: current live quote/BBO,
  live tick chart, live quote tape, and latest live host-bar updates, with a
  recording-style timer and an honest `LIVE STREAM` / `IDLE` / `HOST TAB
  OFFLINE` status based on update age and source-tab connection.
- It is **strictly live feed, not snapshots**: the page makes no backend API
  calls, displays no saved/historical snapshots or analyzer results, and never
  falls back to OmniTrader's own market data. When no host page is streaming,
  it says so plainly. Only a short in-memory buffer of recent live updates is
  kept by the extension so the stream can keep flowing while the tab is open.

### Backend endpoint

`POST /api/analyzer/host-analyze` (requires the normal OmniTrader bearer
token) accepts:

```json
{
  "snapshot": {
    "version": 1,
    "captured_at": 1767225600000,
    "adapter": "tradingview",
    "page_host": "www.tradingview.com",
    "page_url": "https://www.tradingview.com/chart/abc/",
    "symbol": "XAUUSD",
    "display_symbol": "OANDA:XAUUSD",
    "quote": {"price": 3602.5, "bid": 3602.4, "ask": 3602.6, "updated_at": 1767225598, "via": "websocket", "source_text": "TradingView WebSocket"},
    "timeframes": {
      "15m": {"bars": [[1767224700, 3599.0, 3601.0, 3598.5, 3600.2, 120]], "via": "websocket", "source_text": "TradingView WebSocket", "updated_at": 1767225598}
    }
  },
  "interval": "15m"
}
```

The backend validates the snapshot strictly (quote fields, OHLCV consistency,
strictly increasing timestamps, timeframe names, size limits) and analyzes
**only** that host data: live price/freshness, per-timeframe signals derived
from host bars, consensus, levels/paper plan (focus frame only), host-feed
metadata and notes. There is no backend market-data fallback:

- missing/empty host data → `422` with `Host feed missing: …`;
- malformed snapshot → `422` with a short reason;
- payload over 1.5 MB → `413` ("Host snapshot is too large …");
- the response always states `feed_source: "host_page"` and
  `backend_market_data_used: false`; news/macro/calendar context is
  unavailable (`status: "host_mode"`).

`GET /api/analyzer/status` is a lightweight auth/capability check (it also
advertises `host_endpoint` and `host_feed_only: true`). Endpoint input is
validated and errors are sanitized without secrets.

## Privacy & security

- No analytics, telemetry or third-party servers. Requests go only to the
  backend URL you configure.
- The password is never stored. The access token is stored in
  `chrome.storage.session` (in-memory, cleared when the browser closes) and is
  removed on **Sign out** or when the backend returns 401. The MAIN-world
  bridge cannot read extension storage, the token or `chrome.*` APIs.
- The captured host snapshot is sent to your backend; it also travels via a
  same-window `window.postMessage` request/response, which page scripts can in
  principle observe (the data already belongs to the page). The snapshot is
  re-validated in the content script and again strictly validated by the
  backend before use.
- The floating panel is rendered in an open Shadow DOM for style isolation;
  it never displays secrets, credentials or tokens, only the read-only
  analysis payload. Credentials are entered **only** in the extension popup.
- The extension never uses `innerHTML`/`eval` and never injects page strings
  as HTML.
- The extension is read-only: it cannot place orders, and the backend keeps
  its safety locks (`BROKER=paper`, `PAPER_ONLY=true`,
  `LIVE_TRADING_ENABLED=false`, `EXECUTION_DRY_RUN=true`).

## Limitations

- **Host feed coverage depends on the page.** The bridge reads JSON text
  frames from `WebSocket`, JSON `fetch` responses and JSON `XMLHttpRequest`
  responses on the top frame. Binary sockets (e.g. protobuf/MessagePack),
  Web Workers, `EventSource` streams, WebTransport or sockets opened before
  the bridge loads cannot be read; such pages may only yield the DOM/title
  price fallback (an **unverified** quote with no bars).
- **The DOM fallback is unverified.** It reflects displayed page text at
  read time, has no feed timestamp, is never treated as live, and is skipped
  when the page is not detected as the same symbol.
- **No cross-symbol substitution.** If the chart shows a different symbol
  than the panel's target symbol, the panel shows a clear mismatch error
  instead of data from another instrument or from OmniTrader's backend.
- **Timeframes are limited to captured host bars.** Frames the page did not
  load are labelled `not on page`; higher frames are derived only when the
  target interval is an integer multiple of a finer captured interval, and
  `1M` is never derived. `4h`/`1d` derivations use 18:00 ET session anchors
  for spot gold and UTC grouping for other instruments. With very few host
  bars, indicators and the strict filter may be unavailable or flagged.
- **HeatCharting requires a login**, so its adapter is best-effort
  (URL/query symbol, visible symbol label, displayed price); the DOM
  selectors may need updating if the site markup differs.
- **Symbol/price detection on broker web terminals is best-effort**;
  selectors change, so manual symbol entry is always available (though the
  page must still expose a feed matching that symbol).
- **No news/macro/calendar context** in host-feed mode; the read is driven
  only by the host page's price and bars.
- Analysis inherits the same probabilistic limits as the app: the strict
  high-conviction filter mostly returns HOLD, historical hit-rates can rest on
  small samples (flagged `low_sample`), and no profit is promised.
- The panel refreshes on an interval (minimum 8 s); it is not a tick-by-tick
  streaming terminal.

## Development checks

From `omnitrader/backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_host_analyzer.py tests/test_analyzer.py tests/test_analyzer_extension.py -q
```

Static extension checks live in `tests/test_analyzer_extension.py` (manifest
validity, two content-script entries, no unsafe DOM sinks, endpoint allowlist,
no backend-feed fallback in the extension, no inline scripts/handlers).
JavaScript syntax can be checked with `node --check` if Node.js is installed.
