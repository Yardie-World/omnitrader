"""Autonomous Desk API — multi-market paper trading with an AI council.

Endpoints drive persistent paper-trading sessions run by
``app.services.desk_engine`` and expose the configurable AI council roster
(auto routing, manual primary, automatic failover) from ``desk_ai``.
Paper only: nothing here can reach a live broker.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.desk import DeskEvent, DeskTrade
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import desk_ai, desk_engine

logger = logging.getLogger(__name__)
router = APIRouter()


class StartDeskBody(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    capital: float = Field(default=desk_engine.DEFAULT_CAPITAL, ge=1.0, le=desk_engine.MAX_CAPITAL)
    target: float = Field(default=desk_engine.DEFAULT_TARGET, gt=1.0, le=desk_engine.MAX_TARGET)


class DeskAIBody(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    mode: str = Field(default="auto", pattern="^(auto|manual)$")
    primary_id: Optional[str] = None
    allow_fallback: bool = True


class DeskAITestBody(BaseModel):
    candidate_id: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


async def _ai_state(db: AsyncSession, user: User) -> Dict[str, Any]:
    try:
        return await desk_ai.get_ai_state(db, user.id)
    except Exception as exc:  # pragma: no cover - defensive (never break the desk page)
        logger.warning("desk AI state failed: %s", type(exc).__name__)
        return {
            "mode": "auto", "primary_id": None, "allow_fallback": True, "candidates": [],
            "active_chain": [], "last_review": None, "error": type(exc).__name__,
        }


async def _payload(db: AsyncSession, user: User) -> Dict[str, Any]:
    session = await desk_engine.get_active_session(db, user.id)
    trades = []
    events = []
    if session is not None:
        trade_rows = (
            await db.execute(
                select(DeskTrade)
                .where(DeskTrade.session_id == session.id)
                .order_by(DeskTrade.ts.desc())
                .limit(80)
            )
        ).scalars().all()
        event_rows = (
            await db.execute(
                select(DeskEvent)
                .where(DeskEvent.session_id == session.id)
                .order_by(DeskEvent.ts.desc())
                .limit(80)
            )
        ).scalars().all()
        trades = [desk_engine.serialize_trade(row) for row in trade_rows]
        events = [desk_engine.serialize_event(row) for row in event_rows]
    return {
        "server_time": _now_iso(),
        "session": desk_engine.serialize_session(session) if session is not None else None,
        "trades": trades,
        "events": events,
        "quotes": desk_engine.quote_rows(),
        "meta": desk_engine.meta(),
        "ai": await _ai_state(db, user),
    }


@router.get("/state")
async def desk_state(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Current desk session, live paper position, journal, decision tape and market watch."""
    return await _payload(db, user)


@router.post("/start")
async def desk_start(body: StartDeskBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Fund a new paper desk session (default: $1.00 → $300.00 by the end of the local day)."""
    try:
        await desk_engine.start_session(db, user.id, capital=body.capital, target=body.target)
    except ValueError as exc:
        raise HTTPException(status_code=409 if "already active" in str(exc) else 400, detail=str(exc))
    return await _payload(db, user)


@router.post("/pause")
async def desk_pause(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        await desk_engine.pause_session(db, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return await _payload(db, user)


@router.post("/resume")
async def desk_resume(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    try:
        await desk_engine.resume_session(db, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return await _payload(db, user)


@router.post("/flatten")
async def desk_flatten(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Close the open paper position at the latest quote; the desk keeps running."""
    try:
        await desk_engine.flatten_session(db, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return await _payload(db, user)


@router.post("/reset")
async def desk_reset(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Flatten, stop and archive the current session so fresh paper capital can be funded."""
    try:
        await desk_engine.reset_session(db, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return await _payload(db, user)


# --------------------------------------------------------------------------- #
# AI council: configurable roster, manual primary, automatic failover
# --------------------------------------------------------------------------- #
@router.get("/ai")
async def desk_ai_get(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Current AI council roster, routing mode, health and last review."""
    return await _ai_state(db, user)


@router.put("/ai")
@router.patch("/ai")
async def desk_ai_update(body: DeskAIBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Choose automatic routing or pin a manual primary (with optional auto-failover)."""
    try:
        await desk_ai.save_preference(
            db, user.id, mode=body.mode, primary_id=body.primary_id, allow_fallback=body.allow_fallback
        )
        await db.commit()
    except desk_ai.DeskAIError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    desk_engine.invalidate_council_cache(str(user.id))
    return await _ai_state(db, user)


@router.post("/ai/test")
async def desk_ai_test(body: DeskAITestBody, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Probe one candidate (or the whole roster) and update its health status."""
    try:
        state = await desk_ai.test_candidates(db, user.id, candidate_id=body.candidate_id)
        await db.commit()
    except desk_ai.DeskAIError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    desk_engine.invalidate_council_cache(str(user.id))
    return state
