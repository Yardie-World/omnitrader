import asyncio
import json
import logging
import os
import sys
from typing import Any, Dict

from app.services import key_pool
from app.services.base import BaseService
from app.utils.security import mask_secret, sanitize_symbol

logger = logging.getLogger(__name__)


class TradingAgentsService(BaseService):
    """Multi-agent LLM trading framework.

    Uses the bundled ``agents/tradingagents`` runner when external agents are
    enabled; otherwise uses the built-in multi-sleeve engine.
    """

    name = "tradingagents"
    remote = True

    def __init__(self) -> None:
        super().__init__()
        self.path = self.settings.TRADINGAGENTS_PATH

    async def _external(self, symbol: str, config: Dict[str, Any]) -> Dict[str, Any] | None:
        if not self.settings.USE_EXTERNAL_AGENTS:
            return None
        path = str(self.path or "").strip()
        if not path or not os.path.isdir(path):
            logger.warning(
                "TradingAgents external runner unavailable: TRADINGAGENTS_PATH is not a directory"
            )
            return None
        sanitized = sanitize_symbol(symbol)
        env = os.environ.copy()
        openai_key = key_pool.next_key("OPENAI_API_KEY")
        anthropic_key = key_pool.next_key("ANTHROPIC_API_KEY")
        if openai_key:
            env["OPENAI_API_KEY"] = openai_key
        if anthropic_key:
            env["ANTHROPIC_API_KEY"] = anthropic_key
        cmd = [sys.executable, "-m", "tradingagents", "--ticker", sanitized, "--output", "json"]

        def _run():
            import subprocess

            return subprocess.run(cmd, cwd=path, env=env, capture_output=True, text=True, timeout=300)

        try:
            result = await asyncio.to_thread(_run)
            if result.returncode == 0 and result.stdout.strip():
                parsed = json.loads(result.stdout)
                if isinstance(parsed, dict):
                    return parsed
        except Exception as exc:  # pragma: no cover
            logger.warning("TradingAgents external call failed: %s", mask_secret(str(exc)))
        return None

    async def get_signal(self, symbol: str, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        config = config or {}
        external = await self._external(symbol, config)
        if external:
            external.setdefault("source", self.name)
            return external
        result = await super().get_signal(symbol, config)
        result["source"] = self.name
        return result
