# External agent adapters (optional)

These directories are **optional integrations** with open-source trading / AI
frameworks. The OmniTrader backend runs fully without them via its built-in
engines (`backend/app/services/local_engine.py`). Enable the real frameworks
only if you want their specific models:

1. Clone the upstream project into the matching directory, e.g.
   `agents/tradingagents`, `agents/ai_hedge_fund`, `agents/finrobot`, etc.
2. Point the corresponding `*_PATH` / `*_URL` variables in `.env` at it.
3. Set `USE_EXTERNAL_AGENTS=true`.

When enabled, each `backend/app/services/<agent>.py` adapter calls the external
framework and automatically falls back to the built-in engine on any error —
so a signal is always produced.

Bundled helpers:

| Path | Purpose |
|------|---------|
| `tradingagents/main.py` | Self-contained multi-analyst demo (fundamental/technical/sentiment/risk/trader) |
| `tradingagents/wrapper.py` | CLI/IPC adapter used when `USE_EXTERNAL_AGENTS=true` |
| `finrl/train.py` | FinRL training entrypoint (placeholder for the upstream trainer) |
| `finrobot/wrapper.py` | FinRobot analysis adapter |
| `vibe_trading/wrapper.py` | Vibe-Trading adapter |
| `qlib/alpha_discovery.py` | Qlib/RD-Agent alpha discovery adapter |

> Note: none of these are required for the default, fully-working local system.
