import json

import pytest

from app.services import llm_client as mod


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """Resolve provider hostnames to a public IP so tests never touch real DNS."""

    async def fake_resolve(host, port):
        return ["93.184.216.34"]

    monkeypatch.setattr(mod, "_resolve_host_ips", fake_resolve)


class Resp:
    def __init__(self, data, status=200):
        self.status_code = status
        self._data = data
        self.text = json.dumps(data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")


class CM:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None):
        CM.last = {"url": url, "headers": headers, "json": json}
        return self.resp


def test_parse_json():
    assert mod._parse_json('{"a": 1}') == {"a": 1}
    assert mod._parse_json('noise {"b": 2} tail') == {"b": 2}
    assert "raw" in mod._parse_json("not json")


def test_provider_detection_defaults_to_ollama(monkeypatch):
    # Hermetic: ignore any real keys/provider that may exist in the operator's
    # local backend/.env so the test suite behaves the same on every install.
    monkeypatch.setattr(mod.settings, "LLM_PROVIDER", "")
    for field in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DEEPSEEK_API_KEY",
        "GROQ_API_KEY",
        "TOKEN_HARBOR_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "CEREBRAS_API_KEY",
        "SAMBANOVA_API_KEY",
        "NVIDIA_API_KEY",
        "CLOUDFLARE_API_TOKEN",
        "HF_TOKEN",
        "SILICONFLOW_API_KEY",
        "NEBIUS_API_KEY",
        "ZAI_API_KEY",
        "DASHSCOPE_API_KEY",
        "COHERE_API_KEY",
        "TOGETHER_API_KEY",
        "MISTRAL_API_KEY",
    ):
        monkeypatch.setattr(mod.settings, field, "")
    assert mod.detect_provider() == "ollama"


def test_token_harbor_detection_and_client_defaults(monkeypatch):
    monkeypatch.setattr(mod.settings, "LLM_PROVIDER", "")
    monkeypatch.setattr(mod.settings, "LLM_MODEL", "")
    monkeypatch.setattr(mod.settings, "LLM_BASE_URL", "")
    for field in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY",
        "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "SAMBANOVA_API_KEY",
        "NVIDIA_API_KEY", "CLOUDFLARE_API_TOKEN", "HF_TOKEN", "SILICONFLOW_API_KEY",
        "NEBIUS_API_KEY", "ZAI_API_KEY", "DASHSCOPE_API_KEY", "COHERE_API_KEY",
        "TOGETHER_API_KEY", "MISTRAL_API_KEY",
    ):
        monkeypatch.setattr(mod.settings, field, "")
    monkeypatch.setattr(mod.settings, "TOKEN_HARBOR_API_KEY", "thk_live_unit_test_key_1234567890")

    assert mod.detect_provider() == "tokenharbor"
    client = mod.LLMClient("tokenharbor")
    try:
        assert client.provider == "tokenharbor"
        assert client.kind == "openai_compatible"
        assert client.base_url == "https://tokenharbor.ai/v1"
        assert client.model == "deepseek-v4.1-flash:free"
        assert client.available is True
        assert client._chat_url() == "https://tokenharbor.ai/v1/chat/completions"
        assert client._models_url() == "https://tokenharbor.ai/v1/models"
        assert client._auth_headers()["Authorization"] == "Bearer thk_live_unit_test_key_1234567890"
    finally:
        from app.services import key_pool

        key_pool.reset()


def test_availability(monkeypatch):
    monkeypatch.setattr(mod.settings, "OPENAI_API_KEY", "")
    assert mod.LLMClient("openai").available is False
    assert mod.LLMClient("ollama").available is True


@pytest.mark.asyncio
async def test_chat_openai_and_analyze(monkeypatch):
    resp = Resp({"choices": [{"message": {"content": '{"action":"BUY","confidence":0.7,"rationale":"x"}'}}], "usage": {"total_tokens": 10}})
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda *a, **k: CM(resp))
    client = mod.LLMClient(provider="openai")
    client.api_key = "k"
    client.base_url = "https://api.openai.com/v1"
    client.model = "gpt-4o-mini"

    out = await client.chat([{"role": "user", "content": "hi"}])
    assert out["provider"] == "openai"
    assert CM.last["url"].endswith("/chat/completions")
    assert CM.last["headers"]["Authorization"] == "Bearer k"

    ans = await client.analyze_symbol("AAPL", {"action": "BUY", "score": 0.4})
    assert ans["parsed"]["action"] == "BUY"
    assert ans["parsed"]["confidence"] == 0.7