"""Free-tier AI provider catalog, probes and detection tests."""
from __future__ import annotations

import asyncio

import pytest

from app.services import connections, key_pool, llm_client, llm_providers

NEW_PROVIDERS = {
    "google": "GOOGLE_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "sambanova": "SAMBANOVA_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "huggingface": "HF_TOKEN",
    "siliconflow": "SILICONFLOW_API_KEY",
    "nebius": "NEBIUS_API_KEY",
    "zai": "ZAI_API_KEY",
    "dashscope": "DASHSCOPE_API_KEY",
    "cohere": "COHERE_API_KEY",
    "together": "TOGETHER_API_KEY",
    "mistral": "MISTRAL_API_KEY",
}

ALL_KEY_FIELDS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY",
    "TOKEN_HARBOR_API_KEY", *NEW_PROVIDERS.values(),
)


def _items():
    status = connections.connection_status()
    return {item["id"]: item for group in status["groups"] for item in group["items"]}


def test_connections_catalog_free_metadata_and_multi_key():
    items = _items()
    for pid in ("google", "openrouter", "cerebras", "sambanova", "nvidia", "cloudflare",
                "huggingface", "siliconflow", "dashscope", "cohere", "together", "groq",
                "tokenharbor"):
        assert items[pid]["free_tier"] is True, pid
        assert items[pid]["free_note"], pid
    for pid in ("nebius", "zai", "mistral", "openai", "anthropic", "deepseek"):
        assert items[pid]["free_tier"] is False, pid
    assert "10,000 Neurons" in items["cloudflare"]["free_note"]

    for pid, env in NEW_PROVIDERS.items():
        item = items[pid]
        assert item["testable"] is True, pid
        assert pid in connections._PROBES
        key_fields = [f for f in item["fields"] if f["env"] == env]
        assert key_fields, pid
        assert key_fields[0]["multiple"] is True
        assert key_fields[0]["secret"] is True
    cf_fields = {f["env"]: f for f in items["cloudflare"]["fields"]}
    assert set(cf_fields) == {"CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"}
    assert cf_fields["CLOUDFLARE_ACCOUNT_ID"]["secret"] is False
    assert cf_fields["CLOUDFLARE_ACCOUNT_ID"]["required"] is True


def test_llm_provider_presets_have_free_metadata_and_groq_default():
    catalog = {entry["id"]: entry for entry in llm_providers.get_catalog()}
    for pid in ("google", "openrouter", "cerebras", "sambanova", "nvidia", "cloudflare",
                "huggingface", "siliconflow", "dashscope", "cohere", "together", "groq",
                "tokenharbor", "ollama", "lmstudio", "vllm", "litellm"):
        assert catalog[pid]["free_tier"] is True, pid
        assert catalog[pid]["free_note"], pid
    for pid in ("openai", "anthropic", "deepseek", "mistral", "nebius", "zai", "fireworks", "xai"):
        assert catalog[pid]["free_tier"] is False, pid
    assert catalog["groq"]["default_model"] == "openai/gpt-oss-120b"
    assert "openai/gpt-oss-120b" in catalog["groq"]["models"]
    # Every entry (including pre-existing ones) carries the free metadata keys.
    for entry in catalog.values():
        assert "free_tier" in entry and "free_note" in entry


def test_local_free_llm_router_presets():
    items = _items()
    for pid in ("freellmapi", "openlapwing"):
        assert items[pid]["free_tier"] is True, pid
        assert items[pid]["testable"] is True, pid
        assert pid in connections._PROBES
    catalog = {entry["id"]: entry for entry in llm_providers.get_catalog()}
    assert catalog["freellmapi"]["base_url"] == "http://localhost:3001/v1"
    assert catalog["freellmapi"]["default_model"] == "auto"
    assert "fusion" in catalog["freellmapi"]["models"]
    assert catalog["openlapwing"]["base_url"] == "http://127.0.0.1:8399/v1"
    assert catalog["openlapwing"]["requires_key"] is False


def test_llm_client_detects_new_provider_keys(monkeypatch):
    for field in ALL_KEY_FIELDS:
        monkeypatch.setattr(llm_client.settings, field, "")
    monkeypatch.setattr(llm_client.settings, "LLM_PROVIDER", "")
    monkeypatch.setattr(llm_client.settings, "LLM_MODEL", "")
    monkeypatch.setattr(llm_client.settings, "LLM_BASE_URL", "")
    key_pool.reset()

    monkeypatch.setattr(llm_client.settings, "GOOGLE_API_KEY", "AIza-unit-test-key")
    assert llm_client.detect_provider() == "google"
    client = llm_client.LLMClient()
    assert client.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert client.model == "gemini-2.5-flash"

    monkeypatch.setattr(llm_client.settings, "GOOGLE_API_KEY", "")
    monkeypatch.setattr(llm_client.settings, "MISTRAL_API_KEY", "mistral-unit-key")
    assert llm_client.detect_provider() == "mistral"
    assert llm_client._PROVIDERS["groq"]["model"] == "openai/gpt-oss-120b"
    assert llm_client._PROVIDERS["cloudflare"]["key"] == "CLOUDFLARE_API_TOKEN"


class _FakeResp:
    def __init__(self, payload, status_code=200, text=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.content = b"x" if payload is not None else b""
        self.text = text if text is not None else str(payload)
        self.headers = headers or {}

    def json(self):
        return self._payload


class _FakeClient:
    queue: list = []
    calls: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None, params=None):
        _FakeClient.calls.append({"url": url, "headers": dict(headers or {})})
        return _FakeClient.queue.pop(0)


@pytest.fixture(autouse=True)
def _reset_key_pool():
    key_pool.reset()
    yield
    key_pool.reset()


def test_google_probe_uses_x_goog_api_key(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.queue = [_FakeResp({"models": [{"name": "a"}, {"name": "b"}]})]
    monkeypatch.setattr(connections.settings, "GOOGLE_API_KEY", "AIza-probe-key-1234")
    monkeypatch.setattr(connections.httpx, "AsyncClient", _FakeClient)

    ok, detail = asyncio.run(connections._probe("google"))
    assert ok is True
    assert "2 models visible" in detail
    assert _FakeClient.calls[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/models"
    assert _FakeClient.calls[0]["headers"] == {"x-goog-api-key": "AIza-probe-key-1234"}


def test_openrouter_probe_hits_key_endpoint_with_bearer(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.queue = [_FakeResp({"data": {"label": "sk-or-...abcd"}})]
    monkeypatch.setattr(connections.settings, "OPENROUTER_API_KEY", "sk-or-unit-1234")
    monkeypatch.setattr(connections.httpx, "AsyncClient", _FakeClient)

    ok, detail = asyncio.run(connections._probe("openrouter"))
    assert ok is True
    assert "Authenticated to OpenRouter" in detail
    assert _FakeClient.calls[0]["url"] == "https://openrouter.ai/api/v1/key"
    assert _FakeClient.calls[0]["headers"]["Authorization"] == "Bearer sk-or-unit-1234"


def test_cloudflare_probe_verifies_token_and_models(monkeypatch):
    _FakeClient.calls = []
    _FakeClient.queue = [
        _FakeResp({"success": True, "result": {"id": "tok", "status": "active"}}),
        _FakeResp({"success": True, "result": [{"id": "m1"}, {"id": "m2"}, {"id": "m3"}]}),
    ]
    monkeypatch.setattr(connections.settings, "CLOUDFLARE_API_TOKEN", "cf-unit-token-1234")
    monkeypatch.setattr(connections.settings, "CLOUDFLARE_ACCOUNT_ID", "acc_123-abc")
    monkeypatch.setattr(connections.httpx, "AsyncClient", _FakeClient)

    ok, detail = asyncio.run(connections._probe("cloudflare"))
    assert ok is True
    assert "3 Workers AI models visible" in detail
    assert [c["url"] for c in _FakeClient.calls] == [
        "https://api.cloudflare.com/client/v4/user/tokens/verify",
        "https://api.cloudflare.com/client/v4/accounts/acc_123-abc/ai/models/search",
    ]
    assert all(c["headers"]["Authorization"] == "Bearer cf-unit-token-1234" for c in _FakeClient.calls)

    # Invalid account IDs are rejected before any network call.
    _FakeClient.calls = []
    monkeypatch.setattr(connections.settings, "CLOUDFLARE_ACCOUNT_ID", "bad/id")
    ok, detail = asyncio.run(connections._probe("cloudflare"))
    assert ok is False
    assert "invalid format" in detail
    assert _FakeClient.calls == []


def test_generic_probes_include_new_endpoints(monkeypatch):
    expected = {
        "cerebras": "https://api.cerebras.ai/v1/models",
        "sambanova": "https://api.sambanova.ai/v1/models",
        "nvidia": "https://integrate.api.nvidia.com/v1/models",
        "huggingface": "https://router.huggingface.co/v1/models",
        "siliconflow": "https://api.siliconflow.com/v1/models",
        "nebius": "https://api.studio.nebius.com/v1/models",
        "zai": "https://api.z.ai/api/paas/v4/models",
        "dashscope": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models",
        "cohere": "https://api.cohere.ai/v1/models",
        "together": "https://api.together.xyz/v1/models",
        "mistral": "https://api.mistral.ai/v1/models",
    }
    for pid, url in expected.items():
        env = NEW_PROVIDERS[pid]
        for field in ALL_KEY_FIELDS:
            monkeypatch.setattr(connections.settings, field, "")
        monkeypatch.setattr(connections.settings, env, f"{pid}-unit-key-1234")
        _FakeClient.calls = []
        _FakeClient.queue = [_FakeResp({"data": [{"id": "x"}]})]
        monkeypatch.setattr(connections.httpx, "AsyncClient", _FakeClient)
        ok, detail = asyncio.run(connections._probe(pid))
        assert ok is True, (pid, detail)
        assert "1 models visible" in detail
        assert _FakeClient.calls[0]["url"] == url
        assert _FakeClient.calls[0]["headers"]["Authorization"] == f"Bearer {pid}-unit-key-1234"
        key_pool.reset()
