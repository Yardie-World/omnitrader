from datetime import date, timedelta

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.agent import Agent
from app.models.backtest import Backtest
from app.models.position import Position
from app.models.trade import Trade
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.market_data import MarketDataService

router = APIRouter()


@router.get("/metrics")
async def get_dashboard_metrics(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))  # noqa: E712
    positions = result.scalars().all()
    total_value = sum(p.quantity * (p.current_price or p.entry_price) for p in positions)
    total_pnl = sum(p.unrealized_pnl or 0.0 for p in positions)
    cost_basis = total_value - total_pnl
    pnl_pct = (total_pnl / cost_basis * 100) if cost_basis > 0 else 0.0

    total_trades = (await db.execute(select(func.count(Trade.id)).where(Trade.user_id == user.id))).scalar() or 0
    active_agents = len(
        (await db.execute(select(Agent).where(Agent.user_id == user.id, Agent.status.in_(["paper", "live"])))).scalars().all()
    )
    backtest_count = (await db.execute(select(func.count(Backtest.id)).where(Backtest.user_id == user.id))).scalar() or 0

    # SPY closes are market context for the value/P&L cards only. Trade and
    # agent counts have no time series, so they get no sparkline rather than a
    # misleading copy of the SPY curve. The live sparkline series is fetched
    # by the client from /api/chart/ohlcv (the same cached SPY feed that powers
    # the Market Overview chart) so this endpoint never waits on an upstream
    # market-data cold fetch: `market_spark` marks which cards may show it.
    return [
        {
            "title": "Total Value",
            "value": f"${total_value:,.2f}",
            "sub": f"{len(positions)} open positions",
            "change": f"{pnl_pct:+.2f}%",
            "changeType": "up" if pnl_pct >= 0 else "down",
            "spark": None,
            "spark_label": None,
            "market_spark": True,
        },
        {
            "title": "Total P&L",
            "value": f"${total_pnl:+,.2f}",
            "sub": "Unrealized",
            "changeType": "up" if total_pnl >= 0 else "down",
            "spark": None,
            "spark_label": None,
            "market_spark": True,
        },
        {
            "title": "Total Trades",
            "value": str(total_trades),
            "sub": f"{backtest_count} backtests",
            "spark": None,
            "spark_label": None,
            "market_spark": False,
        },
        {
            "title": "Active Agents",
            "value": str(active_agents),
            "sub": "AI agents running",
            "spark": None,
            "spark_label": None,
            "market_spark": False,
        },
    ]


@router.get("/equity-curve")
async def equity_curve(
    symbol: str = Query("SPY", min_length=1, max_length=32),
    strategy: str = Query("hybrid", min_length=1, max_length=32),
    user: User = Depends(get_current_user),
):
    from app.services.backtest_engine import STRATEGY_CATALOG, run_backtest

    try:
        symbol = MarketDataService.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid symbol")
    if strategy not in STRATEGY_CATALOG:
        raise HTTPException(status_code=400, detail=f"Unknown strategy: {strategy}")
    market = MarketDataService()
    end = date.today()
    start = end - timedelta(days=5 * 365)
    df = await market.get_history_df(symbol, start.isoformat(), end.isoformat(), "1d")
    res = await asyncio.to_thread(run_backtest, df, strategy=strategy, include_curve=True)
    return {"symbol": symbol, "strategy": strategy, **res}
