"""Floating AI Analyzer endpoints (read-only, paper-only).

Used by the OmniTrader floating browser extension (``omnitrader/extension``)
that overlays third-party charting/broker sites.  The extension analyzes and
displays the **host chart page's own** live feed: content scripts capture the
page's WebSocket/fetch/XHR/DOM quote + OHLCV bars and post that snapshot to
``POST /api/analyzer/host-analyze``, which validates it strictly and runs the
ensemble/levels engines on host data only.  No backend market data is
substituted when the host feed is missing.

``GET /api/analyzer/analyze`` remains available as the app's own-feed analyzer
API (used by integration checks/other clients), and no order can be placed
from here and nothing is promised.
"""
import json
import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.models.user import User
from app.routers.auth import get_current_user
from app.services import ai_analyzer, host_analyzer
from app.utils.security import mask_secret

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/status")
async def analyzer_status(user: User = Depends(get_current_user)):
    """Auth check + capabilities for the floating extension (secret-free)."""
    return {
        "ready": True,
        "paper_only": True,
        "not_investment_advice": True,
        "timeframes": list(ai_analyzer.ALLOWED_TIMEFRAMES),
        "default_timeframes": list(ai_analyzer.DEFAULT_TIMEFRAMES),
        "max_timeframes": ai_analyzer.MAX_TIMEFRAMES,
        "horizon_bars": {"default": 5, "min": 1, "max": ai_analyzer.MAX_HORIZON},
        "endpoint": "/api/analyzer/analyze",
        "host_endpoint": "/api/analyzer/host-analyze",
        "host_feed_only": True,
        "disclaimer": ai_analyzer.DISCLAIMER,
    }


@router.post("/host-analyze")
async def analyzer_host_analyze(
    payload: dict = Body(...),
    user: User = Depends(get_current_user),
):
    """Analyze only a validated host-chart-page snapshot (quote + OHLCV bars).

    The extension captures the page's own WebSocket/fetch/XHR data (or DOM
    quote fallback) and posts it here.  Invalid or empty snapshots return 422
    with a clear message; OmniTrader's own market data is never substituted.
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Host analysis request must be a JSON object.")
    try:
        encoded = json.dumps(payload, separators=(",", ":"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Host snapshot is not valid JSON.")
    if len(encoded) > host_analyzer.MAX_CAPTURE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Host snapshot is too large. Limit bars or capture fewer timeframes.",
        )
    try:
        return host_analyzer.analyze_host_snapshot(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)[:240])
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("host analyzer error: %s", mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Host analyzer service unavailable")


@router.get("/analyze")
async def analyzer_analyze(
    symbol: str = Query(
        ..., min_length=1, max_length=40,
        description="Ticker or broker/venue spelling, e.g. XAUUSD, FX:EURUSD, OANDA:XAUUSD, GOLD, AAPL, BTC/USDT",
    ),
    interval: str = Query(
        "15m", max_length=8,
        description="Focus timeframe: 1m, 5m, 15m, 30m, 45m, 1h, 4h, 1d, 1w, 1M",
    ),
    timeframes: str = Query(
        "", max_length=64,
        description="Optional comma-separated consensus timeframes (default 15m,1h,4h,1d; focus is always included)",
    ),
    source: str = Query(
        "auto", max_length=24,
        description="Live source preference: auto, binance, bybit, okx, twelvedata, finnhub, swissquote, keyless",
    ),
    horizon: int = Query(5, ge=1, le=30, description="Forward bars used for the historical hit-rate check"),
    news: bool = Query(True, description="Include headline sentiment, macro tape and economic calendar context"),
    user: User = Depends(get_current_user),
):
    """Multi-timeframe paper-only read: live price, consensus lean, levels, context."""
    try:
        return await ai_analyzer.analyze(
            symbol,
            interval,
            timeframes=timeframes or None,
            source=source,
            horizon=horizon,
            include_news=news,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("analyzer error for %s: %s", symbol[:32], mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Analyzer service unavailable")
