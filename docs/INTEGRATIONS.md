# OmniTrader AI — Integration Runbook

Everything plugs in through **env vars** (`backend/app/config.py`) + a **code
seam** (`backend/app/services/…`). You fill the keys; the adapter is already
written and tested. The easiest way to fill them is **Settings → Data &
Brokers** in the app (masked fields, hot reload, read-only tests), or the CLI
helper `scripts\setup_api_keys.ps1`.

Legend: ✅ built & tested · 🧩 scaffold (interface done) · 🔑 key-only

---

## Status matrix

| Integration | Env vars | Code | Status |
|---|---|---|---|
| Paper broker (long/short) | `BROKER=paper` | `execution/paper.py` | ✅ |
| Alpaca (stocks + crypto, paper; also market data) | `ALPACA_API_KEY`, `ALPACA_SECRET`, `ALPACA_BASE_URL`, `ALPACA_DATA_FEED` | `execution/alpaca.py`, `providers.py` | ✅ |
| CCXT (Binance/any) | `BINANCE_API_KEY`, `BINANCE_SECRET`, `BROKER=ccxt` | `execution/ccxt_broker.py` | ✅ |
| OANDA (forex/CFD) | `OANDA_API_TOKEN`, `OANDA_ACCOUNT_ID`, `OANDA_ENV` | `execution/oanda.py` | ✅ |
| Deriv (synthetics/forex) | `DERIV_APP_ID`, `DERIV_API_TOKEN`, `DERIV_ACCOUNT_TYPE` | `execution/deriv.py` | 🧩 |
| PMXT (prediction markets) | `PMXT_API_KEY`, `PMXT_BASE_URL`, `PMXT_TRADE_BASE_URL` | `prediction_markets.py` | ✅ reads, 🧩 writes |
| Polymarket (Gamma/CLOB) | `POLYMARKET_KEY` | `prediction_markets.py` | ✅ reads |
| Kalshi (public markets) | `KALSHI_KEY` | `prediction_markets.py` | ✅ reads |
| LLM reasoning | `LLM_PROVIDER`, `LLM_MODEL`, `OPENAI_API_KEY`/…, `TOKEN_HARBOR_API_KEY` | `llm_client.py` | ✅ |
| Massive (Polygon.io) / Twelve Data / Tiingo / Alpha Vantage / Finnhub | `POLYGON_API_KEY`, `TWELVEDATA_API_KEY`, `TIINGO_TOKEN`, `ALPHAVANTAGE_KEY`, `FINNHUB_API_KEY` | `providers.py` | ✅ |
| Feed policy | `DATA_FEED_POLICY=balanced` (default) / `official` | `providers.py`, `chart_data.py`, `market_data.py` | ✅ |
| OpenBB | `ENABLE_OPENBB=true`, `OPENBB_URL` | `market_data.py` | ✅ (opt-in; skipped under `official` policy) |
| FinBERT sentiment | — | `finbert_pipeline.py` | ✅ (fallback) |
| Telegram alerts | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `notification_service.py` | ✅ |
| Sentry | `SENTRY_DSN` | `main.py` | ✅ (needs `pip install sentry-sdk`) |

---

## Credentials: UI and safe storage

**Settings → Data & Brokers** groups every keyed integration:

| Group | Integrations |
|---|---|
| Market data | Massive (Polygon.io), Twelve Data, Tiingo, Alpha Vantage, Finnhub |
| AI models (env fallback) | OpenAI, Anthropic, DeepSeek, Groq, Token Harbor, Google Gemini, OpenRouter, Cerebras, SambaNova, NVIDIA NIM, Cloudflare Workers AI, Hugging Face, SiliconFlow, Nebius, Z.AI, Alibaba Model Studio (Qwen), Cohere, Together AI, Mistral |
| Brokers & prediction markets | Alpaca, Binance, OANDA, IBKR, Deriv, Polymarket, Kalshi, PMXT |
| Notifications | Telegram bot + chat |

The catalog currently exposes **4 groups, 33 integrations and 39 fields** (19 AI-model providers, 14 of them free-tier friendly presets). Key fields are multi-key pools: the saved slots are `ENV`, `ENV_2`, ... `ENV_10`; the API rotates across them, cools down throttled keys independently and compacts the list when a key is removed. The **Data & Brokers** page supports search, a "Free tier only" filter, per-key replace/remove, extra draft rows and a bulk paste box (one key per line or comma-separated) that queues many keys for one Save.

How it behaves:

- `GET /api/settings/connections` returns the catalog with **masked** values and
  `configured` / `testable` flags. Raw secrets never leave the server.
- `PUT /api/settings/connections` accepts `{ "values": {ENV: "…"}, "clear": [ENV] }`.
  Only whitelisted keys are accepted; control characters and over-long values
  are rejected (prevents `.env` line injection). The writer preserves comments
  and unrelated lines, writes atomically, then hot-reloads the shared `Settings`
  object and the process environment — no restart needed.
- `POST /api/settings/connections/{id}/test` runs a **read-only** probe:
  one AAPL daily request (Massive/Polygon, Twelve Data, Tiingo, Alpha Vantage),
  one quote (Finnhub), a models list (OpenAI/Anthropic/DeepSeek/Groq/Token Harbor), account
  summary (Alpaca/Binance/OANDA) or Telegram `getMe`/`getChat`. It never places
  an order.
- Integrations without a safe probe (IBKR, Deriv, Polymarket, Kalshi, PMXT) are
  marked "manual verification only" instead of pretending to check them.
- Storing a broker key **does not** enable live trading. `PAPER_ONLY=true`,
  `LIVE_TRADING_ENABLED=false`, the exact `LIVE_TRADING_ACK` phrase and
  per-order `confirm=true` all still apply.

CLI helper (same file, same safety):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_api_keys.ps1 -Prompt
# or supply individual keys:
.\scripts\setup_api_keys.ps1 -PolygonKey "..." -TwelveDataKey "..." -FinnhubKey "..."
```

The script only writes the keys you provide, preserves other lines and never
touches the safety locks. The app's Settings tab remains the recommended path
because it validates and optionally probes each key immediately.

---

## Execution brokers

Set **one** `BROKER` and its keys. Orders flow: API → `OrderManager` (risk gate)
→ broker → `orders/positions/trades` tables.

### Alpaca (US stocks — start here, paper)
```
BROKER=alpaca
ALPACA_API_KEY=...
ALPACA_SECRET=...
ALPACA_BASE_URL=https://paper-api.alpaca.markets
ALPACA_DATA_FEED=iex        # iex (free) | sip (paid market-data plan)
EXECUTION_DRY_RUN=false
```
- Keys: https://app.alpaca.markets → Paper account → API keys
- Docs: https://docs.alpaca.markets
- Live: `https://api.alpaca.markets` (after paper proves out)
- Crypto uses `BTC/USD` (handled automatically).
- The same keys power the official **Alpaca Market Data** chart source for US
  stocks/ETFs (`ALPACA_DATA_FEED=iex` by default) and `BASE/USD` crypto; storing
  them never enables live trading.

### CCXT / Binance (crypto)
```
BROKER=ccxt
BINANCE_API_KEY=...
BINANCE_SECRET=...
```
- Keys: https://www.binance.com/en/my/settings/api-management
- Testnet: https://testnet.binance.vision
- Docs: https://docs.ccxt.com · https://developers.binance.com
- Requires `pip install ccxt` (in `requirements-ml.txt`).

### OANDA (forex / CFD)
```
BROKER=oanda
OANDA_API_TOKEN=...
OANDA_ACCOUNT_ID=101-001-1234567-001
OANDA_ENV=practice
```
- Token: https://www.oanda.com/demo-account/tpa/personal_token (practice)
- Docs: https://developer.oanda.com
- Practice: `https://api-fxpractice.oanda.com` · Live: `https://api-fxtrade.oanda.com`
- Instruments use `EUR_USD` (auto-mapped from `EURUSD`).

### Deriv (synthetics / forex)
```
BROKER=deriv
DERIV_APP_ID=...
DERIV_API_TOKEN=...
DERIV_ACCOUNT_TYPE=demo
DERIV_DEFAULT_STAKE=10
DERIV_DEFAULT_CONTRACT=CALL
```
- App/token: https://app.deriv.com/account/api-token
- Docs: https://api.deriv.com/docs
- WS: `wss://ws.derivws.com/websockets/v3?app_id=APP_ID`
- Contract params can be passed per order via `metadata`
  (`contract_type`, `stake`, `duration`, `duration_unit`, `deriv_symbol`).
- Scaffold: authorize/balance/portfolio/buy implemented; verify contract
  parameters in demo before enabling live.

### Prediction markets — PMXT (hosted, covers Polymarket + Kalshi)
```
PMXT_API_KEY=pmxt_live_...
PMXT_BASE_URL=https://api.pmxt.dev
PMXT_TRADE_BASE_URL=https://trade.pmxt.dev
```
- Key: https://pmxt.dev/dashboard
- Docs: https://pmxt.dev/docs
- Reads: `/api/prediction/markets?venue=pmxt`
- Trading: `PredictionMarketClient.create_order(...)` → `POST /v0/trade/createOrder`
- Self-host: https://github.com/pmxt-dev/pmxt

Direct venue readers (no key needed for public data):
- Polymarket Gamma `https://gamma-api.polymarket.com` · https://docs.polymarket.com
- Kalshi `https://external-api.kalshi.com/trade-api/v2` · https://docs.kalshi.com · keys https://kalshi.com/account/profile

---

## AI providers (any API key — not limited to OpenAI/Anthropic)

The app ships with a **provider registry** so you can connect any endpoint that
speaks one of two wire protocols, the same way you add a custom provider in
OpenCode:

| Protocol (`kind`) | Path used | Typical providers |
|---|---|---|
| `openai_compatible` | `POST {base_url}/chat/completions`, `GET {base_url}/models` | OpenAI, OpenRouter, Token Harbor, Groq, DeepSeek, Google Gemini (OpenAI-compatible), Mistral, Together, Fireworks, xAI, Perplexity, Cerebras, DeepInfra, Hugging Face router, Azure OpenAI, Ollama, LM Studio, vLLM/TGI, LiteLLM, any company gateway, any custom URL |
| `anthropic` | `POST {base_url}/v1/messages`, `GET {base_url}/v1/models` | Anthropic (native) |

The 21 built-in catalog presets only pre-fill the form — every field stays
editable, and **"Custom / self-hosted (any API)"** is a first-class choice.
This is not a whitelist: if a service implements the OpenAI chat-completions or
Anthropic messages shape, it can be connected without code changes.

### Configure in the UI

1. Open **Settings → AI Providers** (signed in as any user).
2. Click **Add provider** (or one of the preset shortcuts), pick a preset or
   leave it on *Custom*, and fill in:
   - **Display name** / **Name** (slug used by agents, e.g. `my-gateway`)
   - **Protocol**: OpenAI-compatible or Anthropic
   - **Base URL**: API root (usually ends in `/v1`); a full
     `.../chat/completions` URL also works
   - **Authentication**: `Bearer` (`Authorization: Bearer <key>`), custom header
     (header name + optional value prefix, e.g. `x-api-key` or `api-key`),
     query parameter (name, e.g. `key`), or `None` for local servers
   - **API key** (stored encrypted; never returned by the API — only the last
     four characters are shown as a hint)
   - **Model** (free text; **Fetch** calls the provider's `/models` endpoint)
   - **Extra headers** (JSON object, e.g. OpenRouter's `HTTP-Referer` / `X-Title`)
3. **Test connection** sends a minimal completion before saving; **Test** on a
   saved row re-checks it and records latency/error.
4. **Default** marks the provider agents use when none is specified.
   Deleting/disabling the default promotes another enabled provider.

### Use with agents

Agents choose a provider per agent. On the Agents page open an agent's
configuration:

- **LLM Provider**: *Default provider* or any saved provider by name
- **Model override** (optional): use a different model than the provider's default
- **Ask this model to review each signal** (`config.use_llm = true`): adds an
  `llm_review` block (`provider`, `model`, `source`, `decision`) to
  `/api/agents/{id}/signal`. Off by default because it adds latency/API usage.
  LLM failures never break the signal — they are returned in `llm_review.error`
  with the key redacted.

### Credential storage & network rules

- Keys (and extra headers) are encrypted at rest with Fernet; the key is derived
  from `SECRET_KEY` via PBKDF2-HMAC-SHA256 (120k iterations, format `v1:<token>`).
  Keep `SECRET_KEY` stable. If it changes, providers show
  `credentials_error` and you re-enter the key (never a 500).
- Error messages are scrubbed of the configured key and `sk-…` / `Bearer …` /
  `pmxt_live_…` / `APCA-…` patterns before being stored or returned.
- Base URLs must be `http(s)` with no embedded credentials/fragment. Link-local
  (`169.254.0.0/16`), unspecified/multicast/reserved ranges and cloud metadata
  hosts (`metadata.google.internal`, etc.) are always blocked. Loopback/LAN
  endpoints (Ollama, LM Studio, vLLM) are allowed by default; set
  `LLM_ALLOW_PRIVATE_ENDPOINTS=false` to allow only public endpoints.
- HTTP redirects are disabled for provider calls. Extra headers reject
  hop-by-hop names (`Host`, `Content-Length`, …) and CR/LF injection.

### API endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/llm/catalog` | Presets (incl. `custom`) |
| GET/POST | `/api/llm/providers` | List / create a provider (key encrypted) |
| PATCH/DELETE | `/api/llm/providers/{id}` | Update / remove (blank key keeps stored key) |
| POST | `/api/llm/providers/{id}/test` | Test a saved provider |
| GET | `/api/llm/providers/{id}/models` | List models via provider `/models` |
| POST | `/api/llm/providers/{id}/default` | Make default |
| POST | `/api/llm/test` · `/api/llm/probe` | Test/probe an unsaved draft (optionally reusing a stored key via `provider_id`) |
| GET | `/api/llm/status` | Active provider (saved default or env fallback) |
| POST | `/api/llm/analyze` | Structured trade decision (`provider` optional → default) |

Providers are per-user: another user cannot list, test, edit or delete them.

### Env fallback (still supported)

If a user has no saved providers, `LLMClient` falls back to the env keys
(`openai | anthropic | deepseek | groq | tokenharbor | ollama`):

```
LLM_PROVIDER=openai       # or anthropic/deepseek/groq/tokenharbor/ollama
LLM_MODEL=gpt-4o-mini
OPENAI_API_KEY=...
# local/free alternative:
# LLM_PROVIDER=ollama
# LLM_BASE_URL=http://localhost:11434/v1
```

**Token Harbor** is built in as provider `tokenharbor` with a multi-key-capable
`TOKEN_HARBOR_API_KEY` (Universal Key, `thk_live_…`). It uses the
OpenAI-compatible base `https://tokenharbor.ai/v1` with Bearer auth and
defaults to `deepseek-v4.1-flash:free`. One Universal Key lists and reaches the
whole Token Harbor catalogue; `:free` routes work without a paid plan (shared
rolling 7-day allowance), while paid routes require an active plan or wallet
balance. Both the masked Settings catalog and the AI Providers preset expose
`GET /v1/models` discovery. Token Harbor is an LLM gateway only and never
changes broker or trading-safety settings.

A saved default provider always takes priority over env keys.

---

## Market data providers (global feed chain)

Both the trading engine (`market_data.py`) and the Chart Terminal
(`chart_data.py`) resolve bars through the same global chain:

```
balanced (default):  keyed providers  →  Yahoo Finance  →  CCXT exchanges  →  simulator
official policy:     keyed providers  →  CCXT exchanges  →  simulator
```

Keyed providers are tried first **in priority order** — Massive (formerly
Polygon.io) → Twelve Data → Alpaca → Tiingo → Alpha Vantage — and only those
with credentials configured are contacted. With no keys the keyless chain runs
as before. Every provider response is normalized and validated (finite positive
OHLC, non-negative volume, high/low repaired around open/close, de-duplicated
and sorted); vendor errors, HTML/JSON shape changes and HTTP failures return
`None` so the chain falls through cleanly.

**`DATA_FEED_POLICY`** (`backend/.env`):

- `balanced` (default) — keeps keyless Yahoo Finance as the global fallback and
  lets OpenBB run when enabled. Configured keyed providers still outrank Yahoo.
- `official` — excludes unofficial Yahoo Finance and OpenBB/yfinance entirely
  (chart bars, quotes, screener and the trading engine). Only documented keyed
  APIs, CCXT direct exchange APIs and the deterministic simulator remain. With
  no key configured, stocks/FX/indices fall to `SYNTHETIC DATA` and crypto
  still uses CCXT.

**There is no keyless official global stock/ETF/FX/indices/futures feed.** The
stable paths are licensed keyed APIs (Massive/Polygon, Twelve Data, Tiingo,
Alpha Vantage), a broker data API (Alpaca — US stocks/ETFs and USD crypto), or
direct exchange APIs (CCXT crypto).

The winner's id is what the chart badge shows (`LIVE · YAHOO`,
`LIVE · POLYGON`, `LIVE · TWELVEDATA`, `LIVE · ALPACA`, `LIVE · CCXT`, …), and
the synthetic fallback is always labelled `SYNTHETIC DATA`. See `docs/CHART.md`
for badge semantics.

| Provider | Env | API | Classes | Docs |
|---|---|---|---|---|
| Massive (formerly Polygon.io) | `POLYGON_API_KEY` | `https://api.massive.com` → falls back to `https://api.polygon.io` | stock, ETF, index, forex, crypto | https://massive.com/docs |
| Twelve Data | `TWELVEDATA_API_KEY` | `https://api.twelvedata.com/time_series` | global stock/ETF (exchange-qualified), forex, crypto | https://twelvedata.com/docs |
| Alpaca Market Data | `ALPACA_API_KEY`, `ALPACA_SECRET`, `ALPACA_DATA_FEED` (`iex` default, `sip` paid) | `https://data.alpaca.markets/v2/stocks/bars`, `/v1beta3/crypto/us/bars` | US stock/ETF, `BASE/USD` crypto | https://docs.alpaca.markets/docs/about-market-data-api |
| Tiingo | `TIINGO_TOKEN` | `https://api.tiingo.com/tiingo/daily/{ticker}/prices` | stock, ETF (daily only) | https://www.tiingo.com/documentation |
| Alpha Vantage | `ALPHAVANTAGE_KEY` | `https://www.alphavantage.co/query` | stock, ETF, forex, crypto (native `1m`…`1h` intraday + daily only) | https://www.alphavantage.co/documentation |
| Finnhub | `FINNHUB_API_KEY` | `https://finnhub.io/api/v1/quote` | real-time quote refinement | https://finnhub.io/docs/api |
| Yahoo Finance (unofficial) | — (default; skipped with `DATA_FEED_POLICY=official`) | `https://query1.finance.yahoo.com/v8/finance/chart` | stock, ETF, index, commodity, forex, crypto | — |
| CCXT | — | per-exchange public REST (Binance, Kraken, Coinbase, Bybit, OKX, KuCoin) | crypto spot | https://docs.ccxt.com |
| OpenBB | `ENABLE_OPENBB=true`, `OPENBB_URL` | self-hosted (uses the yfinance provider; skipped under `official` policy) | self-hosted aggregator | https://docs.openbb.co |

`GET /api/chart/sources` reports which feeds this install can actually use —
`configured` / `enabled` / `asset_classes` plus `official`, `policy_blocked`
and `note` per source, and top-level `feed_policy` and dynamic `order` — and
the UI surfaces that list in the symbol picker, the chart badge tooltip and
Watchlist → Details (blocked feeds show as `blocked`, not active).

---

## Hardening (P0/P1 fixes — done)

- ✅ Paper broker **short selling** + signed position accounting.
- ✅ **Order lifecycle polling** for async brokers (`OrderManager._poll_order`).
- ✅ **Rate limiting** middleware (`RATE_LIMIT_ENABLED`, `RATE_LIMIT_PER_MINUTE`).
- ✅ **RBAC**: `get_current_superuser` (model training is superuser-only).
- ✅ **Persistent market-data cache** (`MARKET_DATA_DB_CACHE`, date-aware).
- ✅ **WebSocket push**: subscribed symbols stream live ticks from Binance/Bybit/OKX, Finnhub, Twelve Data and the keyless CNBC/gold-api tape within ~0.75 s, with a 15 s REST quote safety net.
- ✅ **Retrain + drift** Celery jobs (weekly/daily) with beat schedule.
- ✅ **CI** (`.github/workflows/ci.yml`).

---

## Verify

```bash
cd backend
PYTHONPATH=. .venv/Scripts/python -m pytest        # 917 tests
PYTHONPATH=. .venv/Scripts/python -m scripts.demo  # hybrid results + precision
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
# http://localhost:8000/api/docs
```

Smoke the new surfaces:
```
GET  /api/chart/sources
GET  /api/execution/brokers
GET  /api/llm/catalog
GET  /api/llm/providers
GET  /api/llm/status
GET  /api/prediction/markets?venue=auto
GET  /api/backtest/precision?symbol=BTC/USDT
```

---

## Free-tier AI providers (manual API keys)

The agent cannot create third-party accounts or keys. Every provider below is a
preset in **Settings -> AI Providers** and/or **Settings -> Data & Brokers ->
AI models (env fallback)**; click "Get key", create the key in the provider
console, then paste it into the UI (optionally many keys at once - see below).
Saved names are stored in `.env` and hot-reloaded.

| Preset id | Env key(s) | Base URL | Free tier notes |
|---|---|---|---|
| `google` | `GOOGLE_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` | Google AI Studio free tier, per-model RPM/RPD limits; free-tier prompts may train Google products |
| `openrouter` | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1` | `:free` model routes: 20 req/min, 50 req/day under $10 credits, 1,000 req/day at $10+ credits |
| `cerebras` | `CEREBRAS_API_KEY` | `https://api.cerebras.ai/v1` | Free developer tier with rate limits |
| `sambanova` | `SAMBANOVA_API_KEY` | `https://api.sambanova.ai/v1` | Free developer tier with rate limits |
| `nvidia` | `NVIDIA_API_KEY` | `https://integrate.api.nvidia.com/v1` | NVIDIA Developer Program free rate-limited NIM credits |
| `cloudflare` | `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` | `https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1` | Workers AI free plan: 10,000 Neurons/day |
| `huggingface` | `HF_TOKEN` | `https://router.huggingface.co/v1` | Monthly free Inference Providers credits on the HF router |
| `siliconflow` | `SILICONFLOW_API_KEY` | `https://api.siliconflow.com/v1` (or `.cn`) | Free quota on selected small models; paid models need balance |
| `dashscope` | `DASHSCOPE_API_KEY` | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` | Limited free trial quotas per model for new Model Studio accounts |
| `cohere` | `COHERE_API_KEY` | `https://api.cohere.ai/compatibility/v1` | Trial keys free with rate limits; production needs paid plan |
| `together` | `TOGETHER_API_KEY` | `https://api.together.xyz/v1` | Some serverless models have free endpoints; others bill per token |
| `groq` | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` | Free plan; default model `openai/gpt-oss-120b` (also `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`) |
| `tokenharbor` | `TOKEN_HARBOR_API_KEY` | `https://tokenharbor.ai/v1` | `:free` routes never bill but share a rolling 7-day allowance |

Also present in the catalog but not marked free-tier: OpenAI, Anthropic,
DeepSeek, Mistral (console free mode has no API usage), Nebius (trial credits
only), Z.AI (GLM Flash was free at times; verify in console), Fireworks, xAI,
Perplexity, DeepInfra and Azure OpenAI presets. Local presets (`ollama`,
`lmstudio`, `vllm`, `litellm`) are marked free-tier because they run on your own
hardware. GitHub Models was not added (retired July 30, 2026).

### Multi-key pools (one or many keys per provider)

Every key field in **Data & Brokers** is a rotating key pool. The first key is
`ENV`; extra keys are `ENV_2` ... `ENV_10` in the same `.env`. On a 401/403/429
or provider rate-limit message the offending key cools down on its own while
the pool keeps rotating; a provider is only skipped if every key is cooling.

To add many keys in the UI:
1. Open **Settings -> Data & Brokers**, search for the provider (e.g.
   `twelvedata`) or enable **Free tier only**.
2. Type keys into the draft rows, click **Add another key** for more rows, or
   paste a list into **Or paste many at once** (one per line or comma-separated)
   and click **Queue keys**.
3. Click **Save** once - all queued keys are written to free slots in one call.

Existing keys show as masked rows with per-key **replace** and **remove**;
removing a key compacts the pool so slot 1 stays primary.

---

## All-market AI agent scan (read-only)

`GET /api/agents/scan-universe` returns the selectable categories and counts:
stocks, ETFs, crypto, forex, indices, commodities and live prediction markets.
`POST /api/agents/{agent_id}/scan` accepts:

```json
{
  "categories": ["stocks", "etf", "crypto", "forex", "indices", "commodities", "prediction"],
  "symbols": [],
  "limit": 24,
  "include_prediction_markets": true,
  "ai_review": false
}
```

- `limit` is 1-48 (default 24); symbols are sampled round-robin across the
  selected categories unless explicit `symbols` are supplied (max 48).
- Scans run with bounded concurrency (4) and a 25 s per-symbol timeout; a
  failing symbol becomes an error row instead of aborting the scan.
- Prediction-market candidates are scored from implied YES probability:
  >= 60% BUY, <= 40% SELL, otherwise HOLD (heuristic, labelled in `source`).
- `ai_review: true` optionally sends the top 3 signals through the agent's LLM
  review (same as Run Signal).
- In the UI, every agent card has **Scan Markets**; choose categories, limit,
  custom symbols and options, then inspect ranked rows with action badges,
  confidence, score, price/YES probability, source and AI review.

## UAC-free restart (supervisor-managed)

The scheduled-task supervisor (`backend/scripts/supervisor.py`) exports
`OMNITRADER_SUPERVISED=1` and `OMNITRADER_SUPERVISOR_PID` to the API child.
`GET /api/settings/system` (superuser) reports supervisor status, PIDs,
paper-only locks and restart rate-limit state. `POST /api/settings/system/restart`
with `{"confirm": true}` schedules `os._exit(0)` after ~0.75 s; the supervisor
respawns uvicorn within its restart delay. The route is superuser-only,
requires `confirm: true`, answers `409` when unsupervised and `429` when a
restart is in flight or within 15 s. `scripts/restart_api.ps1` tries this API
path first when `-AdminPassword` or `$env:OMNITRADER_ADMIN_PASSWORD` is
provided, and falls back to the elevated scheduled-task restart otherwise
(`-ForceElevated` forces the old path). The UI lives in **Settings -> System**.

One elevated restart is required once to load a patched supervisor into an
already-running SYSTEM task; after that restarts are UAC-free.