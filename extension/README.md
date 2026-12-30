# OmniTrader Floating AI Analyzer (browser extension)

A Manifest V3 Chrome/Edge extension that floats a draggable, Shadow-DOM panel
over trading sites (TradingView, HFM, Exness, MT5 WebTrader, any chart page)
and shows **OmniTrader's own** real-time price + multi-timeframe read of the
instrument on screen.

Why it exists: broker charts, web terminals and free chart widgets often lag
or freeze (sparse prints, delayed feeds, throttled sockets). This overlay never
trusts the host page's chart feed. It detects only the **symbol** shown on the
page, then asks your own OmniTrader backend for an independent live quote
(Swissquote BBO for spot metals/FX, CNBC/gold-api fallbacks, venue feeds for
crypto, Finnhub/Twelve Data when keyed) plus the app's ensemble analysis.

> **Paper-only, educational, not investment advice.** No profit is promised,
> nothing is executed, and the extension cannot place orders or touch
> accounts. The strict high-conviction filter stays on HOLD most of the time
> and historical hit-rates are shown with their sample size and caveats.

## Features

- **Floating panel** (Shadow DOM, isolated from page CSS/JS, draggable,
  collapsible, remembers position) with a gold "Paper only" pill everywhere.
- **Independent live price** from the backend: price, change, bid/ask (when
  the feed provides BBO), source label, tick age, freshness status
  (`live` / `recent` / `delayed` / `stale` / `closed`), plus a best-effort
  "host page ~price" comparison that is display-only and never used in analysis.
- **Multi-timeframe lean**: consensus across 15m / 1h / 4h / 1d (configurable
  focus 1m–1M); per-timeframe action badges, confidence & agreement meters,
  high-conviction filter pass count.
- **Structure levels**: clustered support/resistance, ATR, and an illustrative
  ATR-based entry/stop/target scenario clearly labelled paper-only (not a
  prediction or order).
- **Context**: headline sentiment (safe http/https links only), cross-asset
  macro tape, economic-calendar risk note.
- **Plain-language insights** explaining what the numbers do and do not mean.
- **Site adapters**: TradingView, HFM, Exness, MT5 WebTrader (+ URL/DOM/title
  heuristics), manual symbol entry (e.g. `GOLD`, `FX:EURUSD`, `OANDA:XAUUSD`,
  `XAUUSDm`, `BTCUSDT`), and an optional "show on all websites" switch.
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
8. Reload the trading tab if it was already open. The floating panel appears
   top-right when a symbol is detected; drag it by its header.

If your backend runs on another host/port (or over HTTPS), the popup asks
Chrome for permission for that origin (`optional_host_permissions`) the first
time you save/test/sign in. Click **Allow** in the browser prompt.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| "Click the OmniTrader extension icon ... to sign in" | Open the popup (toolbar icon) and sign in; the panel itself never asks for passwords. |
| "Cannot reach the OmniTrader backend" | Start the backend; confirm the URL in the popup with **Test connection**; for remote hosts allow access when prompted. |
| Panel does not appear on a trading site | Reload the tab after installing; or use the popup's **Show panel** button; or enable "Show on all websites". |
| Symbol not detected | Type it in the panel's symbol box and press Enter (e.g. `XAUUSD`, `EURUSD`, `BTC/USDT`). Click **AUTO** to return to page detection. |
| Panel hidden | Click the extension icon → **Show panel** (the ✕ button hides it until reload). |
| After updating/reloading the extension | Refresh the trading tab so the new content scripts load. |

## How it works

- `manifest.json` — MV3, permissions `storage` + `activeTab`, required host
  permission only for the local backend `127.0.0.1:8000` / `localhost:8000`,
  optional host permissions for custom backends. Content scripts match
  `http://*/*` and `https://*/*` but the panel only mounts automatically on
  known trading sites or pages with an explicit URL symbol.
- `background.js` — service worker. The only place the bearer token is
  handled; it is kept in `chrome.storage.session` (in-memory for the browser
  session, not readable by content scripts by default). Calls only:
  `POST /api/auth/login`, `GET /api/health`, `GET /api/analyzer/status`,
  `GET /api/analyzer/analyze`. Never calls any trading, order, portfolio or
  execution endpoint. No token is ever returned to content scripts or pages.
- `content/detect.js` — symbol normalization (mirrors backend
  `ai_analyzer.normalize_symbol`) and site adapters. Page data is treated as
  untrusted text.
- `content/styles.js`, `content/format.js`, `content/panel.js` — Shadow-DOM
  panel UI. All strings are inserted via `textContent`; news links are
  restricted to http/https and open with `rel="noopener noreferrer nofollow"`.
- `content/main.js` — per-tab state, refresh loop, page-change watcher,
  popup commands.
- `popup.html` / `popup.css` / `popup.js` — connection test, sign-in/out,
  preferences, show/hide panel on the active tab. Passwords are only typed
  here, sent once to your backend, and cleared from the field immediately.
- `icons/` — generated PNG icons.

### Backend endpoint

`GET /api/analyzer/analyze?symbol=<ticker>&interval=<tf>&news=true`
(requires the normal OmniTrader bearer token) returns live quote/freshness,
timeframe signals, consensus, levels, an illustrative paper plan, context,
insights, sources, notes and disclaimers. GET
`/api/analyzer/status` is a lightweight auth/capability check.

Endpoint input is validated (symbol length/pattern + broker/venue
normalization, allowed timeframes, bounded horizon, source allowlist);
errors are sanitized and never include secrets.

## Privacy & security

- No analytics, telemetry or third-party servers. Requests go only to the
  backend URL you configure.
- The password is never stored. The access token is stored in
  `chrome.storage.session` (in-memory, cleared when the browser closes) and is
  removed on **Sign out** or when the backend returns 401.
- The floating panel is rendered in an open Shadow DOM for style isolation;
  it never displays secrets, credentials or tokens, only the read-only
  analysis payload. Credentials are entered **only** in the extension popup.
- The content script never uses `innerHTML`/`eval` and never injects page
  strings as HTML.
- The extension is read-only: it cannot place orders, and the backend keeps
  its safety locks (`BROKER=paper`, `PAPER_ONLY=true`,
  `LIVE_TRADING_ENABLED=false`, `EXECUTION_DRY_RUN=true`).

## Limitations

- DOM detection on broker web terminals is best-effort; selectors change, so
  manual symbol entry is always available.
- The host-page price comparison is approximate (best effort) and may be
  absent on sites that do not expose a readable price.
- Analysis quality is bounded by the backend's data sources and the same
  probabilistic engines as the app; news/macro/calendar context can be
  unavailable without keys or connectivity.
- The panel refreshes on an interval (minimum 8 s) plus a 3-second backend
  response cache in the service worker to protect rate limits; it is not a
  tick-by-tick streaming terminal.

## Development checks

From `omnitrader/backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_analyzer.py tests/test_analyzer_extension.py -q
```

Static extension checks live in `tests/test_analyzer_extension.py` (manifest
validity, file references, no unsafe DOM sinks, endpoint allowlist, no inline
scripts/handlers). JavaScript syntax can be checked with `node --check` if
Node.js is installed.
