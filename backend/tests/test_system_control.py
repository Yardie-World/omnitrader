"""Supervisor-aware system control tests (unit + HTTP API)."""
from __future__ import annotations

import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.services import system_control

TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"


@pytest.fixture(autouse=True)
def _reset_control():
    system_control.reset_for_tests()
    yield
    system_control.reset_for_tests()


@pytest.fixture()
def fake_thread(monkeypatch):
    """Replace ``system_control.threading`` with a capture-only shim.

    Patching the stdlib module globally could capture unrelated threads (for
    example aiosqlite connection threads), so only the service's reference is
    swapped.
    """
    created = []

    class FakeThread:
        def __init__(self, target=None, args=(), **kwargs):
            self.target = target
            self.args = args
            self.kwargs = kwargs
            self.started = False
            created.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(system_control, "threading", SimpleNamespace(Thread=FakeThread))
    return created


# --------------------------------------------------------------------------- #
# Unit tests
# --------------------------------------------------------------------------- #
def test_is_supervised_truthy_flags(monkeypatch):
    monkeypatch.delenv("OMNITRADER_SUPERVISED", raising=False)
    assert system_control.is_supervised() is False
    for value in ("1", "true", "TRUE", " yes ", "On"):
        monkeypatch.setenv("OMNITRADER_SUPERVISED", value)
        assert system_control.is_supervised() is True, value
    for value in ("0", "false", "", "no", "off", "2"):
        monkeypatch.setenv("OMNITRADER_SUPERVISED", value)
        assert system_control.is_supervised() is False, value


def test_supervisor_pid_parsing(monkeypatch):
    monkeypatch.delenv("OMNITRADER_SUPERVISOR_PID", raising=False)
    assert system_control.supervisor_pid() is None
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", "1234")
    assert system_control.supervisor_pid() == 1234
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", " 42 ")
    assert system_control.supervisor_pid() == 42
    for value in ("", "0", "-5", "abc", "12.5"):
        monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", value)
        assert system_control.supervisor_pid() is None, value


def test_system_status_reports_supervisor_rates_and_paper_locks(monkeypatch):
    settings = get_settings()
    for attr, value in {
        "VERSION": "9.9.9-test",
        "ENVIRONMENT": "test",
        "BROKER": "paper",
        "PAPER_ONLY": True,
        "LIVE_TRADING_ENABLED": False,
        "EXECUTION_DRY_RUN": True,
        "REQUIRE_LIVE_CONFIRM": True,
        "LIVE_TRADING_ACK": "",
    }.items():
        monkeypatch.setattr(settings, attr, value)

    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", "9876")
    status = system_control.system_status()
    assert status["supervised"] is True
    assert status["api_pid"] == os.getpid()
    assert status["supervisor_pid"] == 9876
    assert status["self_restart_available"] is True
    assert status["restart_in_flight"] is False
    assert status["restart_rate_limit_seconds"] == 15
    assert status["restart_retry_after_seconds"] == 0
    assert status["last_restart_requested_at"] is None
    assert status["version"] == "9.9.9-test"
    assert status["environment"] == "test"
    assert status["restart_delay_seconds"] == 0.75
    assert status["paper_only"] == {
        "broker": "paper",
        "paper_only": True,
        "live_trading_enabled": False,
        "execution_dry_run": True,
        "require_live_confirm": True,
        "live_trading_ack_blank": True,
    }

    # Unsupervised + non-blank ACK are reported faithfully.
    monkeypatch.delenv("OMNITRADER_SUPERVISED", raising=False)
    monkeypatch.delenv("OMNITRADER_SUPERVISOR_PID", raising=False)
    monkeypatch.setattr(settings, "LIVE_TRADING_ACK", "some phrase")
    monkeypatch.setattr(settings, "LIVE_TRADING_ENABLED", True)
    status = system_control.system_status()
    assert status["supervised"] is False
    assert status["self_restart_available"] is False
    assert status["supervisor_pid"] is None
    assert status["paper_only"]["live_trading_ack_blank"] is False
    assert status["paper_only"]["live_trading_enabled"] is True


def test_schedule_self_restart_requires_supervisor(monkeypatch, fake_thread):
    monkeypatch.delenv("OMNITRADER_SUPERVISED", raising=False)
    with pytest.raises(system_control.NotSupervised):
        system_control.schedule_self_restart()
    assert fake_thread == []
    assert system_control.system_status()["last_restart_requested_at"] is None
    assert system_control.system_status()["restart_in_flight"] is False


def test_schedule_self_restart_spawns_daemon_worker_thread(monkeypatch, fake_thread):
    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", "4242")
    result = system_control.schedule_self_restart()
    assert result == {
        "scheduled": True,
        "pid": os.getpid(),
        "supervisor_pid": 4242,
        "exit_in_seconds": 0.75,
    }
    assert len(fake_thread) == 1
    thread = fake_thread[0]
    assert thread.started is True
    assert thread.target is system_control._restart_worker
    assert thread.args == (0.75,)
    assert thread.kwargs == {"name": "omnitrader-self-restart", "daemon": True}

    status = system_control.system_status()
    assert status["restart_in_flight"] is True
    assert status["last_restart_requested_at"]
    assert 1 <= status["restart_retry_after_seconds"] <= 15

    system_control.reset_for_tests()
    custom = system_control.schedule_self_restart(delay=0.25)
    assert custom["exit_in_seconds"] == 0.25
    assert len(fake_thread) == 2
    assert fake_thread[1].args == (0.25,)


def test_schedule_self_restart_in_flight_and_rate_limit(monkeypatch, fake_thread):
    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    system_control.schedule_self_restart()

    with pytest.raises(system_control.RestartRateLimited) as excinfo:
        system_control.schedule_self_restart()
    assert excinfo.value.retry_after_seconds == int(system_control.RESTART_RATE_LIMIT_SECONDS)
    assert len(fake_thread) == 1

    # Simulate the worker having exited the process 4 s ago while the rate
    # window is still open.
    system_control._restart_in_flight = False
    system_control._last_restart_at = time.monotonic() - 4.0
    with pytest.raises(system_control.RestartRateLimited) as excinfo:
        system_control.schedule_self_restart()
    assert 10 <= excinfo.value.retry_after_seconds <= 11
    assert len(fake_thread) == 1

    # After the 15 s window a new restart is allowed.
    system_control._last_restart_at = time.monotonic() - 20.0
    result = system_control.schedule_self_restart()
    assert result["scheduled"] is True
    assert len(fake_thread) == 2


def test_reset_for_tests_clears_state(monkeypatch):
    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    system_control._last_restart_at = time.monotonic()
    system_control._last_restart_requested_at = "2026-01-01T00:00:00+00:00"
    system_control._restart_in_flight = True
    status = system_control.system_status()
    assert status["restart_in_flight"] is True
    assert status["restart_retry_after_seconds"] > 0
    assert status["last_restart_requested_at"] == "2026-01-01T00:00:00+00:00"

    system_control.reset_for_tests()
    status = system_control.system_status()
    assert status["restart_in_flight"] is False
    assert status["restart_retry_after_seconds"] == 0
    assert status["last_restart_requested_at"] is None


def test_restart_worker_sleeps_then_exits(monkeypatch):
    calls = {}

    def fake_sleep(delay):
        calls["sleep"] = delay

    def fake_exit(code):
        calls["exit"] = code
        raise SystemExit(code)

    monkeypatch.setattr(system_control, "time", SimpleNamespace(sleep=fake_sleep))
    monkeypatch.setattr(system_control, "os", SimpleNamespace(_exit=fake_exit, getpid=os.getpid))

    with pytest.raises(SystemExit) as excinfo:
        system_control._restart_worker(1.25)
    assert excinfo.value.code == 0
    assert calls == {"sleep": 1.25, "exit": 0}

    calls.clear()
    with pytest.raises(SystemExit):
        system_control._restart_worker(-3.0)
    assert calls == {"sleep": 0.0, "exit": 0}


# --------------------------------------------------------------------------- #
# HTTP API tests
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


PASSWORD = "Str0ngPass!2026"


def _make_user(client: TestClient, prefix: str) -> dict:
    username = f"{prefix}_{uuid.uuid4().hex[:10]}"
    resp = client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    return {"id": resp.json()["id"], "username": username}


def _login(client: TestClient, username: str) -> dict:
    resp = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="module")
def regular_auth(client):
    user = _make_user(client, "sysuser")
    return _login(client, user["username"])


@pytest.fixture(scope="module")
def super_user(client):
    user = _make_user(client, "sysadmin")
    conn = sqlite3.connect(str(TEST_DB), timeout=10)
    try:
        conn.execute("UPDATE users SET is_superuser = 1 WHERE id = ?", (user["id"],))
        conn.commit()
    finally:
        conn.close()
    user["headers"] = _login(client, user["username"])
    return user


@pytest.fixture()
def super_auth(super_user):
    return super_user["headers"]


def test_system_routes_require_superuser(client, regular_auth):
    assert client.get("/api/settings/system").status_code == 401
    assert client.post("/api/settings/system/restart", json={"confirm": True}).status_code == 401

    assert client.get("/api/settings/system", headers=regular_auth).status_code == 403
    denied = client.post(
        "/api/settings/system/restart", headers=regular_auth, json={"confirm": True}
    )
    assert denied.status_code == 403


def test_system_status_route(client, super_auth, monkeypatch, fake_thread):
    monkeypatch.delenv("OMNITRADER_SUPERVISED", raising=False)
    monkeypatch.delenv("OMNITRADER_SUPERVISOR_PID", raising=False)
    resp = client.get("/api/settings/system", headers=super_auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["supervised"] is False
    assert body["self_restart_available"] is False
    assert body["supervisor_pid"] is None
    assert body["api_pid"] == os.getpid()
    assert body["restart_rate_limit_seconds"] == 15
    assert body["restart_delay_seconds"] == 0.75
    assert set(body["paper_only"]) == {
        "broker",
        "paper_only",
        "live_trading_enabled",
        "execution_dry_run",
        "require_live_confirm",
        "live_trading_ack_blank",
    }

    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", "5555")
    body = client.get("/api/settings/system", headers=super_auth).json()
    assert body["supervised"] is True
    assert body["self_restart_available"] is True
    assert body["supervisor_pid"] == 5555
    assert fake_thread == []


def test_system_restart_requires_confirm_and_supervisor(client, super_auth, monkeypatch, fake_thread):
    monkeypatch.delenv("OMNITRADER_SUPERVISED", raising=False)
    no_body = client.post("/api/settings/system/restart", headers=super_auth)
    assert no_body.status_code == 422

    for payload in ({}, {"confirm": False}):
        resp = client.post("/api/settings/system/restart", headers=super_auth, json=payload)
        assert resp.status_code == 400, resp.text
        assert "confirm" in resp.json()["detail"]

    unsupervised = client.post(
        "/api/settings/system/restart", headers=super_auth, json={"confirm": True}
    )
    assert unsupervised.status_code == 409
    assert "supervisor" in unsupervised.json()["detail"]
    assert fake_thread == []
    status = client.get("/api/settings/system", headers=super_auth).json()
    assert status["restart_in_flight"] is False
    assert status["last_restart_requested_at"] is None


def test_system_restart_success_rate_limit_and_audit_log(
    client, super_user, monkeypatch, fake_thread, caplog
):
    headers = super_user["headers"]
    monkeypatch.setenv("OMNITRADER_SUPERVISED", "1")
    monkeypatch.setenv("OMNITRADER_SUPERVISOR_PID", "4321")

    with caplog.at_level(logging.INFO, logger="app.routers.settings"):
        first = client.post("/api/settings/system/restart", headers=headers, json={"confirm": True})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["scheduled"] is True
    assert body["pid"] == os.getpid()
    assert body["supervisor_pid"] == 4321
    assert body["exit_in_seconds"] == 0.75
    assert len(fake_thread) == 1
    assert fake_thread[0].started is True
    assert fake_thread[0].target is system_control._restart_worker
    assert "System restart requested via API" in caplog.text
    assert super_user["username"] in caplog.text
    assert f"api_pid={os.getpid()}" in caplog.text

    status = client.get("/api/settings/system", headers=headers).json()
    assert status["restart_in_flight"] is True
    assert status["last_restart_requested_at"]
    assert 1 <= status["restart_retry_after_seconds"] <= 15

    # In-flight repeat -> 429 with Retry-After.
    inflight = client.post("/api/settings/system/restart", headers=headers, json={"confirm": True})
    assert inflight.status_code == 429
    assert int(inflight.headers["retry-after"]) == 15
    assert "rate-limited" in inflight.json()["detail"] or "progress" in inflight.json()["detail"]
    assert len(fake_thread) == 1

    # 5 seconds later the window is still open (Retry-After shrinks).
    system_control._restart_in_flight = False
    system_control._last_restart_at = time.monotonic() - 5.0
    window = client.post("/api/settings/system/restart", headers=headers, json={"confirm": True})
    assert window.status_code == 429
    assert int(window.headers["retry-after"]) == 10
    assert len(fake_thread) == 1

    # After the 15 s window expires a new restart is scheduled.
    system_control._last_restart_at = time.monotonic() - 30.0
    second = client.post("/api/settings/system/restart", headers=headers, json={"confirm": True})
    assert second.status_code == 200, second.text
    assert second.json()["scheduled"] is True
    assert len(fake_thread) == 2
