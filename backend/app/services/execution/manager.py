"""Order manager: routes orders to the configured broker through the safety
guard, with risk checks, idempotency, order-lifecycle polling and DB
persistence of orders / positions / trades.
"""
from __future__ import annotations

import asyncio
import logging
import weakref
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.audit_log import AuditLog
from app.models.order import Order
from app.models.position import Position
from app.models.trade import Trade
from app.models.user import User
from app.services.execution.alpaca import AlpacaBroker
from app.services.execution.base import Broker, OrderRequest, OrderResult
from app.services.execution.ccxt_broker import CCXTBroker
from app.services.execution.deriv import DerivBroker
from app.services.execution.oanda import OandaBroker
from app.services.execution.paper import get_paper_broker
from app.services.safety import guard, record_trade_result

logger = logging.getLogger(__name__)
settings = get_settings()

# Per-event-loop lock serialising the idempotency check -> preflight -> submit
# -> persist sequence so two concurrent requests with the same client_order_id
# cannot both place an order (CWE-362). Weak keys avoid retaining loops.
_order_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _order_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _order_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _order_locks[loop] = lock
    return lock


def _record_order_metric(broker: str, status: str) -> None:
    try:
        from app.utils import metrics

        metrics.track_order(broker, status)
    except Exception:  # pragma: no cover - metrics must never break an order
        pass


# Live broker clients are cached so their HTTP/websocket connections are reused
# across requests and can be closed deterministically at shutdown or after a
# credential change. Building a new instance per call leaked a connection pool
# each time (CWE-772). Paper state stays a module singleton and is never cached
# here.
_BROKER_CACHE: Dict[str, Broker] = {}


def get_broker(name: Optional[str] = None, user_id: Optional[str] = None) -> Broker:
    name = (name or settings.BROKER or "paper").lower()
    if name == "paper":
        # Demo accounts are isolated per user; live brokers are account-wide.
        return get_paper_broker(user_id)
    cached = _BROKER_CACHE.get(name)
    if cached is not None:
        return cached
    if name == "alpaca":
        broker: Optional[Broker] = AlpacaBroker()
    elif name == "ccxt":
        broker = CCXTBroker()
    elif name == "oanda":
        broker = OandaBroker()
    elif name == "deriv":
        broker = DerivBroker()
    else:
        return get_paper_broker()
    _BROKER_CACHE[name] = broker
    return broker


async def close_brokers() -> None:
    """Close and forget every cached live broker client.

    Called on application shutdown and after a credential save so a changed key
    takes effect immediately instead of being masked by a cached client.
    """
    for broker in list(_BROKER_CACHE.values()):
        try:
            await broker.close()
        except Exception:  # pragma: no cover - best effort
            logger.debug("Failed to close broker %s", getattr(broker, "name", "?"))
    _BROKER_CACHE.clear()


class OrderManager:
    def __init__(self, broker: Optional[Broker] = None, user_id: Optional[str] = None) -> None:
        self.broker = broker or get_broker(user_id=user_id)

    # ------------------------------------------------------------------ #
    async def _context(self, symbol: str):
        from app.services.market_data import MarketDataService

        quote = None
        try:
            quote = await MarketDataService().get_quote(symbol)
        except Exception:
            quote = None
        account = await self.broker.get_account()
        positions = await self.broker.get_positions()
        snapshot = [
            {
                "symbol": p.symbol,
                "quantity": p.quantity,
                "value": p.market_value,
                "market_value": p.market_value,
                "unrealized_pnl": p.unrealized_pnl,
                "asset_class": p.asset_class or MarketDataService.classify(p.symbol),
            }
            for p in positions
        ]
        return quote, account, snapshot

    async def preview_order(
        self,
        user: User,
        db: AsyncSession,
        *,
        symbol: str,
        side: str,
        quantity: float,
        asset_class: str = "stock",
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
        trail_percent: Optional[float] = None,
        price: Optional[float] = None,
        confidence: Optional[float] = None,
        is_agent: bool = False,
    ) -> Dict[str, Any]:
        symbol = symbol.upper()
        quote, account, snapshot = await self._context(symbol)
        ref_price = float(price or limit_price or stop_price or (quote or {}).get("price") or 0.0)
        decision = await guard.preflight(
            db,
            user_id=user.id,
            broker_name=self.broker.name,
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            trail_percent=trail_percent,
            asset_class=asset_class,
            account_equity=account.equity,
            positions=snapshot,
            quote=quote,
            confidence=confidence,
            is_agent=is_agent,
            confirm=False,
            preview=True,
        )
        return {
            "approved": decision.approved,
            "reasons": decision.reasons,
            "warnings": decision.warnings,
            "metrics": decision.metrics,
            "quote_source": (quote or {}).get("source"),
            "reference_price": ref_price,
        }

    async def place_order(
        self,
        user: User,
        db: AsyncSession,
        *,
        symbol: str,
        side: str,
        quantity: float,
        asset_class: str = "stock",
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
        trail_percent: Optional[float] = None,
        price: Optional[float] = None,
        confidence: Optional[float] = None,
        is_agent: bool = False,
        confirm: bool = False,
        client_order_id: Optional[str] = None,
        enforce_risk: bool = True,  # kept for API compatibility; guards always apply
    ) -> Dict[str, Any]:
        async with _order_lock():
            return await self._place_order_impl(
                user,
                db,
                symbol=symbol,
                side=side,
                quantity=quantity,
                asset_class=asset_class,
                order_type=order_type,
                limit_price=limit_price,
                stop_price=stop_price,
                trail_percent=trail_percent,
                price=price,
                confidence=confidence,
                is_agent=is_agent,
                confirm=confirm,
                client_order_id=client_order_id,
                enforce_risk=enforce_risk,
            )

    async def _place_order_impl(
        self,
        user: User,
        db: AsyncSession,
        *,
        symbol: str,
        side: str,
        quantity: float,
        asset_class: str = "stock",
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
        trail_percent: Optional[float] = None,
        price: Optional[float] = None,
        confidence: Optional[float] = None,
        is_agent: bool = False,
        confirm: bool = False,
        client_order_id: Optional[str] = None,
        enforce_risk: bool = True,  # kept for API compatibility; guards always apply
    ) -> Dict[str, Any]:
        symbol = symbol.upper()

        # --- idempotency --------------------------------------------------
        if client_order_id:
            existing = (
                await db.execute(
                    select(Order).where(Order.user_id == user.id, Order.client_order_id == client_order_id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return {
                    "status": existing.status,
                    "order_id": str(existing.id),
                    "broker_order_id": existing.broker_order_id,
                    "filled_quantity": existing.filled_quantity,
                    "avg_fill_price": existing.avg_fill_price,
                    "reason": "duplicate client_order_id",
                    "idempotent": True,
                }

        quote, account, snapshot = await self._context(symbol)
        ref_price = float(price or limit_price or stop_price or (quote or {}).get("price") or 0.0)

        # --- safety gate --------------------------------------------------
        decision = await guard.preflight(
            db,
            user_id=user.id,
            broker_name=self.broker.name,
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            limit_price=limit_price,
            stop_price=stop_price,
            trail_percent=trail_percent,
            asset_class=asset_class,
            account_equity=account.equity,
            positions=snapshot,
            quote=quote,
            confidence=confidence,
            is_agent=is_agent,
            confirm=confirm,
            preview=False,
        )
        if not decision.approved:
            order = Order(
                user_id=user.id, broker=self.broker.name, client_order_id=client_order_id,
                symbol=symbol, asset_class=asset_class, side=side, order_type=order_type,
                quantity=quantity, limit_price=limit_price, status="rejected",
                reason=decision.reason[:256],
            )
            db.add(order)
            await db.flush()
            db.add(
                AuditLog(
                    user_id=user.id, action="order_rejected", resource="order",
                    resource_id=str(order.id),
                    details={"symbol": symbol, "side": side, "quantity": quantity,
                             "broker": self.broker.name, "reason": decision.reason[:256]},
                )
            )
            await db.commit()
            await db.refresh(order)
            _record_order_metric(self.broker.name, "rejected")
            return {"status": "rejected", "reason": decision.reason, "order_id": str(order.id), "metrics": decision.metrics}

        # --- submit -------------------------------------------------------
        result: OrderResult = await self.broker.submit_order(
            OrderRequest(
                symbol=symbol, side=side, quantity=quantity, order_type=order_type,
                limit_price=limit_price, stop_price=stop_price, trail_percent=trail_percent,
                asset_class=asset_class, client_order_id=client_order_id,
            )
        )
        # Resting paper orders (limit / stop / stop-limit / trailing-stop) stay
        # "new" until the sweep fills them; live brokers still get polled.
        if result.status == "new" and result.broker_order_id and self.broker.name != "paper":
            result = await self._poll_order(result)

        # --- fill sanity --------------------------------------------------
        if result.is_filled and ref_price > 0 and result.avg_fill_price > 0:
            slippage = abs(result.avg_fill_price / ref_price - 1.0) * 100.0
            if slippage > settings.MAX_FILL_SLIPPAGE_PCT:
                logger.warning("fill slippage %.2f%% on %s exceeds %.2f%%", slippage, symbol, settings.MAX_FILL_SLIPPAGE_PCT)

        # Keep the quote reference captured at placement so TCA can measure
        # implementation shortfall later, even if the quote source changes.
        raw_payload: Dict[str, Any] = dict(result.raw or {})
        if ref_price > 0:
            raw_payload.setdefault("reference_price", round(float(ref_price), 8))
            raw_payload.setdefault("quote_source", (quote or {}).get("source"))
        if stop_price is not None:
            raw_payload.setdefault("stop_price", stop_price)
        if trail_percent is not None:
            raw_payload.setdefault("trail_percent", trail_percent)

        order = Order(
            user_id=user.id,
            broker=self.broker.name,
            client_order_id=client_order_id,
            broker_order_id=result.broker_order_id,
            symbol=symbol,
            asset_class=asset_class,
            side=side,
            order_type=order_type,
            quantity=quantity,
            limit_price=limit_price,
            filled_quantity=result.filled_quantity,
            avg_fill_price=result.avg_fill_price,
            status=result.status,
            reason=result.reason,
            raw=raw_payload or None,
        )
        db.add(order)
        await db.flush()

        if result.is_filled:
            pnl, closed_qty = await self._apply_fill(db, user, symbol, side, result, asset_class)
            # Only a fill that actually closed (part of) a position updates the
            # consecutive-loss streak — opening a short or adding to a long is
            # not a trade outcome and must not reset the streak.
            if closed_qty > 1e-9:
                await record_trade_result(db, pnl)

        db.add(
            AuditLog(
                user_id=user.id, action="order_placed", resource="order",
                resource_id=str(order.id),
                details={"symbol": symbol, "side": side, "quantity": quantity,
                         "order_type": order_type, "broker": self.broker.name,
                         "status": result.status, "filled": result.filled_quantity,
                         "avg_fill_price": result.avg_fill_price, "live": not self.broker.name == "paper"},
            )
        )
        await db.commit()
        await db.refresh(order)
        _record_order_metric(self.broker.name, result.status)
        return {
            "status": result.status,
            "order_id": str(order.id),
            "broker_order_id": result.broker_order_id,
            "order_type": order_type,
            "filled_quantity": result.filled_quantity,
            "avg_fill_price": result.avg_fill_price,
            "reason": result.reason,
        }

    async def sync_open_orders(self, db: AsyncSession, user: User) -> list[Dict[str, Any]]:
        """Sweep resting paper orders and apply fills/rejections to the database.

        Paper orders (limit / stop / stop-limit / trailing-stop) rest on the
        broker until a later quote crosses their trigger. The execution API
        calls this before returning account/positions/orders so the DB orders,
        positions and trades stay in lock-step with the broker. Non-paper
        brokers do not expose ``sweep_open_orders`` and are a no-op here.
        """
        sweep = getattr(self.broker, "sweep_open_orders", None)
        if sweep is None:
            return []
        async with _order_lock():
            try:
                updates = await sweep()
            except Exception as exc:  # noqa: BLE001 - a sweep failure must not break reads
                logger.warning("Paper order sweep failed: %s", type(exc).__name__)
                return []
            if not updates:
                return []
            applied: list[Dict[str, Any]] = []
            for upd in updates:
                order = (
                    await db.execute(
                        select(Order).where(
                            Order.user_id == user.id,
                            Order.broker == self.broker.name,
                            Order.broker_order_id == str(upd.get("id", "")),
                        )
                    )
                ).scalar_one_or_none()
                if order is None:
                    continue
                prev_status = order.status
                if upd.get("status") == "new":
                    # Level-only update (trailing stop ratchet / stop-limit
                    # trigger): mirror the broker's trigger state into raw.
                    if order.status == "new":
                        raw_update = dict(order.raw or {})
                        raw_changed = False
                        for key in ("stop_trigger", "triggered"):
                            value = upd.get(key)
                            if value is not None and raw_update.get(key) != value:
                                raw_update[key] = value
                                raw_changed = True
                        if raw_changed:
                            order.raw = raw_update
                            applied.append(
                                {
                                    "order_id": str(order.id),
                                    "status": "new",
                                    "stop_trigger": raw_update.get("stop_trigger"),
                                    "triggered": raw_update.get("triggered"),
                                }
                            )
                    continue
                if upd.get("status") == "rejected":
                    if prev_status == "rejected":
                        continue
                    order.status = "rejected"
                    order.reason = str(upd.get("reason") or "rejected at trigger")[:256]
                    rejected_raw = dict(order.raw or {})
                    rejected_raw.update(
                        {
                            "status": "rejected",
                            "reason": order.reason,
                            "fee": 0.0,
                            "filled_quantity": 0.0,
                            "avg_fill_price": 0.0,
                            "market_price": upd.get("market_price"),
                        }
                    )
                    order.raw = rejected_raw
                    db.add(
                        AuditLog(
                            user_id=user.id,
                            action="order_rejected",
                            resource="order",
                            resource_id=str(order.id),
                            details={"symbol": order.symbol, "side": order.side, "broker": self.broker.name,
                                     "reason": order.reason, "triggered": True},
                        )
                    )
                    _record_order_metric(self.broker.name, "rejected")
                    applied.append({"order_id": str(order.id), "status": "rejected"})
                    continue
                if upd.get("status") != "filled" or prev_status == "filled":
                    continue
                order.filled_quantity = float(upd.get("filled_quantity") or order.quantity)
                order.avg_fill_price = float(upd.get("avg_fill_price") or 0.0)
                order.status = "filled"
                order.reason = ""
                # Mirror the broker's fill details (notably the fee that TCA sums)
                # into raw while keeping the placement reference/trigger fields.
                filled_raw = dict(order.raw or {})
                for key in (
                    "status", "filled_quantity", "avg_fill_price", "reason", "fee",
                    "market_price", "filled_at",
                ):
                    if upd.get(key) is not None:
                        filled_raw[key] = upd[key]
                order.raw = filled_raw
                result = OrderResult(
                    "filled", order.symbol, order.side, order.quantity,
                    filled_quantity=order.filled_quantity, avg_fill_price=order.avg_fill_price,
                    broker_order_id=order.broker_order_id, raw=dict(upd),
                )
                pnl, closed_qty = await self._apply_fill(
                    db, user, order.symbol, order.side, result, order.asset_class or "stock"
                )
                if closed_qty > 1e-9:
                    await record_trade_result(db, pnl)
                db.add(
                    AuditLog(
                        user_id=user.id,
                        action="order_filled_resting",
                        resource="order",
                        resource_id=str(order.id),
                        details={"symbol": order.symbol, "side": order.side, "order_type": order.order_type,
                                 "filled": order.filled_quantity, "avg_fill_price": order.avg_fill_price,
                                 "broker": self.broker.name},
                    )
                )
                _record_order_metric(self.broker.name, "filled")
                applied.append(
                    {
                        "order_id": str(order.id),
                        "status": "filled",
                        "filled_quantity": order.filled_quantity,
                        "avg_fill_price": order.avg_fill_price,
                    }
                )
            if applied:
                await db.commit()
            return applied

    async def _apply_fill(
        self, db: AsyncSession, user: User, symbol: str, side: str, result: OrderResult, asset_class: str
    ) -> Tuple[float, float]:
        """Apply a fill to the user's DB positions; return (realized_pnl, closed_qty)."""
        position_rows = (
            await db.execute(
                select(Position)
                .where(Position.user_id == user.id, Position.asset == symbol, Position.is_open == True)  # noqa: E712
                .order_by(Position.opened_at)
            )
        ).scalars().all()
        price = result.avg_fill_price
        remaining = float(result.filled_quantity or 0.0)
        pnl = 0.0
        closed_qty = 0.0
        if remaining <= 0:
            return 0.0, 0.0

        def _open_positions(want_side: str):
            return [p for p in position_rows if (p.side or "long") == want_side and p.quantity > 0]

        if side == "buy":
            # Cover open shorts first, then add any remainder to a long.
            for pos in _open_positions("short"):
                if remaining <= 1e-9:
                    break
                close_qty = min(remaining, pos.quantity)
                trade_pnl = (pos.entry_price - price) * close_qty
                pnl += trade_pnl
                closed_qty += close_qty
                pos.quantity -= close_qty
                pos.realized_pnl = (pos.realized_pnl or 0.0) + trade_pnl
                pos.current_price = price
                if pos.quantity <= 1e-9:
                    pos.is_open = False
                    pos.closed_at = datetime.utcnow()
                remaining -= close_qty
                db.add(Trade(user_id=user.id, position_id=pos.id, asset=symbol, side="buy",
                             quantity=close_qty, price=price, pnl=trade_pnl))
            if remaining > 1e-9:
                long_pos = _open_positions("long")
                long_pos = long_pos[0] if long_pos else None
                if long_pos is None:
                    long_pos = Position(
                        user_id=user.id, asset=symbol, asset_class=asset_class, side="long",
                        quantity=remaining, entry_price=price, current_price=price, is_open=True,
                    )
                    db.add(long_pos)
                    await db.flush()
                else:
                    total_qty = long_pos.quantity + remaining
                    long_pos.entry_price = (long_pos.entry_price * long_pos.quantity + price * remaining) / total_qty
                    long_pos.quantity = total_qty
                    long_pos.current_price = price
                db.add(Trade(user_id=user.id, position_id=long_pos.id, asset=symbol, side="buy",
                             quantity=remaining, price=price))
        else:
            # Close open longs first, then open/extend a short with the rest.
            for pos in _open_positions("long"):
                if remaining <= 1e-9:
                    break
                close_qty = min(remaining, pos.quantity)
                trade_pnl = (price - pos.entry_price) * close_qty
                pnl += trade_pnl
                closed_qty += close_qty
                pos.quantity -= close_qty
                pos.realized_pnl = (pos.realized_pnl or 0.0) + trade_pnl
                pos.current_price = price
                if pos.quantity <= 1e-9:
                    pos.is_open = False
                    pos.closed_at = datetime.utcnow()
                remaining -= close_qty
                db.add(Trade(user_id=user.id, position_id=pos.id, asset=symbol, side="sell",
                             quantity=close_qty, price=price, pnl=trade_pnl))
            if remaining > 1e-9:
                short_pos = _open_positions("short")
                short_pos = short_pos[0] if short_pos else None
                if short_pos is None:
                    short_pos = Position(
                        user_id=user.id, asset=symbol, asset_class=asset_class, side="short",
                        quantity=remaining, entry_price=price, current_price=price, is_open=True,
                    )
                    db.add(short_pos)
                    await db.flush()
                else:
                    total_qty = short_pos.quantity + remaining
                    short_pos.entry_price = (short_pos.entry_price * short_pos.quantity + price * remaining) / total_qty
                    short_pos.quantity = total_qty
                    short_pos.current_price = price
                db.add(Trade(user_id=user.id, position_id=short_pos.id, asset=symbol, side="sell",
                             quantity=remaining, price=price))
        return pnl, closed_qty

    async def _poll_order(self, result: OrderResult, attempts: int = 6, delay: float = 0.5) -> OrderResult:
        import asyncio

        for _ in range(attempts):
            try:
                state = await self.broker.get_order(result.broker_order_id or "")
            except Exception:
                state = {}
            if state:
                status = str(state.get("status", "")).lower()
                filled = float(state.get("filled_quantity") or 0)
                if filled:
                    result.filled_quantity = filled
                if state.get("avg_fill_price"):
                    result.avg_fill_price = float(state["avg_fill_price"])
                if status in ("filled", "canceled", "cancelled", "rejected", "expired"):
                    result.status = "filled" if status == "filled" else ("canceled" if status.startswith("cancel") else status)
                    result.raw = {**result.raw, "polled": state}
                    return result
            await asyncio.sleep(delay)
        return result

    async def status(self) -> Dict[str, Any]:
        try:
            account = await self.broker.get_account()
            positions = await self.broker.get_positions()
            return {
                "broker": self.broker.name,
                "connected": True,
                "cash": account.cash,
                "equity": account.equity,
                "buying_power": account.buying_power,
                "positions": len(positions),
            }
        except Exception as exc:  # pragma: no cover
            return {"broker": self.broker.name, "connected": False, "error": str(exc)}