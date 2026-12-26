import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.models.user import User
from app.routers.auth import get_current_user
from app.schemas.market import MarketOHLCV, MarketQuote
from app.services.market_data import MarketDataService
from app.utils.security import mask_secret

router = APIRouter()
logger = logging.getLogger(__name__)

DEFAULT_UNIVERSE = ["AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "BTC/USDT", "ETH/USDT", "EURUSD", "SPY", "GOOGL"]
MAX_OVERVIEW_SYMBOLS = 40
# Per-symbol ceiling for the dashboard overview so one hung upstream cannot
# stall the whole response.
OVERVIEW_SYMBOL_TIMEOUT = 20.0


@router.get("/quote", response_model=MarketQuote)
async def get_quote(symbol: str = Query(..., max_length=32, description="Asset symbol"), user: User = Depends(get_current_user)):
    service = MarketDataService()
    try:
        data = await service.get_quote(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    except Exception as exc:
        logger.error("quote error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Market data service unavailable")
    if not data:
        raise HTTPException(status_code=404, detail="Symbol not found")
    return data


@router.get("/ohlcv", response_model=MarketOHLCV)
async def get_ohlcv(
    symbol: str = Query(..., max_length=32),
    start: str = Query(..., max_length=10, description="Start date YYYY-MM-DD"),
    end: str = Query(..., max_length=10, description="End date YYYY-MM-DD"),
    interval: str = Query("1d", max_length=8),
    user: User = Depends(get_current_user),
):
    service = MarketDataService()
    try:
        data = await service.get_ohlcv(symbol, start, end, interval)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol, interval, or date range")
    except Exception as exc:
        logger.error("ohlcv error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Market data service unavailable")
    return {"symbol": data["symbol"], "interval": data["interval"], "data": data["data"]}


@router.get("/overview")
async def overview(
    symbols: str = Query(default=",".join(DEFAULT_UNIVERSE), max_length=2000),
    user: User = Depends(get_current_user),
):
    wanted = [s.strip() for s in symbols.split(",") if s.strip()]
    if len(wanted) > MAX_OVERVIEW_SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Too many symbols (max {MAX_OVERVIEW_SYMBOLS})")
    import asyncio

    service = MarketDataService()

    async def _one(sym: str):
        # A single slow/rate-limited upstream must not stall the whole panel:
        # fetch every symbol concurrently and bound each lookup.
        try:
            data = await asyncio.wait_for(service.get_quote(sym), timeout=OVERVIEW_SYMBOL_TIMEOUT)
        except asyncio.TimeoutError:
            return sym, {"symbol": sym, "error": "timed out"}
        except Exception as exc:
            return sym, {"symbol": sym, "error": mask_secret(str(exc))[:200]}
        return sym, (data if data else {"symbol": sym, "error": "not found"})

    results = await asyncio.gather(*(_one(sym) for sym in wanted))
    out = {sym: value for sym, value in results}
    return {"count": len(out), "quotes": out}


@router.get("/synthetic")
async def synthetic(
    symbol: str = Query("AAPL", max_length=32),
    bars: int = Query(250, ge=1, le=5000),
    user: User = Depends(get_current_user),
):
    from datetime import date, timedelta

    service = MarketDataService()
    try:
        symbol = service.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    end = date.today()
    start = end - timedelta(days=bars * 2)
    data = service.synthetic_bars(symbol, start.isoformat(), end.isoformat(), "1d")
    return {"symbol": symbol, "source": "synthetic", "data": data[-bars:]}
