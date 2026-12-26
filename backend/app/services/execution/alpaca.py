"""Alpaca broker adapter (REST, no SDK dependency).

Uses the paper endpoint by default. Reads ``ALPACA_API_KEY`` / ``ALPACA_SECRET``
from settings. Handles both equities (``AAPL``) and crypto (``BTC/USD``).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot

logger = logging.getLogger(__name__)
settings = get_settings()


def alpaca_symbol(symbol: str, asset_class: str = "stock") -> str:
    s = symbol.upper().strip().replace("-", "/")
    if asset_class == "crypto" or "/" in s:
        if "/" not in s:
            if s.endswith("USDT"):
                s = f"{s[:-4]}/USD"
            elif s.endswith("USD") and len(s) > 3:
                s = f"{s[:-3]}/USD"
            else:
                s = f"{s}/USD"
        base, quote = s.split("/", 1)
        if quote == "USDT":
            quote = "USD"
        return f"{base}/{quote}"
    return s.replace("/", "")


class AlpacaBroker(Broker):
    name = "alpaca"

    def __init__(self) -> None:
        self.base_url = settings.ALPACA_BASE_URL.rstrip("/")
        self.api_key = settings.ALPACA_API_KEY
        self.api_secret = settings.ALPACA_SECRET
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=20.0,
            # Retry transient connection failures automatically.
            transport=httpx.AsyncHTTPTransport(retries=2),
            headers={
                "APCA-API-KEY-ID": self.api_key,
                "APCA-API-SECRET-KEY": self.api_secret,
                "Content-Type": "application/json",
            },
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def _normalize_order(self, o: Dict[str, Any], req: OrderRequest) -> OrderResult:
        status = str(o.get("status", "")).lower()
        mapped = "filled" if status == "filled" else "canceled" if status in ("canceled", "cancelled", "expired") else "new"
        return OrderResult(
            status=mapped,
            symbol=req.symbol,
            side=req.side,
            quantity=req.quantity,
            filled_quantity=float(o.get("filled_qty") or 0),
            avg_fill_price=float(o.get("filled_avg_price") or 0),
            broker_order_id=str(o.get("id")),
            reason=str(o.get("status", "")),
            raw=o,
        )

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        if not self.configured:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="Alpaca keys not configured")
        payload: Dict[str, Any] = {
            "symbol": alpaca_symbol(req.symbol, req.asset_class),
            "qty": req.quantity,
            "side": req.side,
            "type": req.order_type,
            "time_in_force": "gtc",
        }
        if req.order_type == "limit" and req.limit_price:
            payload["limit_price"] = req.limit_price
        try:
            resp = await self._client.post("/v2/orders", json=payload)
            resp.raise_for_status()
            return self._normalize_order(resp.json(), req)
        except httpx.HTTPError as exc:
            detail = getattr(exc, "response", None)
            msg = detail.text if detail is not None else str(exc)
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason=msg[:300])

    async def get_order(self, order_id: str) -> Dict[str, Any]:
        try:
            resp = await self._client.get(f"/v2/orders/{order_id}")
            resp.raise_for_status()
            o = resp.json()
            return {
                "id": o.get("id"),
                "status": o.get("status"),
                "filled_quantity": float(o.get("filled_qty") or 0),
                "avg_fill_price": float(o.get("filled_avg_price") or 0),
                "raw": o,
            }
        except httpx.HTTPError:
            return {}

    async def cancel_order(self, order_id: str) -> bool:
        try:
            resp = await self._client.delete(f"/v2/orders/{order_id}")
            return resp.status_code in (200, 204)
        except httpx.HTTPError:
            return False

    async def get_account(self) -> AccountSnapshot:
        try:
            resp = await self._client.get("/v2/account")
            resp.raise_for_status()
            a = resp.json()
            return AccountSnapshot(
                cash=float(a.get("cash", 0)),
                equity=float(a.get("equity", 0)),
                buying_power=float(a.get("buying_power", 0)),
                currency=a.get("currency", "USD"),
                broker=self.name,
            )
        except httpx.HTTPError:
            return AccountSnapshot(cash=0, equity=0, buying_power=0, broker=self.name)

    async def get_positions(self) -> List[PositionSnapshot]:
        try:
            resp = await self._client.get("/v2/positions")
            resp.raise_for_status()
            out = []
            for p in resp.json():
                qty = float(p.get("qty", 0))
                out.append(
                    PositionSnapshot(
                        symbol=p.get("symbol", ""),
                        quantity=qty,
                        avg_price=float(p.get("avg_entry_price", 0)),
                        current_price=float(p.get("current_price", 0) or 0),
                        market_value=float(p.get("market_value", 0) or 0),
                        unrealized_pnl=float(p.get("unrealized_pl", 0) or 0),
                        side="long" if qty >= 0 else "short",
                    )
                )
            return out
        except httpx.HTTPError:
            return []

    async def list_orders(self) -> List[Dict[str, Any]]:
        try:
            resp = await self._client.get("/v2/orders", params={"status": "all", "limit": 50})
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPError:
            return []

    async def close(self) -> None:
        await self._client.aclose()