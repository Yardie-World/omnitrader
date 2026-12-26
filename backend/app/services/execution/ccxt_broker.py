"""CCXT crypto-exchange broker adapter (optional dependency).

Requires ``ccxt`` (in requirements-ml.txt). Supports any CCXT exchange that
implements create_order / fetch_balance.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from app.config import get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot

logger = logging.getLogger(__name__)
settings = get_settings()


class CCXTBroker(Broker):
    name = "ccxt"

    def __init__(self, exchange: str = "binance") -> None:
        self.exchange_id = exchange
        self._ex = None

    def _client(self):
        if self._ex is None:
            import ccxt.async_support as ccxt

            klass = getattr(ccxt, self.exchange_id)
            self._ex = klass(
                {
                    "apiKey": settings.BINANCE_API_KEY,
                    "secret": settings.BINANCE_SECRET,
                    "enableRateLimit": True,
                }
            )
        return self._ex

    @property
    def configured(self) -> bool:
        return bool(settings.BINANCE_API_KEY and settings.BINANCE_SECRET)

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        if not self.configured:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="exchange keys not configured")
        try:
            ex = self._client()
            symbol = self._symbol(req.symbol)
            order = await ex.create_order(symbol, req.order_type, req.side, req.quantity, req.limit_price)
            filled = float(order.get("filled") or 0)
            return OrderResult(
                status="filled" if filled else "new",
                symbol=req.symbol,
                side=req.side,
                quantity=req.quantity,
                filled_quantity=filled,
                avg_fill_price=float(order.get("average") or order.get("price") or 0),
                broker_order_id=str(order.get("id")),
                raw=order,
            )
        except Exception as exc:  # pragma: no cover - network
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason=str(exc)[:300])

    async def cancel_order(self, order_id: str) -> bool:
        try:
            await self._client().cancel_order(order_id)
            return True
        except Exception:
            return False

    async def get_order(self, order_id: str) -> Dict[str, Any]:
        try:
            o = await self._client().fetch_order(order_id)
            filled = float(o.get("filled") or 0)
            return {
                "id": o.get("id"),
                "status": "filled" if filled else (o.get("status") or "new"),
                "filled_quantity": filled,
                "avg_fill_price": float(o.get("average") or o.get("price") or 0),
                "raw": o,
            }
        except Exception:
            return {}

    def _symbol(self, symbol: str) -> str:
        s = symbol.upper().replace("-", "/")
        if "/" in s:
            return s
        for suffix in ("USDT", "USDC", "USD"):
            if s.endswith(suffix) and len(s) > len(suffix):
                return f"{s[: -len(suffix)]}/USDT"
        return f"{s}/USDT"

    async def get_account(self) -> AccountSnapshot:
        try:
            bal = await self._client().fetch_balance()
            usdt = bal.get("USDT", {})
            total = float(usdt.get("total") or 0)
            free = float(usdt.get("free") or 0)
            return AccountSnapshot(cash=free, equity=total, buying_power=free, broker=self.name)
        except Exception:
            return AccountSnapshot(cash=0, equity=0, buying_power=0, broker=self.name)

    async def get_positions(self) -> List[PositionSnapshot]:
        try:
            ex = self._client()
            bal = await ex.fetch_balance()
            totals = bal.get("total", {}) or {}
            holdings = {a: float(v) for a, v in totals.items() if a != "USDT" and v}
            if not holdings:
                return []
            # Mark-to-market so the risk guard sees real exposure instead of 0.
            prices: Dict[str, float] = {}
            try:
                tickers = await ex.fetch_tickers([f"{a}/USDT" for a in holdings])
                for a in holdings:
                    t = tickers.get(f"{a}/USDT") or {}
                    prices[a] = float(t.get("last") or t.get("close") or 0.0)
            except Exception:
                prices = {}
            out = []
            for asset, qty in holdings.items():
                price = prices.get(asset, 0.0)
                out.append(
                    PositionSnapshot(
                        symbol=f"{asset}/USDT",
                        quantity=qty,
                        avg_price=0.0,
                        current_price=price,
                        market_value=round(qty * price, 2),
                        unrealized_pnl=0.0,
                        asset_class="crypto",
                    )
                )
            return out
        except Exception:
            return []

    async def close(self) -> None:
        if self._ex is not None:
            try:
                await self._ex.close()
            except Exception:
                pass
