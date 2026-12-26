import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import select, update

from app.config import DATA_DIR, get_settings
from app.database import AsyncSessionLocal
from app.models.agent import Agent
from app.models.backtest import Backtest
from app.services.agent_registry import AgentRegistry
from app.utils.security import mask_secret
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)
settings = get_settings()

LOG_DIR = DATA_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)


def _write_log(name: str, payload: Any) -> None:
    try:
        with open(LOG_DIR / name, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.utcnow().isoformat()} {json.dumps(payload, default=str)}\n")
    except Exception as exc:  # pragma: no cover
        logger.debug("log write failed: %s", mask_secret(str(exc)))


# --------------------------------------------------------------------------- #
# Backtest
# --------------------------------------------------------------------------- #
async def _run_backtest(backtest_id: str) -> Dict[str, Any]:
    from app.services.backtest_engine import run_backtest, run_portfolio_backtest
    from app.services.market_data import MarketDataService

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Backtest).where(Backtest.id == backtest_id))
        bt = result.scalar_one_or_none()
        if not bt:
            return {"status": "error", "error": "Backtest not found"}

        bt.status = "running"
        await db.commit()

        market = MarketDataService()
        params = bt.params or {}
        try:
            assets = bt.assets or ["AAPL"]
            if len(assets) > 1:
                frames = {}
                for sym in assets:
                    frames[sym] = await market.get_history_df(sym, bt.start_date, bt.end_date, "1d")
                res = run_portfolio_backtest(
                    frames,
                    strategy=bt.strategy,
                    params=params,
                    initial_capital=bt.initial_capital,
                    fee_bps=float(params.get("fee_bps", 1.0)),
                    slippage_bps=float(params.get("slippage_bps", 1.0)),
                )
            else:
                df = await market.get_history_df(assets[0], bt.start_date, bt.end_date, "1d")
                res = run_backtest(
                    df,
                    strategy=bt.strategy,
                    params=params,
                    initial_capital=bt.initial_capital,
                    fee_bps=float(params.get("fee_bps", 1.0)),
                    slippage_bps=float(params.get("slippage_bps", 1.0)),
                    long_only=bool(params.get("long_only", False)),
                )
            res["engine"] = bt.engine
            res["assets"] = assets
            bt.result = res
            bt.status = "completed" if "error" not in res else "failed"
        except Exception as exc:
            logger.error("backtest failed: %s", mask_secret(str(exc)))
            bt.result = {"error": mask_secret(str(exc))}
            bt.status = "failed"

        bt.completed_at = datetime.utcnow()
        await db.commit()

    _write_log(f"backtest_{backtest_id}.log", bt.result)
    return bt.result or {}


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
async def _run_agent(agent_id: str) -> Dict[str, Any]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Agent).where(Agent.id == agent_id))
        agent = result.scalar_one_or_none()
        if not agent:
            return {"status": "error", "error": "Agent not found"}

        service = AgentRegistry.get_service(agent.agent_type)
        if not service:
            await db.execute(update(Agent).where(Agent.id == agent_id).values(status="error"))
            await db.commit()
            return {"status": "error", "error": f"Unknown agent type: {agent.agent_type}"}

        run_result = None
        try:
            run_result = await service.run(agent.config or {})
        except Exception as exc:
            logger.warning("agent %s failed to start: %s", agent_id, mask_secret(str(exc)))
            await db.execute(
                update(Agent).where(Agent.id == agent_id).values(
                    status="error", performance={"error": mask_secret(str(exc))[:300]}
                )
            )
            await db.commit()
            return {"status": "error", "agent_id": agent_id, "error": mask_secret(str(exc))}

        await db.execute(
            update(Agent).where(Agent.id == agent_id).values(
                status="paper", last_run=datetime.utcnow(), performance=run_result
            )
        )
        await db.commit()

        tickers = (agent.config or {}).get("tickers") or [(agent.config or {}).get("symbol", "AAPL")]
        try:
            signal = await service.get_signal(tickers[0], agent.config or {})
            await db.execute(update(Agent).where(Agent.id == agent_id).values(last_signal=signal))
            await db.commit()
        except Exception as exc:
            logger.warning("initial signal failed for agent %s: %s", agent_id, mask_secret(str(exc)))

    _write_log(f"agent_{agent_id}.log", {"event": "started", "result": run_result})
    return {"status": "running", "agent_id": agent_id, "result": run_result}


async def _stop_agent(agent_id: str) -> Dict[str, Any]:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Agent).where(Agent.id == agent_id))
        agent = result.scalar_one_or_none()
        if not agent:
            return {"status": "error", "error": "Agent not found"}

        service = AgentRegistry.get_service(agent.agent_type)
        if service:
            try:
                await service.stop()
            except Exception as exc:
                logger.warning("stop failed: %s", mask_secret(str(exc)))

        await db.execute(update(Agent).where(Agent.id == agent_id).values(status="idle"))
        await db.commit()

    _write_log(f"agent_{agent_id}.log", {"event": "stopped"})
    return {"status": "stopped", "agent_id": agent_id}


async def _scan_markets(symbols: Optional[list] = None) -> Dict[str, Any]:
    from app.services.local_engine import scan_universe

    symbols = symbols or ["AAPL", "MSFT", "NVDA", "TSLA", "BTC/USDT", "ETH/USDT", "EURUSD"]
    result = await scan_universe(symbols)
    _write_log("market_scan.log", {"count": result["count"], "top": result["top_signals"][:5]})
    return result


async def _retrain_models(symbols: Optional[list] = None) -> Dict[str, Any]:
    """Retrain + register the ML meta-model for a set of symbols."""
    from app.services.model_registry import train_and_register_async

    symbols = symbols or ["SPY", "BTC/USDT", "ETH/USDT", "XAUUSD"]
    out: Dict[str, Any] = {}
    for sym in symbols:
        try:
            payload = await train_and_register_async(sym, horizon=5, n_splits=6)
            out[sym] = payload.get("metrics", {})
        except Exception as exc:
            out[sym] = {"error": mask_secret(str(exc))[:300]}
    _write_log("retrain.log", out)
    return out


async def _drift_check(symbols: Optional[list] = None) -> Dict[str, Any]:
    """Re-evaluate current OOS quality and flag drift vs baseline."""
    from app.services import ml_model
    from app.services.market_data import MarketDataService

    symbols = symbols or ["SPY", "BTC/USDT", "ETH/USDT"]
    market = MarketDataService()
    out: Dict[str, Any] = {}
    try:
        for sym in symbols:
            try:
                df = await market.get_history_df(sym, "2014-01-01", "2026-01-01", "1d")
                ev = ml_model.evaluate(df, horizon=5, n_splits=6)
                drift = ev.get("available") and ev.get("auc", 0.5) < 0.50
                out[sym] = {**ev, "drift_alert": bool(drift)}
            except Exception as exc:
                out[sym] = {"error": mask_secret(str(exc))[:300]}
    finally:
        await market.close()
    _write_log("drift.log", out)
    return out


# --------------------------------------------------------------------------- #
# Celery wrappers (only when a broker is configured) + inline dispatch
# --------------------------------------------------------------------------- #
if celery_app is not None:

    @celery_app.task(name="app.workers.tasks.run_backtest_task", bind=True, max_retries=2)
    def run_backtest_task(self, backtest_id: str):
        from asgiref.sync import async_to_sync

        try:
            return async_to_sync(_run_backtest)(backtest_id)
        except Exception as exc:  # pragma: no cover
            raise self.retry(exc=exc, countdown=30)

    @celery_app.task(name="app.workers.tasks.run_agent_task", bind=True, max_retries=2)
    def run_agent_task(self, agent_id: str):
        from asgiref.sync import async_to_sync

        return async_to_sync(_run_agent)(agent_id)

    @celery_app.task(name="app.workers.tasks.stop_agent_task")
    def stop_agent_task(agent_id: str):
        from asgiref.sync import async_to_sync

        return async_to_sync(_stop_agent)(agent_id)

    @celery_app.task(name="app.workers.tasks.scan_markets")
    def scan_markets():
        from asgiref.sync import async_to_sync

        return async_to_sync(_scan_markets)()

    @celery_app.task(name="app.workers.tasks.retrain_models")
    def retrain_models():
        from asgiref.sync import async_to_sync

        return async_to_sync(_retrain_models)()

    @celery_app.task(name="app.workers.tasks.drift_check")
    def drift_check():
        from asgiref.sync import async_to_sync

        return async_to_sync(_drift_check)()
else:  # pragma: no cover
    run_backtest_task = run_agent_task = stop_agent_task = scan_markets = retrain_models = drift_check = None


def _use_celery() -> bool:
    return bool(settings.ENABLE_CELERY and celery_app is not None)


# Strong references to inline background tasks. The event loop keeps only weak
# references, so without this a fire-and-forget task can be garbage-collected
# mid-run ("Task was destroyed but it is pending").
_inline_tasks: "set[asyncio.Task[Any]]" = set()


def _spawn_inline(coro) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No running loop (sync caller): close the coroutine to avoid a warning.
        logger.warning("no running event loop; dropping inline task")
        coro.close()
        return
    task = loop.create_task(coro)
    _inline_tasks.add(task)
    task.add_done_callback(_inline_tasks.discard)


def enqueue_backtest(backtest_id: str) -> Optional[str]:
    if _use_celery():
        try:
            return celery_app.send_task("app.workers.tasks.run_backtest_task", args=[backtest_id]).id
        except Exception as exc:
            logger.warning("celery dispatch failed, running inline: %s", mask_secret(str(exc)))
    _spawn_inline(_run_backtest(backtest_id))
    return None


def enqueue_agent_start(agent_id: str) -> Optional[str]:
    if _use_celery():
        try:
            return celery_app.send_task("app.workers.tasks.run_agent_task", args=[agent_id]).id
        except Exception as exc:
            logger.warning("celery dispatch failed, running inline: %s", mask_secret(str(exc)))
    _spawn_inline(_run_agent(agent_id))
    return None


def enqueue_agent_stop(agent_id: str) -> Optional[str]:
    if _use_celery():
        try:
            return celery_app.send_task("app.workers.tasks.stop_agent_task", args=[agent_id]).id
        except Exception as exc:
            logger.warning("celery dispatch failed, running inline: %s", mask_secret(str(exc)))
    _spawn_inline(_stop_agent(agent_id))
    return None
