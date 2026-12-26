"""Provider catalog, validation, serialization and resolution.

Nothing here is provider-specific beyond the wire protocol: any endpoint that
speaks the OpenAI chat-completions shape (or the Anthropic messages shape) can
be connected, including local servers and company gateways. The catalog only
pre-fills the form; every field stays editable.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.llm_provider import LLMProvider
from app.services.llm_catalog_directory import CATALOG_DIRECTORY, CATALOG_ENRICHMENT
from app.services.llm_client import LLMClient, ProviderConfig, validate_host_literal
from app.services.provider_secrets import (
    SecretDecryptError,
    decrypt_secret,
    encrypt_secret,
    secret_hint,
)
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)

KINDS = ("openai_compatible", "anthropic")
AUTH_STYLES = ("bearer", "header", "query", "none")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_HEADER_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]{1,64}$")
_HOP_BY_HOP = {
    "host", "content-length", "connection", "transfer-encoding", "te",
    "trailer", "upgrade", "proxy-authorization", "proxy-authenticate",
}


# --------------------------------------------------------------------------- #
# Catalog (form presets, not a whitelist)
# --------------------------------------------------------------------------- #
def _entry(
    id: str,
    label: str,
    kind: str,
    base_url: str,
    default_model: str,
    models: List[str],
    auth_style: str = "bearer",
    auth_header: str = "",
    auth_prefix: str = "Bearer ",
    requires_key: bool = True,
    docs: str = "",
    note: str = "",
    free_tier: bool = False,
    free_note: str = "",
    group: str = "services",
    env: str = "",
    manual_setup: bool = False,
) -> Dict[str, Any]:
    return {
        "id": id,
        "label": label,
        "kind": kind,
        "base_url": base_url,
        "default_model": default_model,
        "models": models,
        "auth_style": auth_style,
        "auth_header": auth_header,
        "auth_prefix": auth_prefix,
        "requires_key": requires_key,
        "docs": docs,
        "note": note,
        "free_tier": bool(free_tier),
        "free_note": free_note,
        "group": group,
        "env": env,
        "manual_setup": bool(manual_setup),
    }


_FREE_LOCAL_NOTE = "Runs locally or self-hosted; no provider API fee (hardware/upstream costs may apply)."

CATALOG: List[Dict[str, Any]] = [
    _entry("custom", "Custom / self-hosted (any API)", "openai_compatible", "", "",
           [], auth_style="bearer",
           note="Any endpoint that accepts POST {base}/chat/completions. Works with gateways, proxies and local servers."),
    _entry("openai", "OpenAI", "openai_compatible", "https://api.openai.com/v1", "gpt-4o-mini",
           ["gpt-4o-mini", "gpt-4o", "o4-mini", "o3"], docs="https://platform.openai.com/api-keys"),
    _entry("anthropic", "Anthropic (native)", "anthropic", "https://api.anthropic.com", "claude-sonnet-4-5",
           ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"],
           auth_style="header", auth_header="x-api-key", auth_prefix="",
           docs="https://console.anthropic.com/settings/keys"),
    _entry("google", "Google Gemini (OpenAI-compatible)", "openai_compatible",
           "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash",
           ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
           docs="https://aistudio.google.com/apikey",
           note="Get a key from Google AI Studio. The free tier is rate-limited per model and free-tier prompts may be used to improve Google products.",
           free_tier=True,
           free_note="AI Studio free tier exists with per-model RPM/RPD limits; free-tier data may be used to improve Google products."),
    _entry("deepseek", "DeepSeek", "openai_compatible", "https://api.deepseek.com/v1", "deepseek-chat",
           ["deepseek-chat", "deepseek-reasoner"], docs="https://platform.deepseek.com/api_keys"),
    _entry("groq", "Groq", "openai_compatible", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b",
           ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
           docs="https://console.groq.com/keys",
           free_tier=True,
           free_note="Free plan with rate limits; verified free-plan models include openai/gpt-oss-120b, openai/gpt-oss-20b and qwen/qwen3.8-27b."),
    _entry("tokenharbor", "Token Harbor (Universal Key)", "openai_compatible",
           "https://tokenharbor.ai/v1", "deepseek-v4.1-flash:free",
           ["deepseek-v4.1-flash:free", "mimo-v2.6-flash:free", "deepseek-v4-flash:free",
            "mimo-v2.5:free", "deepseek-v4.1-flash", "gpt-6-luna", "claude-sonnet-5",
            "gemini-3.8-flash"],
           docs="https://tokenharbor.ai/docs/getting-started/universal-key",
           note="One Universal Key reaches every model in Token Harbor's catalogue. ':free' routes never bill but share a rolling 7-day allowance; paid routes need an active plan or wallet balance.",
           free_tier=True,
           free_note="':free' routes never bill but share a rolling 7-day allowance; paid routes need a plan or wallet balance."),
    _entry("mistral", "Mistral AI", "openai_compatible", "https://api.mistral.ai/v1", "mistral-large-latest",
           ["mistral-large-latest", "mistral-small-latest", "codestral-latest"],
           docs="https://console.mistral.ai/api-keys",
           note="The console's free 'Experiment' plan does not include API usage; API calls need a paid/PAYG plan.",
           free_tier=False,
           free_note="Free console mode has no API usage; API calls require a paid or PAYG plan."),
    _entry("openrouter", "OpenRouter (400+ models)", "openai_compatible", "https://openrouter.ai/api/v1",
           "openai/gpt-4o-mini", ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4.5", "google/gemini-2.5-pro",
                                  "deepseek/deepseek-r1:free", "meta-llama/llama-3.3-70b-instruct:free"],
           docs="https://openrouter.ai/keys",
           note="Use a model id ending in ':free' to stay on free routes.",
           free_tier=True,
           free_note="':free' models: 20 req/min, 50 req/day under $10 in credits, or 1,000 req/day at $10+ credits."),
    _entry("together", "Together AI", "openai_compatible", "https://api.together.xyz/v1",
           "meta-llama/Llama-3.3-70B-Instruct-Turbo", ["meta-llama/Llama-3.3-70B-Instruct-Turbo"],
           docs="https://api.together.ai/settings/api-keys",
           note="Some serverless models have free endpoints; other models bill per token.",
           free_tier=True,
           free_note="Some serverless models have free endpoints; other models bill per token - check Together's model list."),
    _entry("fireworks", "Fireworks AI", "openai_compatible", "https://api.fireworks.ai/inference/v1",
           "accounts/fireworks/models/llama-v3p3-70b-instruct",
           ["accounts/fireworks/models/llama-v3p3-70b-instruct"],
           docs="https://fireworks.ai/account/api-keys",
           note="Trial credits may be offered; otherwise pay-as-you-go."),
    _entry("xai", "xAI Grok", "openai_compatible", "https://api.x.ai/v1", "grok-3-mini",
           ["grok-3", "grok-3-mini"], docs="https://console.x.ai"),
    _entry("perplexity", "Perplexity", "openai_compatible", "https://api.perplexity.ai", "sonar",
           ["sonar", "sonar-pro", "sonar-reasoning"], docs="https://www.perplexity.ai/settings/api"),
    _entry("cerebras", "Cerebras", "openai_compatible", "https://api.cerebras.ai/v1", "llama-3.3-70b",
           ["llama-3.3-70b", "llama3.1-8b"], docs="https://cloud.cerebras.ai",
           free_tier=True,
           free_note="Free developer tier with rate limits; paid tiers for higher capacity."),
    _entry("sambanova", "SambaNova Cloud", "openai_compatible", "https://api.sambanova.ai/v1",
           "Meta-Llama-3.3-70B-Instruct",
           ["Meta-Llama-3.3-70B-Instruct", "DeepSeek-R1", "Qwen3-32B"],
           docs="https://cloud.sambanova.ai/apis",
           free_tier=True,
           free_note="Free developer tier with rate limits; paid Dedicated/Enterprise for production."),
    _entry("nvidia", "NVIDIA NIM", "openai_compatible", "https://integrate.api.nvidia.com/v1",
           "meta/llama-3.3-70b-instruct",
           ["meta/llama-3.3-70b-instruct", "openai/gpt-oss-120b", "deepseek-ai/deepseek-v4-flash"],
           docs="https://build.nvidia.com",
           free_tier=True,
           free_note="NVIDIA Developer Program gives free, rate-limited API credits on hosted NIM endpoints; production needs a paid plan."),
    _entry("cloudflare", "Cloudflare Workers AI", "openai_compatible",
           "https://api.cloudflare.com/client/v4/accounts/YOUR_ACCOUNT_ID/ai/v1",
           "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
           ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
           docs="https://dash.cloudflare.com/profile/api-tokens",
           note="Replace YOUR_ACCOUNT_ID with your Cloudflare Account ID (also saved in Settings -> Connections). The token needs Workers AI access.",
           free_tier=True,
           free_note="Workers AI free plan includes 10,000 Neurons/day; paid usage is $0.011 per 1,000 Neurons."),
    _entry("huggingface", "Hugging Face Inference", "openai_compatible", "https://router.huggingface.co/v1",
           "meta-llama/Llama-3.3-70B-Instruct", ["meta-llama/Llama-3.3-70B-Instruct"],
           docs="https://huggingface.co/settings/tokens",
           free_tier=True,
           free_note="Free monthly Inference Providers credits on the HF router; limits reset monthly."),
    _entry("siliconflow", "SiliconFlow", "openai_compatible", "https://api.siliconflow.com/v1",
           "Qwen/Qwen3-8B", ["Qwen/Qwen3-8B", "deepseek-ai/DeepSeek-V3"],
           docs="https://cloud.siliconflow.com",
           note="International base URL shown; China endpoint is https://api.siliconflow.cn/v1.",
           free_tier=True,
           free_note="Free quota on selected models (small Qwen/DeepSeek variants); paid models require a balance."),
    _entry("nebius", "Nebius AI Studio", "openai_compatible", "https://api.studio.nebius.com/v1",
           "meta-llama/Meta-Llama-3.1-70B-Instruct",
           ["meta-llama/Meta-Llama-3.1-70B-Instruct", "deepseek-ai/DeepSeek-V3"],
           docs="https://studio.nebius.com",
           note="Trial credits may be offered; otherwise pay-as-you-go."),
    _entry("zai", "Z.AI (GLM)", "openai_compatible", "https://api.z.ai/api/paas/v4",
           "glm-4.5-flash", ["glm-4.5-flash", "glm-4.5", "glm-4.5-air"],
           docs="https://z.ai/manage-apikey/apikey-list",
           note="GLM Flash models have been free at times; GLM Coding Plan and most flagship models are paid - verify current pricing in the Z.AI console.",
           free_tier=False,
           free_note="GLM Flash models have been free at times; most plans/models are paid - verify in the Z.AI console."),
    _entry("dashscope", "Alibaba Model Studio (Qwen)", "openai_compatible",
           "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "qwen-plus",
           ["qwen-plus", "qwen-turbo", "qwen-max"],
           docs="https://bailian.console.alibabacloud.com",
           note="International endpoint shown; China endpoint is https://dashscope.aliyuncs.com/compatible-mode/v1.",
           free_tier=True,
           free_note="New Model Studio accounts usually receive limited free trial quotas per model; check your console."),
    _entry("cohere", "Cohere", "openai_compatible", "https://api.cohere.ai/compatibility/v1",
           "command-a-03-2025", ["command-a-03-2025", "command-r-plus-08-2024", "command-r7b-12-2024"],
           docs="https://dashboard.cohere.com/api-keys",
           free_tier=True,
           free_note="Trial API keys are free with rate limits; production use requires a paid plan."),
    _entry("deepinfra", "DeepInfra", "openai_compatible", "https://api.deepinfra.com/v1/openai",
           "meta-llama/Llama-3.3-70B-Instruct", ["meta-llama/Llama-3.3-70B-Instruct"],
           docs="https://deepinfra.com/dash/api_keys"),
    _entry("azure", "Azure OpenAI", "openai_compatible",
           "https://YOUR-RESOURCE.openai.azure.com/openai/deployments/YOUR-DEPLOYMENT", "gpt-4o-mini",
           ["gpt-4o-mini", "gpt-4o"],
           auth_style="header", auth_header="api-key", auth_prefix="",
           docs="https://portal.azure.com",
           note="Set the base URL to your deployment; append /chat/completions?api-version=... is not needed (added by Azure routing)."),
    _entry("ollama", "Ollama (local)", "openai_compatible", "http://localhost:11434/v1", "llama3.1",
           ["llama3.1", "qwen2.5", "mistral"], auth_style="none", auth_prefix="", requires_key=False,
           docs="https://ollama.com/download", free_tier=True, free_note=_FREE_LOCAL_NOTE),
    _entry("lmstudio", "LM Studio (local)", "openai_compatible", "http://localhost:1234/v1", "local-model",
           [], auth_style="none", auth_prefix="", requires_key=False, docs="https://lmstudio.ai",
           free_tier=True, free_note=_FREE_LOCAL_NOTE),
    _entry("vllm", "vLLM / TGI (local)", "openai_compatible", "http://localhost:8000/v1", "model",
           [], auth_style="none", auth_prefix="", requires_key=False,
           free_tier=True, free_note=_FREE_LOCAL_NOTE),
    _entry("litellm", "LiteLLM proxy (local)", "openai_compatible", "http://localhost:4000/v1", "gpt-4o-mini",
           ["gpt-4o-mini"], auth_prefix="Bearer ", requires_key=False,
           docs="https://docs.litellm.ai",
           free_tier=True, free_note="Local LiteLLM proxy; upstream provider costs may apply."),
    _entry("freellmapi", "FreeLLMAPI (local router)", "openai_compatible", "http://localhost:3001/v1", "auto",
           ["auto", "fusion"], auth_prefix="Bearer ",
           docs="https://github.com/tashfeenahmed/freellmapi",
           note="Local FreeLLMAPI router: one unified key fronts free tiers from 87 providers with smart routing and automatic failover. Use model 'auto' (routing/failover) or 'fusion' (multi-model synthesis). Keep it on localhost:3001.",
           free_tier=True,
           free_note="Aggregates free tiers of 87 providers (~10.1B tokens/month); each upstream provider's limits apply. Personal experimentation only."),
    _entry("openlapwing", "OpenLapwing gateway (local)", "openai_compatible", "http://127.0.0.1:8399/v1", "auto",
           ["auto"], auth_prefix="Bearer ", requires_key=False,
           docs="https://github.com/open-free-llm-api/openlapwing",
           note="Local OpenLapwing multi-protocol gateway (127.0.0.1:8399). Routes across your own official/free-tier provider keys with custom chains, sticky cache affinity and automatic 429 failover. Model 'auto' or a chain id; gateway key optional.",
           free_tier=True,
           free_note="Uses your own upstream API keys; no extra fee from the gateway."),
]


_POPULAR_GROUP = {
    "openai", "anthropic", "google", "deepseek", "groq", "tokenharbor", "mistral",
    "openrouter", "together", "fireworks", "xai", "perplexity", "cerebras",
    "sambanova", "nvidia", "cloudflare", "huggingface", "siliconflow", "nebius",
    "zai", "dashscope", "cohere", "deepinfra",
}
_LOCAL_GROUP = {"ollama", "lmstudio", "vllm", "litellm", "freellmapi", "openlapwing"}
for _item in CATALOG:
    if _item["id"] == "custom":
        _item["group"] = "custom"
    elif _item["id"] in _LOCAL_GROUP:
        _item["group"] = "local"
    elif _item["id"] in _POPULAR_GROUP:
        _item["group"] = "popular"


def _merge_directory() -> None:
    """Merge the pinned models.dev directory into the curated presets.

    Curated entries keep their reviewed defaults, protocols, auth details and
    free-tier notes; directory data only enriches their model suggestions.
    Previously unseen providers become first-class presets so an API key is the
    only thing the operator normally has to supply.
    """
    existing = {entry["id"]: entry for entry in CATALOG}
    for curated_id, extra_models in CATALOG_ENRICHMENT.items():
        entry = existing.get(curated_id)
        if entry is None or curated_id in _LOCAL_GROUP:
            # Local servers expose whatever models are installed locally, so a
            # hosted directory model list would be misleading there.
            continue
        models = entry["models"]
        seen = set(models)
        for model in extra_models:
            if model not in seen and len(models) < 16:
                models.append(model)
                seen.add(model)
    for item in CATALOG_DIRECTORY:
        if item["id"] in existing:
            continue
        CATALOG.append({**item, "models": list(item["models"])})
        existing[item["id"]] = item


_merge_directory()


def get_catalog() -> List[Dict[str, Any]]:
    # Copy the mutable ``models`` list too so callers cannot mutate CATALOG.
    return [{**entry, "models": list(entry["models"])} for entry in CATALOG]


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    slug = slug[:32].strip("-")
    return slug or "provider"


def validate_name(name: str) -> str:
    value = (name or "").strip().lower()
    if not _NAME_RE.match(value):
        raise ValueError("Name must be 2-32 chars: lowercase letters, digits, '-' or '_'")
    return value


def validate_base_url(url: str, allow_private: Optional[bool] = None) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Base URL is required")
    if len(raw) > 512:
        raise ValueError("Base URL is too long (max 512 chars)")
    if any(ch.isspace() for ch in raw):
        raise ValueError("Base URL must not contain spaces or line breaks")

    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        raise ValueError("Base URL must start with http:// or https://")
    if parts.username or parts.password:
        raise ValueError("Do not put credentials in the URL; use the API key field")
    if parts.fragment:
        raise ValueError("Base URL must not contain a fragment (#...)")

    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("Base URL must include a hostname")
    try:
        parts.port  # noqa: B018 - raises ValueError on an invalid port
    except ValueError as exc:
        raise ValueError("Base URL has an invalid port") from exc

    # Literal hosts (including legacy numeric IPv4 forms and IPv6 IPv4-mapped
    # addresses) plus cloud metadata hostnames are checked here; DNS answers are
    # additionally validated before every request in llm_client.
    validate_host_literal(host, allow_private=allow_private)

    return raw.rstrip("/")


def validate_headers(raw: Optional[Dict[str, str]]) -> Dict[str, str]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("headers must be an object")
    if len(raw) > 20:
        raise ValueError("At most 20 extra headers are allowed")
    clean: Dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not _HEADER_RE.match(key):
            raise ValueError(f"Invalid header name: {key!r}")
        if key.lower() in _HOP_BY_HOP:
            raise ValueError(f"Header not allowed: {key}")
        if not isinstance(value, str):
            raise ValueError(f"Header {key} must be a string")
        if "\r" in value or "\n" in value or len(value) > 2048:
            raise ValueError(f"Header {key} has an invalid value")
        clean[key] = value
    return clean


def validate_model(model: str) -> str:
    value = (model or "").strip()
    if not value:
        raise ValueError("Model is required")
    if len(value) > 200:
        raise ValueError("Model name is too long")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("Model name contains control characters")
    return value


def validate_auth_fields(auth_style: str, auth_header: str, auth_prefix: str) -> tuple[str, str]:
    """Validate the header/parameter used to carry a credential.

    ``auth_header`` is a header name (``header`` style) or query parameter name
    (``query`` style); ``auth_prefix`` is prepended to the key in the header
    value. Both are user input, so reject injection-prone values here rather
    than relying on httpx to raise.
    """
    header = (auth_header or "").strip()
    prefix = auth_prefix or ""
    if auth_style in ("header", "query"):
        if not header:
            raise ValueError("Header or query parameter name is required for this auth style")
        if not _HEADER_RE.match(header):
            raise ValueError("Invalid header or query parameter name")
        if header.lower() in _HOP_BY_HOP:
            raise ValueError(f"Header not allowed: {header}")
    if len(prefix) > 32:
        raise ValueError("Auth value prefix is too long (max 32 chars)")
    if "\r" in prefix or "\n" in prefix:
        raise ValueError("Auth value prefix must be a single line")
    return header, prefix


def clean_api_key(value: Optional[str]) -> str:
    if value is None:
        return ""
    key = value.strip()
    if len(key) > 4096:
        raise ValueError("API key is too long")
    if any(ch in key for ch in "\r\n\t"):
        raise ValueError("API key must be a single line")
    return key


# --------------------------------------------------------------------------- #
# Row <-> config <-> JSON
# --------------------------------------------------------------------------- #
def row_to_config(
    row: LLMProvider,
    api_key: Optional[str] = None,
    allow_private: Optional[bool] = None,
) -> ProviderConfig:
    if api_key is None:
        api_key = decrypt_secret(row.api_key_enc) if row.api_key_enc else ""
    headers: Dict[str, str] = {}
    if row.headers_enc:
        # Surface (do not silently drop) an undecryptable/invalid stored header
        # block so the user is told to re-enter it rather than getting a
        # puzzling provider 401.
        try:
            headers = validate_headers(json.loads(decrypt_secret(row.headers_enc)))
        except SecretDecryptError:
            raise
        except (ValueError, json.JSONDecodeError) as exc:
            raise SecretDecryptError("Stored extra headers are invalid; re-enter them") from exc
    return ProviderConfig(
        name=row.name,
        kind=row.kind,
        base_url=row.base_url,
        model=row.model,
        api_key=api_key,
        auth_style=row.auth_style or "bearer",
        auth_header=row.auth_header or "",
        auth_prefix=row.auth_prefix or "",
        extra_headers=headers,
        allow_private=allow_private,
    )


def private_endpoint_override(user: Any) -> Optional[bool]:
    """Per-user override for LLM endpoint validation.

    Superusers follow the operator's global ``LLM_ALLOW_PRIVATE_ENDPOINTS``
    setting (``None``); every other user is barred from private/loopback/ LAN
    targets (``False``) even if the operator enabled local endpoints globally.
    """
    return None if bool(getattr(user, "is_superuser", False)) else False


def serialize_row(row: LLMProvider) -> Dict[str, Any]:
    credentials_error = False
    try:
        if row.api_key_enc:
            decrypt_secret(row.api_key_enc)
        if row.headers_enc:
            decrypt_secret(row.headers_enc)
    except SecretDecryptError:
        credentials_error = True

    return {
        "id": str(row.id),
        "name": row.name,
        "label": row.label,
        "kind": row.kind,
        "base_url": row.base_url,
        "model": row.model,
        "auth_style": row.auth_style or "bearer",
        "auth_header": row.auth_header or "",
        "auth_prefix": row.auth_prefix or "",
        "has_key": bool(row.api_key_enc),
        "has_headers": bool(row.headers_enc),
        "key_hint": row.key_hint or "",
        "credentials_error": credentials_error,
        "enabled": bool(row.enabled),
        "is_default": bool(row.is_default),
        "last_test_ok": row.last_test_ok,
        "last_test_error": row.last_test_error,
        "last_tested_at": row.last_tested_at.isoformat() if row.last_tested_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def resolve_client(
    db: AsyncSession,
    user_id: str,
    ref: Optional[str],
    allow_private: Optional[bool] = None,
) -> tuple[LLMClient, str]:
    """Resolve a provider slug/id/``"env"``/blank-default to a client.

    Raises ``LookupError`` when an explicit reference does not exist.
    The env fallback stays operator-trusted (uses the global private-endpoint
    setting); saved per-user rows honor the ``allow_private`` override.
    """
    ref = (ref or "").strip()
    if ref.lower() == "env":
        return LLMClient(), "env"

    row: Optional[LLMProvider] = None
    if ref:
        query = select(LLMProvider).where(LLMProvider.user_id == user_id)
        if len(ref) == 36 and ref.count("-") == 4:
            row = (await db.execute(query.where(LLMProvider.id == ref))).scalar_one_or_none()
        if row is None:
            row = (await db.execute(query.where(LLMProvider.name == ref.lower()))).scalar_one_or_none()
        if row is None:
            raise LookupError(ref)
    else:
        row = (
            await db.execute(
                select(LLMProvider)
                .where(LLMProvider.user_id == user_id, LLMProvider.enabled.is_(True), LLMProvider.is_default.is_(True))
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is None:
            return LLMClient(), "env"

    if not row.enabled:
        raise LookupError(f"{row.name} is disabled")
    return LLMClient(config=row_to_config(row, allow_private=allow_private)), row.name


def safe_error(exc: BaseException, key: Optional[str] = None) -> str:
    message = str(exc) or exc.__class__.__name__
    if key:
        message = message.replace(key, "***")
    message = mask_secret(message)
    message = re.sub(r"\s+", " ", message).strip()
    return message[:300]
