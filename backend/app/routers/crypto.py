from fastapi import APIRouter, Depends, HTTPException

from app.models.user import User
from app.routers.auth import get_current_user
from app.services.market_data import MarketDataService

router = APIRouter()


@router.get("/price/{symbol:path}")
async def get_crypto_price(symbol: str, user: User = Depends(get_current_user)):
    try:
        data = await MarketDataService().get_quote(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if not data:
        raise HTTPException(status_code=404, detail="Symbol not found")
    return data


@router.get("/history/{symbol:path}")
async def get_crypto_history(symbol: str, start: str, end: str, interval: str = "1d", user: User = Depends(get_current_user)):
    try:
        data = await MarketDataService().get_ohlcv(symbol, start, end, interval)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol, interval, or date range")
    return {"symbol": data["symbol"], "interval": data["interval"], "data": data["data"]}