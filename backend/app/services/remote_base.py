"""HTTP adapter helpers for external trading services.

Each adapter attempts its remote service (when external agents are enabled) and
transparently falls back to the built-in engine so the endpoint never fails.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx

from app.services.base import BaseService
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)


_SHARED_CLIENT: Optional[httpx.AsyncClient] = None


def _shared_client(timeout: float) -> httpx.AsyncClient:
    """One process-wide ``AsyncClient`` shared by every remote agent adapter.

    A new ``RemoteService`` is built on every agent call, so a per-instance
    client leaked a connection pool and socket per call (CWE-772).
    """
    global _SHARED_CLIENT
    if _SHARED_CLIENT is None or _SHARED_CLIENT.is_closed:
        _SHARED_CLIENT = httpx.AsyncClient(timeout=timeout)
    return _SHARED_CLIENT


async def close_shared_client() -> None:
    """Release the shared client (called on application shutdown)."""
    global _SHARED_CLIENT
    if _SHARED_CLIENT is not None and not _SHARED_CLIENT.is_closed:
        await _SHARED_CLIENT.aclose()
    _SHARED_CLIENT = None


class RemoteService(BaseService):
    remote = True
    #: relative path used for signal requests
    signal_path = "/signal"
    #: relative path used to start
    start_path = "/start"
    #: relative path used to stop
    stop_path = "/stop"
    timeout = 30.0

    def __init__(self) -> None:
        super().__init__()
        self.base_url = getattr(self.settings, self.url_setting, "") if hasattr(self, "url_setting") else ""
        self.client = _shared_client(self.timeout)

    url_setting: str = ""

    async def close(self) -> None:
        await close_shared_client()

    async def _request(self, method: str, path: str, **kwargs) -> Optional[Dict[str, Any]]:
        if not (self.settings.USE_EXTERNAL_AGENTS and self.base_url):
            return None
        try:
            resp = await self.client.request(method, f"{self.base_url}{path}", **kwargs)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # pragma: no cover - depends on remote
            logger.debug("%s remote %s %s failed: %s", self.name, method, path, mask_secret(str(exc)))
            return None

    async def get_signal(self, symbol: str, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        config = config or {}
        remote = await self._request("POST", self.signal_path, json={"symbol": symbol, "config": config})
        if remote:
            remote.setdefault("action", remote.get("signal", "HOLD"))
            remote.setdefault("source", self.name)
            return remote
        result = await super().get_signal(symbol, config)
        result["source"] = self.name
        return result

    async def run(self, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        remote = await self._request("POST", self.start_path, json=config or {})
        if remote:
            return remote
        return {"status": "started", "service": self.name, "mode": "local", "config": config or {}}

    async def stop(self) -> Dict[str, Any]:
        remote = await self._request("POST", self.stop_path)
        if remote:
            return remote
        return {"status": "stopped", "service": self.name, "mode": "local"}

    async def status(self) -> Dict[str, Any]:
        remote = await self._request("GET", "/status")
        if remote:
            return remote
        return {"service": self.name, "status": "ready", "remote": False}
