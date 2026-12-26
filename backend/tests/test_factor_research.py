"""Factor research endpoint (built-in factor engine; no network)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import qlib_engine


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth(client):
    name = "fr_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


async def _fake_run_backtest(self, **kwargs):
    return {"strategy": "ensemble", "total_return_pct": 12.5, "sharpe": 1.1, "max_drawdown_pct": -8.0}


async def _fake_alpha(self, **kwargs):
    return [{"factor": "momentum_20", "ic": 0.05, "mean_ic": 0.04, "ir": 0.6, "correlation": "positive"}]


def test_factor_requires_auth(client):
    r = client.post("/api/backtest/factor", json={"symbol": "AAPL"})
    assert r.status_code == 401


def test_factor_rejects_unknown_model(client, auth):
    r = client.post("/api/backtest/factor", json={"symbol": "AAPL", "model": "nope"}, headers=auth)
    assert r.status_code == 400


def test_factor_rejects_bad_symbol(client, auth):
    r = client.post("/api/backtest/factor", json={"symbol": "!!", "model": "LGBModel"}, headers=auth)
    assert r.status_code == 400


def test_factor_returns_backtest_and_factors(client, auth, monkeypatch):
    monkeypatch.setattr(qlib_engine.QlibEngine, "run_backtest", _fake_run_backtest)
    monkeypatch.setattr(qlib_engine.QlibEngine, "alpha_discovery", _fake_alpha)
    r = client.post(
        "/api/backtest/factor",
        json={"symbol": "AAPL", "start_date": "2022-01-01", "end_date": "2024-01-01", "model": "LGBModel"},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "AAPL"
    assert body["backtest"]["total_return_pct"] == 12.5
    assert body["factors"][0]["factor"] == "momentum_20"
    assert "information coefficient" in body["method"]


def test_factor_handles_empty_factors(client, auth, monkeypatch):
    monkeypatch.setattr(qlib_engine.QlibEngine, "run_backtest", _fake_run_backtest)

    async def _empty(self, **kwargs):
        return []

    monkeypatch.setattr(qlib_engine.QlibEngine, "alpha_discovery", _empty)
    r = client.post("/api/backtest/factor", json={"symbol": "AAPL", "model": "LGBModel"}, headers=auth)
    assert r.status_code == 400
    assert "Not enough history" in r.json()["detail"]
