"""Paper execution realism: advanced order types, resting-order sweep sync,
TWAP/VWAP algos, persistence and transaction-cost analysis."""
import asyncio
import json
import math
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.config import get_settings
from app.database import AsyncSessionLocal, init_models
from app.main import app
from app.models.audit_log import AuditLog
from app.models.order import Order
from app.models.user import User
from app.services import safety
from app.services.execution import algos
from app.services.execution import paper as paper_mod
from app.services.execution.base import OrderRequest
from app.services.execution.manager import OrderManager, get_broker
from app.services.execution.paper import PaperBroker, get_paper_broker
from app.services.safety import guard

settings = get_settings()
SLIPPAGE = settings.EXECUTION_SLIPPAGE_BPS / 10_000.0
COMMISSION = settings.EXECUTION_COMMISSION_BPS / 10_000.0

# --------------------------------------------------------------------------- #
# Fixtures & helpers
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def quote_state(monkeypatch):
    """Deterministic quote feed for every test (no network / synthetic lookups)."""
    state = {"price": 100.0, "fail": False}

    async def fake_quote(self, symbol, *args, **kwargs):
        if state["fail"]:
            raise RuntimeError("quote unavailable")
        return {"price": state["price"], "source": "test", "fetched_at": time.time()}

    async def fake_history(self, symbol, *args, **kwargs):
        raise RuntimeError("history unavailable in unit tests")

    monkeypatch.setattr(paper_mod.MarketDataService, "get_quote", fake_quote)
    monkeypatch.setattr(paper_mod.MarketDataService, "get_history_df", fake_history)
    return state


@pytest.fixture(autouse=True)
def _isolate_algos():
    algos.clear_algos()
    yield
    algos.clear_algos()


def _register(client: TestClient, prefix: str = "ex") -> dict:
    name = prefix + "_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return {"headers": headers, "id": me.json()["id"], "username": name}


@pytest.fixture()
def acct(client):
    return _register(client)


def _order(client: TestClient, acct: dict, **overrides):
    body = {"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock", **overrides}
    return client.post("/api/execution/order", json=body, headers=acct["headers"])


def _orders(client: TestClient, acct: dict) -> dict:
    r = client.get("/api/execution/orders", headers=acct["headers"])
    assert r.status_code == 200, r.text
    return {o["id"]: o for o in r.json()}


def _preview(client: TestClient, acct: dict, **overrides):
    body = {"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock", **overrides}
    return client.post("/api/execution/preview", json=body, headers=acct["headers"])


async def _make_user(prefix: str = "db") -> str:
    await init_models()
    name = prefix + "_" + uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        user = User(username=name, email=f"{name}@example.com", hashed_password="x")
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return str(user.id)


async def _audit_actions(user_id: str, actions: list) -> list:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(AuditLog.action).where(AuditLog.user_id == user_id, AuditLog.action.in_(actions))
            )
        ).scalars().all()
    return list(rows)


async def _insert_legacy_fill(user_id: str) -> str:
    """An old filled order predating reference-price capture (raw=None)."""
    async with AsyncSessionLocal() as db:
        order = Order(
            user_id=user_id, broker="paper", symbol="MSFT", asset_class="stock", side="buy",
            order_type="market", quantity=1.0, filled_quantity=1.0, avg_fill_price=50.0,
            status="filled", raw=None,
        )
        db.add(order)
        await db.commit()
        await db.refresh(order)
        return str(order.id)


def _algo_body(**overrides):
    body = {
        "symbol": "AAPL", "side": "buy", "quantity": 10, "asset_class": "stock",
        "algo_type": "twap", "duration_minutes": 10, "slices": 5,
    }
    body.update(overrides)
    return body


# =========================================================================== #
# 1. PaperBroker unit tests
# =========================================================================== #
async def test_market_fills_apply_slippage_and_commission(quote_state):
    broker = PaperBroker()
    start = broker.cash
    buy = await broker.submit_order(OrderRequest("AAPL", "buy", 2, order_type="market"))
    assert buy.status == "filled" and buy.filled_quantity == 2
    assert buy.avg_fill_price == pytest.approx(100.0 * (1 + SLIPPAGE), abs=1e-9)  # 100.02
    assert buy.avg_fill_price == pytest.approx(100.02, abs=1e-6)
    notional = 2 * 100.02
    fee = notional * COMMISSION
    assert broker.cash == pytest.approx(start - notional - fee, abs=1e-6)
    raw = await broker.get_order(buy.broker_order_id)
    assert raw["status"] == "filled" and raw["order_type"] == "market"
    assert raw["fee"] == pytest.approx(round(fee, 4), abs=1e-9)
    assert raw["filled_quantity"] == 2 and raw["avg_fill_price"] == pytest.approx(100.02)

    # Selling pays the slippage in the other direction and credits cash net of fees.
    sell = await broker.submit_order(OrderRequest("AAPL", "sell", 1, order_type="market"))
    assert sell.status == "filled"
    sell_fill = 100.0 * (1 - SLIPPAGE)  # 99.98
    assert sell.avg_fill_price == pytest.approx(sell_fill, abs=1e-9)
    assert broker.cash == pytest.approx(start - notional - fee + sell_fill - sell_fill * COMMISSION, abs=1e-6)
    pos = (await broker.get_positions())[0]
    assert pos.quantity == 1 and pos.avg_price == pytest.approx(100.02)  # partial close keeps avg


async def test_resting_limit_buy_and_sell_fill_at_limit(quote_state):
    broker = PaperBroker()
    start = broker.cash
    rest = await broker.submit_order(
        OrderRequest("AAPL", "buy", 2, order_type="limit", limit_price=98.5)
    )
    assert rest.status == "new" and rest.filled_quantity == 0
    assert broker.cash == start
    assert await broker.list_orders() and (await broker.list_orders())[-1]["status"] == "new"

    assert await broker.sweep_open_orders() == []  # quote 100 is above the limit
    quote_state["price"] = 98.4
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1
    upd = updates[0]
    assert upd["status"] == "filled" and upd["prev_status"] == "new"
    assert upd["filled_quantity"] == 2 and upd["avg_fill_price"] == pytest.approx(98.5)
    assert upd["market_price"] == 98.4
    assert broker.cash == pytest.approx(start - 2 * 98.5 * (1 + COMMISSION), abs=1e-6)

    # Marketable sell limit: immediate fill at the limit (never through it).
    quote_state["price"] = 98.0
    immediate = await broker.submit_order(
        OrderRequest("AAPL", "sell", 2, order_type="limit", limit_price=97.0)
    )
    assert immediate.status == "filled" and immediate.avg_fill_price == pytest.approx(97.0)

    # A sell limit at 102.5 at quote 98 rests, then fills when the quote rises through it.
    rest_sell = await broker.submit_order(
        OrderRequest("AAPL", "sell", 1, order_type="limit", limit_price=102.5)
    )
    assert rest_sell.status == "new"
    quote_state["price"] = 103.0
    updates = await broker.sweep_open_orders()
    assert [u["status"] for u in updates] == ["filled"]
    assert updates[0]["avg_fill_price"] == pytest.approx(102.5)
    # Still an open short leg of 1 (we only bought 2 and sold 3).
    positions = {p.symbol: p for p in await broker.get_positions()}
    assert positions["AAPL"].quantity == pytest.approx(-1.0)
    # Sweeping again with no resting orders is a no-op.
    assert await broker.sweep_open_orders() == []


async def test_cancel_resting_order_prevents_fill(quote_state):
    broker = PaperBroker()
    rest = await broker.submit_order(OrderRequest("AAPL", "buy", 1, order_type="limit", limit_price=90.0))
    assert await broker.cancel_order(rest.broker_order_id) is True
    assert await broker.cancel_order("missing-id") is False
    quote_state["price"] = 80.0
    assert await broker.sweep_open_orders() == []
    raw = await broker.get_order(rest.broker_order_id)
    assert raw["status"] == "canceled" and raw["filled_quantity"] == 0
    assert await broker.get_positions() == []


async def test_stop_market_gap_fill_and_immediate_trigger(quote_state):
    broker = PaperBroker()
    rest = await broker.submit_order(
        OrderRequest("AAPL", "buy", 2, order_type="stop", stop_price=105.0)
    )
    assert rest.status == "new"
    quote_state["price"] = 104.0
    assert await broker.sweep_open_orders() == []
    # Gap through the stop: fill at the trigger bar's market price + slippage.
    quote_state["price"] = 108.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    expected_gap = 108.0 * (1 + SLIPPAGE)
    assert updates[0]["avg_fill_price"] == pytest.approx(expected_gap, abs=1e-6)
    assert (await broker.get_order(rest.broker_order_id))["status"] == "filled"

    # Quote already through the stop at submission: fills immediately.
    quote_state["price"] = 106.0
    immediate = await broker.submit_order(
        OrderRequest("AAPL", "buy", 1, order_type="stop", stop_price=105.0)
    )
    assert immediate.status == "filled"
    assert immediate.avg_fill_price == pytest.approx(106.0 * (1 + SLIPPAGE), abs=1e-6)

    # Sell stop on an existing long position.
    quote_state["price"] = 100.0
    sell_rest = await broker.submit_order(
        OrderRequest("AAPL", "sell", 3, order_type="stop", stop_price=95.0)
    )
    assert sell_rest.status == "new"
    quote_state["price"] = 94.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    assert updates[0]["avg_fill_price"] == pytest.approx(94.0 * (1 - SLIPPAGE), abs=1e-6)
    assert await broker.get_positions() == []


async def test_stop_limit_two_phase_trigger_then_limit_fill(quote_state):
    broker = PaperBroker()
    rest = await broker.submit_order(
        OrderRequest("AAPL", "buy", 2, order_type="stop_limit", stop_price=105.0, limit_price=104.0)
    )
    assert rest.status == "new"
    raw = await broker.get_order(rest.broker_order_id)
    assert raw["triggered"] is False and raw["status"] == "new"

    # Quote crosses the stop but is still above the limit: triggers without filling.
    quote_state["price"] = 105.5
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1
    assert updates[0]["status"] == "new" and updates[0]["level_only"] is True
    assert updates[0]["triggered"] is True and updates[0]["stop_trigger"] is None
    raw = await broker.get_order(rest.broker_order_id)
    assert raw["triggered"] is True and raw["status"] == "new" and raw["triggered_at"]

    # Price falls back inside the limit: the triggered order fills at its limit.
    quote_state["price"] = 103.5
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    assert updates[0]["avg_fill_price"] == pytest.approx(104.0)
    assert updates[0]["filled_quantity"] == 2
    positions = await broker.get_positions()
    assert len(positions) == 1 and positions[0].quantity == 2

    # Stop and limit both already satisfied at submission: fills immediately at the limit.
    quote_state["price"] = 106.0
    immediate = await broker.submit_order(
        OrderRequest("AAPL", "buy", 1, order_type="stop_limit", stop_price=105.0, limit_price=107.0)
    )
    assert immediate.status == "filled" and immediate.avg_fill_price == pytest.approx(107.0)
    assert immediate.raw["triggered"] is True


async def test_trailing_stop_ratchets_then_fills(quote_state):
    broker = PaperBroker()
    await broker.submit_order(OrderRequest("AAPL", "buy", 2, order_type="market"))
    rest = await broker.submit_order(
        OrderRequest("AAPL", "sell", 2, order_type="trailing_stop", trail_percent=5.0)
    )
    assert rest.status == "new"
    raw = await broker.get_order(rest.broker_order_id)
    assert raw["stop_trigger"] == pytest.approx(95.0)  # 100 * (1 - 5%)

    # Rally: the sell-stop ratchets up to 104.5 (reported as a level-only update).
    quote_state["price"] = 110.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "new" and updates[0]["level_only"] is True
    assert updates[0]["stop_trigger"] == pytest.approx(104.5)
    assert (await broker.get_order(rest.broker_order_id))["status"] == "new"

    # Pullback that does not reach the trailing level: no change, no update.
    quote_state["price"] = 108.0
    assert await broker.sweep_open_orders() == []
    assert (await broker.get_order(rest.broker_order_id))["stop_trigger"] == pytest.approx(104.5)

    # Crossing the level fills at the market price with slippage.
    quote_state["price"] = 104.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    assert updates[0]["avg_fill_price"] == pytest.approx(104.0 * (1 - SLIPPAGE), abs=1e-6)
    assert await broker.get_positions() == []


async def test_trailing_buy_stop_immediate_hit(quote_state):
    broker = PaperBroker()
    rest = await broker.submit_order(
        OrderRequest("AAPL", "buy", 1, order_type="trailing_stop", trail_percent=5.0)
    )
    assert rest.status == "new"
    assert (await broker.get_order(rest.broker_order_id))["stop_trigger"] == pytest.approx(105.0)
    # Buy trailing stop (level 105) with the quote jumping to 120: triggers at market.
    quote_state["price"] = 120.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    assert updates[0]["avg_fill_price"] == pytest.approx(120.0 * (1 + SLIPPAGE), abs=1e-6)


async def test_insufficient_cash_rejects_at_trigger(quote_state):
    broker = PaperBroker()
    rest = await broker.submit_order(OrderRequest("AAPL", "buy", 2, order_type="limit", limit_price=90.0))
    assert rest.status == "new"
    broker.cash = 50.0
    quote_state["price"] = 89.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "rejected"
    assert "insufficient cash at fill" in updates[0]["reason"]
    assert broker.cash == 50.0
    raw = await broker.get_order(rest.broker_order_id)
    assert raw["status"] == "rejected" and raw["filled_quantity"] == 0
    assert await broker.get_positions() == []


@pytest.mark.parametrize(
    "req, needle",
    [
        (OrderRequest("AAPL", "buy", 0), "quantity must be > 0"),
        (OrderRequest("AAPL", "buy", float("nan")), "quantity must be > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="bracket"), "unsupported order type"),
        (OrderRequest("AAPL", "buy", 1, order_type="limit"), "requires limit_price > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="limit", limit_price=0), "requires limit_price > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="stop"), "requires stop_price > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="stop_limit"), "requires limit_price > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="stop_limit", limit_price=99.0), "requires stop_price > 0"),
        (OrderRequest("AAPL", "buy", 1, order_type="trailing_stop"), "requires trail_percent"),
        (OrderRequest("AAPL", "buy", 1, order_type="trailing_stop", trail_percent=0), "requires trail_percent"),
        (OrderRequest("AAPL", "buy", 1, order_type="trailing_stop", trail_percent=50.01), "requires trail_percent"),
    ],
)
async def test_submit_rejects_invalid_orders(quote_state, req, needle):
    broker = PaperBroker()
    res = await broker.submit_order(req)
    assert res.status == "rejected"
    assert needle in res.reason
    assert broker.cash == float(settings.DEFAULT_ACCOUNT_SIZE)
    assert await broker.list_orders() == []  # rejected before reaching the book


async def test_sweep_quote_failure_is_skipped(quote_state):
    broker = PaperBroker()
    assert await broker.sweep_open_orders() == []  # nothing resting
    rest = await broker.submit_order(OrderRequest("AAPL", "buy", 1, order_type="limit", limit_price=95.0))
    quote_state["fail"] = True
    assert await broker.sweep_open_orders() == []
    assert (await broker.get_order(rest.broker_order_id))["status"] == "new"
    # When quotes return, the resting order resumes normally.
    quote_state["fail"] = False
    quote_state["price"] = 94.0
    updates = await broker.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
async def test_paper_state_persists_and_reloads_across_instances(quote_state, tmp_path, monkeypatch):
    monkeypatch.setattr(paper_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "ENVIRONMENT", "development")

    broker = PaperBroker(owner_id="user-42")
    path = tmp_path / "paper_accounts" / "user-42.json"
    assert broker._persist_path == path
    await broker.submit_order(OrderRequest("AAPL", "buy", 2, order_type="market"))
    resting = await broker.submit_order(OrderRequest("AAPL", "buy", 1, order_type="limit", limit_price=80.0))
    assert resting.status == "new"
    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1 and payload["owner_id"] == "user-42"
    assert payload["positions"]["AAPL"]["qty"] == 2
    assert [o["status"] for o in payload["orders"]] == ["filled", "new"]

    # A fresh instance (API restart) reloads cash, positions and resting orders.
    reloaded = PaperBroker(owner_id="user-42")
    assert reloaded.cash == pytest.approx(broker.cash)
    positions = await reloaded.get_positions()
    assert len(positions) == 1 and positions[0].quantity == 2
    assert positions[0].avg_price == pytest.approx(100.0 * (1 + SLIPPAGE), abs=1e-6)
    orders = await reloaded.list_orders()
    assert [o["status"] for o in orders] == ["filled", "new"]

    # The reloaded resting order is still live and fills when the quote crosses it.
    quote_state["price"] = 79.0
    updates = await reloaded.sweep_open_orders()
    assert len(updates) == 1 and updates[0]["status"] == "filled"
    assert updates[0]["avg_fill_price"] == pytest.approx(80.0)
    pos = (await reloaded.get_positions())[0]
    assert pos.quantity == 3
    expected_avg = (2 * 100.02 + 80.0) / 3
    assert pos.avg_price == pytest.approx(expected_avg, abs=1e-5)

    # The sequence number continues after reload (never reuses paper-N ids).
    quote_state["price"] = 85.0
    nxt = await reloaded.submit_order(OrderRequest("AAPL", "buy", 1, order_type="limit", limit_price=80.0))
    assert nxt.broker_order_id == "paper-3"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["seq"] == 3
    assert len(saved["orders"]) == 3 and saved["orders"][-1]["status"] == "new"


async def test_paper_persistence_disabled_for_shared_broker_and_test_env(quote_state, tmp_path, monkeypatch):
    # ENVIRONMENT=test (conftest): even per-user brokers never touch disk.
    assert PaperBroker(owner_id="u-test")._persist_path is None
    assert PaperBroker()._persist_path is None
    monkeypatch.setattr(paper_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "ENVIRONMENT", "development")
    # Per-user accounts persist in dev/prod, the legacy shared broker never does.
    assert PaperBroker(owner_id="u-dev")._persist_path == tmp_path / "paper_accounts" / "u-dev.json"
    assert PaperBroker()._persist_path is None
    assert not (tmp_path / "paper_accounts").exists()


async def test_paper_state_corrupt_or_partial_files_are_tolerated(quote_state, tmp_path, monkeypatch):
    monkeypatch.setattr(paper_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "ENVIRONMENT", "development")
    path = paper_mod._paper_state_path("corrupt")
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text("{not valid json", encoding="utf-8")
    b1 = PaperBroker(owner_id="corrupt")
    assert b1.cash == float(settings.DEFAULT_ACCOUNT_SIZE)
    assert b1.positions == {} and b1.orders == []

    path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    b2 = PaperBroker(owner_id="corrupt")
    assert b2.cash == float(settings.DEFAULT_ACCOUNT_SIZE) and b2.positions == {}

    path.write_text(json.dumps({"cash": "not-a-number"}), encoding="utf-8")
    b3 = PaperBroker(owner_id="corrupt")
    assert b3.cash == float(settings.DEFAULT_ACCOUNT_SIZE) and b3.orders == []

    # Valid file with junk entries: bad positions/orders are skipped, good ones kept.
    path.write_text(
        json.dumps(
            {
                "cash": 1234.5,
                "positions": {"AAPL": {"qty": 2, "avg_price": 10}, "BAD": "nope", "ZERO": {"qty": 0, "avg_price": 5}},
                "orders": [
                    {"id": "paper-7", "symbol": "AAPL", "order_type": "limit", "limit_price": 9, "status": "new"},
                    {"bogus": True},
                ],
            }
        ),
        encoding="utf-8",
    )
    b4 = PaperBroker(owner_id="corrupt")
    assert b4.cash == 1234.5
    assert set(b4.positions) == {"AAPL"} and b4.positions["AAPL"]["qty"] == 2
    assert len(b4.orders) == 1
    order = b4.orders[0]
    assert order["filled_quantity"] == 0.0 and order["avg_fill_price"] == 0.0
    assert order["fee"] == 0.0 and order["status"] == "new"
    assert b4._seq == 7  # recovered from the paper-7 id even without a "seq" field


def test_paper_state_path_sanitises_owner_id(tmp_path, monkeypatch):
    monkeypatch.setattr(paper_mod, "DATA_DIR", tmp_path)
    for raw in ("../../etc/passwd", "..\\..\\windows\\system32", "a/b\\c:d*e?f"):
        path = paper_mod._paper_state_path(raw)
        assert path.parent == tmp_path / "paper_accounts"
        assert path.name.endswith(".json") and ".." not in path.name
        assert "/" not in path.name and "\\" not in path.name and ":" not in path.name
    long_path = paper_mod._paper_state_path("x" * 300)
    assert long_path.parent == tmp_path / "paper_accounts"
    assert len(long_path.name) == 80 + len(".json")
    assert paper_mod._paper_state_path("").name == "user.json"


# =========================================================================== #
# 2. Safety guard: advanced order types are paper-only
# =========================================================================== #
async def test_guard_limits_live_brokers_to_basic_order_types(quote_state):
    uid = await _make_user("gd")
    quote = {"price": 100.0, "source": "test", "fetched_at": time.time()}
    advanced = [
        ("stop", {"stop_price": 102.0}),
        ("stop_limit", {"stop_price": 102.0, "limit_price": 101.0}),
        ("trailing_stop", {"trail_percent": 5.0}),
    ]
    async with AsyncSessionLocal() as db:
        # ccxt is treated as a real-money endpoint -> advanced types refused.
        for order_type, kw in advanced:
            decision = await guard.preflight(
                db, user_id=uid, broker_name="ccxt", symbol="AAPL", side="buy", quantity=1,
                order_type=order_type, account_equity=100_000.0, quote=quote, preview=True, **kw,
            )
            assert decision.metrics["is_live"] is True
            assert decision.approved is False
            assert f"order_type '{order_type}' is only available on paper/demo accounts" in decision.reasons

        # Market and limit orders are not blocked by the advanced-type lock.
        for order_type, kw in [("market", {}), ("limit", {"limit_price": 99.5})]:
            decision = await guard.preflight(
                db, user_id=uid, broker_name="ccxt", symbol="AAPL", side="buy", quantity=1,
                order_type=order_type, account_equity=100_000.0, quote=quote, preview=True, **kw,
            )
            assert not any("only available on paper/demo accounts" in r for r in decision.reasons)
            assert any("live trading not armed" in r for r in decision.reasons)

        # The paper broker accepts every advanced type (subject to ordinary limits).
        for order_type, kw in advanced + [("market", {}), ("limit", {"limit_price": 99.5})]:
            decision = await guard.preflight(
                db, user_id=uid, broker_name="paper", symbol="AAPL", side="buy", quantity=1,
                order_type=order_type, account_equity=100_000.0, quote=quote, preview=True, **kw,
            )
            assert decision.metrics["is_live"] is False
            assert decision.approved is True, (order_type, decision.reasons)

        # Preview never auto-engages the kill switch even when a live broker is used.
        assert await safety.kill_switch_active(db) is False


# =========================================================================== #
# 3. Execution API: resting-order sweep keeps DB order/position/trade in sync
# =========================================================================== #
def test_resting_limit_buy_sweep_syncs_db_once(client, acct, quote_state):
    r = _order(client, acct, quantity=2, order_type="limit", limit_price=98.5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "new" and body["order_type"] == "limit"
    assert body["filled_quantity"] == 0 and body["order_id"]
    oid = body["order_id"]

    row = _orders(client, acct)[oid]
    assert row["status"] == "new" and row["limit_price"] == 98.5
    assert row["stop_price"] is None and row["trail_percent"] is None
    assert row["triggered"] is None and row["stop_trigger"] is None
    assert client.get("/api/portfolio/positions", headers=acct["headers"]).json() == []
    assert client.get("/api/portfolio/trades", headers=acct["headers"]).json() == []

    quote_state["price"] = 98.0
    acct_resp = client.get("/api/execution/account", headers=acct["headers"])
    assert acct_resp.status_code == 200
    account = acct_resp.json()
    assert account["broker"] == "paper" and account["simulated"] is True
    assert account["cash"] == pytest.approx(100_000.0 - 2 * 98.5 * (1 + COMMISSION), abs=0.01)

    row = _orders(client, acct)[oid]
    assert row["status"] == "filled"
    assert row["filled_quantity"] == 2 and row["avg_fill_price"] == pytest.approx(98.5)

    positions = client.get("/api/portfolio/positions", headers=acct["headers"]).json()
    assert len(positions) == 1
    pos = positions[0]
    assert pos["asset"] == "AAPL" and pos["side"] == "long" and pos["quantity"] == 2
    assert pos["entry_price"] == pytest.approx(98.5) and pos["is_open"] is True
    trades = client.get("/api/portfolio/trades", headers=acct["headers"]).json()
    assert len(trades) == 1
    assert trades[0]["asset"] == "AAPL" and trades[0]["side"] == "buy"
    assert trades[0]["quantity"] == 2 and trades[0]["price"] == pytest.approx(98.5)

    exec_pos = client.get("/api/execution/positions", headers=acct["headers"]).json()
    assert len(exec_pos) == 1 and exec_pos[0]["symbol"] == "AAPL" and exec_pos[0]["quantity"] == 2

    # Repeated reads/sweeps must never double-apply the fill.
    for _ in range(2):
        client.get("/api/execution/orders", headers=acct["headers"])
        client.get("/api/execution/account", headers=acct["headers"])
    trades = client.get("/api/portfolio/trades", headers=acct["headers"]).json()
    assert len(trades) == 1
    positions = client.get("/api/portfolio/positions", headers=acct["headers"]).json()
    assert len(positions) == 1 and positions[0]["quantity"] == 2
    exec_pos = client.get("/api/execution/positions", headers=acct["headers"]).json()
    assert len(exec_pos) == 1 and exec_pos[0]["quantity"] == 2

    audits = client.portal.call(_audit_actions, acct["id"], ["order_placed", "order_filled_resting"])
    assert audits.count("order_placed") == 1 and audits.count("order_filled_resting") == 1


def test_sell_stop_closes_position_and_records_trade_pnl(client, acct, quote_state):
    buy = _order(client, acct, quantity=2, order_type="market", side="buy")
    assert buy.status_code == 200, buy.text
    buy = buy.json()
    assert buy["status"] == "filled" and buy["avg_fill_price"] == pytest.approx(100.02)

    stop = _order(client, acct, quantity=2, order_type="stop", stop_price=95.0, side="sell")
    assert stop.status_code == 200, stop.text
    stop = stop.json()
    assert stop["status"] == "new" and stop["order_type"] == "stop"
    row = _orders(client, acct)[stop["order_id"]]
    assert row["stop_price"] == pytest.approx(95.0) and row["limit_price"] is None

    quote_state["price"] = 94.0
    row = _orders(client, acct)[stop["order_id"]]
    assert row["status"] == "filled"
    fill = 94.0 * (1 - SLIPPAGE)  # 93.9812
    assert row["filled_quantity"] == 2 and row["avg_fill_price"] == pytest.approx(fill, abs=1e-6)

    assert client.get("/api/execution/positions", headers=acct["headers"]).json() == []
    assert client.get("/api/portfolio/positions", headers=acct["headers"]).json() == []
    trades = client.get("/api/portfolio/trades", headers=acct["headers"]).json()
    assert len(trades) == 2
    sell_trade = next(t for t in trades if t["side"] == "sell")
    expected_pnl = (fill - 100.02) * 2
    assert sell_trade["quantity"] == 2 and sell_trade["price"] == pytest.approx(fill, abs=1e-6)
    assert sell_trade["pnl"] == pytest.approx(expected_pnl, abs=1e-3)
    assert sell_trade["pnl"] < 0


def test_trailing_stop_ratchet_visible_then_fills(client, acct, quote_state):
    assert _order(client, acct, quantity=2, order_type="market", side="buy").status_code == 200
    r = _order(client, acct, quantity=2, order_type="trailing_stop", trail_percent=5.0, side="sell")
    assert r.status_code == 200, r.text
    oid = r.json()["order_id"]
    assert r.json()["status"] == "new"

    row = _orders(client, acct)[oid]
    assert row["order_type"] == "trailing_stop" and row["trail_percent"] == pytest.approx(5.0)
    assert row["stop_trigger"] == pytest.approx(95.0)  # 100 * (1 - 5%)

    # Rally to 110 -> trailing level ratchets to 104.5 and is mirrored into DB raw.
    quote_state["price"] = 110.0
    row = _orders(client, acct)[oid]
    assert row["status"] == "new" and row["stop_trigger"] == pytest.approx(104.5)

    # Small pullback to 107: level stays 104.5, still resting.
    quote_state["price"] = 107.0
    row = _orders(client, acct)[oid]
    assert row["status"] == "new" and row["stop_trigger"] == pytest.approx(104.5)

    # Crossing 104.5 fills at market with slippage and closes the long.
    quote_state["price"] = 104.0
    row = _orders(client, acct)[oid]
    assert row["status"] == "filled" and row["filled_quantity"] == 2
    fill = 104.0 * (1 - SLIPPAGE)  # 103.9792
    assert row["avg_fill_price"] == pytest.approx(fill, abs=1e-6)
    assert client.get("/api/execution/positions", headers=acct["headers"]).json() == []
    trades = client.get("/api/portfolio/trades", headers=acct["headers"]).json()
    sell_trade = next(t for t in trades if t["side"] == "sell")
    assert sell_trade["pnl"] == pytest.approx((fill - 100.02) * 2, abs=1e-3)
    assert sell_trade["pnl"] > 0


def test_stop_limit_trigger_state_and_fill_synced_to_db(client, acct, quote_state):
    r = _order(
        client, acct, quantity=2, order_type="stop_limit", stop_price=102.0,
        limit_price=101.0, side="buy",
    )
    assert r.status_code == 200, r.text
    oid = r.json()["order_id"]
    assert r.json()["status"] == "new"
    row = _orders(client, acct)[oid]
    assert row["triggered"] is False
    assert row["stop_price"] == pytest.approx(102.0) and row["limit_price"] == pytest.approx(101.0)

    # Quote crosses the stop (102) but remains above the limit (101): triggers, no fill.
    quote_state["price"] = 102.5
    row = _orders(client, acct)[oid]
    assert row["status"] == "new" and row["triggered"] is True
    assert row["filled_quantity"] == 0
    assert client.get("/api/execution/positions", headers=acct["headers"]).json() == []

    # Quote falls back inside the limit: fills at the limit.
    quote_state["price"] = 100.5
    row = _orders(client, acct)[oid]
    assert row["status"] == "filled" and row["filled_quantity"] == 2
    assert row["avg_fill_price"] == pytest.approx(101.0)
    positions = client.get("/api/portfolio/positions", headers=acct["headers"]).json()
    assert len(positions) == 1 and positions[0]["quantity"] == 2
    assert positions[0]["entry_price"] == pytest.approx(101.0)


def test_cancel_resting_and_reject_cancel_after_sweep_fill(client, acct, quote_state):
    h = acct["headers"]
    first = _order(client, acct, quantity=1, order_type="limit", limit_price=98.5)
    assert first.status_code == 200 and first.json()["status"] == "new"
    oid1 = first.json()["order_id"]

    cancel = client.delete(f"/api/execution/order/{oid1}", headers=h)
    assert cancel.status_code == 200 and cancel.json() == {"canceled": True}
    assert _orders(client, acct)[oid1]["status"] == "canceled"
    again = client.delete(f"/api/execution/order/{oid1}", headers=h)
    assert again.status_code == 400 and "already canceled" in again.json()["detail"].lower()

    # A second resting order fills first (sweep runs before cancel) and cannot be canceled.
    second = _order(client, acct, quantity=1, order_type="limit", limit_price=98.5)
    assert second.status_code == 200 and second.json()["status"] == "new"
    oid2 = second.json()["order_id"]
    quote_state["price"] = 98.0
    late = client.delete(f"/api/execution/order/{oid2}", headers=h)
    assert late.status_code == 400 and "already filled" in late.json()["detail"].lower()
    row = _orders(client, acct)[oid2]
    assert row["status"] == "filled" and row["filled_quantity"] == 1
    positions = client.get("/api/portfolio/positions", headers=h).json()
    assert len(positions) == 1 and positions[0]["quantity"] == 1
    # The canceled order stayed canceled even after the quote crossed its limit.
    assert _orders(client, acct)[oid1]["status"] == "canceled"
    assert client.delete("/api/execution/order/does-not-exist", headers=h).status_code == 404


def test_rejection_at_trigger_syncs_order_and_audit(client, acct, quote_state):
    h = acct["headers"]
    r = _order(client, acct, quantity=5, order_type="limit", limit_price=99.0, side="buy")
    assert r.status_code == 200 and r.json()["status"] == "new", r.text
    oid = r.json()["order_id"]

    broker = get_paper_broker(acct["id"])
    broker.cash = 10.0
    quote_state["price"] = 98.0
    row = _orders(client, acct)[oid]
    assert row["status"] == "rejected"
    assert "insufficient cash at fill" in (row["reason"] or "").lower()
    assert row["filled_quantity"] == 0 and row["avg_fill_price"] == 0
    assert client.get("/api/portfolio/positions", headers=h).json() == []
    assert client.get("/api/portfolio/trades", headers=h).json() == []
    assert client.get("/api/execution/positions", headers=h).json() == []

    # Repeated sweeps leave the rejected order rejected (no retry, no duplicate audit).
    assert _orders(client, acct)[oid]["status"] == "rejected"
    audits = client.portal.call(_audit_actions, acct["id"], ["order_rejected", "order_filled_resting"])
    assert audits.count("order_rejected") == 1 and audits.count("order_filled_resting") == 0


def test_order_ticket_validation_preview_and_safety_catalog(client, acct, quote_state):
    h = acct["headers"]
    # Schema-level 422s: advanced types require their trigger field with bounds.
    bad_payloads = [
        {"order_type": "stop", "side": "buy", "quantity": 1},
        {"order_type": "stop_limit", "side": "buy", "quantity": 1, "limit_price": 99.0},
        {"order_type": "trailing_stop", "side": "buy", "quantity": 1},
        {"order_type": "trailing_stop", "side": "buy", "quantity": 1, "trail_percent": 51},
        {"order_type": "trailing_stop", "side": "buy", "quantity": 1, "trail_percent": 0},
        {"order_type": "bracket", "side": "buy", "quantity": 1},
    ]
    for extra in bad_payloads:
        payload = {"symbol": "AAPL", "asset_class": "stock", **extra}
        assert client.post("/api/execution/order", json=payload, headers=h).status_code == 422, extra
        assert client.post("/api/execution/preview", json=payload, headers=h).status_code == 422, extra

    # Guard-level preview rejections still return 200 with reasons.
    pv = _preview(client, acct, order_type="limit")
    assert pv.status_code == 200 and pv.json()["approved"] is False
    assert any("requires a finite positive limit_price" in x for x in pv.json()["reasons"])
    pv = _preview(client, acct, order_type="stop_limit", stop_price=102.0)
    assert pv.status_code == 200 and pv.json()["approved"] is False
    assert any("requires a finite positive limit_price" in x for x in pv.json()["reasons"])

    # Valid previews: market, limit, stop, stop-limit and trailing stop all pass on paper.
    pv = _preview(client, acct, order_type="market")
    assert pv.json()["approved"] is True
    assert pv.json()["metrics"]["order_type"] == "market" and pv.json()["reference_price"] == 100.0
    pv = _preview(client, acct, order_type="limit", limit_price=99.0)
    assert pv.json()["approved"] is True
    pv = _preview(client, acct, order_type="stop", stop_price=102.0)
    assert pv.json()["approved"] is True and pv.json()["metrics"]["stop_price"] == 102.0
    pv = _preview(client, acct, order_type="stop_limit", stop_price=102.0, limit_price=101.0)
    assert pv.json()["approved"] is True
    pv = _preview(client, acct, order_type="trailing_stop", trail_percent=5.0)
    assert pv.json()["approved"] is True and pv.json()["metrics"]["trail_percent"] == 5.0

    # Limit price deviation (2%) still applies to plain limit orders only.
    pv = _preview(client, acct, order_type="limit", limit_price=95.0)
    assert pv.json()["approved"] is False
    assert any("deviates" in x for x in pv.json()["reasons"])
    # A stop-limit's limit 4% away is not subjected to the limit-order deviation cap.
    pv = _preview(client, acct, order_type="stop_limit", stop_price=102.0, limit_price=96.0)
    assert not any("deviates" in x for x in pv.json()["reasons"])

    # Preview only: nothing was persisted.
    assert _orders(client, acct) == {}

    safety_body = client.get("/api/execution/safety", headers=h).json()
    assert safety_body["order_types"] == {
        "paper": list(safety.ORDER_TYPES),
        "live": list(safety.BASIC_ORDER_TYPES),
    }
    assert safety_body["order_types"]["paper"] == ["market", "limit", "stop", "stop_limit", "trailing_stop"]
    assert safety_body["order_types"]["live"] == ["market", "limit"]
    assert safety_body["algo_types"] == ["twap", "vwap"] and safety_body["algos_paper_only"] is True
    # Safety locks remain closed.
    assert safety_body["paper_only"] is True and safety_body["live_enabled"] is False
    assert safety_body["dry_run"] is True and safety_body["armed"] is False


# =========================================================================== #
# 4. Paper TWAP / VWAP algos
# =========================================================================== #
def test_algo_schedule_math_helpers():
    assert algos.twap_weights(0) == [] and algos.twap_weights(1) == [1.0]
    assert algos.twap_weights(4) == [0.25, 0.25, 0.25, 0.25]

    assert algos.vwap_weights(0) == [] and algos.vwap_weights(1) == [1.0]
    w = algos.vwap_weights(5)
    assert sum(w) == pytest.approx(1.0)
    # U-shape: heavier at open and close, lighter in the middle, symmetric.
    assert w[0] > w[1] > w[2] and w[4] > w[3] > w[2]
    assert w[0] == pytest.approx(w[4], abs=1e-12) and w[1] == pytest.approx(w[3], abs=1e-12)
    assert algos.vwap_weights(2) == [0.5, 0.5]

    q = algos._slice_quantities(10.0, algos.twap_weights(3))
    assert sum(q) == pytest.approx(10.0) and len(q) == 3
    assert q[0] == pytest.approx(3.33333333) and q[-1] == pytest.approx(10.0 - 2 * q[0], abs=1e-9)
    vq = algos._slice_quantities(10.0, algos.vwap_weights(5))
    assert sum(vq) == pytest.approx(10.0)
    assert vq[0] > vq[2] and vq[-1] > vq[2]
    # Tiny total: rounding guard still yields positive slices summing to the total.
    tiny = algos._slice_quantities(1e-7, algos.twap_weights(5))
    assert len(tiny) == 5 and all(x > 0 for x in tiny) and sum(tiny) == pytest.approx(1e-7)
    assert algos._slice_quantities(1.0, []) == []

    assert algos._is_retryable("order rate limit (5/min) reached") is True
    assert algos._is_retryable("daily order limit (20) reached") is True
    assert algos._is_retryable("RATE LIMIT") is True
    assert algos._is_retryable("insufficient cash at fill") is False
    assert algos._is_retryable("") is False


async def test_create_algo_validates_inputs():
    base = dict(user_id="u1", symbol="aapl", side="buy", quantity=10.0, slices=5, duration_minutes=10)
    for bad in (
        {"algo_type": "iceberg"},
        {"quantity": 0}, {"quantity": -1}, {"quantity": float("nan")},
        {"slices": 1}, {"slices": 101}, {"duration_minutes": 0}, {"duration_minutes": 241},
    ):
        with pytest.raises(ValueError):
            algos.create_algo(**{**base, **bad})

    start = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
    snap = algos.snapshot(algos.create_algo(**base, algo_type="twap", now=start))
    assert snap["symbol"] == "AAPL" and snap["status"] == "running"
    assert snap["slices"] == 5 and snap["slice_interval_seconds"] == 120.0
    assert len(snap["children"]) == 5
    assert [c["status"] for c in snap["children"]] == ["pending"] * 5
    dues = [datetime.fromisoformat(c["due_at"]) for c in snap["children"]]
    assert dues[0] == start and dues[-1] == start + timedelta(minutes=8)
    assert all((b - a).total_seconds() == 120.0 for a, b in zip(dues, dues[1:]))
    assert sum(c["quantity"] for c in snap["children"]) == pytest.approx(10.0)
    assert all(c["attempts"] == 0 and c["order_id"] is None and c["retry_at"] is None for c in snap["children"])
    assert snap["next_due_at"] == snap["created_at"] == start.isoformat()
    assert snap["progress_pct"] == 0.0 and snap["filled_quantity"] == 0.0
    assert snap["price"] is None and snap["limit_price"] is None


async def test_register_list_get_cancel_algo_registry():
    uid, other = "user-a", "user-b"
    first = await algos.register_algo(
        user_id=uid, symbol="AAPL", side="buy", quantity=3, slices=3, duration_minutes=1,
        now=datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc),
    )
    second = await algos.register_algo(
        user_id=uid, symbol="MSFT", side="sell", quantity=2, slices=2, duration_minutes=2,
        algo_type="vwap", now=datetime(2026, 1, 5, 14, 31, tzinfo=timezone.utc),
    )
    other_algo = await algos.register_algo(user_id=other, symbol="TSLA", side="buy", quantity=1, slices=2)

    items = await algos.list_algos(uid)
    assert {a["id"] for a in items} == {first["id"], second["id"]}
    assert [a["id"] for a in items] == [second["id"], first["id"]]  # newest first
    assert [a["id"] for a in await algos.list_algos(other)] == [other_algo["id"]]
    # Children are copied in snapshots: mutating one cannot corrupt the registry.
    items[0]["children"][0]["status"] = "hacked"
    fresh = await algos.get_algo(second["id"], uid)
    assert fresh["children"][0]["status"] == "pending"
    assert await algos.get_algo(first["id"], other) is None
    assert await algos.get_algo("missing") is None

    # Only the owner can cancel; canceling marks pending slices canceled.
    assert await algos.cancel_algo(first["id"], other) is None
    canceled = await algos.cancel_algo(first["id"], uid)
    assert canceled["status"] == "canceled" and canceled["error"] == "Canceled by user"
    assert [c["status"] for c in canceled["children"]] == ["canceled"] * 3
    assert canceled["completed_at"] and canceled["next_due_at"] is None
    again = await algos.cancel_algo(first["id"], uid)
    assert again["status"] == "canceled" and again["completed_at"] == canceled["completed_at"]
    assert await algos.cancel_algo("missing", uid) is None
    # The other algos are untouched.
    assert (await algos.get_algo(second["id"], uid))["status"] == "running"
    assert (await algos.get_algo(other_algo["id"], other))["status"] == "running"


def test_algos_new_endpoints_require_auth(client):
    assert client.get("/api/execution/algos").status_code == 401
    assert client.post("/api/execution/algos", json=_algo_body()).status_code == 401
    assert client.delete("/api/execution/algos/algo-x").status_code == 401
    assert client.get("/api/execution/tca").status_code == 401


def test_algos_create_list_isolate_and_cancel(client, acct, quote_state):
    h = acct["headers"]
    r = client.post("/api/execution/algos", json=_algo_body(), headers=h)
    assert r.status_code == 200, r.text
    algo = r.json()["algo"]
    aid = algo["id"]
    assert aid.startswith("algo-") and algo["status"] == "running"
    assert algo["symbol"] == "AAPL" and algo["side"] == "buy" and algo["quantity"] == 10.0
    assert algo["algo_type"] == "twap" and algo["slices"] == 5 and algo["duration_minutes"] == 10
    assert algo["slice_interval_seconds"] == 120.0
    assert algo["filled_quantity"] == 0 and algo["notional_filled"] == 0.0
    assert algo["progress_pct"] == 0.0 and algo["slices_done"] == 0
    assert algo["created_at"] == algo["started_at"] == algo["next_due_at"]
    assert len(algo["children"]) == 5
    assert all(c["status"] == "pending" and c["attempts"] == 0 and c["order_id"] is None for c in algo["children"])
    assert sum(c["quantity"] for c in algo["children"]) == pytest.approx(10.0)
    # Nothing has been sent yet: slices only release when the scheduler advances.
    assert _orders(client, acct) == {}

    listing = client.get("/api/execution/algos", headers=h)
    assert listing.status_code == 200
    body = listing.json()
    assert [a["id"] for a in body["algos"]] == [aid]
    assert body["paper_only"] is True and body["max_slices_per_minute"] == settings.MAX_ORDERS_PER_MINUTE
    assert "Demo (paper)" in body["note"] and "safety guard" in body["note"]

    # Another user neither sees nor can cancel this algo.
    other = _register(client, "ex2")
    assert client.get("/api/execution/algos", headers=other["headers"]).json()["algos"] == []
    assert client.delete(f"/api/execution/algos/{aid}", headers=other["headers"]).status_code == 404

    cancel = client.delete(f"/api/execution/algos/{aid}", headers=h)
    assert cancel.status_code == 200, cancel.text
    canceled = cancel.json()["algo"]
    assert canceled["status"] == "canceled" and canceled["error"] == "Canceled by user"
    assert canceled["completed_at"] is not None and canceled["next_due_at"] is None
    assert [c["status"] for c in canceled["children"]] == ["canceled"] * 5
    # Canceling a terminal algo is idempotent; unknown ids are 404.
    second = client.delete(f"/api/execution/algos/{aid}", headers=h)
    assert second.status_code == 200 and second.json()["algo"]["status"] == "canceled"
    assert client.delete("/api/execution/algos/algo-missing", headers=h).status_code == 404


def test_algos_vwap_profile_from_api(client, acct, quote_state):
    r = client.post(
        "/api/execution/algos",
        json=_algo_body(algo_type="vwap", quantity=10, slices=5, duration_minutes=10),
        headers=acct["headers"],
    )
    assert r.status_code == 200, r.text
    algo = r.json()["algo"]
    qtys = [c["quantity"] for c in algo["children"]]
    assert sum(qtys) == pytest.approx(10.0, abs=1e-6)
    assert qtys[0] > qtys[2] and qtys[-1] > qtys[2]  # heavier open/close
    assert algo["slice_interval_seconds"] == 120.0
    assert algos.vwap_weights(5)[0] > algos.vwap_weights(5)[2]


def test_algos_validation_rejects_bad_schedules(client, acct, quote_state):
    h = acct["headers"]
    bad_bodies = [
        _algo_body(slices=1), _algo_body(slices=101),
        _algo_body(duration_minutes=0), _algo_body(duration_minutes=241),
        _algo_body(quantity=0), _algo_body(algo_type="iceberg"),
        _algo_body(symbol="!!"),
    ]
    for body in bad_bodies:
        assert client.post("/api/execution/algos", json=body, headers=h).status_code == 422, body

    # 1 minute at 5 orders/min cannot fit 6 slices.
    r = client.post("/api/execution/algos", json=_algo_body(duration_minutes=1, slices=6), headers=h)
    assert r.status_code == 400 and "Too many slices" in r.json()["detail"]
    assert "order-rate capacity" in r.json()["detail"]

    # Per-slice quantity cap.
    r = client.post("/api/execution/algos", json=_algo_body(quantity=60_000, slices=5, price=100.0), headers=h)
    assert r.status_code == 400 and "MAX_ORDER_QUANTITY" in r.json()["detail"]
    # Per-slice notional cap: 60 / 5 = 12 units x $100 = $1,200 > $1,000.
    r = client.post("/api/execution/algos", json=_algo_body(quantity=60, slices=5, price=100.0), headers=h)
    assert r.status_code == 400 and "MAX_ORDER_NOTIONAL" in r.json()["detail"]

    # No price available at all -> rejected before registering.
    quote_state["price"] = 0.0
    r = client.post("/api/execution/algos", json=_algo_body(quantity=10, slices=5), headers=h)
    assert r.status_code == 400 and "No price available" in r.json()["detail"]

    # Explicit limit price validates notional without a quote (quote back to 0 is fine).
    r = client.post("/api/execution/algos", json=_algo_body(quantity=10, slices=5, limit_price=99.0), headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["algo"]["limit_price"] == 99.0

    # Failed submissions registered nothing; only the last valid one exists.
    items = client.get("/api/execution/algos", headers=h).json()["algos"]
    assert len(items) == 1 and items[0]["limit_price"] == 99.0
    assert _orders(client, acct) == {}


def test_algos_rejected_on_real_account(client, acct, monkeypatch):
    h = acct["headers"]
    # Choosing Real while the server locks are closed is allowed, but locks the account.
    mode = client.put("/api/execution/account-mode", json={"mode": "real"}, headers=h)
    assert mode.status_code == 200 and mode.json()["mode"] == "real" and mode.json()["saved_mode"] == "real"
    r = client.post("/api/execution/algos", json=_algo_body(price=100.0), headers=h)
    assert r.status_code == 400
    assert "locked" in r.json()["detail"].lower()
    assert client.get("/api/execution/algos", headers=h).status_code == 200
    assert client.get("/api/execution/algos", headers=h).json()["algos"] == []
    # Orders are blocked on the locked Real account too.
    assert client.post("/api/execution/order", json={"symbol": "AAPL", "side": "buy", "quantity": 1}, headers=h).status_code == 400

    # Even if the Real account were unlocked, algos stay Demo/paper-only.
    async def fake_ctx(db, user_id):
        return "real", "real", False, []

    monkeypatch.setattr("app.routers.execution.accounts.mode_context", fake_ctx)
    r = client.post("/api/execution/algos", json=_algo_body(price=100.0), headers=h)
    assert r.status_code == 400
    assert "only available on the Demo (paper) account" in r.json()["detail"]
    assert client.get("/api/execution/algos", headers=h).json()["algos"] == []


# --------------------------------------------------------------------------- #
# Algo engine driven deterministically (no background scheduler in tests)
# --------------------------------------------------------------------------- #
async def test_algo_engine_twap_completes_through_safety_guard(quote_state):
    uid = await _make_user("tw")
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    algo = await algos.register_algo(
        user_id=uid, symbol="AAPL", side="buy", quantity=3, slices=3, duration_minutes=1,
        price=100.0, algo_type="twap", now=t0,
    )
    aid = algo["id"]

    summary = await algos.advance_due_algos(t0, session_factory=AsyncSessionLocal)
    assert summary == {"advanced": 1, "slices_submitted": 1, "filled": 1, "retrying": 0, "halted": 0}
    mid = await algos.get_algo(aid, uid)
    assert mid["status"] == "running" and mid["progress_pct"] == pytest.approx(33.3)
    assert mid["filled_quantity"] == 1.0 and mid["slices_done"] == 1
    assert mid["next_due_at"] == (t0 + timedelta(seconds=20)).isoformat()
    assert [c["status"] for c in mid["children"]] == ["filled", "pending", "pending"]
    assert mid["children"][0]["order_id"] and mid["children"][0]["attempts"] == 1
    assert mid["filled_quantity"] == 1.0

    # Not yet due (19.9s): nothing is released.
    summary = await algos.advance_due_algos(t0 + timedelta(seconds=19.9), session_factory=AsyncSessionLocal)
    assert summary["advanced"] == 0 and (await algos.get_algo(aid, uid))["slices_done"] == 1

    summary = await algos.advance_due_algos(t0 + timedelta(seconds=20), session_factory=AsyncSessionLocal)
    assert summary["filled"] == 1 and summary["advanced"] == 1
    summary = await algos.advance_due_algos(t0 + timedelta(seconds=40), session_factory=AsyncSessionLocal)
    assert summary["filled"] == 1 and summary["advanced"] == 1

    done = await algos.get_algo(aid, uid)
    assert done["status"] == "completed" and done["next_due_at"] is None
    assert done["progress_pct"] == 100.0 and done["slices_done"] == 3
    assert done["filled_quantity"] == pytest.approx(3.0)
    assert done["avg_fill_price"] == pytest.approx(100.0 * (1 + SLIPPAGE), abs=1e-6)
    assert done["notional_filled"] == pytest.approx(3 * 100.02, abs=0.01)
    assert done["completed_at"] is not None
    assert [c["status"] for c in done["children"]] == ["filled"] * 3
    assert [c["order_id"] is not None for c in done["children"]] == [True] * 3

    # Every slice became a real paper order with a deterministic client_order_id.
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(select(Order).where(Order.user_id == uid).order_by(Order.created_at))
        ).scalars().all()
    assert len(rows) == 3
    assert {o.status for o in rows} == {"filled"}
    assert {o.client_order_id for o in rows} == {f"{aid}-{i}-a1" for i in range(3)}
    assert {str(o.id) for o in rows} == {c["order_id"] for c in done["children"]}
    assert all(o.quantity == 1 and o.avg_fill_price == pytest.approx(100.02) for o in rows)
    # The broker position and the DB position agree.
    broker = get_paper_broker(uid)
    assert (await broker.get_positions())[0].quantity == 3
    assert (await broker.get_positions())[0].avg_price == pytest.approx(100.02)
    async with AsyncSessionLocal() as db:
        from app.models.position import Position

        pos = (await db.execute(select(Position).where(Position.user_id == uid, Position.is_open == True))).scalars().all()  # noqa: E712
    assert len(pos) == 1 and pos[0].quantity == 3

    # Further advances are no-ops for a terminal algo.
    summary = await algos.advance_due_algos(t0 + timedelta(minutes=10), session_factory=AsyncSessionLocal)
    assert summary["advanced"] == 0 and (await algos.get_algo(aid, uid))["status"] == "completed"


async def test_algo_engine_retries_rate_limited_slice_then_completes(quote_state):
    uid = await _make_user("rt")
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    algo = await algos.register_algo(
        user_id=uid, symbol="AAPL", side="buy", quantity=3, slices=3, duration_minutes=1,
        price=100.0, algo_type="twap", now=t0,
    )
    aid = algo["id"]
    await algos.advance_due_algos(t0, session_factory=AsyncSessionLocal)

    # Use up the remaining 4 orders of this minute's allowance.
    broker = get_broker("paper", user_id=uid)
    manager = OrderManager(broker=broker)
    for _ in range(4):
        async with AsyncSessionLocal() as db:
            user = await db.get(User, uid)
            res = await manager.place_order(user, db, symbol="AAPL", side="buy", quantity=1, price=100.0)
        assert res["status"] == "filled", res

    # Second slice is due at +20s, but the 6th order in the window hits the rate limit.
    t_due = t0 + timedelta(seconds=20)
    summary = await algos.advance_due_algos(t_due, session_factory=AsyncSessionLocal)
    assert summary == {"advanced": 0, "slices_submitted": 0, "filled": 0, "retrying": 1, "halted": 0}
    state = await algos.get_algo(aid, uid)
    assert state["status"] == "running"
    child = state["children"][1]
    assert child["status"] == "retrying" and child["attempts"] == 1
    assert child["retry_at"] == (t_due + timedelta(seconds=algos.RETRY_DELAY_SECONDS)).isoformat()
    assert "rate limit" in child["last_error"].lower()
    assert state["next_due_at"] == child["retry_at"]
    assert state["filled_quantity"] == 1.0 and state["slices_done"] == 1
    assert state["progress_pct"] == pytest.approx(33.3)

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Order).where(Order.user_id == uid))).scalars().all()
    assert len(rows) == 6  # 1 algo fill + 4 direct fills + 1 guard-rejected attempt
    rejected = next(o for o in rows if o.status == "rejected")
    assert rejected.client_order_id == f"{aid}-1-a1"
    assert "rate limit" in (rejected.reason or "").lower()

    # Before the retry delay elapses nothing is resubmitted.
    summary = await algos.advance_due_algos(t_due + timedelta(seconds=10), session_factory=AsyncSessionLocal)
    assert summary["advanced"] == 0 and (await algos.get_algo(aid, uid))["children"][1]["attempts"] == 1

    # Age all orders out of the sliding one-minute window, then let the retry run.
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(Order)
            .where(Order.user_id == uid)
            .values(created_at=datetime.utcnow() - timedelta(minutes=5))
        )
        await db.commit()

    t_retry = t_due + timedelta(seconds=algos.RETRY_DELAY_SECONDS)
    summary = await algos.advance_due_algos(t_retry, session_factory=AsyncSessionLocal)
    assert summary == {"advanced": 1, "slices_submitted": 1, "filled": 1, "retrying": 0, "halted": 0}
    state = await algos.get_algo(aid, uid)
    child = state["children"][1]
    assert child["status"] == "filled" and child["attempts"] == 2
    assert child["last_error"] is None and child["retry_at"] is None
    assert child["order_id"] is not None
    assert state["status"] == "running" and state["filled_quantity"] == 2.0
    assert state["next_due_at"] == (t0 + timedelta(seconds=40)).isoformat()

    async with AsyncSessionLocal() as db:
        retry_row = (
            await db.execute(select(Order).where(Order.user_id == uid, Order.client_order_id == f"{aid}-1-a2"))
        ).scalar_one_or_none()
    assert retry_row is not None and retry_row.status == "filled"
    assert str(retry_row.id) == child["order_id"]

    # Third slice releases on its normal schedule and the algo completes.
    summary = await algos.advance_due_algos(t0 + timedelta(seconds=40), session_factory=AsyncSessionLocal)
    assert summary["filled"] == 1 and summary["advanced"] == 1
    done = await algos.get_algo(aid, uid)
    assert done["status"] == "completed" and done["progress_pct"] == 100.0
    assert done["filled_quantity"] == pytest.approx(3.0)
    assert [c["status"] for c in done["children"]] == ["filled"] * 3
    assert [c["attempts"] for c in done["children"]] == [1, 2, 1]
    async with AsyncSessionLocal() as db:
        filled = (
            await db.execute(select(Order).where(Order.user_id == uid, Order.status == "filled"))
        ).scalars().all()
    assert len(filled) == 7  # 3 algo slices + 4 direct orders; rejected attempts stay rejected


async def test_algo_engine_halts_on_non_retryable_rejection(quote_state):
    uid = await _make_user("hl")
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    # 30 / 2 = 15 units at $100 = $1,500 per slice > MAX_ORDER_NOTIONAL ($1,000).
    algo = await algos.register_algo(
        user_id=uid, symbol="AAPL", side="buy", quantity=30, slices=2, duration_minutes=1,
        price=100.0, algo_type="twap", now=t0,
    )
    aid = algo["id"]
    summary = await algos.advance_due_algos(t0, session_factory=AsyncSessionLocal)
    assert summary["halted"] == 1 and summary["retrying"] == 0 and summary["filled"] == 0
    state = await algos.get_algo(aid, uid)
    assert state["status"] == "halted"
    assert state["error"].startswith("Slice 1 rejected:")
    assert "MAX_ORDER_NOTIONAL" in state["error"]
    assert state["completed_at"] is not None
    first, second = state["children"]
    assert first["status"] == "rejected" and "MAX_ORDER_NOTIONAL" in first["reason"]
    assert first["attempts"] == 1 and second["status"] == "pending"
    assert state["progress_pct"] == pytest.approx(50.0)

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Order).where(Order.user_id == uid))).scalars().all()
    assert len(rows) == 1 and rows[0].status == "rejected" and rows[0].client_order_id == f"{aid}-0-a1"
    assert "MAX_ORDER_NOTIONAL" in rows[0].reason

    # Halted algos never release another slice.
    summary = await algos.advance_due_algos(t0 + timedelta(minutes=5), session_factory=AsyncSessionLocal)
    assert summary["advanced"] == 0 and summary["halted"] == 0 and summary["retrying"] == 0
    async with AsyncSessionLocal() as db:
        count = len((await db.execute(select(Order).where(Order.user_id == uid))).scalars().all())
    assert count == 1


async def test_algo_engine_marks_missing_account_halted(quote_state):
    t0 = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
    algo = await algos.register_algo(
        user_id="no-such-user", symbol="AAPL", side="buy", quantity=2, slices=2, duration_minutes=1, now=t0,
    )
    summary = await algos.advance_due_algos(t0, session_factory=AsyncSessionLocal)
    assert summary["halted"] == 1 and summary["advanced"] == 0
    state = await algos.get_algo(algo["id"])
    assert state["status"] == "halted" and state["error"] == "Account no longer exists"
    assert state["completed_at"] is not None and state["children"][0]["status"] == "pending"
    summary = await algos.advance_due_algos(t0 + timedelta(minutes=5), session_factory=AsyncSessionLocal)
    assert summary["halted"] == 0


async def test_algo_engine_cancel_stops_future_slices(quote_state):
    uid = await _make_user("cn")
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    algo = await algos.register_algo(
        user_id=uid, symbol="AAPL", side="buy", quantity=3, slices=3, duration_minutes=1,
        price=100.0, algo_type="twap", now=t0,
    )
    aid = algo["id"]
    await algos.advance_due_algos(t0, session_factory=AsyncSessionLocal)

    canceled = await algos.cancel_algo(aid, uid)
    assert canceled["status"] == "canceled" and canceled["error"] == "Canceled by user"
    assert [c["status"] for c in canceled["children"]] == ["filled", "canceled", "canceled"]
    assert canceled["filled_quantity"] == 1.0 and canceled["slices_done"] == 1
    assert canceled["progress_pct"] == pytest.approx(33.3)
    assert canceled["next_due_at"] is None and canceled["completed_at"] is not None

    summary = await algos.advance_due_algos(t0 + timedelta(seconds=40), session_factory=AsyncSessionLocal)
    assert summary["advanced"] == 0 and summary["filled"] == 0
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Order).where(Order.user_id == uid))).scalars().all()
    assert len(rows) == 1  # the already-filled first slice is untouched
    state = await algos.get_algo(aid, uid)
    assert state["status"] == "canceled" and state["filled_quantity"] == 1.0
    assert [c["status"] for c in state["children"]] == ["filled", "canceled", "canceled"]


async def test_algo_scheduler_starts_idempotently_and_stops(quote_state):
    task = algos.start_scheduler()
    assert task is not None and not task.done()
    assert algos.start_scheduler() is task
    await asyncio.sleep(0)  # let the first tick run (no algos -> harmless)
    await algos.stop_scheduler()
    assert algos._scheduler_task is None
    assert task.done() and task.cancelled()
    # Calling stop again is safe.
    await algos.stop_scheduler()


# =========================================================================== #
# 5. Transaction cost analysis
# =========================================================================== #
def test_tca_empty_and_limit_bounds(client, acct):
    h = acct["headers"]
    assert client.get("/api/execution/tca?limit=5", headers=h).status_code == 422
    assert client.get("/api/execution/tca?limit=501", headers=h).status_code == 422
    r = client.get("/api/execution/tca?limit=10", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    summary = body["summary"]
    assert summary["n_filled_orders"] == 0 and summary["n_covered"] == 0 and summary["n_uncovered"] == 0
    assert summary["coverage_pct"] == 0.0
    for key in (
        "total_notional", "total_shortfall_cost", "total_fees", "avg_shortfall_bps",
        "median_shortfall_bps", "p90_shortfall_bps", "worst_shortfall_bps", "best_shortfall_bps", "all_in_bps",
    ):
        assert summary[key] == 0.0, key
    assert summary["by_order_type"] == [] and body["orders"] == []
    assert "reference price captured at order placement" in body["method"]
    assert "Simulated paper fills" in body["note"]


def test_tca_implementation_shortfall_math_and_uncovered_orders(client, acct, quote_state):
    h = acct["headers"]

    # 1) Market buy 2 @ quote 100 -> fill 100.02 (2 bps worse), fee 0.02.
    r1 = _order(client, acct, quantity=2, order_type="market", side="buy")
    assert r1.status_code == 200 and r1.json()["status"] == "filled", r1.text
    oid1 = r1.json()["order_id"]

    # 2) Resting limit buy 2 @ 99 -> reference = limit 99, fill 99 (0 bps), fee 0.0198.
    r2 = _order(client, acct, quantity=2, order_type="limit", limit_price=99.0, side="buy")
    assert r2.status_code == 200 and r2.json()["status"] == "new", r2.text
    oid2 = r2.json()["order_id"]
    quote_state["price"] = 99.0
    assert client.get("/api/execution/account", headers=h).status_code == 200

    # 3) Market sell 2 @ quote 101 -> fill 100.9798 (2 bps worse for a seller), fee 0.0202.
    quote_state["price"] = 101.0
    r3 = _order(client, acct, quantity=2, order_type="market", side="sell")
    assert r3.status_code == 200 and r3.json()["status"] == "filled", r3.text
    oid3 = r3.json()["order_id"]

    r = client.get("/api/execution/tca", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    summary = body["summary"]
    assert summary["n_filled_orders"] == 3 and summary["n_covered"] == 3 and summary["n_uncovered"] == 0
    assert summary["coverage_pct"] == 100.0
    assert summary["total_notional"] == pytest.approx(600.0, abs=0.01)
    assert summary["total_shortfall_cost"] == pytest.approx(0.0804, abs=1e-4)
    assert summary["total_fees"] == pytest.approx(0.06, abs=1e-4)
    assert summary["avg_shortfall_bps"] == pytest.approx(1.34, abs=0.01)
    assert summary["median_shortfall_bps"] == pytest.approx(2.0)
    assert summary["p90_shortfall_bps"] == pytest.approx(2.0)
    assert summary["worst_shortfall_bps"] == pytest.approx(2.0)
    assert summary["best_shortfall_bps"] == pytest.approx(0.0)
    assert summary["all_in_bps"] == pytest.approx(2.34, abs=0.01)

    by_type = {row["order_type"]: row for row in summary["by_order_type"]}
    assert set(by_type) == {"limit", "market"}
    limit_bucket = by_type["limit"]
    assert limit_bucket["count"] == 1 and limit_bucket["notional"] == pytest.approx(198.0)
    assert limit_bucket["shortfall_cost"] == pytest.approx(0.0) and limit_bucket["shortfall_bps"] == 0.0
    market_bucket = by_type["market"]
    assert market_bucket["count"] == 2 and market_bucket["notional"] == pytest.approx(402.0, abs=0.01)
    assert market_bucket["shortfall_cost"] == pytest.approx(0.0804, abs=1e-4)
    assert market_bucket["shortfall_bps"] == pytest.approx(2.0, abs=0.01)

    entries = {e["order_id"]: e for e in body["orders"]}
    assert set(entries) == {oid1, oid2, oid3}
    buy_mkt = entries[oid1]
    assert buy_mkt["side"] == "buy" and buy_mkt["order_type"] == "market"
    assert buy_mkt["reference_price"] == pytest.approx(100.0)
    assert buy_mkt["fill_price"] == pytest.approx(100.02)
    assert buy_mkt["shortfall_bps"] == pytest.approx(2.0) and buy_mkt["cost"] == pytest.approx(0.04, abs=1e-4)
    assert buy_mkt["fee"] == pytest.approx(0.02) and buy_mkt["broker"] == "paper"
    assert buy_mkt["notional"] == pytest.approx(200.04) and buy_mkt["quantity"] == 2

    rest_limit = entries[oid2]
    assert rest_limit["order_type"] == "limit" and rest_limit["reference_price"] == pytest.approx(99.0)
    assert rest_limit["fill_price"] == pytest.approx(99.0) and rest_limit["shortfall_bps"] == 0.0
    assert rest_limit["cost"] == 0.0 and rest_limit["fee"] == pytest.approx(0.0198)

    sell_mkt = entries[oid3]
    assert sell_mkt["side"] == "sell" and sell_mkt["reference_price"] == pytest.approx(101.0)
    assert sell_mkt["fill_price"] == pytest.approx(100.9798)
    # Selling below the reference is positive (worse) shortfall.
    assert sell_mkt["shortfall_bps"] == pytest.approx(2.0)
    assert sell_mkt["cost"] == pytest.approx(0.0404, abs=1e-4) and sell_mkt["fee"] == pytest.approx(0.0202)

    # A legacy filled order with no stored raw/reference counts as uncovered.
    legacy_id = client.portal.call(_insert_legacy_fill, acct["id"])
    body2 = client.get("/api/execution/tca", headers=h).json()
    s2 = body2["summary"]
    assert s2["n_filled_orders"] == 4 and s2["n_covered"] == 3 and s2["n_uncovered"] == 1
    assert s2["coverage_pct"] == 75.0
    assert s2["total_notional"] == pytest.approx(600.0, abs=0.01)
    assert s2["total_fees"] == pytest.approx(0.06, abs=1e-4)
    assert s2["avg_shortfall_bps"] == pytest.approx(1.34, abs=0.01)
    assert legacy_id not in {e["order_id"] for e in body2["orders"]}
    assert len(body2["orders"]) == 3
