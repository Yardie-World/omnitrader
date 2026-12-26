"""Execution API — demo/real account modes, brokers, order preview/placement, and safety controls."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.order import Order
from app.models.user import User
from app.routers.auth import get_current_superuser, get_current_user
from app.services import safety
from app.services.execution import accounts
from app.services.execution import manager as execution_manager
from app.services.execution.manager import OrderManager

router = APIRouter()
settings = get_settings()


class OrderBody(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    symbol: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")
    side: str = Field(..., pattern="^(buy|sell)$")
    quantity: float = Field(..., gt=0)
    asset_class: Literal["stock", "crypto", "forex", "commodity", "prediction"] = "stock"
    order_type: str = Field("market", pattern="^(market|limit)$")
    limit_price: Optional[float] = Field(default=None, gt=0)
    price: Optional[float] = Field(default=None, gt=0)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    is_agent: bool = False
    confirm: bool = False
    client_order_id: Optional[str] = Field(default=None, max_length=64)


class KillSwitchBody(BaseModel):
    active: bool
    reason: str = Field(default="manual", max_length=256)


class AccountModeBody(BaseModel):
    mode: Literal["demo", "real"]


async def _ctx(db: AsyncSession, user_id):
    """(display_mode, saved_mode, locked, lock_reasons) — see accounts.mode_context."""
    return await accounts.mode_context(db, user_id)


def _direct_broker(saved_mode: Optional[str], user_id):
    """Broker for read/cancel calls. Explicit demo always uses this user's paper broker."""
    if saved_mode == "demo":
        return execution_manager.get_broker(accounts.DEMO_BROKER, user_id=user_id)
    return execution_manager.get_broker(user_id=user_id)


def _manager_for(saved_mode: Optional[str], user_id) -> OrderManager:
    """Order manager for the selected account. Legacy (no saved mode) keeps settings.BROKER."""
    if saved_mode == "demo":
        return OrderManager(broker=execution_manager.get_broker(accounts.DEMO_BROKER, user_id=user_id))
    return OrderManager(user_id=user_id)


# --------------------------------------------------------------------------- #
# Account mode: Demo (paper) vs Real (live broker, server-armed only)
# --------------------------------------------------------------------------- #
@router.get("/accounts")
async def execution_accounts(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Current account mode plus demo/real readiness, activation checklist and funding guide."""
    mode, saved, _locked, _reasons = await _ctx(db, user.id)
    return accounts.overview(mode, saved)


@router.put("/account-mode")
async def set_execution_account_mode(
    body: AccountModeBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Persist the Demo/Real choice for this user.

    Selecting ``real`` while the server-side locks are still closed is allowed so
    the UI can show the activation checklist, but real orders remain blocked.
    """
    await accounts.set_saved_mode(db, user.id, body.mode)
    mode, saved, _locked, _reasons = await _ctx(db, user.id)
    return accounts.overview(mode, saved)


@router.get("/status")
async def execution_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    mode, saved, locked, reasons = await _ctx(db, user.id)
    if locked:
        real = accounts.real_summary()
        return {
            "broker": real["broker"], "mode": "real", "connected": False, "locked": True,
            "reasons": reasons, "positions": 0, "cash": None, "equity": None, "buying_power": None,
        }
    broker = _direct_broker(saved, user.id)
    status = await OrderManager(broker=broker).status()
    return {**status, "mode": mode, "locked": False}


@router.get("/account")
async def account(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    mode, saved, locked, reasons = await _ctx(db, user.id)
    if locked:
        real = accounts.real_summary()
        return {
            "broker": real["broker"], "broker_label": real["broker_label"], "mode": "real",
            "connected": False, "locked": True, "simulated": False, "reasons": reasons,
            "cash": None, "equity": None, "buying_power": None, "currency": "USD",
        }
    broker = _direct_broker(saved, user.id)
    snap = await broker.get_account()
    simulated = snap.broker in safety.PAPER_BROKERS
    return {
        "broker": snap.broker, "mode": mode, "connected": True, "locked": False,
        "simulated": simulated, "cash": snap.cash, "equity": snap.equity,
        "buying_power": snap.buying_power, "currency": snap.currency,
    }


@router.get("/positions")
async def positions(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, saved, locked, _reasons = await _ctx(db, user.id)
    if locked:
        return []
    broker = _direct_broker(saved, user.id)
    return [
        {"symbol": p.symbol, "quantity": p.quantity, "avg_price": p.avg_price, "current_price": p.current_price,
         "market_value": p.market_value, "unrealized_pnl": p.unrealized_pnl, "side": p.side, "asset_class": p.asset_class}
        for p in await broker.get_positions()
    ]


@router.get("/safety")
async def safety_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    mode, saved, locked, reasons = await _ctx(db, user.id)
    armed, arm_reason = safety.live_trading_armed()
    real = accounts.real_summary()
    effective_broker = accounts.DEMO_BROKER if saved == "demo" else (settings.BROKER or "paper")
    return {
        "broker": effective_broker,
        "mode": mode,
        "saved_mode": saved,
        "account_locked": locked,
        "lock_reasons": reasons,
        "real_ready": real["ready"],
        "real_broker_label": real["broker_label"],
        "armed": armed,
        "arm_reason": arm_reason,
        "paper_only": settings.PAPER_ONLY,
        "live_enabled": settings.LIVE_TRADING_ENABLED,
        "dry_run": settings.EXECUTION_DRY_RUN,
        "kill_switch": await safety.kill_switch_active(db),
        "kill_reason": await safety.kill_switch_reason(db),
        "allowlist": safety.allowlist(),
        "limits": {
            "max_order_notional": settings.MAX_ORDER_NOTIONAL,
            "max_order_quantity": settings.MAX_ORDER_QUANTITY,
            "max_open_positions": settings.MAX_OPEN_POSITIONS,
            "max_portfolio_exposure_pct": settings.MAX_PORTFOLIO_EXPOSURE_PCT,
            "max_daily_orders": settings.MAX_DAILY_ORDERS,
            "max_orders_per_minute": settings.MAX_ORDERS_PER_MINUTE,
            "max_daily_loss_pct": settings.MAX_DAILY_LOSS_PCT,
            "max_drawdown_pct": settings.MAX_DRAWDOWN_PCT,
            "max_consecutive_losses": settings.MAX_CONSECUTIVE_LOSSES,
            "min_signal_confidence": settings.MIN_SIGNAL_CONFIDENCE,
            "allow_shorting": settings.ALLOW_SHORTING,
            "block_synthetic_live": settings.BLOCK_SYNTHETIC_LIVE_DATA,
        },
    }


@router.post("/kill-switch")
async def kill_switch(body: KillSwitchBody, user: User = Depends(get_current_superuser), db: AsyncSession = Depends(get_db)):
    from app.models.audit_log import AuditLog

    await safety.set_kill_switch(db, body.active, body.reason)
    db.add(AuditLog(user_id=user.id, action="kill_switch", resource="system",
                    resource_id="kill_switch", details={"active": body.active, "reason": body.reason}))
    await db.commit()
    return {"kill_switch": body.active, "reason": body.reason}


@router.post("/preview")
async def preview_order(body: OrderBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Evaluate an order against every safety guard WITHOUT submitting it."""
    mode, saved, locked, reasons = await _ctx(db, user.id)
    if locked:
        return {
            "approved": False,
            "reasons": reasons,
            "warnings": [],
            "metrics": {"is_live": True, "mode": "real", "locked": True},
            "quote_source": None,
            "reference_price": float(body.price or body.limit_price or 0.0),
            "mode": "real",
            "locked": True,
        }
    result = await _manager_for(saved, user.id).preview_order(
        user, db, symbol=body.symbol, side=body.side, quantity=body.quantity,
        asset_class=body.asset_class, order_type=body.order_type, limit_price=body.limit_price,
        price=body.price, confidence=body.confidence, is_agent=body.is_agent,
    )
    return {**result, "mode": mode, "locked": False}


@router.post("/order")
async def place_order(body: OrderBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, saved, locked, reasons = await _ctx(db, user.id)
    if locked:
        raise HTTPException(400, "; ".join(reasons)[:500])
    effective_broker = accounts.DEMO_BROKER if saved == "demo" else (settings.BROKER or "paper")
    if saved != "demo" and safety.is_live_broker(effective_broker) and settings.EXECUTION_DRY_RUN:
        raise HTTPException(400, "Live execution disabled (EXECUTION_DRY_RUN=true).")
    result = await _manager_for(saved, user.id).place_order(
        user, db,
        symbol=body.symbol, side=body.side, quantity=body.quantity, asset_class=body.asset_class,
        order_type=body.order_type, limit_price=body.limit_price, price=body.price,
        confidence=body.confidence, is_agent=body.is_agent, confirm=body.confirm,
        client_order_id=body.client_order_id,
    )
    if result["status"] == "rejected":
        raise HTTPException(400, result.get("reason", "order rejected"))
    return result


@router.get("/orders")
async def list_orders(limit: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, saved, _locked, _reasons = await _ctx(db, user.id)
    query = select(Order).where(Order.user_id == user.id)
    if saved == "demo":
        query = query.where(Order.broker == accounts.DEMO_BROKER)
    elif saved == "real":
        query = query.where(Order.broker != accounts.DEMO_BROKER)
    rows = (await db.execute(query.order_by(Order.created_at.desc()).limit(limit))).scalars().all()
    return [
        {"id": str(o.id), "broker": o.broker, "symbol": o.symbol, "side": o.side, "quantity": o.quantity,
         "filled_quantity": o.filled_quantity, "avg_fill_price": o.avg_fill_price, "status": o.status,
         "reason": o.reason, "created_at": o.created_at.isoformat() if o.created_at else None}
        for o in rows
    ]


@router.delete("/order/{order_id}")
async def cancel_order(order_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, saved, locked, reasons = await _ctx(db, user.id)
    order = (await db.execute(select(Order).where(Order.id == order_id, Order.user_id == user.id))).scalar_one_or_none()
    if not order:
        raise HTTPException(404, "Order not found")
    if locked:
        raise HTTPException(400, "; ".join(reasons)[:500])
    if saved == "demo" and order.broker != accounts.DEMO_BROKER:
        raise HTTPException(400, "This order belongs to the Real account. Switch to Real to cancel it.")
    if saved == "real" and order.broker == accounts.DEMO_BROKER:
        raise HTTPException(400, "This order belongs to the Demo account. Switch to Demo to cancel it.")
    # A filled/rejected/expired order cannot be canceled; without this check a
    # filled order would be relabelled "canceled" even though its fill stands.
    if order.status in ("filled", "canceled", "cancelled", "rejected", "expired"):
        raise HTTPException(400, f"Order is already {order.status} and cannot be canceled.")
    ok = await _direct_broker(saved, user.id).cancel_order(order.broker_order_id or "")
    if ok:
        order.status = "canceled"
        await db.commit()
    return {"canceled": ok}


@router.get("/brokers")
async def brokers(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    mode, _saved, _locked, _reasons = await _ctx(db, user.id)
    return {
        "active": settings.BROKER,
        "mode": mode,
        "dry_run": settings.EXECUTION_DRY_RUN,
        "available": [
            {"name": "paper", "configured": True, "description": "Simulated fills, long + short (default, Demo account)"},
            {"name": "alpaca", "configured": bool(settings.ALPACA_API_KEY and settings.ALPACA_SECRET), "description": f"Alpaca stocks/crypto ({settings.ALPACA_BASE_URL})"},
            {"name": "ccxt", "configured": bool(settings.BINANCE_API_KEY and settings.BINANCE_SECRET), "description": "CCXT crypto exchange (Binance)"},
            {"name": "oanda", "configured": bool(settings.OANDA_API_TOKEN and settings.OANDA_ACCOUNT_ID), "description": f"OANDA forex/CFD ({settings.OANDA_ENV})"},
            {"name": "deriv", "configured": bool(settings.DERIV_APP_ID and settings.DERIV_API_TOKEN), "description": f"Deriv synthetic/forex contracts ({settings.DERIV_ACCOUNT_TYPE})"},
        ],
    }
