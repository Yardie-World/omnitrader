"""Live track record for high-conviction AI Edge predictions.

Every time the chart Edge endpoint emits a directional high-conviction signal,
it is stored once per bar and later graded against the actual close
``horizon_bars`` later. The summary shows real realised hits/misses over time
(per symbol/timeframe and per action) — the live counterpart to the historical
hit-rate estimate.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.edge_signal import EdgeSignal
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)

OPEN = "open"
HIT = "hit"
MISS = "miss"
VOID = "void"
STALE_VOID_DAYS = 30


def _utc_naive(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _bar_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        dt = datetime.fromisoformat(str(value)[:10])
        return dt.replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _bar_index(bars: List[Dict[str, Any]]) -> Dict[datetime, int]:
    out: Dict[datetime, int] = {}
    for i, bar in enumerate(bars or []):
        if not isinstance(bar, dict):
            continue
        dt = _bar_dt(bar.get("time"))
        if dt is not None:
            out[dt] = i
    return out


def _serialize(rec: EdgeSignal) -> Dict[str, Any]:
    return {
        "id": rec.id,
        "symbol": rec.symbol,
        "interval": rec.interval,
        "horizon_bars": rec.horizon_bars,
        "action": rec.action,
        "price": rec.price,
        "confidence": rec.confidence,
        "score": rec.score,
        "checks_passed": rec.checks_passed,
        "checks_total": rec.checks_total,
        "bar_time": rec.bar_time.isoformat() if rec.bar_time else None,
        "status": rec.status,
        "outcome_price": rec.outcome_price,
        "outcome_pct": round(rec.outcome_pct, 4) if rec.outcome_pct is not None else None,
        "evaluated_at": rec.evaluated_at.isoformat() if rec.evaluated_at else None,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


async def record_signal(
    db: AsyncSession, user_id: str, result: Dict[str, Any]
) -> Optional[str]:
    """Persist a passed high-conviction BUY/SELL once per (bar, action)."""
    hc = result.get("high_conviction") or {}
    action = str(hc.get("action") or "")
    if not hc.get("passed") or action not in ("BUY", "SELL"):
        return None
    symbol = str(result.get("symbol") or "").upper()
    interval = str(result.get("interval") or "")
    horizon = int(result.get("horizon_bars") or 5)
    bar_time = _utc_naive(result.get("as_of"))
    if not symbol or not interval or bar_time is None:
        return None
    try:
        existing = (
            await db.execute(
                select(EdgeSignal.id).where(
                    EdgeSignal.user_id == str(user_id),
                    EdgeSignal.symbol == symbol,
                    EdgeSignal.interval == interval,
                    EdgeSignal.horizon_bars == horizon,
                    EdgeSignal.action == action,
                    EdgeSignal.bar_time == bar_time,
                )
            )
        ).first()
        if existing:
            return None
        rec = EdgeSignal(
            user_id=str(user_id),
            symbol=symbol,
            interval=interval,
            horizon_bars=horizon,
            action=action,
            price=float(result.get("price") or 0.0),
            confidence=float((result.get("raw") or {}).get("confidence") or 0.0),
            score=float((result.get("raw") or {}).get("score") or 0.0),
            checks_passed=int(hc.get("checks_passed") or 0),
            checks_total=int(hc.get("checks_total") or 0),
            bar_time=bar_time,
            status=OPEN,
            extra_data={
                "indicators": result.get("indicators") or {},
                "checks": hc.get("checks") or [],
            },
        )
        db.add(rec)
        await db.commit()
        return rec.id
    except IntegrityError:
        await db.rollback()
        return None
    except Exception as exc:  # pragma: no cover - tracking must never break edge
        await db.rollback()
        logger.debug("edge signal record failed for %s: %s", symbol, mask_secret(str(exc)))
        return None


def grade_record(rec: Any, bars: List[Dict[str, Any]], index: Dict[datetime, int]) -> bool:
    """Grade one open record in-place against ``bars``; returns True when changed."""
    horizon = max(1, int(getattr(rec, "horizon_bars", 5) or 5))
    bar_time = getattr(rec, "bar_time", None)
    idx = index.get(bar_time) if bar_time is not None else None
    if idx is None:
        created = getattr(rec, "created_at", None)
        if created is not None and created < datetime.utcnow() - timedelta(days=STALE_VOID_DAYS):
            rec.status = VOID
            rec.evaluated_at = datetime.utcnow()
            return True
        return False
    if idx + horizon >= len(bars):
        return False  # horizon not elapsed yet
    entry = float(getattr(rec, "price", 0.0) or 0.0)
    if entry <= 0:
        entry = float(bars[idx].get("close") or 0.0)
    try:
        outcome_price = float(bars[idx + horizon].get("close") or 0.0)
    except (TypeError, ValueError, IndexError):
        return False
    if entry <= 0 or not math.isfinite(outcome_price) or outcome_price <= 0:
        return False
    direction = 1.0 if str(getattr(rec, "action", "")).upper() == "BUY" else -1.0
    outcome_pct = ((outcome_price / entry) - 1.0) * 100.0 * direction
    rec.outcome_price = outcome_price
    rec.outcome_pct = outcome_pct
    rec.status = HIT if outcome_pct > 0 else MISS
    rec.evaluated_at = datetime.utcnow()
    return True


async def evaluate_open_signals(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: Optional[str] = None,
    interval: Optional[str] = None,
) -> int:
    """Grade open records whose horizon bars have completed. Returns updates count."""
    from app.services import chart_data

    stmt = select(EdgeSignal).where(
        EdgeSignal.user_id == str(user_id), EdgeSignal.status == OPEN
    )
    if symbol:
        stmt = stmt.where(EdgeSignal.symbol == str(symbol).upper())
    if interval:
        stmt = stmt.where(EdgeSignal.interval == str(interval))
    rows = list((await db.execute(stmt.order_by(EdgeSignal.created_at.desc()).limit(500))).scalars().all())
    if not rows:
        return 0
    groups: Dict[Tuple[str, str], List[EdgeSignal]] = {}
    for rec in rows:
        groups.setdefault((rec.symbol, rec.interval), []).append(rec)
    changed = 0
    for (sym, iv), records in groups.items():
        try:
            payload = await chart_data.get_chart_ohlcv(sym, iv, 2000)
        except Exception as exc:  # pragma: no cover - data hiccup must not break route
            logger.debug("edge grading skipped for %s/%s: %s", sym, iv, mask_secret(str(exc)))
            continue
        bars = payload.get("bars") or []
        index = _bar_index(bars)
        for rec in records:
            try:
                if grade_record(rec, bars, index):
                    changed += 1
            except Exception:
                continue
    if changed:
        try:
            await db.commit()
        except Exception as exc:  # pragma: no cover
            await db.rollback()
            logger.debug("edge grading commit failed: %s", mask_secret(str(exc)))
            return 0
    return changed


def _bucket(records: List[EdgeSignal]) -> Dict[str, Any]:
    hits = sum(1 for r in records if r.status == HIT)
    misses = sum(1 for r in records if r.status == MISS)
    evaluated = hits + misses
    return {
        "signals": len(records),
        "evaluated": evaluated,
        "hits": hits,
        "misses": misses,
        "open": sum(1 for r in records if r.status == OPEN),
        "void": sum(1 for r in records if r.status == VOID),
        "hit_rate": round(hits / evaluated, 4) if evaluated else None,
    }


async def summary(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: Optional[str] = None,
    interval: Optional[str] = None,
) -> Dict[str, Any]:
    stmt = select(EdgeSignal).where(EdgeSignal.user_id == str(user_id))
    if symbol:
        stmt = stmt.where(EdgeSignal.symbol == str(symbol).upper())
    if interval:
        stmt = stmt.where(EdgeSignal.interval == str(interval))
    rows = list((await db.execute(stmt.order_by(EdgeSignal.created_at.desc()).limit(2000))).scalars().all())
    overall = _bucket(rows)
    evaluated = [r for r in rows if r.status in (HIT, MISS) and r.outcome_pct is not None]
    avg_pct = round(sum(r.outcome_pct for r in evaluated) / len(evaluated), 4) if evaluated else None
    by_action: Dict[str, Any] = {}
    for action in ("BUY", "SELL"):
        by_action[action] = _bucket([r for r in rows if str(r.action).upper() == action])
    by_symbol: Dict[str, Any] = {}
    for rec in rows:
        key = f"{rec.symbol}:{rec.interval}"
        by_symbol.setdefault(key, []).append(rec)
    return {
        "symbol": symbol.upper() if symbol else None,
        "interval": interval,
        "overall": overall,
        "avg_outcome_pct": avg_pct,
        "by_action": by_action,
        "by_symbol": {k: _bucket(v) for k, v in sorted(by_symbol.items())},
        "recent": [_serialize(r) for r in rows[:20]],
        "as_of": datetime.now(timezone.utc).isoformat(),
        "note": "Live record of high-conviction signals since you started using AI Edge. Past results do not guarantee future outcomes.",
    }
