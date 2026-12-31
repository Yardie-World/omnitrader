"""Chart workspace endpoints (TradingView-style terminal).

Read-only market data for the in-app charting workspace: symbol catalog,
interval-aware OHLCV candles, batch quotes and screener rows. Every payload
carries a ``source`` / ``live`` flag so synthetic offline data can never be
mistaken for live market data.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import chart_data, live_feed
from app.utils.security import mask_secret

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/catalog")
async def chart_catalog(user: User = Depends(get_current_user)):
    return chart_data.get_catalog()


@router.get("/search")
async def chart_search(
    q: str = Query("", max_length=80, description="Ticker or company name fragment"),
    category: str = Query("all", max_length=24, description="all, stocks, etf, crypto, forex, indices, commodities"),
    limit: int = Query(200, ge=1, le=1000, description="Maximum number of rows to return"),
    user: User = Depends(get_current_user),
):
    """Curated catalog + live global symbol search (Twelve Data, Massive/Polygon, Finnhub, Yahoo)."""
    try:
        return await chart_data.search_symbols(q, category, limit)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart symbol search error for %r: %s", q, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Symbol search unavailable")


@router.get("/sources")
async def chart_sources(user: User = Depends(get_current_user)):
    """Global market-data feeds this install can use, and which are live.

    The ``data-badge`` in the UI shows the *provenance* of the series on screen
    (e.g. ``LIVE · YAHOO`` means those bars came from Yahoo Finance's global
    feed). This endpoint lists the whole chain — keyed providers, keyless
    global feeds and the offline simulator — so coverage is never implied.
    """
    from app.services import providers

    specs = providers.provider_specs()
    policy = chart_data.settings.feed_policy
    order = (
        "keyed providers -> ccxt -> synthetic"
        if policy == "official"
        else "keyed providers -> yahoo -> ccxt -> synthetic"
    )
    # Live streaming venues are separate from historical data providers: these
    # feed the real-time tick store keyless (crypto exchanges + CNBC/gold-api
    # tape) and power the multi-chart source selector.
    live_enabled = bool(chart_data.settings.ENABLE_LIVE_DATA)
    stream_specs = [
        {
            "id": "binance",
            "label": "Binance (real-time WS)",
            "kind": "keyless",
            "asset_classes": ["crypto"],
            "coverage": "Keyless public WebSocket ticker stream — primary crypto venue (CCXT history)",
            "configured": True,
            "enabled": live_enabled,
            "docs": "https://developers.binance.com",
            "official": True,
            "policy_blocked": False,
            "note": "No API key needed for market data.",
        },
        {
            "id": "bybit",
            "label": "Bybit (real-time WS)",
            "kind": "keyless",
            "asset_classes": ["crypto"],
            "coverage": "Keyless Bybit v5 public WebSocket ticker stream (also automatic failover for Binance)",
            "configured": True,
            "enabled": live_enabled,
            "docs": "https://bybit-exchange.github.io/docs/v5/websocket/public/ticker",
            "official": True,
            "policy_blocked": False,
            "note": "No API key needed for market data.",
        },
        {
            "id": "okx",
            "label": "OKX (real-time WS)",
            "kind": "keyless",
            "asset_classes": ["crypto"],
            "coverage": "Keyless OKX v5 public WebSocket ticker stream (also automatic failover for Binance)",
            "configured": True,
            "enabled": live_enabled,
            "docs": "https://www.okx.com/docs-v5/en/#order-book-trading-market-data-ws-tickers-channel",
            "official": True,
            "policy_blocked": False,
            "note": "No API key needed for market data.",
        },
        {
            "id": "keyless_tape",
            "label": "Keyless tape (Swissquote + CNBC + gold-api)",
            "kind": "keyless",
            "asset_classes": ["forex", "stock", "etf", "index", "commodity"],
            "coverage": "Swissquote public BBO for spot metals + FX (~2 s, real-time timestamps), CNBC quote cache (indices, futures, US stocks, FX fallback) + gold-api.com spot metals fallback (XAU/XAG/XPT/XPD)",
            "configured": True,
            "enabled": live_enabled,
            "docs": "https://forex-data-feed.swissquote.com",
            "official": False,
            "policy_blocked": False,
            "note": "Keyless real-time tape: Swissquote BBO polled every ~2 s for on-screen spot metals/FX; CNBC + gold-api every 8 s.",
        },
    ]
    return {
        "sources": specs + stream_specs,
        "configured_keyed": providers.configured_providers(),
        "order": order,
        "feed_policy": policy,
        "live_data_enabled": bool(chart_data.settings.ENABLE_LIVE_DATA),
        "asset_classes": sorted({a for s in specs for a in s["asset_classes"]}),
    }


@router.get("/ohlcv")
async def chart_ohlcv(
    symbol: str = Query(..., min_length=1, max_length=32, description="Ticket, e.g. AAPL, BTC/USDT, EURUSD, ^GSPC, GC=F"),
    interval: str = Query("1d", max_length=8, description="1m, 5m, 15m, 30m, 45m, 1h, 4h, 1d, 1w, 1M"),
    limit: int = Query(600, ge=10, le=chart_data.MAX_CHART_BARS, description="Maximum number of bars to return"),
    source: str = Query("auto", max_length=24, description="Live source preference: auto, binance, bybit, okx, twelvedata, finnhub, keyless"),
    user: User = Depends(get_current_user),
):
    try:
        return await chart_data.get_chart_ohlcv(symbol, interval, limit, source=source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart ohlcv error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Chart data service unavailable")


@router.get("/quotes")
async def chart_quotes(
    symbols: str = Query(..., min_length=1, max_length=640, description="Comma-separated symbols (max 40)"),
    source: str = Query("auto", max_length=24, description="Live source preference: auto, binance, bybit, okx, twelvedata, finnhub, keyless"),
    user: User = Depends(get_current_user),
):
    wanted = [s for s in (part.strip() for part in symbols.split(",")) if s]
    if not wanted:
        raise HTTPException(status_code=400, detail="No symbols provided")
    if len(wanted) > chart_data.MAX_QUOTE_SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Too many symbols (max {chart_data.MAX_QUOTE_SYMBOLS})")
    valid = []
    for raw in wanted:
        try:
            sym = chart_data.validate_symbol(raw)
        except ValueError:
            continue
        if sym not in valid:
            valid.append(sym)
    if not valid:
        raise HTTPException(status_code=400, detail="Invalid symbols")
    try:
        quotes = await chart_data.get_quotes(valid, source=source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"quotes": quotes, "requested": len(wanted), "returned": len(quotes)}


@router.get("/plan")
async def chart_plan(
    symbol: str = Query(..., min_length=1, max_length=32, description="Ticker, e.g. AAPL, BTC/USDT, EURUSD"),
    interval: str = Query("1d", max_length=8, description="1m, 5m, 15m, 30m, 45m, 1h, 4h, 1d, 1w, 1M"),
    risk_pct: float = Query(1.0, gt=0, le=10, description="Account risk per trade, percent"),
    account_size: float = Query(100_000.0, ge=100, le=1_000_000_000, description="Account equity for sizing"),
    user: User = Depends(get_current_user),
):
    """Structure-based levels + a risk-defined trade plan + session activity.

    Deterministic, from OHLCV only: no prediction, no promised win rate. The UI
    shows exact support/resistance, entry, stop, TP1/TP2, R:R, pip distances,
    position size and the most historically active hours/days.
    """
    from app.services import trade_plan

    try:
        return await trade_plan.analyze(symbol, interval, risk_pct, account_size)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart plan error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Trade plan service unavailable")


@router.get("/plan/multi")
async def chart_plan_multi(
    symbol: str = Query(..., min_length=1, max_length=32, description="Ticker, e.g. AAPL, BTC/USDT, EURUSD"),
    intervals: str = Query("15m,1h,4h,1d", max_length=64, description="Comma-separated timeframes"),
    risk_pct: float = Query(1.0, gt=0, le=10),
    account_size: float = Query(100_000.0, ge=100, le=1_000_000_000),
    user: User = Depends(get_current_user),
):
    """Per-timeframe structure plans (1m…1M) plus a confluence BUY/SELL/HOLD vote."""
    from app.services import trade_plan

    wanted = [part.strip() for part in intervals.split(",") if part.strip()]
    try:
        return await trade_plan.analyze_multi(symbol, wanted, risk_pct, account_size)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart multi-plan error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Multi-timeframe plan unavailable")


@router.get("/screener")
async def chart_screener(
    category: str = Query("stocks", max_length=24),
    limit: int = Query(40, ge=1, le=chart_data.MAX_SCREENER_SYMBOLS),
    user: User = Depends(get_current_user),
):
    try:
        return await chart_data.get_screener(category, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart screener error: %s", mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Screener service unavailable")


@router.get("/live/status")
async def chart_live_status(user: User = Depends(get_current_user)):
    """Secret-free status of the real-time tick feeds."""
    return live_feed.status()


@router.get("/tape/status")
async def chart_tape_status(user: User = Depends(get_current_user)):
    """Secret-free status of the keyless Swissquote + CNBC + gold-api tape."""
    from app.services import realtime_tape

    return realtime_tape.status()


@router.get("/edge")
async def chart_edge(
    symbol: str = Query(..., min_length=1, max_length=32, description="Ticker, e.g. XAUUSD, EURUSD, AAPL"),
    interval: str = Query("1h", max_length=8, description="1m, 5m, 15m, 30m, 45m, 1h, 4h, 1d, 1w, 1M"),
    horizon: int = Query(5, ge=1, le=30, description="Forward bars used for the historical hit-rate check"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """High-conviction multi-timeframe filter + honest historical hit rate.

    Strict confluence (ensemble direction, confidence, higher-timeframe trend,
    RSI continuation zone, ADX trend strength) plus a no-look-ahead evaluation
    of how that exact rule performed on the loaded series. It reports measured
    historical frequency, never a guaranteed accuracy claim. Context overlays
    (news sentiment, macro tape, Forex Factory calendar) are informational and
    excluded from the historical calculation. Passed directional signals are
    recorded once per bar and graded live after ``horizon`` bars.
    """
    from app.services import edge_engine, edge_tracking

    try:
        result = await edge_engine.analyze(symbol, interval, horizon=horizon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("chart edge error for %s: %s", symbol, mask_secret(str(exc)))
        raise HTTPException(status_code=502, detail="Edge analysis unavailable")

    # Live prediction track record (best effort — never breaks the analysis).
    try:
        uid = str(user.id)
        sym = str(result.get("symbol") or symbol).upper()
        await edge_tracking.evaluate_open_signals(db, uid, symbol=sym, interval=interval)
        await edge_tracking.record_signal(db, uid, result)
        result["track_record"] = await edge_tracking.summary(db, uid, symbol=sym, interval=interval)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("edge tracking failed for %s: %s", symbol, mask_secret(str(exc)))
        try:
            await db.rollback()
        except Exception:
            pass
        result["track_record"] = None
    return result


@router.get("/edge/track-record")
async def chart_edge_track_record(
    symbol: Optional[str] = Query(None, max_length=32),
    interval: Optional[str] = Query(None, max_length=8),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Live realised hit-rate summary of passed high-conviction AI Edge signals."""
    from app.services import edge_tracking

    clean_symbol = None
    if symbol and symbol.strip():
        try:
            clean_symbol = chart_data.validate_symbol(symbol)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid symbol")
    clean_interval = interval.strip() if interval and interval.strip() else None
    uid = str(user.id)
    await edge_tracking.evaluate_open_signals(
        db, uid, symbol=clean_symbol, interval=clean_interval
    )
    return await edge_tracking.summary(
        db, uid, symbol=clean_symbol, interval=clean_interval
    )
