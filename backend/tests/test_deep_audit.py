"""Regression tests for the deep-audit fixes:
per-user paper accounts, cancel guard, signed broker quantities, portfolio pnl%.
"""
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.database import AsyncSessionLocal, init_models
from app.main import app
from app.models.position import Position
from app.models.trade import Trade
from app.routers.portfolio import _serialize_position
from app.services.execution.base import OrderResult
from app.services.execution.deriv import DerivBroker
from app.services.execution.manager import OrderManager
from app.services.execution.oanda import OandaBroker


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _register(client):
    name = "dp_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def test_demo_accounts_are_isolated_per_user(client):
    a = _register(client)
    b = _register(client)

    # User A buys 1 AAPL in the built-in Demo account.
    order = client.post(
        "/api/execution/order",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=a,
    )
    assert order.status_code == 200, order.text
    assert order.json()["status"] == "filled"

    pos_a = client.get("/api/execution/positions", headers=a).json()
    pos_b = client.get("/api/execution/positions", headers=b).json()
    assert any(p["symbol"] == "AAPL" for p in pos_a)
    assert pos_b == []  # user B must not see user A's paper position

    acct_a = client.get("/api/execution/account", headers=a).json()
    acct_b = client.get("/api/execution/account", headers=b).json()
    assert acct_b["cash"] != acct_a["cash"]  # B's virtual cash was not spent by A
    assert acct_b["equity"] > acct_a["equity"]

    orders_b = client.get("/api/execution/orders", headers=b).json()
    assert orders_b == []


def test_cancel_filled_order_is_rejected(client):
    a = _register(client)
    order = client.post(
        "/api/execution/order",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=a,
    )
    assert order.status_code == 200, order.text
    body = order.json()
    assert body["status"] == "filled"

    cancel = client.delete(f"/api/execution/order/{body['order_id']}", headers=a)
    assert cancel.status_code == 400
    assert "already filled" in cancel.json()["detail"].lower()

    # Status must remain "filled" in the order history.
    rows = client.get("/api/execution/orders", headers=a).json()
    assert next(o for o in rows if o["id"] == body["order_id"])["status"] == "filled"


class _FakeResponse:
    def __init__(self, data):
        self.status_code = 200
        self._data = data
        self.text = ""

    def json(self):
        return self._data

    def raise_for_status(self):
        return None


class _FakeClient:
    def __init__(self, data):
        self._data = data

    async def get(self, url, **kwargs):
        return _FakeResponse(self._data)

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_oanda_short_position_keeps_negative_quantity():
    broker = OandaBroker()
    broker.token = "tok"
    broker.account_id = "101-001-1234567-001"
    broker._client = _FakeClient(
        {
            "positions": [
                {
                    "instrument": "EUR_USD",
                    "long": {"units": "0", "averagePrice": "1.1000", "unrealizedPL": "0"},
                    "short": {"units": "-1000", "averagePrice": "1.1050", "unrealizedPL": "12.5"},
                }
            ]
        }
    )
    positions = await broker.get_positions()
    assert len(positions) == 1
    assert positions[0].side == "short"
    assert positions[0].quantity == -1000.0
    assert positions[0].symbol == "EURUSD"


@pytest.mark.asyncio
async def test_deriv_put_contract_keeps_negative_quantity(monkeypatch):
    broker = DerivBroker()

    async def _fake_call(payload, expect_key=None, timeout=20.0):
        return {
            "portfolio": {
                "contracts": [
                    {"symbol": "frxEURUSD", "contract_type": "PUT", "buy_price": 10.0, "current_spot": 9.5, "profit": 0.5},
                    {"symbol": "frxEURUSD", "contract_type": "CALL", "buy_price": 10.0, "current_spot": 10.5, "profit": 0.5},
                ]
            }
        }

    monkeypatch.setattr(DerivBroker, "configured", property(lambda self: True))
    monkeypatch.setattr(broker, "_call", _fake_call)
    positions = await broker.get_positions()
    by_side = {p.side: p for p in positions}
    assert by_side["short"].quantity == -1.0
    assert by_side["long"].quantity == 1.0


def test_portfolio_short_pnl_pct_sign():
    pos = Position(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        asset="AAPL",
        asset_class="stock",
        side="short",
        quantity=2.0,
        entry_price=100.0,
        current_price=90.0,
        unrealized_pnl=20.0,
        is_open=True,
    )
    out = _serialize_position(pos)
    assert out["pnl_pct"] == 10.0  # short gains 10% when price drops 10%


@pytest.mark.asyncio
async def test_apply_fill_reports_closed_quantity_only_when_closing():
    await init_models()
    uid = str(uuid.uuid4())
    user = SimpleNamespace(id=uid)
    manager = OrderManager(broker=SimpleNamespace(name="paper"))
    db = AsyncSessionLocal()
    try:
        # Opening a short is not a close: pnl 0 and closed_qty 0.
        open_res = OrderResult("filled", "AAPL", "sell", 1.0, filled_quantity=1.0, avg_fill_price=100.0)
        pnl, closed = await manager._apply_fill(db, user, "AAPL", "sell", open_res, "stock")
        assert pnl == 0.0 and closed == 0.0
        await db.commit()

        # Buying back the short realizes the P&L and reports the closed quantity.
        close_res = OrderResult("filled", "AAPL", "buy", 1.0, filled_quantity=1.0, avg_fill_price=90.0)
        pnl, closed = await manager._apply_fill(db, user, "AAPL", "buy", close_res, "stock")
        assert closed == 1.0
        assert pnl == pytest.approx(10.0)
        await db.commit()
    finally:
        from sqlalchemy import delete

        await db.execute(delete(Trade).where(Trade.user_id == uid))
        await db.execute(delete(Position).where(Position.user_id == uid))
        await db.commit()
        await db.close()
