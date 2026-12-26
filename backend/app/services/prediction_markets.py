"""Unified prediction-market client: PMXT (hosted/self-hosted) with direct
Polymarket (Gamma) and Kalshi public fallbacks, plus a deterministic sample
universe so the UI is always populated.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_settings
from app.services import key_pool
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

_SAMPLE: List[Dict[str, Any]] = [
    {"id": "sample-fed-cut", "venue": "sample", "question": "Will the Fed cut rates at the next meeting?",
     "category": "macro", "yes_price": 0.62, "no_price": 0.38, "volume": 1_240_000, "liquidity": 320_000},
    {"id": "sample-btc-100k", "venue": "sample", "question": "Will BTC close above $100k this quarter?",
     "category": "crypto", "yes_price": 0.47, "no_price": 0.53, "volume": 860_000, "liquidity": 190_000},
    {"id": "sample-spx-ath", "venue": "sample", "question": "Will the S&P 500 set a new all-time high this month?",
     "category": "equities", "yes_price": 0.55, "no_price": 0.45, "volume": 410_000, "liquidity": 95_000},
]

VENUES = ["pmxt", "polymarket", "kalshi"]


def _norm_pmxt(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for m in rows:
        outcomes = m.get("outcomes") or []
        yes = outcomes[0]["price"] if outcomes else None
        no = outcomes[1]["price"] if len(outcomes) > 1 else None
        out.append({
            "id": m.get("marketId") or m.get("id"),
            "venue": m.get("source_exchange") or "pmxt",
            "question": m.get("title") or m.get("question"),
            "category": m.get("category"),
            "yes_price": yes, "no_price": no,
            "volume": m.get("volume24h") or m.get("volume"),
            "liquidity": m.get("liquidity"),
        })
    return out


def _norm_polymarket(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    import json

    out = []
    for m in rows:
        try:
            prices = json.loads(m.get("outcomePrices", "[]"))
            outcomes = json.loads(m.get("outcomes", "[]"))
        except Exception:
            prices, outcomes = [], []
        out.append({
            "id": m.get("id"),
            "venue": "polymarket",
            "question": m.get("question"),
            "category": m.get("category"),
            "yes_price": float(prices[0]) if prices else None,
            "no_price": float(prices[1]) if len(prices) > 1 else None,
            "volume": m.get("volumeNum") or m.get("volume"),
            "liquidity": m.get("liquidityNum") or m.get("liquidity"),
        })
    return out


def _norm_kalshi(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for m in rows:
        yes = m.get("yes_bid", m.get("last_price"))
        out.append({
            "id": m.get("ticker"),
            "venue": "kalshi",
            "question": m.get("title"),
            "category": m.get("category"),
            "yes_price": (yes / 100.0) if isinstance(yes, (int, float)) else None,
            "no_price": (1 - yes / 100.0) if isinstance(yes, (int, float)) and yes is not None else None,
            "volume": m.get("volume"),
            "liquidity": m.get("open_interest"),
        })
    return out


class PredictionMarketClient:
    def __init__(self) -> None:
        self.timeout = settings.DATA_TIMEOUT_SECONDS

    async def _pmxt(self, query: str, limit: int) -> Optional[List[Dict[str, Any]]]:
        base = "PMXT_API_KEY"
        keys = key_pool.attempt_keys(base)
        if not keys and key_pool.has_keys(base):
            return None  # every configured key is cooling down
        candidates: List[Optional[str]] = list(keys) if keys else [None]
        params = {"limit": limit, **({"query": query} if query else {})}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                for key in candidates:
                    headers = {"Authorization": f"Bearer {key}"} if key else {}
                    resp = await client.get(
                        f"{settings.PMXT_BASE_URL}/v0/markets",
                        params=params,
                        headers=headers,
                    )
                    if key and resp.status_code in (401, 403, 429):
                        headers_obj = getattr(resp, "headers", None)
                        retry_after = headers_obj.get("retry-after") if headers_obj is not None else None
                        key_pool.note_failure(
                            base, key, status_code=resp.status_code,
                            retry_after=retry_after,
                            text=(getattr(resp, "text", "") or "")[:300],
                        )
                        continue
                    if resp.status_code != 200:
                        return None
                    data = resp.json()
                    rows = data.get("data") if isinstance(data, dict) else data
                    return _norm_pmxt(rows) if rows else None
        except Exception as exc:
            logger.debug("PMXT fetch failed: %s", mask_secret(str(exc)))
        return None

    async def _polymarket(self, limit: int) -> Optional[List[Dict[str, Any]]]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{settings.POLYMARKET_GAMMA_URL}/markets", params={"active": "true", "closed": "false", "limit": limit})
            if resp.status_code != 200:
                return None
            return _norm_polymarket(resp.json()) or None
        except Exception as exc:
            logger.debug("Polymarket fetch failed: %s", mask_secret(str(exc)))
            return None

    async def _kalshi(self, limit: int) -> Optional[List[Dict[str, Any]]]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{settings.KALSHI_BASE_URL}/markets", params={"limit": limit, "status": "open"})
            if resp.status_code != 200:
                return None
            return _norm_kalshi(resp.json().get("markets", [])) or None
        except Exception as exc:
            logger.debug("Kalshi fetch failed: %s", mask_secret(str(exc)))
            return None

    async def get_markets(self, venue: str = "auto", query: str = "", limit: int = 25) -> List[Dict[str, Any]]:
        chain = [venue] if venue and venue != "auto" else ["pmxt", "polymarket", "kalshi"]
        for v in chain:
            if v == "pmxt":
                res = await self._pmxt(query, limit)
            elif v == "polymarket":
                res = await self._polymarket(limit)
            elif v == "kalshi":
                res = await self._kalshi(limit)
            else:
                res = None
            if res:
                return res[:limit]
        return _SAMPLE[:limit]

    async def get_market(self, market_id: str) -> Dict[str, Any]:
        for row in await self.get_markets(limit=100):
            if str(row.get("id")) == str(market_id):
                return row
        return {}

    # ------------------------------------------------------------------ #
    # Trading (PMXT hosted writes)
    # ------------------------------------------------------------------ #
    @property
    def trading_configured(self) -> bool:
        return key_pool.has_keys("PMXT_API_KEY")

    async def _trade_post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.trading_configured:
            raise RuntimeError("PMXT_API_KEY not configured")
        base = "PMXT_API_KEY"
        keys = key_pool.attempt_keys(base)
        if not keys:
            raise RuntimeError("PMXT API keys are cooling down; try again later")
        last_error: Optional[Exception] = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for key in keys:
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                resp = await client.post(f"{settings.PMXT_TRADE_BASE_URL}{path}", json=payload, headers=headers)
                if resp.status_code in (401, 403, 429):
                    headers_obj = getattr(resp, "headers", None)
                    retry_after = headers_obj.get("retry-after") if headers_obj is not None else None
                    key_pool.note_failure(
                        base, key, status_code=resp.status_code,
                        retry_after=retry_after,
                        text=(getattr(resp, "text", "") or "")[:300],
                    )
                    last_error = RuntimeError(f"PMXT request rejected (HTTP {resp.status_code})")
                    continue
                resp.raise_for_status()
                return resp.json()
        if last_error is not None:
            raise last_error
        raise RuntimeError("PMXT_API_KEY not configured")

    async def create_order(
        self,
        market_id: str,
        outcome_id: str,
        side: str = "buy",
        amount: float = 5.0,
        denom: str = "usdc",
        slippage_pct: Optional[float] = None,
    ) -> Dict[str, Any]:
        payload = {
            "marketId": market_id,
            "outcomeId": outcome_id,
            "side": side,
            "type": "market",
            "amount": amount,
            "denom": denom,
        }
        if slippage_pct is not None:
            payload["slippagePct"] = slippage_pct
        return await self._trade_post("/v0/trade/createOrder", payload)

    async def get_balance(self) -> Dict[str, Any]:
        return await self._trade_post("/v0/user/balance", {})

    async def get_positions(self) -> list:
        res = await self._trade_post("/v0/user/positions", {})
        return res.get("data", res) if isinstance(res, dict) else res
