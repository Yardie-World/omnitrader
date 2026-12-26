"""World News endpoints backed by the OSIRIS public intelligence API.

Every route is read-only, auth-protected, and returns normalised JSON from
``app.services.osiris_news``. Upstream failures degrade per section instead of
raising 5xx; the frontend can render whatever is available.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.user import User
from app.routers.auth import get_current_user
from app.services import osiris_news

router = APIRouter()


@router.get("/overview")
async def world_news_overview(user: User = Depends(get_current_user)):
    """All World News sections in one payload (partial failures degrade)."""
    return await osiris_news.get_overview()


@router.get("/news")
async def world_news_feed(user: User = Depends(get_current_user)):
    return await osiris_news.get_news_feed()


@router.get("/events")
async def world_news_events(user: User = Depends(get_current_user)):
    return await osiris_news.get_world_events()


@router.get("/conflicts")
async def world_news_conflicts(user: User = Depends(get_current_user)):
    return await osiris_news.get_conflict_zones()


@router.get("/broadcasts")
async def world_news_broadcasts(user: User = Depends(get_current_user)):
    return await osiris_news.get_live_broadcasts()


@router.get("/country-risk")
async def world_news_country_risk(user: User = Depends(get_current_user)):
    return await osiris_news.get_country_risk()
