"""Deriv broker adapter (WebSocket API v3).

Deriv is WebSocket-only. This adapter opens an authenticated session per call,
which is simple and robust for low-frequency order flow. Reads
``DERIV_APP_ID`` + ``DERIV_API_TOKEN``.

Contract parameters (type, duration, stake, symbol) can be supplied via
``OrderRequest.metadata``; sensible defaults come from settings. Note: Deriv
contracts cannot be cancelled once bought, so ``cancel_order`` returns False.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from app.config import get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot

logger = logging.getLogger(__name__)
settings = get_settings()


class DerivBroker(Broker):
    name = "deriv"

    @property
    def configured(self) -> bool:
        return bool(settings.DERIV_APP_ID and settings.DERIV_API_TOKEN)

    def _url(self) -> str:
        return f"{settings.DERIV_BASE_WS}?app_id={settings.DERIV_APP_ID}&l=EN"

    async def _call(self, payload: Dict[str, Any], expect_key: Optional[str] = None, timeout: float = 20.0) -> Dict[str, Any]:
        import websockets

        async with websockets.connect(self._url()) as ws:
            # Authorize
            await ws.send(json.dumps({"authorize": settings.DERIV_API_TOKEN}))
            auth = json.loads(await ws.recv())
            if auth.get("error"):
                raise RuntimeError(auth["error"].get("message", "authorize failed"))

            await ws.send(json.dumps(payload))
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                msg = json.loads(raw)
                if msg.get("error"):
                    raise RuntimeError(msg["error"].get("message", "deriv error"))
                if expect_key and expect_key in msg:
                    return msg
                if expect_key is None and ("balance" in msg or "buy" in msg or "portfolio" in msg):
                    return msg

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        if not self.configured:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="Deriv app_id/token not configured")
        md = req.metadata or {}
        contract_type = md.get("contract_type", settings.DERIV_DEFAULT_CONTRACT if req.side == "buy" else "PUT")
        stake = float(md.get("stake", settings.DERIV_DEFAULT_STAKE))
        duration = int(md.get("duration", settings.DERIV_DEFAULT_DURATION))
        duration_unit = md.get("duration_unit", settings.DERIV_DEFAULT_DURATION_UNIT)
        symbol = md.get("deriv_symbol", req.symbol)
        payload = {
            "buy": symbol,
            "price": stake,
            "parameters": {
                "amount": stake,
                "basis": "stake",
                "contract_type": contract_type,
                "currency": "USD",
                "duration": duration,
                "duration_unit": duration_unit,
                "symbol": symbol,
            },
        }
        try:
            msg = await self._call(payload, "buy")
            b = msg["buy"]
            return OrderResult(
                "filled", req.symbol, req.side, req.quantity,
                filled_quantity=req.quantity,
                avg_fill_price=float(b.get("buy_price", stake)),
                broker_order_id=str(b.get("contract_id")),
                raw=b,
            )
        except Exception as exc:  # pragma: no cover - network
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason=str(exc)[:300])

    async def cancel_order(self, order_id: str) -> bool:
        return False

    async def get_account(self) -> AccountSnapshot:
        if not self.configured:
            return AccountSnapshot(cash=0, equity=0, buying_power=0, broker=self.name)
        try:
            msg = await self._call({"balance": 1}, "balance")
            b = msg["balance"]
            bal = float(b.get("balance", 0))
            return AccountSnapshot(cash=bal, equity=bal, buying_power=bal, currency=b.get("currency", "USD"), broker=self.name)
        except Exception:
            return AccountSnapshot(cash=0, equity=0, buying_power=0, broker=self.name)

    async def get_positions(self) -> List[PositionSnapshot]:
        if not self.configured:
            return []
        try:
            msg = await self._call({"portfolio": 1}, "portfolio")
            out = []
            for c in msg["portfolio"].get("contracts", []):
                ctype = str(c.get("contract_type") or "").upper()
                # PUT/DOWN contracts are short exposure, not long. The quantity is
                # signed for the same reason as other brokers (short = negative).
                is_short = "PUT" in ctype or "DOWN" in ctype
                out.append(
                    PositionSnapshot(
                        symbol=c.get("symbol", ""),
                        quantity=-1.0 if is_short else 1.0,
                        avg_price=float(c.get("buy_price", 0)),
                        current_price=float(c.get("current_spot", c.get("buy_price", 0)) or 0),
                        market_value=float(c.get("buy_price", 0)),
                        unrealized_pnl=float(c.get("profit", 0) or 0),
                        side="short" if is_short else "long",
                        asset_class="forex",
                    )
                )
            return out
        except Exception:
            return []

    async def close(self) -> None:
        return None