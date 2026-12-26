"""Directory-backed AI Agent Integrations catalog tests.

The large provider list is generated from a pinned models.dev snapshot. These
tests lock in the contract the UI relies on: hundreds of API-key-only presets,
valid endpoints, explicit flags for presets that need an account endpoint, and
no way for a saved key to leak back through the API.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.services.llm_providers import get_catalog, validate_base_url

REQUIRED_FIELDS = (
    "id", "label", "kind", "base_url", "default_model", "models", "auth_style",
    "auth_header", "auth_prefix", "requires_key", "docs", "note", "free_tier",
    "free_note", "group", "env", "manual_setup",
)


def test_catalog_has_large_directory_with_valid_contract():
    entries = get_catalog()
    ids = [entry["id"] for entry in entries]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 300
    by_id = {entry["id"]: entry for entry in entries}

    # Sample of the OpenCode-style directory the UI lists.
    for provider_id in (
        "custom", "openrouter", "anthropic", "tokenharbor", "opencode", "opencode-go",
        "github-copilot", "agentrouter", "sandbase", "zro", "302ai", "groq",
    ):
        assert provider_id in by_id, provider_id

    assert {"custom", "popular", "services", "local"} <= {entry["group"] for entry in entries}
    assert by_id["custom"]["group"] == "custom"
    assert by_id["custom"]["base_url"] == ""
    assert by_id["custom"]["manual_setup"] is False
    assert by_id["anthropic"]["kind"] == "anthropic"
    assert by_id["opencode"]["base_url"] == "https://opencode.ai/inference/openai/v1"
    assert by_id["github-copilot"]["base_url"] == "https://api.githubcopilot.com"
    assert by_id["zro"]["base_url"] == "https://zro.moonmath.ai/v1"
    assert by_id["ollama"]["group"] == "local"
    assert by_id["lmstudio"]["group"] == "local"
    assert by_id["lmstudio"]["models"] == []

    for entry in entries:
        for field in REQUIRED_FIELDS:
            assert field in entry, (entry.get("id"), field)
        assert entry["kind"] in ("openai_compatible", "anthropic"), entry["id"]
        assert entry["auth_style"] in ("bearer", "header", "query", "none"), entry["id"]
        assert len(entry["models"]) == len(set(entry["models"])), entry["id"]
        if entry["id"] == "custom":
            assert entry["default_model"] == "" and entry["models"] == []
        else:
            assert entry["default_model"], entry["id"]
            if entry["models"]:
                assert entry["default_model"] in entry["models"], entry["id"]
            assert validate_base_url(entry["base_url"], allow_private=True) == entry["base_url"]
        if entry["manual_setup"]:
            assert entry["note"], entry["id"]
            assert "example" in entry["base_url"] or "YOUR" in entry["base_url"], entry["id"]

    manual = {entry["id"] for entry in entries if entry["manual_setup"]}
    assert {"amazon-bedrock", "google-vertex", "databricks", "snowflake-cortex"} <= manual

    # Curated presets keep reviewed free-tier metadata and get fresh models.
    assert by_id["groq"]["default_model"] == "openai/gpt-oss-120b"
    assert by_id["tokenharbor"]["default_model"] == "deepseek-v4.1-flash:free"
    assert "claude-sonnet-5-6" in by_id["anthropic"]["models"]
    assert by_id["openrouter"]["free_tier"] is True


def _register(client: TestClient, username: str) -> dict:
    client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Secret12345"},
    )
    response = client.post("/api/auth/login", json={"username": username, "password": "Secret12345"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_directory_preset_connect_roundtrip_hides_key():
    with TestClient(app) as client:
        auth = _register(client, "directoryuser")
        catalog = {entry["id"]: entry for entry in get_catalog()}
        entry = catalog["zro"]
        secret = "zro-unit-secret-key-ABCD1234"
        payload = {
            "label": entry["label"],
            "name": entry["id"],
            "kind": entry["kind"],
            "base_url": entry["base_url"],
            "model": entry["default_model"],
            "auth_style": entry["auth_style"],
            "auth_header": entry["auth_header"],
            "auth_prefix": entry["auth_prefix"],
            "api_key": secret,
            "enabled": True,
        }
        created = client.post("/api/llm/providers", headers=auth, json=payload)
        assert created.status_code == 201, created.text
        body = created.json()
        assert secret not in created.text
        assert "api_key" not in body
        assert body["name"] == "zro"
        assert body["key_hint"] == "1234"
        assert body["has_key"] is True

        listing = client.get("/api/llm/providers", headers=auth)
        assert listing.status_code == 200
        assert secret not in listing.text
        assert "zro-unit-secret" not in listing.text
        assert listing.json()["providers"][0]["key_hint"] == "1234"

        # The catalog itself never contains credentials and is auth-protected.
        assert client.get("/api/llm/catalog").status_code in (401, 403)
        catalog_response = client.get("/api/llm/catalog", headers=auth)
        assert catalog_response.status_code == 200
        assert secret not in catalog_response.text
        assert len(catalog_response.json()["providers"]) >= 300


def test_custom_anthropic_compatible_provider_roundtrip_hides_key():
    """Custom option covers Claude Code-compatible Anthropic relays."""
    with TestClient(app) as client:
        auth = _register(client, "customrelayuser")
        secret = "sk-ant-custom-relay-secret-WXYZ9876"
        created = client.post(
            "/api/llm/providers",
            headers=auth,
            json={
                "label": "Claude Code relay",
                "name": "claude-code-relay",
                "kind": "anthropic",
                "base_url": "https://relay.example.com",
                "model": "claude-sonnet-5-5",
                "auth_style": "header",
                "auth_header": "x-api-key",
                "auth_prefix": "",
                "api_key": secret,
                "enabled": True,
                "is_default": True,
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["kind"] == "anthropic"
        assert body["key_hint"] == "9876"
        assert secret not in created.text
        assert client.get("/api/llm/providers", headers=auth).text.count(secret) == 0
