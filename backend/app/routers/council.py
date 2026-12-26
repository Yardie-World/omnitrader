"""AI Council endpoints — every configured LLM + local quant engine debate a trade."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.council import CouncilSession
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import ai_council, chart_data
from app.services.llm_providers import private_endpoint_override

router = APIRouter()


class DebateRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    interval: str = Field("1h", max_length=8)
    horizon: int = Field(5, ge=1, le=30)
    rounds: int = Field(2, ge=1, le=2)


def _validated(symbol: str, interval: str) -> tuple[str, str]:
    try:
        sym = chart_data.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if interval not in chart_data.CHART_INTERVALS:
        raise HTTPException(status_code=400, detail="Unsupported interval")
    return sym, interval


@router.get("/participants")
async def council_participants(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List every available council member (saved LLM providers, env LLMs, local engine)."""
    participants = await ai_council.list_participants(
        db, str(user.id), allow_private=private_endpoint_override(user)
    )
    reps = await ai_council.reputation_map(db, str(user.id))
    return {
        "participants": [ai_council.public_participant(p, reps) for p in participants],
        "count": len(participants),
        "note": (
            "All enabled AI providers with credentials participate, plus the local quant engine. "
            "Wrong directional calls reduce an agent's future vote weight (reputation), not accuracy claims."
        ),
    }


@router.post("/debate")
async def council_debate(
    body: DebateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Convene the AI Council: independent votes → debate/rebuttal → weighted consensus."""
    symbol, interval = _validated(body.symbol, body.interval)
    result = await ai_council.convene(
        db,
        str(user.id),
        symbol,
        interval,
        horizon=body.horizon,
        rounds=body.rounds,
        allow_private=private_endpoint_override(user),
    )
    return result


@router.get("/track-record")
async def council_track_record(
    symbol: Optional[str] = Query(None, max_length=32),
    interval: Optional[str] = Query(None, max_length=8),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Grade elapsed sessions and return the council + per-agent reputation record."""
    clean_symbol = None
    if symbol and symbol.strip():
        try:
            clean_symbol = chart_data.validate_symbol(symbol)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid symbol")
    clean_interval = interval.strip() if interval and interval.strip() else None
    if clean_interval is not None and clean_interval not in chart_data.CHART_INTERVALS:
        raise HTTPException(status_code=400, detail="Unsupported interval")
    uid = str(user.id)
    await ai_council.evaluate_open_sessions(
        db, uid, symbol=clean_symbol, interval=clean_interval
    )
    return await ai_council.track_record_summary(
        db, uid, symbol=clean_symbol, interval=clean_interval
    )


@router.get("/sessions")
async def council_sessions(
    limit: int = Query(10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Most recent council sessions (compact)."""
    rows = (
        await db.execute(
            select(CouncilSession)
            .where(CouncilSession.user_id == str(user.id))
            .order_by(CouncilSession.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return {"sessions": [ai_council.serialize_session(r) for r in rows], "count": len(rows)}
