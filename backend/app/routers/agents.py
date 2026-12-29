import json
import logging
from collections import deque
from typing import Optional

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.agent import Agent
from app.models.signal import Signal
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.agent_registry import AgentRegistry
from app.utils.security import mask_secret
from app.workers.tasks import enqueue_agent_start, enqueue_agent_stop

router = APIRouter()
logger = logging.getLogger(__name__)

MAX_AGENT_CONFIG_BYTES = 32 * 1024


class AgentCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    agent_type: str = Field(..., min_length=1, max_length=32)
    config: dict = Field(default_factory=dict)
    auto_start: bool = False


class AgentUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    config: Optional[dict] = None


class SignalRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)


class ScanRequest(BaseModel):
    categories: list[str] = Field(default_factory=list, max_length=16)
    symbols: list[str] = Field(default_factory=list, max_length=48)
    limit: int = Field(default=24, ge=1, le=48)
    include_prediction_markets: bool = True
    ai_review: bool = False


async def _llm_review(db: AsyncSession, user: User, symbol: str, signal: dict, config: dict) -> dict:
    """Ask a configured provider to review a signal. Never raises."""
    from app.services.llm_providers import private_endpoint_override, resolve_client, safe_error
    from app.services.provider_secrets import SecretDecryptError

    try:
        client, source = await resolve_client(
            db,
            user.id,
            config.get("llm_provider"),
            allow_private=private_endpoint_override(user),
        )
    except SecretDecryptError:
        return {"skipped": "stored provider credential cannot be decrypted; re-enter the API key"}
    except LookupError as exc:
        return {"skipped": f"provider unavailable: {mask_secret(str(exc))[:160]}"}
    if not client.available:
        return {"skipped": "no API key configured for the selected provider"}
    if config.get("model"):
        client.model = str(config["model"])

    try:
        out = await client.analyze_symbol(symbol, signal)
    except Exception as exc:
        return {"error": safe_error(exc, client.api_key)}
    return {
        "provider": out.get("provider"),
        "model": out.get("model"),
        "source": source,
        "decision": out.get("parsed"),
    }


def _serialize(a: Agent) -> dict:
    return {
        "id": str(a.id),
        "name": a.name,
        "type": a.agent_type,
        "status": a.status,
        "config": a.config or {},
        "performance": a.performance or {},
        "last_signal": a.last_signal,
        "last_run": a.last_run.isoformat() if a.last_run else None,
        "total_trades": a.total_trades or 0,
        "win_rate": a.win_rate,
        "sharpe": a.sharpe,
        "max_drawdown": a.max_drawdown,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
    }


@router.get("/types")
async def agent_types(user: User = Depends(get_current_user)):
    return AgentRegistry.describe()


@router.get("/scan-universe")
async def scan_universe_catalog(user: User = Depends(get_current_user)):
    """Categories and sample symbols available to the all-market scanner."""
    from app.services import market_scanner

    return market_scanner.scan_universe()


@router.get("")
async def list_agents(
    status: Optional[str] = Query(None),
    agent_type: Optional[str] = Query(None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(Agent).where(Agent.user_id == user.id)
    if status:
        query = query.where(Agent.status == status)
    if agent_type:
        query = query.where(Agent.agent_type == agent_type)
    result = await db.execute(query.order_by(Agent.created_at.desc()))
    return [_serialize(a) for a in result.scalars().all()]


@router.post("/create")
async def create_agent(req: AgentCreateRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if req.agent_type not in AgentRegistry.get_available_types():
        raise HTTPException(400, f"Unsupported agent type: {req.agent_type}")
    if len(json.dumps(req.config, default=str).encode("utf-8")) > MAX_AGENT_CONFIG_BYTES:
        raise HTTPException(400, "Agent config is too large (max 32 KB)")

    agent = Agent(user_id=user.id, name=req.name, agent_type=req.agent_type, config=req.config, status="idle")
    db.add(agent)
    await db.commit()
    await db.refresh(agent)

    if req.auto_start:
        enqueue_agent_start(str(agent.id))
        await db.execute(update(Agent).where(Agent.id == agent.id).values(status="starting"))
        await db.commit()
        await db.refresh(agent)

    return _serialize(agent)


@router.patch("/{agent_id}")
async def update_agent(
    agent_id: str,
    req: AgentUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    updates: dict = {}
    if req.name is not None:
        name = req.name.strip()
        if not name:
            raise HTTPException(400, "Agent name cannot be blank")
        updates["name"] = name
    if req.config is not None:
        if len(json.dumps(req.config, default=str).encode("utf-8")) > MAX_AGENT_CONFIG_BYTES:
            raise HTTPException(400, "Agent config is too large (max 32 KB)")
        updates["config"] = req.config

    if updates:
        await db.execute(update(Agent).where(Agent.id == agent.id).values(**updates))
        await db.commit()
        await db.refresh(agent)
    return _serialize(agent)


@router.post("/{agent_id}/start")
async def start_agent(agent_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent.status in ("live", "paper", "starting", "stopping"):
        raise HTTPException(400, f"Agent is already {agent.status}")

    task_id = enqueue_agent_start(str(agent.id))
    await db.execute(update(Agent).where(Agent.id == agent_id).values(status="starting"))
    await db.commit()
    return {"message": f"Agent {agent.name} starting", "task_id": task_id, "agent_id": str(agent.id)}


@router.post("/{agent_id}/stop")
async def stop_agent(agent_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    task_id = enqueue_agent_stop(str(agent.id))
    await db.execute(update(Agent).where(Agent.id == agent_id).values(status="stopping"))
    await db.commit()
    return {"message": f"Agent {agent.name} stopping", "task_id": task_id, "agent_id": str(agent.id)}


@router.post("/{agent_id}/signal")
async def get_agent_signal(
    agent_id: str,
    req: SignalRequest | None = None,
    symbol: Optional[str] = Query(None, max_length=32),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    sym = (req.symbol if req else None) or symbol
    if not sym:
        raise HTTPException(422, "symbol is required")
    try:
        from app.services.market_data import MarketDataService

        sym = MarketDataService.validate_symbol(sym)
    except ValueError:
        raise HTTPException(400, "Invalid symbol")

    service = AgentRegistry.get_service(agent.agent_type)
    if not service:
        raise HTTPException(500, "Agent service not available")

    try:
        signal = await service.get_signal(sym, agent.config or {})
    except Exception as exc:
        # Do not leak internal error text (URLs/credentials) to the client.
        logger.warning("agent signal failed for %s/%s: %s", agent.agent_type, sym, mask_secret(str(exc)))
        raise HTTPException(500, "Failed to get signal")

    # Optional LLM review. Off by default; enabled per agent
    # (config.use_llm = true) and can target any saved provider by slug.
    config = agent.config or {}
    if config.get("use_llm"):
        signal["llm_review"] = await _llm_review(db, user, sym, signal, config)

    await db.execute(update(Agent).where(Agent.id == agent_id).values(last_signal=signal))
    db.add(
        Signal(
            user_id=user.id,
            agent_id=agent.id,
            symbol=sym.upper(),
            asset_class=signal.get("asset_class", "stock"),
            action=signal.get("action", "HOLD"),
            confidence=float(signal.get("confidence") or 0.0),
            score=float(signal.get("score") or 0.0),
            price=float(signal.get("price") or 0.0),
            components=signal.get("components") or {},
            source=signal.get("source", agent.agent_type),
        )
    )
    await db.commit()
    return {"agent_id": str(agent.id), "agent_name": agent.name, "symbol": sym.upper(), "signal": signal}


@router.post("/{agent_id}/scan")
async def scan_agent_markets(
    agent_id: str,
    req: ScanRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Scan stocks, ETFs, crypto, forex, indices, commodities and prediction
    markets with this agent's signal engine. Read-only (no orders placed)."""
    from app.services import market_scanner

    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    body = req or ScanRequest()
    try:
        categories = market_scanner.normalize_categories(body.categories)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    service = AgentRegistry.get_service(agent.agent_type)
    if not service:
        raise HTTPException(500, "Agent service not available")

    config = agent.config if isinstance(agent.config, dict) else {}

    async def _analyze(symbol: str, _category: str) -> dict:
        return await service.get_signal(symbol, config)

    try:
        result = await market_scanner.scan_markets(
            categories=categories,
            symbols=body.symbols,
            limit=body.limit,
            include_prediction_markets=body.include_prediction_markets,
            analyze=_analyze,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    if body.ai_review:
        reviewed = 0
        for row in result.get("top_signals", []):
            if reviewed >= 3:
                break
            if not isinstance(row.get("signal"), dict):
                continue
            row["llm_review"] = await _llm_review(
                db, user, str(row.get("market_id") or row["symbol"]), row["signal"], config
            )
            reviewed += 1
        result["ai_reviewed"] = reviewed

    result.update({"agent_id": str(agent.id), "agent_name": agent.name})
    return result


@router.get("/{agent_id}/logs")
async def get_agent_logs(
    agent_id: str,
    lines: int = Query(100, ge=1, le=2000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.config import DATA_DIR

    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    row = result.scalar_one_or_none()
    if not row:
        raise HTTPException(404, "Agent not found")
    # Use the verified DB identifier (never the raw path parameter) and strip
    # path separators so a crafted id can never escape DATA_DIR/logs.
    safe_id = str(row.id).replace("/", "_").replace("\\", "_").replace("..", "_")
    path = DATA_DIR / "logs" / f"agent_{safe_id}.log"
    if not path.exists():
        return {"agent_id": agent_id, "lines": []}
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        content = list(deque(fh, maxlen=lines))
    return {"agent_id": agent_id, "lines": [line.rstrip("\n") for line in content]}


def _first_config_symbol(value: object) -> Optional[str]:
    """Extract the first usable symbol from a config value (str/list/dict)."""
    if isinstance(value, str):
        for part in value.split(","):
            candidate = part.strip()
            if candidate:
                return candidate
        return None
    if isinstance(value, dict):
        for key in ("symbol", "ticker", "symbols", "tickers", "asset", "pair"):
            if key in value:
                found = _first_config_symbol(value[key])
                if found:
                    return found
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _first_config_symbol(item)
            if found:
                return found
    return None


def _agent_symbol(config: object) -> str:
    """Resolve an agent's primary symbol; default to AAPL only when absent."""
    if isinstance(config, dict):
        for key in ("symbol", "tickers"):
            found = _first_config_symbol(config.get(key))
            if found:
                return found
    return "AAPL"


@router.get("/{agent_id}/performance")
async def get_agent_performance(agent_id: str, period: str = "30d", user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    from datetime import date, timedelta

    from app.services.backtest_engine import run_backtest
    from app.services.market_data import MarketDataService

    config = agent.config if isinstance(agent.config, dict) else {}
    try:
        sym = MarketDataService.validate_symbol(_agent_symbol(config))
    except ValueError:
        raise HTTPException(400, "Invalid symbol in agent configuration")
    end = date.today()
    start = end - timedelta(days=3 * 365)
    market = MarketDataService()
    df = await market.get_history_df(sym, start.isoformat(), end.isoformat())
    bt = await asyncio.to_thread(run_backtest, df, strategy="hybrid", include_curve=False)
    return {
        "agent_id": agent_id,
        "period": period,
        "symbol": sym,
        "total_trades": bt.get("trades", 0),
        "win_rate": bt.get("win_rate", 0),
        "sharpe": bt.get("sharpe", 0),
        "max_drawdown": bt.get("max_drawdown_pct", 0),
        "performance": bt,
    }


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Agent).where(Agent.id == agent_id, Agent.user_id == user.id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent.status in ("live", "paper", "starting"):
        raise HTTPException(400, "Cannot delete running agent")

    await db.execute(delete(Agent).where(Agent.id == agent_id))
    await db.commit()
    return {"message": f"Agent {agent.name} deleted"}
