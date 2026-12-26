"""OANDA v20 broker adapter (forex / CFD).

Reads ``OANDA_API_TOKEN`` + ``OANDA_ACCOUNT_ID``; uses the practice endpoint
unless ``OANDA_ENV=live``. Instruments use OANDA's ``EUR_USD`` convention.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

import httpx

from app.config import get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot

logger = logging.getLogger(__name__)
settings = get_settings()


def oanda_instrument(symbol: str) -> str:
    s = symbol.upper().strip().replace("-", "_")
    if "_" in s and len(s) == 7:
        return s
    if "/" in s:
        a, b = s.split("/", 1)
        return f"{a}_{b}"
    if len(s) == 6:
        return f"{s[:3]}_{s[3:]}"
    return s


class OandaBroker(Broker):
    name = "oanda"

    def __init__(self) -> None:
        base = "https://api-fxtrade.oanda.com" if settings.OANDA_ENV == "live" else "https://api-fxpractice.oanda.com"
        self.base_url = base
        self.token = settings.OANDA_API_TOKEN
        self.account_id = settings.OANDA_ACCOUNT_ID
        self._client = httpx.AsyncClient(
            base_url=base,
            timeout=20.0,
            # Retry transient connection failures automatically.
            transport=httpx.AsyncHTTPTransport(retries=2),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept-Datetime-Format": "RFC3339",
            },
        )

    @property
    def configured(self) -> bool:
        return bool(self.token and self.account_id)

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        if not self.configured:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="OANDA token/account not configured")
        units = req.quantity if req.side == "buy" else -req.quantity
        order_type = "LIMIT" if req.order_type == "limit" and req.limit_price else "MARKET"
        body: Dict[str, Any] = {
            "order": {
                "type": order_type,
                "instrument": oanda_instrument(req.symbol),
                "units": str(units),
                "timeInForce": "GTC" if order_type == "LIMIT" else "FOK",
                "positionFill": "DEFAULT",
            }
        }
        if order_type == "LIMIT":
            body["order"]["price"] = str(req.limit_price)
        try:
            resp = await self._client.post(f"/v3/accounts/{self.account_id}/orders", json=body)
            resp.raise_for_status()
            data = resp.json()
            if "orderFillTransaction" in data:
                tx = data["orderFillTransaction"]
                return OrderResult(
                    "filled", req.symbol, req.side, req.quantity,
                    filled_quantity=abs(float(tx.get("units", req.quantity))),
                    avg_fill_price=float(tx.get("price", 0)),
                    broker_order_id=str(tx.get("id")),
                    raw=data,
                )
            if "orderCreateTransaction" in data:
                tx = data["orderCreateTransaction"]
                return OrderResult("new", req.symbol, req.side, req.quantity, broker_order_id=str(tx.get("id")), raw=data)
            reject = data.get("orderRejectTransaction", {})
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason=str(reject.get("rejectReason", "rejected")), raw=data)
        except httpx.HTTPError as exc:
            detail = getattr(exc, "response", None)
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason=(detail.text if detail is not None else str(exc))[:300])

    async def get_order(self, order_id: str) -> Dict[str, Any]:
        try:
            resp = await self._client.get(f"/v3/accounts/{self.account_id}/orders/{order_id}")
            resp.raise_for_status()
            o = resp.json().get("order", {})
            state = o.get("state", "")
            return {
                "id": o.get("id"),
                "status": "filled" if state == "FILLED" else "canceled" if state == "CANCELLED" else "new",
                "filled_quantity": float(o.get("units", 0)),
                "avg_fill_price": float(o.get("price", 0)),
                "raw": o,
            }
        except httpx.HTTPError:
            return {}

    async def cancel_order(self, order_id: str) -> bool:
        try:
            resp = await self._client.put(f"/v3/accounts/{self.account_id}/orders/{order_id}/cancel")
            return resp.status_code in (200, 201)
        except httpx.HTTPError:
            return False

    async def get_account(self) -> AccountSnapshot:
        try:
            resp = await self._client.get(f"/v3/accounts/{self.account_id}/summary")
            resp.raise_for_status()
            a = resp.json().get("account", {})
            return AccountSnapshot(
                cash=float(a.get("balance", 0)),
                equity=float(a.get("NAV", 0)),
                buying_power=float(a.get("marginAvailable", a.get("NAV", 0)) or 0),
                currency=a.get("currency", "USD"),
                broker=self.name,
            )
        except httpx.HTTPError:
            return AccountSnapshot(cash=0, equity=0, buying_power=0, broker=self.name)

    async def get_positions(self) -> List[PositionSnapshot]:
        try:
            resp = await self._client.get(f"/v3/accounts/{self.account_id}/openPositions")
            resp.raise_for_status()
            out = []
            for p in resp.json().get("positions", []):
                for side_name, sign in (("long", 1), ("short", -1)):
                    s = p.get(side_name) or {}
                    units = float(s.get("units", 0))
                    if units:
                        units_abs = abs(units)
                        avg = float(s.get("averagePrice", 0))
                        upl = float(s.get("unrealizedPL", 0) or 0)
                        # Recover the mark price from P&L (long: PL=(px-avg)*q,
                        # short: PL=(avg-px)*q) so market_value is not 0 — a zero
                        # market_value blinds the exposure/concentration guard.
                        cur = avg + (upl / units_abs) * (1 if sign > 0 else -1) if units_abs else avg
                        out.append(
                            PositionSnapshot(
                                symbol=p.get("instrument", "").replace("_", ""),
                                # Signed quantity (short = negative) so the safety guard's
                                # "sell only what you hold" check cannot mistake a short
                                # position for a long one and allow adding to the short.
                                quantity=units_abs if sign > 0 else -units_abs,
                                avg_price=avg,
                                current_price=cur,
                                market_value=round(units_abs * cur, 2),
                                unrealized_pnl=upl,
                                side="long" if sign > 0 else "short",
                                asset_class="forex",
                            )
                        )
            return out
        except httpx.HTTPError:
            return []

    async def close(self) -> None:
        await self._client.aclose()