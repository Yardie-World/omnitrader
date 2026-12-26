"""Regression tests for the full-site hardening pass.

Covers forex pair validation + configured leverage, backtest capital/params
bounds, sentiment/council input validation and SQLite busy-timeout wiring.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app import database
from app.config import get_settings
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    suffix = uuid.uuid4().hex[:10]
    username = f"hard_{suffix}"
    password = "Str0ngPass!2026"
    reg = client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": password},
    )
    assert reg.status_code == 200, reg.text
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_forex_pairs_reject_non_forex_symbols(client, auth):
    for bad in ("BADPAIR", "AAPL", "BTCUSDT", "BAD!!"):
        resp = client.get(f"/api/forex/quote/{bad}", headers=auth)
        assert resp.status_code == 400, (bad, resp.status_code, resp.text)
        hist = client.get(
            f"/api/forex/history/{bad}", params={"start": "2024-01-01", "end": "2024-01-05"}, headers=auth
        )
        assert hist.status_code == 400, (bad, hist.status_code, hist.text)


def test_forex_pairs_uses_configured_leverage(client, auth):
    resp = client.get("/api/forex/pairs", headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["max_leverage"] == get_settings().DEFAULT_FOREX_LEVERAGE


def test_backtest_capital_and_params_bounds(client, auth):
    base = {
        "name": "bounds",
        "engine": "builtin",
        "strategy": "ma_cross",
        "start_date": "2025-01-01",
        "end_date": "2025-02-01",
        "assets": ["AAPL"],
    }
    huge = client.post("/api/backtest/run", headers=auth, json={**base, "initial_capital": 1e308})
    assert huge.status_code == 422, huge.text

    big_params = client.post(
        "/api/backtest/run", headers=auth, json={**base, "initial_capital": 100000, "params": {"blob": "x" * 9000}}
    )
    assert big_params.status_code == 400, big_params.text

    deep: dict = {"a": 1}
    for _ in range(6):
        deep = {"n": deep}
    too_deep = client.post(
        "/api/backtest/run", headers=auth, json={**base, "initial_capital": 100000, "params": deep}
    )
    assert too_deep.status_code == 400, too_deep.text

    raw_nan = (
        '{"name":"nan","engine":"builtin","strategy":"ma_cross","start_date":"2025-01-01",'
        '"end_date":"2025-02-01","initial_capital":100000,"assets":["AAPL"],'
        '"params":{"threshold":NaN}}'
    )
    nan_params = client.post(
        "/api/backtest/run", content=raw_nan, headers={**auth, "Content-Type": "application/json"}
    )
    assert nan_params.status_code == 400, nan_params.text

    wf_huge = client.post(
        "/api/backtest/walk-forward",
        headers=auth,
        json={
            "symbol": "AAPL",
            "strategy": "hybrid",
            "start_date": "2022-01-01",
            "initial_capital": 1e308,
        },
    )
    assert wf_huge.status_code == 422, wf_huge.text


def test_sentiment_and_council_input_validation(client, auth):
    bad = client.post(
        "/api/sentiment/analyze", headers=auth, json={"asset": "BAD!!", "text": "hello", "source": "test"}
    )
    assert bad.status_code == 422, bad.text
    bad_batch = client.post(
        "/api/sentiment/batch", headers=auth, json={"asset": "BAD!!", "headlines": ["hello"]}
    )
    assert bad_batch.status_code == 422, bad_batch.text
    bad_hist = client.get("/api/sentiment/history/BAD!!", headers=auth)
    assert bad_hist.status_code == 400, bad_hist.text
    long_hist = client.get(f"/api/sentiment/history/{'A' * 40}", headers=auth)
    assert long_hist.status_code == 400, long_hist.text

    bad_interval = client.get(
        "/api/council/track-record", headers=auth, params={"interval": "bogus"}
    )
    assert bad_interval.status_code == 400, bad_interval.text


def test_sqlite_busy_timeout_hook_registered():
    assert database.engine.sync_engine.dialect.name == "sqlite"
    assert event.contains(database.engine.sync_engine, "connect", database._set_sqlite_pragmas)
