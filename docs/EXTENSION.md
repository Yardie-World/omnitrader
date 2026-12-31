# Floating AI Analyzer (browser extension)

The floating analyzer is a Manifest V3 Chrome/Edge extension in
[`extension/`](../extension). It overlays a draggable panel on third-party
trading sites and shows **OmniTrader's own** real-time price and
multi-timeframe read for the instrument on screen.

> **Paper-only, educational, not investment advice.** No profit is promised,
> no orders are placed, and the extension cannot touch accounts or execution.
> The backend keeps its safety locks (`BROKER=paper`, `PAPER_ONLY=true`,
> `LIVE_TRADING_ENABLED=false`, `EXECUTION_DRY_RUN=true`).

---

## 1. Why it exists

Free and broker chart feeds can lag or freeze: sparse prints, delayed vendor
ticks, throttled sockets. A chart that shows a 30–60 s old price can make the
app look "behind" even when its own feeds are fine.

The extension solves this by **not trusting the host page's chart feed at all**:

1. It detects only the **symbol** shown on the page (TradingView, HFM, Exness,
   MT5 WebTrader adapters + URL/query/DOM/title heuristics) or takes a manual
   symbol from the panel.
2. It asks the local OmniTrader backend for an analysis. The backend reads its
   own live data:
   - **Swissquote public BBO** (keyless) every ~2 s for spot metals + FX
     (XAUUSD, XAGUSD, XPTUSD, XPDUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, …),
     giving millisecond exchange timestamps and bid/ask;
   - **CNBC** and **gold-api.com** remain keyless fallbacks;
   - **Binance/Bybit/OKX** WebSockets for crypto; **Finnhub** for US stocks when
     keyed; **Twelve Data** WebSocket (optional keyed upgrade) for FX/metals.
3. It renders the independent price + freshness, the ensemble lean on multiple
   timeframes, structure levels, an illustrative paper plan and context.

The host-page price shown next to the independent price is a best-effort,
display-only read; it is never fed into the analysis.

---

## 2. Backend endpoints

Both endpoints require the normal OmniTrader bearer token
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
  "disclaimer": "Educational paper-only analysis, not investment advice ..."
}
```

### `GET /api/analyzer/analyze`

| Query | Default | Notes |
| --- | --- | --- |
| `symbol` | required | Ticker or broker/venue spelling: `XAUUSD`, `XAU/USD`, `FX:XAUUSD`, `OANDA:XAUUSD`, `GOLD`, `XAUUSDm`, `EURUSD.pro`, `BTCUSDT`, `AAPL`, `^GSPC`, `GC=F` |
| `interval` | `15m` | Focus timeframe (`1m … 1M`): drives levels, ATR plan and indicator snapshot |
| `timeframes` | `15m,1h,4h,1d` | Comma-separated consensus frames, max 5 (focus is always included) |
| `source` | `auto` | Live source preference: `auto`, `binance`, `bybit`, `okx`, `twelvedata`, `finnhub`, `swissquote`, `keyless` |
| `horizon` | `5` | Forward bars (1–30) for the historical high-conviction hit-rate check |
| `news` | `true` | Include headline sentiment, macro tape and economic calendar context |

The response is one compact JSON object:

- `live` — independent price: `price`, `bid`, `ask`, `change`, `change_pct`,
  `source`/`tick_source`, `status` (`live` / `recent` / `delayed` / `stale` /
  `closed`), `fresh`, `tick_age_seconds`, `market_closed`, `precision`,
  `currency`, `source_preference`.
- `signal` — weighted multi-timeframe consensus: `action` (`BUY`/`SELL`/`HOLD`),
  `direction` (`bullish`/`bearish`/`neutral`), `score`, `confidence`,
  `agreement`, `label`, `summary`, per-vote counts and `high_conviction`
  pass counts. Weights favour higher timeframes; agreement and confidence are
  reported explicitly instead of being hidden.
- `timeframes` — per timeframe: raw ensemble `action`/`score`/`confidence`,
  strict `high_conviction` filter result (`passed`, checks passed/total),
  indicators (`rsi`, `adx`, `atr`, `atr_pct`, higher-timeframe context),
  historical filter stats (`signals`, `hits`, `hit_rate`, `low_sample`,
  `bars_tested`) and data provenance (`source`, `live`, `delayed`, `stale`).
- `levels` — clustered supports/resistances (nearest first), pivots, previous
  day/week extremes, round numbers and ATR.
- `paper_plan` — illustrative structure + ATR scenario (`bias`, `entry`,
  `stop`, `tp1`, `tp2`, `risk_reward`, `stop_pct`, `tp1_pct`) labelled
  `paper_only`, "not a prediction or order".
- `context` — `news` (sentiment, score, up to 5 headlines with https-only links),
  `macro` (cross-asset stance/drivers) and `forex_factory` (risk note + events).
- `factors` — display-ready snapshot (signed `bar` for momentum/sentiment,
  plain values for RSI/ADX).
- `insights` — plain-language, data-grounded bullets.
- `notes`, `sources`, `generated_at`, `paper_only`, `not_investment_advice`,
  `disclaimer`.

Validation: invalid symbols/timeframes/sources/horizon return `400`/`422`;
provider or internal failures return a generic sanitized `502`/`500` with no
secret material.

---

## 3. Extension architecture

| File | Role |
| --- | --- |
| `manifest.json` | MV3; permissions `storage` + `activeTab`; required host permission only for `http://127.0.0.1:8000/*` and `http://localhost:8000/*`; optional host permissions for custom backends; content scripts on http/https |
| `background.js` | Service worker: the only code that holds the bearer token (in `chrome.storage.session`, in-memory for the browser session) and the only code that calls the backend. Allowed endpoints: `/api/auth/login` (POST), `/api/health`, `/api/analyzer/status`, `/api/analyzer/analyze` (GET). Never calls trading/order/execution endpoints. 3 s response cache + in-flight de-duplication |
| `content/format.js` | Formatting + safe DOM helpers; `safeHttpUrl` allows only http/https |
| `content/styles.js` | Shadow-DOM CSS (isolated from host page styles) |
| `content/detect.js` | Symbol normalization (mirrors backend `normalize_symbol`) + site adapters for TradingView, HFM, Exness, MT5 WebTrader, OmniTrader itself and a generic URL/title heuristic |
| `content/panel.js` | Shadow-DOM floating panel UI (draggable, collapsible, remembers position, refresh countdown, error/auth/loading states) |
| `content/main.js` | Per-tab controller: auto-detect (SPA URL/title watcher), manual override, focus timeframe, refresh loop, storage sync, popup commands |
| `popup.html` / `popup.css` / `popup.js` | Toolbar popup: backend URL + Test connection, sign in/out, show/hide panel on the active tab, preferences (focus timeframe, refresh 8–120 s, auto-detect, show on all websites), permissions request for custom backends |
| `icons/` | Generated PNG icons (16/32/48/128) |
| `README.md` | Install, usage, troubleshooting, privacy |

### Security properties

- **Credentials never touch the page or content scripts.** The password is
  typed only in the popup, forwarded once to the background worker for
  `POST /api/auth/login`, and the field is cleared immediately. The token is
  kept in `chrome.storage.session` (trusted contexts only, cleared when the
  browser closes; removed on Sign out or 401). Content scripts never read the
  auth store and never see `Authorization`.
- **No HTML injection.** All dynamic text uses `textContent`/DOM APIs; no
  `innerHTML`, `eval` or inline scripts/handlers (Manifest V3 CSP compliant).
- **Untrusted page input** is limited to a validated ticker and a numeric
  price estimate for display; page strings never become URLs or HTML. News
  links are restricted to `http:`/`https:` and open with
  `rel="noopener noreferrer nofollow"`.
- **Read-only allowlist.** The background worker can only call the four
  endpoints above; static tests assert no trading/execution/order/transfer
  endpoint appears anywhere in the extension.
- **Least privilege.** `storage` + `activeTab` only; required host permission
  only for the default local backend. Custom backends require an explicit
  runtime permission grant from the popup.
- **Error hygiene.** HTTP errors are mapped to short generic messages; no
  tokens or raw backend payloads are surfaced.

---

## 4. Mounting rules

- The content script loads on http/https pages (top frame only) but the panel
  **mounts automatically only** when the page is a known trading site
  (TradingView, HFM, Exness, MT5 WebTrader, the OmniTrader chart page) or has
  an explicit URL symbol parameter (`?symbol=EURUSD`).
- On any other site, the panel stays dormant until the user clicks **Show
  panel** in the popup or enables **Show on all websites**.
- The ✕ button hides the panel for that page load; the popup's **Show panel**
  restores it.
- Manual symbol entry locks the panel to that symbol (button shows `MANUAL`);
  clicking **AUTO** returns to page detection.
- When the host page changes symbol (SPA navigation on TradingView etc.), the
  panel detects the new symbol and re-analyzes. Title-only price ticks are
  collected silently and refresh the page-price delta on the next analysis.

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
4. Reload the trading tab; the floating panel appears top-right. Drag by the
   header, collapse with `–`, hide with `✕`.

---

## 6. Limitations (honest)

- DOM detection on broker web terminals is best-effort because their markup
  changes; manual entry is always available.
- The host-page price comparison is approximate and may be missing.
- The panel is interval-refreshed (minimum 8 s) with a 3 s backend cache; it is
  not a tick-by-tick order-flow terminal.
- Analysis inherits the same probabilistic limits as the app: the strict
  high-conviction filter mostly returns HOLD, historical hit-rates can be based
  on small samples (flagged `low_sample`), and news/macro/calendar context can
  be unavailable without keys or connectivity.
- Synthetic/offline bars are flagged in `notes`; those leans are not live
  market data.
- Not investment advice; paper-only; no profit promises.
