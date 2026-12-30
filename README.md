# OmniTrader AI

**A unified, self-contained AI trading terminal** — real-time multi-venue market
data (Binance with Bybit/OKX failover, Finnhub, Twelve Data, keyless Swissquote
BBO FX/metals + CNBC/gold-api tape), a **Floating AI Analyzer browser
extension** for third-party trading sites, an evidence-based strategy library,
a multi-sleeve signal engine,
event-driven backtesting with Strategy Lab, walk-forward, untouched-holdout
optimization and robustness analytics, a multi-agent registry, and a paper-first
execution desk (advanced order types, TWAP/VWAP algos, transaction-cost
analysis) with a triple-locked live path — wired end-to-end through FastAPI +
React.

> **This is one coherent, runnable system.** It boots on a local SQLite database
> with zero external services and produces real, reproducible results. Heavy
> research extras (FinBERT/transformers, PyPortfolioOpt, QuantStats, CCXT,
> external open-source frameworks) are *optional upgrades* that activate
> automatically when installed.

> ⚠️ **Real-money safety.** Before you add any live API key, read
> [`docs/SAFETY.md`](docs/SAFETY.md). Live trading is **triple-locked and off by
> default** (`BROKER=paper`, `PAPER_ONLY=true`, `LIVE_TRADING_ENABLED=false`,
> plus an exact acknowledgement phrase). Every order passes a persistent safety
> guard (kill switch, hard caps, circuit breakers, synthetic/stale-data block,
> symbol allowlist). Use `POST /api/execution/preview` to test with real keys
> without risking capital. Stop, stop-limit and trailing-stop order types and
> the TWAP/VWAP execution algorithms are **Demo (paper) only** — the Real
> account path accepts market and limit orders only.

> 📌 **Paper first, no promises.** Demo fills are simulated (with commission,
> slippage and trigger modelling), backtests are historical simulations, and
> Monte Carlo / optimizer statistics are distributions of what *could* have
> happened — not forecasts. Nothing here guarantees profit or is investment
> advice. Past performance does not predict future results.

> 📡 **Real-time data, including forex & metals — and what is free.** Crypto
> ticks stream keyless from **Binance, Bybit and OKX simultaneously** (each
> venue keeps its own live quote; Binance is the default/headline and automatic
> failover covers outages), so crypto real-time data costs nothing beyond
> hosting. **XAUUSD, XAGUSD, EURUSD, GBPUSD, USDJPY and other spot
> metals/FX stream keyless every ~2 s from Swissquote's public BBO**
> (millisecond exchange timestamps, bid/ask mid) — no paid key needed. Twelve
> Data's WebSocket (free key) adds vendor ticks, while the **keyless fallback
> tape** (CNBC quote cache for FX/indices/futures and gold-api.com for spot
> metals) stays as a safety net. A headline tick is only replaced by a print
> with a newer exchange timestamp, so a stale vendor print can never freeze
> gold while spot moves. US stock trades stream from Finnhub when keyed
> and otherwise fall back to the keyless tape. The **multi-chart split
> workspace** lets you place charts from different sources side by side (e.g.
> BTC/USDT · Binance, BTC/USDT · Bybit, XAUUSD · Twelve Data, EURUSD · Keyless
> tape, AAPL · Finnhub). Depth data requires the keyed vendor/broker path.
> Forex/spot metals are OTC (no central order book) and free feeds can lag or
> differ slightly between providers — the UI badges every series with its true
> source and freshness.

---

## Honest performance note

Directional accuracy of 99.99% across forex, equities, crypto and synthetics is
**not achievable in liquid markets** and this project does not claim it. What it
*does* deliver — and what the code and evaluation prove — is:

- a **calibrated, confidence-gated ensemble** that only acts with real edge,
- **risk-controlled** positions (per-trade cap, volatility targeting, leverage
  limits, daily-loss kill switch),
- **honest out-of-sample validation** (walk-forward with in-sample threshold
  selection), and
- **reproducible metrics** (Sharpe, Sortino, Calmar, max drawdown, win rate,
  profit factor) computed from real price data.

The goal is a **profitable, risk-adjusted edge**, not a magic accuracy number.

---

## What's inside

### Backend (FastAPI · SQLAlchemy async · Alembic)
- **Quant core** (`app/services/`)
  - `features.py` — 65+ causal technical features (RSI 14/2, MACD, ATR,
    Bollinger, ADX/DMI, Stochastic, Williams %R, CCI, MFI, OBV, rolling VWAP,
    Donchian channels, Keltner channels, Supertrend, Ichimoku, EMA 20/50/12/26,
    momentum, volatility, z-score, trend slopes, volume ratio, range position…).
  - `signal_engine.py` — 4-sleeve ensemble (trend · momentum · mean-reversion ·
    volume) → score, calibrated confidence, action, volatility-scaled position.
  - `ml_model.py` — dependency-free logistic-regression meta-model trained on
    the engineered features, evaluated with **purged walk-forward** + embargo;
    reports AUC, out-of-sample accuracy and **precision-by-confidence**.
  - `backtest_engine.py` — vectorized backtester with commission + slippage and
    **anchored walk-forward** with out-of-sample scoring; strategies include
    `hybrid` (technical + ML), `ensemble`, `ml`, momentum, MA-cross, breakout,
    **`supertrend`**, **`donchian`** (Turtle channel breakout), **`rsi2`**
    (Connors pullback in a trend), **`macd_trend`** (200-bar filter),
    **`adx_trend`** (ADX/DMI), **`keltner_breakout`** and **`trend_momentum`**
    (time-series momentum, volatility-scaled).
  - `advanced_backtest.py` — **event-driven backtester**: signals at bar *t*
    close execute at bar *t+1* open (no look-ahead); per-side commission,
    slippage, half-spread, square-root market impact and an optional
    participation cap; intrabar stop-loss, trailing stop, take-profit and time
    stops (stop assumed first when a bar touches both stop and target);
    signal / fixed-fraction / volatility-target / risk-per-trade / fractional
    Kelly sizing; drawdown circuit breaker, cooldown, max position cap, long-only
    or full short support; closed-trade ledger, equity/drawdown series,
    benchmark-relative metrics, monthly returns and Monte Carlo.
  - `strategy_rules.py` — **Strategy Lab rule DSL**: a structured, whitelisted
    JSON rule set (no `eval` / arbitrary code) with **64 indicators** (price,
    trend, momentum, mean reversion, volatility, volume), 6 operators
    (`>`, `>=`, `<`, `<=`, `crosses above/below`), up to 24 nested AND/OR/NOT
    conditions, optional short entry/exit, validation errors for unknown
    indicators/operators, and a human-readable description of the rules.
  - `robustness.py` — deterministic **Monte Carlo** bootstrap of strategy
    returns (path dispersion, percentiles, drawdown-limit breach probability)
    and the **Deflated Sharpe Ratio** (multiple-testing adjustment for the
    number of trials).
  - `backtest_optimizer.py` — **parameter optimizer**: bounded grid search
    scored on an in-sample window only; the winning candidate is evaluated
    **once on the untouched chronological holdout**; also scores the top-k
    in-sample candidates out-of-sample so overfitting is visible; reports the
    holdout Deflated Sharpe and a Monte Carlo bootstrap of the holdout returns.
    Typical limits: ≤36 candidates, ≥300 bars.
  - `analytics.py` — Sharpe/Sortino/Calmar/CAGR/drawdown/win-rate/profit-factor.
  - `risk_manager.py` — position sizing, concentration & leverage limits,
    daily-loss kill switch. `risk_advanced.py` — VaR/CVaR, correlation, HHI.
  - `execution/` — real broker layer: `PaperBroker` (long+short), `AlpacaBroker`
    (stocks/crypto), `CCXTBroker` (crypto), `OandaBroker` (forex/CFD),
    `DerivBroker` (WS synthetics), plus an `OrderManager` with risk gating,
    order-lifecycle polling and DB persistence of orders/positions/trades.
    `PaperBroker` models **market, limit, stop, stop-limit and trailing-stop**
    orders (resting orders are re-evaluated on quote sweeps; trailing levels
    ratchet favourably; stop-limit converts to a limit on trigger) — the
    advanced types are restricted to the **Demo/paper** account; the Real
    account path keeps market and limit only. `execution/algos.py` implements
    **TWAP** (equal slices) and **VWAP** (U-shaped volume profile) **paper**
    execution schedules: each child order goes through the full `OrderManager`
    safety guard, rate-limit rejections are retried with backoff, other
    rejections halt the algo, and algos can be listed or canceled.
    `GET /api/execution/tca` provides **transaction-cost analysis**:
    implementation shortfall in bps and dollars versus the placement reference
    price, coverage, fees, all-in cost, and breakdowns by order type.
  - `llm_client.py` + `llm_providers.py` + `provider_secrets.py` — **AI provider
    registry for any API key**: any OpenAI-compatible endpoint (OpenAI,
    OpenRouter, Token Harbor, Groq, DeepSeek, Google, Mistral, Together,
    Fireworks, xAI, Perplexity, Cerebras, DeepInfra, Hugging Face, Azure
    OpenAI, Ollama, LM Studio, vLLM, LiteLLM, company gateways or a fully
    custom URL) and native Anthropic (`/v1/messages`). Configurable auth
    (`bearer` / custom header / query param / none), extra headers, model
    discovery, connection test, keys
    encrypted at rest (Fernet key derived from `SECRET_KEY`) and never returned
    by the API. Optional per-agent LLM review (`config.use_llm`).
  - `providers.py` — documented keyed market-data providers: Massive (formerly
    Polygon.io), Twelve Data, Alpaca Market Data, Tiingo, Alpha Vantage and
    Finnhub quote refinement. Each client validates/sorts/de-duplicates every
    bar and returns `None` on vendor errors or shape changes so the feed chain
    falls through cleanly.
  - `prediction_markets.py` — unified PMXT + Polymarket (Gamma) + Kalshi client
    (reads + PMXT hosted trading).
  - `market_data.py` — keyed providers → Yahoo Finance → CCXT → OpenBB (opt-in)
    live feeds, date-aware DB cache, and a **deterministic, regime-switching
    synthetic generator** fallback. `DATA_FEED_POLICY=official` excludes
    unofficial Yahoo Finance and OpenBB/yfinance.
  - `live_feed.py` + `realtime_tape.py` — real-time tick store and streaming.
    Crypto: keyless **Binance** public WebSocket (primary) with automatic
    **Bybit** → **OKX** failover and a stale-feed watchdog. US stocks/ETFs:
    **Finnhub** WebSocket (keyed). Forex/spot metals: **Twelve Data** WebSocket
    (keyed). Keyless fallback tape: CNBC quote cache (FX majors, indices,
    futures, US stocks) and **gold-api.com** spot metals (XAU/XAG/XPT/XPD),
    polled every 8 s for symbols on screen. `GET /api/chart/live/status` and
    `/api/chart/tape/status` expose secret-free health. Resting tick overlay is
    applied to the forming candle and quotes with session-aware freshness
    (crypto 24/7, FX weekend close, futures breaks, NYSE holidays).
  - `routers/websocket.py` — authenticated `/ws/market` now pushes live ticks
    from `live_feed` within ~0.75 s (subscribing also registers feed interest),
    with a 15 s REST quote safety net for instruments without a streaming tick
    source. Per-user connection cap (5) and per-socket symbol cap (20).
  - `model_registry.py` — persists trained meta-models + metrics as JSON.
  - `local_engine.py` — multi-sleeve hybrid analysis (technical + ML +
    momentum/reversion/sentiment/fundamental/risk) used by every agent.
  - Optional upgrades: `finbert_pipeline.py`, `portfolio_optimizer.py`,
    `quantstats_analytics.py`.
- **Agent registry** — `ensemble`, `tradingagents`, `ai_hedge_fund`,
  `vibe_trading`, `finrobot`, `freqai`, `qlib`, `finrl`, `nautilus`,
  `hummingbot`, `octobot`, `jesse`. Each returns a working signal and falls back
  to the local engine when an external service isn't configured.
- **Routers** — auth, dashboard, market, stocks, crypto, forex, prediction
  markets, **signals**, agents, backtest, sentiment, portfolio, settings,
  websocket, health, metrics.
- **Tasks** — Celery workers/beat *optionally*; otherwise tasks run inline so
  the API works without Redis.

### Frontend (React 18 · Vite · TypeScript · Tailwind · Zustand · React Query)
- Dashboard (metrics, performance, agent status), **Signals scanner + ML
  precision panel**, **Execution & Orders** desk, Markets, Agents fleet,
  **Backtesting suite** (Simulator, Strategy Lab, Optimizer, Playbook, Results),
  Sentiment, Portfolio, Settings — with auth flow and typed API client.
  Settings → **AI Providers** manages any number of endpoints (preset picker +
  fully custom, test connection, fetch models, set default).
- **Backtesting suite**: the Simulator exposes every advanced-engine input
  (costs, exits, sizing, risk controls, shorting, Monte Carlo) with presets and
  shared validation; **Strategy Lab** builds AND/OR/NOT rule trees from the
  catalog's 64 whitelisted indicators and operators with live descriptions and
  11 research-backed presets (RSI pullback, golden cross, MACD/trend filter,
  Supertrend + ADX, Turtle/Donchian breakout, Connors RSI-2, Keltner breakout,
  time-series momentum + ADX, Bollinger reversion, volume breakout);
  **Optimizer** runs grid search for 14 strategies, shows the in-sample
  leaderboard, untouched holdout result, top-k out-of-sample comparison,
  Deflated Sharpe and Monte Carlo; **Playbook** tab documents the evidence,
  tested rules, regimes, caveats and indicator field guide; **Results** renders
  the equity curve, drawdown, monthly-return heatmap, trade ledger, cost
  breakdown, risk events and Monte Carlo fan chart.
- **Execution desk**: Demo/Real account switch with activation checklist, a
  ticket supporting the account mode's allowed order types (Demo: market,
  limit, stop, stop-limit, trailing stop; Real: market, limit) with conditional
  trigger inputs, preview/guard status, confirmation for live orders, a
  Demo-only TWAP/VWAP algo card with slice progress and cancel, a TCA card
  (shortfall tiles, by-order-type table, recent covered fills) and an orders
  table with type/trigger details (trailing-stop live level, triggered badge).
  Demo state auto-refreshes every 15 s while the tab is visible.
- **Chart Terminal** (`/chart`): a TradingView-style workspace built in-app on
  Apache-2.0 `lightweight-charts` plus our own canvas overlay — 26 chart
  indicators/studies, **25 drawing tools** (trend/ray/extended lines, horizontal
  ray/line, vertical line, arrow, Fib retracement/extension/channel, **Fib time
  zones**, **Gann fan**, rectangle, ellipse, parallel channel, **regression
  channel**, Andrew's pitchfork, **order block**, **fair value gap**, freehand
  brush, text note, long/short position boxes, measure) with object
  show/hide/lock, undo/redo and per-symbol persistence. The drawing overlay
  sits above the chart panes so clicks and drags land on the drawing canvas
  (previously it was stacked beneath the candles and tools appeared dead); the
  redraw loop has a fallback for throttled/embedded browsers. Real-time ticks
  from `/ws/market` update the watchlist, header price and forming candle
  without waiting for the REST poll; a top-bar pill shows `stream live` or
  `polling`. Screener, technicals gauge, price alerts, watchlist and snapshot
  export are built in. Every series is
  badged with its true upstream (`LIVE · BINANCE`, `LIVE · BYBIT`, `LIVE · OKX`,
  `LIVE · TWELVEDATA`, `LIVE · FINNHUB`, `LIVE · SWISSQUOTE`, `LIVE · GOLDAPI`,
  `LIVE · CNBC`, `LIVE · YAHOO`, `LIVE · POLYGON`, `LIVE · ALPACA`, `LIVE · CCXT`,
  `SYNTHETIC DATA`) across a global feed chain: keyed providers → Yahoo → CCXT
  exchanges → simulator (`DATA_FEED_POLICY=official` skips Yahoo and OpenBB so
  only documented keyed APIs, direct exchange APIs and the labelled simulator
  remain; there is no keyless official global stock/ETF/FX feed). The symbol
  search / watchlist "Global feeds" inventory lists the live streaming venues
  too: **Binance (real-time WS)**, **Bybit (real-time WS)**, **OKX (real-time
  WS)**, **Swissquote BBO (~2 s FX + spot metals)** and the **keyless tape
  (CNBC + gold-api)**. Pin `Swissquote` per panel to stream spot metals/FX
  independently of any keyed vendor. See [`docs/CHART.md`](docs/CHART.md).
- **Multi-chart split workspace** (the **Split** button in the chart top bar):
  divide the screen into an auto grid or fixed **2×1 / 1×2 / 2×2 / 3×2 / 3×3**
  layouts. **Add chart** adds panels (up to 9); each panel has its own **symbol,
  interval, chart type, live source, indicators and drawings**. Live sources
  can be pinned per panel: crypto → **Auto / Binance / Bybit / OKX**; FX &
  metals → **Auto / Swissquote / Twelve Data / Keyless tape**; stocks/ETFs →
  **Auto / Finnhub / Keyless tape**; indices/commodities → **Auto / Keyless
  tape**.
  Panels are rearranged by **dragging the ⠿ handle** onto another panel or with
  the ‹ › buttons; each can be refreshed, opened in the full single-chart
  workspace, or closed (closing the last one returns to single view). Layout,
  panels, sources and indicators persist in browser storage and split mode
  survives reloads. One shared `/ws/market` socket streams all panels with
  per-panel source pinning.
- **Floating AI Analyzer browser extension** (`extension/`, Manifest V3 for
  Chrome/Edge): a draggable Shadow-DOM panel that overlays **TradingView, HFM,
  Exness, MT5 WebTrader** and other chart sites. It detects the symbol on the
  host page (or takes a manual symbol), then reads **OmniTrader's own**
  real-time price and multi-timeframe analysis via a read-only backend
  endpoint (`GET /api/analyzer/analyze`) — so a lagging broker chart can never
  freeze the analyzer's price or signals. Shows independent price/freshness
  (Swissquote BBO bid/ask + tick age), consensus lean across 15m/1h/4h/1d,
  confidence/agreement, strict high-conviction filter status with historical
  hit-rates, support/resistance + ATR, an illustrative paper-only ATR plan,
  news/macro/calendar context, and a best-effort host-page price comparison
  (display-only). The toolbar popup handles backend URL/connection test,
  sign-in (token kept only in the service worker's session storage, never
  exposed to pages), preferences and show/hide. Paper-only, not investment
  advice, no orders can be placed. See [`docs/EXTENSION.md`](docs/EXTENSION.md)
  and [`extension/README.md`](extension/README.md).
- **Settings → Live Data**: real-time provider health card (crypto/stocks/forex
  provider, connected state, watched symbols, last tick age, reconnects,
  Binance/Bybit/OKX venue states) plus keyless Swissquote BBO / CNBC / gold-api
  tape counters (symbols polled, ticks, polls, last ok time, error);
  auto-refreshes every 10 s while visible. Tokens/keys are never shown.
- **Settings → Data & Brokers**: masked credential manager for 19 integrations
  across market data (Massive/Polygon, Twelve Data, Tiingo, Alpha Vantage,
  Finnhub), env-fallback LLM keys, brokers/prediction markets (incl. Alpaca,
  whose keys also power Alpaca Market Data) and Telegram. Saves to
  `backend/.env`, hot-reloads the API and runs read-only probes. Raw keys are
  never returned. A CLI helper lives at `scripts\setup_api_keys.ps1`.
  **Binance, Bybit, OKX and the keyless Swissquote BBO + CNBC/gold-api tape need no key** — they
  are always on for market data and visible under Settings → Live Data; keys
  are only optional upgrades for stocks (Finnhub), FX/metals history (Twelve
  Data) and extra chart/data providers.

### Infra
- Docker Compose (dev + prod), Nginx reverse proxy, Prometheus + Grafana,
  health checks, Makefile, TLS script.

### Tested
`936` backend tests (engine determinism, no-look-ahead, causal features, risk
limits, optimizer weights, ML pipeline, all broker adapters, LLM client + AI
provider registry (encryption at rest, key redaction, SSRF rules, CRUD,
ownership isolation, test/probe, agent review), credential storage (masking,
whitelist, control-character rejection, atomic .env writes, hot reload), keyed
market-data clients (Twelve Data / Alpaca / Massive-Polygon / Alpha Vantage /
Tiingo / Finnhub request shapes + payload validation with mock HTTP), the
official-policy feed chain, rate limiting, **trading-safety guards**,
symbol-injection defenses, **Strategy Lab DSL validation and evaluation**,
**event-driven backtester mechanics** (next-open fills, costs, stops, sizing,
shorting, drawdown breaker), **walk-forward / holdout optimizer and Deflated
Sharpe / Monte Carlo robustness**, **paper order triggers** (stop, stop-limit,
trailing stop), **TWAP/VWAP algo scheduling, retries, cancellation and
Demo-only enforcement**, **TCA shortfall math**, symbol-injection defenses,
**extended indicator causality (ADX/DMI, Supertrend, Ichimoku, Donchian,
Keltner, RSI-2, OBV, MFI, VWAP…)**, **the seven new evidence-based strategies**
in the vectorised and event-driven engines + optimizer grids, **Binance-first
crypto stream handlers with Bybit/OKX failover and `/ws/market` tick push**,
**per-source tick storage and source-pinned subscriptions/queries (Binance,
Bybit, OKX, Twelve Data, Finnhub, Swissquote, keyless) plus delayed-flag clearing on fresh
ticks**, **keyless Swissquote BBO real-time spot metals/FX tape** (freshest
exchange timestamp wins, stale-vendor protection, source aliases/pinning),
**Floating AI Analyzer** (symbol normalization, multi-timeframe consensus,
levels + illustrative paper plan, fresh live-tick preference, auth/input
validation, secret-free responses) and **extension static invariants** (MV3
least privilege, session-only token handled by the background worker, no
unsafe DOM sinks, read-only endpoint allowlist), **security hardening** (news headline URLs restricted to http/https,
masked provider errors, agent-log paths taken from the verified DB id and
path-sanitised), full API smoke + agent lifecycle + execution + backtest + chart workspace
(prev-close semantics, global feed chain, multi-exchange CCXT, screener
caching, CORS-on-429).
Run with `make test-backend`.

> **Integration guide:** [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md) ·
> **Safety guide:** [`docs/SAFETY.md`](docs/SAFETY.md) ·
> **Database guide:** [`docs/DATABASE.md`](docs/DATABASE.md) ·
> **Deployment guide:** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

---

## Quick start

### Option A — local, no Docker (SQLite, zero config)

```bash
# Backend
cd backend
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt   # macOS/Linux
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000

# Frontend (new terminal)
cd frontend
npm install
npm run dev        # http://localhost:5173  (proxies /api -> :8000)
```

Or one command: `./run.ps1` (Windows) or `./run.sh` (macOS/Linux).

Then:
- API docs: http://localhost:8000/api/docs
- Seed a demo user + agent fleet: `python -m scripts.seed_db` (from `backend/`)
  → login `admin` with the password from `OMNITRADER_ADMIN_PASSWORD`, or the one-time generated password printed when the admin is created
- See the engine work: `python -m scripts.demo` (from `backend/`)

### Option B — Docker (Postgres/TimescaleDB + Redis + Celery)

```bash
cp .env.example .env          # edit if you like
make build
make up                       # frontend http://localhost, API http://localhost/api/docs
make seed
```

Services: `postgres` (Timescale image), `redis`, `backend`, `celery-worker`,
`celery-beat`, `frontend`, `nginx`, `prometheus`, `grafana`.

### Option C - native PostgreSQL on Windows

```powershell
# Creates role + database, generates a strong app password, migrates the schema
powershell -ExecutionPolicy Bypass -File .\scripts\setup_postgres.ps1

# Rotate that password later (updates .env, restarts the API, rolls back on failure)
powershell -ExecutionPolicy Bypass -File .\scripts\rotate_db_password.ps1

# Optional: rotate automatically every 30 days
.\scripts\rotate_db_password.ps1 -InstallTask -EveryDays 30

# Rotate the postgres superuser (admin) password
.\scripts\rotate_superuser_password.ps1

# Always-on server: starts at boot, restarts on crash or failed health checks (elevated PowerShell).
# One process serves the API and the built UI at http://localhost:8000
.\scripts\install_always_on.ps1
```

The app password is stored only in `backend/.env` (gitignored) and is never
printed or logged. When the always-on task owns the API, manual rotation must
run from an elevated PowerShell (the script detects this and exits 2 otherwise);
the scheduled rotation task does it as SYSTEM. Full details, backup/restore and
troubleshooting: [`docs/DATABASE.md`](docs/DATABASE.md).

---

## The engine, demonstrated

`python -m scripts.demo` runs the real pipeline. Representative output on the
deterministic dataset (hybrid = technical ensemble + ML meta-model):

```
SYMBOL          RET%  SHARPE   MAXDD%   WIN%  TRADES | OOS SHARPE  OOS RET%
SPY            85.73    0.65   -19.20   56.6     152 |       0.65      70.55
AAPL          258.50    0.99   -22.45   55.3     123 |       0.71     105.27
NVDA          420.35    1.10   -22.00   50.5     105 |       1.11     236.73
TSLA          194.73    0.76   -26.77   42.5     134 |       0.64     102.91
BTC/USDT     6894.74    2.19   -18.84   45.6     169 |       1.14     415.49
ETH/USDT     3541.57    1.97   -21.11   56.4     225 |       1.96    1814.35
XAUUSD       2831.68    1.83   -20.65   51.2     203 |       0.80     204.94
EURUSD         27.50    0.63    -6.48   63.3     150 |       0.43      20.40
Mean Sharpe: 1.27   Median: 1.04   Positive: 8/8
```

The ML meta-model's **out-of-sample precision rises with confidence** — the
actionable edge (crypto/gold; equities are trend-dominated so timing edge is
small):

```
SYMBOL        ACC   BASE    EDGE    AUC | precision@0.55  @0.60
BTC/USDT    0.579  0.517  +0.062  0.613 |          0.606  0.627
ETH/USDT    0.583  0.516  +0.067  0.608 |          0.603  0.620
XAUUSD      0.581  0.520  +0.060  0.605 |          0.628  0.641
```

Key point: **out-of-sample Sharpe tracks in-sample** and precision improves as
confidence increases — evidence of a genuine, risk-controlled edge rather than
curve fitting. (Live-feed numbers differ from the deterministic dataset.)

---

## How signals are produced

```
OHLCV ──► features ──► 4 sleeves ──► weighted score ─┐
            │                                          ├─► hybrid score ──► threshold ──► action
            └─► ML meta-model (P(up), purged WF) ──────┘        │
                                                                 └─► confidence (agreement-calibrated)
                                                                 └─► volatility regime ──► position size
```

- **Trend**: price vs SMA-50/200, rolling OLS slope.
- **Momentum**: 20/60-day returns, MACD histogram / ATR.
- **Mean-reversion**: Bollinger z-score, RSI extremes.
- **Volume**: volume z-score × 5-day direction.
- **ML meta-model**: logistic regression on 16 features → P(up); blended with
  the technical score (`ml_weight`, default 0.5).
- **Risk**: realized-vol regime, ATR; drives sizing and gating.

Backtests shift signals by one bar (no look-ahead), charge commission +
slippage on turnover, and the ML model is retrained in expanding windows so
every prediction is genuinely out-of-sample.

---

## Premium research & execution

### Real-time data: what runs free, what is keyed

| Market | Streaming source | Free? | Notes |
|---|---|---|---|
| **Crypto** (`BTC/USDT`, `ETH/USDT`, …) | **Binance, Bybit and OKX** public WebSockets stream **concurrently** (each keeps its own live tick; Binance is the default/headline, automatic failover on outage); CCXT history is pinned to the chosen venue | **Yes, keyless** | Public exchange streams; no key or subscription. Cap 60 symbols per feed. Multi-chart panels can pin `binance`, `bybit` or `okx` per chart. |
| **US stocks / ETFs** (`AAPL`, `SPY`, …) | **Finnhub** WebSocket (keyed); keyless CNBC tape fallback | Free Finnhub tier / keyless fallback | Keyed Finnhub gives tick-by-tick US trades; without it the 8 s CNBC tape updates quotes. |
| **Forex majors & crosses** (`EURUSD`, `GBPUSD`, `USDJPY`, …) | **Twelve Data** WebSocket (keyed) + keyless **CNBC** tape | Free Twelve Data tier / keyless fallback | Works with or without a key. OTC market — no central order book. |
| **Spot metals** (`XAUUSD`, `XAGUSD`, `XPTUSD`, `XPDUSD`) | **Twelve Data** WebSocket (keyed) + keyless **gold-api.com** tape | Free tier / keyless fallback | Real-time spot ticks and chart overlays; history from Twelve Data. |
| **Futures & indices** (`GC=F`, `CL=F`, `^GSPC`, …) | Keyed providers / Yahoo (delayed) + keyless CNBC quote tape | Free (delayed bars, live-ish quote tape) | Yahoo futures quotes are marked DELAYED; the tape gives fresher quotes for on-screen symbols. |

- **Push, not just polling**: the chart/watchlist opens an authenticated
  `/ws/market` WebSocket; subscribing registers feed interest and may pin a
  source (`{"symbol":"BTC/USDT","source":"bybit"}`), the backend flushes fresh
  ticks every ~0.75 s, and the UI merges them into the header price, watchlist
  rows and forming candle (coalesced to ~2.5 repaints/sec) while REST polls
  reconcile authoritative OHLCV every 6–15 s. `GET /api/chart/ohlcv` and
  `/api/chart/quotes` accept `source=auto|binance|bybit|okx|twelvedata|finnhub|keyless`.
- **No false DELAYED badges**: a fresh streaming tick clears inherited
  `delayed`/`stale` flags on both chart payloads and watchlist quote rows
  (previously XAUUSD/EURUSD stayed orange `DELAYED` even while Twelve Data /
  gold-api / CNBC ticks were arriving), and OTC FX/metals ticks stay overlaid
  for up to 3 minutes on 1m charts during quiet periods.
- **Transparency**: the chart header shows `LIVE · BINANCE` / `LIVE · BYBIT` /
  `LIVE · OKX` / `LIVE · FINNHUB` / `LIVE · TWELVEDATA` / `LIVE · GOLDAPI` /
  `LIVE · CNBC` / `DELAYED · YAHOO` / `SYNTHETIC DATA` plus `stream live` or
  `polling`, live-tick age, and market-closed status. `GET /api/chart/live/status`
  reports each feed's provider, connection state, last-tick time and per-venue
  crypto states (`venues.binance/bybit/okx`) without leaking any token.
- **Limits**: free feeds can lag, throttle or differ slightly between
  providers; depth/L2 order-book data requires the keyed vendor/broker path;
  forex and spot metals are OTC (no exchange order book). Nothing here is a
  guarantee of execution quality or profit.

### Backtesting suite
- **Simulator** — full control over the event-driven engine: fee/slippage/
  spread/impact bps, max participation, stop-loss / trailing-stop / take-profit
  / time stops, sizing mode (signal, fixed fraction, vol target, risk per
  trade, fractional Kelly), max position, drawdown circuit breaker, cooldown,
  long-only or shorts, and Monte Carlo path count/seed. Output includes equity
  and drawdown curves, closed-trade ledger, monthly returns, cost breakdown,
  benchmark-relative metrics and risk events.
- **Strategy Lab** — compose long/short entry and exit rules from whitelisted
  indicators with AND/OR/NOT groups (e.g. `close > sma_200`, `rsi_14 < 45`,
  `close crosses above sma_50`). Rules are validated server-side; unknown
  indicators, operators, bad nesting or exceeding the condition limit return a
  400 — no code is evaluated. Runs through the same event-driven engine and
  returns a readable rule description.
- **Optimizer** — choose a strategy, objective (Sharpe, Sortino, Calmar,
  profit factor, total return, CAGR), in-sample fraction and parameter grid
  (bounded candidate count). Candidates are scored **in-sample only**; the
  winner is then evaluated **once on the untouched chronological holdout**.
  The top-k in-sample candidates are also scored out-of-sample so overfitting
  is visible. Results report the holdout Sharpe **deflated for the number of
  trials** (Deflated Sharpe probability) and a **Monte Carlo** bootstrap of
  the holdout returns (paths + seed reported for reproducibility), plus
  rank-adjusted comparisons and warnings.
- **Walk-forward** — anchored folds with in-sample threshold selection and
  out-of-sample scoring.

These are historical simulations and statistical summaries, not predictions.
Optimizer and Monte Carlo outputs describe what *could* have happened under
the tested assumptions; they do not guarantee future returns.

### Evidence-based strategy library (Playbook tab + Simulator/Optimizer)

The **Playbook** tab in Backtest summarises the strategy families with the
strongest published long-run evidence and maps each to a simulator strategy and
a Strategy Lab preset:

| Strategy | Idea | Default rules | Main risk |
|---|---|---|---|
| `trend_momentum` | Time-series momentum + trend filter, vol-scaled (Moskowitz/Ooi/Pedersen 2012; Hurst/Ooi/Pedersen 2017) | 60-bar return sign; long only above 200-SMA, short below; 20-bar vol targeting | Whipsaws in ranges, long drawdowns |
| `donchian` | Donchian / Turtle channel breakout | Enter on close beyond prior 20-bar high/low; exit on opposite prior 20-bar bound | False breakouts in quiet ranges |
| `supertrend` | Supertrend (ATR 10 × 3) + ADX/DMI regime filter | Trade in Supertrend direction when ADX ≥ threshold and DI agrees; exit on flip/ADX fade | Lagging entries; stop hunts |
| `rsi2` | Connors RSI-2 pullback | Long when close > 200-SMA and RSI(2) < 10; exit above 5-SMA or RSI(2) > 70 | Regime dependence, gaps, costs |
| `macd_trend` | MACD crossover + 200-SMA trend filter | Long on MACD cross up above 200-SMA; short on cross down below it | Late entries, range whipsaw |
| `adx_trend` | ADX/DMI trend-strength following | Long when ADX ≥ threshold and +DI > −DI; mirror for shorts | Choppy transitions |
| `keltner_breakout` | Keltner channel (EMA-20 ± 2×ATR-10) | Enter on close outside channel; exit at EMA-20 midline | Range whipsaws |
| `ensemble` / `hybrid` | Multi-factor ensemble (+ ML meta-model) | Weighted trend/momentum/mean-reversion/volume sleeves, volatility-target sizing | Not magic; validate weights/thresholds |

- **New indicators** (causal, available to the backtester, optimizer, Strategy
  Lab and the ML feature frame): ADX/DMI (14), Stochastic (14,3), Williams %R,
  CCI (20), MFI (14), OBV + OBV EMA-20, rolling VWAP-20, Donchian channels
  (including prior-bar bounds for breakout rules), Keltner channels, Supertrend
  (line + direction), Ichimoku (Tenkan/Kijun/Span A/B, unshifted), RSI-2, SMA-5,
  EMA-20/50 and volume ratio-20 — **64 rule indicators** in total.
- **Playbook discipline**: every preset is a template, not a signal service.
  Validate it on your symbol/timeframe with costs via the **Optimizer**
  (in-sample grid → single untouched holdout, top-k OOS, Deflated Sharpe,
  Monte Carlo) before risking anything. Evidence quality is not a profit
  guarantee; past performance does not predict future results.

### Execution desk (paper-first)
- **Advanced order types** — `stop`, `stop_limit` and `trailing_stop` are
  simulated by `PaperBroker` for **Demo/paper accounts only**: resting orders
  are re-evaluated on quote sweeps, stops trigger at market (gap-aware) with
  slippage, stop-limits become limit orders on trigger, and trailing stops
  ratchet their stop level in the favourable direction. The **Real** account
  ticket offers only `market` and `limit` and the server rejects advanced
  types on the live path.
- **TWAP / VWAP paper algos** — split a parent order into equal-time slices
  (TWAP: equal size; VWAP: U-shaped volume profile) over a chosen duration.
  Every child goes through the normal `OrderManager` safety guard and appears
  in the orders table; rate-limit / daily-limit rejections are retried with a
  15 s backoff, other rejections halt the algo, and running algos can be
  canceled. Available only on the active Demo account.
- **Transaction-cost analysis (TCA)** — for filled orders, compares the fill
  price with the reference price captured at placement: notional-weighted and
  median shortfall in bps, 90th percentile, best/worst, dollar shortfall cost,
  fees, all-in bps, coverage (uncovered fills reported separately), a
  breakdown by order type and the most recent covered fills. Demo TCA uses
  simulated fills; Real TCA reflects the live broker's fills once activated.

---

## Configuration

All settings are environment-driven (`backend/app/config.py`). Nothing is
required to run. Common knobs:

| Variable | Default | Notes |
|----------|---------|-------|
| `DATABASE_URL` | SQLite file | Set to `postgresql+asyncpg://…` for Postgres |
| `ENABLE_CELERY` | `false` | `true` uses Redis workers instead of inline tasks |
| `ENABLE_LIVE_DATA` | `true` | Live feeds with synthetic fallback (`false` = synthetic only) |
| `DATA_FEED_POLICY` | `balanced` | `official` excludes unofficial Yahoo Finance and OpenBB/yfinance so charts/trading use only documented keyed APIs → CCXT direct exchange APIs → labelled simulator |
| `POLYGON_API_KEY` / `TWELVEDATA_API_KEY` / `ALPACA_API_KEY`+`ALPACA_SECRET` / `TIINGO_TOKEN` / `ALPHAVANTAGE_KEY` / `FINNHUB_API_KEY` | empty | Optional keyed feeds tried in that priority order before Yahoo for charts, quotes, screener and the trading engine; `ALPACA_DATA_FEED` defaults to `iex` (free) vs `sip` (paid). `GET /api/chart/sources` shows what is active. Manage them in Settings → Data & Brokers |
| `USE_EXTERNAL_AGENTS` | `false` | Delegate to cloned open-source frameworks |
| `SECRET_KEY` | auto (dev) | **Required** in production. Also derives the encryption key for saved AI provider credentials — changing it makes stored keys unreadable (re-enter them) |
| `LLM_ALLOW_PRIVATE_ENDPOINTS` | `true` | Allow loopback/LAN model servers (Ollama, LM Studio, vLLM); link-local/metadata hosts are always blocked |
| `MAX_POSITION_PCT` / `DAILY_LOSS_LIMIT` / `MAX_LEVERAGE_*` | 5 / 2000 / 2–30 | Risk controls |

See `.env.example` and `.env.production.example`.

---

## API surface (selected)

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/auth/register` · `/api/auth/login` | Auth (JWT) |
| GET | `/api/signals/{symbol}` · `/api/signals/scan` | Hybrid signal / universe scan |
| GET/POST | `/api/agents` · `/api/agents/{id}/signal` | Agent fleet + signals |
| GET/POST | `/api/llm/providers` · `/api/llm/providers/{id}/test` · `/api/llm/analyze` | Any AI endpoint (saved providers, encrypted keys), connection test, reasoning |
| GET/POST | `/api/settings/connections` · `/api/settings/connections/{id}/test` | Masked credential manager + read-only probes (hot reload, no restart) |
| POST | `/api/backtest/run` · `/api/backtest/walk-forward` | Legacy + walk-forward backtests |
| GET | `/api/backtest/catalog` | Simulator config schema, Strategy Lab indicators/operators, optimizer catalog and limits |
| POST | `/api/backtest/advanced` | Event-driven backtest (`strategy: "rules"` + structured `rules` DSL for Strategy Lab) |
| POST | `/api/backtest/optimize` | Grid search on in-sample data → untouched holdout, top-k OOS, Deflated Sharpe, Monte Carlo |
| GET | `/api/backtest/precision?symbol=` | OOS ML precision by confidence |
| GET/POST | `/api/execution/{status,account,positions}` · `/api/execution/order` | Broker execution (order types per account mode) |
| GET/DELETE | `/api/execution/orders` · `/api/execution/order/{id}` | Order history with type/trigger fields, cancel |
| POST | `/api/execution/preview` | Dry-run the safety guard (no order) |
| GET/POST | `/api/execution/safety` · `/api/execution/kill-switch` | Safety status / halt |
| GET/POST/DELETE | `/api/execution/algos` · `/api/execution/algos/{id}` | Paper TWAP/VWAP execution algos (Demo only) |
| GET | `/api/execution/tca` | Transaction-cost analysis (implementation shortfall, coverage, fees) |
| GET/POST | `/api/models` · `/api/models/train` | Model registry + training |
| GET | `/api/market/quote` · `/api/market/ohlcv` | Market data |
| GET | `/api/chart/catalog` · `/api/chart/ohlcv` · `/api/chart/quotes` · `/api/chart/screener` · `/api/chart/sources` | Chart Terminal (bars, quotes, screener, feed inventory incl. Binance/Bybit/OKX/keyless tape); `ohlcv` & `quotes` accept `source=auto\|binance\|bybit\|okx\|twelvedata\|finnhub\|keyless` |
| GET | `/api/chart/live/status` · `/api/chart/tape/status` | Secret-free live-feed health (Binance/Bybit/OKX, Finnhub, Twelve Data; keyless CNBC/gold-api tape) |
| GET | `/api/prediction/markets` | PMXT / Polymarket / Kalshi |
| POST | `/api/portfolio/optimize` · `/api/portfolio/positions` | Portfolio + risk |
| GET | `/api/portfolio/risk-analytics` | VaR/CVaR/correlation |
| POST | `/api/sentiment/analyze` | Sentiment |
| WS | `/ws/market` | Authenticated real-time ticks (~0.75 s push) + quote safety net; subscriptions may pin a source per symbol |
| GET | `/api/health` · `/api/metrics` | Health / Prometheus |

---

## Project layout

```
omnitrader/
├── backend/
│   ├── app/
│   │   ├── services/      # features, signal_engine, ml_model, backtest_engine,
│   │   │                  # advanced_backtest, strategy_rules, robustness,
│   │   │                  # backtest_optimizer, analytics, risk_manager,
│   │   │                  # risk_advanced, market_data, providers,
│   │   │                  # prediction_markets, local_engine, model_registry,
│   │   │                  # execution/{paper,alpaca,ccxt,manager,algos,accounts}
│   │   ├── routers/       # API endpoints (+ execution, backtest, models, signals)
│   │   ├── models/        # SQLAlchemy models (portable SQLite/Postgres)
│   │   ├── workers/       # Celery tasks (+ inline fallback)
│   │   └── main.py
│   ├── alembic/           # migrations (portable)
│   ├── scripts/           # seed_db.py, demo.py
│   ├── tests/             # pytest suite (936 tests)
│   └── requirements*.txt
├── frontend/              # React + Vite + TS
├── extension/             # MV3 floating AI Analyzer (Chrome/Edge)
├── agents/                # optional external-framework adapters
├── infra/                 # nginx, prometheus, grafana
├── docker-compose.yml / docker-compose.prod.yml
└── Makefile · run.sh · run.ps1
```

---

## Extending toward production

The architecture is ready for the next steps, which are integrations rather than
rewrites:

1. **Real broker/exchange adapters** — Alpaca + CCXT are implemented
   (`app/services/execution/`); add IBKR/OANDA/Deriv/MT5 by subclassing `Broker`.
2. **Trained models** — plug FinRL policies / Qlib alpha models / FinBERT news
   into the ensemble as additional sleeves (`requirements-ml.txt`); the ML
   meta-model already ships and is registry-backed.
3. **Feature store + experiment tracking** — the JSON model registry exists;
   add MLflow/Optuna for scale.
4. **Full external agents** — clone the upstream repos and set
   `USE_EXTERNAL_AGENTS=true` (see `agents/README.md`).
5. **Secrets, rate limiting, monitoring** — wire a secret manager and enable the
   provided Prometheus/Grafana stack; Sentry init is optional via `SENTRY_DSN`.

---

## License

MIT License - Copyright (c) 2026 John Macharia Mwangi (Yardie-World). See [`LICENSE`](LICENSE).

The software is provided "as is", without warranty of any kind. Trading involves substantial risk of loss; nothing in this project is investment advice. Third-party components and optional upstream engines remain under their own licenses.
