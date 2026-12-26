"""Credential catalog + safe local ``.env`` writer for the Settings UI.

The platform is designed to run as a single-operator local install: market-data,
LLM and broker credentials live in the backend ``.env`` file.  This module is
the only place that writes that file.  It intentionally:

* exposes **masked** values only (never the raw secret) to the API/UI,
* whitelists the exact environment keys it will touch,
* rejects control characters (prevents ``.env`` injection / line breakouts),
* writes atomically and hot-reloads the shared ``Settings`` instance,
* never flips the live-trading safety locks.

Broker keys can be stored here, but live trading remains disabled until the
operator changes the triple lock (PAPER_ONLY / LIVE_TRADING_ENABLED /
LIVE_TRADING_ACK) and restarts the process.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx

from app.config import BACKEND_DIR, get_settings
from app.services import key_pool
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

# Serialises the read-modify-write of the shared .env file between concurrent
# Settings requests (CWE-362).
_ENV_LOCK = threading.RLock()

_REPO_ROOT = BACKEND_DIR.parent
_KNOWN_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=\s*(.*)$")

# --------------------------------------------------------------------------- #
# Catalog
# --------------------------------------------------------------------------- #
# ``fields`` entries: env, label, secret, required, placeholder, help
CONNECTION_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "market_data",
        "label": "Market data",
        "description": (
            "Documented keyed feeds. When configured they are tried before Yahoo "
            "Finance in the order Massive/Polygon → Twelve Data → Alpaca → Tiingo → "
            "Alpha Vantage. Set DATA_FEED_POLICY=official in backend\\.env to drop "
            "the unofficial keyless Yahoo feed entirely; CCXT direct exchange APIs "
            "remain available."
        ),
        "items": [
            {
                "id": "polygon",
                "label": "Massive (formerly Polygon.io)",
                "description": "Official Massive/Polygon REST aggregates for US/global stocks, ETFs, indices, FX and crypto.",
                "docs": "https://massive.com",
                "note": "Chart OHLCV via api.massive.com (falls back to api.polygon.io). Existing Polygon keys work unchanged; the workspace badges the live source.",
                "fields": [
                    {"env": "POLYGON_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "e.g. 1a2b3c…", "multiple": True},
                ],
            },
            {
                "id": "twelvedata",
                "label": "Twelve Data",
                "description": "Official global market-data API: equities/ETFs on 250+ exchanges, forex and crypto.",
                "docs": "https://twelvedata.com/pricing",
                "note": "Recommended keyless-alternative key for global stocks/ETFs/FX (international tickers are mapped by exchange, e.g. 0700.HK → HKEX). Free Basic plan is credit-limited (800 credits/day, 8 requests/min at time of writing); indices and futures fall through to the next feed.",
                "fields": [
                    {"env": "TWELVEDATA_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Twelve Data API key", "multiple": True},
                ],
            },
            {
                "id": "tiingo",
                "label": "Tiingo",
                "description": "End-of-day equities/ETF bars with adjusted prices.",
                "docs": "https://www.tiingo.com/account/api/token",
                "note": "Daily charts only (intraday and weekly/monthly charts use other feeds).",
                "fields": [
                    {"env": "TIINGO_TOKEN", "label": "API token", "secret": True, "required": True, "placeholder": "Tiingo token", "multiple": True},
                ],
            },
            {
                "id": "alphavantage",
                "label": "Alpha Vantage",
                "description": "Global equities, FX and crypto — daily and intraday.",
                "docs": "https://www.alphavantage.co/support/#api-key",
                "note": "Free keys allow 25 requests/day; heavy chart use should prefer Massive (Polygon.io), Twelve Data or Alpaca.",
                "fields": [
                    {"env": "ALPHAVANTAGE_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Alpha Vantage key", "multiple": True},
                ],
            },
            {
                "id": "finnhub",
                "label": "Finnhub",
                "description": "Real-time US quotes used to refine the last price on charts and the watchlist.",
                "docs": "https://finnhub.io/dashboard",
                "note": "Quote refinement only — OHLCV series continue to come from the other feeds.",
                "fields": [
                    {"env": "FINNHUB_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Finnhub key", "multiple": True},
                ],
            },
        ],
    },
    {
        "id": "ai_models",
        "label": "AI models (env fallback)",
        "description": (
            "Process-wide LLM credentials. Providers added in the AI Providers tab "
            "take precedence; these are the fallback for agents that read the env."
        ),
        "items": [
            {
                "id": "openai",
                "label": "OpenAI",
                "description": "GPT models via api.openai.com.",
                "docs": "https://platform.openai.com/api-keys",
                "note": "",
                "fields": [
                    {"env": "OPENAI_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-…", "multiple": True},
                ],
            },
            {
                "id": "anthropic",
                "label": "Anthropic",
                "description": "Claude models via api.anthropic.com.",
                "docs": "https://console.anthropic.com/settings/keys",
                "note": "",
                "fields": [
                    {"env": "ANTHROPIC_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-ant-…", "multiple": True},
                ],
            },
            {
                "id": "deepseek",
                "label": "DeepSeek",
                "description": "DeepSeek chat/reasoner models (OpenAI-compatible API).",
                "docs": "https://platform.deepseek.com/api_keys",
                "note": "",
                "fields": [
                    {"env": "DEEPSEEK_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-…", "multiple": True},
                ],
            },
            {
                "id": "groq",
                "label": "Groq",
                "description": "Ultra-fast open-model inference via the OpenAI-compatible Groq API (default openai/gpt-oss-120b).",
                "docs": "https://console.groq.com/keys",
                "note": "Verified free-plan models include openai/gpt-oss-120b, openai/gpt-oss-20b and qwen/qwen3.8-27b.",
                "free_tier": True,
                "free_note": "Free plan with rate limits; verified free-plan models include openai/gpt-oss-120b, openai/gpt-oss-20b and qwen/qwen3.8-27b.",
                "fields": [
                    {"env": "GROQ_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "gsk_…", "multiple": True},
                ],
            },
            {
                "id": "tokenharbor",
                "label": "Token Harbor",
                "description": "Universal Key gateway (OpenAI-compatible) reaching 100+ models across frontier providers.",
                "docs": "https://tokenharbor.ai/docs/getting-started/universal-key",
                "note": "':free' routes never bill but share a rolling 7-day allowance; paid routes need an active plan or wallet balance.",
                "free_tier": True,
                "free_note": "':free' routes never bill but share a rolling 7-day allowance; paid routes need a plan or wallet balance.",
                "fields": [
                    {"env": "TOKEN_HARBOR_API_KEY", "label": "Universal Key", "secret": True, "required": True, "placeholder": "thk_live_…", "multiple": True},
                ],
            },
            {
                "id": "google",
                "label": "Google Gemini (AI Studio)",
                "description": "Gemini models via the OpenAI-compatible endpoint using a Google AI Studio key.",
                "docs": "https://aistudio.google.com/apikey",
                "note": "Free tier is rate-limited per model. Free-tier prompts may be used to improve Google products; paid tiers remove that.",
                "free_tier": True,
                "free_note": "AI Studio free tier exists with per-model RPM/RPD limits; free-tier data may be used to improve Google products.",
                "fields": [
                    {"env": "GOOGLE_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "AIza...", "multiple": True},
                ],
            },
            {
                "id": "openrouter",
                "label": "OpenRouter",
                "description": "One key for 400+ models from many providers, including ':free' variants.",
                "docs": "https://openrouter.ai/keys",
                "note": "Select a model id ending in ':free' to stay on free routes.",
                "free_tier": True,
                "free_note": "':free' models: 20 requests/min, 50 requests/day under $10 credits, or 1,000 requests/day at $10+ credits.",
                "fields": [
                    {"env": "OPENROUTER_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-or-v1-...", "multiple": True},
                ],
            },
            {
                "id": "cerebras",
                "label": "Cerebras",
                "description": "Ultra-fast OpenAI-compatible inference on Cerebras hardware.",
                "docs": "https://cloud.cerebras.ai",
                "note": "Use a Cerebras Cloud API key.",
                "free_tier": True,
                "free_note": "Free developer tier with rate limits; paid tiers for higher capacity.",
                "fields": [
                    {"env": "CEREBRAS_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "csk-...", "multiple": True},
                ],
            },
            {
                "id": "sambanova",
                "label": "SambaNova Cloud",
                "description": "SambaNova Cloud OpenAI-compatible inference (Llama, DeepSeek, Qwen).",
                "docs": "https://cloud.sambanova.ai/apis",
                "note": "Create an API key in SambaNova Cloud.",
                "free_tier": True,
                "free_note": "Free developer tier with rate limits; paid Dedicated/Enterprise for production.",
                "fields": [
                    {"env": "SAMBANOVA_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "SambaNova API key", "multiple": True},
                ],
            },
            {
                "id": "nvidia",
                "label": "NVIDIA NIM",
                "description": "NVIDIA-hosted NIM endpoints for open models (OpenAI-compatible).",
                "docs": "https://build.nvidia.com",
                "note": "Keys start with nvapi- (build.nvidia.com).",
                "free_tier": True,
                "free_note": "NVIDIA Developer Program gives free, rate-limited API credits on hosted NIM endpoints; production use needs a paid plan.",
                "fields": [
                    {"env": "NVIDIA_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "nvapi-...", "multiple": True},
                ],
            },
            {
                "id": "cloudflare",
                "label": "Cloudflare Workers AI",
                "description": "Workers AI models through the OpenAI-compatible endpoint (needs Account ID).",
                "docs": "https://dash.cloudflare.com/profile/api-tokens",
                "note": "Base URL for saved providers: https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1 - create a token with Workers AI access.",
                "free_tier": True,
                "free_note": "Workers AI free plan includes 10,000 Neurons/day; paid usage is $0.011 per 1,000 Neurons.",
                "fields": [
                    {"env": "CLOUDFLARE_API_TOKEN", "label": "API token", "secret": True, "required": True, "placeholder": "Cloudflare API token", "multiple": True},
                    {"env": "CLOUDFLARE_ACCOUNT_ID", "label": "Account ID", "secret": False, "required": True, "placeholder": "Cloudflare Account ID"},
                ],
            },
            {
                "id": "huggingface",
                "label": "Hugging Face Inference",
                "description": "Hugging Face Inference Providers router (OpenAI-compatible).",
                "docs": "https://huggingface.co/settings/tokens",
                "note": "Create a fine-grained or read token at huggingface.co/settings/tokens.",
                "free_tier": True,
                "free_note": "Free monthly Inference Providers credits on the HF router; limits reset monthly.",
                "fields": [
                    {"env": "HF_TOKEN", "label": "Access token", "secret": True, "required": True, "placeholder": "hf_...", "multiple": True},
                ],
            },
            {
                "id": "siliconflow",
                "label": "SiliconFlow",
                "description": "SiliconFlow hosted open models (OpenAI-compatible).",
                "docs": "https://cloud.siliconflow.com",
                "note": "Use the international (cloud.siliconflow.com) or China (cloud.siliconflow.cn) endpoint consistently with your key.",
                "free_tier": True,
                "free_note": "Free quota on selected models (small Qwen/DeepSeek variants); paid models require a balance.",
                "fields": [
                    {"env": "SILICONFLOW_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-...", "multiple": True},
                ],
            },
            {
                "id": "nebius",
                "label": "Nebius AI Studio",
                "description": "Nebius AI Studio hosted open models (OpenAI-compatible).",
                "docs": "https://studio.nebius.com",
                "note": "Create an API key in Nebius AI Studio.",
                "free_tier": False,
                "free_note": "Trial credits may be offered; otherwise pay-as-you-go.",
                "fields": [
                    {"env": "NEBIUS_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Nebius API key", "multiple": True},
                ],
            },
            {
                "id": "zai",
                "label": "Z.AI (GLM)",
                "description": "Z.AI GLM models via the OpenAI-compatible v4 API.",
                "docs": "https://z.ai/manage-apikey/apikey-list",
                "note": "Base URL: https://api.z.ai/api/paas/v4",
                "free_tier": False,
                "free_note": "GLM Flash models have been free at times; GLM Coding Plan and most flagship models are paid - verify in the Z.AI console.",
                "fields": [
                    {"env": "ZAI_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Z.AI API key", "multiple": True},
                ],
            },
            {
                "id": "dashscope",
                "label": "Alibaba Model Studio (Qwen)",
                "description": "Alibaba Cloud Model Studio / Qwen via OpenAI-compatible mode.",
                "docs": "https://bailian.console.alibabacloud.com",
                "note": "International base URL: https://dashscope-intl.aliyuncs.com/compatible-mode/v1 (China: https://dashscope.aliyuncs.com/compatible-mode/v1).",
                "free_tier": True,
                "free_note": "New Model Studio accounts usually receive limited free trial quotas per model; check your console.",
                "fields": [
                    {"env": "DASHSCOPE_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "sk-...", "multiple": True},
                ],
            },
            {
                "id": "cohere",
                "label": "Cohere",
                "description": "Cohere models via the OpenAI-compatible compatibility API.",
                "docs": "https://dashboard.cohere.com/api-keys",
                "note": "Use the OpenAI-compatible base URL https://api.cohere.ai/compatibility/v1 for saved providers.",
                "free_tier": True,
                "free_note": "Trial API keys are free with rate limits; production use requires a paid plan.",
                "fields": [
                    {"env": "COHERE_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Cohere API key", "multiple": True},
                ],
            },
            {
                "id": "together",
                "label": "Together AI",
                "description": "Together AI hosted open-source models (OpenAI-compatible).",
                "docs": "https://api.together.ai/settings/api-keys",
                "note": "Create an API key in the Together console.",
                "free_tier": True,
                "free_note": "Some serverless models have free endpoints; other models bill per token - check the model list in Together.",
                "fields": [
                    {"env": "TOGETHER_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Together API key", "multiple": True},
                ],
            },
            {
                "id": "mistral",
                "label": "Mistral AI",
                "description": "Mistral AI La Plateforme (OpenAI-compatible).",
                "docs": "https://console.mistral.ai/api-keys",
                "note": "The console's free 'Experiment' plan does not include API usage; API calls need PAYG or a paid plan.",
                "free_tier": False,
                "free_note": "Free mode has no API usage; create a paid/PAYG key to call the API.",
                "fields": [
                    {"env": "MISTRAL_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Mistral API key", "multiple": True},
                ],
            },
            {
                "id": "freellmapi",
                "label": "FreeLLMAPI (local router)",
                "description": "Local OpenAI-compatible router aggregating free tiers from 87 providers behind one unified key (chat, embeddings, images; smart routing + automatic failover).",
                "docs": "https://github.com/tashfeenahmed/freellmapi",
                "note": "Run FreeLLMAPI on localhost:3001 (desktop app, Docker or Node). Base URL http://localhost:3001/v1; model 'auto' for smart routing/failover or 'fusion' for multi-model synthesis. Add upstream provider keys inside FreeLLMAPI — not here.",
                "free_tier": True,
                "free_note": "Aggregates free tiers of 87 providers (~10.1B tokens/month); each upstream provider's limits apply. Personal experimentation only.",
                "fields": [
                    {"env": "FREELLMAPI_KEY", "label": "Unified key", "secret": True, "required": True, "placeholder": "freellmapi-...", "multiple": False},
                ],
            },
            {
                "id": "openlapwing",
                "label": "OpenLapwing gateway (local)",
                "description": "Local multi-protocol AI gateway (127.0.0.1:8399) using your own official/free-tier provider keys, with routing chains, sticky prompt-cache affinity and automatic 429 failover.",
                "docs": "https://github.com/open-free-llm-api/openlapwing",
                "note": "Base URL http://127.0.0.1:8399/v1; model 'auto' or a custom chain id. The gateway API key is optional unless you set one in OpenLapwing.",
                "free_tier": True,
                "free_note": "Local gateway only; upstream providers' own free-tier limits or paid costs apply.",
                "fields": [
                    {"env": "OPENLAPWING_API_KEY", "label": "Gateway key (optional)", "secret": True, "required": False, "placeholder": "optional gateway key", "multiple": False},
                ],
            },
        ],
    },
    {
        "id": "brokers",
        "label": "Brokers & prediction markets",
        "description": (
            "Execution credentials. Storing keys does NOT enable live trading: the "
            "paper-only triple lock still applies and every live order needs confirmation."
        ),
        "items": [
            {
                "id": "alpaca",
                "label": "Alpaca",
                "description": "US equities/ETF and USD crypto account; the same keys also power official Alpaca market data. Recommended live broker for the Real account mode.",
                "docs": "https://alpaca.markets/",
                "note": "Demo mode always uses the built-in paper broker. Real mode needs a funded live Alpaca account, live-account keys, ALPACA_BASE_URL=https://api.alpaca.markets, BROKER=alpaca and every live safety lock in backend/.env (follow the checklist on the Execution page). Saving keys here never arms real trading. Market data uses the IEX feed by default (ALPACA_DATA_FEED=sip only if your plan includes SIP).",
                "fields": [
                    {"env": "ALPACA_API_KEY", "label": "API key ID", "secret": True, "required": True, "placeholder": "AK…"},
                    {"env": "ALPACA_SECRET", "label": "Secret key", "secret": True, "required": True, "placeholder": "Alpaca secret"},
                ],
            },
            {
                "id": "binance",
                "label": "Binance",
                "description": "Spot balances/orders via the signed REST API (no withdrawal permissions needed).",
                "docs": "https://www.binance.com/en/my/settings/api-management",
                "note": "Create a read/trade key and disable withdrawals. Some regions are blocked by Binance.",
                "fields": [
                    {"env": "BINANCE_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "Binance key"},
                    {"env": "BINANCE_SECRET", "label": "Secret key", "secret": True, "required": True, "placeholder": "Binance secret"},
                ],
            },
            {
                "id": "oanda",
                "label": "OANDA",
                "description": "Forex/CFD practice or live account.",
                "docs": "https://www.oanda.com/account/tpa/personal_token",
                "note": "OANDA_ENV defaults to practice; switching to live is an explicit .env change plus the safety locks.",
                "fields": [
                    {"env": "OANDA_API_TOKEN", "label": "API token", "secret": True, "required": True, "placeholder": "OANDA token"},
                    {"env": "OANDA_ACCOUNT_ID", "label": "Account ID", "secret": False, "required": True, "placeholder": "101-001-…"},
                ],
            },
            {
                "id": "ibkr",
                "label": "Interactive Brokers",
                "description": "Account reference used by the IBKR adapter configuration.",
                "docs": "https://www.interactivebrokers.com/en/trading/ibkr-api.php",
                "note": "No automatic probe: IBKR needs a running TWS/IB Gateway session.",
                "fields": [
                    {"env": "IBKR_ACCOUNT", "label": "Account ID", "secret": False, "required": True, "placeholder": "DU1234567"},
                ],
            },
            {
                "id": "deriv",
                "label": "Deriv",
                "description": "Synthetic indices / forex contracts via the Deriv WebSocket API.",
                "docs": "https://app.deriv.com/account/api-token",
                "note": "No automatic probe (WebSocket handshake requires the app ID); demo account type is the default.",
                "fields": [
                    {"env": "DERIV_APP_ID", "label": "App ID", "secret": False, "required": False, "placeholder": "1089"},
                    {"env": "DERIV_API_TOKEN", "label": "API token", "secret": True, "required": True, "placeholder": "Deriv token"},
                ],
            },
            {
                "id": "polymarket",
                "label": "Polymarket",
                "description": "Prediction-market data/orders.",
                "docs": "https://docs.polymarket.com/",
                "note": "No automatic probe: Polymarket uses wallet signatures, not a simple REST key check.",
                "fields": [
                    {"env": "POLYMARKET_KEY", "label": "Private key / API key", "secret": True, "required": True, "placeholder": "0x…"},
                ],
            },
            {
                "id": "kalshi",
                "label": "Kalshi",
                "description": "Regulated prediction-market data/orders.",
                "docs": "https://trading-api.readme.io/",
                "note": "No automatic probe: Kalshi authenticates with RSA-signed requests.",
                "fields": [
                    {"env": "KALSHI_KEY", "label": "API key ID", "secret": True, "required": True, "placeholder": "Kalshi key ID"},
                ],
            },
            {
                "id": "pmxt",
                "label": "PMXT",
                "description": "Aggregated prediction-market data/trading endpoint.",
                "docs": "https://api.pmxt.dev",
                "note": "No automatic probe published for this endpoint; saved value is used by the adapter.",
                "fields": [
                    {"env": "PMXT_API_KEY", "label": "API key", "secret": True, "required": True, "placeholder": "PMXT key", "multiple": True},
                ],
            },
        ],
    },
    {
        "id": "notifications",
        "label": "Notifications",
        "description": "Optional outbound alerts. Nothing is sent unless an alert or task fires.",
        "items": [
            {
                "id": "telegram",
                "label": "Telegram bot",
                "description": "Bot token + chat ID for signal/alert delivery.",
                "docs": "https://core.telegram.org/bots#how-do-i-create-a-bot",
                "note": "The bot must be able to post in the target chat before alerts work.",
                "fields": [
                    {"env": "TELEGRAM_BOT_TOKEN", "label": "Bot token", "secret": True, "required": True, "placeholder": "123456:ABC…"},
                    {"env": "TELEGRAM_CHAT_ID", "label": "Chat ID", "secret": False, "required": True, "placeholder": "-100…"},
                ],
            },
        ],
    },
]

_ITEMS = {item["id"]: item for group in CONNECTION_GROUPS for item in group["items"]}
_FIELDS = {f["env"]: (item["id"], f) for item in _ITEMS.values() for f in item["fields"]}
_KNOWN_ENVS = set(_FIELDS)


def _resolve_env(env: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Resolve a primary env or an allowed numbered extra slot to its field."""
    if env in _FIELDS:
        return env, _FIELDS[env][1]
    base = key_pool.pool_base_env(env)
    if base and base in _FIELDS and _FIELDS[base][1].get("multiple"):
        return base, _FIELDS[base][1]
    return None, None


def _field_entries(field: Dict[str, Any]) -> List[Dict[str, Any]]:
    env = field["env"]
    if field.get("multiple"):
        return key_pool.pool_entries(env)
    raw = _field_value(env)
    return [] if not raw else [{"env": env, "key": raw, "index": 1, "primary": True}]


def _field_present(env: str) -> bool:
    field = _FIELDS.get(env, (None, None))[1]
    if field and field.get("multiple"):
        return key_pool.has_keys(env)
    return bool(_field_value(env))


# --------------------------------------------------------------------------- #
# Status / masking
# --------------------------------------------------------------------------- #
def mask_value(value: Optional[str]) -> str:
    """Never reveal more than the last four characters of a secret."""
    if not value:
        return ""
    value = str(value)
    if len(value) <= 4:
        return "••••"
    if len(value) <= 8:
        return "••••" + value[-2:]
    return "••••••••" + value[-4:]


def _field_value(env: str) -> str:
    return str(getattr(settings, env, "") or "")


def connection_status() -> Dict[str, Any]:
    groups: List[Dict[str, Any]] = []
    for group in CONNECTION_GROUPS:
        items: List[Dict[str, Any]] = []
        for item in group["items"]:
            fields = []
            for f in item["fields"]:
                entries = _field_entries(f)
                key_rows = []
                for entry in entries:
                    state = key_pool.cooldown_state(f["env"], entry["key"])
                    key_rows.append(
                        {
                            "env": entry["env"],
                            "index": entry["index"],
                            "primary": entry["primary"],
                            "masked": mask_value(entry["key"]),
                            **state,
                        }
                    )
                primary_masked = key_rows[0]["masked"] if key_rows else ""
                fields.append(
                    {
                        **{
                            k: f[k]
                            for k in ("env", "label", "secret", "required", "placeholder")
                        },
                        "multiple": bool(f.get("multiple")),
                        "configured": bool(entries),
                        "masked": primary_masked,
                        "key_count": len(key_rows),
                        "keys": key_rows,
                    }
                )
            required = [f["env"] for f in item["fields"] if f["required"]]
            configured = bool(required) and all(_field_present(env) for env in required)
            items.append(
                {
                    "id": item["id"],
                    "label": item["label"],
                    "description": item["description"],
                    "docs": item["docs"],
                    "note": item["note"],
                    "free_tier": bool(item.get("free_tier", False)),
                    "free_note": item.get("free_note", ""),
                    "fields": fields,
                    "configured": configured,
                    "testable": item["id"] in _PROBES,
                }
            )
        groups.append({"id": group["id"], "label": group["label"], "description": group["description"], "items": items})
    env_path = env_file_path()
    try:
        display_path = env_path.relative_to(_REPO_ROOT).as_posix()
    except ValueError:
        display_path = str(env_path)
    return {"groups": groups, "env_file": display_path, "restart_required": False}


# --------------------------------------------------------------------------- #
# Safe .env writer
# --------------------------------------------------------------------------- #
def env_file_path() -> Path:
    """The active backend env file.

    Pydantic loads ``.env`` relative to the process working directory.  The API
    is normally started from ``backend/``; fall back to that directory when the
    process happens to run from elsewhere.
    """
    cwd_env = Path.cwd() / ".env"
    if cwd_env.exists():
        return cwd_env
    return BACKEND_DIR / ".env"


def _validate_value(env: str, value: str) -> str:
    base, _field = _resolve_env(env)
    if base is None:
        raise ValueError(f"Unsupported credential key: {env}")
    value = (value or "").strip()
    if len(value) > 2048:
        raise ValueError(f"{env} is too long")
    if _KNOWN_CONTROL.search(value):
        raise ValueError(f"{env} contains control characters")
    return value


def _write_env_file(updates: Dict[str, str]) -> Path:
    with _ENV_LOCK:
        path = env_file_path()
        try:
            raw = path.read_text(encoding="utf-8", errors="surrogateescape")
        except FileNotFoundError:
            raw = ""
        newline = "\r\n" if "\r\n" in raw else "\n"
        lines = raw.splitlines(keepends=True)
        pending = dict(updates)
        out: List[str] = []
        for line in lines:
            body = line.rstrip("\r\n")
            ending = line[len(body):]
            match = _KEY_RE.match(body)
            if match and match.group(1) in pending:
                env = match.group(1)
                value = pending.pop(env)
                if value == "":
                    # Keep the key present but empty so the app boots with a clear
                    # "not configured" state instead of a missing variable.
                    out.append(f"{env}=" + (ending or newline))
                else:
                    out.append(f"{env}={value}" + (ending or newline))
            else:
                out.append(line if ending else line + newline)
        if pending:
            if out and not out[-1].endswith(("\n", "\r")):
                out[-1] += newline
            out.append(f"# Updated via Settings → Data & Brokers{newline}")
            for env, value in pending.items():
                out.append(f"{env}={value}{newline}")
        content = "".join(out)

        # Unique temp file in the same directory (no fixed-name race / symlink
        # following, CWE-377), fsynced before the atomic replace.
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(tmp_name, stat.S_IMODE(os.stat(path).st_mode))
            except OSError:
                # New file: mkstemp already created it 0600; keep secrets private.
                pass
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:  # pragma: no cover - best effort cleanup
                    logger.warning("Could not remove temporary env file")
        return path


def _plan_pool_updates(base: str, requested: Dict[str, str]) -> Dict[str, str]:
    """Apply adds/removes/replacements for one pool and compact slots 1..N."""
    old = {entry["env"]: entry["key"] for entry in key_pool.pool_entries(base)}
    working = dict(old)
    for env, value in requested.items():
        if env != base and key_pool.pool_base_env(env) != base:
            continue
        if value:
            working[env] = value
        else:
            working.pop(env, None)

    def _slot(env: str) -> int:
        if env == base:
            return 1
        idx = key_pool.pool_index(env)
        return idx if idx is not None else 10 ** 9

    keys = [working[env] for env in sorted(working, key=_slot) if working.get(env)]
    seen = set()
    for key in keys:
        if key in seen:
            raise ValueError(f"Duplicate credential value for {base}")
        seen.add(key)

    new_map: Dict[str, str] = {}
    if keys:
        new_map[base] = keys[0]
        for idx, key in enumerate(keys[1:], start=2):
            new_map[key_pool.env_for_slot(base, idx)] = key

    changes: Dict[str, str] = {}
    for env in set(old) | set(new_map):
        old_v = old.get(env, "")
        new_v = new_map.get(env, "")
        if old_v != new_v:
            changes[env] = new_v
    # Keep an explicitly cleared primary line present but empty (legacy shape),
    # unless it was replaced by a promoted extra key during compaction.
    if base not in new_map and base in requested:
        changes.setdefault(base, "")
    for env, value in requested.items():
        if env != base and key_pool.pool_base_env(env) != base:
            continue
        final = new_map.get(env, "")
        if final == value and env not in changes:
            changes[env] = final
    return changes


def apply_credentials(values: Dict[str, str], clear: Optional[List[str]] = None) -> Dict[str, Any]:
    """Persist credentials to .env and hot-reload the shared Settings object.

    Single-key fields keep their historical behavior.  Fields marked
    ``multiple`` also accept numbered slots (``BASE_2``, ``BASE_3``, ...);
    removing any slot compacts the remaining keys back into contiguous slots
    with the first remaining key promoted to the primary variable.
    """
    requested: Dict[str, str] = {}
    for env, value in (values or {}).items():
        clean = _validate_value(env, value)
        if clean:
            requested[env] = clean
    for env in clear or []:
        base, _field = _resolve_env(env)
        if base is None:
            raise ValueError(f"Unsupported credential key: {env}")
        requested[env] = ""
    if not requested:
        raise ValueError("No credential values supplied")

    with _ENV_LOCK:
        combined: Dict[str, str] = {}
        pool_requested: Dict[str, Dict[str, str]] = {}
        for env, value in requested.items():
            base, field = _resolve_env(env)
            if field and field.get("multiple"):
                pool_requested.setdefault(base, {})[env] = value
            else:
                combined[env] = value
        for base, req in pool_requested.items():
            combined.update(_plan_pool_updates(base, req))
        if not combined:
            combined = dict(requested)

        path = _write_env_file(combined)
        shared = get_settings()
        for env, value in combined.items():
            if value:
                os.environ[env] = value
            else:
                os.environ.pop(env, None)
            if hasattr(shared, env):
                try:
                    setattr(shared, env, value)
                except (ValueError, TypeError):  # pragma: no cover - defensive
                    logger.warning("Could not hot-reload %s", env)
        key_pool.invalidate_cache()
        for base in pool_requested:
            key_pool.clear_cooldowns(base)
    return {
        "status": "updated",
        "updated": sorted(combined.keys()),
        "env_file": path.name,
        "restart_required": False,
    }


# --------------------------------------------------------------------------- #
# Read-only probes
# --------------------------------------------------------------------------- #
def _ok(detail: str) -> Tuple[bool, str]:
    return True, detail


def _fail(detail: str) -> Tuple[bool, str]:
    return False, detail


def _http_detail(status: int) -> str:
    if status in (401, 403):
        return f"Credentials rejected (HTTP {status})"
    if status == 429:
        return "Rate limited by the provider (HTTP 429) — the key itself may be valid"
    if status == 451:
        return "Blocked in this region (HTTP 451)"
    return f"Provider returned HTTP {status}"


async def _probe_market(item_id: str) -> Tuple[bool, str]:
    from app.services import providers

    end = time.strftime("%Y-%m-%d")
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 14 * 86400))
    if item_id == "polygon":
        bars = await providers.polygon_ohlcv("AAPL", start, end)
        return (_ok(f"Authenticated — {len(bars)} AAPL daily bars") if bars else _fail("No bars returned; check the key or plan limits"))
    if item_id == "twelvedata":
        bars = await providers.twelvedata_ohlcv("AAPL", "1d", asset_class="stock")
        return (_ok(f"Authenticated — {len(bars)} AAPL daily bars") if bars else _fail("No bars returned; check the key or plan limits"))
    if item_id == "tiingo":
        bars = await providers.tiingo_ohlcv("AAPL", start, end)
        return (_ok(f"Authenticated — {len(bars)} AAPL daily bars") if bars else _fail("No bars returned; check the token"))
    if item_id == "alphavantage":
        bars = await providers.alpha_vantage_ohlcv("AAPL", "1d")
        return (_ok(f"Authenticated — {len(bars)} AAPL daily bars") if bars else _fail("No bars returned; key invalid or daily quota exhausted"))
    if item_id == "finnhub":
        quote = await providers.finnhub_quote("AAPL")
        if quote:
            return _ok(f"Authenticated — AAPL last {quote['price']}")
        return _fail("No quote returned; check the key")
    return _fail("No probe implemented")


async def _probe_openai_like(
    url: str,
    env: str,
    label: str,
    *,
    auth_header: str = "Authorization",
    auth_prefix: str = "Bearer ",
    extra_headers: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str]:
    keys = key_pool.attempt_keys(env)
    if not keys and key_pool.has_keys(env):
        return _fail("All configured API keys are cooling down; try again later")
    candidates = keys or [""]
    last_detail = "Credentials rejected"
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            for key in candidates:
                headers = dict(extra_headers or {})
                if key:
                    headers[auth_header] = f"{auth_prefix}{key}"
                resp = await client.get(url, headers=headers)
                if key and resp.status_code in (401, 403, 429):
                    headers_obj = getattr(resp, "headers", None)
                    retry_after = headers_obj.get("retry-after") if headers_obj is not None else None
                    key_pool.note_failure(
                        env,
                        key,
                        status_code=resp.status_code,
                        retry_after=retry_after,
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    last_detail = _http_detail(resp.status_code)
                    continue
                if resp.status_code != 200:
                    return _fail(_http_detail(resp.status_code))
                data = resp.json() if resp.content else {}
                count = 0
                if isinstance(data, dict):
                    for list_key in ("data", "models"):
                        value = data.get(list_key)
                        if isinstance(value, list):
                            count = len(value)
                            break
                return _ok(f"Authenticated - {count} models visible" if count else f"Authenticated to {label}")
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")
    return _fail(last_detail)


async def _probe_alpaca() -> Tuple[bool, str]:
    base = (settings.ALPACA_BASE_URL or "https://paper-api.alpaca.markets").rstrip("/")
    headers = {
        "APCA-API-KEY-ID": settings.ALPACA_API_KEY,
        "APCA-API-SECRET-KEY": settings.ALPACA_SECRET,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"{base}/v2/account", headers=headers)
        if resp.status_code != 200:
            return _fail(_http_detail(resp.status_code))
        acc = resp.json() or {}
        mode = "paper" if "paper-api" in base else "LIVE"
        return _ok(f"Authenticated — {mode} account {acc.get('account_number', '')} ({acc.get('status', 'active')})")
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")


async def _probe_binance() -> Tuple[bool, str]:
    secret = settings.BINANCE_SECRET
    if not secret:
        return _fail("Binance secret key is missing")
    params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000}
    query = urlencode(params)
    signature = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                f"https://api.binance.com/api/v3/account?{query}&signature={signature}",
                headers={"X-MBX-APIKEY": settings.BINANCE_API_KEY},
            )
        if resp.status_code != 200:
            return _fail(_http_detail(resp.status_code))
        acc = resp.json() or {}
        return _ok(
            f"Authenticated — {acc.get('accountType', 'SPOT')} account, "
            f"trading {'enabled' if acc.get('canTrade') else 'disabled'}"
        )
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")


async def _probe_oanda() -> Tuple[bool, str]:
    account = settings.OANDA_ACCOUNT_ID
    if not account:
        return _fail("OANDA account ID is missing")
    host = "api-fxtrade.oanda.com" if (settings.OANDA_ENV or "").lower() == "live" else "api-fxpractice.oanda.com"
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                f"https://{host}/v3/accounts/{account}/summary",
                headers={"Authorization": f"Bearer {settings.OANDA_API_TOKEN}"},
            )
        if resp.status_code != 200:
            return _fail(_http_detail(resp.status_code))
        acc = (resp.json() or {}).get("account", {})
        return _ok(
            f"Authenticated — {settings.OANDA_ENV or 'practice'} account, "
            f"balance {acc.get('balance', '?')} {acc.get('currency', '')}".strip()
        )
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")


async def _probe_telegram() -> Tuple[bool, str]:
    token = settings.TELEGRAM_BOT_TOKEN
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            if resp.status_code != 200 or not (resp.json() or {}).get("ok"):
                return _fail("Bot token rejected by Telegram")
            username = (resp.json().get("result") or {}).get("username", "bot")
            chat = settings.TELEGRAM_CHAT_ID
            if chat:
                chat_resp = await client.get(
                    f"https://api.telegram.org/bot{token}/getChat", params={"chat_id": chat}
                )
                if chat_resp.status_code != 200 or not (chat_resp.json() or {}).get("ok"):
                    return _fail(f"Bot @{username} is valid but chat {chat} is not reachable")
                return _ok(f"Authenticated — @{username}, chat {chat} reachable")
            return _ok(f"Authenticated — @{username} (no chat ID set)")
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")


async def _probe_anthropic() -> Tuple[bool, str]:
    return await _probe_openai_like(
        "https://api.anthropic.com/v1/models?limit=1",
        "ANTHROPIC_API_KEY",
        "Anthropic",
        auth_header="x-api-key",
        auth_prefix="",
        extra_headers={"anthropic-version": "2023-06-01"},
    )


async def _probe_cloudflare() -> Tuple[bool, str]:
    account = (settings.CLOUDFLARE_ACCOUNT_ID or "").strip()
    if not account:
        return _fail("Cloudflare account ID is missing")
    if len(account) > 64 or not re.match(r"^[A-Za-z0-9_-]+$", account):
        return _fail("Cloudflare account ID has an invalid format")
    env = "CLOUDFLARE_API_TOKEN"
    keys = key_pool.attempt_keys(env)
    if not keys and key_pool.has_keys(env):
        return _fail("All configured API keys are cooling down; try again later")
    candidates = keys or [""]
    last_detail = "Credentials rejected"
    try:
        async with httpx.AsyncClient(timeout=settings.DATA_TIMEOUT_SECONDS) as client:
            for key in candidates:
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                resp = await client.get(
                    "https://api.cloudflare.com/client/v4/user/tokens/verify", headers=headers
                )
                if key and resp.status_code in (401, 403, 429):
                    headers_obj = getattr(resp, "headers", None)
                    retry_after = headers_obj.get("retry-after") if headers_obj is not None else None
                    key_pool.note_failure(
                        env,
                        key,
                        status_code=resp.status_code,
                        retry_after=retry_after,
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    last_detail = _http_detail(resp.status_code)
                    continue
                if resp.status_code != 200:
                    return _fail(_http_detail(resp.status_code))
                payload = resp.json() if resp.content else {}
                if isinstance(payload, dict) and payload.get("success") is False:
                    return _fail("Cloudflare token rejected")
                models_resp = await client.get(
                    f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search",
                    headers=headers,
                )
                if models_resp.status_code != 200:
                    return _fail(
                        "Token valid but Workers AI account check failed: "
                        + _http_detail(models_resp.status_code)
                    )
                models_payload = models_resp.json() if models_resp.content else {}
                result = models_payload.get("result") if isinstance(models_payload, dict) else None
                count = len(result) if isinstance(result, list) else 0
                return (
                    _ok(f"Authenticated - {count} Workers AI models visible")
                    if count
                    else _ok("Authenticated to Cloudflare Workers AI")
                )
    except Exception as exc:
        return _fail(f"Network error: {type(exc).__name__}")
    return _fail(last_detail)


async def _probe(connection_id: str) -> Tuple[bool, str]:
    if connection_id in {"polygon", "twelvedata", "tiingo", "alphavantage", "finnhub"}:
        return await _probe_market(connection_id)
    if connection_id == "openai":
        return await _probe_openai_like(
            "https://api.openai.com/v1/models",
            "OPENAI_API_KEY",
            "OpenAI",
        )
    if connection_id == "anthropic":
        return await _probe_anthropic()
    if connection_id == "deepseek":
        return await _probe_openai_like(
            "https://api.deepseek.com/models",
            "DEEPSEEK_API_KEY",
            "DeepSeek",
        )
    if connection_id == "groq":
        return await _probe_openai_like(
            "https://api.groq.com/openai/v1/models",
            "GROQ_API_KEY",
            "Groq",
        )
    if connection_id == "tokenharbor":
        return await _probe_openai_like(
            "https://tokenharbor.ai/v1/models",
            "TOKEN_HARBOR_API_KEY",
            "Token Harbor",
        )
    if connection_id == "google":
        return await _probe_openai_like(
            "https://generativelanguage.googleapis.com/v1beta/models",
            "GOOGLE_API_KEY",
            "Google Gemini",
            auth_header="x-goog-api-key",
            auth_prefix="",
        )
    if connection_id == "openrouter":
        return await _probe_openai_like(
            "https://openrouter.ai/api/v1/key",
            "OPENROUTER_API_KEY",
            "OpenRouter",
        )
    if connection_id == "cerebras":
        return await _probe_openai_like(
            "https://api.cerebras.ai/v1/models",
            "CEREBRAS_API_KEY",
            "Cerebras",
        )
    if connection_id == "freellmapi":
        return await _probe_openai_like(
            "http://localhost:3001/v1/models",
            "FREELLMAPI_KEY",
            "FreeLLMAPI",
        )
    if connection_id == "openlapwing":
        return await _probe_openai_like(
            "http://127.0.0.1:8399/v1/models",
            "OPENLAPWING_API_KEY",
            "OpenLapwing",
        )
    if connection_id == "sambanova":
        return await _probe_openai_like(
            "https://api.sambanova.ai/v1/models",
            "SAMBANOVA_API_KEY",
            "SambaNova",
        )
    if connection_id == "nvidia":
        return await _probe_openai_like(
            "https://integrate.api.nvidia.com/v1/models",
            "NVIDIA_API_KEY",
            "NVIDIA NIM",
        )
    if connection_id == "cloudflare":
        return await _probe_cloudflare()
    if connection_id == "huggingface":
        return await _probe_openai_like(
            "https://router.huggingface.co/v1/models",
            "HF_TOKEN",
            "Hugging Face",
        )
    if connection_id == "siliconflow":
        return await _probe_openai_like(
            "https://api.siliconflow.com/v1/models",
            "SILICONFLOW_API_KEY",
            "SiliconFlow",
        )
    if connection_id == "nebius":
        return await _probe_openai_like(
            "https://api.studio.nebius.com/v1/models",
            "NEBIUS_API_KEY",
            "Nebius",
        )
    if connection_id == "zai":
        return await _probe_openai_like(
            "https://api.z.ai/api/paas/v4/models",
            "ZAI_API_KEY",
            "Z.AI",
        )
    if connection_id == "dashscope":
        return await _probe_openai_like(
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models",
            "DASHSCOPE_API_KEY",
            "Alibaba Model Studio",
        )
    if connection_id == "cohere":
        return await _probe_openai_like(
            "https://api.cohere.ai/v1/models",
            "COHERE_API_KEY",
            "Cohere",
        )
    if connection_id == "together":
        return await _probe_openai_like(
            "https://api.together.xyz/v1/models",
            "TOGETHER_API_KEY",
            "Together AI",
        )
    if connection_id == "mistral":
        return await _probe_openai_like(
            "https://api.mistral.ai/v1/models",
            "MISTRAL_API_KEY",
            "Mistral AI",
        )
    if connection_id == "alpaca":
        return await _probe_alpaca()
    if connection_id == "binance":
        return await _probe_binance()
    if connection_id == "oanda":
        return await _probe_oanda()
    if connection_id == "telegram":
        return await _probe_telegram()
    return _fail("No automatic probe is implemented for this integration")


_PROBES = {
    "polygon": _probe,
    "twelvedata": _probe,
    "tiingo": _probe,
    "alphavantage": _probe,
    "finnhub": _probe,
    "openai": _probe,
    "anthropic": _probe,
    "deepseek": _probe,
    "groq": _probe,
    "tokenharbor": _probe,
    "google": _probe,
    "openrouter": _probe,
    "cerebras": _probe,
    "sambanova": _probe,
    "nvidia": _probe,
    "cloudflare": _probe,
    "huggingface": _probe,
    "siliconflow": _probe,
    "nebius": _probe,
    "zai": _probe,
    "dashscope": _probe,
    "cohere": _probe,
    "together": _probe,
    "mistral": _probe,
    "freellmapi": _probe,
    "openlapwing": _probe,
    "alpaca": _probe,
    "binance": _probe,
    "oanda": _probe,
    "telegram": _probe,
}


def connection_item(connection_id: str) -> Optional[Dict[str, Any]]:
    return _ITEMS.get(connection_id)


async def test_connection(connection_id: str) -> Dict[str, Any]:
    item = _ITEMS.get(connection_id)
    if item is None:
        raise ValueError(f"Unknown connection: {connection_id}")
    if connection_id not in _PROBES:
        raise ValueError(f"{item['label']} has no automatic probe")
    missing = [
        f["label"]
        for f in item["fields"]
        if f["required"] and not _field_present(f["env"])
    ]
    if missing:
        return {
            "ok": False,
            "detail": f"Missing required field(s): {', '.join(missing)}",
            "latency_ms": 0,
            "checked_at": int(time.time()),
        }
    started = time.perf_counter()
    try:
        ok, detail = await _probe(connection_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Connection probe %s failed: %s", connection_id, mask_secret(str(exc)))
        ok, detail = False, f"Probe failed: {type(exc).__name__}"
    return {
        "ok": ok,
        "detail": detail,
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "checked_at": int(time.time()),
    }
