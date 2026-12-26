"""Deprecated compatibility shim.

Historically this module targeted a placeholder host (``api.pmxt.io``). It now
delegates to :class:`app.services.prediction_markets.PredictionMarketClient`,
which uses the correct endpoints (``https://api.pmxt.dev`` by default) and the
unified PMXT / Polymarket / Kalshi fallbacks. Kept so any legacy import keeps
working and can never reach the wrong domain.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.services.prediction_markets import PredictionMarketClient


class PMXTClient:
    def __init__(self) -> None:
        self._client = PredictionMarketClient()

    async def get_markets(self) -> List[Dict[str, Any]]:
        return await self._client.get_markets(venue="pmxt")

    async def get_market(self, market_id: str) -> Dict[str, Any]:
        return await self._client.get_market(market_id)

    async def close(self) -> None:
        return None