from fastapi import APIRouter, Depends, HTTPException

from app.config import get_settings
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.market_data import MarketDataService

router = APIRouter()
settings = get_settings()


def _validate_forex_pair(pair: str) -> str:
    """Accept only real forex pairs (CWE-20).

    ``MarketDataService.classify`` falls back to ``"stock"`` for unknown
    tickers, which previously let ``/forex/quote/BADPAIR`` fetch/synthesize a
    stock quote instead of rejecting the request.
    """
    try:
        clean = MarketDataService.validate_symbol(pair)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid forex pair")
    if MarketDataService.classify(clean) != "forex":
        raise HTTPException(status_code=400, detail="Invalid forex pair")
    return clean


@router.get("/quote/{pair:path}")
async def get_forex_quote(pair: str, user: User = Depends(get_current_user)):
    clean = _validate_forex_pair(pair)
    try:
        data = await MarketDataService().get_quote(clean)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid pair")
    if not data:
        raise HTTPException(status_code=404, detail="Pair not found")
    return data


@router.get("/history/{pair:path}")
async def get_forex_history(pair: str, start: str, end: str, interval: str = "1d", user: User = Depends(get_current_user)):
    clean = _validate_forex_pair(pair)
    try:
        data = await MarketDataService().get_ohlcv(clean, start, end, interval)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol, interval, or date range")
    return {"symbol": data["symbol"], "interval": data["interval"], "data": data["data"]}


@router.get("/pairs")
async def list_pairs(user: User = Depends(get_current_user)):
    return {
        "pairs": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"],
        "max_leverage": settings.DEFAULT_FOREX_LEVERAGE,
        "sessions": ["sydney", "tokyo", "london", "newyork"],
    }
