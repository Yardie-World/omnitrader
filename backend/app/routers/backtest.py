import json
import math
from typing import Any, Dict, List, Optional

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.backtest import Backtest
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.backtest_engine import STRATEGY_CATALOG, run_backtest, walk_forward
from app.services.market_data import MarketDataService
from app.workers.tasks import enqueue_backtest

router = APIRouter()

# Bound persisted capital and strategy params so a request cannot store
# absurd values or a huge JSON blob that later breaks the worker (CWE-20/770).
MAX_INITIAL_CAPITAL = 1_000_000_000_000.0
MAX_PARAMS_BYTES = 8 * 1024
MAX_PARAMS_KEYS = 64
MAX_PARAMS_DEPTH = 4


def _validate_params(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not params:
        return {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMS_KEYS:
        raise HTTPException(400, f"params must be an object with at most {MAX_PARAMS_KEYS} keys")

    def _depth(value: Any, level: int) -> None:
        if level > MAX_PARAMS_DEPTH:
            raise HTTPException(400, "params is nested too deeply")
        if isinstance(value, dict):
            for k, v in value.items():
                if not isinstance(k, str) or len(k) > 64:
                    raise HTTPException(400, "params keys must be short strings")
                _depth(v, level + 1)
        elif isinstance(value, list):
            if len(value) > 100:
                raise HTTPException(400, "params list is too long")
            for item in value:
                _depth(item, level + 1)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise HTTPException(400, "params must not contain NaN or Infinity")

    _depth(params, 0)
    try:
        encoded = json.dumps(params, allow_nan=False)
    except (TypeError, ValueError):
        raise HTTPException(400, "params must be JSON-serialisable")
    if len(encoded.encode("utf-8")) > MAX_PARAMS_BYTES:
        raise HTTPException(400, f"params is too large (max {MAX_PARAMS_BYTES // 1024} KB)")
    return params


class BacktestRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(..., min_length=1, max_length=128)
    engine: str = Field(default="builtin", min_length=1, max_length=32)
    strategy: str = Field(default="ensemble", min_length=1, max_length=32)
    start_date: str = Field(..., min_length=1, max_length=10)
    end_date: str = Field(..., min_length=1, max_length=10)
    initial_capital: float = Field(default=100_000.0, gt=0, le=MAX_INITIAL_CAPITAL)
    assets: List[str] = Field(default_factory=lambda: ["AAPL"], min_length=1, max_length=20)
    params: Optional[dict] = Field(default_factory=dict)


class WalkForwardRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    symbol: str = Field(default="AAPL", min_length=1, max_length=32)
    strategy: str = Field(default="ensemble", min_length=1, max_length=32)
    start_date: str = Field(default="2018-01-01", min_length=1, max_length=10)
    end_date: Optional[str] = Field(default=None, max_length=10)
    n_splits: int = Field(default=5, ge=2, le=20)
    initial_capital: float = Field(default=100_000.0, gt=0, le=MAX_INITIAL_CAPITAL)
    params: Optional[dict] = Field(default_factory=dict)


def _validate_date(value: str, field: str = "date") -> None:
    from datetime import datetime

    try:
        datetime.strptime(value, "%Y-%m-%d")
    except (ValueError, TypeError):
        raise HTTPException(400, f"Invalid {field}: expected YYYY-MM-DD")


def _validate_dates(start: str, end: Optional[str]) -> None:
    _validate_date(start, "start_date")
    if end:
        _validate_date(end, "end_date")


def _serialize(bt: Backtest) -> dict:
    return {
        "id": str(bt.id),
        "name": bt.name,
        "engine": bt.engine,
        "strategy": bt.strategy,
        "start_date": bt.start_date,
        "end_date": bt.end_date,
        "initial_capital": bt.initial_capital,
        "assets": bt.assets or [],
        "status": bt.status,
        "result": bt.result,
        "created_at": bt.created_at.isoformat() if bt.created_at else None,
        "completed_at": bt.completed_at.isoformat() if bt.completed_at else None,
    }


@router.get("/strategies")
async def strategies(user: User = Depends(get_current_user)):
    return [{"id": k, "label": v} for k, v in STRATEGY_CATALOG.items()]


@router.get("")
async def list_backtests(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Backtest).where(Backtest.user_id == user.id).order_by(Backtest.created_at.desc()).limit(50))
    return [_serialize(b) for b in result.scalars().all()]


@router.post("/run")
async def run_backtest_endpoint(req: BacktestRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if req.strategy not in STRATEGY_CATALOG:
        raise HTTPException(400, f"Unknown strategy: {req.strategy}")
    if not req.assets:
        raise HTTPException(400, "At least one asset is required")
    _validate_dates(req.start_date, req.end_date)
    try:
        assets = [MarketDataService.validate_symbol(a) for a in req.assets]
    except ValueError:
        raise HTTPException(400, "Invalid asset symbol")
    params = _validate_params(req.params)

    bt = Backtest(
        user_id=user.id,
        name=req.name,
        engine=req.engine,
        strategy=req.strategy,
        start_date=req.start_date,
        end_date=req.end_date,
        initial_capital=req.initial_capital,
        assets=assets,
        params=params,
        status="queued",
    )
    db.add(bt)
    await db.commit()
    await db.refresh(bt)

    task_id = enqueue_backtest(str(bt.id))
    bt.status = "running"
    await db.commit()
    return {"task_id": task_id, "backtest_id": str(bt.id), "status": "running"}


@router.get("/result/{backtest_id}")
async def get_backtest_result(backtest_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Backtest).where(Backtest.id == backtest_id, Backtest.user_id == user.id))
    bt = result.scalar_one_or_none()
    if not bt:
        raise HTTPException(404, "Backtest not found")
    return _serialize(bt)


@router.post("/walk-forward")
async def walk_forward_endpoint(req: WalkForwardRequest, user: User = Depends(get_current_user)):
    """Synchronous, out-of-sample walk-forward evaluation (real metrics)."""
    from datetime import date

    end = req.end_date or date.today().isoformat()
    _validate_dates(req.start_date, end)
    if req.strategy not in STRATEGY_CATALOG:
        raise HTTPException(400, f"Unknown strategy: {req.strategy}")
    try:
        symbol = MarketDataService.validate_symbol(req.symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")
    params = _validate_params(req.params)
    market = MarketDataService()
    df = await market.get_history_df(symbol, req.start_date, end, "1d")
    if df is None or len(df) < 250:
        raise HTTPException(400, "Not enough history for walk-forward (need >= 250 bars)")
    # Walk-forward runs many vectorized backtests (splits x threshold grid);
    # offload so a long evaluation cannot stall the event loop (CWE-407).
    return await asyncio.to_thread(
        walk_forward,
        df,
        strategy=req.strategy,
        params=params,
        n_splits=req.n_splits,
        initial_capital=req.initial_capital,
    )


@router.get("/quick")
async def quick_backtest(
    symbol: str = Query("AAPL", max_length=32),
    strategy: str = Query("hybrid", max_length=32),
    start_date: str = Query("2018-01-01", max_length=10),
    end_date: Optional[str] = Query(None, max_length=10),
    user: User = Depends(get_current_user),
):
    """Inline, single-asset backtest — used by the demo and UI quick view."""
    from datetime import date

    end = end_date or date.today().isoformat()
    _validate_dates(start_date, end)
    if strategy not in STRATEGY_CATALOG:
        raise HTTPException(400, f"Unknown strategy: {strategy}")
    try:
        symbol = MarketDataService.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")
    market = MarketDataService()
    df = await market.get_history_df(symbol, start_date, end, "1d")
    if df is None or len(df) < 60:
        raise HTTPException(400, "Not enough history")
    res = await asyncio.to_thread(run_backtest, df, strategy=strategy)
    res["source"] = "quick"
    return res


class FactorRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    symbol: str = Field(default="AAPL", min_length=1, max_length=32)
    start_date: str = Field(default="2021-01-01", min_length=10, max_length=10)
    end_date: Optional[str] = Field(default=None, max_length=10)
    model: str = Field(default="LGBModel", min_length=1, max_length=32)


_FACTOR_MODELS = {"LGBModel", "XGBModel", "ensemble", "ma_cross", "momentum", "mean_reversion", "breakout"}


@router.post("/factor")
async def factor_research(req: FactorRequest, user: User = Depends(get_current_user)):
    """Factor-model backtest plus factor IC evaluation (built-in factor engine)."""
    from datetime import date

    from app.services.qlib_engine import QlibEngine

    end = req.end_date or date.today().isoformat()
    _validate_dates(req.start_date, end)
    if req.model not in _FACTOR_MODELS:
        raise HTTPException(400, f"Unknown model: {req.model}")
    try:
        symbol = MarketDataService.validate_symbol(req.symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")
    engine = QlibEngine()
    try:
        backtest = await engine.run_backtest(
            symbol=symbol, start_date=req.start_date, end_date=end, model=req.model, mode="single"
        )
        factors = await engine.alpha_discovery(symbol=symbol, start=req.start_date, end=end)
    except Exception as exc:
        from app.utils.security import mask_secret

        raise HTTPException(400, f"Factor research failed: {mask_secret(str(exc))[:160]}")
    if not factors:
        raise HTTPException(400, "Not enough history for factor evaluation.")
    return {
        "symbol": symbol,
        "start_date": req.start_date,
        "end_date": end,
        "model": req.model,
        "backtest": backtest,
        "factors": factors,
        "method": "Vectorized backtest and 5-day forward-return information coefficient per factor (built-in factor engine).",
    }


@router.get("/precision")
async def precision_report(
    symbol: str = Query("BTC/USDT", max_length=32),
    horizon: int = Query(5, ge=1, le=30),
    n_splits: int = Query(6, ge=2, le=12),
    user: User = Depends(get_current_user),
):
    """Out-of-sample precision of the ML meta-model by confidence bucket."""
    from app.services import ml_model

    try:
        symbol = MarketDataService.validate_symbol(symbol)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")
    market = MarketDataService()
    df = await market.get_history_df(symbol, "2014-01-01", "2026-01-01", "1d")
    if df is None or len(df) < 250:
        raise HTTPException(400, "Not enough history")
    summary = await asyncio.to_thread(ml_model.evaluate, df, horizon=horizon, n_splits=n_splits)
    buckets = await asyncio.to_thread(ml_model.precision_by_confidence, df, horizon=horizon, n_splits=n_splits)
    return {
        "symbol": symbol.upper(),
        "horizon": horizon,
        "summary": summary,
        "buckets": buckets,
    }
