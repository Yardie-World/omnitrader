"""Pre-trade risk controls and position sizing.

Implements the classic guardrails: per-position cap, per-asset-class
concentration cap, leverage limits, daily loss limit and a kill switch.  Pure
and synchronous so it can be unit-tested and reused from tasks and routers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.config import get_settings

settings = get_settings()

ASSET_CLASS_STRINGS = ("stock", "crypto", "forex", "commodity", "prediction")


def _finite_float(value: Any, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _bounded_float(value: Any, default: float, lo: float, hi: float) -> float:
    num = _finite_float(value, default)
    return max(lo, min(hi, num))


def _bounded_int(value: Any, default: int, lo: int, hi: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        num = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    return max(lo, min(hi, num))


def _default_account_size() -> float:
    size = _finite_float(settings.DEFAULT_ACCOUNT_SIZE, 100_000.0)
    return size if size > 0 else 100_000.0


@dataclass
class RiskDecision:
    approved: bool
    reason: str
    max_quantity: float = 0.0
    notional: float = 0.0
    checks: Dict[str, Any] = field(default_factory=dict)

    def as_tuple(self) -> Tuple[bool, str]:
        return self.approved, self.reason


class RiskManager:
    def __init__(
        self,
        user: Any = None,
        portfolio_value: Optional[float] = None,
        realized_pnl_today: float = 0.0,
        open_positions: Optional[List[Dict[str, Any]]] = None,
        preferences: Optional[Dict[str, Any]] = None,
    ) -> None:
        raw_prefs = preferences or (getattr(user, "preferences", None) if user is not None else None) or {}
        prefs = raw_prefs if isinstance(raw_prefs, dict) else {}
        self.preferences = prefs
        default_size = _default_account_size()
        candidate = portfolio_value if portfolio_value is not None else prefs.get("portfolio_value", default_size)
        pv = _bounded_float(candidate, default_size, 0.0, 1_000_000_000_000.0)
        # A zero/negative/NaN portfolio value would divide by zero or corrupt the
        # concentration maths; fall back to the configured account size.
        self.portfolio_value = pv if pv > 0 else default_size
        self.realized_pnl_today = _bounded_float(realized_pnl_today, 0.0, -1e15, 1e15)
        self.open_positions = [p for p in (open_positions or []) if isinstance(p, dict)]
        self.max_position_pct = _bounded_float(prefs.get("max_position_pct", settings.MAX_POSITION_PCT), 5.0, 0.1, 100.0)
        self.max_sector_pct = _bounded_float(prefs.get("max_sector_pct", settings.MAX_SECTOR_PCT), 25.0, 0.1, 100.0)
        self.daily_loss_limit = _bounded_float(prefs.get("daily_loss_limit", settings.DAILY_LOSS_LIMIT), 2000.0, 0.0, 10_000_000.0)
        self.kill_switch_misses = _bounded_int(prefs.get("kill_switch_misses", settings.KILL_SWITCH_MISSES), 3, 0, 100)
        self.leverage_limits = {
            "forex": _bounded_float(prefs.get("max_leverage_forex", settings.MAX_LEVERAGE_FOREX), 30.0, 1.0, 100.0),
            "crypto": _bounded_float(prefs.get("max_leverage_crypto", settings.MAX_LEVERAGE_CRYPTO), 3.0, 1.0, 100.0),
            "stock": _bounded_float(prefs.get("max_leverage_stocks", settings.MAX_LEVERAGE_STOCKS), 2.0, 1.0, 100.0),
        }

    # ------------------------------------------------------------------ #
    def unrealized_pnl(self) -> float:
        total = 0.0
        for p in self.open_positions:
            total += _finite_float(p.get("unrealized_pnl", 0.0), 0.0)
        return total if math.isfinite(total) else 0.0

    def daily_pnl(self) -> float:
        total = self.realized_pnl_today + self.unrealized_pnl()
        return total if math.isfinite(total) else 0.0

    def kill_switch_triggered(self) -> bool:
        return self.daily_pnl() <= -abs(self.daily_loss_limit)

    def _class_exposure(self, asset_class: str) -> float:
        total = 0.0
        for p in self.open_positions:
            if p.get("asset_class") == asset_class:
                total += abs(_finite_float(p.get("value", 0.0), 0.0))
        return total if math.isfinite(total) else 0.0

    def max_position_quantity(self, price: float) -> float:
        p = _finite_float(price, 0.0)
        if p <= 0:
            return 0.0
        max_notional = self.portfolio_value * self.max_position_pct / 100.0
        qty = max_notional / p
        return qty if math.isfinite(qty) else 0.0

    def validate_trade(
        self,
        asset: str,
        asset_class: str,
        side: str = "long",
        quantity: float = 0.0,
        price: float = 0.0,
        leverage: float = 1.0,
    ) -> RiskDecision:
        checks: Dict[str, Any] = {}

        if asset_class not in ASSET_CLASS_STRINGS:
            return RiskDecision(False, f"unsupported asset class: {asset_class}", checks=checks)

        if self.kill_switch_triggered():
            return RiskDecision(False, f"kill switch active (daily P&L {self.daily_pnl():.2f} <= -{self.daily_loss_limit:.2f})", checks=checks)

        qty = _finite_float(quantity, 0.0)
        px = _finite_float(price, 0.0)
        lev = _finite_float(leverage, 0.0)
        if qty <= 0 or px <= 0:
            return RiskDecision(False, "invalid price/quantity", checks=checks)
        if lev <= 0:
            return RiskDecision(False, "invalid leverage", checks=checks)

        # Leverage limit
        lev_max = self.leverage_limits.get(asset_class, 1.0)
        if lev > lev_max:
            return RiskDecision(False, f"leverage {lev}x exceeds {asset_class} limit {lev_max}x", checks=checks)
        checks["leverage_ok"] = True

        notional = qty * px
        if not math.isfinite(notional):
            return RiskDecision(False, "order notional is not finite", checks=checks)
        position_pct = notional / self.portfolio_value * 100.0
        checks["position_pct"] = round(position_pct, 3)
        max_qty = self.max_position_quantity(px)

        if position_pct > self.max_position_pct:
            return RiskDecision(
                False,
                f"position {position_pct:.2f}% exceeds max {self.max_position_pct}%",
                max_quantity=max_qty,
                notional=max_qty * px,
                checks=checks,
            )
        checks["position_size_ok"] = True

        # Sector / asset-class concentration
        class_exposure = self._class_exposure(asset_class) + notional
        class_pct = class_exposure / self.portfolio_value * 100.0
        checks["asset_class_pct"] = round(class_pct, 3)
        if class_pct > self.max_sector_pct:
            return RiskDecision(
                False,
                f"{asset_class} exposure {class_pct:.2f}% exceeds max {self.max_sector_pct}%",
                max_quantity=max_qty,
                notional=max_qty * px,
                checks=checks,
            )
        checks["concentration_ok"] = True

        return RiskDecision(True, "OK", max_quantity=min(qty, max_qty), notional=notional, checks=checks)

    def size_position(self, price: float, confidence: float, max_risk_pct: Optional[float] = None) -> float:
        """Confidence-scaled position sizing, capped by the per-position limit."""
        px = _finite_float(price, 0.0)
        if px <= 0:
            return 0.0
        conf = _bounded_float(confidence, 0.0, 0.0, 1.0)
        if max_risk_pct is None:
            risk_pct = self.max_position_pct
        else:
            risk_pct = _bounded_float(max_risk_pct, self.max_position_pct, 0.0, 100.0)
        target_pct = risk_pct * conf
        notional = self.portfolio_value * target_pct / 100.0
        qty = notional / px
        out = min(qty, self.max_position_quantity(px))
        return out if math.isfinite(out) else 0.0
