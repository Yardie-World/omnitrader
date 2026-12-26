import logging
import math
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.llm_provider import LLMProvider
from app.models.user import User
from app.routers.auth import get_current_superuser, get_current_user
from app.services import connections as connection_service
from app.services import key_pool
from app.services.risk_manager import ASSET_CLASS_STRINGS

router = APIRouter()
logger = logging.getLogger(__name__)
settings = get_settings()

# Only these preference keys are accepted, and numeric ones are clamped to sane
# bounds so a user cannot store values that misrepresent risk (CWE-20).
_NUMERIC_BOUNDS = {
    "daily_loss_limit": (0.0, 10_000_000.0),
    "max_position_pct": (0.1, 100.0),
    "max_sector_pct": (0.1, 100.0),
    "max_leverage_forex": (1.0, 100.0),
    "max_leverage_crypto": (1.0, 100.0),
    "max_leverage_stocks": (1.0, 100.0),
    "kill_switch_misses": (0, 100),
    "portfolio_value": (0.0, 1_000_000_000_000.0),
}
_ALLOWED = set(_NUMERIC_BOUNDS) | {"theme", "notifications", "default_symbol", "default_asset_class"}
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")


class PreferencesUpdate(BaseModel):
    preferences: dict


class ConnectionsUpdate(BaseModel):
    values: Dict[str, str] = Field(default_factory=dict, max_length=64)
    clear: List[str] = Field(default_factory=list, max_length=64)


class SystemRestartBody(BaseModel):
    confirm: bool = False


class AlertSymbolsBody(BaseModel):
    symbols: List[str] = Field(default_factory=list, max_length=40)


class AlertWindowBody(BaseModel):
    enabled: bool = False
    start: str = Field("09:00", max_length=5)
    end: str = Field("17:00", max_length=5)


class AlertConfigBody(BaseModel):
    symbols: List[str] = Field(default_factory=list, max_length=40)
    timeframes: List[str] = Field(default_factory=list, max_length=9)
    window: Optional[AlertWindowBody] = None


def _sanitize(raw: dict) -> dict:
    clean: dict = {}
    for key, value in (raw or {}).items():
        if key not in _ALLOWED:
            continue
        if key in _NUMERIC_BOUNDS:
            # bool is a subclass of int; reject it as a numeric preference.
            if isinstance(value, bool) or value is None:
                continue
            try:
                num = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(num):
                continue
            lo, hi = _NUMERIC_BOUNDS[key]
            num = max(lo, min(hi, num))
            if key == "kill_switch_misses":
                num = int(num)
            clean[key] = num
        elif key == "theme":
            if value in ("dark", "light"):
                clean[key] = value
        elif key == "notifications":
            if isinstance(value, dict):
                clean[key] = {
                    k: v
                    for k, v in value.items()
                    if k in ("email", "telegram", "push") and isinstance(v, bool)
                }
        elif key == "default_asset_class":
            if isinstance(value, str) and value in ASSET_CLASS_STRINGS:
                clean[key] = value
        elif key == "default_symbol":
            if isinstance(value, str):
                symbol = value.strip()
                if _SYMBOL_RE.match(symbol):
                    clean[key] = symbol
    return clean


@router.get("/preferences")
async def get_preferences(user: User = Depends(get_current_user)):
    return user.preferences or {}


@router.post("/preferences")
async def update_preferences(body: PreferencesUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    sanitized = _sanitize({**(user.preferences or {}), **body.preferences})
    merged = sanitized
    await db.execute(update(User).where(User.id == user.id).values(preferences=merged))
    await db.commit()
    return {"status": "updated", "preferences": merged}


@router.get("/capabilities")
async def capabilities(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    saved_providers = (
        await db.execute(
            select(LLMProvider.name, LLMProvider.is_default).where(
                LLMProvider.user_id == user.id, LLMProvider.enabled.is_(True)
            )
        )
    ).all()
    default_provider = next((name for name, is_default in saved_providers if is_default), None)
    env_llm_ready = any(
        key_pool.has_keys(env)
        for env in (
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "DEEPSEEK_API_KEY",
            "GROQ_API_KEY",
            "TOKEN_HARBOR_API_KEY",
            "GOOGLE_API_KEY",
            "OPENROUTER_API_KEY",
            "CEREBRAS_API_KEY",
            "SAMBANOVA_API_KEY",
            "NVIDIA_API_KEY",
            "CLOUDFLARE_API_TOKEN",
            "HF_TOKEN",
            "SILICONFLOW_API_KEY",
            "NEBIUS_API_KEY",
            "ZAI_API_KEY",
            "DASHSCOPE_API_KEY",
            "COHERE_API_KEY",
            "TOGETHER_API_KEY",
            "MISTRAL_API_KEY",
        )
    )

    return {
        "database": "postgres" if settings.is_postgres else "sqlite",
        "celery": settings.ENABLE_CELERY,
        "external_agents": settings.USE_EXTERNAL_AGENTS,
        "live_market_data": settings.ENABLE_LIVE_DATA,
        "llm_providers": {
            "openai": key_pool.has_keys("OPENAI_API_KEY"),
            "anthropic": key_pool.has_keys("ANTHROPIC_API_KEY"),
            "deepseek": key_pool.has_keys("DEEPSEEK_API_KEY"),
            "groq": key_pool.has_keys("GROQ_API_KEY"),
            "tokenharbor": key_pool.has_keys("TOKEN_HARBOR_API_KEY"),
            "google": key_pool.has_keys("GOOGLE_API_KEY"),
            "openrouter": key_pool.has_keys("OPENROUTER_API_KEY"),
            "cerebras": key_pool.has_keys("CEREBRAS_API_KEY"),
            "sambanova": key_pool.has_keys("SAMBANOVA_API_KEY"),
            "nvidia": key_pool.has_keys("NVIDIA_API_KEY"),
            "cloudflare": key_pool.has_keys("CLOUDFLARE_API_TOKEN"),
            "huggingface": key_pool.has_keys("HF_TOKEN"),
            "siliconflow": key_pool.has_keys("SILICONFLOW_API_KEY"),
            "nebius": key_pool.has_keys("NEBIUS_API_KEY"),
            "zai": key_pool.has_keys("ZAI_API_KEY"),
            "dashscope": key_pool.has_keys("DASHSCOPE_API_KEY"),
            "cohere": key_pool.has_keys("COHERE_API_KEY"),
            "together": key_pool.has_keys("TOGETHER_API_KEY"),
            "mistral": key_pool.has_keys("MISTRAL_API_KEY"),
            "saved": len(saved_providers),
            "default": default_provider,
            "any": bool(saved_providers) or env_llm_ready,
            "allow_private_endpoints": settings.LLM_ALLOW_PRIVATE_ENDPOINTS,
        },
        "brokers": {
            "active": settings.BROKER,
            "dry_run": settings.EXECUTION_DRY_RUN,
            "alpaca": bool(settings.ALPACA_API_KEY),
            "binance": bool(settings.BINANCE_API_KEY),
            "ibkr": bool(settings.IBKR_ACCOUNT),
            "polymarket": bool(settings.POLYMARKET_KEY),
            "kalshi": bool(settings.KALSHI_KEY),
        },
        "data_providers": {
            "yahoo": True,
            "ccxt": True,
            "polygon": key_pool.has_keys("POLYGON_API_KEY"),
            "tiingo": key_pool.has_keys("TIINGO_TOKEN"),
            "finnhub": key_pool.has_keys("FINNHUB_API_KEY"),
            "openbb": settings.ENABLE_OPENBB,
            "pmxt": key_pool.has_keys("PMXT_API_KEY"),
        },
        "ml": {"enabled": True, "default_horizon": 5},
        "risk": {
            "daily_loss_limit": settings.DAILY_LOSS_LIMIT,
            "max_position_pct": settings.MAX_POSITION_PCT,
            "max_sector_pct": settings.MAX_SECTOR_PCT,
            "leverage": {
                "forex": settings.MAX_LEVERAGE_FOREX,
                "crypto": settings.MAX_LEVERAGE_CRYPTO,
                "stocks": settings.MAX_LEVERAGE_STOCKS,
            },
        },
        "safety": {
            "paper_only": settings.PAPER_ONLY,
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "max_order_notional": settings.MAX_ORDER_NOTIONAL,
            "allowlist": [s for s in settings.TRADING_ALLOWLIST.split(",") if s.strip()],
        },
    }


# --------------------------------------------------------------------------- #
# Credentials / connections (market data, LLM env fallback, brokers, alerts)
# --------------------------------------------------------------------------- #
@router.get("/connections")
async def get_connections(user: User = Depends(get_current_superuser)):
    """Masked credential status. Raw secrets never leave the server."""
    return connection_service.connection_status()


@router.put("/connections")
async def update_connections(body: ConnectionsUpdate, user: User = Depends(get_current_superuser)):
    """Store whitelisted credentials in the active ``.env`` and hot-reload them.

    Only known environment keys are accepted. Empty values are ignored (use
    ``clear`` to remove a value) and control characters are rejected.
    """
    try:
        result = connection_service.apply_credentials(body.values, body.clear)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Drop cached broker clients so a changed key takes effect immediately.
    try:
        from app.services.execution.manager import close_brokers

        await close_brokers()
    except Exception:  # pragma: no cover - best effort
        pass
    return {**connection_service.connection_status(), **result}


@router.post("/connections/{connection_id}/test")
async def test_connection(connection_id: str, user: User = Depends(get_current_superuser)):
    """Read-only probe of a configured integration (never places an order)."""
    if connection_service.connection_item(connection_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown connection: {connection_id}")
    try:
        return await connection_service.test_connection(connection_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/system")
async def get_system_status(user: User = Depends(get_current_superuser)):
    """Supervisor/self-restart status for the Settings -> System panel."""
    from app.services import system_control

    return system_control.system_status()


@router.post("/system/restart")
async def restart_system(body: SystemRestartBody, user: User = Depends(get_current_superuser)):
    """UAC-free API self-restart through the always-on supervisor.

    Requires ``{"confirm": true}``.  ``409`` when not supervisor-managed,
    ``429`` while a restart is in flight or within the rate-limit window.
    """
    from app.services import system_control

    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true to restart the API")
    try:
        result = system_control.schedule_self_restart()
    except system_control.NotSupervised as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except system_control.RestartRateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    logger.info(
        "System restart requested via API by user_id=%s username=%s api_pid=%s",
        user.id,
        user.username,
        result.get("pid"),
    )
    return result


@router.post("/telegram/test")
async def telegram_test(user: User = Depends(get_current_superuser)):
    """Send one Telegram message to prove the bot/chat wiring works."""
    from app.services.notification_service import NotificationService

    ok = await NotificationService().send_telegram(
        "", "✅ OmniTrader test message — Telegram alerts are wired up."
    )
    if not ok:
        raise HTTPException(
            status_code=400,
            detail="Telegram send failed. Open the bot in Telegram, press Start, then confirm the chat id.",
        )
    return {"ok": True}


@router.post("/telegram/summary")
async def telegram_summary(user: User = Depends(get_current_superuser)):
    """Build and send the daily summary now (also useful to preview it)."""
    from app.services.telegram_alerts import build_summary, get_alert_symbols
    from app.services.notification_service import NotificationService

    symbols = await get_alert_symbols()
    text = await build_summary(symbols)
    if not text:
        raise HTTPException(status_code=400, detail="No symbols configured for alerts.")
    ok = await NotificationService().send_telegram("", text)
    if not ok:
        raise HTTPException(status_code=400, detail="Telegram send failed. Press Start on the bot first.")
    return {"ok": True, "symbols": symbols}


@router.get("/alerts/symbols")
async def get_alert_symbols_route(user: User = Depends(get_current_user)):
    from app.services.telegram_alerts import get_alert_symbols

    return {"symbols": await get_alert_symbols()}


@router.put("/alerts/symbols")
async def put_alert_symbols_route(body: AlertSymbolsBody, user: User = Depends(get_current_superuser)):
    # Alert symbols/timeframes/window are process-wide SystemState shared with
    # the single Telegram bot configured by the admin. A normal account must
    # not be able to redirect or silence the admin's alerts (CWE-862).
    from app.services.telegram_alerts import set_alert_symbols

    clean = await set_alert_symbols(body.symbols)
    return {"symbols": clean}


@router.get("/alerts/config")
async def get_alert_config(user: User = Depends(get_current_user)):
    from app.services.telegram_alerts import (
        ALL_TIMEFRAMES,
        get_alert_symbols,
        get_alert_timeframes,
        get_alert_window,
        in_active_window,
    )

    now = datetime.now().astimezone()
    window = await get_alert_window()
    return {
        "symbols": await get_alert_symbols(),
        "timeframes": await get_alert_timeframes(),
        "available_timeframes": list(ALL_TIMEFRAMES),
        "window": window,
        "window_active": in_active_window(now, window),
        "server_time": now.isoformat(timespec="seconds"),
        "server_utc_offset_minutes": int((now.utcoffset() or timedelta(0)).total_seconds() // 60),
        "bot_configured": bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID),
        "alerts_enabled": bool(settings.TELEGRAM_ALERTS_ENABLED),
        "bot_commands_enabled": bool(getattr(settings, "TELEGRAM_BOT_COMMANDS_ENABLED", True)),
        "daily_summary_enabled": bool(settings.TELEGRAM_DAILY_SUMMARY_ENABLED),
        "daily_summary_hour_utc": int(settings.TELEGRAM_DAILY_SUMMARY_HOUR_UTC),
    }


@router.put("/alerts/config")
async def put_alert_config(body: AlertConfigBody, user: User = Depends(get_current_superuser)):
    from app.services.telegram_alerts import (
        get_alert_symbols,
        get_alert_timeframes,
        get_alert_window,
        set_alert_symbols,
        set_alert_timeframes,
        set_alert_window,
        validate_window,
    )

    # Validate the window first so a bad time never leaves a partial update.
    window_clean = None
    if body.window is not None:
        try:
            window_clean = validate_window(body.window.enabled, body.window.start, body.window.end)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    symbols = await set_alert_symbols(body.symbols) if body.symbols else await get_alert_symbols()
    timeframes = await set_alert_timeframes(body.timeframes) if body.timeframes else await get_alert_timeframes()
    window = await set_alert_window(window_clean) if window_clean is not None else await get_alert_window()
    return {"symbols": symbols, "timeframes": timeframes, "window": window}