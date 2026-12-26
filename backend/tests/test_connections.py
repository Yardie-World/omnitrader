import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import connections

TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post(
        "/api/auth/register",
        json={"username": "connections_tester", "email": "connections@example.com", "password": "Secret12345"},
    )
    # Credential management is a superuser-only surface; promote the test
    # account in the throwaway test database only (never a live database).
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        conn.execute("UPDATE users SET is_superuser = 1 WHERE username = ?", ("connections_tester",))
        conn.commit()
    finally:
        conn.close()
    resp = client.post("/api/auth/login", json={"username": "connections_tester", "password": "Secret12345"})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _item(payload, item_id):
    for group in payload["groups"]:
        for item in group["items"]:
            if item["id"] == item_id:
                return item
    raise AssertionError(f"{item_id} missing from catalog")


def test_catalog_is_masked_and_covers_all_groups(client, auth, monkeypatch):
    monkeypatch.setattr(connections.settings, "POLYGON_API_KEY", "polygon-secret-1234")
    resp = client.get("/api/settings/connections", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert {g["id"] for g in body["groups"]} == {"market_data", "ai_models", "brokers", "notifications"}
    assert body["env_file"].endswith(".env")
    polygon = _item(body, "polygon")
    assert polygon["configured"] is True
    assert polygon["testable"] is True
    field = polygon["fields"][0]
    assert field["masked"].endswith("1234")
    assert "polygon-secret" not in str(body)
    assert "unit" not in polygon


def test_save_writes_active_env_file_and_preserves_other_lines(client, auth, monkeypatch, tmp_path: Path):
    target = tmp_path / ".env"
    target.write_text("POLYGON_API_KEY=\nUNRELATED=keep-me\n", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY", "")

    resp = client.put(
        "/api/settings/connections",
        json={"values": {"POLYGON_API_KEY": "test-key-9876"}},
        headers=auth,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "POLYGON_API_KEY" in body["updated"]
    assert body["restart_required"] is False

    text = target.read_text(encoding="utf-8")
    assert "POLYGON_API_KEY=test-key-9876" in text
    assert "UNRELATED=keep-me" in text
    assert connections.settings.POLYGON_API_KEY == "test-key-9876"
    assert _item(client.get("/api/settings/connections", headers=auth).json(), "polygon")["configured"] is True


def test_clear_removes_value_but_keeps_key(client, auth, monkeypatch, tmp_path: Path):
    target = tmp_path / ".env"
    target.write_text("TIINGO_TOKEN=abc123\n", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "TIINGO_TOKEN", "abc123")
    monkeypatch.setenv("TIINGO_TOKEN", "abc123")

    resp = client.put(
        "/api/settings/connections",
        json={"values": {}, "clear": ["TIINGO_TOKEN"]},
        headers=auth,
    )
    assert resp.status_code == 200
    assert "TIINGO_TOKEN=" in target.read_text(encoding="utf-8")
    assert connections.settings.TIINGO_TOKEN == ""


def test_rejects_unknown_keys_and_control_characters(client, auth, monkeypatch, tmp_path: Path):
    target = tmp_path / ".env"
    target.write_text("", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)

    unknown = client.put(
        "/api/settings/connections",
        json={"values": {"SECRET_KEY": "hijack"}},
        headers=auth,
    )
    assert unknown.status_code == 400
    injection = client.put(
        "/api/settings/connections",
        json={"values": {"POLYGON_API_KEY": "abc\ndef"}},
        headers=auth,
    )
    assert injection.status_code == 400
    assert "POLYGON_API_KEY" not in target.read_text(encoding="utf-8")


def test_probe_requires_fields_and_reports_missing(client, auth, monkeypatch):
    monkeypatch.setattr(connections.settings, "OPENAI_API_KEY", "")
    resp = client.post("/api/settings/connections/openai/test", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Missing required field" in body["detail"]


def test_probe_rejects_unknown_and_untestable(client, auth):
    assert client.post("/api/settings/connections/nope/test", headers=auth).status_code == 404
    assert client.post("/api/settings/connections/polymarket/test", headers=auth).status_code == 400


def test_connections_require_auth(client):
    assert client.get("/api/settings/connections").status_code == 401


def test_connections_require_superuser(client):
    username = "connections_regular"
    client.post(
        "/api/auth/register",
        json={"username": username, "email": "regular_conn@example.com", "password": "Secret12345"},
    )
    token = client.post("/api/auth/login", json={"username": username, "password": "Secret12345"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/settings/connections", headers=headers).status_code == 403
    assert client.put(
        "/api/settings/connections",
        json={"values": {"POLYGON_API_KEY": "should-not-save"}},
        headers=headers,
    ).status_code == 403
    assert client.post("/api/settings/connections/twelvedata/test", headers=headers).status_code == 403


def test_catalog_includes_twelvedata_and_expected_totals(client, auth, monkeypatch):
    monkeypatch.setattr(connections.settings, "TWELVEDATA_API_KEY", "td-secret-9876")
    body = client.get("/api/settings/connections", headers=auth).json()
    items = [item for group in body["groups"] for item in group["items"]]
    fields = [field for item in items for field in item["fields"]]
    assert len(items) == 35
    assert len(fields) == 41
    market = next(g for g in body["groups"] if g["id"] == "market_data")
    assert {i["id"] for i in market["items"]} == {
        "polygon", "twelvedata", "tiingo", "alphavantage", "finnhub",
    }
    ai_models = next(g for g in body["groups"] if g["id"] == "ai_models")
    assert {i["id"] for i in ai_models["items"]} == {
        "openai", "anthropic", "deepseek", "groq", "tokenharbor",
        "google", "openrouter", "cerebras", "sambanova", "nvidia",
        "cloudflare", "huggingface", "siliconflow", "nebius", "zai",
        "dashscope", "cohere", "together", "mistral",
        "freellmapi", "openlapwing",
    }
    td = _item(body, "twelvedata")
    assert td["label"] == "Twelve Data"
    assert td["testable"] is True
    assert td["configured"] is True
    field = td["fields"][0]
    assert field["env"] == "TWELVEDATA_API_KEY"
    assert field["secret"] is True and field["required"] is True
    assert field["masked"].endswith("9876")
    assert "td-secret" not in str(body)
    assert "Massive" in _item(body, "polygon")["label"]
    th = _item(body, "tokenharbor")
    assert th["label"] == "Token Harbor"
    assert th["testable"] is True
    th_field = th["fields"][0]
    assert th_field["env"] == "TOKEN_HARBOR_API_KEY"
    assert th_field["secret"] is True and th_field["required"] is True
    assert th_field["multiple"] is True
    assert th_field["placeholder"] == "thk_live_…"


def test_token_harbor_probe_uses_bearer_models_endpoint(client, auth, monkeypatch):
    from app.services import key_pool

    calls = []

    class FakeResp:
        status_code = 200
        headers = {}
        content = b'{"data": []}'
        text = '{"data": []}'

        def json(self):
            return {"data": [{"id": "model-a"}, {"id": "model-b"}]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls.append({"url": url, "headers": dict(headers or {})})
            return FakeResp()

    fake_key = "thk_live_probe_key_1234567890"
    monkeypatch.setattr(connections.settings, "TOKEN_HARBOR_API_KEY", fake_key)
    monkeypatch.setattr(connections.httpx, "AsyncClient", FakeClient)
    key_pool.reset()

    resp = client.post("/api/settings/connections/tokenharbor/test", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert "2 models visible" in body["detail"]
    assert calls == [
        {
            "url": "https://tokenharbor.ai/v1/models",
            "headers": {"Authorization": f"Bearer {fake_key}"},
        }
    ]
    assert fake_key not in resp.text

    monkeypatch.setattr(connections.settings, "TOKEN_HARBOR_API_KEY", "")
    key_pool.reset()
    missing = client.post("/api/settings/connections/tokenharbor/test", headers=auth)
    assert missing.status_code == 200
    assert missing.json()["ok"] is False
    assert "Missing required field" in missing.json()["detail"]


def test_twelvedata_probe_reports_missing_and_mocked_success(client, auth, monkeypatch):
    monkeypatch.setattr(connections.settings, "TWELVEDATA_API_KEY", "")
    resp = client.post("/api/settings/connections/twelvedata/test", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "Missing required field" in body["detail"]

    from app.services import providers

    async def fake_bars(symbol, interval="1d", asset_class=None):
        assert symbol == "AAPL" and interval == "1d" and asset_class == "stock"
        return [{"date": "2024-01-02", "ts": 1704153600, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0}] * 3

    monkeypatch.setattr(connections.settings, "TWELVEDATA_API_KEY", "td-test-key")
    monkeypatch.setattr(providers, "twelvedata_ohlcv", fake_bars)
    resp = client.post("/api/settings/connections/twelvedata/test", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "3 AAPL daily bars" in body["detail"]

    async def no_bars(symbol, interval="1d", asset_class=None):
        return None

    monkeypatch.setattr(providers, "twelvedata_ohlcv", no_bars)
    resp = client.post("/api/settings/connections/twelvedata/test", headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "No bars returned" in body["detail"]


def test_twelvedata_save_hot_reloads_and_clear(client, auth, monkeypatch, tmp_path: Path):
    target = tmp_path / ".env"
    target.write_text("TWELVEDATA_API_KEY=\nUNRELATED=keep-me\n", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "TWELVEDATA_API_KEY", "")
    monkeypatch.setenv("TWELVEDATA_API_KEY", "")

    resp = client.put(
        "/api/settings/connections",
        json={"values": {"TWELVEDATA_API_KEY": "td-live-4321"}},
        headers=auth,
    )
    assert resp.status_code == 200
    assert "TWELVEDATA_API_KEY" in resp.json()["updated"]
    text = target.read_text(encoding="utf-8")
    assert "TWELVEDATA_API_KEY=td-live-4321" in text
    assert "UNRELATED=keep-me" in text
    assert connections.settings.TWELVEDATA_API_KEY == "td-live-4321"
    assert os.environ.get("TWELVEDATA_API_KEY") == "td-live-4321"
    assert _item(client.get("/api/settings/connections", headers=auth).json(), "twelvedata")["configured"] is True

    cleared = client.put(
        "/api/settings/connections",
        json={"values": {}, "clear": ["TWELVEDATA_API_KEY"]},
        headers=auth,
    )
    assert cleared.status_code == 200
    assert "TWELVEDATA_API_KEY=" in target.read_text(encoding="utf-8")
    assert connections.settings.TWELVEDATA_API_KEY == ""
    assert "TWELVEDATA_API_KEY" not in os.environ

def test_multi_key_save_lists_masked_slots(client, auth, monkeypatch, tmp_path: Path):
    from app.services import key_pool

    target = tmp_path / ".env"
    target.write_text("POLYGON_API_KEY=\n", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY_2", "")
    monkeypatch.setenv("POLYGON_API_KEY_3", "")

    resp = client.put(
        "/api/settings/connections",
        json={
            "values": {
                "POLYGON_API_KEY": "pool-key-one-1111",
                "POLYGON_API_KEY_2": "pool-key-two-2222",
                "POLYGON_API_KEY_3": "pool-key-three-3333",
            }
        },
        headers=auth,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert {"POLYGON_API_KEY", "POLYGON_API_KEY_2", "POLYGON_API_KEY_3"} <= set(body["updated"])

    field = _item(body, "polygon")["fields"][0]
    assert field["multiple"] is True
    assert field["configured"] is True
    assert field["key_count"] == 3
    assert [row["index"] for row in field["keys"]] == [1, 2, 3]
    assert [row["primary"] for row in field["keys"]] == [True, False, False]
    assert field["keys"][1]["masked"].endswith("2222")
    assert "pool-key-two" not in str(body)

    text = target.read_text(encoding="utf-8")
    assert "POLYGON_API_KEY=pool-key-one-1111" in text
    assert "POLYGON_API_KEY_2=pool-key-two-2222" in text
    assert "POLYGON_API_KEY_3=pool-key-three-3333" in text
    assert connections.settings.POLYGON_API_KEY == "pool-key-one-1111"
    assert os.environ.get("POLYGON_API_KEY_3") == "pool-key-three-3333"

    # Remove the middle slot: the last key is promoted into slot 2.
    removed = client.put(
        "/api/settings/connections",
        json={"values": {}, "clear": ["POLYGON_API_KEY_2"]},
        headers=auth,
    )
    assert removed.status_code == 200
    field = _item(removed.json(), "polygon")["fields"][0]
    assert field["key_count"] == 2
    assert [row["index"] for row in field["keys"]] == [1, 2]
    assert field["keys"][1]["masked"].endswith("3333")
    text = target.read_text(encoding="utf-8")
    assert "POLYGON_API_KEY=pool-key-one-1111" in text
    assert "POLYGON_API_KEY_2=pool-key-three-3333" in text
    assert "POLYGON_API_KEY_3=\n" in text

    # Removing the primary promotes the next key and keeps slots contiguous.
    promoted = client.put(
        "/api/settings/connections",
        json={"values": {}, "clear": ["POLYGON_API_KEY"]},
        headers=auth,
    )
    assert promoted.status_code == 200
    field = _item(promoted.json(), "polygon")["fields"][0]
    assert field["key_count"] == 1
    assert field["keys"][0]["primary"] is True
    assert field["keys"][0]["masked"].endswith("3333")
    assert connections.settings.POLYGON_API_KEY == "pool-key-three-3333"
    assert "POLYGON_API_KEY=pool-key-three-3333" in target.read_text(encoding="utf-8")

    duplicate = client.put(
        "/api/settings/connections",
        json={"values": {"POLYGON_API_KEY_2": "pool-key-three-3333"}},
        headers=auth,
    )
    assert duplicate.status_code == 400
    assert "Duplicate" in duplicate.json()["detail"]


def test_extra_only_pool_is_configured_and_removal_compacts(client, auth, monkeypatch, tmp_path: Path):
    target = tmp_path / ".env"
    target.write_text(
        "POLYGON_API_KEY=\n"
        "POLYGON_API_KEY_2=extra-only-9999\n"
        "POLYGON_API_KEY_3=extra-three-8888\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY", "")
    monkeypatch.setenv("POLYGON_API_KEY_2", "")
    monkeypatch.setenv("POLYGON_API_KEY_3", "")

    body = client.get("/api/settings/connections", headers=auth).json()
    polygon = _item(body, "polygon")
    assert polygon["configured"] is True
    field = polygon["fields"][0]
    assert field["key_count"] == 2
    assert [row["index"] for row in field["keys"]] == [2, 3]
    assert field["keys"][0]["primary"] is False
    assert field["keys"][0]["masked"].endswith("9999")
    assert "extra-only" not in str(body)

    removed = client.put(
        "/api/settings/connections",
        json={"values": {}, "clear": ["POLYGON_API_KEY_2"]},
        headers=auth,
    )
    assert removed.status_code == 200
    field = _item(removed.json(), "polygon")["fields"][0]
    assert field["key_count"] == 1
    assert field["keys"][0]["primary"] is True
    assert field["keys"][0]["masked"].endswith("8888")
    assert connections.settings.POLYGON_API_KEY == "extra-three-8888"


def test_multi_key_cooldowns_are_reported_per_key(client, auth, monkeypatch, tmp_path: Path):
    from app.services import key_pool

    target = tmp_path / ".env"
    target.write_text("POLYGON_API_KEY=cooldown-one-1111\nPOLYGON_API_KEY_2=cooldown-two-2222\n", encoding="utf-8")
    monkeypatch.setattr(connections, "env_file_path", lambda: target)
    monkeypatch.setattr(connections.settings, "POLYGON_API_KEY", "cooldown-one-1111")
    monkeypatch.setenv("POLYGON_API_KEY", "cooldown-one-1111")
    monkeypatch.setenv("POLYGON_API_KEY_2", "")

    key_pool.note_failure("POLYGON_API_KEY", "cooldown-two-2222", status_code=429, text="rate limit")
    field = _item(client.get("/api/settings/connections", headers=auth).json(), "polygon")["fields"][0]
    rows = {row["env"]: row for row in field["keys"]}
    assert rows["POLYGON_API_KEY"]["cooldown_seconds"] == 0
    assert rows["POLYGON_API_KEY_2"]["cooldown_seconds"] > 0
    assert rows["POLYGON_API_KEY_2"]["cooldown_reason"] == "rate_limit"
