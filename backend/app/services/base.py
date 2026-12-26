"""Base class for all agent/exchange adapters.

Every subclass can either talk to an external framework/service (when
configured) or fall back to the built-in engine, so a signal is *always*
produced rather than an error.
"""
from __future__ import annotations

from typing import Any, Dict

from app.config import get_settings
from app.services.local_engine import analyze_symbol


class BaseService:
    name: str = "base"
    #: if True this adapter may call a remote HTTP service
    remote: bool = False
    base_url: str = ""

    def __init__(self) -> None:
        self.settings = get_settings()

    async def get_signal(self, symbol: str, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        result = await analyze_symbol(symbol, config or {})
        result.setdefault("source", self.name)
        return result

    async def run(self, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        return {"status": "started", "service": self.name, "config": config or {}}

    async def stop(self) -> Dict[str, Any]:
        return {"status": "stopped", "service": self.name}

    async def status(self) -> Dict[str, Any]:
        return {"service": self.name, "status": "ready", "remote": self.remote}
