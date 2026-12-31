"""Kronos K-line forecast endpoints (optional local model sidecar on port 6910).

The model runs out-of-process in the ``kronos_service`` sidecar so the API
process never imports torch. When the sidecar is not running these endpoints
report that honestly instead of returning synthetic predictions.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.models.user import User
from app.routers.auth import get_current_user
from app.utils.security import mask_secret
from app.services.market_data import MarketDataService

logger = logging.getLogger(__name__)
router = APIRouter()

KRONOS_URL = "http://127.0.0.1:6910"

# interval -> lookback window (days) and default forecast horizon (bars)
_LOOKBACK_DAYS = {"1m": 2, "5m": 5, "15m": 10, "30m": 20, "45m": 30, "1h": 30, "4h": 120, "1d": 420, "1w": 1400, "1M": 3000}
_DEFAULT_HORIZON = {"1m": 15, "5m": 12, "15m": 12, "30m": 12, "45m": 12, "1h": 12, "4h": 12, "1d": 10, "1w": 8, "1M": 6}
# pandas Timedelta aliases understood by the sidecar
_FREQ = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "45m": "45min", "1h": "1h", "4h": "4h", "1d": "1d", "1w": "7d", "1M": "30d"}


class ForecastRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    interval: str = Field(default="1h", min_length=1, max_length=4)
    horizon: int | None = Field(default=None, ge=1, le=60)


async def _probe() -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{KRONOS_URL}/health")
            resp.raise_for_status()
            data = resp.json()
        return {
            "available": True,
            "loaded": bool(data.get("loaded")),
            "model": data.get("model"),
            "device": data.get("device"),
            "load_error": data.get("load_error"),
        }
    except Exception:
        return {"available": False, "loaded": False, "model": None, "device": None, "load_error": None}


@router.get("/status")
async def forecast_status(user: User = Depends(get_current_user)):
    return await _probe()


@router.post("/kronos")
async def kronos_forecast(req: ForecastRequest, user: User = Depends(get_current_user)):
    interval = req.interval
    if interval not in _LOOKBACK_DAYS:
        raise HTTPException(400, "Unsupported interval")
    try:
        symbol = MarketDataService.validate_symbol(req.symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")

    horizon = req.horizon or _DEFAULT_HORIZON[interval]
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=_LOOKBACK_DAYS[interval])
    market = MarketDataService()
    try:
        ohlcv = await market.get_ohlcv(symbol, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"), interval)
    except Exception as exc:
        raise HTTPException(400, f"Could not load history for {symbol}: {mask_secret(str(exc))[:160]}")

    source = ohlcv.get("source")
    if source == "synthetic":
        raise HTTPException(400, f"No live history available for {symbol} at {interval}.")
    bars = ohlcv.get("data") or []
    if len(bars) < 40:
        raise HTTPException(400, f"Not enough history for {symbol} at {interval} (need at least 40 bars, got {len(bars)}).")

    payload_bars: List[Dict[str, Any]] = []
    for bar in bars[-512:]:
        try:
            ts = datetime.fromisoformat(str(bar["date"]).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            payload_bars.append(
                {
                    "timestamp": int(ts.timestamp()),
                    "open": float(bar["open"]),
                    "high": float(bar["high"]),
                    "low": float(bar["low"]),
                    "close": float(bar["close"]),
                    "volume": float(bar.get("volume") or 0.0),
                }
            )
        except Exception:
            continue
    if len(payload_bars) < 40:
        raise HTTPException(400, "History format was not usable for the forecast model.")

    body = {"bars": payload_bars, "pred_len": horizon, "freq": _FREQ[interval], "sample_count": 1}
    try:
        # First call may load the model weights (~60-90s); subsequent calls are fast.
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(f"{KRONOS_URL}/forecast", json=body)
    except Exception:
        raise HTTPException(503, "Forecast engine is not running. Start the local Kronos service and try again.")
    if resp.status_code != 200:
        detail = ""
        try:
            detail = str(resp.json().get("error") or "")
        except Exception:
            pass
        raise HTTPException(502, f"Forecast engine error: {detail[:200] or f'HTTP {resp.status_code}'}")

    data = resp.json()
    return {
        "symbol": symbol,
        "interval": interval,
        "horizon": data.get("pred_len", horizon),
        "model": data.get("model"),
        "device": data.get("device"),
        "last_close": data.get("last_close"),
        "expected_return_pct": data.get("expected_return_pct"),
        "direction": data.get("direction"),
        "forecast": data.get("forecast") or [],
        "bars_used": len(payload_bars),
        "source": source,
        "generated_at": data.get("generated_at"),
        "disclaimer": "Model output from a local K-line model. Probabilistic, not a price prediction or investment advice.",
    }
