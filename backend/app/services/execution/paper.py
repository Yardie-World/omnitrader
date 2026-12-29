"""Simulated paper-trading broker.

Fills market orders at the latest quote plus slippage, applies commission, and
tracks cash / signed positions. Supports long **and short** positions plus the
order types a paper trader needs:

* ``market`` — fills at the latest price +/- slippage.
* ``limit`` — fills at the limit (never through it) when marketable, else rests.
* ``stop`` — stop-market: rests until the market trades at/through ``stop_price``,
  then fills at market +/- slippage (gap-aware: the trigger bar's price is used).
* ``stop_limit`` — stop triggers, then behaves as a limit at ``limit_price``.
* ``trailing_stop`` — rests with a ``trail_percent`` trail; the stop level ratchets
  in the favourable direction on every sweep and fills at market when crossed.

Resting orders are re-evaluated by :meth:`PaperBroker.sweep_open_orders` (driven
by the execution API / order manager) against the latest quote. User accounts
are persisted as JSON under ``DATA_DIR/paper_accounts`` outside the test
environment so virtual cash, positions and resting orders survive restarts.

Concurrency: all mutations of cash/positions/orders are guarded by an
``asyncio.Lock`` so concurrent requests cannot corrupt account state
(CWE-362). Price lookups happen outside the lock to avoid serialising network
calls.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.config import DATA_DIR, get_settings
from app.services.execution.base import AccountSnapshot, Broker, OrderRequest, OrderResult, PositionSnapshot
from app.services.market_data import MarketDataService

logger = logging.getLogger(__name__)

ORDER_TYPES = ("market", "limit", "stop", "stop_limit", "trailing_stop")
RESTING_ORDER_TYPES = ("limit", "stop", "stop_limit", "trailing_stop")
MAX_TRAIL_PERCENT = 50.0


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finite(value: Any) -> Optional[float]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _paper_state_path(owner_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(owner_id))[:80] or "user"
    return DATA_DIR / "paper_accounts" / f"{safe}.json"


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
        # Persist only per-user accounts (never the shared legacy singleton) and
        # never during tests, where module-level fixtures expect a clean slate.
        self._persist_path: Optional[Path] = None
        if owner_id is not None and self.settings.ENVIRONMENT != "test":
            self._persist_path = _paper_state_path(str(owner_id))
            self._load_state()

    # ------------------------------------------------------------------ #
    # Persistence (best effort; never breaks trading)
    # ------------------------------------------------------------------ #
    def _load_state(self) -> None:
        path = self._persist_path
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("state must be an object")
            cash = float(raw.get("cash", self.cash))
            if not math.isfinite(cash):
                raise ValueError("invalid cash")
            positions_raw = raw.get("positions", {})
            orders_raw = raw.get("orders", [])
            if not isinstance(positions_raw, dict) or not isinstance(orders_raw, list):
                raise ValueError("invalid positions/orders")
            positions: Dict[str, Dict[str, Any]] = {}
            for sym, pos in positions_raw.items():
                if not isinstance(pos, dict):
                    continue
                qty = _finite(pos.get("qty"))
                avg = _finite(pos.get("avg_price"))
                if qty is None or avg is None or abs(qty) < 1e-12:
                    continue
                positions[str(sym)] = {
                    "qty": float(qty),
                    "avg_price": float(avg),
                    "asset_class": str(pos.get("asset_class") or "stock"),
                }
            orders: List[Dict[str, Any]] = []
            max_seq = 0
            for item in orders_raw:
                if not isinstance(item, dict) or not item.get("id") or not item.get("symbol"):
                    continue
                order = dict(item)
                order.setdefault("order_type", "limit" if order.get("limit_price") else "market")
                order.setdefault("filled_quantity", 0.0)
                order.setdefault("avg_fill_price", 0.0)
                order.setdefault("fee", 0.0)
                order.setdefault("status", "new")
                match = re.match(r"paper-(\d+)$", str(order["id"]))
                if match:
                    max_seq = max(max_seq, int(match.group(1)))
                orders.append(order)
            self.cash = cash
            self.positions = positions
            self.orders = orders
            self._seq = max(int(raw.get("seq", 0) or 0), max_seq)
            start = _finite(raw.get("start_equity"))
            self.start_equity = float(start) if start is not None and start > 0 else cash
        except Exception as exc:  # noqa: BLE001 - corrupt file must not stop trading
            logger.warning("Ignoring unreadable paper account state (%s)", type(exc).__name__)

    def _save_state_locked(self) -> None:
        """Persist state. Caller must hold ``self._lock``."""
        path = self._persist_path
        if path is None:
            return
        try:
            payload = {
                "version": 1,
                "owner_id": self.owner_id,
                "cash": float(self.cash),
                "start_equity": float(self.start_equity),
                "positions": self.positions,
                "orders": self.orders,
                "seq": int(self._seq),
                "saved_at": _utcnow_iso(),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, allow_nan=False, default=str), encoding="utf-8")
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001 - persistence is best effort
            logger.warning("Paper account persistence failed (%s)", type(exc).__name__)

    # ------------------------------------------------------------------ #
    # Pricing / fills
    # ------------------------------------------------------------------ #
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

    def _slippage_price(self, market: float, side: str) -> float:
        slippage = float(self.settings.EXECUTION_SLIPPAGE_BPS) / 10_000.0
        return market * (1.0 + slippage) if side == "buy" else market * (1.0 - slippage)

    def _new_order_id_locked(self) -> str:
        self._seq += 1
        return f"paper-{self._seq}"

    def _execute_fill_locked(self, order: Dict[str, Any], fill: float) -> OrderResult:
        """Apply a fill to cash/positions for ``order`` and mark it filled/rejected.

        Caller must hold ``self._lock``. Buy orders that cannot be funded are
        rejected instead of driving cash negative.
        """
        symbol = order["symbol"]
        side = order["side"]
        qty = float(order["quantity"])
        fill = float(fill)
        commission = float(self.settings.EXECUTION_COMMISSION_BPS) / 10_000.0
        notional = fill * qty
        fee = notional * commission
        signed = qty if side == "buy" else -qty

        if signed > 0 and notional + fee > self.cash + 1e-6:
            order["status"] = "rejected"
            order["reason"] = f"insufficient cash at fill (need {notional + fee:.2f}, have {self.cash:.2f})"
            order["completed_at"] = _utcnow_iso()
            return OrderResult(
                "rejected", symbol, side, qty,
                broker_order_id=order["id"], reason=order["reason"], raw=dict(order),
            )

        if signed > 0:
            self.cash -= notional + fee
        else:
            self.cash += notional - fee

        pos = self.positions.get(
            symbol, {"qty": 0.0, "avg_price": 0.0, "asset_class": order.get("asset_class") or "stock"}
        )
        old_qty = pos["qty"]
        new_qty = old_qty + signed
        if abs(new_qty) < 1e-9:
            self.positions.pop(symbol, None)
        else:
            same_direction = old_qty == 0 or (old_qty > 0) == (new_qty > 0)
            if same_direction and abs(new_qty) > abs(old_qty):
                pos["avg_price"] = (pos["avg_price"] * abs(old_qty) + fill * qty) / abs(new_qty)
            elif not same_direction:
                pos["avg_price"] = fill
            pos["qty"] = new_qty
            pos["asset_class"] = order.get("asset_class") or pos.get("asset_class") or "stock"
            self.positions[symbol] = pos

        order["filled_quantity"] = qty
        order["avg_fill_price"] = round(fill, 6)
        order["status"] = "filled"
        order["fee"] = round(fee, 4)
        order["filled_at"] = _utcnow_iso()
        order["reason"] = ""
        return OrderResult(
            "filled", symbol, side, qty,
            filled_quantity=qty, avg_fill_price=round(fill, 6),
            broker_order_id=order["id"], raw=dict(order),
        )

    async def submit_order(self, req: OrderRequest) -> OrderResult:
        qty = _finite(req.quantity)
        if qty is None or qty <= 0:
            return OrderResult("rejected", req.symbol, req.side, req.quantity, reason="quantity must be > 0")
        order_type = (req.order_type or "market").strip().lower()
        if order_type not in ORDER_TYPES:
            return OrderResult(
                "rejected", req.symbol, req.side, qty, reason=f"unsupported order type '{order_type}'"
            )
        side = "buy" if req.side == "buy" else "sell"
        limit_price = _finite(req.limit_price)
        stop_price = _finite(req.stop_price)
        trail_percent = _finite(req.trail_percent)
        if order_type in ("limit", "stop_limit") and (limit_price is None or limit_price <= 0):
            return OrderResult("rejected", req.symbol, side, qty, reason=f"{order_type} order requires limit_price > 0")
        if order_type in ("stop", "stop_limit") and (stop_price is None or stop_price <= 0):
            return OrderResult("rejected", req.symbol, side, qty, reason=f"{order_type} order requires stop_price > 0")
        if order_type == "trailing_stop" and (trail_percent is None or trail_percent <= 0 or trail_percent > MAX_TRAIL_PERCENT):
            return OrderResult(
                "rejected", req.symbol, side, qty,
                reason=f"trailing_stop order requires trail_percent in (0, {MAX_TRAIL_PERCENT:g}]",
            )

        # --- price lookup outside the lock ---------------------------------
        market = float(await self._price(req.symbol))
        if not math.isfinite(market) or market <= 0:
            return OrderResult("rejected", req.symbol, side, qty, reason="no valid market price available")

        fill_price: Optional[float] = None
        triggered = False
        stop_trigger: Optional[float] = None
        if order_type == "market":
            fill_price = self._slippage_price(market, side)
        elif order_type == "limit":
            assert limit_price is not None
            marketable = (side == "buy" and limit_price >= market) or (side == "sell" and limit_price <= market)
            if marketable:
                fill_price = limit_price
        elif order_type == "stop":
            assert stop_price is not None
            hit = (side == "buy" and market >= stop_price) or (side == "sell" and market <= stop_price)
            if hit:
                fill_price = self._slippage_price(market, side)
        elif order_type == "stop_limit":
            assert stop_price is not None and limit_price is not None
            hit = (side == "buy" and market >= stop_price) or (side == "sell" and market <= stop_price)
            if hit:
                triggered = True
                limit_marketable = (side == "buy" and limit_price >= market) or (side == "sell" and limit_price <= market)
                if limit_marketable:
                    fill_price = limit_price
        elif order_type == "trailing_stop":
            assert trail_percent is not None
            pct = trail_percent / 100.0
            stop_trigger = round(market * (1.0 - pct) if side == "sell" else market * (1.0 + pct), 6)

        async with self._lock:
            order: Dict[str, Any] = {
                "id": self._new_order_id_locked(),
                "symbol": req.symbol,
                "side": side,
                "quantity": qty,
                "order_type": order_type,
                "limit_price": limit_price if order_type in ("limit", "stop_limit") else None,
                "stop_price": stop_price if order_type in ("stop", "stop_limit") else None,
                "trail_percent": trail_percent if order_type == "trailing_stop" else None,
                "filled_quantity": 0.0,
                "avg_fill_price": 0.0,
                "status": "new",
                "fee": 0.0,
                "reason": "",
                "asset_class": req.asset_class or "stock",
                "created_at": _utcnow_iso(),
                "market_price_at_submit": round(market, 6),
            }
            if order_type == "trailing_stop":
                order["stop_trigger"] = stop_trigger
            if order_type == "stop_limit":
                order["triggered"] = bool(triggered)
                if triggered:
                    order["triggered_at"] = _utcnow_iso()
            self.orders.append(order)

            if fill_price is not None:
                result = self._execute_fill_locked(order, fill_price)
                self._save_state_locked()
                return result

            # Resting order: waits for a sweep against future quotes.
            result = OrderResult(
                "new", req.symbol, side, qty,
                filled_quantity=0.0, avg_fill_price=0.0,
                broker_order_id=order["id"], raw=dict(order),
            )
            self._save_state_locked()
            return result

    async def sweep_open_orders(self) -> List[Dict[str, Any]]:
        """Re-evaluate resting orders against the latest quote.

        Returns one update per order whose status changed to ``filled`` or
        ``rejected``, plus ``status="new"`` level-only updates when a
        trailing-stop level ratcheted or a stop-limit became triggered.
        """
        async with self._lock:
            open_snapshot = [
                dict(o)
                for o in self.orders
                if o.get("status") == "new" and o.get("order_type", "limit") in RESTING_ORDER_TYPES
            ]
        if not open_snapshot:
            return []
        symbols = sorted({str(o["symbol"]) for o in open_snapshot})
        prices: Dict[str, float] = {}
        for sym in symbols:
            try:
                price = float(await self._price(sym))
            except Exception:  # noqa: BLE001 - skip symbols without a quote this sweep
                continue
            if math.isfinite(price) and price > 0:
                prices[sym] = price
        if not prices:
            return []

        updates: List[Dict[str, Any]] = []
        async with self._lock:
            changed = False
            by_id = {str(o["id"]): o for o in self.orders}
            for snap in open_snapshot:
                order = by_id.get(str(snap["id"]))
                if order is None or order.get("status") != "new":
                    continue
                market = prices.get(str(order["symbol"]))
                if market is None:
                    continue
                order_type = order.get("order_type", "limit")
                side = "buy" if order.get("side") == "buy" else "sell"
                fill: Optional[float] = None
                touched = False  # trigger/level changed without a fill

                if order_type == "limit":
                    limit = _finite(order.get("limit_price"))
                    if limit is not None and limit > 0:
                        if (side == "buy" and market <= limit) or (side == "sell" and market >= limit):
                            fill = limit
                elif order_type == "stop":
                    stop = _finite(order.get("stop_price"))
                    if stop is not None and stop > 0:
                        if (side == "buy" and market >= stop) or (side == "sell" and market <= stop):
                            fill = self._slippage_price(market, side)
                elif order_type == "stop_limit":
                    stop = _finite(order.get("stop_price"))
                    limit = _finite(order.get("limit_price"))
                    if stop is None or limit is None or stop <= 0 or limit <= 0:
                        continue
                    if not order.get("triggered"):
                        if (side == "buy" and market >= stop) or (side == "sell" and market <= stop):
                            order["triggered"] = True
                            order["triggered_at"] = _utcnow_iso()
                            changed = True
                            touched = True
                    if order.get("triggered"):
                        if (side == "buy" and market <= limit) or (side == "sell" and market >= limit):
                            fill = limit
                elif order_type == "trailing_stop":
                    trail = _finite(order.get("trail_percent"))
                    if trail is None or trail <= 0:
                        continue
                    pct = trail / 100.0
                    current = _finite(order.get("stop_trigger"))
                    if side == "sell":
                        candidate = market * (1.0 - pct)
                        level = max(current, candidate) if current is not None else candidate
                        hit = market <= level
                    else:
                        candidate = market * (1.0 + pct)
                        level = min(current, candidate) if current is not None else candidate
                        hit = market >= level
                    level = round(float(level), 6)
                    if order.get("stop_trigger") != level:
                        order["stop_trigger"] = level
                        changed = True
                        touched = True
                    if hit:
                        fill = self._slippage_price(market, side)

                if fill is not None:
                    prev_status = order.get("status")
                    self._execute_fill_locked(order, fill)
                    changed = True
                    updates.append(
                        {
                            "id": str(order["id"]),
                            "symbol": order["symbol"],
                            "side": side,
                            "order_type": order_type,
                            "prev_status": prev_status,
                            "status": order.get("status", "filled"),
                            "filled_quantity": order.get("filled_quantity", 0.0),
                            "avg_fill_price": order.get("avg_fill_price", 0.0),
                            "reason": order.get("reason", ""),
                            "fee": order.get("fee", 0.0),
                            "filled_at": order.get("filled_at") or order.get("completed_at"),
                            "market_price": round(market, 6),
                        }
                    )
                elif touched:
                    # No fill yet, but the trigger state moved (trailing level
                    # ratcheted / stop-limit became triggered). Reported so the
                    # orders table can mirror the live trigger state.
                    updates.append(
                        {
                            "id": str(order["id"]),
                            "symbol": order["symbol"],
                            "side": side,
                            "order_type": order_type,
                            "prev_status": order.get("status", "new"),
                            "status": "new",
                            "filled_quantity": 0.0,
                            "avg_fill_price": 0.0,
                            "reason": "",
                            "fee": 0.0,
                            "level_only": True,
                            "triggered": bool(order.get("triggered")),
                            "stop_trigger": order.get("stop_trigger"),
                            "market_price": round(market, 6),
                        }
                    )
            if changed:
                self._save_state_locked()
        return updates

    async def cancel_order(self, order_id: str) -> bool:
        async with self._lock:
            for o in self.orders:
                if o["id"] == order_id:
                    o["status"] = "canceled"
                    self._save_state_locked()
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
