"""Unified LLM client for agent reasoning and provider testing.

Two wire protocols cover essentially every hosted or local model API:

* ``openai_compatible`` - ``POST {base}/chat/completions`` (OpenAI, OpenRouter,
  Token Harbor, Groq, DeepSeek, Mistral, Together, xAI, Perplexity, Cerebras,
  Hugging Face router, Azure OpenAI, Ollama, LM Studio, vLLM, LiteLLM, ...).
* ``anthropic`` - ``POST {base}/v1/messages`` (native Anthropic).

Authentication is configurable (bearer token, custom header, query parameter or
none), and arbitrary extra headers are supported, so a user can connect a
provider this code has never heard of without changing the source.

The public ``provider`` / ``base_url`` / ``model`` / ``api_key`` attributes are
kept mutable for backwards compatibility with the original env-based client.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from app.config import get_settings
from app.services import key_pool

logger = logging.getLogger(__name__)
settings = get_settings()

# Cloud metadata hosts/addresses that must never be reachable, even when
# private/loopback endpoints are explicitly enabled.
_BLOCKED_HOSTS = {
    "metadata",
    "metadata.google.internal",
    "instance-data",
    "instance-data.ec2.internal",
    "metadata.goog",
    "metadata.azure.com",
}
_METADATA_IPS = {
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}


def parse_host_ip(host: str):
    """Parse an IP literal, including legacy numeric IPv4 forms such as
    ``2130706433``, ``0x7f.0.0.1`` or ``127.1`` that resolvers accept but
    ``ipaddress.ip_address`` rejects. Returns ``None`` for real hostnames."""
    text = (host or "").strip()
    if not text:
        return None
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        try:
            ip = ipaddress.IPv4Address(socket.inet_aton(text))
        except (OSError, ValueError):
            return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_blocked_hostname(host: str) -> bool:
    return host in _BLOCKED_HOSTS or host.endswith(".metadata.google.internal")


def blocked_ip_reason(ip, allow_private: bool) -> Optional[str]:
    """Return a human-readable reason when ``ip`` is not a permitted target."""
    if ip in _METADATA_IPS:
        return "cloud metadata address"
    if ip.is_unspecified or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        return "non-routable address"
    if not allow_private and (ip.is_private or ip.is_loopback):
        return "private/loopback endpoint disabled"
    return None


def validate_host_literal(host: str, allow_private: Optional[bool] = None) -> None:
    """Validate a literal host/IP before any network call. Raises ValueError.

    ``allow_private=None`` follows the operator-controlled global setting
    (``LLM_ALLOW_PRIVATE_ENDPOINTS``). ``False`` is passed for per-user saved
    or ad-hoc endpoints so non-superusers cannot reach private/loopback
    targets even when local endpoints are enabled globally.
    """
    host = (host or "").lower().rstrip(".")
    if _is_blocked_hostname(host):
        raise ValueError("That hostname is not allowed")
    if allow_private is None:
        allow_private = bool(get_settings().LLM_ALLOW_PRIVATE_ENDPOINTS)
    allow_private = bool(allow_private)
    ip = parse_host_ip(host)
    if ip is not None:
        if ip.is_unspecified or ip.is_multicast or ip.is_reserved or ip.is_link_local or ip in _METADATA_IPS:
            raise ValueError("That IP address range is not allowed")
    is_local_host = host == "localhost" or host.endswith(".localhost")
    if (is_local_host or (ip is not None and (ip.is_private or ip.is_loopback))) and not allow_private:
        raise ValueError("Private/loopback endpoints are disabled by configuration")


async def _resolve_host_ips(host: str, port: int) -> List[str]:
    """Resolve ``host`` to every address the OS would try (overridable in tests)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


async def resolve_validated_ip(
    base_url: str, allow_private: Optional[bool] = None
) -> Optional[str]:
    """Validate an endpoint and return the single address it must connect to.

    Returning the validated IP lets the caller *pin* the connection to exactly
    that address, closing the DNS-rebinding/TOCTOU window between validation and
    the real HTTP request (CWE-918). Returns ``None`` for a literal-IP host
    (already validated; nothing to pin) and raises ``LLMError`` otherwise.

    ``allow_private=None`` follows the global ``LLM_ALLOW_PRIVATE_ENDPOINTS``
    setting; ``False`` enforces private/loopback blocking regardless of it.
    """
    from app.services.llm_providers import validate_base_url

    try:
        clean = validate_base_url(base_url, allow_private=allow_private)
    except ValueError as exc:
        raise LLMError(f"Endpoint not allowed: {exc}") from exc
    parts = urlsplit(clean)
    host = (parts.hostname or "").lower().rstrip(".")
    if parse_host_ip(host) is not None:
        return None  # literal IP already validated above
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if allow_private is None:
        allow_private = bool(get_settings().LLM_ALLOW_PRIVATE_ENDPOINTS)
    allow_private = bool(allow_private)
    try:
        resolved = await _resolve_host_ips(host, port)
    except Exception as exc:
        raise LLMError(f"Could not resolve provider host '{host}'") from exc
    if not resolved:
        raise LLMError(f"Could not resolve provider host '{host}'")
    chosen: Optional[str] = None
    for raw_ip in resolved:
        ip = parse_host_ip(str(raw_ip))
        if ip is None:
            raise LLMError(f"Provider host '{host}' resolved to an invalid address")
        reason = blocked_ip_reason(ip, allow_private)
        if reason:
            raise LLMError(f"Provider endpoint is not allowed ({reason})")
        if chosen is None:
            chosen = str(ip)
    return chosen


async def validate_resolved_endpoint(
    base_url: str, allow_private: Optional[bool] = None
) -> None:
    """Defence in depth against DNS-based SSRF: validate the URL, then resolve
    its hostname and reject any private/loopback/link-local/metadata address."""
    await resolve_validated_ip(base_url, allow_private=allow_private)


class _PinnedTransport(httpx.AsyncHTTPTransport):
    """Connect to a pre-validated IP while keeping the original Host and SNI.

    The endpoint is resolved/validated once; this transport makes the real
    connection to exactly that address, so a second (rebinding) DNS answer cannot
    redirect the request to a blocked internal target.
    """

    def __init__(self, hostname: str, ip: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._hostname = hostname
        self._ip = ip

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == self._hostname:
            host_header = request.url.netloc.decode("ascii")
            url_host = f"[{self._ip}]" if ":" in self._ip else self._ip
            headers = request.headers.copy()
            headers["host"] = host_header
            request = httpx.Request(
                method=request.method,
                url=request.url.copy_with(host=url_host),
                headers=headers,
                content=request.content,
                extensions={**request.extensions, "sni_hostname": self._hostname},
            )
        return await super().handle_async_request(request)


def _pinned_transport(base_url: str, ip: Optional[str]):
    """A pinned transport when ``ip`` was resolved, else ``None`` (literal host)."""
    if not ip:
        return None
    host = (urlsplit(base_url).hostname or "").lower().rstrip(".")
    if parse_host_ip(host) is not None:
        return None
    try:
        return _PinnedTransport(host, ip)
    except Exception:  # pragma: no cover - defensive
        return None

_PROVIDERS = {
    "openai": {"base": "https://api.openai.com/v1", "model": "gpt-4o-mini", "key": "OPENAI_API_KEY"},
    "deepseek": {"base": "https://api.deepseek.com", "model": "deepseek-chat", "key": "DEEPSEEK_API_KEY"},
    "groq": {"base": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b", "key": "GROQ_API_KEY"},
    "tokenharbor": {
        "base": "https://tokenharbor.ai/v1",
        "model": "deepseek-v4.1-flash:free",
        "key": "TOKEN_HARBOR_API_KEY",
    },
    "google": {
        "base": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "key": "GOOGLE_API_KEY",
    },
    "openrouter": {"base": "https://openrouter.ai/api/v1", "model": "openai/gpt-4o-mini", "key": "OPENROUTER_API_KEY"},
    "cerebras": {"base": "https://api.cerebras.ai/v1", "model": "llama-3.3-70b", "key": "CEREBRAS_API_KEY"},
    "sambanova": {
        "base": "https://api.sambanova.ai/v1",
        "model": "Meta-Llama-3.3-70B-Instruct",
        "key": "SAMBANOVA_API_KEY",
    },
    "nvidia": {
        "base": "https://integrate.api.nvidia.com/v1",
        "model": "meta/llama-3.3-70b-instruct",
        "key": "NVIDIA_API_KEY",
    },
    # Cloudflare Workers AI needs the Account ID in the base URL; LLM_BASE_URL
    # must be set explicitly when using the env fallback for this provider.
    "cloudflare": {
        "base": "https://api.cloudflare.com/client/v4/accounts/YOUR_ACCOUNT_ID/ai/v1",
        "model": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        "key": "CLOUDFLARE_API_TOKEN",
    },
    "huggingface": {
        "base": "https://router.huggingface.co/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
        "key": "HF_TOKEN",
    },
    "siliconflow": {"base": "https://api.siliconflow.com/v1", "model": "Qwen/Qwen3-8B", "key": "SILICONFLOW_API_KEY"},
    "nebius": {
        "base": "https://api.studio.nebius.com/v1",
        "model": "meta-llama/Meta-Llama-3.1-70B-Instruct",
        "key": "NEBIUS_API_KEY",
    },
    "zai": {"base": "https://api.z.ai/api/paas/v4", "model": "glm-4.5-flash", "key": "ZAI_API_KEY"},
    "dashscope": {
        "base": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "key": "DASHSCOPE_API_KEY",
    },
    "cohere": {
        "base": "https://api.cohere.ai/compatibility/v1",
        "model": "command-a-03-2025",
        "key": "COHERE_API_KEY",
    },
    "together": {
        "base": "https://api.together.xyz/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "key": "TOGETHER_API_KEY",
    },
    "mistral": {"base": "https://api.mistral.ai/v1", "model": "mistral-large-latest", "key": "MISTRAL_API_KEY"},
    "ollama": {"base": "http://localhost:11434/v1", "model": "llama3.1", "key": None},
    "anthropic": {"base": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-5", "key": "ANTHROPIC_API_KEY"},
}


class LLMError(RuntimeError):
    """A provider call failed. The message is safe to show to the user."""


@dataclass
class ProviderConfig:
    """Everything needed to talk to one provider endpoint."""

    name: str = "custom"
    kind: str = "openai_compatible"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    auth_style: str = "bearer"          # bearer | header | query | none
    auth_header: str = ""
    auth_prefix: str = ""
    extra_headers: Dict[str, str] = field(default_factory=dict)
    timeout: float = 0.0
    #: None = follow global LLM_ALLOW_PRIVATE_ENDPOINTS (env/operator paths);
    #: False = per-user saved/adhoc endpoints may never target private hosts.
    allow_private: Optional[bool] = None


def detect_provider() -> str:
    if settings.LLM_PROVIDER:
        return settings.LLM_PROVIDER.lower()
    for name in (
        "openai",
        "anthropic",
        "deepseek",
        "groq",
        "tokenharbor",
        "google",
        "openrouter",
        "cerebras",
        "sambanova",
        "nvidia",
        "cloudflare",
        "huggingface",
        "siliconflow",
        "nebius",
        "zai",
        "dashscope",
        "cohere",
        "together",
        "mistral",
    ):
        key_field = _PROVIDERS[name]["key"]
        if key_field and key_pool.has_keys(key_field):
            return name
    return "ollama"


def _strip_suffix(value: str, suffix: str) -> str:
    return value[: -len(suffix)] if value.endswith(suffix) else value


class LLMClient:
    def __init__(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        config: Optional[ProviderConfig] = None,
    ) -> None:
        self._key_env: Optional[str] = None
        self._initial_key = ""
        self.allow_private: Optional[bool] = None
        if config is not None:
            self.allow_private = config.allow_private
            self.provider = (config.name or "custom").lower()
            self.kind = config.kind if config.kind in ("openai_compatible", "anthropic") else "openai_compatible"
            self.base_url = (config.base_url or "").rstrip("/")
            self.model = config.model or ""
            self.api_key = config.api_key or ""
            self._initial_key = self.api_key
            self.auth_style = config.auth_style if config.auth_style in ("bearer", "header", "query", "none") else "bearer"
            self.auth_header = config.auth_header or ""
            self.auth_prefix = config.auth_prefix or ""
            self.extra_headers = dict(config.extra_headers or {})
            self.timeout = float(config.timeout or settings.LLM_TIMEOUT_SECONDS)
            return

        self.provider = (provider or detect_provider()).lower()
        cfg = _PROVIDERS.get(self.provider, _PROVIDERS["openai"])
        self.base_url = (settings.LLM_BASE_URL or cfg["base"]).rstrip("/")
        self.model = model or settings.LLM_MODEL or cfg["model"]
        self._key_env = cfg["key"]
        env_keys = key_pool.keys_for(self._key_env) if self._key_env else []
        self.api_key = env_keys[0] if env_keys else (getattr(settings, self._key_env, "") if self._key_env else "")
        self._initial_key = self.api_key
        self.kind = "anthropic" if self.provider == "anthropic" else "openai_compatible"
        self.auth_style = "header" if self.kind == "anthropic" else "bearer"
        self.auth_header = "x-api-key" if self.kind == "anthropic" else ""
        self.auth_prefix = ""
        self.extra_headers = {}
        self.timeout = float(settings.LLM_TIMEOUT_SECONDS)

    # ------------------------------------------------------------------ #
    # Availability
    # ------------------------------------------------------------------ #
    @property
    def available(self) -> bool:
        if self.api_key:
            return True
        if self._key_env and self.api_key == self._initial_key and key_pool.has_keys(self._key_env):
            return True
        return self.auth_style == "none" or self.provider == "ollama"

    def _candidate_keys(self) -> List[str]:
        """Ordered keys for this request; manual ``api_key`` edits win."""
        if self._key_env and self.api_key == self._initial_key:
            keys = key_pool.attempt_keys(self._key_env)
            if keys:
                return keys
            return []
        if self.api_key:
            return [self.api_key]
        return [""] if (self.auth_style == "none" or self.provider == "ollama") else []

    def _all_cooling_message(self) -> str:
        return f"All configured API keys for provider '{self.provider}' are cooling down; try again later"

    @staticmethod
    def _redact_body(body: str, keys: List[str]) -> str:
        out = str(body or "")
        for key in keys:
            if key:
                out = out.replace(key, "***REDACTED***")
        return out

    # ------------------------------------------------------------------ #
    # URL / header construction
    # ------------------------------------------------------------------ #
    def _chat_url(self) -> str:
        base = self.base_url.rstrip("/")
        if self.kind == "anthropic":
            base = _strip_suffix(base, "/v1")
            return f"{base}/v1/messages"
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _models_url(self) -> str:
        base = self.base_url.rstrip("/")
        if self.kind == "anthropic":
            base = _strip_suffix(base, "/v1")
            return f"{base}/v1/models"
        if base.endswith("/chat/completions"):
            base = _strip_suffix(base, "/chat/completions")
        return f"{base}/models"

    def _auth_headers(self, key: Optional[str] = None) -> Dict[str, str]:
        active = self.api_key if key is None else key
        headers: Dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        headers.update(self.extra_headers or {})
        if active:
            if self.auth_style == "bearer":
                headers.setdefault("Authorization", f"Bearer {active}")
            elif self.auth_style == "header":
                headers.setdefault(self.auth_header or "x-api-key", f"{self.auth_prefix}{active}")
        if self.kind == "anthropic":
            headers.setdefault("anthropic-version", "2023-06-01")
        return headers

    def _query_params(self, key: Optional[str] = None) -> Dict[str, str]:
        active = self.api_key if key is None else key
        if self.auth_style == "query" and active:
            return {self.auth_header or "key": active}
        return {}

    # ------------------------------------------------------------------ #
    # Calls
    # ------------------------------------------------------------------ #
    def _note_key_failure(self, key: str, response: Any, status: int) -> None:
        if not self._key_env or not key:
            return
        headers = getattr(response, "headers", None)
        try:
            retry_after = headers.get("retry-after") if headers is not None else None
        except Exception:
            retry_after = None
        key_pool.note_failure(
            self._key_env,
            key,
            status_code=status,
            retry_after=retry_after,
            text=(getattr(response, "text", "") or "")[:500],
        )

    async def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int = 700,
    ) -> Dict[str, Any]:
        if not self.available:
            raise LLMError(f"No API key configured for provider '{self.provider}'")
        if not self.base_url:
            raise LLMError(f"No base URL configured for provider '{self.provider}'")
        candidates = self._candidate_keys()
        if not candidates:
            if self._key_env and key_pool.has_keys(self._key_env):
                raise LLMError(self._all_cooling_message())
            raise LLMError(f"No API key configured for provider '{self.provider}'")
        pinned_ip = await resolve_validated_ip(self.base_url, allow_private=self.allow_private)

        if self.kind == "anthropic":
            system = "\n".join(m["content"] for m in messages if m["role"] == "system")
            convo = [m for m in messages if m["role"] != "system"]
            body: Dict[str, Any] = {
                "model": self.model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": convo,
            }
            if system:
                body["system"] = system
        else:
            body = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }

        client_kwargs: Dict[str, Any] = {"timeout": self.timeout, "follow_redirects": False}
        transport = _pinned_transport(self.base_url, pinned_ip)
        if transport is not None:
            client_kwargs["transport"] = transport
        data: Any = None
        last_error: Optional[LLMError] = None
        for key in candidates:
            params = self._query_params(key)
            kwargs: Dict[str, Any] = {"headers": self._auth_headers(key), "json": body}
            if params:
                kwargs["params"] = params
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.post(self._chat_url(), **kwargs)
                    resp.raise_for_status()
                    data = resp.json()
                last_error = None
                break
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                body_text = (getattr(exc.response, "text", "") or "")[:300]
                safe_body = self._redact_body(body_text, candidates)
                if status in (401, 403, 429):
                    self._note_key_failure(key, exc.response, status)
                    last_error = LLMError(f"Provider returned HTTP {status}: {safe_body}")
                    continue
                raise LLMError(f"Provider returned HTTP {status}: {safe_body}") from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"Could not reach provider: {exc}") from exc
            except ValueError as exc:
                raise LLMError("Provider returned a non-JSON response") from exc
        if last_error is not None:
            raise last_error
        if data is None:  # pragma: no cover - defensive
            raise LLMError(f"No API key configured for provider '{self.provider}'")

        if self.kind == "anthropic":
            # ``content`` may be missing or null; a non-dict body must not raise.
            content = data.get("content") if isinstance(data, dict) else None
            if not isinstance(content, list):
                content = []
            text = "".join(block.get("text", "") for block in content if isinstance(block, dict))
            usage = data.get("usage", {}) if isinstance(data, dict) else {}
        else:
            try:
                text = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError("Provider response did not contain choices[0].message.content") from exc
            usage = data.get("usage", {}) if isinstance(data, dict) else {}

        if not isinstance(text, str):
            text = str(text or "")
        return {"text": text, "provider": self.provider, "model": self.model, "usage": usage}

    async def list_models(self) -> List[str]:
        """Return model ids from ``GET {base}/models`` (empty list if unsupported)."""
        if not self.available and self.auth_style != "none":
            raise LLMError(f"No API key configured for provider '{self.provider}'")
        if not self.base_url:
            raise LLMError(f"No base URL configured for provider '{self.provider}'")
        candidates = self._candidate_keys()
        if not candidates:
            if self._key_env and key_pool.has_keys(self._key_env):
                raise LLMError(self._all_cooling_message())
            raise LLMError(f"No API key configured for provider '{self.provider}'")
        pinned_ip = await resolve_validated_ip(self.base_url, allow_private=self.allow_private)

        client_kwargs: Dict[str, Any] = {"timeout": min(self.timeout, 20.0), "follow_redirects": False}
        transport = _pinned_transport(self.base_url, pinned_ip)
        if transport is not None:
            client_kwargs["transport"] = transport
        data: Any = None
        last_error: Optional[LLMError] = None
        for key in candidates:
            params = self._query_params(key)
            kwargs: Dict[str, Any] = {"headers": self._auth_headers(key)}
            if params:
                kwargs["params"] = params
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(self._models_url(), **kwargs)
                    resp.raise_for_status()
                    data = resp.json()
                last_error = None
                break
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                body_text = (getattr(exc.response, "text", "") or "")[:300]
                safe_body = self._redact_body(body_text, candidates)
                if status in (401, 403, 429):
                    self._note_key_failure(key, exc.response, status)
                    last_error = LLMError(f"Provider returned HTTP {status} listing models: {safe_body}")
                    continue
                raise LLMError(f"Provider returned HTTP {status} listing models: {safe_body}") from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"Could not reach provider: {exc}") from exc
            except ValueError as exc:
                raise LLMError("Provider returned a non-JSON model list") from exc
        if last_error is not None:
            raise last_error
        if data is None:  # pragma: no cover - defensive
            raise LLMError(f"No API key configured for provider '{self.provider}'")

        rows = data.get("data") if isinstance(data, dict) else None
        if rows is None and isinstance(data, dict):
            rows = data.get("models")
        if not isinstance(rows, list):
            return []

        models: List[str] = []
        for row in rows:
            if isinstance(row, dict):
                value = row.get("id") or row.get("name") or row.get("model")
            else:
                value = row
            if isinstance(value, str) and value:
                models.append(value)
        return sorted(dict.fromkeys(models))[:500]

    async def test_connection(self) -> Dict[str, Any]:
        """Send a minimal completion and report latency. Raises LLMError on failure."""
        started = time.perf_counter()
        out = await self.chat(
            [{"role": "user", "content": "Reply with the single word OK."}],
            temperature=0.0,
            max_tokens=8,
        )
        latency_ms = round((time.perf_counter() - started) * 1000)
        return {
            "ok": True,
            "provider": self.provider,
            "model": self.model,
            "text": (out.get("text") or "")[:120],
            "latency_ms": latency_ms,
        }

    async def analyze_symbol(self, symbol: str, analysis: Dict[str, Any]) -> Dict[str, Any]:
        system = (
            "You are a disciplined quantitative trading analyst. Before giving a final "
            "decision you MUST research and integrate the supplied cross-market context "
            "(equities, volatility, rates, credit, US dollar, FX, precious/industrial metals, "
            "energy and crypto) together with the pre-computed technical/ML signal. "
            "Return STRICT JSON only (no markdown) with keys: action (BUY|SELL|HOLD), "
            "confidence (number 0-1), horizon (e.g. '5d'), key_risks (array of strings), "
            "rationale (1-3 sentences), macro_used (boolean), macro_assessment (1-2 sentences), "
            "data_quality (LIVE|DELAYED|MIXED|INSUFFICIENT). "
            "Rules: if macro_research.available is false or status is insufficient_macro_data/"
            "macro_data_unavailable, you MUST say the macro data is insufficient, set "
            "macro_used=false, treat the macro bias as zero and keep confidence conservative. "
            "Never invent missing macro values. Be conservative; HOLD when edge is weak."
        )
        source = analysis if isinstance(analysis, dict) else {}
        raw_macro = source.get("macro_research")
        macro = raw_macro if isinstance(raw_macro, dict) else {}
        macro_available = bool(macro.get("available"))
        compact_macro = {
            "available": macro_available,
            "status": macro.get("status") or ("ok" if macro_available else "macro_data_unavailable"),
            "regime": macro.get("regime", "unknown"),
            "regime_score": macro.get("regime_score", 0.0),
            "regime_confidence": macro.get("regime_confidence", 0.0),
            "bias": macro.get("bias", 0.0) if macro_available else 0.0,
            "bias_confidence": macro.get("bias_confidence", 0.0) if macro_available else 0.0,
            "bias_profile": macro.get("bias_profile", "unknown"),
            "drivers": list(macro.get("drivers") or [])[:6],
            "coverage": macro.get("coverage") or {},
            "provenance": macro.get("provenance") or {},
            "insufficient_reason": macro.get("insufficient_reason"),
            "notes": list(macro.get("notes") or [])[:4],
        }
        macro_block = json.dumps(compact_macro, default=str)[:2000]
        analysis_view = {k: v for k, v in source.items() if k != "macro_research"}
        macro_used = bool(source.get("macro_applied")) and macro_available
        user = (
            f"Symbol: {symbol}\n"
            "Cross-market deep research (authoritative, never ignore; provenance must be respected):\n"
            f"{macro_block}\n"
            f"Engine macro overlay: applied={macro_used}, weight={source.get('macro_weight', 0)}, "
            f"delta={source.get('macro_delta', 0)}\n"
            "Signal/analysis JSON:\n"
            f"{json.dumps(analysis_view, default=str)[:4000]}"
        )
        res = await self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}])
        res["parsed"] = _parse_json(res["text"])
        return res


def _parse_json(text: str) -> Dict[str, Any]:
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {"raw": text}
