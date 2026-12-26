import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    client.post("/api/auth/register", json={"username": "tester", "email": "tester@example.com", "password": "Secret12345"})
    resp = client.post("/api/auth/login", json={"username": "tester", "password": "Secret12345"})
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_meta(client):
    r = client.get("/api/meta")
    assert r.status_code == 200
    assert "ensemble" in r.json()["agents"]


def test_register_login_me(client, auth):
    r = client.get("/api/auth/me", headers=auth)
    assert r.status_code == 200
    assert r.json()["username"] == "tester"


def test_unauthorized_blocked(client):
    r = client.get("/api/dashboard/metrics")
    assert r.status_code == 401


def test_quote(client, auth):
    r = client.get("/api/market/quote?symbol=AAPL", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["price"] > 0
    assert "change_pct" in body


def test_crypto_path_accepts_slashed_symbol(client, auth):
    # BTC/USDT must be routable even though it contains a slash (regression:
    # the path param used to reject it and fall through to a 404).
    r = client.get("/api/crypto/price/BTC/USDT", headers=auth)
    assert r.status_code == 200
    assert r.json()["symbol"] == "BTC/USDT"


def test_stock_and_forex_path_symbols(client, auth):
    assert client.get("/api/stocks/quote/AAPL", headers=auth).status_code == 200
    assert client.get("/api/forex/quote/EURUSD", headers=auth).status_code == 200


def test_market_overview_returns_all_requested(client, auth):
    r = client.get("/api/market/overview?symbols=AAPL,MSFT,EURUSD", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 3
    assert set(body["quotes"]) == {"AAPL", "MSFT", "EURUSD"}


def test_dev_secret_is_persistent_and_stable(monkeypatch, tmp_path):
    import app.config as config

    target = tmp_path / "secret_key"
    monkeypatch.setattr(config, "_DEV_SECRET_FILE", target)
    first = config._load_or_create_dev_secret()
    assert first and len(first) >= 32
    assert target.exists()
    assert config._load_or_create_dev_secret() == first


def test_signal(client, auth):
    r = client.get("/api/signals/AAPL", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["action"] in ("BUY", "SELL", "HOLD")
    assert 0 <= body["confidence"] <= 1


def test_agent_lifecycle(client, auth):
    types = client.get("/api/agents/types", headers=auth).json()
    assert any(t["type"] == "ensemble" for t in types)

    created = client.post(
        "/api/agents/create",
        json={"name": "Test Ensemble", "agent_type": "ensemble", "config": {"symbol": "AAPL"}},
        headers=auth,
    ).json()
    agent_id = created["id"]

    sig = client.post(f"/api/agents/{agent_id}/signal", json={"symbol": "AAPL"}, headers=auth)
    assert sig.status_code == 200
    assert "signal" in sig.json()

    listing = client.get("/api/agents", headers=auth).json()
    assert any(a["id"] == agent_id for a in listing)

    updated = client.patch(
        f"/api/agents/{agent_id}",
        json={"name": "Configured Ensemble", "config": {"tickers": ["MSFT"], "use_llm": True}},
        headers=auth,
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Configured Ensemble"
    assert updated.json()["config"]["tickers"] == ["MSFT"]
    assert updated.json()["config"]["use_llm"] is True

    assert client.delete(f"/api/agents/{agent_id}", headers=auth).status_code == 200


def test_quick_backtest(client, auth):
    r = client.get("/api/backtest/quick?symbol=AAPL&strategy=ensemble", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert "sharpe" in body and "max_drawdown_pct" in body


def test_backtest_run_and_result(client, auth):
    payload = {
        "name": "pytest run",
        "engine": "builtin",
        "strategy": "ensemble",
        "start_date": "2018-01-01",
        "end_date": "2024-01-01",
        "initial_capital": 100000,
        "assets": ["AAPL"],
        "params": {},
    }
    r = client.post("/api/backtest/run", json=payload, headers=auth)
    assert r.status_code == 200
    bt_id = r.json()["backtest_id"]
    result = client.get(f"/api/backtest/result/{bt_id}", headers=auth)
    assert result.status_code == 200


def test_sentiment_and_portfolio(client, auth):
    s = client.post("/api/sentiment/analyze", json={"asset": "AAPL", "text": "Strong earnings beat, guidance raised"}, headers=auth)
    assert s.status_code == 200
    assert s.json()["compound"] > 0

    a = client.get("/api/portfolio/analytics", headers=auth)
    assert a.status_code == 200

    o = client.post(
        "/api/portfolio/optimize",
        json={"method": "risk_parity", "assets": ["AAPL", "MSFT", "GOOGL"], "start_date": "2022-01-01"},
        headers=auth,
    )
    assert o.status_code == 200
    assert abs(sum(o.json()["weights"].values()) - 1.0) < 0.01


def test_precision_endpoint(client, auth):
    r = client.get("/api/backtest/precision?symbol=BTC/USDT&horizon=5", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert "summary" in body and "buckets" in body


def test_hybrid_backtest_default(client, auth):
    r = client.get("/api/backtest/quick?symbol=NVDA", headers=auth)
    assert r.status_code == 200
    assert r.json()["strategy"] == "hybrid"


def test_execution_flow(client, auth):
    status = client.get("/api/execution/status", headers=auth)
    assert status.status_code == 200
    assert status.json()["broker"] == "paper"

    acct = client.get("/api/execution/account", headers=auth).json()
    assert acct["equity"] > 0

    order = client.post(
        "/api/execution/order",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "stock"},
        headers=auth,
    )
    assert order.status_code == 200
    assert order.json()["status"] == "filled"

    orders = client.get("/api/execution/orders", headers=auth).json()
    assert any(o["symbol"] == "AAPL" for o in orders)


def test_execution_rejects_oversized_order(client, auth):
    # 10% of a 100k book with a 5% cap -> rejected by risk manager
    r = client.post(
        "/api/execution/order",
        json={"symbol": "MSFT", "side": "buy", "quantity": 1000, "asset_class": "stock"},
        headers=auth,
    )
    assert r.status_code == 400


def test_broker_catalog(client, auth):
    r = client.get("/api/execution/brokers", headers=auth)
    assert r.status_code == 200
    names = [b["name"] for b in r.json()["available"]]
    for expected in ("paper", "alpaca", "ccxt", "oanda", "deriv"):
        assert expected in names


def test_llm_status(client, auth):
    r = client.get("/api/llm/status", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert "provider" in body and "available" in body


def test_models_and_prediction_endpoints(client, auth):
    assert client.get("/api/models", headers=auth).status_code == 200
    venues = client.get("/api/prediction/venues", headers=auth)
    assert venues.status_code == 200
    markets = client.get("/api/prediction/markets?limit=5", headers=auth)
    assert markets.status_code == 200
    assert len(markets.json()) > 0


def test_invalid_symbol_market_returns_400(client, auth):
    r = client.get("/api/market/quote", params={"symbol": "AAPL;rm -rf /"}, headers=auth)
    assert r.status_code == 400


def test_unknown_api_route_returns_404(client):
    # The SPA fallback must not turn a missing API route into index.html.
    r = client.get("/api/this-route-does-not-exist")
    assert r.status_code == 404


def test_spa_is_served_from_api_when_built(client):
    from pathlib import Path

    index = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "index.html"
    r = client.get("/")
    if index.exists():
        assert r.status_code == 200
        assert 'id="root"' in r.text
    else:
        assert r.status_code == 404


def test_backtest_rejects_invalid_asset(client, auth):
    r = client.post(
        "/api/backtest/run",
        json={
            "name": "bad",
            "engine": "builtin",
            "strategy": "hybrid",
            "start_date": "2022-01-01",
            "end_date": "2023-01-01",
            "initial_capital": 100000,
            "assets": ["../../etc/passwd"],
            "params": {},
        },
        headers=auth,
    )
    assert r.status_code == 400


def test_risk_analytics(client, auth):
    # Ensure at least one position exists, then pull risk analytics.
    client.post(
        "/api/portfolio/positions",
        json={"asset": "AAPL", "asset_class": "stock", "side": "long", "quantity": 5, "entry_price": 100},
        headers=auth,
    )
    r = client.get("/api/portfolio/risk-analytics", headers=auth)
    assert r.status_code in (200, 400)


# --------------------------------------------------------------------------- #
# Safety / hardening
# --------------------------------------------------------------------------- #
def test_safety_defaults_are_paper_and_unarmed(client, auth):
    r = client.get("/api/execution/safety", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["armed"] is False
    assert body["paper_only"] is True
    assert body["kill_switch"] is False
    assert body["limits"]["max_order_notional"] > 0


def test_portfolio_position_respects_safety_cap(client, auth):
    # The portfolio endpoint must not bypass the safety caps.
    r = client.post(
        "/api/portfolio/positions",
        json={"asset": "AAPL", "asset_class": "stock", "side": "long", "quantity": 10000, "entry_price": 100},
        headers=auth,
    )
    assert r.status_code == 400


def test_invalid_symbol_rejected(client, auth):
    r = client.post(
        "/api/execution/preview",
        json={"symbol": "AAPL;rm -rf /", "side": "buy", "quantity": 1},
        headers=auth,
    )
    assert r.status_code == 422  # Pydantic pattern rejects it before any URL is built


def test_preview_allows_small_paper_order(client, auth):
    r = client.post("/api/execution/preview", json={"symbol": "AAPL", "side": "buy", "quantity": 1}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is True
    assert body["metrics"]["is_live"] is False


def test_preview_blocks_oversized_order(client, auth):
    r = client.post("/api/execution/preview", json={"symbol": "AAPL", "side": "buy", "quantity": 10000}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("MAX_ORDER_NOTIONAL" in reason or "exceeds" in reason for reason in body["reasons"])


def test_preview_blocks_short_when_disabled(client, auth):
    r = client.post("/api/execution/preview", json={"symbol": "TSLA", "side": "sell", "quantity": 1}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("shorting" in reason.lower() for reason in body["reasons"])


def test_preview_blocks_low_confidence_agent(client, auth):
    r = client.post(
        "/api/execution/preview",
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "is_agent": True, "confidence": 0.1},
        headers=auth,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("confidence" in reason.lower() for reason in body["reasons"])


def test_kill_switch_blocks_orders(client, auth, monkeypatch):
    from app.services import safety

    monkeypatch.setattr(safety.settings, "KILL_SWITCH", True)
    r = client.post("/api/execution/preview", json={"symbol": "AAPL", "side": "buy", "quantity": 1}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("kill switch" in reason.lower() for reason in body["reasons"])


def test_kill_switch_requires_superuser(client, auth):
    r = client.post("/api/execution/kill-switch", json={"active": True, "reason": "test"}, headers=auth)
    assert r.status_code == 403


def test_live_not_armed_blocks(client, auth, monkeypatch):
    from app.services import safety
    import app.services.execution.manager as mgr
    from app.services.execution.base import AccountSnapshot

    class StubBroker:
        name = "alpaca"

        async def get_account(self):
            return AccountSnapshot(cash=100000, equity=100000, buying_power=100000, broker="alpaca")

        async def get_positions(self):
            return []

        async def submit_order(self, req):
            raise AssertionError("should not submit when unarmed")

    monkeypatch.setattr(mgr, "get_broker", lambda *a, **k: StubBroker())
    monkeypatch.setattr(safety.settings, "BROKER", "alpaca")
    monkeypatch.setattr(safety.settings, "ALPACA_BASE_URL", "https://api.alpaca.markets")  # real-money endpoint
    monkeypatch.setattr(safety.settings, "PAPER_ONLY", True)
    r = client.post("/api/execution/preview", json={"symbol": "AAPL", "side": "buy", "quantity": 1}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("not armed" in reason.lower() for reason in body["reasons"])


def test_idempotent_client_order_id(client, auth):
    payload = {"symbol": "AAPL", "side": "buy", "quantity": 1, "client_order_id": "idem-1"}
    first = client.post("/api/execution/order", json=payload, headers=auth).json()
    second = client.post("/api/execution/order", json=payload, headers=auth).json()
    assert second.get("idempotent") is True
    assert first["order_id"] == second["order_id"]


def test_weak_password_rejected(client):
    r = client.post("/api/auth/register", json={"username": "weakling", "email": "weak@example.com", "password": "short1"})
    assert r.status_code == 400


def test_security_headers_present(client):
    r = client.get("/api/health")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"
