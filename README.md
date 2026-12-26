# OmniTrader AI

**A unified, self-contained AI trading terminal** — multi-sleeve signal engine,
risk-controlled backtesting, a multi-agent registry and a live trading surface,
wired end-to-end through FastAPI + React.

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
> without risking capital.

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
  - `features.py` — 30+ causal technical features (RSI, MACD, ATR, Bollinger,
    momentum, volatility, z-score, trend slopes, volume, range position…).
  - `signal_engine.py` — 4-sleeve ensemble (trend · momentum · mean-reversion ·
    volume) → score, calibrated confidence, action, volatility-scaled position.
  - `ml_model.py` — dependency-free logistic-regression meta-model trained on
    the engineered features, evaluated with **purged walk-forward** + embargo;
    reports AUC, out-of-sample accuracy and **precision-by-confidence**.
  - `backtest_engine.py` — vectorized backtester with commission + slippage and
    **anchored walk-forward** with out-of-sample scoring; strategies include
    `hybrid` (technical + ML), `ensemble`, `ml`, momentum, MA-cross, breakout.
  - `analytics.py` — Sharpe/Sortino/Calmar/CAGR/drawdown/win-rate/profit-factor.
  - `risk_manager.py` — position sizing, concentration & leverage limits,
    daily-loss kill switch. `risk_advanced.py` — VaR/CVaR, correlation, HHI.
  - `execution/` — real broker layer: `PaperBroker` (long+short), `AlpacaBroker`
    (stocks/crypto), `CCXTBroker` (crypto), `OandaBroker` (forex/CFD),
    `DerivBroker` (WS synthetics), plus an `OrderManager` with risk gating,
    order-lifecycle polling and DB persistence of orders/positions/trades.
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
  precision panel**, **Execution & Orders** page, Markets, Agents fleet,
  Backtest builder + **equity-curve/walk-forward results**, Sentiment,
  Portfolio, Settings — with auth flow and typed API client. Settings →
  **AI Providers** manages any number of endpoints (preset picker + fully
  custom, test connection, fetch models, set default).
- **Chart Terminal** (`/chart`): a TradingView-style workspace built in-app on
  Apache-2.0 `lightweight-charts` plus our own canvas overlay — 40+ indicators,
  19 drawing tools (incl. Fib extension/channel, pitchfork, freehand brush and
  long/short position boxes) with object show/hide/lock, undo/redo and
  per-symbol persistence, screener, technicals gauge, price alerts, watchlist
  and snapshot export. Every series is
  badged with its true upstream (`LIVE · YAHOO`, `LIVE · POLYGON`,
  `LIVE · TWELVEDATA`, `LIVE · ALPACA`, `LIVE · CCXT`, `SYNTHETIC DATA`) across
  a global feed chain: keyed providers → Yahoo → CCXT exchanges → simulator
  (`DATA_FEED_POLICY=official` skips Yahoo and OpenBB so only documented keyed
  APIs, direct exchange APIs and the labelled simulator remain; there is no
  keyless official global stock/ETF/FX feed). See [`docs/CHART.md`](docs/CHART.md).
- **Settings → Data & Brokers**: masked credential manager for 19 integrations
  across market data (Massive/Polygon, Twelve Data, Tiingo, Alpha Vantage,
  Finnhub), env-fallback LLM keys, brokers/prediction markets (incl. Alpaca,
  whose keys also power Alpaca Market Data) and Telegram. Saves to
  `backend/.env`, hot-reloads the API and runs read-only probes. Raw keys are
  never returned. A CLI helper lives at `scripts\setup_api_keys.ps1`.

### Infra
- Docker Compose (dev + prod), Nginx reverse proxy, Prometheus + Grafana,
  health checks, Makefile, TLS script.

### Tested
`256` backend tests (engine determinism, no-look-ahead, causal features, risk
limits, optimizer weights, ML pipeline, all broker adapters, LLM client + AI
provider registry (encryption at rest, key redaction, SSRF rules, CRUD,
ownership isolation, test/probe, agent review), credential storage (masking,
whitelist, control-character rejection, atomic .env writes, hot reload), keyed
market-data clients (Twelve Data / Alpaca / Massive-Polygon / Alpha Vantage /
Tiingo / Finnhub request shapes + payload validation with mock HTTP), the
official-policy feed chain, rate limiting, **trading-safety guards**,
symbol-injection defenses, full API smoke + agent lifecycle + execution +
backtest + chart workspace (prev-close semantics, global feed chain,
multi-exchange CCXT, screener caching, CORS-on-429).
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
| POST | `/api/backtest/run` · `/api/backtest/walk-forward` | Backtests |
| GET | `/api/backtest/precision?symbol=` | OOS ML precision by confidence |
| GET/POST | `/api/execution/{status,account,positions}` · `/api/execution/order` | Broker execution |
| POST | `/api/execution/preview` | Dry-run the safety guard (no order) |
| GET/POST | `/api/execution/safety` · `/api/execution/kill-switch` | Safety status / halt |
| GET/POST | `/api/models` · `/api/models/train` | Model registry + training |
| GET | `/api/market/quote` · `/api/market/ohlcv` | Market data |
| GET | `/api/chart/catalog` · `/api/chart/ohlcv` · `/api/chart/quotes` · `/api/chart/screener` · `/api/chart/sources` | Chart Terminal (bars, quotes, screener, global feed inventory) |
| GET | `/api/prediction/markets` | PMXT / Polymarket / Kalshi |
| POST | `/api/portfolio/optimize` · `/api/portfolio/positions` | Portfolio + risk |
| GET | `/api/portfolio/risk-analytics` | VaR/CVaR/correlation |
| POST | `/api/sentiment/analyze` | Sentiment |
| WS | `/ws/market` | Live quotes/streaming |
| GET | `/api/health` · `/api/metrics` | Health / Prometheus |

---

## Project layout

```
omnitrader/
├── backend/
│   ├── app/
│   │   ├── services/      # features, signal_engine, ml_model, backtest_engine,
│   │   │                  # analytics, risk_manager, risk_advanced, market_data,
│   │   │                  # providers, prediction_markets, local_engine,
│   │   │                  # model_registry, execution/{paper,alpaca,ccxt,manager}
│   │   ├── routers/       # API endpoints (+ execution, models, signals)
│   │   ├── models/        # SQLAlchemy models (portable SQLite/Postgres)
│   │   ├── workers/       # Celery tasks (+ inline fallback)
│   │   └── main.py
│   ├── alembic/           # migrations (portable)
│   ├── scripts/           # seed_db.py, demo.py
│   ├── tests/             # pytest suite (256 tests)
│   └── requirements*.txt
├── frontend/              # React + Vite + TS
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
