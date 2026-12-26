"""Regression tests for the audit fixes in this pass:

* bcrypt runs on a worker thread and a missing account still pays the same
  verification cost (no event-loop blocking, no user-enumeration timing).
* The error middleware redacts credentials before logging them.
* New-install config defaults are safe (DEBUG off, no wildcard CORS) and the
  interactive API docs are hidden in production.
"""
import pytest
from fastapi import HTTPException, Request
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient


# --------------------------------------------------------------------------- #
# Auth: bcrypt off the event loop + timing equalization
# --------------------------------------------------------------------------- #
class _FakeDB:
    def __init__(self, user=None):
        self._user = user

    async def execute(self, statement):  # noqa: ARG002 - fake session interface
        class _Result:
            def __init__(self, user):
                self._user = user

            def scalar_one_or_none(self):
                return self._user

        return _Result(self._user)


def _request(client: tuple) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "headers": [],
            "query_string": b"",
            "client": client,
            "server": ("test", 80),
        }
    )


@pytest.mark.asyncio
async def test_authenticate_pays_bcrypt_for_missing_user(monkeypatch):
    """A login for an unknown username must still run a verification against the
    fixed dummy hash so the response time does not reveal account existence."""
    from app.routers import auth as auth_mod

    seen = {}

    def fake_verify(password, hashed):  # noqa: ARG001
        seen["hashed"] = hashed
        return False

    monkeypatch.setattr(auth_mod, "verify_password", fake_verify)

    req = _request(("203.0.113.7", 54321))
    with pytest.raises(HTTPException) as exc_info:
        await auth_mod._authenticate("ghost-user", "Secret12345", req, _FakeDB())
    assert exc_info.value.status_code == 401
    # The dummy (not a real user hash) was verified.
    assert seen["hashed"] == auth_mod._DUMMY_HASH


@pytest.mark.asyncio
async def test_authenticate_verifies_real_hash_for_existing_user(monkeypatch):
    from app.models.user import User
    from app.routers import auth as auth_mod

    seen = {}

    def fake_verify(password, hashed):  # noqa: ARG001
        seen["hashed"] = hashed
        return True

    monkeypatch.setattr(auth_mod, "verify_password", fake_verify)
    user = User(username="realuser", email="real@example.com", hashed_password="stored-hash", is_active=True)

    req = _request(("198.51.100.9", 1111))
    result = await auth_mod._authenticate("realuser", "Secret12345", req, _FakeDB(user))
    assert result is user
    assert seen["hashed"] == "stored-hash"
    assert seen["hashed"] != auth_mod._DUMMY_HASH


def test_login_and_register_work_end_to_end():
    """End-to-end smoke test: the to_thread refactor keeps register/login green."""
    from app.main import app

    with TestClient(app) as client:
        ok = client.post(
            "/api/auth/register",
            json={"username": "secuser", "email": "secuser@example.com", "password": "Secret12345"},
        )
        assert ok.status_code == 200
        assert "access_token" in ok.json()
        login = client.post("/api/auth/login", json={"username": "secuser", "password": "Secret12345"})
        assert login.status_code == 200
        token = login.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["username"] == "secuser"


# --------------------------------------------------------------------------- #
# Error middleware: secrets scrubbed from logs
# --------------------------------------------------------------------------- #
def test_error_middleware_redacts_secrets_in_log(monkeypatch):
    from app import middleware as mw

    captured = {}

    def fake_logger_error(event, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(mw.logger, "error", fake_logger_error)

    async def boom(request):  # noqa: ARG001
        raise RuntimeError("upstream rejected https://api.example.com/v1?apikey=sk-ABCDEFGHIJKLMNOP12345")

    app = Starlette(routes=[Route("/x", boom)], middleware=[Middleware(mw.ErrorHandlingMiddleware)])
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/x")
    assert resp.status_code == 500
    assert captured.get("error") is not None
    assert "sk-ABCDEFGHIJKLMNOP12345" not in captured["error"]
    assert "***REDACTED***" in captured["error"]


# --------------------------------------------------------------------------- #
# Config: safe defaults for new installs
# --------------------------------------------------------------------------- #
def test_config_secure_defaults():
    from app.config import Settings

    assert Settings.model_fields["DEBUG"].default is False
    assert Settings.model_fields["CORS_ORIGINS"].default == ""


# --------------------------------------------------------------------------- #
# Docs: hidden in production, present elsewhere
# --------------------------------------------------------------------------- #
def test_docs_urls_hidden_in_production():
    from app.main import _docs_urls

    prod = _docs_urls("production")
    assert prod["docs_url"] is None
    assert prod["redoc_url"] is None
    assert prod["openapi_url"] is None
    dev = _docs_urls("development")
    assert dev["docs_url"] == "/api/docs"
    assert dev["openapi_url"] == "/api/openapi.json"


def test_docs_enabled_in_test_environment():
    from app.main import app

    # conftest forces ENVIRONMENT=test, so the docs stay available for the
    # operator and for OpenAPI-driven tooling.
    assert app.docs_url == "/api/docs"
