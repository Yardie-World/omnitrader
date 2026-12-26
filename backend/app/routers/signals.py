"""Ensemble signal endpoints — live, computed signals for any symbol."""
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.signal import Signal
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.local_engine import analyze_symbol, scan_universe
from app.services.market_data import MarketDataService

router = APIRouter()
MAX_SCAN_SYMBOLS = 50
SIGNAL_PERSIST_INTERVAL_SECONDS = 60.0
_SIGNAL_PERSIST_MAX_KEYS = 4096
# (user_id, symbol) -> (last persisted epoch, last persisted action)
_last_persisted: Dict[Tuple[str, str], Tuple[float, str]] = {}


def _should_persist_signal(
    user_id: str, symbol: str, action: str, now: Optional[float] = None
) -> bool:
    """Throttle duplicate Signal rows per (user, symbol), bounded in memory.

    The same action is persisted at most once per minute; any action change is
    persisted immediately.
    """
    now_ts = time.time() if now is None else float(now)
    key = (str(user_id), (symbol or "").upper())
    previous = _last_persisted.get(key)
    if (
        previous is not None
        and previous[1] == action
        and (now_ts - previous[0]) < SIGNAL_PERSIST_INTERVAL_SECONDS
    ):
        return False
    if len(_last_persisted) >= _SIGNAL_PERSIST_MAX_KEYS and key not in _last_persisted:
        cutoff = now_ts - SIGNAL_PERSIST_INTERVAL_SECONDS
        for stale_key in [k for k, v in _last_persisted.items() if v[0] <= cutoff]:
            _last_persisted.pop(stale_key, None)
        overflow = len(_last_persisted) - _SIGNAL_PERSIST_MAX_KEYS + 1
        if overflow > 0:
            oldest = sorted(_last_persisted.items(), key=lambda kv: kv[1][0])[:overflow]
            for stale_key, _ in oldest:
                _last_persisted.pop(stale_key, None)
    _last_persisted[key] = (now_ts, action)
    return True


def _validated(symbol: str) -> str:
    try:
        return MarketDataService.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")


class ScanRequest(BaseModel):
    symbols: List[str] = Field(
        default_factory=lambda: ["AAPL", "MSFT", "NVDA", "TSLA", "BTC/USDT", "ETH/USDT", "EURUSD"],
        max_length=MAX_SCAN_SYMBOLS,
    )
    config: Dict[str, Any] = Field(default_factory=dict)


# NOTE: static routes (/scan) must be declared before the /{symbol} catch-all.
@router.post("/scan")
async def scan(req: ScanRequest, user: User = Depends(get_current_user)):
    return await scan_universe(req.symbols, req.config)


@router.get("/scan")
async def scan_get(
    symbols: str = Query("AAPL,MSFT,NVDA,TSLA,BTC/USDT,ETH/USDT,EURUSD", max_length=2000),
    user: User = Depends(get_current_user),
):
    wanted = [s.strip() for s in symbols.split(",") if s.strip()]
    if len(wanted) > MAX_SCAN_SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Too many symbols (max {MAX_SCAN_SYMBOLS})")
    return await scan_universe(wanted)


@router.get("/macro")
async def macro_research(
    symbol: Optional[str] = Query(default=None, max_length=32),
    user: User = Depends(get_current_user),
):
    """Cross-market deep-research snapshot (or per-symbol bias when asked)."""
    from app.services import macro_research as macro_service

    if symbol is not None and symbol.strip():
        clean = _validated(symbol)
        bias = await macro_service.get_macro_bias(clean)
        return {"symbol": clean, **bias}
    return await macro_service.get_macro_snapshot()


@router.get("/{symbol:path}")
async def signal_for_symbol(symbol: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    symbol = _validated(symbol)
    result = await analyze_symbol(symbol, {})
    action = result.get("action", "HOLD")
    if _should_persist_signal(str(user.id), symbol, str(action)):
        db.add(
            Signal(
                user_id=user.id,
                symbol=symbol.upper(),
                asset_class=result.get("asset_class", "stock"),
                action=action,
                confidence=float(result.get("confidence") or 0.0),
                score=float(result.get("score") or 0.0),
                price=float(result.get("price") or 0.0),
                components=result.get("components") or {},
                source="ensemble",
            )
        )
        await db.commit()
    return result
