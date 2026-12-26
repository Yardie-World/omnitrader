import asyncio
from datetime import datetime
from typing import List, Literal, Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.position import Position
from app.models.trade import Trade
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.portfolio_optimizer import PortfolioOptimizer
from app.services.quantstats_analytics import QuantStatsAnalytics
from app.services.risk_manager import RiskManager
from app.services.safety import guard

router = APIRouter()
settings = get_settings()


class PositionCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    asset: str = Field(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")
    asset_class: Literal["stock", "crypto", "forex", "commodity", "prediction"] = "stock"
    side: Literal["long", "short"] = "long"
    quantity: float = Field(..., gt=0)
    entry_price: float = Field(..., gt=0)
    stop_loss: Optional[float] = Field(default=None, gt=0)
    take_profit: Optional[float] = Field(default=None, gt=0)
    leverage: float = Field(default=1.0, gt=0)
    exchange: Optional[str] = Field(default=None, max_length=64)


class OptimizationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    method: str = Field(default="mean_variance", min_length=1, max_length=32)
    assets: List[str] = Field(default_factory=lambda: ["AAPL", "MSFT", "GOOGL"], min_length=1, max_length=20)
    start_date: str = Field(default="2021-01-01", min_length=1, max_length=10)
    end_date: Optional[str] = Field(default=None, max_length=10)
    risk_free_rate: float = 0.02


def _serialize_position(p: Position) -> dict:
    price = p.current_price or p.entry_price
    if p.entry_price:
        # Short positions gain when price falls, so the sign must be inverted.
        direction = 1.0 if (p.side or "long") == "long" else -1.0
        pnl_pct = round(direction * (price / p.entry_price - 1) * 100, 3)
    else:
        pnl_pct = 0.0
    return {
        "id": str(p.id),
        "asset": p.asset,
        "asset_class": p.asset_class,
        "side": p.side,
        "quantity": p.quantity,
        "entry_price": p.entry_price,
        "current_price": price,
        "value": round(p.quantity * price, 2),
        "unrealized_pnl": p.unrealized_pnl,
        "pnl_pct": pnl_pct,
        "leverage": p.leverage,
        "is_open": p.is_open,
        "opened_at": p.opened_at.isoformat() if p.opened_at else None,
    }


@router.get("/positions")
async def get_positions(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))  # noqa: E712
    return [_serialize_position(p) for p in result.scalars().all()]


@router.post("/positions")
async def create_position(
    req: PositionCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    positions = (await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))).scalars().all()  # noqa: E712
    snapshot = [
        {
            "symbol": p.asset,
            "quantity": p.quantity if p.side == "long" else -p.quantity,
            "market_value": p.quantity * (p.current_price or p.entry_price),
            "value": p.quantity * (p.current_price or p.entry_price),
            "unrealized_pnl": p.unrealized_pnl or 0.0,
            "asset_class": p.asset_class,
        }
        for p in positions
    ]
    asset_class_value = getattr(req.asset_class, "value", str(req.asset_class))
    side_value = getattr(req.side, "value", str(req.side))
    # Route through the same safety guard as real orders (kill switch, caps,
    # circuit breakers, shorting lock) — no bypass via the portfolio endpoint.
    decision = await guard.preflight(
        db,
        user_id=user.id,
        broker_name="paper",
        symbol=req.asset,
        side="buy" if side_value == "long" else "sell",
        quantity=req.quantity,
        order_type="limit",
        limit_price=req.entry_price,
        asset_class=asset_class_value,
        leverage=req.leverage,
        account_equity=settings.DEFAULT_ACCOUNT_SIZE,
        positions=snapshot,
        confirm=True,
    )
    if not decision.approved:
        raise HTTPException(status_code=400, detail=decision.reason)

    position = Position(
        user_id=user.id,
        asset=req.asset.upper(),
        asset_class=req.asset_class,
        side=req.side,
        quantity=req.quantity,
        entry_price=req.entry_price,
        current_price=req.entry_price,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
        leverage=req.leverage,
        exchange=req.exchange,
        is_open=True,
    )
    db.add(position)
    await db.flush()
    db.add(
        Trade(
            user_id=user.id,
            position_id=position.id,
            asset=position.asset,
            side="buy" if req.side == "long" else "sell",
            quantity=req.quantity,
            price=req.entry_price,
        )
    )
    await db.commit()
    await db.refresh(position)
    return {"status": "created", "position": _serialize_position(position), "risk": decision.metrics}


@router.post("/positions/{position_id}/close")
async def close_position(position_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Position).where(Position.id == position_id, Position.user_id == user.id))
    position = result.scalar_one_or_none()
    if not position:
        raise HTTPException(404, "Position not found")
    if not position.is_open:
        raise HTTPException(400, "Position already closed")

    from app.services.market_data import MarketDataService

    quote = await MarketDataService().get_quote(position.asset)
    price = (quote or {}).get("price") or position.current_price or position.entry_price
    direction = 1 if position.side == "long" else -1
    pnl = (price - position.entry_price) * position.quantity * direction
    position.is_open = False
    position.closed_at = datetime.utcnow()
    position.realized_pnl = pnl
    position.current_price = price
    db.add(
        Trade(
            user_id=user.id,
            position_id=position.id,
            asset=position.asset,
            side="sell" if position.side == "long" else "buy",
            quantity=position.quantity,
            price=price,
            pnl=pnl,
        )
    )
    await db.commit()
    return {"status": "closed", "pnl": round(pnl, 2)}


@router.get("/trades")
async def get_trades(limit: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Trade).where(Trade.user_id == user.id).order_by(Trade.executed_at.desc()).limit(limit)
    )
    return [
        {
            "id": str(t.id),
            "position_id": str(t.position_id),
            "asset": t.asset,
            "side": t.side,
            "quantity": t.quantity,
            "price": t.price,
            "fee": t.fee,
            "pnl": t.pnl,
            "exchange": t.exchange,
            "executed_at": t.executed_at.isoformat() if t.executed_at else None,
        }
        for t in result.scalars().all()
    ]


@router.get("/risk-analytics")
async def risk_analytics(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from datetime import date, timedelta

    from app.services.market_data import MarketDataService
    from app.services.risk_advanced import concentration, portfolio_risk

    positions = (await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))).scalars().all()  # noqa: E712
    if not positions:
        return {"assets": [], "message": "no open positions"}

    end = date.today()
    start = end - timedelta(days=3 * 365)
    market = MarketDataService()
    prices = {}
    for p in positions:
        df = await market.get_history_df(p.asset, start.isoformat(), end.isoformat(), "1d")
        if df is not None and not df.empty:
            prices[p.asset] = df["close"]
    if not prices:
        raise HTTPException(400, "No price data for open positions")

    price_df = pd.DataFrame(prices).ffill().dropna(how="all")
    returns = price_df.pct_change().dropna(how="all").fillna(0.0)
    weights = {p.asset: p.quantity * (p.current_price or p.entry_price) for p in positions if p.asset in prices}
    report = portfolio_risk(returns, weights)
    report["concentration_hhi"] = round(concentration(list(weights.values())), 4)
    return report


@router.get("/analytics")
async def get_portfolio_analytics(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    positions = (await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))).scalars().all()  # noqa: E712
    total_value = sum(p.quantity * (p.current_price or p.entry_price) for p in positions)
    total_pnl = sum(p.unrealized_pnl or 0.0 for p in positions)
    cost_basis = total_value - total_pnl
    pnl_pct = (total_pnl / cost_basis * 100) if cost_basis > 0 else 0.0

    trades_count = (await db.execute(select(func.count()).select_from(Trade).where(Trade.user_id == user.id))).scalar() or 0
    trades = (await db.execute(select(Trade).where(Trade.user_id == user.id).order_by(Trade.executed_at))).scalars().all()

    stats: dict = {}
    if trades:
        df = pd.DataFrame([{"date": t.executed_at, "pnl": t.pnl or 0.0} for t in trades if t.executed_at]).set_index("date").sort_index()
        if not df.empty:
            base = float(cost_basis) if cost_basis > 0 else 100_000.0
            returns = (df["pnl"] / base).replace([float("inf"), float("-inf")], 0.0).fillna(0.0)
            stats = await asyncio.to_thread(QuantStatsAnalytics().analyze_returns, returns)

    return {
        "total_value": round(total_value, 2),
        "total_pnl": round(total_pnl, 2),
        "pnl_pct": round(pnl_pct, 3),
        "positions": len(positions),
        "trades": trades_count,
        "sharpe": stats.get("sharpe"),
        "sortino": stats.get("sortino"),
        "max_drawdown": stats.get("max_drawdown_pct"),
        "win_rate": stats.get("win_rate"),
        "cagr": stats.get("cagr_pct"),
        "volatility": stats.get("volatility_pct"),
    }


@router.get("/risk")
async def get_risk(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    positions = (await db.execute(select(Position).where(Position.user_id == user.id, Position.is_open == True))).scalars().all()  # noqa: E712
    snapshot = [
        {"asset": p.asset, "asset_class": p.asset_class, "value": p.quantity * (p.current_price or p.entry_price), "unrealized_pnl": p.unrealized_pnl or 0.0}
        for p in positions
    ]
    rm = RiskManager(user=user, open_positions=snapshot)
    by_class: dict = {}
    for p in snapshot:
        by_class[p["asset_class"]] = by_class.get(p["asset_class"], 0.0) + abs(p["value"])
    return {
        "daily_pnl": rm.daily_pnl(),
        "daily_loss_limit": rm.daily_loss_limit,
        "kill_switch": rm.kill_switch_triggered(),
        "max_position_pct": rm.max_position_pct,
        "max_sector_pct": rm.max_sector_pct,
        "exposure_by_class": by_class,
    }


@router.post("/optimize")
async def optimize_portfolio(req: OptimizationRequest, user: User = Depends(get_current_user)):
    from datetime import date

    from app.services.market_data import MarketDataService

    end = req.end_date or date.today().isoformat()
    try:
        assets = [MarketDataService.validate_symbol(a) for a in req.assets]
    except ValueError:
        raise HTTPException(400, "Invalid asset symbol")
    market = MarketDataService()
    prices = {}
    for asset in assets:
        try:
            df = await market.get_history_df(asset, req.start_date, end, "1d")
        except ValueError:
            raise HTTPException(400, f"Invalid asset: {asset}")
        if df is not None and not df.empty:
            prices[asset] = df["close"]
    if not prices:
        raise HTTPException(status_code=400, detail="No price data available")

    price_df = pd.DataFrame(prices).dropna(how="all").ffill().dropna()
    if price_df.empty or price_df.shape[1] == 0:
        raise HTTPException(status_code=400, detail="Insufficient price data")

    optimizer = PortfolioOptimizer()
    # Optimizers run iterative numpy/pandas work; offload so a large universe
    # cannot block the event loop for every other request.
    if req.method == "mean_variance":
        return await asyncio.to_thread(optimizer.mean_variance, price_df, risk_free_rate=req.risk_free_rate)
    if req.method == "hrp":
        return await asyncio.to_thread(optimizer.hierarchical_risk_parity, price_df)
    if req.method == "risk_parity":
        return await asyncio.to_thread(optimizer.risk_parity, price_df)
    raise HTTPException(status_code=400, detail=f"Unsupported method: {req.method}")
