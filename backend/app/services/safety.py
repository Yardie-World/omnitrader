"""Trading safety layer.

Every order (paper or live) must pass :meth:`TradingGuard.preflight`. The design
goal is that the *default* configuration cannot lose real money:

* Live trading is triple-locked (PAPER_ONLY + LIVE_TRADING_ENABLED + exact ACK
  phrase) and each live order additionally needs ``confirm=true``.
* A persistent kill switch (env + DB) halts everything and survives restarts.
* Hard per-order caps, exposure limits, order-count limits and signal-confidence
  gates.
* Circuit breakers on daily loss, drawdown and consecutive losses — a breach
  auto-engages the kill switch on real order attempts.
* Data integrity: live orders are refused on synthetic or stale quotes, and a
  symbol allowlist must be configured.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.order import Order
from app.models.system_state import SystemState
from app.models.trade import Trade
from app.services.risk_manager import ASSET_CLASS_STRINGS, RiskManager

logger = logging.getLogger("omnitrader.safety")
settings = get_settings()

ACK_PHRASE = "I UNDERSTAND LIVE TRADING RISK"
PAPER_BROKERS = {"paper"}
# Basic order types work on every broker; advanced order types are simulated by
# the built-in paper broker only and are refused on real-money venues (which
# have different, broker-specific semantics that are not wired here).
BASIC_ORDER_TYPES = ("market", "limit")
ADVANCED_ORDER_TYPES = ("stop", "stop_limit", "trailing_stop")
ORDER_TYPES = BASIC_ORDER_TYPES + ADVANCED_ORDER_TYPES
MAX_TRAIL_PERCENT = 50.0


def _finite_float(value: Any, default: Optional[float] = 0.0) -> Optional[float]:
    """Coerce to a finite float or return ``default`` (blocks NaN/Inf)."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


@dataclass
class SafetyDecision:
    approved: bool
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "OK"


# --------------------------------------------------------------------------- #
# Persistent state helpers
# --------------------------------------------------------------------------- #
async def _state_get(db: AsyncSession, key: str, default: Any) -> Any:
    row = await db.get(SystemState, key)
    return default if row is None else row.value


async def _state_set(db: AsyncSession, key: str, value: Any) -> None:
    row = await db.get(SystemState, key)
    if row is None:
        db.add(SystemState(key=key, value=value))
    else:
        row.value = value
    await db.flush()


def live_trading_armed() -> Tuple[bool, str]:
    """Whether real orders are permitted by configuration (independent of broker)."""
    if settings.BROKER.lower() in PAPER_BROKERS:
        return False, "broker is paper"
    if settings.PAPER_ONLY:
        return False, "PAPER_ONLY is enabled"
    if not settings.LIVE_TRADING_ENABLED:
        return False, "LIVE_TRADING_ENABLED is false"
    if settings.LIVE_TRADING_ACK.strip().upper() != ACK_PHRASE:
        return False, "LIVE_TRADING_ACK missing or incorrect"
    if settings.ENVIRONMENT == "production" and len(settings.SECRET_KEY) < 32:
        return False, "SECRET_KEY too weak for live production trading"
    return True, "armed"


def is_live_broker(broker_name: str) -> bool:
    """True only for a *real-money* endpoint.

    Alpaca's paper URL, OANDA practice and Deriv demo are simulated, so they are
    not treated as live (they can still be used with real keys without arming).
    """
    n = (broker_name or "").lower()
    if n in PAPER_BROKERS:
        return False
    if n == "alpaca":
        return "paper" not in settings.ALPACA_BASE_URL.lower()
    if n == "oanda":
        return settings.OANDA_ENV.lower() == "live"
    if n == "deriv":
        return settings.DERIV_ACCOUNT_TYPE.lower() == "real"
    return True


def allowlist() -> List[str]:
    return [s.strip().upper() for s in settings.TRADING_ALLOWLIST.split(",") if s.strip()]


async def kill_switch_active(db: AsyncSession) -> bool:
    if settings.KILL_SWITCH:
        return True
    return bool(await _state_get(db, "kill_switch", False))


async def kill_switch_reason(db: AsyncSession) -> str:
    return str(await _state_get(db, "kill_reason", "" if not settings.KILL_SWITCH else "env KILL_SWITCH") or "")


async def set_kill_switch(db: AsyncSession, active: bool, reason: str) -> None:
    await _state_set(db, "kill_switch", active)
    await _state_set(db, "kill_reason", reason)
    logger.warning("KILL SWITCH %s: %s", "ENGAGED" if active else "released", reason)


async def _peak_equity(db: AsyncSession, equity: float) -> float:
    peak = _finite_float(await _state_get(db, "peak_equity", equity), equity) or equity
    if peak <= 0:
        peak = equity
    if equity > peak:
        peak = equity
        await _state_set(db, "peak_equity", peak)
    return peak


async def get_consecutive_losses(db: AsyncSession) -> int:
    return int(await _state_get(db, "consecutive_losses", 0) or 0)


async def record_trade_result(db: AsyncSession, pnl: float) -> int:
    streak = await get_consecutive_losses(db)
    streak = streak + 1 if pnl < 0 else 0
    await _state_set(db, "consecutive_losses", streak)
    return streak


# --------------------------------------------------------------------------- #
# Counters
# --------------------------------------------------------------------------- #
async def _orders_today(db: AsyncSession, user_id: str) -> int:
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        (await db.execute(select(func.count(Order.id)).where(Order.user_id == user_id, Order.created_at >= start))).scalar()
        or 0
    )


async def _orders_last_minute(db: AsyncSession, user_id: str) -> int:
    since = datetime.utcnow() - timedelta(minutes=1)
    return int(
        (await db.execute(select(func.count(Order.id)).where(Order.user_id == user_id, Order.created_at >= since))).scalar()
        or 0
    )


async def _realized_pnl_today(db: AsyncSession, user_id: str) -> float:
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    val = (
        await db.execute(select(func.coalesce(func.sum(Trade.pnl), 0.0)).where(Trade.user_id == user_id, Trade.executed_at >= start))
    ).scalar()
    return float(val or 0.0)


# --------------------------------------------------------------------------- #
# Guard
# --------------------------------------------------------------------------- #
class TradingGuard:
    async def preflight(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        broker_name: str,
        symbol: str,
        side: str,
        quantity: float,
        order_type: str = "market",
        limit_price: Optional[float] = None,
        stop_price: Optional[float] = None,
        trail_percent: Optional[float] = None,
        asset_class: str = "stock",
        leverage: float = 1.0,
        account_equity: float = 0.0,
        positions: Optional[List[Dict[str, Any]]] = None,
        quote: Optional[Dict[str, Any]] = None,
        confidence: Optional[float] = None,
        is_agent: bool = False,
        confirm: bool = False,
        preview: bool = False,
    ) -> SafetyDecision:
        reasons: List[str] = []
        warnings: List[str] = []
        positions = positions or []
        is_live = is_live_broker(broker_name)

        # --- 0. sanity (reject/sanitise NaN, Infinity and invalid values) --
        qty = _finite_float(quantity, 0.0) or 0.0
        if qty <= 0:
            reasons.append("quantity must be a finite number > 0")
        if order_type not in ORDER_TYPES:
            reasons.append(f"unsupported order_type '{order_type}'")
        elif order_type in ADVANCED_ORDER_TYPES and is_live:
            reasons.append(f"order_type '{order_type}' is only available on paper/demo accounts")
        if asset_class not in ASSET_CLASS_STRINGS:
            reasons.append(f"unsupported asset class '{asset_class}'")
        lev = _finite_float(leverage, 0.0) or 0.0
        if lev <= 0:
            reasons.append("leverage must be a finite number > 0")
            lev = 1.0
        equity = _finite_float(account_equity, 0.0) or 0.0
        if equity <= 0:
            equity = _finite_float(settings.DEFAULT_ACCOUNT_SIZE, 100_000.0) or 100_000.0
            if equity <= 0:
                equity = 100_000.0

        raw_limit = None if limit_price is None else _finite_float(limit_price, None)
        if order_type in ("limit", "stop_limit") and (raw_limit is None or raw_limit <= 0):
            reasons.append(f"{order_type} order requires a finite positive limit_price")
        raw_stop = None if stop_price is None else _finite_float(stop_price, None)
        if order_type in ("stop", "stop_limit") and (raw_stop is None or raw_stop <= 0):
            reasons.append(f"{order_type} order requires a finite positive stop_price")
        raw_trail = None if trail_percent is None else _finite_float(trail_percent, None)
        if order_type == "trailing_stop" and (raw_trail is None or raw_trail <= 0 or raw_trail > MAX_TRAIL_PERCENT):
            reasons.append(f"trailing_stop order requires trail_percent between 0 and {MAX_TRAIL_PERCENT:g}")
        quote_price = _finite_float((quote or {}).get("price"), 0.0) or 0.0
        if order_type in ("limit", "stop_limit") and raw_limit is not None and raw_limit > 0:
            price = raw_limit
        elif order_type == "stop" and raw_stop is not None and raw_stop > 0:
            price = raw_stop
        else:
            price = quote_price
        if price <= 0:
            reasons.append("no valid reference price available")

        # --- 1. kill switch ----------------------------------------------
        if await kill_switch_active(db):
            reasons.append(f"kill switch active ({await kill_switch_reason(db) or 'manual'})")

        # --- 2. live arming ----------------------------------------------
        armed, arm_reason = live_trading_armed()
        if is_live:
            if not armed:
                reasons.append(f"live trading not armed: {arm_reason}")
            if settings.REQUIRE_LIVE_CONFIRM and not confirm and not preview:
                reasons.append("live order requires confirm=true")
            if settings.REQUIRE_LIVE_CONFIRM and preview and not confirm:
                warnings.append("live order will require confirm=true")

        # --- 3. data integrity (live only) -------------------------------
        if is_live and quote is not None:
            source = str(quote.get("source") or "")
            if settings.BLOCK_SYNTHETIC_LIVE_DATA and source == "synthetic":
                reasons.append("refusing live order on synthetic market data")
            fetched = _finite_float(quote.get("fetched_at"), None)
            if fetched is not None:
                age = datetime.now(timezone.utc).timestamp() - fetched
                if age > settings.STALE_QUOTE_SECONDS:
                    reasons.append(f"quote is stale ({age:.0f}s > {settings.STALE_QUOTE_SECONDS}s)")
            elif source == "":
                warnings.append("quote has no freshness metadata")
        elif is_live and quote is None:
            reasons.append("no market quote available for live order")

        # --- 4. symbol allowlist (live only) -----------------------------
        if is_live:
            allowed = allowlist()
            if not allowed:
                reasons.append("no TRADING_ALLOWLIST configured (required for live)")
            elif symbol.upper() not in allowed:
                reasons.append(f"{symbol.upper()} not in TRADING_ALLOWLIST")

        # --- 5. order type / shorting ------------------------------------
        if order_type == "market" and not settings.ALLOW_MARKET_ORDERS:
            reasons.append("market orders disabled")
        if side == "sell" and not settings.ALLOW_SHORTING:
            long_qty = sum(
                _finite_float(p.get("quantity", 0), 0.0) or 0.0
                for p in positions
                if str(p.get("symbol", "")).upper() == symbol.upper() and (_finite_float(p.get("quantity", 0), 0.0) or 0.0) > 0
            )
            if qty > long_qty + 1e-9:
                reasons.append("shorting disabled and no long position to sell")

        # --- 6. hard caps -------------------------------------------------
        notional = qty * price if price > 0 else 0.0
        if not math.isfinite(notional):
            reasons.append("order notional is not finite")
            notional = 0.0
        if qty > settings.MAX_ORDER_QUANTITY:
            reasons.append(f"quantity {qty} exceeds MAX_ORDER_QUANTITY {settings.MAX_ORDER_QUANTITY}")
        if notional > settings.MAX_ORDER_NOTIONAL:
            reasons.append(f"notional ${notional:,.2f} exceeds MAX_ORDER_NOTIONAL ${settings.MAX_ORDER_NOTIONAL:,.2f}")

        open_symbols = {
            str(p.get("symbol", "")).upper()
            for p in positions
            if abs(_finite_float(p.get("quantity", 0), 0.0) or 0.0) > 0
        }
        if symbol.upper() not in open_symbols and len(open_symbols) >= settings.MAX_OPEN_POSITIONS:
            reasons.append(f"max open positions ({settings.MAX_OPEN_POSITIONS}) reached")

        exposure = sum(abs(_finite_float(p.get("market_value", 0), 0.0) or 0.0) for p in positions) + abs(notional)
        if not math.isfinite(exposure):
            reasons.append("portfolio exposure is not finite")
            exposure = 0.0
        exposure_pct = (exposure / equity * 100.0) if equity > 0 else 0.0
        if exposure_pct > settings.MAX_PORTFOLIO_EXPOSURE_PCT:
            reasons.append(f"portfolio exposure {exposure_pct:.1f}% exceeds {settings.MAX_PORTFOLIO_EXPOSURE_PCT}%")

        # --- 7. per-position / leverage (reuse RiskManager) ---------------
        rm = RiskManager(
            portfolio_value=equity,
            open_positions=positions,
            preferences={"max_position_pct": settings.MAX_POSITION_PCT, "max_sector_pct": settings.MAX_SECTOR_PCT},
        )
        if price > 0 and qty > 0:
            decision = rm.validate_trade(symbol, asset_class, side, qty, price, lev)
            if not decision.approved:
                reasons.append(decision.reason)

        # --- 8. circuit breakers -----------------------------------------
        realized = _finite_float(await _realized_pnl_today(db, user_id), 0.0) or 0.0
        unrealized = sum(_finite_float(p.get("unrealized_pnl", 0), 0.0) or 0.0 for p in positions)
        daily_pnl = realized + unrealized
        if not math.isfinite(daily_pnl):
            daily_pnl = 0.0
        daily_pnl_pct = (daily_pnl / equity * 100.0) if equity > 0 else 0.0
        tripped: List[str] = []
        if daily_pnl_pct <= -abs(settings.MAX_DAILY_LOSS_PCT):
            reasons.append(f"daily loss {daily_pnl_pct:.2f}% breaches -{settings.MAX_DAILY_LOSS_PCT}%")
            tripped.append("daily_loss")
        if equity > 0:
            peak = await _peak_equity(db, equity)
            drawdown = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
            if drawdown >= settings.MAX_DRAWDOWN_PCT:
                reasons.append(f"drawdown {drawdown:.2f}% breaches {settings.MAX_DRAWDOWN_PCT}%")
                tripped.append("drawdown")
        else:
            drawdown = 0.0
        streak = await get_consecutive_losses(db)
        if streak >= settings.MAX_CONSECUTIVE_LOSSES:
            reasons.append(f"{streak} consecutive losses (limit {settings.MAX_CONSECUTIVE_LOSSES})")
            tripped.append("loss_streak")

        # --- 9. order throughput -----------------------------------------
        if await _orders_today(db, user_id) >= settings.MAX_DAILY_ORDERS:
            reasons.append(f"daily order limit ({settings.MAX_DAILY_ORDERS}) reached")
        if await _orders_last_minute(db, user_id) >= settings.MAX_ORDERS_PER_MINUTE:
            reasons.append(f"order rate limit ({settings.MAX_ORDERS_PER_MINUTE}/min) reached")

        # --- 10. agent confidence gate -----------------------------------
        conf = None if confidence is None else _finite_float(confidence, None)
        if confidence is not None and conf is None:
            reasons.append("confidence must be a finite number")
        if is_agent:
            if conf is None:
                warnings.append("agent order without confidence; treated as 0")
                conf = 0.0
            if conf < settings.MIN_SIGNAL_CONFIDENCE:
                reasons.append(f"signal confidence {conf:.2f} below {settings.MIN_SIGNAL_CONFIDENCE}")

        # --- 11. price deviation (limit orders) --------------------------
        if order_type == "limit" and raw_limit and raw_limit > 0 and quote_price > 0:
            dev = abs(raw_limit / quote_price - 1.0) * 100.0
            if dev > settings.MAX_PRICE_DEVIATION_PCT:
                reasons.append(f"limit price deviates {dev:.2f}% from market (max {settings.MAX_PRICE_DEVIATION_PCT}%)")

        # --- 12. auto-trip on real attempts ------------------------------
        if tripped and not preview and not await kill_switch_active(db):
            await set_kill_switch(db, True, f"auto: {', '.join(tripped)}")

        decision = SafetyDecision(
            approved=len(reasons) == 0,
            reasons=reasons,
            warnings=warnings,
            metrics={
                "is_live": is_live,
                "armed": armed,
                "arm_reason": arm_reason,
                "symbol": symbol.upper(),
                "side": side,
                "order_type": order_type,
                "quantity": qty,
                "price": round(price, 8),
                "stop_price": round(raw_stop, 8) if raw_stop is not None and raw_stop > 0 else None,
                "trail_percent": raw_trail if raw_trail is not None and raw_trail > 0 else None,
                "notional": round(notional, 2),
                "equity": round(equity, 2),
                "exposure_pct": round(exposure_pct, 2),
                "daily_pnl": round(daily_pnl, 2),
                "daily_pnl_pct": round(daily_pnl_pct, 3),
                "drawdown_pct": round(drawdown, 2),
                "consecutive_losses": streak,
                "requires_confirm": bool(is_live and settings.REQUIRE_LIVE_CONFIRM),
                "allowlist": allowlist(),
            },
        )
        if decision.approved:
            logger.info("safety approved %s %s %s notional=%.2f live=%s", side, qty, symbol, notional, is_live)
        else:
            logger.warning("safety REJECTED %s %s %s: %s", side, qty, symbol, decision.reason)
        return decision


guard = TradingGuard()