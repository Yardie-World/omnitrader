"""Simulated paper-trading broker.

Fills market orders at the latest quote plus slippage, applies commission, and
tracks cash / signed positions in-process. Supports long **and short** positions.

Concurrency: all mutations of cash/positions/orders are guarded by an
``asyncio.Lock`` so concurrent requests cannot corrupt account state
(CWE-362). Price lookups happen outside the lock to avoid serialising network
calls.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.config import get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot
from app.services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, owner_id: Optional[str] = None) -> None:
        self.owner_id = owner_id
        self.settings = get_settings()
        self._market = MarketDataService()
        self.cash = float(self.settings.DEFAULT_ACCOUNT_SIZE)
        self.start_equity = self.cash
        # symbol -> {"qty": signed float, "avg_price": float, "asset_class": str}
        self.positions: Dict[str, Dict[str, Any]] = {}
        self.orders: List[Dict[str, Any]] = []
        self._seq = 0
        self._lock = asyncio.Lock()

    async def _price(self, symbol: str) -> float:
        quote = await self._market.get_quote(symbol)
        if not quote or not quote.get("price"):
            from datetime import date, timedelta

            end = date.today()
            start = end - timedelta(days=20)
            df = await self._market.get_history_df(symbol, start.isoformat(), end.isoformat(), "1d")
            if df is None or df.empty:
                raise ValueError(f"No price available for {symbol}")
            return float(df["close"].iloc[-1])
        return float(quote["price"])

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        if req.quantity <= 0:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="quantity must be > 0")

        # --- price lookup outside the lock ---------------------------------
        is_limit = bool(req.order_type == "limit" and req.limit_price)
        market = await self._price(req.symbol)
        if is_limit:
            limit = float(req.limit_price)
            # A limit order only fills when it is marketable; otherwise it rests
            # as "new". A limit must never fill through its own price, so no
            # slippage is applied on a limit fill.
            marketable = (req.side == "buy" and limit >= market) or (req.side == "sell" and limit <= market)
            if not marketable:
                async with self._lock:
                    self._seq += 1
                    resting = {
                        "id": f"paper-{self._seq}", "symbol": req.symbol, "side": req.side,
                        "quantity": req.quantity, "filled_quantity": 0.0,
                        "avg_fill_price": 0.0, "status": "new", "fee": 0.0,
                    }
                    self.orders.append(resting)
                return OrderResult(
                    "new", req.symbol, req.side, req.quantity,
                    filled_quantity=0.0, avg_fill_price=0.0,
                    broker_order_id=resting["id"], raw=resting,
                )
            fill = limit
        else:
            slippage = self.settings.EXECUTION_SLIPPAGE_BPS / 10_000.0
            fill = market * (1 + slippage) if req.side == "buy" else market * (1 - slippage)
        commission = self.settings.EXECUTION_COMMISSION_BPS / 10_000.0
        notional = fill * req.quantity
        fee = notional * commission
        signed = req.quantity if req.side == "buy" else -req.quantity

        # --- atomic mutation ------------------------------------------------
        async with self._lock:
            pos = self.positions.get(req.symbol, {"qty": 0.0, "avg_price": 0.0, "asset_class": req.asset_class or "stock"})
            old_qty = pos["qty"]

            if signed > 0:
                # Buying: cash out (opening a long or covering a short)
                if notional + fee > self.cash + 1e-6:
                    return OrderResult(
                        "rejected", req.symbol, req.side, req.quantity,
                        reason=f"insufficient cash (need {notional + fee:.2f}, have {self.cash:.2f})",
                    )
                self.cash -= notional + fee
            else:
                # Selling: cash in (closing a long or opening a short)
                self.cash += notional - fee

            new_qty = old_qty + signed
            if abs(new_qty) < 1e-9:
                self.positions.pop(req.symbol, None)
            else:
                same_direction = old_qty == 0 or (old_qty > 0) == (new_qty > 0)
                if same_direction and abs(new_qty) > abs(old_qty):
                    pos["avg_price"] = (pos["avg_price"] * abs(old_qty) + fill * req.quantity) / abs(new_qty)
                elif not same_direction:
                    pos["avg_price"] = fill
                pos["qty"] = new_qty
                pos["asset_class"] = req.asset_class or pos.get("asset_class") or "stock"
                self.positions[req.symbol] = pos

            self._seq += 1
            order = {
                "id": f"paper-{self._seq}",
                "symbol": req.symbol,
                "side": req.side,
                "quantity": req.quantity,
                "filled_quantity": req.quantity,
                "avg_fill_price": round(fill, 6),
                "status": "filled",
                "fee": round(fee, 4),
            }
            self.orders.append(order)

        return OrderResult(
            "filled", req.symbol, req.side, req.quantity,
            filled_quantity=req.quantity, avg_fill_price=round(fill, 6),
            broker_order_id=order["id"], raw=order,
        )

    async def cancel_order(self, order_id: str) -> bool:
        async with self._lock:
            for o in self.orders:
                if o["id"] == order_id:
                    o["status"] = "canceled"
                    return True
        return False

    async def get_order(self, order_id: str) -> Dict[str, Any]:
        async with self._lock:
            for o in self.orders:
                if o["id"] == order_id:
                    return dict(o)
        return {}

    async def _mark_to_market(self, snapshot: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
        prices = {}
        for sym in list(snapshot.keys()):
            try:
                prices[sym] = await self._price(sym)
            except Exception:
                prices[sym] = snapshot[sym]["avg_price"]
        return prices

    async def get_account(self) -> AccountSnapshot:
        async with self._lock:
            cash = self.cash
            snapshot = {s: dict(p) for s, p in self.positions.items()}
        prices = await self._mark_to_market(snapshot)
        equity = cash + sum(p["qty"] * prices.get(s, p["avg_price"]) for s, p in snapshot.items())
        return AccountSnapshot(cash=round(cash, 2), equity=round(equity, 2), buying_power=round(cash, 2), broker=self.name)

    async def get_positions(self) -> List[PositionSnapshot]:
        async with self._lock:
            snapshot = {s: dict(p) for s, p in self.positions.items()}
        prices = await self._mark_to_market(snapshot)
        out = []
        for sym, p in snapshot.items():
            price = prices.get(sym, p["avg_price"])
            qty = p["qty"]
            out.append(
                PositionSnapshot(
                    symbol=sym,
                    quantity=round(qty, 6),
                    avg_price=round(p["avg_price"], 6),
                    current_price=round(price, 6),
                    market_value=round(qty * price, 2),
                    unrealized_pnl=round((price - p["avg_price"]) * qty, 2),
                    side="long" if qty >= 0 else "short",
                    asset_class=str(p.get("asset_class") or "stock"),
                )
            )
        return out

    async def list_orders(self) -> List[Dict[str, Any]]:
        async with self._lock:
            return [dict(o) for o in self.orders]


# Paper state persists across requests. Each authenticated user gets their own
# broker so one account's virtual cash, positions and orders are never visible
# to (or spendable by) another user (CWE-639). ``user_id=None`` keeps a shared
# legacy instance for scripts/tests that do not run inside a user session.
_paper_singleton: PaperBroker | None = None
_paper_by_user: Dict[str, PaperBroker] = {}
_MAX_PAPER_ACCOUNTS = 2048


def get_paper_broker(user_id: Optional[str] = None) -> PaperBroker:
    global _paper_singleton
    if user_id is None:
        if _paper_singleton is None:
            _paper_singleton = PaperBroker()
        return _paper_singleton
    key = str(user_id)
    broker = _paper_by_user.get(key)
    if broker is None:
        if len(_paper_by_user) >= _MAX_PAPER_ACCOUNTS:
            # Bound memory: drop the oldest idle account (insertion order).
            oldest = next(iter(_paper_by_user), None)
            if oldest is not None:
                _paper_by_user.pop(oldest, None)
        broker = PaperBroker(owner_id=key)
        _paper_by_user[key] = broker
    return broker


def clear_paper_brokers() -> None:
    """Test helper: forget every in-memory paper account."""
    global _paper_singleton
    _paper_singleton = None
    _paper_by_user.clear()