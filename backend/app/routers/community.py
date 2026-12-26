"""AI Community endpoints: all configured LLMs + a 400-agent quant-lens roster.

Every route requires authentication and is scoped to the calling user. Clients
never choose a provider, model, endpoint or key - delegates are discovered
server-side from env-configured providers and the user's enabled saved
providers. Runs are asynchronous, bounded and rate-limited per user.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import ai_community
from app.services.llm_providers import private_endpoint_override

router = APIRouter()


class CommunityRunRequest(BaseModel):
    """Strict request body: only a validated symbol, interval and horizon."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    symbol: str = Field(..., min_length=1, max_length=32)
    interval: str = Field("1h", min_length=2, max_length=8)
    horizon: int = Field(5, ge=1, le=30, strict=True)


def _session_id(value: str) -> str:
    try:
        parsed = str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail="Community session not found")
    if len(str(value)) != 36:
        raise HTTPException(status_code=404, detail="Community session not found")
    return parsed


def _error_headers(exc: ai_community.CommunityError) -> Dict[str, str]:
    if exc.retry_after is not None:
        return {"Retry-After": str(int(exc.retry_after))}
    return {}


@router.get("/overview")
async def community_overview(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Roster, guilds, server-configured LLM delegates, limits and recent runs."""
    return await ai_community.overview(
        db, user, allow_private=private_endpoint_override(user)
    )


@router.post("/sessions", status_code=202)
async def community_create_session(
    body: CommunityRunRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Queue a community run. Returns 202 with the queued session."""
    try:
        session = await ai_community.create_session(
            db, user, body.symbol, body.interval, body.horizon
        )
    except ai_community.CommunityError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
            headers=_error_headers(exc),
        )
    return JSONResponse(status_code=202, content=session)


@router.get("/sessions")
async def community_list_sessions(
    limit: int = Query(10, ge=1, le=25),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Recent community runs for the current user (compact summaries)."""
    rows = await ai_community.list_sessions(db, str(user.id), limit=limit)
    return {"sessions": rows, "count": len(rows)}


@router.get("/sessions/{session_id}")
async def community_get_session(
    session_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Full state of one community run (agents, delegates, consensus, events)."""
    clean_id = _session_id(session_id)
    try:
        return await ai_community.get_session(db, str(user.id), clean_id)
    except ai_community.CommunityError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
            headers=_error_headers(exc),
        )
