"""Demo vs Real execution account modes: routing, lockouts and funding guide."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def acct(client):
    name = "acm_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def test_accounts_default_is_demo_and_real_is_locked(client, acct):
    r = client.get("/api/execution/accounts", headers=acct)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "demo"
    assert body["saved_mode"] is None
    assert body["demo"]["ready"] is True
    assert body["demo"]["broker"] == "paper"
    assert body["real"]["ready"] is False
    assert body["real"]["armed"] is False
    checklist = body["real"]["checklist"]
    ids = {c["id"] for c in checklist}
    assert {"broker", "credentials", "live_endpoint", "paper_only", "live_enabled", "ack", "dry_run", "allowlist"} <= ids
    assert any(not c["done"] for c in checklist)
    assert body["real"]["blockers"]
    # Funding/platform guidance is part of the API contract.
    platforms = {p["id"]: p for p in body["platforms"]}
    assert platforms["alpaca"]["recommended"] is True
    for key in ("alpaca", "oanda", "binance", "deriv"):
        assert platforms[key]["docs"].startswith("https://")
        assert platforms[key]["deposit"]
        assert platforms[key]["assets"]
    assert "never holds" in body["notice"].lower()

    safety = client.get("/api/execution/safety", headers=acct).json()
    assert safety["mode"] == "demo"
    assert safety["account_locked"] is False


def test_real_mode_locked_blocks_orders(client, acct):
    # First place a demo order so we can prove the order lists are separated.
    demo_order = client.post(
        "/api/execution/order",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=acct,
    )
    assert demo_order.status_code == 200, demo_order.text
    assert any(o["symbol"] == "AAPL" for o in client.get("/api/execution/orders", headers=acct).json())

    r = client.put("/api/execution/account-mode", json={"mode": "real"}, headers=acct)
    assert r.status_code == 200
    info = r.json()
    assert info["mode"] == "real"
    assert info["saved_mode"] == "real"
    assert info["real"]["ready"] is False

    account = client.get("/api/execution/account", headers=acct).json()
    assert account["mode"] == "real"
    assert account["locked"] is True
    assert account["connected"] is False
    assert account["equity"] is None
    assert account["simulated"] is False
    assert account["reasons"]

    status = client.get("/api/execution/status", headers=acct).json()
    assert status["locked"] is True
    assert status["connected"] is False

    assert client.get("/api/execution/positions", headers=acct).json() == []
    assert client.get("/api/execution/orders", headers=acct).json() == []

    preview = client.post(
        "/api/execution/preview",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=acct,
    )
    assert preview.status_code == 200
    pv = preview.json()
    assert pv["approved"] is False
    assert pv["locked"] is True
    assert pv["metrics"]["is_live"] is True
    assert any("locked" in reason.lower() for reason in pv["reasons"])

    order = client.post(
        "/api/execution/order",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock", "confirm": True},
        headers=acct,
    )
    assert order.status_code == 400
    assert "locked" in order.json()["detail"].lower()

    safety = client.get("/api/execution/safety", headers=acct).json()
    assert safety["mode"] == "real"
    assert safety["account_locked"] is True
    assert safety["real_ready"] is False

    # The demo order must not be cancelable from the Real account.
    demo_order_id = demo_order.json()["order_id"]
    cancel = client.delete(f"/api/execution/order/{demo_order_id}", headers=acct)
    assert cancel.status_code == 400
    assert "locked" in cancel.json()["detail"].lower()

    # Switching back to Demo restores the paper account and its orders.
    back = client.put("/api/execution/account-mode", json={"mode": "demo"}, headers=acct).json()
    assert back["mode"] == "demo"
    account = client.get("/api/execution/account", headers=acct).json()
    assert account["broker"] == "paper"
    assert account["simulated"] is True
    assert account["locked"] is False
    orders = client.get("/api/execution/orders", headers=acct).json()
    assert any(o["id"] == demo_order_id for o in orders)


def test_demo_mode_forces_paper_even_when_live_settings_are_armed(client, acct, monkeypatch):
    from app.config import get_settings
    from app.services import safety
    from app.services.execution import manager as execution_manager
    from app.services.execution.base import AccountSnapshot

    s = get_settings()
    monkeypatch.setattr(s, "BROKER", "alpaca")
    monkeypatch.setattr(s, "ALPACA_BASE_URL", "https://api.alpaca.markets")
    monkeypatch.setattr(s, "ALPACA_API_KEY", "test-live-key")
    monkeypatch.setattr(s, "ALPACA_SECRET", "test-live-secret")
    monkeypatch.setattr(s, "PAPER_ONLY", False)
    monkeypatch.setattr(s, "LIVE_TRADING_ENABLED", True)
    monkeypatch.setattr(s, "LIVE_TRADING_ACK", safety.ACK_PHRASE)
    monkeypatch.setattr(s, "EXECUTION_DRY_RUN", False)
    monkeypatch.setattr(s, "TRADING_ALLOWLIST", "AAPL")

    calls = []

    class StubLiveBroker:
        name = "alpaca"

        async def get_account(self):
            calls.append("account")
            return AccountSnapshot(cash=400.0, equity=500.25, buying_power=800.0, broker="alpaca")

        async def get_positions(self):
            return []

        async def submit_order(self, req):
            raise AssertionError("no live order may be submitted in this test")

        async def cancel_order(self, order_id):
            return False

    stub = StubLiveBroker()
    original_get_broker = execution_manager.get_broker

    def fake_get_broker(name=None, user_id=None):
        target = (name or s.BROKER or "paper").lower()
        if target == "paper":
            return original_get_broker("paper", user_id=user_id)
        calls.append(("broker", target))
        return stub

    monkeypatch.setattr(execution_manager, "get_broker", fake_get_broker)

    # With every lock open and no saved preference, the account reports Real ready.
    info = client.get("/api/execution/accounts", headers=acct).json()
    assert info["mode"] == "real"
    assert info["real"]["ready"] is True
    assert info["real"]["blockers"] == []

    # Explicitly choosing Demo must force the built-in paper broker even while armed.
    demo = client.put("/api/execution/account-mode", json={"mode": "demo"}, headers=acct).json()
    assert demo["mode"] == "demo"
    assert demo["real"]["ready"] is True
    account = client.get("/api/execution/account", headers=acct).json()
    assert account["broker"] == "paper"
    assert account["mode"] == "demo"
    assert account["simulated"] is True
    assert calls == []  # the live stub was never touched in demo mode

    preview = client.post(
        "/api/execution/preview",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=acct,
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["mode"] == "demo"
    assert body["metrics"]["is_live"] is False
    assert body["approved"] is True  # small paper order passes the demo guard
    assert calls == []

    # Explicitly choosing Real now routes read calls to the (stubbed) live broker.
    real = client.put("/api/execution/account-mode", json={"mode": "real"}, headers=acct).json()
    assert real["mode"] == "real"
    assert real["real"]["ready"] is True
    account = client.get("/api/execution/account", headers=acct).json()
    assert account["mode"] == "real"
    assert account["locked"] is False
    assert account["simulated"] is False
    assert account["broker"] == "alpaca"
    assert account["equity"] == 500.25
    assert ("broker", "alpaca") in calls

    # Preview in Real mode runs through the live guard (never a demo approval).
    preview = client.post(
        "/api/execution/preview",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=acct,
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["mode"] == "real"
    assert body["metrics"]["is_live"] is True
    assert not any("locked" in reason.lower() for reason in body["reasons"])
