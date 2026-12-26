"""Central application configuration.

All settings are environment-driven and safe by default so the system can be
booted with zero external dependencies (SQLite + in-memory cache + local
engines).  Providing the usual environment variables upgrades the platform to
Postgres/TimescaleDB, Redis and the external agent micro-services.
"""
from __future__ import annotations

import os
import secrets
import sys
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _app_base_dir() -> Path:
    """Folder holding persistent files (``.env``, ``data/``, ``logs/``).

    In a PyInstaller build ``__file__`` lives in a temporary extraction
    directory that is wiped on exit, so persistent state must live next to the
    executable instead.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


# Repository layout helpers -------------------------------------------------
BACKEND_DIR = _app_base_dir()
_ENV_FILE = BACKEND_DIR / ".env"
DATA_DIR = Path(os.getenv("OMNITRADER_DATA_DIR", BACKEND_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
(DATA_DIR / "cache").mkdir(parents=True, exist_ok=True)

# A local, dependency-free database that lets the whole platform run out of the
# box.  Set DATABASE_URL to switch to Postgres/TimescaleDB.
DEFAULT_SQLITE_URL = f"sqlite+aiosqlite:///{(DATA_DIR / 'omnitrader.db').as_posix()}"

# Development-only persistent secret. Regenerating this on every start would
# invalidate issued JWTs and render ciphertext written with the previous key
# (encrypted LLM provider credentials) permanently undecryptable.
_DEV_SECRET_FILE = DATA_DIR / "secret_key"


def _load_or_create_dev_secret() -> str:
    """Return a stable per-install development SECRET_KEY.

    Created once at ``DATA_DIR/secret_key`` with owner-only permissions and
    reused thereafter. Production never reaches here (an explicit SECRET_KEY is
    required). Multi-process/thread races are handled by ``O_EXCL``.
    """
    try:
        existing = _DEV_SECRET_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass

    secret = secrets.token_urlsafe(64)
    try:
        fd = os.open(str(_DEV_SECRET_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        try:
            return _DEV_SECRET_FILE.read_text(encoding="utf-8").strip() or secret
        except OSError:
            return secret
    except OSError:
        return secret
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(secret)
    return secret


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_ENV_FILE), extra="ignore", case_sensitive=True)

    # --- Core -------------------------------------------------------------
    APP_NAME: str = "OmniTrader AI"
    VERSION: str = "1.1.0"
    ENVIRONMENT: str = "development"
    # Debug mode is off by default; an operator explicitly enabling it also
    # broadens logging/behaviour, so it must never silently default on.
    DEBUG: bool = False

    # --- Persistence ------------------------------------------------------
    DATABASE_URL: str = DEFAULT_SQLITE_URL
    TIMESCALE_URL: str = ""
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_BROKER_URL: str = "redis://redis:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/2"
    # When no broker is reachable, tasks run inline instead of failing.
    ENABLE_CELERY: bool = False

    # --- Security ---------------------------------------------------------
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    # Empty = same-origin only (the SPA is served by this API / nginx, so no
    # cross-origin allowances are needed by default). Set explicitly to allow
    # specific origins.
    CORS_ORIGINS: str = ""
    # Comma-separated IPs/CIDRs of reverse proxies whose X-Real-IP /
    # X-Forwarded-For headers are trusted. Direct peers outside this list are
    # always identified by their socket address (prevents header spoofing).
    TRUSTED_PROXIES: str = "127.0.0.1,::1"
    # Optional bearer token protecting GET /api/metrics for non-loopback callers.
    METRICS_TOKEN: str = ""

    # --- Market data ------------------------------------------------------
    OPENBB_URL: str = "http://openbb:8001"
    ENABLE_OPENBB: bool = False
    ENABLE_LIVE_DATA: bool = True          # try network feeds, fall back to synthetic
    DATA_TIMEOUT_SECONDS: float = 10.0
    # "balanced": keyed providers -> Yahoo -> CCXT -> synthetic.
    # "official": keyed official APIs -> CCXT direct exchange APIs -> synthetic
    # (unofficial Yahoo Finance and OpenBB/yfinance are never called).
    DATA_FEED_POLICY: str = "balanced"
    DEFAULT_FOREX_LEVERAGE: float = 30.0

    # --- External agent services -----------------------------------------
    TRADINGAGENTS_PATH: str = "/app/agents/tradingagents"
    AI_HEDGE_FUND_PATH: str = "/app/agents/ai_hedge_fund"
    VIBE_TRADING_PATH: str = "/app/agents/vibe_trading"
    FINROBOT_PATH: str = "/app/agents/finrobot"
    VIBE_TRADING_URL: str = "http://vibe:8005"
    FINROBOT_URL: str = "http://finrobot:8006"
    FINGPT_URL: str = "http://fingpt:8007"
    FREQTRADE_URL: str = "http://freqtrade:8080"
    NAUTILUS_URL: str = "http://nautilus:8001"
    HUMMINGBOT_URL: str = "http://hummingbot:8002"
    OCTOBOT_URL: str = "http://octobot:8003"
    JESSE_URL: str = "http://jesse:8004"
    # When true, agent services call the real external frameworks; otherwise
    # they use the built-in, self-contained engines.
    USE_EXTERNAL_AGENTS: bool = False

    # --- LLM providers ----------------------------------------------------
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    DEEPSEEK_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    # Free-tier-friendly OpenAI-compatible providers (all optional; keys are
    # entered manually in Settings -> Connections and may be pooled with the
    # matching *_2.._10 numbered variables).
    GOOGLE_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    CEREBRAS_API_KEY: str = ""
    SAMBANOVA_API_KEY: str = ""
    NVIDIA_API_KEY: str = ""
    CLOUDFLARE_API_TOKEN: str = ""
    CLOUDFLARE_ACCOUNT_ID: str = ""
    HF_TOKEN: str = ""
    SILICONFLOW_API_KEY: str = ""
    NEBIUS_API_KEY: str = ""
    ZAI_API_KEY: str = ""
    DASHSCOPE_API_KEY: str = ""
    COHERE_API_KEY: str = ""
    TOGETHER_API_KEY: str = ""
    MISTRAL_API_KEY: str = ""
    TOKEN_HARBOR_API_KEY: str = ""       # Universal Key (thk_live_...) — OpenAI-compatible gateway

    # --- Brokers / exchanges ---------------------------------------------
    ALPACA_API_KEY: str = ""
    ALPACA_SECRET: str = ""
    ALPACA_BASE_URL: str = "https://paper-api.alpaca.markets"
    # Market-data feed for Alpaca US stocks/ETFs: "iex" (free) or "sip" (paid).
    ALPACA_DATA_FEED: str = "iex"
    BINANCE_API_KEY: str = ""
    BINANCE_SECRET: str = ""
    IBKR_ACCOUNT: str = ""
    POLYMARKET_KEY: str = ""
    KALSHI_KEY: str = ""

    # --- Execution engine -------------------------------------------------
    # paper | alpaca | ccxt
    BROKER: str = "paper"
    EXECUTION_SLIPPAGE_BPS: float = 2.0
    EXECUTION_COMMISSION_BPS: float = 1.0
    EXECUTION_DRY_RUN: bool = True

    # --- Additional data providers (all optional) -------------------------
    POLYGON_API_KEY: str = ""
    TWELVEDATA_API_KEY: str = ""
    TIINGO_TOKEN: str = ""
    FINNHUB_API_KEY: str = ""
    ALPHAVANTAGE_KEY: str = ""

    # --- Prediction markets ----------------------------------------------
    PMXT_API_KEY: str = ""
    PMXT_BASE_URL: str = "https://api.pmxt.dev"
    PMXT_TRADE_BASE_URL: str = "https://trade.pmxt.dev"
    POLYMARKET_GAMMA_URL: str = "https://gamma-api.polymarket.com"
    KALSHI_BASE_URL: str = "https://api.elections.kalshi.com/trade-api/v2"

    # --- Forex / CFD / derivatives brokers --------------------------------
    OANDA_API_TOKEN: str = ""
    OANDA_ACCOUNT_ID: str = ""
    OANDA_ENV: str = "practice"          # practice | live
    OANDA_ACCOUNT_TYPE: str = "mt4"      # mt4 | mt5 | cfd

    DERIV_APP_ID: str = ""
    DERIV_API_TOKEN: str = ""
    DERIV_ACCOUNT_TYPE: str = "demo"     # demo | real
    DERIV_BASE_WS: str = "wss://ws.derivws.com/websockets/v3"
    DERIV_DEFAULT_STAKE: float = 10.0
    DERIV_DEFAULT_DURATION: int = 5
    DERIV_DEFAULT_DURATION_UNIT: str = "t"  # t=ticks, m=minutes, h=hours
    DERIV_DEFAULT_CONTRACT: str = "CALL"    # CALL | PUT

    # --- LLM reasoning ----------------------------------------------------
    LLM_PROVIDER: str = ""               # env fallback: openai | anthropic | deepseek | groq | tokenharbor | google | openrouter | cerebras | sambanova | nvidia | cloudflare | huggingface | siliconflow | nebius | zai | dashscope | cohere | together | mistral | ollama
    LLM_MODEL: str = ""                  # provider default if blank
    LLM_BASE_URL: str = ""               # override (e.g. http://localhost:11434/v1)
    LLM_TIMEOUT_SECONDS: float = 60.0
    # Saved providers may point at loopback/LAN model servers (Ollama, LM Studio,
    # vLLM). Link-local (169.254.0.0/16) and cloud metadata hosts are always
    # blocked; set this to false to allow only public endpoints.
    LLM_ALLOW_PRIVATE_ENDPOINTS: bool = True

    # --- Rate limiting ----------------------------------------------------
    RATE_LIMIT_ENABLED: bool = True
    # Local/LAN clients (the operator's own machine/browser) are not rate-limited;
    # remote public clients still are. Prevents the dashboard's live polling from
    # locking the operator out of the login endpoint.
    RATE_LIMIT_EXEMPT_PRIVATE: bool = True
    MARKET_DATA_DB_CACHE: bool = True
    MARKET_DATA_DB_TTL: int = 30

    # --- AI Community (all configured LLMs + quant-lens agents, bounded) ---
    COMMUNITY_ENABLED: bool = True
    COMMUNITY_AGENT_COUNT: int = 400          # clamped to 100..500 per run
    COMMUNITY_COOLDOWN_SECONDS: int = 15      # per-user gap between runs
    COMMUNITY_MAX_SESSIONS_PER_HOUR: int = 30
    COMMUNITY_MAX_LLM_DELEGATES: int = 8      # hard cap across env + saved providers
    COMMUNITY_MAX_SAVED_PROVIDERS: int = 4    # per-user saved providers included
    COMMUNITY_LLM_CONCURRENCY: int = 4        # simultaneous provider calls per run
    COMMUNITY_LLM_TIMEOUT_SECONDS: float = 30.0
    COMMUNITY_CHAIR_TIMEOUT_SECONDS: float = 30.0
    COMMUNITY_LLM_MAX_TOKENS: int = 420
    COMMUNITY_CHAIR_MAX_TOKENS: int = 520
    COMMUNITY_PROMPT_CONTEXT_CHARS: int = 6000
    COMMUNITY_STALE_JOB_SECONDS: int = 240

    # --- Notifications ----------------------------------------------------
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    # --- Telegram level alerts (opt-in; needs bot token + chat id) --------
    TELEGRAM_ALERTS_ENABLED: bool = True
    # Bot commands (/price, /plan, /analyze, /summary, /window, ...) are
    # answered only for TELEGRAM_CHAT_ID while this is on.
    TELEGRAM_BOT_COMMANDS_ENABLED: bool = True
    TELEGRAM_BOT_POLL_TIMEOUT_SECONDS: int = 25
    TELEGRAM_ALERT_SYMBOLS: str = "AAPL,MSFT,NVDA,BTC/USDT"
    # Which timeframe(s) drive level alerts (comma-separated; 1m…1M).
    TELEGRAM_ALERT_TIMEFRAMES: str = "1d"
    TELEGRAM_ALERT_INTERVAL_SECONDS: int = 60
    TELEGRAM_ALERT_COOLDOWN_MINUTES: int = 240
    # Once-a-day digest of prices + plan levels (UTC hour, default 13:00 = 09:00 ET).
    TELEGRAM_DAILY_SUMMARY_ENABLED: bool = True
    TELEGRAM_DAILY_SUMMARY_HOUR_UTC: int = 13

    # --- Risk controls ----------------------------------------------------
    DAILY_LOSS_LIMIT: float = 2000.0
    MAX_POSITION_PCT: float = 5.0
    MAX_SECTOR_PCT: float = 25.0
    KILL_SWITCH_MISSES: int = 3
    MAX_LEVERAGE_FOREX: float = 30.0
    MAX_LEVERAGE_CRYPTO: float = 3.0
    MAX_LEVERAGE_STOCKS: float = 2.0
    DEFAULT_ACCOUNT_SIZE: float = 100_000.0

    # --- SAFETY: live-trading locks (all default to the safe side) --------
    # Real orders are BLOCKED unless every one of these is satisfied.
    PAPER_ONLY: bool = True                    # master paper-only lock
    LIVE_TRADING_ENABLED: bool = False         # must be explicitly turned on
    LIVE_TRADING_ACK: str = ""                 # must equal the exact phrase below
    REQUIRE_LIVE_CONFIRM: bool = True          # each live order needs confirm=true
    KILL_SWITCH: bool = False                  # global halt (also persisted in DB)

    # --- SAFETY: hard per-order caps --------------------------------------
    MAX_ORDER_NOTIONAL: float = 1000.0         # $ per single order
    MAX_ORDER_QUANTITY: float = 10_000.0
    MAX_OPEN_POSITIONS: int = 5
    MAX_PORTFOLIO_EXPOSURE_PCT: float = 50.0
    MAX_DAILY_ORDERS: int = 20
    MAX_ORDERS_PER_MINUTE: int = 5
    ALLOW_SHORTING: bool = False
    ALLOW_MARKET_ORDERS: bool = True
    TRADING_ALLOWLIST: str = ""                # comma-separated; empty = paper-only symbols

    # --- SAFETY: circuit breakers -----------------------------------------
    MAX_DAILY_LOSS_PCT: float = 2.0            # % of equity -> auto halt
    MAX_DRAWDOWN_PCT: float = 10.0             # % from peak equity -> auto halt
    MAX_CONSECUTIVE_LOSSES: int = 5            # -> pause
    MIN_SIGNAL_CONFIDENCE: float = 0.55        # agent orders below this are rejected

    # --- SAFETY: data integrity -------------------------------------------
    BLOCK_SYNTHETIC_LIVE_DATA: bool = True     # never trade live on synthetic data
    STALE_QUOTE_SECONDS: int = 120
    MAX_PRICE_DEVIATION_PCT: float = 2.0       # limit vs market
    MAX_FILL_SLIPPAGE_PCT: float = 1.0         # flag fills worse than this

    # --- Rate limiting ----------------------------------------------------
    RATE_LIMIT_PER_MINUTE: int = 60
    RATE_LIMIT_PER_HOUR: int = 1000

    # --- Monitoring -------------------------------------------------------
    PROMETHEUS_ENABLED: bool = True
    SENTRY_DSN: str = ""

    # --- Notifications ----------------------------------------------------
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASS: str = ""
    SMTP_FROM: str = "alerts@omnitrader.ai"

    @field_validator("SECRET_KEY")
    @classmethod
    def _default_secret(cls, v: str) -> str:
        if not v or v in ("changeme", "change_this_to_64_char_random_string"):
            return ""
        return v

    def model_post_init(self, __context) -> None:  # noqa: D401
        if not self.SECRET_KEY:
            if self.ENVIRONMENT == "production":
                raise RuntimeError("SECRET_KEY must be set in production")
            object.__setattr__(self, "SECRET_KEY", _load_or_create_dev_secret())

    @property
    def cors_origins(self) -> List[str]:
        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def feed_policy(self) -> str:
        """Normalized market-data feed policy: ``official`` or ``balanced``."""
        return "official" if (self.DATA_FEED_POLICY or "").strip().lower() == "official" else "balanced"

    @property
    def is_postgres(self) -> bool:
        return self.DATABASE_URL.startswith("postgres")

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")


@lru_cache()
def get_settings() -> Settings:
    return Settings()
