from fastapi import APIRouter, Depends, HTTPException, Query

from app.models.user import User
from app.routers.auth import get_current_user
from app.services.prediction_markets import VENUES, PredictionMarketClient

router = APIRouter()


@router.get("/markets")
async def get_prediction_markets(
    venue: str = Query("auto", description="auto | pmxt | polymarket | kalshi"),
    query: str = Query("", description="search text"),
    limit: int = Query(25, ge=1, le=200),
    user: User = Depends(get_current_user),
):
    return await PredictionMarketClient().get_markets(venue=venue, query=query, limit=limit)


@router.get("/venues")
async def venues(user: User = Depends(get_current_user)):
    return {"venues": VENUES, "default": "auto"}


@router.get("/market/{market_id}")
async def get_prediction_market(market_id: str, user: User = Depends(get_current_user)):
    market = await PredictionMarketClient().get_market(market_id)
    if not market:
        raise HTTPException(status_code=404, detail="Market not found")
    return market
