# OmniTrader AI — Safety & Risk Runbook

**Design principle: the default configuration cannot lose real money.**
Live trading is triple-locked, every order passes a persistent safety guard, and
the tests assert these locks hold. Read this before you add any real API key.

---

## The safety stack (in order of enforcement)

| # | Control | Where | Default |
|---|---------|-------|---------|
| 1 | **Broker is paper** | `BROKER=paper` | ✅ paper |
| 2 | **Paper-only master lock** | `PAPER_ONLY=true` | ✅ on |
| 3 | **Live flag** | `LIVE_TRADING_ENABLED=false` | ✅ off |
| 4 | **Explicit acknowledgement** | `LIVE_TRADING_ACK` must equal `I UNDERSTAND LIVE TRADING RISK` | ✅ empty |
| 5 | **Per-order confirmation** | live order body needs `confirm=true` | ✅ required |
| 6 | **Global kill switch** | env `KILL_SWITCH` + DB state (`/api/execution/kill-switch`) | ✅ off |
| 7 | **Synthetic-data block** | live orders refuse `source=synthetic` | ✅ on |
| 8 | **Stale-quote block** | `STALE_QUOTE_SECONDS=120` | ✅ on |
| 9 | **Symbol allowlist** | `TRADING_ALLOWLIST` (required for live) | ✅ empty |
| 10 | **Hard caps** | notional / quantity / open positions / exposure / daily orders / orders-per-minute | ✅ set |
| 11 | **Shorting lock** | `ALLOW_SHORTING=false` | ✅ off |
| 12 | **Circuit breakers** | daily loss %, drawdown %, consecutive losses → auto kill switch | ✅ on |
| 13 | **Agent confidence gate** | `MIN_SIGNAL_CONFIDENCE=0.55` | ✅ on |
| 14 | **Leverage caps** | per asset class | ✅ on |
| 15 | **Idempotency** | `client_order_id` dedupe | ✅ |
| 16 | **Audit** | every attempt persisted as an `Order` (incl. rejected) | ✅ |

Live orders require **all** of 1–5 satisfied, plus 7–9, and pass 10–14. If any
circuit breaker trips on a real attempt, the **kill switch auto-engages** and is
persisted in the database so a restart does not clear it.

---

## Safe testing with real keys (recommended first)

You can connect a real key and still risk nothing:

1. Keep `BROKER=paper` and `PAPER_ONLY=true`. Add the key only for **data**
   (e.g. `ALPACA_API_KEY` with `ALPACA_BASE_URL=https://paper-api.alpaca.markets`).
2. Use the **preview** endpoint to see exactly what would happen:
   ```
   POST /api/execution/preview
   { "symbol": "AAPL", "side": "buy", "quantity": 1 }
   ```
   It returns `approved`, every `reason`, and computed metrics
   (notional, exposure %, daily P&L %, drawdown %, confirm requirement).
3. Only switch `BROKER=alpaca` (paper URL) once preview looks right. Paper
   orders there are still simulated by Alpaca.

### LLM / AI provider keys

AI keys are **not** trading credentials and never touch the broker layer. Add
them in **Settings → AI Providers** (any OpenAI-compatible or Anthropic endpoint,
including custom gateways and local Ollama/LM Studio). They are encrypted at
rest with a key derived from `SECRET_KEY`, never returned by the API (only a
last-4 hint), scrubbed from error messages, and scoped to the user who added
them. Agents only call a provider when their config has `use_llm: true`; an LLM
failure never blocks a signal or an order. See `docs/INTEGRATIONS.md`.

---

## How to arm live (deliberately painful)

Set **all** of these in `.env`, then restart:

```ini
BROKER=alpaca
ALPACA_BASE_URL=https://paper-api.alpaca.markets   # keep paper until proven!
ALPACA_API_KEY=...
ALPACA_SECRET=...

PAPER_ONLY=false
LIVE_TRADING_ENABLED=true
LIVE_TRADING_ACK=I UNDERSTAND LIVE TRADING RISK
EXECUTION_DRY_RUN=false

# Start tiny and explicit
TRADING_ALLOWLIST=AAPL,MSFT
MAX_ORDER_NOTIONAL=100
MAX_OPEN_POSITIONS=2
MAX_PORTFOLIO_EXPOSURE_PCT=20
MAX_DAILY_LOSS_PCT=1.0
MAX_DRAWDOWN_PCT=5.0
MAX_DAILY_ORDERS=5
ALLOW_SHORTING=false
```

The startup log will print **`### LIVE TRADING ARMED ###`** when armed. If you
don't see it, you are still safe. Every live order must additionally send
`"confirm": true`, and a live order on synthetic/stale data or a non-allowlisted
symbol is refused.

Switch `ALPACA_BASE_URL` to `https://api.alpaca.markets` **only after** the paper
loop has run cleanly for a while.

> **Simulated endpoints don't need arming.** Alpaca's paper URL
> (`paper-api.alpaca.markets`), OANDA `OANDA_ENV=practice`, and Deriv
> `DERIV_ACCOUNT_TYPE=demo` are treated as simulated — you can use real keys
> there without flipping the live locks. The moment you point at a real endpoint
> (`api.alpaca.markets`, `OANDA_ENV=live`, `DERIV_ACCOUNT_TYPE=real`), the full
> live-arming requirements apply.

---

## Kill switch

```bash
# engage (superuser)
curl -X POST http://localhost:8000/api/execution/kill-switch \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"active": true, "reason": "market chaos"}'
```
- Persisted in `system_state`, survives restarts.
- Also settable via env `KILL_SWITCH=true` (cannot be cleared at runtime).
- While active, **every** order (paper or live) is rejected and no submission
  reaches the broker.
- Check status: `GET /api/execution/safety`.

---

## Environment reference (safety)

| Variable | Default | Meaning |
|---|---|---|
| `BROKER` | `paper` | paper/alpaca/ccxt/oanda/deriv |
| `PAPER_ONLY` | `true` | master lock; blocks live |
| `LIVE_TRADING_ENABLED` | `false` | must be true for live |
| `LIVE_TRADING_ACK` | `""` | exact phrase to confirm intent |
| `REQUIRE_LIVE_CONFIRM` | `true` | per-order `confirm=true` |
| `KILL_SWITCH` | `false` | global halt (env) |
| `TRADING_ALLOWLIST` | `""` | required for live |
| `MAX_ORDER_NOTIONAL` | `1000` | $ per order |
| `MAX_ORDER_QUANTITY` | `10000` | units per order |
| `MAX_OPEN_POSITIONS` | `5` | distinct symbols |
| `MAX_PORTFOLIO_EXPOSURE_PCT` | `50` | gross exposure |
| `MAX_DAILY_ORDERS` | `20` | per day |
| `MAX_ORDERS_PER_MINUTE` | `5` | throughput |
| `ALLOW_SHORTING` | `false` | short selling |
| `MAX_DAILY_LOSS_PCT` | `2.0` | auto halt |
| `MAX_DRAWDOWN_PCT` | `10` | auto halt |
| `MAX_CONSECUTIVE_LOSSES` | `5` | pause |
| `MIN_SIGNAL_CONFIDENCE` | `0.55` | agent gate |
| `BLOCK_SYNTHETIC_LIVE_DATA` | `true` | data integrity |
| `STALE_QUOTE_SECONDS` | `120` | data freshness |
| `MAX_PRICE_DEVIATION_PCT` | `2.0` | limit vs market |
| `MAX_FILL_SLIPPAGE_PCT` | `1.0` | post-fill warning |
| `MAX_LEVERAGE_STOCKS/CRYPTO/FOREX` | 2/3/30 | leverage |

---

## What this does NOT protect against (be honest with yourself)

Hard controls bound *how much* can go wrong, not *whether* it does:

- **Market risk / gap risk** — prices can jump past stops; losses can exceed
  a single order's notional.
- **Slippage and liquidity** — fills may be worse than shown; we warn on
  >`MAX_FILL_SLIPPAGE_PCT` but cannot prevent it.
- **Broker/exchange outages, API changes, or rate-limit bans.**
- **Leverage/liquidation** — on margin/derivatives, losses can exceed the
  account. Start with spot/paper.
- **Model error / regime change** — the edge is statistical, not guaranteed.
- **Operational mistakes** — wrong symbol, wrong side, stale process.

Paper-trade for weeks, keep caps tiny, and use the kill switch. Never enable
live with money you cannot afford to lose.

---

## Pre-live checklist

- [ ] `GET /api/execution/safety` shows `armed:false` and you understand why.
- [ ] Previewed several orders; outputs look correct.
- [ ] Ran paper trading for a meaningful period; metrics behave.
- [ ] `TRADING_ALLOWLIST` lists only the symbols you intend to trade.
- [ ] `MAX_ORDER_NOTIONAL` / `MAX_OPEN_POSITIONS` / daily-loss caps are tiny.
- [ ] `ALLOW_SHORTING=false` unless you truly intend to short.
- [ ] Kill switch tested (`POST /api/execution/kill-switch`) and confirmed to block.
- [ ] Alerts configured (Telegram/Sentry) so you learn about failures.
- [ ] `SECRET_KEY` is strong (≥32 chars) in production.
- [ ] You still accept that you can lose money.