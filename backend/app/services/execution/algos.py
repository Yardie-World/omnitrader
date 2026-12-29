"""Paper execution algorithms: TWAP and VWAP.

Splits a parent order into child orders that are released over a duration and
sent through the normal :class:`OrderManager` pipeline, so every slice passes
the full safety guard (kill switch, per-order caps, exposure, order-rate
limits) and is persisted in the orders table like any other paper order.

* **TWAP** — equal-sized slices at equally spaced times.
* **VWAP** — U-shaped volume profile (heavier participation near the open and
  close, lighter in the middle), slices still equally spaced in time.

State lives in memory (paper/demo only — nothing here touches a live broker).
A background scheduler calls :func:`advance_due_algos` every few seconds when
the API server is running; tests drive it deterministically with an explicit
``now``. Rate-limit or daily-order-limit rejections are treated as retryable
(the slice is rescheduled); any other rejection halts the algo so a broken
configuration cannot keep firing orders.
"""
from __future__ import annotations

import asyncio
import logging
import math
import uuid
import weakref
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_ALGOS = 500
MAX_RETRIES = 80
RETRY_DELAY_SECONDS = 15.0
SCHEDULER_INTERVAL_SECONDS = 5.0
TERMINAL_STATUSES = ("completed", "halted", "canceled")

_algos: Dict[str, Dict[str, Any]] = {}
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()
_scheduler_task: Optional[asyncio.Task] = None


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _locks[loop] = lock
    return lock


def _to_utc(value: Optional[Any] = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return _to_utc(dt).isoformat()


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return _to_utc(value)
    except Exception:  # noqa: BLE001
        return None


def twap_weights(n: int) -> List[float]:
    if n <= 0:
        return []
    return [1.0 / n] * n


def vwap_weights(n: int) -> List[float]:
    """U-shaped intraday volume profile: heavier at the open and close."""
    if n <= 0:
        return []
    if n == 1:
        return [1.0]
    raw: List[float] = []
    for i in range(n):
        u = (i / (n - 1)) * 2.0 - 1.0  # -1 .. +1
        raw.append(1.0 + 1.5 * u * u)
    total = sum(raw)
    return [r / total for r in raw]


def _slice_quantities(total: float, weights: List[float]) -> List[float]:
    """Split ``total`` by weights with 8-decimal rounding; last slice absorbs the remainder."""
    out: List[float] = []
    assigned = 0.0
    for i, weight in enumerate(weights):
        if i == len(weights) - 1:
            qty = round(total - assigned, 8)
        else:
            qty = round(total * weight, 8)
            assigned += qty
        out.append(qty)
    # Guard against degenerate rounding on tiny quantities.
    if out and out[-1] <= 0 < total:
        out[-1] = round(total - sum(out[:-1]), 8)
        if out[-1] <= 0:
            out = [round(total / len(weights), 8)] * len(weights)
            out[-1] = round(total - sum(out[:-1]), 8)
    return out


def _is_retryable(reason: str) -> bool:
    text = (reason or "").lower()
    return "rate limit" in text or "daily order limit" in text


def _refresh(algo: Dict[str, Any], now: Optional[datetime] = None) -> None:
    """Recompute aggregates/status from the child slices (no I/O)."""
    children = algo["children"]
    filled = [c for c in children if c["status"] == "filled" and float(c.get("filled_quantity") or 0.0) > 0]
    filled_qty = sum(float(c["filled_quantity"]) for c in filled)
    notional = sum(float(c["filled_quantity"]) * float(c.get("avg_fill_price") or 0.0) for c in filled)
    algo["filled_quantity"] = round(filled_qty, 8)
    algo["avg_fill_price"] = round(notional / filled_qty, 6) if filled_qty > 0 else 0.0
    algo["notional_filled"] = round(notional, 2)
    done = sum(1 for c in children if c["status"] in ("filled", "submitted", "rejected"))
    algo["slices_done"] = done
    algo["progress_pct"] = round(done / len(children) * 100.0, 1) if children else 0.0
    pending = [c for c in children if c["status"] in ("pending", "retrying")]
    algo["next_due_at"] = (pending[0].get("retry_at") if pending[0]["status"] == "retrying" else pending[0].get("due_at")) if pending else None
    if algo["status"] == "running" and not pending:
        algo["status"] = "completed"
        algo["completed_at"] = _iso(now or datetime.now(timezone.utc))
    algo["updated_at"] = _iso(now or datetime.now(timezone.utc))


def snapshot(algo: Dict[str, Any]) -> Dict[str, Any]:
    """JSON-safe deep copy of an algo record."""
    out = {k: v for k, v in algo.items() if k != "children"}
    out["children"] = [dict(c) for c in algo.get("children", [])]
    return out


def _prune_locked() -> None:
    if len(_algos) < MAX_ALGOS:
        return
    finished = [a for a in _algos.values() if a["status"] in TERMINAL_STATUSES]
    finished.sort(key=lambda a: a.get("created_at") or "")
    for algo in finished:
        if len(_algos) < MAX_ALGOS:
            break
        _algos.pop(algo["id"], None)


def create_algo(
    *,
    user_id: str,
    symbol: str,
    side: str,
    quantity: float,
    asset_class: str = "stock",
    algo_type: str = "twap",
    duration_minutes: int = 10,
    slices: int = 5,
    limit_price: Optional[float] = None,
    price: Optional[float] = None,
    now: Optional[Any] = None,
) -> Dict[str, Any]:
    """Register a new paper algo and return its snapshot (caller validates inputs)."""
    algo_type = (algo_type or "twap").lower()
    if algo_type not in ("twap", "vwap"):
        raise ValueError("algo_type must be 'twap' or 'vwap'")
    slices = int(slices)
    duration_minutes = int(duration_minutes)
    quantity = float(quantity)
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be a finite number > 0")
    if slices < 2 or slices > 100:
        raise ValueError("slices must be between 2 and 100")
    if duration_minutes < 1 or duration_minutes > 240:
        raise ValueError("duration_minutes must be between 1 and 240")

    start = _to_utc(now)
    weights = vwap_weights(slices) if algo_type == "vwap" else twap_weights(slices)
    quantities = _slice_quantities(quantity, weights)
    interval = (duration_minutes * 60.0) / slices
    children: List[Dict[str, Any]] = []
    for i in range(slices):
        due = start + timedelta(seconds=interval * i)
        children.append(
            {
                "index": i,
                "quantity": quantities[i],
                "due_at": _iso(due),
                "status": "pending",
                "attempts": 0,
                "order_id": None,
                "broker_order_id": None,
                "filled_quantity": 0.0,
                "avg_fill_price": 0.0,
                "reason": "",
                "last_error": None,
                "retry_at": None,
                "submitted_at": None,
                "updated_at": _iso(start),
            }
        )
    algo: Dict[str, Any] = {
        "id": "algo-" + uuid.uuid4().hex[:12],
        "user_id": str(user_id),
        "symbol": symbol.upper(),
        "side": "buy" if side == "buy" else "sell",
        "quantity": quantity,
        "asset_class": asset_class or "stock",
        "algo_type": algo_type,
        "duration_minutes": duration_minutes,
        "slices": slices,
        "slice_interval_seconds": round(interval, 3),
        "limit_price": float(limit_price) if limit_price else None,
        "price": float(price) if price else None,
        "status": "running",
        "error": None,
        "created_at": _iso(start),
        "started_at": _iso(start),
        "completed_at": None,
        "updated_at": _iso(start),
        "filled_quantity": 0.0,
        "avg_fill_price": 0.0,
        "notional_filled": 0.0,
        "slices_done": 0,
        "progress_pct": 0.0,
        "next_due_at": _iso(start),
        "children": children,
    }
    _refresh(algo, start)
    return algo


async def register_algo(**kwargs: Any) -> Dict[str, Any]:
    """Create and store an algo under the registry lock; returns a snapshot."""
    algo = create_algo(**kwargs)
    async with _lock():
        _prune_locked()
        _algos[algo["id"]] = algo
        return snapshot(algo)


async def list_algos(user_id: str) -> List[Dict[str, Any]]:
    async with _lock():
        items = [snapshot(a) for a in _algos.values() if a["user_id"] == str(user_id)]
    items.sort(key=lambda a: a.get("created_at") or "", reverse=True)
    return items


async def get_algo(algo_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    async with _lock():
        algo = _algos.get(algo_id)
        if algo is None or (user_id is not None and algo["user_id"] != str(user_id)):
            return None
        return snapshot(algo)


async def cancel_algo(algo_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """Cancel pending slices of an algo. Returns None when not found / not owned."""
    async with _lock():
        algo = _algos.get(algo_id)
        if algo is None or algo["user_id"] != str(user_id):
            return None
        if algo["status"] in TERMINAL_STATUSES:
            return snapshot(algo)
        now = datetime.now(timezone.utc)
        for child in algo["children"]:
            if child["status"] in ("pending", "retrying"):
                child["status"] = "canceled"
                child["updated_at"] = _iso(now)
        algo["status"] = "canceled"
        algo["error"] = "Canceled by user"
        algo["completed_at"] = _iso(now)
        _refresh(algo, now)
        # _refresh only auto-completes running algos; keep the canceled status.
        algo["status"] = "canceled"
        return snapshot(algo)


def _current_child(algo: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Slices are sequential: the first pending/retrying child is the active one."""
    for child in algo["children"]:
        if child["status"] in ("pending", "retrying"):
            return child
    return None


async def _advance_one(algo: Dict[str, Any], now: datetime, session_factory: Callable[..., Any], summary: Dict[str, int]) -> None:
    from app.models.user import User
    from app.services.execution import accounts
    from app.services.execution.manager import OrderManager, get_broker

    async with session_factory() as db:
        user = await db.get(User, algo["user_id"])
        if user is None:
            algo["status"] = "halted"
            algo["error"] = "Account no longer exists"
            algo["completed_at"] = _iso(now)
            _refresh(algo, now)
            algo["status"] = "halted"
            summary["halted"] += 1
            return
        broker = get_broker(accounts.DEMO_BROKER, user_id=algo["user_id"])
        manager = OrderManager(broker=broker)

        while True:
            child = _current_child(algo)
            if child is None:
                break
            due = _parse_iso(child.get("retry_at") if child["status"] == "retrying" else child.get("due_at"))
            if due is not None and due > now:
                break
            child["attempts"] = int(child.get("attempts") or 0) + 1
            attempt = child["attempts"]
            client_order_id = f"{algo['id']}-{child['index']}-a{attempt}"
            try:
                result = await manager.place_order(
                    user,
                    db,
                    symbol=algo["symbol"],
                    side=algo["side"],
                    quantity=float(child["quantity"]),
                    asset_class=algo["asset_class"],
                    order_type="limit" if algo.get("limit_price") else "market",
                    limit_price=algo.get("limit_price"),
                    price=algo.get("price"),
                    is_agent=False,
                    confirm=False,
                    client_order_id=client_order_id,
                )
            except Exception as exc:  # noqa: BLE001 - transient failure, reschedule
                logger.warning("Algo %s slice %s failed: %s", algo["id"], child["index"], type(exc).__name__)
                if attempt >= MAX_RETRIES:
                    child["status"] = "rejected"
                    child["reason"] = "max retries exceeded"
                    algo["status"] = "halted"
                    algo["error"] = f"Slice {child['index'] + 1} failed after {attempt} attempts"
                    summary["halted"] += 1
                else:
                    child["status"] = "retrying"
                    child["retry_at"] = _iso(now + timedelta(seconds=RETRY_DELAY_SECONDS))
                    child["last_error"] = f"transient error: {type(exc).__name__}"
                    summary["retrying"] += 1
                child["updated_at"] = _iso(now)
                _refresh(algo, now)
                if algo["status"] == "halted":
                    algo["completed_at"] = _iso(now)
                break

            child["submitted_at"] = _iso(now)
            child["updated_at"] = _iso(now)
            status = str(result.get("status") or "rejected")
            if status == "rejected":
                reason = str(result.get("reason") or "rejected")
                if _is_retryable(reason) and attempt < MAX_RETRIES:
                    child["status"] = "retrying"
                    child["retry_at"] = _iso(now + timedelta(seconds=RETRY_DELAY_SECONDS))
                    child["last_error"] = reason
                    summary["retrying"] += 1
                    _refresh(algo, now)
                    break
                child["status"] = "rejected"
                child["reason"] = reason[:200]
                child["last_error"] = reason[:200]
                algo["status"] = "halted"
                algo["error"] = f"Slice {child['index'] + 1} rejected: {reason[:180]}"
                algo["completed_at"] = _iso(now)
                summary["halted"] += 1
                _refresh(algo, now)
                algo["status"] = "halted"
                break

            child["order_id"] = result.get("order_id")
            child["broker_order_id"] = result.get("broker_order_id")
            child["filled_quantity"] = float(result.get("filled_quantity") or 0.0)
            child["avg_fill_price"] = float(result.get("avg_fill_price") or 0.0)
            child["reason"] = str(result.get("reason") or "")
            child["last_error"] = None
            child["retry_at"] = None
            child["status"] = "filled" if status == "filled" else "submitted"
            if status == "filled":
                summary["filled"] += 1
            summary["slices_submitted"] += 1
            summary["advanced"] += 1
            _refresh(algo, now)

    _refresh(algo, now)


async def advance_due_algos(now: Optional[Any] = None, session_factory: Optional[Callable[..., Any]] = None) -> Dict[str, int]:
    """Release every slice that is due at ``now`` across all running algos."""
    summary = {"advanced": 0, "slices_submitted": 0, "filled": 0, "retrying": 0, "halted": 0}
    current = _to_utc(now)
    if session_factory is None:
        from app.database import AsyncSessionLocal

        session_factory = AsyncSessionLocal
    async with _lock():
        running = [a for a in _algos.values() if a["status"] == "running"]
        for algo in running:
            try:
                await _advance_one(algo, current, session_factory, summary)
            except Exception as exc:  # noqa: BLE001 - a broken algo must not stop the scheduler
                logger.warning("Algo %s advance failed: %s", algo.get("id"), type(exc).__name__)
        # Keep canceled/halted states sticky after refreshes.
        for algo in running:
            if algo["status"] == "running" and _current_child(algo) is None:
                _refresh(algo, current)
    return summary


async def _scheduler_loop() -> None:
    interval = max(1.0, float(SCHEDULER_INTERVAL_SECONDS))
    while True:
        try:
            await advance_due_algos()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("Algo scheduler tick failed: %s", type(exc).__name__)
        await asyncio.sleep(interval)


def start_scheduler() -> Optional[asyncio.Task]:
    """Start the background algo scheduler (idempotent)."""
    global _scheduler_task
    if _scheduler_task is not None and not _scheduler_task.done():
        return _scheduler_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    _scheduler_task = loop.create_task(_scheduler_loop(), name="paper-algo-scheduler")
    return _scheduler_task


async def stop_scheduler() -> None:
    global _scheduler_task
    task = _scheduler_task
    _scheduler_task = None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


def clear_algos() -> None:
    """Test helper: forget every registered algo."""
    _algos.clear()
