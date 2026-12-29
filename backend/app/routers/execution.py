"""Execution API — demo/real account modes, brokers, order preview/placement, safety controls,
paper execution algos (TWAP/VWAP) and transaction-cost analysis."""
import math
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.order import Order
from app.models.user import User
from app.routers.auth import get_current_superuser, get_current_user
from app.services import safety
from app.services.execution import accounts, algos
from app.services.execution import manager as execution_manager
from app.services.execution.manager import OrderManager
from app.services.execution.paper import PaperBroker
from app.services.market_data import MarketDataService

router = APIRouter()
settings = get_settings()


class OrderBody(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    symbol: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")
    side: str = Field(..., pattern="^(buy|sell)$")
    quantity: float = Field(..., gt=0)
    asset_class: Literal["stock", "crypto", "forex", "commodity", "prediction"] = "stock"
    order_type: str = Field("market", pattern="^(market|limit|stop|stop_limit|trailing_stop)$")
    limit_price: Optional[float] = Field(default=None, gt=0)
    stop_price: Optional[float] = Field(default=None, gt=0)
    trail_percent: Optional[float] = Field(default=None, gt=0, le=50)
    price: Optional[float] = Field(default=None, gt=0)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    is_agent: bool = False
    confirm: bool = False
    client_order_id: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _check_advanced_order_fields(self):
        # Advanced order types need their trigger field at schema level; the
        # exact numeric bounds are re-checked by the trading guard so previews
        # can explain rejections. limit_price for `limit` stays a guard check.
        if self.order_type in ("stop", "stop_limit") and self.stop_price is None:
            raise ValueError(f"{self.order_type} order requires stop_price")
        if self.order_type == "trailing_stop" and self.trail_percent is None:
            raise ValueError("trailing_stop order requires trail_percent")
        return self


class AlgoBody(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    symbol: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")
    side: str = Field(..., pattern="^(buy|sell)$")
    quantity: float = Field(..., gt=0)
    asset_class: Literal["stock", "crypto", "forex", "commodity", "prediction"] = "stock"
    algo_type: Literal["twap", "vwap"] = "twap"
    duration_minutes: int = Field(default=10, ge=1, le=240)
    slices: int = Field(default=5, ge=2, le=100)
    limit_price: Optional[float] = Field(default=None, gt=0)
    price: Optional[float] = Field(default=None, gt=0)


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


def _paper_account_active(saved_mode: Optional[str]) -> bool:
    """True when the active execution account routes to the built-in paper broker."""
    if saved_mode == "demo":
        return True
    if saved_mode == "real":
        return False
    return (settings.BROKER or "paper").lower() in safety.PAPER_BROKERS


async def _sync_paper(db: AsyncSession, user: User, saved_mode: Optional[str]) -> None:
    """Fill/reject resting paper orders against the latest quote and sync the DB.

    Only runs when the active account is the Demo/paper broker. Live brokers are
    untouched. Failures are swallowed so read endpoints never break because a
    single symbol has no quote.
    """
    if not _paper_account_active(saved_mode):
        return
    broker_name = accounts.DEMO_BROKER if saved_mode == "demo" else (settings.BROKER or "paper").lower()
    broker = execution_manager.get_broker(broker_name, user_id=user.id)
    if not isinstance(broker, PaperBroker):
        return
    try:
        await OrderManager(broker=broker).sync_open_orders(db, user)
    except Exception:  # noqa: BLE001 - sweep is best effort
        pass


def _order_extras(order: Order) -> dict:
    raw = order.raw if isinstance(order.raw, dict) else {}
    return {
        "order_type": order.order_type or "market",
        "limit_price": order.limit_price,
        "stop_price": raw.get("stop_price"),
        "trail_percent": raw.get("trail_percent"),
        "triggered": raw.get("triggered"),
        "stop_trigger": raw.get("stop_trigger"),
    }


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
    await _sync_paper(db, user, saved)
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
    await _sync_paper(db, user, saved)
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
        "order_types": {
            "paper": list(safety.ORDER_TYPES),
            "live": list(safety.BASIC_ORDER_TYPES),
        },
        "algo_types": ["twap", "vwap"],
        "algos_paper_only": True,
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
            "reference_price": float(body.price or body.limit_price or body.stop_price or 0.0),
            "mode": "real",
            "locked": True,
        }
    result = await _manager_for(saved, user.id).preview_order(
        user, db, symbol=body.symbol, side=body.side, quantity=body.quantity,
        asset_class=body.asset_class, order_type=body.order_type, limit_price=body.limit_price,
        stop_price=body.stop_price, trail_percent=body.trail_percent,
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
        order_type=body.order_type, limit_price=body.limit_price, stop_price=body.stop_price,
        trail_percent=body.trail_percent, price=body.price,
        confidence=body.confidence, is_agent=body.is_agent, confirm=body.confirm,
        client_order_id=body.client_order_id,
    )
    if result["status"] == "rejected":
        raise HTTPException(400, result.get("reason", "order rejected"))
    return result


@router.get("/orders")
async def list_orders(limit: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, saved, _locked, _reasons = await _ctx(db, user.id)
    await _sync_paper(db, user, saved)
    query = select(Order).where(Order.user_id == user.id)
    if saved == "demo":
        query = query.where(Order.broker == accounts.DEMO_BROKER)
    elif saved == "real":
        query = query.where(Order.broker != accounts.DEMO_BROKER)
    rows = (await db.execute(query.order_by(Order.created_at.desc()).limit(limit))).scalars().all()
    return [
        {"id": str(o.id), "broker": o.broker, "symbol": o.symbol, "side": o.side, "quantity": o.quantity,
         "filled_quantity": o.filled_quantity, "avg_fill_price": o.avg_fill_price, "status": o.status,
         "reason": o.reason, "created_at": o.created_at.isoformat() if o.created_at else None,
         **_order_extras(o)}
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
    # Re-evaluate resting paper orders first so an order that already triggered
    # (and filled) is reported as filled instead of being mislabelled canceled.
    await _sync_paper(db, user, saved)
    await db.refresh(order)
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


# --------------------------------------------------------------------------- #
# Paper execution algorithms (TWAP / VWAP) — Demo account only
# --------------------------------------------------------------------------- #
@router.post("/algos")
async def create_algo(body: AlgoBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Schedule a TWAP/VWAP paper order. Rejected on the Real account."""
    _mode, saved, locked, reasons = await _ctx(db, user.id)
    if locked:
        raise HTTPException(400, "; ".join(reasons)[:500])
    if not _paper_account_active(saved):
        raise HTTPException(400, "Execution algos are only available on the Demo (paper) account.")
    try:
        symbol = MarketDataService.validate_symbol(body.symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")

    max_slices = body.duration_minutes * max(1, int(settings.MAX_ORDERS_PER_MINUTE))
    if body.slices > max_slices:
        raise HTTPException(
            400,
            f"Too many slices for the duration: {body.slices} slices over {body.duration_minutes} min exceeds the "
            f"order-rate capacity of {max_slices} (MAX_ORDERS_PER_MINUTE={settings.MAX_ORDERS_PER_MINUTE}).",
        )
    slice_qty = body.quantity / body.slices
    if slice_qty <= 0 or not math.isfinite(slice_qty):
        raise HTTPException(400, "Slice quantity must be a positive finite number.")
    if slice_qty > settings.MAX_ORDER_QUANTITY:
        raise HTTPException(
            400,
            f"Each slice is {slice_qty:g} units, above MAX_ORDER_QUANTITY {settings.MAX_ORDER_QUANTITY}. Increase slices or reduce quantity.",
        )
    ref_price = body.price or body.limit_price
    if ref_price is None:
        try:
            quote = await MarketDataService().get_quote(symbol)
            ref_price = float((quote or {}).get("price") or 0.0) if quote else 0.0
        except Exception:  # noqa: BLE001
            ref_price = 0.0
    if ref_price and ref_price > 0:
        slice_notional = slice_qty * float(ref_price)
        if slice_notional > settings.MAX_ORDER_NOTIONAL:
            raise HTTPException(
                400,
                f"Each slice is ${slice_notional:,.2f} notional, above MAX_ORDER_NOTIONAL "
                f"${settings.MAX_ORDER_NOTIONAL:,.2f}. Increase slices or reduce quantity.",
            )
    elif body.limit_price is None:
        raise HTTPException(400, "No price available to validate slice notional; pass price or limit_price.")

    snap = await algos.register_algo(
        user_id=str(user.id),
        symbol=symbol,
        side=body.side,
        quantity=body.quantity,
        asset_class=body.asset_class,
        algo_type=body.algo_type,
        duration_minutes=body.duration_minutes,
        slices=body.slices,
        limit_price=body.limit_price,
        price=body.price,
    )
    return {"algo": snap}


@router.get("/algos")
async def list_algos(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, _saved, _locked, _reasons = await _ctx(db, user.id)
    items = await algos.list_algos(str(user.id))
    return {
        "algos": items,
        "paper_only": True,
        "max_slices_per_minute": settings.MAX_ORDERS_PER_MINUTE,
        "note": (
            "Execution algos run on the built-in Demo (paper) account only. Each slice is sent through the full "
            "safety guard and persisted as a paper order; rate-limited slices are retried automatically."
        ),
    }


@router.delete("/algos/{algo_id}")
async def cancel_algo(algo_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _mode, _saved, _locked, _reasons = await _ctx(db, user.id)
    snap = await algos.cancel_algo(algo_id, str(user.id))
    if snap is None:
        raise HTTPException(404, "Algo not found")
    return {"algo": snap}


# --------------------------------------------------------------------------- #
# Transaction cost analysis (implementation shortfall vs. placement reference)
# --------------------------------------------------------------------------- #
def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * pct
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return ordered[int(k)]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


@router.get("/tca")
async def transaction_cost_analysis(
    limit: int = Query(200, ge=10, le=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Implementation shortfall of filled orders vs. the quote captured at placement.

    Positive shortfall (bps) means the fill was worse than the placement
    reference price (paid more as a buyer / received less as a seller).
    Excludes fees from the shortfall figure; broker-reported fees are summed
    separately. Fills without a stored reference price are counted as uncovered.
    """
    _mode, saved, _locked, _reasons = await _ctx(db, user.id)
    query = select(Order).where(Order.user_id == user.id, Order.status == "filled")
    if saved == "demo":
        query = query.where(Order.broker == accounts.DEMO_BROKER)
    elif saved == "real":
        query = query.where(Order.broker != accounts.DEMO_BROKER)
    rows = (await db.execute(query.order_by(Order.created_at.desc()).limit(limit))).scalars().all()

    covered: list[dict] = []
    uncovered = 0
    by_type: dict[str, dict] = {}
    total_fees = 0.0
    for order in rows:
        raw = order.raw if isinstance(order.raw, dict) else {}
        fee = raw.get("fee")
        if isinstance(fee, (int, float)) and math.isfinite(float(fee)):
            total_fees += float(fee)
        ref_price = raw.get("reference_price")
        fill = order.avg_fill_price or 0.0
        qty = order.filled_quantity or 0.0
        try:
            ref = float(ref_price) if ref_price is not None else 0.0
        except (TypeError, ValueError):
            ref = 0.0
        if ref <= 0 or fill <= 0 or qty <= 0:
            uncovered += 1
            continue
        sign = 1.0 if order.side == "buy" else -1.0
        shortfall_bps = sign * (fill - ref) / ref * 10_000.0
        notional = fill * qty
        cost = shortfall_bps / 10_000.0 * notional
        entry = {
            "order_id": str(order.id),
            "symbol": order.symbol,
            "side": order.side,
            "order_type": order.order_type or "market",
            "quantity": round(qty, 8),
            "reference_price": round(ref, 6),
            "fill_price": round(fill, 6),
            "shortfall_bps": round(shortfall_bps, 2),
            "cost": round(cost, 4),
            "notional": round(notional, 2),
            "fee": round(float(fee), 4) if isinstance(fee, (int, float)) and math.isfinite(float(fee)) else None,
            "broker": order.broker,
            "created_at": order.created_at.isoformat() if order.created_at else None,
        }
        covered.append(entry)
        bucket = by_type.setdefault(entry["order_type"], {"count": 0, "notional": 0.0, "cost": 0.0})
        bucket["count"] += 1
        bucket["notional"] += notional
        bucket["cost"] += cost

    n = len(covered)
    total_notional = sum(e["notional"] for e in covered)
    total_cost = sum(e["cost"] for e in covered)
    bps_values = [e["shortfall_bps"] for e in covered]
    gross_shortfall_bps = (total_cost / total_notional * 10_000.0) if total_notional > 0 else 0.0
    all_in_bps = ((total_cost + total_fees) / total_notional * 10_000.0) if total_notional > 0 else 0.0
    summary = {
        "n_filled_orders": len(rows),
        "n_covered": n,
        "n_uncovered": uncovered,
        "coverage_pct": round(n / len(rows) * 100.0, 1) if rows else 0.0,
        "total_notional": round(total_notional, 2),
        "total_shortfall_cost": round(total_cost, 4),
        "total_fees": round(total_fees, 4),
        "avg_shortfall_bps": round(gross_shortfall_bps, 2),
        "median_shortfall_bps": round(_percentile(bps_values, 0.5), 2),
        "p90_shortfall_bps": round(_percentile(bps_values, 0.9), 2),
        "worst_shortfall_bps": round(max(bps_values), 2) if bps_values else 0.0,
        "best_shortfall_bps": round(min(bps_values), 2) if bps_values else 0.0,
        "all_in_bps": round(all_in_bps, 2),
        "total_cost_bps_weighted": round(gross_shortfall_bps, 2),
        "by_order_type": [
            {
                "order_type": k,
                "count": v["count"],
                "notional": round(v["notional"], 2),
                "shortfall_cost": round(v["cost"], 4),
                "shortfall_bps": round(v["cost"] / v["notional"] * 10_000.0, 2) if v["notional"] > 0 else 0.0,
            }
            for k, v in sorted(by_type.items())
        ],
    }
    return {
        "summary": summary,
        "orders": covered[:50],
        "method": (
            "Implementation shortfall vs. the reference price captured at order placement (limit/stop price when "
            "supplied, otherwise the mid/quote at placement). Positive bps = worse than reference. Fees are shown "
            "separately and included in all_in_bps. Excludes opportunity cost on unfilled orders."
        ),
        "note": (
            "Simulated paper fills. Shortfall on a resting order also reflects genuine market drift between "
            "placement and trigger, not only execution friction."
        ),
    }
