"""AI provider registry tests.

Covers CRUD, credential encryption at rest, response masking, validation/SSRF
rules, connection tests and model discovery against a fake HTTP transport,
default-provider transitions, per-user ownership isolation, the /analyze
endpoint, the opt-in agent LLM review, and the env-key fallback.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import llm_client as llm_mod
from app.services.llm_providers import (
    get_catalog,
    safe_error,
    validate_auth_fields,
    validate_base_url,
    validate_headers,
)
from app.services.provider_secrets import (
    SecretDecryptError,
    decrypt_secret,
    encrypt_secret,
    secret_hint,
)
from app.utils.security import mask_secret

TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"

SECRET_IN_PAYLOAD = "sk-test-verysecretvalueWXYZ"


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """Resolve every provider hostname to a public IP (no real DNS in tests)."""

    async def fake_resolve(host, port):
        return ["93.184.216.34"]

    monkeypatch.setattr(llm_mod, "_resolve_host_ips", fake_resolve)


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _register(client: TestClient, username: str) -> dict:
    client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Secret12345"},
    )
    resp = client.post("/api/auth/login", json={"username": username, "password": "Secret12345"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="module")
def auth(client):
    return _register(client, "llmuser")


class FakeResponse:
    def __init__(self, data, status: int = 200):
        self.status_code = status
        self._data = data
        self.text = data if isinstance(data, str) else json.dumps(data)
        self.request = httpx.Request("POST", "http://fake.test")

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=self.request, response=self
            )


class FakeAsyncClient:
    """Stand-in for ``httpx.AsyncClient`` used by LLMClient."""

    queue: list[FakeResponse] = []
    calls: list[dict] = []

    def __init__(self, *args, **kwargs):
        self.options = {"args": args, **kwargs}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def _respond(self, method: str, url: str, kwargs: dict) -> FakeResponse:
        FakeAsyncClient.calls.append({"method": method, "url": url, **kwargs})
        if FakeAsyncClient.queue:
            return FakeAsyncClient.queue.pop(0)
        if method == "GET":
            return FakeResponse({"data": [{"id": "zeta"}, {"id": "alpha"}, {"id": "alpha"}]})
        return FakeResponse(
            {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 3}}
        )

    async def post(self, url, **kwargs):
        return self._respond("POST", url, kwargs)

    async def get(self, url, **kwargs):
        return self._respond("GET", url, kwargs)


@pytest.fixture
def fake_http(monkeypatch):
    FakeAsyncClient.queue = []
    FakeAsyncClient.calls = []
    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", FakeAsyncClient)
    return FakeAsyncClient


def _payload(**overrides) -> dict:
    payload = {
        "label": "Test Gateway",
        "name": "test-gateway",
        "kind": "openai_compatible",
        "base_url": "https://llm.example.com/v1/",
        "model": "test-model",
        "auth_style": "bearer",
        "api_key": SECRET_IN_PAYLOAD,
        "extra_headers": {"X-Title": "OmniTrader"},
    }
    payload.update(overrides)
    return payload


def _create(client: TestClient, headers: dict, **overrides) -> dict:
    resp = client.post("/api/llm/providers", json=_payload(**overrides), headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _find(client: TestClient, headers: dict, name: str) -> dict | None:
    rows = client.get("/api/llm/providers", headers=headers).json()["providers"]
    return next((row for row in rows if row["name"] == name), None)


def _delete(client: TestClient, headers: dict, provider_id: str) -> None:
    resp = client.delete(f"/api/llm/providers/{provider_id}", headers=headers)
    assert resp.status_code == 200, resp.text


# --------------------------------------------------------------------------- #
# Unit tests: catalog, validation, redaction, encryption
# --------------------------------------------------------------------------- #
def test_catalog_has_custom_and_both_protocols():
    catalog = {entry["id"]: entry for entry in get_catalog()}
    assert "custom" in catalog
    assert catalog["custom"]["kind"] == "openai_compatible"
    assert catalog["custom"]["base_url"] == ""
    assert catalog["anthropic"]["kind"] == "anthropic"
    assert catalog["ollama"]["auth_style"] == "none"
    assert catalog["ollama"]["requires_key"] is False
    assert catalog["tokenharbor"]["kind"] == "openai_compatible"
    assert catalog["tokenharbor"]["base_url"] == "https://tokenharbor.ai/v1"
    assert catalog["tokenharbor"]["default_model"] == "deepseek-v4.1-flash:free"
    assert catalog["tokenharbor"]["requires_key"] is True
    assert len(catalog) >= 21
    # Returned entries are copies: mutating them must not corrupt the catalog.
    catalog["openai"]["models"].append("injected")
    fresh = {entry["id"]: entry for entry in get_catalog()}
    assert "injected" not in fresh["openai"]["models"]


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com/v1",
        "ftp://example.com/v1",
        "file:///etc/passwd",
        "https://user:pass@example.com/v1",
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://[fe80::1]/v1",
        "https://example.com/v1#frag",
        "https://example.com/v1 with space",
        "http://example.com:99999/v1",
    ],
)
def test_validate_base_url_rejects(url):
    with pytest.raises(ValueError):
        validate_base_url(url)


def test_validate_base_url_accepts_public_and_loopback():
    assert validate_base_url("https://api.example.com/v1/") == "https://api.example.com/v1"
    assert validate_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"
    assert validate_base_url("http://127.0.0.1:1234/v1") == "http://127.0.0.1:1234/v1"
    assert validate_base_url("https://example.com") == "https://example.com"


def test_private_endpoints_can_be_disabled_by_configuration(monkeypatch):
    from app.config import get_settings

    # get_settings() is cached, so flip the live settings object (restored by
    # monkeypatch afterwards) rather than relying on a fresh env read.
    monkeypatch.setattr(get_settings(), "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    with pytest.raises(ValueError):
        validate_base_url("http://localhost:11434/v1")
    with pytest.raises(ValueError):
        validate_base_url("http://192.168.1.10:8000/v1")
    assert validate_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"


def test_validate_headers():
    assert validate_headers({"X-Title": "OmniTrader"}) == {"X-Title": "OmniTrader"}
    assert validate_headers({}) == {}
    assert validate_headers(None) == {}
    with pytest.raises(ValueError):
        validate_headers({"Host": "evil.example"})
    with pytest.raises(ValueError):
        validate_headers({"Content-Length": "10"})
    with pytest.raises(ValueError):
        validate_headers({"X-Bad": "a\r\nInjected: 1"})
    with pytest.raises(ValueError):
        validate_headers({"bad header": "value"})
    with pytest.raises(ValueError):
        validate_headers({"X-Num": 5})
    with pytest.raises(ValueError):
        validate_headers("not-a-dict")
    with pytest.raises(ValueError):
        validate_headers({f"X-H{i}": "v" for i in range(21)})


def test_validate_auth_fields():
    assert validate_auth_fields("bearer", "", "") == ("", "")
    assert validate_auth_fields("none", "", "") == ("", "")
    assert validate_auth_fields("header", " x-api-key ", "") == ("x-api-key", "")
    assert validate_auth_fields("query", "key", "") == ("key", "")
    with pytest.raises(ValueError):
        validate_auth_fields("header", "", "")
    with pytest.raises(ValueError):
        validate_auth_fields("query", "", "")
    with pytest.raises(ValueError):
        validate_auth_fields("header", "bad header", "")
    with pytest.raises(ValueError):
        validate_auth_fields("header", "Host", "")
    with pytest.raises(ValueError):
        validate_auth_fields("bearer", "", "Bearer\r\nX-Injected: 1")
    with pytest.raises(ValueError):
        validate_auth_fields("bearer", "", "x" * 33)


def test_mask_secret_fully_redacts():
    masked = mask_secret("failed with sk-abcdefgh12345678 and Bearer abc.def")
    assert "abcdefgh12345678" not in masked
    assert "abc.def" not in masked
    assert masked == "failed with ***REDACTED*** and Bearer ***REDACTED***"
    assert mask_secret("token=pmxt_live_ABCdef123456") == "token=***REDACTED***"
    assert mask_secret("token=thk_live_ABCdef123456") == "token=***REDACTED***"
    assert "thk_live_ABCdef123456" not in mask_secret("auth failed for thk_live_ABCdef123456")
    assert mask_secret("Authorization: Bearer eyJhbGciOi.payload.sig") == "Authorization: Bearer ***REDACTED***"
    assert "PKABCDEF123456" not in mask_secret("APCA-API-KEY-ID: PKABCDEF123456")
    assert mask_secret("nothing to redact") == "nothing to redact"
    assert mask_secret("") == ""


def test_safe_error_redacts_configured_key_and_patterns():
    key = "totally-opaque-token-987654"
    message = safe_error(RuntimeError(f"upstream rejected {key}; leak sk-abcdefgh12345678"), key)
    assert key not in message
    assert "abcdefgh12345678" not in message
    assert "***" in message
    # Whitespace is collapsed and the message is bounded.
    long_message = safe_error(RuntimeError("x" * 1000), None)
    assert len(long_message) <= 300


def test_encrypt_decrypt_roundtrip():
    token = encrypt_secret("my-secret-key-value")
    assert token.startswith("v1:")
    assert "my-secret-key-value" not in token
    assert decrypt_secret(token) == "my-secret-key-value"
    assert encrypt_secret("") == ""
    assert decrypt_secret("") == ""
    # Different plaintexts produce different ciphertexts (random IV).
    assert encrypt_secret("same") != encrypt_secret("same")
    with pytest.raises(SecretDecryptError):
        decrypt_secret("plain-text-not-encrypted")
    with pytest.raises(SecretDecryptError):
        decrypt_secret("v1:not-a-valid-token")


def test_secret_hint():
    assert secret_hint("sk-1234567890WXYZ") == "WXYZ"
    assert secret_hint("short") == ""
    assert secret_hint("") == ""
    assert secret_hint(None) == ""


# --------------------------------------------------------------------------- #
# API tests: auth, CRUD, encryption at rest, masking
# --------------------------------------------------------------------------- #
def test_provider_endpoints_require_auth(client):
    assert client.get("/api/llm/providers").status_code in (401, 403)
    assert client.post("/api/llm/providers", json=_payload()).status_code in (401, 403)
    assert client.get("/api/llm/catalog").status_code in (401, 403)


def test_create_and_list_never_leak_secret(client, auth):
    created = _create(client, auth, name="gw-crud", label="CRUD Gateway", is_default=False)
    assert created["name"] == "gw-crud"
    assert created["label"] == "CRUD Gateway"
    assert created["kind"] == "openai_compatible"
    assert created["base_url"] == "https://llm.example.com/v1"  # trailing slash stripped
    assert created["model"] == "test-model"
    assert created["auth_style"] == "bearer"
    assert created["key_hint"] == "WXYZ"
    assert created["has_key"] is True
    assert created["has_headers"] is True
    assert created["credentials_error"] is False
    assert "api_key" not in created
    assert "extra_headers" not in created

    listing = client.get("/api/llm/providers", headers=auth)
    assert listing.status_code == 200
    assert SECRET_IN_PAYLOAD not in listing.text
    assert created["id"] in listing.text

    catalog = client.get("/api/llm/catalog", headers=auth)
    assert catalog.status_code == 200
    ids = [entry["id"] for entry in catalog.json()["providers"]]
    assert "custom" in ids and "anthropic" in ids


def test_key_encrypted_at_rest(client, auth):
    created = _create(client, auth, name="gw-enc", label="Encrypted", api_key="sk-test-encryptedvalue1234")
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        row = conn.execute(
            "SELECT api_key_enc, headers_enc, key_hint FROM llm_providers WHERE id = ?",
            (created["id"],),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    api_key_enc, headers_enc, key_hint = row
    assert api_key_enc.startswith("v1:")
    assert "sk-test-encryptedvalue1234" not in api_key_enc
    assert decrypt_secret(api_key_enc) == "sk-test-encryptedvalue1234"
    assert headers_enc.startswith("v1:")
    assert "OmniTrader" not in headers_enc
    assert json.loads(decrypt_secret(headers_enc)) == {"X-Title": "OmniTrader"}
    assert key_hint == "1234"


def test_duplicate_name_rejected(client, auth):
    _create(client, auth, name="gw-dup", label="Dup One")
    resp = client.post("/api/llm/providers", json=_payload(name="gw-dup", label="Dup Two"), headers=auth)
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"]


def test_create_validation_errors(client, auth):
    cases = [
        {"name": "Bad Name"},  # spaces/uppercase not allowed in the slug
        {"name": "x"},  # too short
        {"base_url": "http://169.254.169.254/latest"},
        {"base_url": "https://user:pass@example.com/v1"},
        {"kind": "grpc"},
        {"auth_style": "magic"},
        {"auth_style": "header", "auth_header": ""},
        {"extra_headers": {"Host": "evil"}},
        {"model": ""},
    ]
    for overrides in cases:
        overrides.setdefault("name", "gw-invalid")
        payload = _payload(**overrides)
        resp = client.post("/api/llm/providers", json=payload, headers=auth)
        assert resp.status_code == 422, f"{overrides} -> {resp.status_code} {resp.text}"
    assert _find(client, auth, "gw-invalid") is None


def test_patch_updates_fields_and_keeps_key(client, auth):
    created = _create(client, auth, name="gw-patch", label="Patch Me", api_key="sk-test-patchkeyvalueABCD")

    patched = client.patch(
        f"/api/llm/providers/{created['id']}",
        headers=auth,
        json={
            "label": "Patched",
            "model": "patched-model",
            "base_url": "https://api.other.example/v1/",
            "auth_style": "header",
            "auth_header": "x-api-key",
            "auth_prefix": "",
            "extra_headers": {"X-Org": "acme"},
        },
    )
    assert patched.status_code == 200, patched.text
    data = patched.json()
    assert data["label"] == "Patched"
    assert data["model"] == "patched-model"
    assert data["base_url"] == "https://api.other.example/v1"
    assert data["auth_style"] == "header"
    assert data["auth_header"] == "x-api-key"
    assert data["has_key"] is True
    assert data["key_hint"] == "ABCD"
    assert "sk-test-patchkeyvalueABCD" not in patched.text

    # Label-only PATCH must not clear the stored key or headers.
    label_only = client.patch(
        f"/api/llm/providers/{created['id']}", headers=auth, json={"label": "Patched Again"}
    )
    assert label_only.status_code == 200
    assert label_only.json()["has_key"] is True
    assert label_only.json()["has_headers"] is True
    assert label_only.json()["key_hint"] == "ABCD"
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        stored = conn.execute(
            "SELECT api_key_enc FROM llm_providers WHERE id = ?", (created["id"],)
        ).fetchone()
    finally:
        conn.close()
    assert decrypt_secret(stored[0]) == "sk-test-patchkeyvalueABCD"

    # Replacing the key updates the hint and resets the test state.
    replaced = client.patch(
        f"/api/llm/providers/{created['id']}", headers=auth, json={"api_key": "sk-test-newkeyvalue9999"}
    )
    assert replaced.status_code == 200
    assert replaced.json()["key_hint"] == "9999"
    assert replaced.json()["last_test_ok"] is None


def test_patch_validation_does_not_partially_persist(client, auth):
    created = _create(client, auth, name="gw-badpatch", label="Bad Patch")
    r = client.patch(
        f"/api/llm/providers/{created['id']}",
        headers=auth,
        json={"base_url": "http://169.254.169.254/x"},
    )
    assert r.status_code == 422
    r = client.patch(
        f"/api/llm/providers/{created['id']}",
        headers=auth,
        json={"auth_style": "header", "auth_header": ""},
    )
    assert r.status_code == 422
    row = _find(client, auth, "gw-badpatch")
    assert row["base_url"] == "https://llm.example.com/v1"
    assert row["auth_style"] == "bearer"


def test_patch_unknown_provider_404(client, auth):
    resp = client.patch("/api/llm/providers/00000000-0000-0000-0000-000000000000", headers=auth, json={"label": "x"})
    assert resp.status_code == 404


def test_default_provider_lifecycle(client, auth):
    first = _create(client, auth, name="gw-def-a", label="Default A", is_default=True)
    second = _create(client, auth, name="gw-def-b", label="Default B")
    try:
        rows = {r["name"]: r for r in client.get("/api/llm/providers", headers=auth).json()["providers"]}
        assert rows["gw-def-a"]["is_default"] is True
        assert rows["gw-def-b"]["is_default"] is False
        assert sum(1 for r in rows.values() if r["is_default"]) == 1

        switched = client.post(f"/api/llm/providers/{second['id']}/default", headers=auth)
        assert switched.status_code == 200
        assert switched.json()["is_default"] is True
        assert switched.json()["enabled"] is True
        rows = {r["name"]: r for r in client.get("/api/llm/providers", headers=auth).json()["providers"]}
        assert rows["gw-def-a"]["is_default"] is False
        assert rows["gw-def-b"]["is_default"] is True
        assert sum(1 for r in rows.values() if r["is_default"]) == 1

        # Disabling the default clears the flag and promotes another enabled row.
        disabled = client.patch(
            f"/api/llm/providers/{second['id']}", headers=auth, json={"enabled": False}
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert disabled.json()["is_default"] is False
        rows = client.get("/api/llm/providers", headers=auth).json()["providers"]
        defaults = [r for r in rows if r["is_default"]]
        assert len(defaults) == 1
        assert defaults[0]["enabled"] is True
        assert defaults[0]["name"] != "gw-def-b"

        # Deleting the current default promotes another enabled provider.
        deleted_id = defaults[0]["id"]
        _delete(client, auth, deleted_id)
        rows = client.get("/api/llm/providers", headers=auth).json()["providers"]
        assert all(r["id"] != deleted_id for r in rows)
        enabled = [r for r in rows if r["enabled"]]
        defaults = [r for r in rows if r["is_default"]]
        assert len(defaults) == (1 if enabled else 0)
        if enabled:
            assert defaults[0]["enabled"] is True
    finally:
        for row in (first, second):
            if _find(client, auth, row["name"]):
                _delete(client, auth, row["id"])


def test_ownership_isolation(client, auth):
    owner = _create(client, auth, name="gw-private", label="Private Provider")
    other = _register(client, "llmintruder")

    assert client.get("/api/llm/providers", headers=other).json()["providers"] == []
    assert client.patch(f"/api/llm/providers/{owner['id']}", headers=other, json={"label": "hijacked"}).status_code == 404
    assert client.post(f"/api/llm/providers/{owner['id']}/test", headers=other).status_code == 404
    assert client.get(f"/api/llm/providers/{owner['id']}/models", headers=other).status_code == 404
    assert client.post(f"/api/llm/providers/{owner['id']}/default", headers=other).status_code == 404
    assert client.delete(f"/api/llm/providers/{owner['id']}", headers=other).status_code == 404
    assert client.post(
        "/api/llm/analyze", headers=other, json={"symbol": "AAPL", "provider": "gw-private"}
    ).status_code == 404
    assert client.post(
        "/api/llm/test",
        headers=other,
        json=_payload(name="steal", label="Steal", provider_id=owner["id"], api_key=None),
    ).status_code == 404

    assert _find(client, auth, "gw-private")["label"] == "Private Provider"


# --------------------------------------------------------------------------- #
# API tests: connection test, models, auth styles, ad-hoc test/probe
# --------------------------------------------------------------------------- #
def test_provider_test_success_and_request_shape(client, auth, fake_http):
    key = "sk-test-okvalue123456789"
    created = _create(client, auth, name="gw-testok", label="Test OK", api_key=key)
    resp = client.post(f"/api/llm/providers/{created['id']}/test", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["provider"] == "gw-testok"
    assert body["model"] == "test-model"
    assert body["text"] == "OK"
    assert body["latency_ms"] >= 0

    call = fake_http.calls[-1]
    assert call["method"] == "POST"
    assert call["url"] == "https://llm.example.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == f"Bearer {key}"
    assert call["headers"]["X-Title"] == "OmniTrader"
    assert call["json"]["model"] == "test-model"
    assert "params" not in call

    row = _find(client, auth, "gw-testok")
    assert row["last_test_ok"] is True
    assert row["last_test_error"] is None
    assert row["last_tested_at"] is not None
    assert key not in json.dumps(row)


def test_provider_test_failure_records_sanitized_error(client, auth, fake_http):
    key = "sk-test-secretfailure9876"
    created = _create(client, auth, name="gw-testfail", label="Test Fail", api_key=key)
    fake_http.queue = [FakeResponse({"error": f"invalid api key {key}"}, status=401)]
    resp = client.post(f"/api/llm/providers/{created['id']}/test", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "401" in body["error"]
    assert "secretfailure9876" not in body["error"]

    row = _find(client, auth, "gw-testfail")
    assert row["last_test_ok"] is False
    assert row["last_test_error"] and "secretfailure9876" not in row["last_test_error"]


def test_provider_models_sorted_and_deduped(client, auth, fake_http):
    created = _create(client, auth, name="gw-models", label="Models")
    resp = client.get(f"/api/llm/providers/{created['id']}/models", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["models"] == ["alpha", "zeta"]
    assert body["count"] == 2
    call = fake_http.calls[-1]
    assert call["method"] == "GET"
    assert call["url"] == "https://llm.example.com/v1/models"


def test_anthropic_protocol_request_shape(client, auth, fake_http):
    created = _create(
        client,
        auth,
        name="gw-anthropic",
        label="Anthropic Native",
        kind="anthropic",
        base_url="https://api.anthropic.example/v1",
        model="claude-test",
        auth_style="header",
        auth_header="x-api-key",
        auth_prefix="",
        api_key="sk-ant-test-1234567890",
    )
    fake_http.queue = [FakeResponse({"content": [{"type": "text", "text": "OK"}], "usage": {"input_tokens": 3}})]
    resp = client.post(f"/api/llm/providers/{created['id']}/test", headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    call = fake_http.calls[-1]
    assert call["url"] == "https://api.anthropic.example/v1/messages"
    assert call["headers"]["x-api-key"] == "sk-ant-test-1234567890"
    assert "Authorization" not in call["headers"]
    assert call["headers"]["anthropic-version"] == "2023-06-01"
    assert call["json"]["model"] == "claude-test"


def test_query_auth_style_sends_key_in_params(client, auth, fake_http):
    created = _create(
        client,
        auth,
        name="gw-query",
        label="Query Auth",
        auth_style="query",
        auth_header="key",
        api_key="query-secret-123456",
    )
    resp = client.post(f"/api/llm/providers/{created['id']}/test", headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    call = fake_http.calls[-1]
    assert call["params"] == {"key": "query-secret-123456"}
    assert "Authorization" not in call["headers"]


def test_adhoc_test_and_probe(client, auth, fake_http):
    payload = _payload(name="adhoc", label="Adhoc Draft", base_url="https://adhoc.example/v1")

    resp = client.post("/api/llm/test", json=payload, headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    call = fake_http.calls[-1]
    assert call["url"] == "https://adhoc.example/v1/chat/completions"
    assert call["headers"]["Authorization"] == f"Bearer {SECRET_IN_PAYLOAD}"

    resp = client.post("/api/llm/probe", json=payload, headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["models"] == ["alpha", "zeta"]
    assert resp.json()["count"] == 2

    # Missing key for a keyed auth style is a clean 422 (not a 500).
    no_key = dict(payload)
    no_key.pop("api_key")
    assert client.post("/api/llm/test", json=no_key, headers=auth).status_code == 422

    # Invalid base URL, headers and auth fields are 422.
    assert client.post(
        "/api/llm/test", json={**payload, "base_url": "http://169.254.169.254/x"}, headers=auth
    ).status_code == 422
    assert client.post(
        "/api/llm/test", json={**payload, "extra_headers": {"Host": "x"}}, headers=auth
    ).status_code == 422
    assert client.post(
        "/api/llm/test", json={**payload, "auth_style": "header", "auth_header": ""}, headers=auth
    ).status_code == 422


def test_adhoc_reuses_stored_key_when_editing(client, auth, fake_http):
    stored = _create(client, auth, name="gw-reuse", label="Reuse", api_key="sk-test-reusekeyvalue7777")
    payload = _payload(name="reuse", label="Reuse Draft", api_key=None, provider_id=stored["id"])
    resp = client.post("/api/llm/test", json=payload, headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    call = fake_http.calls[-1]
    assert call["headers"]["Authorization"] == "Bearer sk-test-reusekeyvalue7777"


def test_corrupted_ciphertext_reports_cleanly(client, auth, fake_http):
    created = _create(client, auth, name="gw-corrupt", label="Corrupt")
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        conn.execute(
            "UPDATE llm_providers SET api_key_enc = ? WHERE id = ?",
            ("v1:not-a-real-token", created["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    row = _find(client, auth, "gw-corrupt")
    assert row["credentials_error"] is True
    resp = client.post(f"/api/llm/providers/{created['id']}/test", headers=auth)
    assert resp.status_code == 409
    assert resp.json()["detail"].startswith("Stored credential cannot be decrypted")
    _delete(client, auth, created["id"])


# --------------------------------------------------------------------------- #
# API tests: analyze, status, capabilities, agent review, env fallback
# --------------------------------------------------------------------------- #
def test_analyze_uses_named_provider(client, auth, fake_http):
    _create(client, auth, name="gw-analyze", label="Analyze", model="analyze-model")
    fake_http.queue = [
        FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"action":"BUY","confidence":0.62,"horizon":"5d","key_risks":["x"],"rationale":"ok"}'
                        }
                    }
                ],
                "usage": {"total_tokens": 12},
            }
        )
    ]
    resp = client.post(
        "/api/llm/analyze", headers=auth, json={"symbol": "aapl", "provider": "gw-analyze"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["symbol"] == "AAPL"
    assert body["provider"] == "gw-analyze"
    assert body["model"] == "analyze-model"
    assert body["source"] == "gw-analyze"
    assert body["decision"]["action"] == "BUY"
    assert body["decision"]["confidence"] == 0.62
    assert "engine_signal" in body and "action" in body["engine_signal"]
    call = fake_http.calls[-1]
    assert call["url"] == "https://llm.example.com/v1/chat/completions"
    assert call["json"]["model"] == "analyze-model"


def test_analyze_unknown_provider_404(client, auth):
    resp = client.post(
        "/api/llm/analyze", headers=auth, json={"symbol": "AAPL", "provider": "does-not-exist"}
    )
    assert resp.status_code == 404


def test_analyze_error_is_redacted(client, auth, fake_http):
    _create(client, auth, name="gw-analyze-fail", label="Analyze Fail", api_key="sk-test-analyzeerr5555")
    fake_http.queue = [FakeResponse({"detail": "bad key sk-test-analyzeerr5555"}, status=403)]
    resp = client.post(
        "/api/llm/analyze", headers=auth, json={"symbol": "AAPL", "provider": "gw-analyze-fail"}
    )
    assert resp.status_code == 502
    assert "analyzeerr5555" not in resp.text


def test_analyze_defaults_to_default_provider_for_new_user(client, fake_http):
    headers = _register(client, "llmdefault")
    _create(headers=headers, client=client, name="only-provider", label="Only", model="default-model")
    resp = client.post("/api/llm/analyze", headers=headers, json={"symbol": "MSFT"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["provider"] == "only-provider"
    assert resp.json()["source"] == "only-provider"


def test_status_and_capabilities_report_saved_providers(client, auth):
    _create(client, auth, name="gw-status", label="Status", is_default=True)
    status = client.get("/api/llm/status", headers=auth)
    assert status.status_code == 200
    body = status.json()
    assert body["provider"] == "gw-status"
    assert body["model"] == "test-model"
    assert body["available"] is True
    assert body["source"] == "saved"
    assert any(p["name"] == "gw-status" and p["is_default"] for p in body["providers"])
    assert SECRET_IN_PAYLOAD not in status.text

    caps = client.get("/api/settings/capabilities", headers=auth).json()["llm_providers"]
    assert caps["default"] == "gw-status"
    assert caps["saved"] >= 1
    assert caps["any"] is True
    assert caps["allow_private_endpoints"] is True


def test_agent_signal_includes_llm_review(client, auth, fake_http):
    _create(client, auth, name="gw-agent", label="Agent LLM", model="agent-model")
    fake_http.queue = [
        FakeResponse(
            {
                "choices": [
                    {"message": {"content": '{"action":"HOLD","confidence":0.4,"rationale":"mixed"}'}}
                ]
            }
        )
    ]
    created = client.post(
        "/api/agents/create",
        headers=auth,
        json={
            "name": "llm-review-agent",
            "agent_type": "tradingagents",
            "config": {"use_llm": True, "llm_provider": "gw-agent", "model": "agent-model"},
        },
    )
    assert created.status_code in (200, 201), created.text
    agent_id = created.json()["id"]
    try:
        sig = client.post(f"/api/agents/{agent_id}/signal", headers=auth, json={"symbol": "AAPL"})
        assert sig.status_code == 200, sig.text
        review = sig.json()["signal"].get("llm_review")
        assert review is not None
        assert "error" not in review
        assert review["provider"] == "gw-agent"
        assert review["model"] == "agent-model"
        assert review["source"] == "gw-agent"
        assert review["decision"]["action"] == "HOLD"
        call = fake_http.calls[-1]
        assert call["json"]["model"] == "agent-model"
        assert call["url"] == "https://llm.example.com/v1/chat/completions"
    finally:
        client.delete(f"/api/agents/{agent_id}", headers=auth)


def test_agent_signal_survives_llm_failure(client, auth, fake_http):
    _create(client, auth, name="gw-agent-fail", label="Agent Fail", api_key="sk-test-agentfail8888")
    fake_http.queue = [FakeResponse({"error": "boom sk-test-agentfail8888"}, status=500)]
    created = client.post(
        "/api/agents/create",
        headers=auth,
        json={
            "name": "llm-fail-agent",
            "agent_type": "tradingagents",
            "config": {"use_llm": True, "llm_provider": "gw-agent-fail"},
        },
    )
    agent_id = created.json()["id"]
    try:
        sig = client.post(f"/api/agents/{agent_id}/signal", headers=auth, json={"symbol": "AAPL"})
        assert sig.status_code == 200, sig.text
        signal = sig.json()["signal"]
        assert signal["action"] in ("BUY", "SELL", "HOLD")
        review = signal["llm_review"]
        assert "error" in review
        assert "agentfail8888" not in json.dumps(review)
    finally:
        client.delete(f"/api/agents/{agent_id}", headers=auth)


def test_agent_signal_skips_llm_unless_enabled(client, auth, fake_http):
    created = client.post(
        "/api/agents/create",
        headers=auth,
        json={"name": "plain-agent", "agent_type": "tradingagents", "config": {}},
    )
    agent_id = created.json()["id"]
    fake_http.calls.clear()
    try:
        sig = client.post(f"/api/agents/{agent_id}/signal", headers=auth, json={"symbol": "AAPL"})
        assert sig.status_code == 200, sig.text
        assert "llm_review" not in sig.json()["signal"]
        assert fake_http.calls == []
    finally:
        client.delete(f"/api/agents/{agent_id}", headers=auth)


def test_env_fallback_when_no_saved_provider(client, monkeypatch):
    from app.routers import settings as settings_router

    headers = _register(client, "llmenv")
    monkeypatch.setattr(llm_mod.settings, "LLM_PROVIDER", "")
    monkeypatch.setattr(llm_mod.settings, "OPENAI_API_KEY", "sk-env-fallback-key-1234")
    monkeypatch.setattr(llm_mod.settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(llm_mod.settings, "DEEPSEEK_API_KEY", "")
    monkeypatch.setattr(llm_mod.settings, "GROQ_API_KEY", "")
    monkeypatch.setattr(llm_mod.settings, "TOKEN_HARBOR_API_KEY", "")
    monkeypatch.setattr(llm_mod.settings, "LLM_BASE_URL", "")
    monkeypatch.setattr(llm_mod.settings, "LLM_MODEL", "")

    status = client.get("/api/llm/status", headers=headers)
    assert status.status_code == 200
    body = status.json()
    assert body["source"] == "env"
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-4o-mini"
    assert body["available"] is True
    assert body["providers"] == []
    assert "sk-env-fallback-key-1234" not in status.text

    listing = client.get("/api/llm/providers", headers=headers).json()
    assert listing["providers"] == []
    assert listing["env"] == {"provider": "openai", "model": "gpt-4o-mini", "available": True}

    monkeypatch.setattr(settings_router.settings, "OPENAI_API_KEY", "sk-env-fallback-key-1234")
    caps = client.get("/api/settings/capabilities", headers=headers).json()["llm_providers"]
    assert caps["saved"] == 0
    assert caps["default"] is None
    assert caps["openai"] is True
    assert caps["tokenharbor"] is False
    assert caps["any"] is True


def test_token_harbor_env_fallback_and_capabilities(client, monkeypatch):
    from app.routers import settings as settings_router

    headers = _register(client, "llmtharbor")
    monkeypatch.setattr(llm_mod.settings, "LLM_PROVIDER", "")
    for field in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY"):
        monkeypatch.setattr(llm_mod.settings, field, "")
    fake_key = "thk_live_env_fallback_key_1234567890"
    monkeypatch.setattr(llm_mod.settings, "TOKEN_HARBOR_API_KEY", fake_key)
    monkeypatch.setattr(llm_mod.settings, "LLM_BASE_URL", "")
    monkeypatch.setattr(llm_mod.settings, "LLM_MODEL", "")

    status = client.get("/api/llm/status", headers=headers)
    assert status.status_code == 200
    body = status.json()
    assert body["source"] == "env"
    assert body["provider"] == "tokenharbor"
    assert body["model"] == "deepseek-v4.1-flash:free"
    assert body["available"] is True
    assert fake_key not in status.text

    caps = client.get("/api/settings/capabilities", headers=headers).json()["llm_providers"]
    assert settings_router.settings.TOKEN_HARBOR_API_KEY == fake_key
    assert caps["tokenharbor"] is True
    assert caps["any"] is True
    assert fake_key not in str(caps)
