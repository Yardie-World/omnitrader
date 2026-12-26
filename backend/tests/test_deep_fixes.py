"""Regression tests for the Phase 3 security/robustness fixes.

Covers trusted-proxy IP resolution, CSP/logging/metrics hardening, credential
writer concurrency, preference/schema validation, auth/password policy edge
cases, NaN/Inf hardening in execution and risk maths, order idempotency under
concurrency, asset-class tracking, SSRF/IP/DNS validation, WebSocket input
validation, endpoint bounds, and fail-fast startup/seed behaviour.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import socket
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect

from app import main as main_mod
from app import middleware as mw
from app.config import get_settings
from app.database import AsyncSessionLocal
from app.main import app
from app.models.order import Order
from app.routers import auth as auth_router
from app.routers.settings import _sanitize
from app.services import connections
from app.services import llm_client as llm_mod
from app.services import risk_manager as risk_mod
from app.services import safety
from app.services.execution import manager as mgr_mod
from app.services.execution.base import (
    AccountSnapshot,
    Broker,
    OrderRequest,
    OrderResult,
    PositionSnapshot,
)
from app.services.execution.manager import OrderManager
from app.services.execution.paper import PaperBroker
from app.services.llm_providers import validate_base_url
from app.services.market_data import MarketDataService
from app.services.risk_manager import RiskManager
from app.utils import security as security_mod
from app.utils.security import (
    client_ip_from_request,
    mask_secret,
    validate_password_strength,
)

TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"


# --------------------------------------------------------------------------- #
# Helpers / fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def user(client):
    return _make_user(client, "deep")


def _make_user(client: TestClient, prefix: str = "user") -> dict:
    suffix = uuid.uuid4().hex[:10]
    username = f"{prefix}_{suffix}"
    email = f"{username}@example.com"
    password = "Str0ngPass!2026"
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    login = client.post("/api/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return {
        "id": data["id"],
        "username": username,
        "email": email,
        "password": password,
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"},
    }


def _sql(query: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()


def _make_request(peer="127.0.0.1", headers: dict | None = None, path: str = "/api/health", query: str = "") -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": raw_headers,
        "client": (peer, 12345) if peer is not None else None,
        "server": ("testserver", 80),
    }
    return Request(scope)


def _expect_ws_close(client: TestClient, url: str, code: int = 1008) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(url) as ws:
            ws.receive_json()
    assert exc.value.code == code


# --------------------------------------------------------------------------- #
# Trusted proxy / client IP resolution
# --------------------------------------------------------------------------- #
def test_client_ip_resolution_respects_trusted_proxies(monkeypatch):
    monkeypatch.setattr(security_mod.settings, "TRUSTED_PROXIES", "127.0.0.1,::1")

    # A direct public peer cannot spoof proxy headers.
    spoofed = _make_request(
        "203.0.113.9",
        {"X-Real-IP": "198.51.100.7", "X-Forwarded-For": "198.51.100.8"},
    )
    assert client_ip_from_request(spoofed) == "203.0.113.9"

    # A trusted loopback proxy's X-Real-IP is honoured.
    trusted = _make_request("127.0.0.1", {"X-Real-IP": "198.51.100.7"})
    assert client_ip_from_request(trusted) == "198.51.100.7"

    # Without X-Real-IP, the right-most valid X-Forwarded-For entry is used.
    xff = _make_request(
        "127.0.0.1",
        {"X-Forwarded-For": "203.0.113.5, 198.51.100.7, not-an-ip"},
    )
    assert client_ip_from_request(xff) == "198.51.100.7"

    # Invalid X-Real-IP falls back to XFF; mapped/bracketed IPv6 is normalised.
    fallback = _make_request(
        "127.0.0.1",
        {"X-Real-IP": "not-an-ip", "X-Forwarded-For": "203.0.113.5, 198.51.100.9"},
    )
    assert client_ip_from_request(fallback) == "198.51.100.9"
    mapped = _make_request("127.0.0.1", {"X-Real-IP": "[::ffff:198.51.100.10]:443"})
    assert client_ip_from_request(mapped) == "198.51.100.10"

    # All invalid header values collapse to the socket peer.
    invalid = _make_request("127.0.0.1", {"X-Real-IP": "bad", "X-Forwarded-For": "bad, worse"})
    assert client_ip_from_request(invalid) == "127.0.0.1"
    assert client_ip_from_request(_make_request(None)) == "unknown"

    # Custom CIDR list; invalid entries are ignored; loopback is no longer trusted.
    monkeypatch.setattr(security_mod.settings, "TRUSTED_PROXIES", "not-a-cidr, 10.0.0.0/8")
    assert (
        client_ip_from_request(_make_request("10.1.2.3", {"X-Real-IP": "198.51.100.20"}))
        == "198.51.100.20"
    )
    assert (
        client_ip_from_request(_make_request("127.0.0.1", {"X-Real-IP": "198.51.100.20"}))
        == "127.0.0.1"
    )

    # Auth lockout keys and rate-limit identity use the same resolved IP.
    monkeypatch.setattr(security_mod.settings, "TRUSTED_PROXIES", "127.0.0.1")
    trusted_req = _make_request("127.0.0.1", {"X-Real-IP": "198.51.100.30"})
    assert auth_router._lock_key("Alice", trusted_req) == "alice:198.51.100.30"
    direct_req = _make_request("203.0.113.9", {"X-Real-IP": "198.51.100.30"})
    assert auth_router._lock_key("Alice", direct_req) == "alice:203.0.113.9"
    assert mw.RateLimitMiddleware._client_ip(trusted_req) == "198.51.100.30"


# --------------------------------------------------------------------------- #
# Middleware: logging, CSP, metrics auth
# --------------------------------------------------------------------------- #
def test_request_logging_omits_query_string(client, monkeypatch):
    calls: list[tuple[str, dict]] = []
    fake_logger = SimpleNamespace(info=lambda event, **kwargs: calls.append((event, kwargs)))
    monkeypatch.setattr(mw, "logger", fake_logger)

    resp = client.get("/api/meta?token=super-secret-token-123&api_key=another-secret")
    assert resp.status_code == 200
    assert calls
    event, kwargs = calls[-1]
    assert event == "request"
    assert kwargs["path"] == "/api/meta"
    assert "token" not in kwargs
    blob = json.dumps(kwargs)
    assert "super-secret-token-123" not in blob
    assert "another-secret" not in blob


def test_health_probes_are_not_request_logged(client, monkeypatch):
    calls: list[tuple[str, dict]] = []
    fake_logger = SimpleNamespace(info=lambda event, **kwargs: calls.append((event, kwargs)))
    monkeypatch.setattr(mw, "logger", fake_logger)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ready").status_code == 200
    assert calls == []


def test_csp_header_matches_policy(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("content-security-policy") == mw.CSP_POLICY
    assert "default-src 'self'" in resp.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"


def test_metrics_endpoint_requires_token_for_untrusted_peer(client, monkeypatch):
    monkeypatch.setattr(main_mod.settings, "METRICS_TOKEN", "")
    assert client.get("/api/metrics").status_code == 403

    monkeypatch.setattr(main_mod.settings, "METRICS_TOKEN", "metrics-secret-token")
    assert client.get("/api/metrics").status_code == 403
    assert client.get("/api/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert client.get("/api/metrics", headers={"X-Metrics-Token": "wrong"}).status_code == 403
    assert client.get("/api/metrics", headers={"Authorization": "Bearer metrics-secret-token"}).status_code == 200
    assert client.get("/api/metrics", headers={"X-Metrics-Token": "metrics-secret-token"}).status_code == 200


def test_metrics_authorized_helper_private_network_and_proxy(monkeypatch):
    monkeypatch.setattr(main_mod.settings, "METRICS_TOKEN", "")
    monkeypatch.setattr(security_mod.settings, "TRUSTED_PROXIES", "127.0.0.1")

    assert main_mod._metrics_authorized(_make_request("127.0.0.1")) is True
    assert main_mod._metrics_authorized(_make_request("10.0.0.5")) is True
    # Use a genuinely public address: Python 3.12 classifies documentation
    # ranges such as 203.0.113.0/24 as private.
    assert main_mod._metrics_authorized(_make_request("8.8.8.8")) is False

    # Public client arriving through a trusted proxy is rejected...
    assert main_mod._metrics_authorized(_make_request("127.0.0.1", {"X-Real-IP": "93.184.216.34"})) is False
    # ...private scraper through the proxy is allowed...
    assert main_mod._metrics_authorized(_make_request("127.0.0.1", {"X-Real-IP": "10.2.3.4"})) is True
    # ...and a public peer cannot spoof a loopback header.
    assert main_mod._metrics_authorized(_make_request("8.8.8.8", {"X-Real-IP": "127.0.0.1"})) is False


# --------------------------------------------------------------------------- #
# Credential writer concurrency / whitelist
# --------------------------------------------------------------------------- #
def test_apply_credentials_concurrent_atomic_writer(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    keys = ["POLYGON_API_KEY", "TIINGO_TOKEN", "TWELVEDATA_API_KEY", "FINNHUB_API_KEY"]
    initial = {key: f"old-{key.lower()}" for key in keys}
    env_path.write_text(
        "# keep this comment\nKEEP=me\n" + "".join(f"{key}={value}\n" for key, value in initial.items()),
        encoding="utf-8",
    )
    monkeypatch.setattr(connections, "env_file_path", lambda: env_path)
    for key, value in initial.items():
        monkeypatch.setenv(key, value)
        monkeypatch.setattr(connections.settings, key, value, raising=False)

    new_values = {key: f"new-value-{idx}-{uuid.uuid4().hex[:8]}" for idx, key in enumerate(keys)}

    def _update(item):
        key, value = item
        return key, connections.apply_credentials({key: value})

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_update, new_values.items()))

    for key, result in results:
        assert result == {
            "status": "updated",
            "updated": [key],
            "env_file": ".env",
            "restart_required": False,
        }
        assert os.environ[key] == new_values[key]
        assert getattr(get_settings(), key) == new_values[key]

    text = env_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert "# keep this comment" in lines
    assert "KEEP=me" in lines
    for key, value in new_values.items():
        assert [line for line in lines if line.startswith(f"{key}=")] == [f"{key}={value}"]
    # No temp files and no duplicate line corruption.
    assert [p.name for p in tmp_path.iterdir()] == [".env"]
    assert text.count("# Updated via Settings") == 0


def test_apply_credentials_rejects_unknown_keys_and_control_chars(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    monkeypatch.setattr(connections, "env_file_path", lambda: env_path)
    with pytest.raises(ValueError, match="Unsupported credential key"):
        connections.apply_credentials({"LD_PRELOAD": "evil"})
    with pytest.raises(ValueError, match="control characters"):
        connections.apply_credentials({"POLYGON_API_KEY": "abc\nEVIL=1"})
    with pytest.raises(ValueError, match="No credential values"):
        connections.apply_credentials({})
    assert not env_path.exists()


# --------------------------------------------------------------------------- #
# Preference sanitizer
# --------------------------------------------------------------------------- #
def test_sanitize_preferences_clamps_and_drops_bad_values():
    raw = {
        "daily_loss_limit": 1e12,
        "max_position_pct": -5,
        "max_sector_pct": 999,
        "max_leverage_forex": 1e9,
        "max_leverage_crypto": 2.5,
        "max_leverage_stocks": 0,
        "kill_switch_misses": 3.9,
        "portfolio_value": 1e15,
        "theme": "dark",
        "notifications": {"email": True, "telegram": False, "push": True, "sms": True},
        "default_asset_class": "crypto",
        "default_symbol": " btc/usdt ",
    }
    clean = _sanitize(raw)
    assert clean == {
        "daily_loss_limit": 10_000_000.0,
        "max_position_pct": 0.1,
        "max_sector_pct": 100.0,
        "max_leverage_forex": 100.0,
        "max_leverage_crypto": 2.5,
        "max_leverage_stocks": 1.0,
        "kill_switch_misses": 3,
        "portfolio_value": 1_000_000_000_000.0,
        "theme": "dark",
        "notifications": {"email": True, "telegram": False, "push": True},
        "default_asset_class": "crypto",
        "default_symbol": "btc/usdt",
    }
    assert _sanitize({"kill_switch_misses": 1000}) == {"kill_switch_misses": 100}
    assert _sanitize({"kill_switch_misses": -5}) == {"kill_switch_misses": 0}


def test_sanitize_preferences_rejects_nonfinite_bool_and_unknown():
    raw = {
        "daily_loss_limit": float("inf"),
        "max_position_pct": float("nan"),
        "max_sector_pct": "Infinity",
        "max_leverage_stocks": "1e999",
        "max_leverage_forex": True,
        "max_leverage_crypto": None,
        "kill_switch_misses": False,
        "is_superuser": True,
        "role": "admin",
        "theme": "neon",
        "notifications": {"email": True, "telegram": 1, "push": False, "sms": True},
        "default_asset_class": "bonds",
        "default_symbol": "bad symbol",
    }
    assert _sanitize(raw) == {"notifications": {"email": True, "push": False}}
    assert _sanitize({"theme": 123, "notifications": "yes", "default_symbol": "A" * 21, "default_symbol_extra": "AAPL"}) == {}


def test_preferences_api_persists_only_sanitized_and_merges(client):
    u = _make_user(client, "pref")
    resp = client.post(
        "/api/settings/preferences",
        headers=u["headers"],
        json={
            "preferences": {
                "theme": "dark",
                "max_position_pct": 9999,
                "is_superuser": True,
                "default_symbol": "AAPL",
                "notifications": {"email": True, "sms": True},
            }
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["preferences"] == {
        "theme": "dark",
        "max_position_pct": 100.0,
        "default_symbol": "AAPL",
        "notifications": {"email": True},
    }
    merged = client.post(
        "/api/settings/preferences",
        headers=u["headers"],
        json={"preferences": {"theme": "light", "max_position_pct": -10}},
    )
    assert merged.status_code == 200
    assert merged.json()["preferences"] == {
        "theme": "light",
        "max_position_pct": 0.1,
        "default_symbol": "AAPL",
        "notifications": {"email": True},
    }
    got = client.get("/api/settings/preferences", headers=u["headers"])
    assert got.status_code == 200
    assert got.json() == merged.json()["preferences"]


# --------------------------------------------------------------------------- #
# Auth / password policy
# --------------------------------------------------------------------------- #
def test_inactive_user_cannot_login_or_use_existing_token(client):
    u = _make_user(client, "inactive")
    assert client.get("/api/auth/me", headers=u["headers"]).status_code == 200
    _sql("UPDATE users SET is_active = 0 WHERE id = ?", (u["id"],))
    login = client.post("/api/auth/login", json={"username": u["username"], "password": u["password"]})
    assert login.status_code == 401
    me = client.get("/api/auth/me", headers=u["headers"])
    assert me.status_code == 401


def test_password_policy_bcrypt_72_byte_boundary(client):
    suffix = uuid.uuid4().hex[:8]
    too_long = "Aa1" + "é" * 36  # 75 bytes, 39 characters
    assert len(too_long) <= 128 and len(too_long.encode("utf-8")) > 72
    r = client.post(
        "/api/auth/register",
        json={"username": f"longpw_{suffix}", "email": f"longpw_{suffix}@example.com", "password": too_long},
    )
    assert r.status_code == 400
    assert "72 bytes" in r.json()["detail"]

    exact = "Aa1" + "b" * 69  # exactly 72 bytes
    assert len(exact.encode("utf-8")) == 72
    username = f"boundary_{suffix}"
    r = client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": exact},
    )
    assert r.status_code == 200, r.text
    ok = client.post("/api/auth/login", json={"username": username, "password": exact})
    assert ok.status_code == 200

    # Login refuses >72-byte input instead of silently truncating it.
    over = "Aa1" + "b" * 70  # 73 bytes
    r = client.post("/api/auth/login", json={"username": username, "password": over})
    assert r.status_code == 401

    assert validate_password_strength(exact)[0] is True
    assert validate_password_strength(too_long)[0] is False


def test_register_rejects_weak_and_overlong_passwords(client):
    for idx, password in enumerate(["short1", "abcdefghijkl", "1234567890123"]):
        username = f"weak_{idx}_{uuid.uuid4().hex[:8]}"
        r = client.post(
            "/api/auth/register",
            json={"username": username, "email": f"{username}@example.com", "password": password},
        )
        assert r.status_code == 400, (password, r.text)

    username = f"overlen_{uuid.uuid4().hex[:8]}"
    r = client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Aa1" + "x" * 126},
    )
    assert r.status_code == 422


def test_duplicate_registration_and_race_integrity_error(client):
    u = _make_user(client, "dup")
    same_name = client.post(
        "/api/auth/register",
        json={"username": u["username"], "email": f"other_{u['email']}", "password": u["password"]},
    )
    assert same_name.status_code == 400
    assert "already exists" in same_name.json()["detail"]

    new_name = f"dup2_{uuid.uuid4().hex[:8]}"
    same_email = client.post(
        "/api/auth/register",
        json={"username": new_name, "email": u["email"], "password": u["password"]},
    )
    assert same_email.status_code == 400
    assert "Email already registered" in same_email.json()["detail"]

    class _EmptyResult:
        def scalar_one_or_none(self):
            return None

    class _RacingDB:
        def __init__(self):
            self.added = []
            self.commits = 0
            self.rolled_back = False

        async def execute(self, *args, **kwargs):
            return _EmptyResult()

        def add(self, obj):
            self.added.append(obj)

        async def commit(self):
            self.commits += 1
            raise IntegrityError("INSERT INTO users", {}, Exception("UNIQUE constraint failed"))

        async def rollback(self):
            self.rolled_back = True

    db = _RacingDB()
    body = auth_router.RegisterBody(
        username="race_user", email="race_user@example.com", password="Str0ngPass!2026"
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_router.register(body, _make_request("127.0.0.1"), db))
    assert exc.value.status_code == 400
    assert "already exists" in exc.value.detail
    assert db.rolled_back is True
    assert db.commits == 1
    assert db.added and db.added[0].hashed_password.startswith("$2b$")
    assert db.added[0].hashed_password != body.password


# --------------------------------------------------------------------------- #
# Execution / portfolio schema validation (NaN/Inf)
# --------------------------------------------------------------------------- #
def test_execution_schema_rejects_non_finite_and_invalid_fields(client, user):
    headers = {**user["headers"], "Content-Type": "application/json"}
    raw_payloads = [
        '{"symbol":"AAPL","side":"buy","quantity":Infinity}',
        '{"symbol":"AAPL","side":"buy","quantity":NaN}',
        '{"symbol":"AAPL","side":"buy","quantity":1,"limit_price":Infinity}',
        '{"symbol":"AAPL","side":"buy","quantity":1,"price":Infinity}',
        '{"symbol":"AAPL","side":"buy","quantity":1,"confidence":NaN}',
    ]
    for payload in raw_payloads:
        r = client.post("/api/execution/preview", content=payload, headers=headers)
        assert r.status_code == 422, (payload, r.text)

    bad_bodies = [
        {"symbol": "AAPL", "side": "buy", "quantity": 1, "asset_class": "bonds"},
        {"symbol": "AAPL", "side": "hold", "quantity": 1},
        {"symbol": "AAPL", "side": "buy", "quantity": 1, "order_type": "stop"},
        {"symbol": "AAPL", "side": "buy", "quantity": 0},
        {"symbol": "../evil", "side": "buy", "quantity": 1},
        {"symbol": "AAPL", "side": "buy", "quantity": 1, "client_order_id": "x" * 65},
    ]
    for body in bad_bodies:
        r = client.post("/api/execution/preview", json=body, headers=user["headers"])
        assert r.status_code == 422, (body, r.text)


def test_preview_limit_without_limit_price_rejected(client, user):
    r = client.post(
        "/api/execution/preview",
        headers=user["headers"],
        json={"symbol": "AAPL", "side": "buy", "quantity": 1, "order_type": "limit"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["approved"] is False
    assert any("limit_price" in reason for reason in body["reasons"])


def test_portfolio_schema_rejects_non_finite_and_invalid_fields(client, user):
    headers = {**user["headers"], "Content-Type": "application/json"}
    base = '{"asset":"AAPL","asset_class":"stock","side":"long","quantity":1,"entry_price":100'
    raw_payloads = [
        base + ',"quantity":Infinity}',  # duplicate key: last wins
        '{"asset":"AAPL","asset_class":"stock","side":"long","quantity":1,"entry_price":Infinity}',
        '{"asset":"AAPL","asset_class":"stock","side":"long","quantity":NaN,"entry_price":100}',
        '{"asset":"AAPL","asset_class":"stock","side":"long","quantity":1,"entry_price":100,"stop_loss":NaN}',
        '{"asset":"AAPL","asset_class":"stock","side":"long","quantity":1,"entry_price":100,"leverage":Infinity}',
    ]
    for payload in raw_payloads:
        r = client.post("/api/portfolio/positions", content=payload, headers=headers)
        assert r.status_code == 422, (payload, r.text)

    bad_bodies = [
        {"asset": "AAPL", "asset_class": "bonds", "side": "long", "quantity": 1, "entry_price": 100},
        {"asset": "AAPL;DROP", "asset_class": "stock", "side": "long", "quantity": 1, "entry_price": 100},
        {"asset": "AAPL", "asset_class": "stock", "side": "long", "quantity": 0, "entry_price": 100},
        {"asset": "AAPL", "asset_class": "stock", "side": "long", "quantity": 1, "entry_price": 0},
        {"asset": "AAPL", "asset_class": "stock", "side": "long", "quantity": 1, "entry_price": 100, "leverage": -1},
    ]
    for body in bad_bodies:
        r = client.post("/api/portfolio/positions", json=body, headers=user["headers"])
        assert r.status_code == 422, (body, r.text)


# --------------------------------------------------------------------------- #
# Safety preflight / RiskManager hardening
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_guard_preflight_sanitizes_non_finite_inputs(monkeypatch):
    monkeypatch.setattr(safety.settings, "KILL_SWITCH", False)
    async with AsyncSessionLocal() as db:
        decision = await safety.guard.preflight(
            db,
            user_id=str(uuid.uuid4()),
            broker_name="paper",
            symbol="AAPL",
            side="buy",
            quantity=float("nan"),
            order_type="limit",
            limit_price=float("-inf"),
            asset_class="bogus",
            leverage=float("nan"),
            account_equity=float("inf"),
            positions=[
                {
                    "symbol": "AAPL",
                    "quantity": float("nan"),
                    "market_value": float("inf"),
                    "unrealized_pnl": float("nan"),
                    "asset_class": "stock",
                }
            ],
            quote={"price": float("nan"), "source": "synthetic"},
            confidence=float("nan"),
            preview=True,
        )
    assert decision.approved is False
    reasons = " | ".join(decision.reasons).lower()
    for needle in (
        "quantity",
        "unsupported asset class",
        "leverage",
        "limit_price",
        "reference price",
        "confidence",
    ):
        assert needle in reasons, (needle, decision.reasons)

    metrics = decision.metrics
    assert metrics["quantity"] == 0.0
    assert metrics["price"] == 0.0
    assert metrics["notional"] == 0.0
    expected_equity = float(safety.settings.DEFAULT_ACCOUNT_SIZE)
    if not math.isfinite(expected_equity) or expected_equity <= 0:
        expected_equity = 100_000.0
    assert metrics["equity"] == round(expected_equity, 2)
    for key in (
        "quantity",
        "price",
        "notional",
        "equity",
        "exposure_pct",
        "daily_pnl",
        "daily_pnl_pct",
        "drawdown_pct",
    ):
        assert math.isfinite(metrics[key]), (key, metrics[key])


@pytest.mark.asyncio
async def test_guard_preflight_finite_preview_approves(monkeypatch):
    monkeypatch.setattr(safety.settings, "KILL_SWITCH", False)
    async with AsyncSessionLocal() as db:
        decision = await safety.guard.preflight(
            db,
            user_id=str(uuid.uuid4()),
            broker_name="paper",
            symbol="AAPL",
            side="buy",
            quantity=1,
            order_type="market",
            asset_class="stock",
            account_equity=100_000.0,
            positions=[],
            quote={"price": 100.0, "source": "synthetic"},
            preview=True,
        )
    assert decision.approved is True, decision.reason
    assert decision.metrics["notional"] == 100.0
    for key in ("quantity", "price", "notional", "equity", "exposure_pct", "daily_pnl", "drawdown_pct"):
        assert math.isfinite(decision.metrics[key])


def test_risk_manager_sanitizes_defaults_and_rejects_invalid(monkeypatch):
    monkeypatch.setattr(risk_mod.settings, "DEFAULT_ACCOUNT_SIZE", 50_000.0)

    for bad_equity in (0, -100, float("nan"), float("inf"), None):
        rm = RiskManager(portfolio_value=bad_equity, preferences={})
        assert rm.portfolio_value == 50_000.0

    rm = RiskManager(
        portfolio_value=float("nan"),
        preferences={
            "max_position_pct": float("inf"),
            "max_sector_pct": "bad",
            "max_leverage_crypto": float("nan"),
            "daily_loss_limit": float("-inf"),
            "kill_switch_misses": True,
        },
    )
    assert rm.portfolio_value == 50_000.0
    assert rm.max_position_pct == 5.0
    assert rm.max_sector_pct == 25.0
    assert rm.leverage_limits["crypto"] == 3.0
    assert rm.daily_loss_limit == 2000.0
    assert rm.kill_switch_misses == 3

    rm = RiskManager(
        portfolio_value=100_000.0,
        realized_pnl_today=float("inf"),
        open_positions=[
            {
                "symbol": "BTC/USDT",
                "asset_class": "crypto",
                "market_value": float("inf"),
                "value": float("nan"),
                "unrealized_pnl": float("-inf"),
            },
            "not-a-dict",
        ],
        preferences={"max_position_pct": 5, "max_sector_pct": 25},
    )
    assert rm.realized_pnl_today == 0.0
    assert rm.unrealized_pnl() == 0.0
    assert rm.daily_pnl() == 0.0
    assert rm.max_position_quantity(float("nan")) == 0.0
    assert rm.max_position_quantity(float("inf")) == 0.0
    assert rm.max_position_quantity(-1) == 0.0
    assert rm.max_position_quantity(100) == pytest.approx(50.0)

    assert rm.validate_trade("AAPL", "bonds", "buy", 1, 100, 1).approved is False
    assert "unsupported asset class" in rm.validate_trade("AAPL", "bonds", "buy", 1, 100, 1).reason
    assert rm.validate_trade("AAPL", "stock", "buy", float("nan"), 100, 1).approved is False
    assert rm.validate_trade("AAPL", "stock", "buy", 1, float("inf"), 1).approved is False
    assert rm.validate_trade("AAPL", "stock", "buy", 1, 100, float("nan")).approved is False
    assert rm.validate_trade("AAPL", "stock", "buy", 1, 100, 0).approved is False

    leverage = rm.validate_trade("BTC/USDT", "crypto", "buy", 0.01, 50_000, 5)
    assert leverage.approved is False and "leverage" in leverage.reason

    oversized = rm.validate_trade("AAPL", "stock", "buy", 100, 100, 1)
    assert oversized.approved is False
    assert "exceeds max" in oversized.reason
    assert oversized.max_quantity == pytest.approx(50.0)

    good = rm.validate_trade("AAPL", "stock", "buy", 10, 100, 1)
    assert good.approved is True and good.reason == "OK"
    assert good.notional == 1000.0

    tripped = RiskManager(
        portfolio_value=100_000.0,
        realized_pnl_today=-2500.0,
        preferences={"daily_loss_limit": 2000.0},
    )
    assert tripped.kill_switch_triggered() is True
    assert "kill switch" in tripped.validate_trade("AAPL", "stock", "buy", 1, 100, 1).reason

    assert rm.size_position(float("nan"), 0.8) == 0.0
    assert rm.size_position(0, 0.8) == 0.0
    assert rm.size_position(-5, 0.8) == 0.0
    assert rm.size_position(float("inf"), 0.8) == 0.0
    assert rm.size_position(100, float("nan")) == 0.0
    assert rm.size_position(100, 0.8) == pytest.approx(40.0)
    assert rm.size_position(100, 5.0) == pytest.approx(50.0)
    assert rm.size_position(100, 0.8, max_risk_pct=float("inf")) == pytest.approx(40.0)


# --------------------------------------------------------------------------- #
# Order manager concurrency / asset-class tracking
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_order_manager_concurrent_same_client_order_id(monkeypatch):
    async def fake_quote(self, symbol):
        return {"symbol": symbol, "price": 100.0, "source": "synthetic", "fetched_at": time.time()}

    monkeypatch.setattr(MarketDataService, "get_quote", fake_quote)

    class SlowCountingBroker(Broker):
        name = "paper"

        def __init__(self):
            self.submits = 0

        async def get_account(self):
            return AccountSnapshot(cash=100_000.0, equity=100_000.0, buying_power=100_000.0)

        async def get_positions(self):
            return []

        async def submit_order(self, req):
            self.submits += 1
            await asyncio.sleep(0.05)
            return OrderResult(
                "filled",
                req.symbol,
                req.side,
                req.quantity,
                filled_quantity=req.quantity,
                avg_fill_price=100.0,
                broker_order_id="broker-1",
            )

        async def cancel_order(self, order_id):
            return False

    broker = SlowCountingBroker()
    manager = OrderManager(broker=broker)
    uid = str(uuid.uuid4())
    cid = f"concurrent-{uuid.uuid4().hex}"

    async def place_once():
        async with AsyncSessionLocal() as session:
            return await manager.place_order(
                SimpleNamespace(id=uid),
                session,
                symbol="AAPL",
                side="buy",
                quantity=1,
                price=100.0,
                client_order_id=cid,
            )

    assert mgr_mod._order_lock() is mgr_mod._order_lock()
    first, second = await asyncio.gather(place_once(), place_once())
    results = [first, second]
    assert broker.submits == 1
    assert sum(1 for r in results if r.get("idempotent") is True) == 1
    assert len({r["order_id"] for r in results}) == 1
    assert all(r["status"] == "filled" for r in results)

    async with AsyncSessionLocal() as session:
        count = (
            await session.execute(
                select(func.count()).select_from(Order).where(Order.user_id == uid, Order.client_order_id == cid)
            )
        ).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_paper_broker_tracks_asset_class(monkeypatch):
    broker = PaperBroker()

    async def fake_price(symbol):
        return 100.0

    monkeypatch.setattr(broker, "_price", fake_price)

    buy = await broker.submit_order(
        OrderRequest(symbol="BTC/USDT", side="buy", quantity=0.5, asset_class="crypto")
    )
    assert buy.status == "filled"
    positions = await broker.get_positions()
    assert len(positions) == 1
    assert positions[0].symbol == "BTC/USDT"
    assert positions[0].asset_class == "crypto"

    sell = await broker.submit_order(
        OrderRequest(symbol="BTC/USDT", side="sell", quantity=0.5, asset_class="crypto")
    )
    assert sell.status == "filled"
    assert await broker.get_positions() == []

    default_buy = await broker.submit_order(OrderRequest(symbol="AAPL", side="buy", quantity=1))
    assert default_buy.status == "filled"
    positions = await broker.get_positions()
    assert positions[0].asset_class == "stock"


@pytest.mark.asyncio
async def test_manager_context_falls_back_to_classified_asset_class(monkeypatch):
    async def fake_quote(self, symbol):
        return {"symbol": symbol, "price": 100.0, "source": "synthetic"}

    monkeypatch.setattr(MarketDataService, "get_quote", fake_quote)

    class StubBroker(Broker):
        name = "paper"

        async def get_account(self):
            return AccountSnapshot(cash=1000.0, equity=1000.0, buying_power=1000.0)

        async def get_positions(self):
            return [
                PositionSnapshot(
                    symbol="EURUSD",
                    quantity=1000.0,
                    avg_price=1.1,
                    current_price=1.1,
                    market_value=1100.0,
                    unrealized_pnl=0.0,
                    asset_class="",
                ),
                PositionSnapshot(
                    symbol="BTC/USDT",
                    quantity=0.1,
                    avg_price=100.0,
                    current_price=100.0,
                    market_value=10.0,
                    unrealized_pnl=0.0,
                    asset_class="crypto",
                ),
            ]

        async def submit_order(self, req):
            raise AssertionError("not used")

        async def cancel_order(self, order_id):
            return False

    manager = OrderManager(broker=StubBroker())
    quote, account, snapshot = await manager._context("EURUSD")
    assert quote["price"] == 100.0
    assert account.equity == 1000.0
    classes = {row["symbol"]: row["asset_class"] for row in snapshot}
    assert classes == {"EURUSD": "forex", "BTC/USDT": "crypto"}


# --------------------------------------------------------------------------- #
# Secret masking / LLM SSRF hardening
# --------------------------------------------------------------------------- #
def test_mask_secret_redacts_query_header_and_token_values():
    cases = [
        ("https://api.example.com/x?token=abc123&foo=bar", "abc123"),
        ("GET /v1?apikey=xyz987&x=1", "xyz987"),
        ("Authorization: Bearer abc.def-ghi", "abc.def-ghi"),
        ("Authorization: Token tok12345", "tok12345"),
        ('{"APCA-API-KEY-ID": "AK123456", "APCA-API-SECRET-KEY": "SEC123456"}', "AK123456"),
        ('{"APCA-API-KEY-ID": "AK123456", "APCA-API-SECRET-KEY": "SEC123456"}', "SEC123456"),
        ("X-API-KEY: foo123", "foo123"),
        ("sk-abcdefgh12345", "sk-abcdefgh12345"),
        ("pmxt_live_abcdef123456", "pmxt_live_abcdef123456"),
    ]
    for text, secret in cases:
        masked = mask_secret(text)
        assert secret not in masked, (text, masked)
        assert "***REDACTED***" in masked
    assert mask_secret("plain text hello") == "plain text hello"
    assert mask_secret("") == ""


def test_parse_host_ip_handles_legacy_and_mapped_forms():
    for host in (
        "127.0.0.1",
        "2130706433",
        "127.1",
        "0x7f.0.0.1",
        "0x7f000001",
        "0177.0.0.1",
        "[::ffff:127.0.0.1]",
        "::ffff:127.0.0.1",
    ):
        assert str(llm_mod.parse_host_ip(host)) == "127.0.0.1", host
    assert str(llm_mod.parse_host_ip("2852039166")) == "169.254.169.254"
    assert str(llm_mod.parse_host_ip("::1")) == "::1"
    for host in ("example.com", "not-an-ip", ""):
        assert llm_mod.parse_host_ip(host) is None


def test_validate_base_url_blocks_private_legacy_and_metadata(monkeypatch):
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    for url in (
        "http://2130706433/v1",
        "http://127.1/v1",
        "http://0x7f.0.0.1/v1",
        "http://0x7f000001/v1",
        "http://0177.0.0.1/v1",
        "http://localhost/v1",
        "http://10.0.0.5/v1",
        "http://127.0.0.1:11434/v1",
        "http://[::1]/v1",
        "http://[::ffff:127.0.0.1]/v1",
    ):
        with pytest.raises(ValueError):
            validate_base_url(url)

    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)
    # Private/loopback endpoints are permitted only when explicitly enabled.
    assert validate_base_url("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1"
    assert validate_base_url("http://192.168.1.50:8080/v1/") == "http://192.168.1.50:8080/v1"

    # Link-local, metadata hosts and special ranges are always blocked.
    for url in (
        "http://169.254.169.254/latest/meta-data",
        "http://[::ffff:169.254.169.254]/",
        "http://100.100.100.200/",
        "http://2852039166/",
        "http://metadata.google.internal/",
        "http://metadata.google.internal./x",
        "http://instance-data/",
        "http://metadata.goog/",
        "http://metadata.azure.com/",
        "http://foo.metadata.google.internal/",
        "http://[fd00:ec2::254]/",
        "http://0.0.0.0/",
        "http://224.0.0.1/",
        "http://240.0.0.1/",
    ):
        with pytest.raises(ValueError):
            validate_base_url(url)


@pytest.mark.asyncio
async def test_validate_resolved_endpoint_blocks_dns_answers(monkeypatch):
    async def fake_resolve_factory(ips=None, exc=None):
        async def fake_resolve(host, port):
            if exc is not None:
                raise exc
            return ips

        return fake_resolve

    async def run(url, ips=None, allow_private=False, exc=None):
        monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", allow_private)
        monkeypatch.setattr(llm_mod, "_resolve_host_ips", await fake_resolve_factory(ips, exc))
        await llm_mod.validate_resolved_endpoint(url)

    await run("https://public.example.test/v1", ["93.184.216.34"], allow_private=False)

    for ips, allow_private, needle in (
        (["127.0.0.1"], False, "private/loopback"),
        (["10.0.0.5"], False, "private/loopback"),
        (["93.184.216.34", "10.0.0.5"], False, "private/loopback"),
        (["169.254.169.254"], True, "non-routable"),
        (["[::ffff:169.254.169.254]"], True, "non-routable"),
        (["100.100.100.200"], True, "metadata"),
        ([], True, "Could not resolve"),
        (["not-an-ip"], True, "invalid address"),
    ):
        with pytest.raises(llm_mod.LLMError) as exc:
            await run("https://private.example.test/v1", ips, allow_private=allow_private)
        assert needle.lower() in str(exc.value).lower(), (ips, str(exc.value))

    with pytest.raises(llm_mod.LLMError) as exc:
        await run("https://private.example.test/v1", None, exc=socket.gaierror("boom"))
    assert "Could not resolve" in str(exc.value)

    # Literal IPs are validated without DNS resolution.
    async def unexpected_resolve(host, port):
        raise AssertionError("DNS should not be called for literal IP hosts")

    monkeypatch.setattr(llm_mod, "_resolve_host_ips", unexpected_resolve)
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)
    await llm_mod.validate_resolved_endpoint("https://93.184.216.34/v1")

    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    with pytest.raises(llm_mod.LLMError) as exc:
        await llm_mod.validate_resolved_endpoint("http://127.0.0.1:11434/v1")
    assert "Endpoint not allowed" in str(exc.value)


@pytest.mark.asyncio
async def test_llm_client_blocks_private_and_link_local_before_http(monkeypatch):
    cfg = llm_mod.ProviderConfig(
        name="custom",
        kind="openai_compatible",
        base_url="https://private.example.test/v1",
        model="m",
        api_key="sk-test-123456789",
        auth_style="bearer",
    )
    client = llm_mod.LLMClient(config=cfg)

    async def resolve_private(host, port):
        return ["10.0.0.7"]

    async def resolve_link_local(host, port):
        return ["169.254.169.254"]

    def forbidden_http(*args, **kwargs):
        raise AssertionError("httpx.AsyncClient must not be constructed for a blocked endpoint")

    monkeypatch.setattr(llm_mod.httpx, "AsyncClient", forbidden_http)

    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", False)
    monkeypatch.setattr(llm_mod, "_resolve_host_ips", resolve_private)
    with pytest.raises(llm_mod.LLMError) as exc:
        await client.chat([{"role": "user", "content": "hi"}])
    assert "not allowed" in str(exc.value).lower()
    with pytest.raises(llm_mod.LLMError):
        await client.list_models()

    # Link-local/metadata is blocked even when private endpoints are allowed.
    monkeypatch.setattr(llm_mod.settings, "LLM_ALLOW_PRIVATE_ENDPOINTS", True)
    monkeypatch.setattr(llm_mod, "_resolve_host_ips", resolve_link_local)
    with pytest.raises(llm_mod.LLMError) as exc:
        await client.chat([{"role": "user", "content": "hi"}])
    assert "not allowed" in str(exc.value).lower()
    with pytest.raises(llm_mod.LLMError):
        await client.list_models()


def test_corrupted_provider_key_returns_409_and_agent_review_skipped(client):
    u = _make_user(client, "llmcorrupt")
    name = f"corrupt-{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/api/llm/providers",
        headers=u["headers"],
        json={
            "label": "Corrupt Gateway",
            "name": name,
            "kind": "openai_compatible",
            "base_url": "https://llm.example.com/v1/",
            "model": "test-model",
            "auth_style": "bearer",
            "api_key": "sk-test-corruptvalue12345",
        },
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]
    _sql("UPDATE llm_providers SET api_key_enc = ? WHERE id = ?", ("v1:not-a-real-token", provider_id))

    analyze = client.post("/api/llm/analyze", headers=u["headers"], json={"symbol": "AAPL", "provider": name})
    assert analyze.status_code == 409
    assert "re-enter" in analyze.json()["detail"].lower()

    agent_resp = client.post(
        "/api/agents/create",
        headers=u["headers"],
        json={
            "name": "Corrupt Review Agent",
            "agent_type": "tradingagents",
            "config": {"use_llm": True, "llm_provider": name},
        },
    )
    assert agent_resp.status_code in (200, 201), agent_resp.text
    agent_id = agent_resp.json()["id"]
    try:
        sig = client.post(f"/api/agents/{agent_id}/signal", headers=u["headers"], json={"symbol": "AAPL"})
        assert sig.status_code == 200, sig.text
        review = sig.json()["signal"].get("llm_review")
        assert review is not None
        assert "error" not in review
        assert "skipped" in review
        assert "decrypt" in str(review["skipped"]).lower()
    finally:
        client.delete(f"/api/agents/{agent_id}", headers=u["headers"])
        client.delete(f"/api/llm/providers/{provider_id}", headers=u["headers"])


# --------------------------------------------------------------------------- #
# WebSocket validation
# --------------------------------------------------------------------------- #
def test_websocket_rejects_missing_bad_token_and_inactive_user(client):
    _expect_ws_close(client, "/ws/market")
    _expect_ws_close(client, "/ws/market?token=not-a-valid-token")

    u = _make_user(client, "wsinactive")
    _sql("UPDATE users SET is_active = 0 WHERE id = ?", (u["id"],))
    _expect_ws_close(client, f"/ws/market?token={u['token']}")


def test_websocket_validates_messages_and_subscriptions(client):
    u = _make_user(client, "wsactive")
    with client.websocket_connect(f"/ws/market?token={u['token']}") as ws:
        ws.send_text("{not json")
        assert ws.receive_json() == {"type": "error", "error": "Invalid JSON"}

        ws.send_text(json.dumps([1, 2, 3]))
        assert "JSON object" in ws.receive_json()["error"]

        ws.send_text(json.dumps({"action": "subscribe", "symbols": "AAPL"}))
        assert "list" in ws.receive_json()["error"].lower()

        ws.send_text(json.dumps({"action": "subscribe", "symbols": [f"S{i}" for i in range(21)]}))
        assert "Too many symbols" in ws.receive_json()["error"]

        ws.send_text(json.dumps({"action": "subscribe", "symbols": ["AAPL", "BAD SYMBOL", 123]}))
        err = ws.receive_json()
        assert err["type"] == "error" and err["error"].startswith("Invalid symbols:")

        ws.send_text(json.dumps({"action": "subscribe", "symbols": ["aapl", "btc/usdt", "aapl", "eurusd"]}))
        sub = ws.receive_json()
        assert sub == {"type": "subscribed", "symbols": ["AAPL", "BTC/USDT", "EURUSD"]}

        ws.send_text(json.dumps({"action": "ping"}))
        assert ws.receive_json() == {"type": "pong"}

        ws.send_text(json.dumps({"action": "quote"}))
        assert "required" in ws.receive_json()["error"].lower()

        ws.send_text(json.dumps({"action": "quote", "symbol": "BAD SYMBOL"}))
        assert "Invalid symbol" in ws.receive_json()["error"]

        ws.send_text(json.dumps({"action": "quote", "symbol": "aapl"}))
        quote = ws.receive_json()
        assert quote["type"] == "data"
        assert quote["symbol"] == "AAPL"
        assert isinstance(quote["data"], dict)

        ws.send_text(json.dumps({"action": "bogus"}))
        assert "unknown action" in ws.receive_json()["error"].lower()


# --------------------------------------------------------------------------- #
# Endpoint bounds and input caps
# --------------------------------------------------------------------------- #
def test_market_endpoint_bounds(client, user):
    headers = user["headers"]
    too_many = ",".join(f"S{i}" for i in range(41))
    r = client.get("/api/market/overview", params={"symbols": too_many}, headers=headers)
    assert r.status_code == 400
    assert "Too many symbols" in r.json()["detail"]

    assert client.get("/api/market/synthetic", params={"symbol": "AAPL", "bars": 0}, headers=headers).status_code == 422
    assert client.get("/api/market/synthetic", params={"symbol": "AAPL", "bars": 5001}, headers=headers).status_code == 422
    bad = client.get("/api/market/synthetic", params={"symbol": "BAD SYMBOL", "bars": 5}, headers=headers)
    assert bad.status_code == 400
    ok = client.get("/api/market/synthetic", params={"symbol": "AAPL", "bars": 5}, headers=headers)
    assert ok.status_code == 200
    body = ok.json()
    assert body["source"] == "synthetic"
    assert len(body["data"]) <= 5


def test_signals_scan_bounds(client, user):
    headers = user["headers"]
    symbols = [f"S{i}" for i in range(51)]
    r = client.post("/api/signals/scan", json={"symbols": symbols}, headers=headers)
    assert r.status_code == 422
    r2 = client.get("/api/signals/scan", params={"symbols": ",".join(symbols)}, headers=headers)
    assert r2.status_code == 400
    assert "Too many symbols" in r2.json()["detail"]


def test_chart_endpoint_bounds(client, user):
    headers = user["headers"]
    too_many = ",".join(f"S{i}" for i in range(41))
    r = client.get("/api/chart/quotes", params={"symbols": too_many}, headers=headers)
    assert r.status_code == 400
    assert "Too many symbols" in r.json()["detail"]
    assert client.get("/api/chart/quotes", params={"symbols": ",,,"}, headers=headers).status_code == 400

    assert client.get("/api/chart/screener", params={"limit": 0}, headers=headers).status_code == 422
    assert client.get("/api/chart/screener", params={"limit": 61}, headers=headers).status_code == 422
    assert client.get("/api/chart/screener", params={"category": "bogus"}, headers=headers).status_code == 400

    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "limit": 9}, headers=headers).status_code == 422
    assert client.get("/api/chart/ohlcv", params={"symbol": "AAPL", "limit": 3001}, headers=headers).status_code == 422


def test_sentiment_endpoint_bounds(client, user):
    headers = user["headers"]
    over_text = client.post(
        "/api/sentiment/analyze", json={"text": "x" * 5001}, headers=headers
    )
    assert over_text.status_code == 422
    assert (
        client.post("/api/sentiment/analyze", json={"text": "ok", "asset": "A" * 33}, headers=headers).status_code
        == 422
    )
    assert (
        client.post("/api/sentiment/analyze", json={"text": "ok", "source": "s" * 65}, headers=headers).status_code
        == 422
    )

    too_many = client.post(
        "/api/sentiment/batch", json={"headlines": ["h"] * 51}, headers=headers
    )
    assert too_many.status_code == 422
    over_headline = client.post(
        "/api/sentiment/batch", json={"headlines": ["h" * 1001]}, headers=headers
    )
    assert over_headline.status_code == 422


def test_agents_endpoint_bounds(client, user):
    headers = user["headers"]
    big = client.post(
        "/api/agents/create",
        json={"name": "Big Config", "agent_type": "ensemble", "config": {"blob": "x" * (33 * 1024)}},
        headers=headers,
    )
    assert big.status_code == 400
    assert "too large" in big.json()["detail"].lower()

    assert (
        client.post(
            "/api/agents/create",
            json={"name": "n" * 65, "agent_type": "ensemble", "config": {}},
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/agents/create",
            json={"name": "Unsupported", "agent_type": "nope", "config": {}},
            headers=headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/agents/create",
            json={"name": "Long Type", "agent_type": "a" * 33, "config": {}},
            headers=headers,
        ).status_code
        == 422
    )

    assert client.get("/api/agents/missing/logs", params={"lines": 0}, headers=headers).status_code == 422
    assert client.get("/api/agents/missing/logs", params={"lines": 2001}, headers=headers).status_code == 422
    assert client.get("/api/agents/missing/logs", params={"lines": 2000}, headers=headers).status_code == 404

    assert (
        client.post(
            "/api/agents/missing/signal", json={"symbol": "A" * 33}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/agents/missing/signal", params={"symbol": "A" * 33}, headers=headers
        ).status_code
        == 422
    )


def test_backtest_and_dashboard_bounds(client, user):
    headers = user["headers"]
    # Dashboard equity curve
    assert (
        client.get("/api/dashboard/equity-curve", params={"symbol": "BAD SYMBOL"}, headers=headers).status_code
        == 400
    )
    bad_strategy = client.get(
        "/api/dashboard/equity-curve", params={"symbol": "AAPL", "strategy": "not-a-strategy"}, headers=headers
    )
    assert bad_strategy.status_code == 400
    assert "Unknown strategy" in bad_strategy.json()["detail"]
    assert (
        client.get("/api/dashboard/equity-curve", params={"symbol": "A" * 33}, headers=headers).status_code == 422
    )

    # Backtest run schema
    raw_inf = (
        '{"name":"inf","engine":"builtin","strategy":"hybrid","start_date":"2022-01-01",'
        '"end_date":"2023-01-01","initial_capital":Infinity,"assets":["AAPL"],"params":{}}'
    )
    r = client.post(
        "/api/backtest/run", content=raw_inf, headers={**headers, "Content-Type": "application/json"}
    )
    assert r.status_code == 422
    assert (
        client.post(
            "/api/backtest/run",
            json={
                "name": "too-many",
                "strategy": "hybrid",
                "start_date": "2022-01-01",
                "end_date": "2023-01-01",
                "assets": [f"S{i}" for i in range(21)],
            },
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/backtest/run",
            json={
                "name": "bad-strategy",
                "strategy": "nope",
                "start_date": "2022-01-01",
                "end_date": "2023-01-01",
                "assets": ["AAPL"],
            },
            headers=headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/backtest/run",
            json={
                "name": "bad-asset",
                "strategy": "hybrid",
                "start_date": "2022-01-01",
                "end_date": "2023-01-01",
                "assets": ["BAD SYMBOL"],
            },
            headers=headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/backtest/run",
            json={
                "name": "bad-date",
                "strategy": "hybrid",
                "start_date": "not-a-date",
                "end_date": "2023-01-01",
                "assets": ["AAPL"],
            },
            headers=headers,
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/backtest/walk-forward",
            json={"symbol": "AAPL", "strategy": "hybrid", "start_date": "2022-01-01", "initial_capital": float("inf")},
            headers=headers,
        ).status_code
        == 422
    )
    for splits in (1, 21):
        assert (
            client.post(
                "/api/backtest/walk-forward",
                json={"symbol": "AAPL", "strategy": "hybrid", "start_date": "2022-01-01", "n_splits": splits},
                headers=headers,
            ).status_code
            == 422
        )

    # Backtest quick
    assert (
        client.get("/api/backtest/quick", params={"symbol": "AAPL", "strategy": "nope"}, headers=headers).status_code
        == 400
    )
    assert (
        client.get("/api/backtest/quick", params={"symbol": "BAD SYMBOL", "strategy": "hybrid"}, headers=headers).status_code
        == 400
    )
    assert (
        client.get(
            "/api/backtest/quick",
            params={"symbol": "AAPL", "strategy": "hybrid", "start_date": "not-a-date"},
            headers=headers,
        ).status_code
        == 400
    )

    # Backtest precision
    for params in ({"horizon": 0}, {"horizon": 31}, {"n_splits": 1}, {"n_splits": 13}):
        assert client.get("/api/backtest/precision", params=params, headers=headers).status_code == 422
    assert (
        client.get("/api/backtest/precision", params={"symbol": "BAD SYMBOL"}, headers=headers).status_code == 400
    )


def test_list_limit_bounds(client, user):
    headers = user["headers"]
    for url in ("/api/portfolio/trades", "/api/execution/orders"):
        assert client.get(url, params={"limit": 0}, headers=headers).status_code == 422
        assert client.get(url, params={"limit": 201}, headers=headers).status_code == 422
        assert client.get(url, params={"limit": 200}, headers=headers).status_code == 200


# --------------------------------------------------------------------------- #
# Seed script and fail-fast startup
# --------------------------------------------------------------------------- #
def test_seed_script_has_no_hardcoded_admin_password():
    from scripts import seed_db

    source = Path(seed_db.__file__).read_text(encoding="utf-8")
    assert "ChangeMeNow!2026" not in source
    assert "OMNITRADER_ADMIN_PASSWORD" in source
    readme = Path(__file__).resolve().parents[2] / "README.md"
    assert "ChangeMeNow!2026" not in readme.read_text(encoding="utf-8")

    for _ in range(10):
        password = seed_db._generate_password()
        assert len(password) == 24
        assert password.isalnum()
        assert validate_password_strength(password)[0] is True


@pytest.mark.asyncio
async def test_lifespan_fails_fast_when_db_init_fails(monkeypatch):
    async def broken_init():
        raise RuntimeError("db down")

    monkeypatch.setattr(main_mod, "init_models", broken_init)
    with pytest.raises(RuntimeError, match="db down"):
        async with main_mod.lifespan(main_mod.app):
            pass
