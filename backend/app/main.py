from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import math

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.database import dispose_engine, init_models
from app.middleware import (
    ErrorHandlingMiddleware,
    RateLimitMiddleware,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
)
from app.routers import (
    agents,
    analyzer,
    auth,
    backtest,
    chart,
    community,
    council,
    crypto,
    dashboard,
    desk,
    execution,
    forecast,
    forex,
    llm,
    market,
    models,
    portfolio,
    prediction,
    sentiment,
    settings as settings_router,
    signals,
    stocks,
    websocket,
    world_news,
)
from app.utils.logging import setup_logging

setup_logging()
settings = get_settings()

if settings.SENTRY_DSN:
    try:  # optional dependency
        import sentry_sdk

        sentry_sdk.init(dsn=settings.SENTRY_DSN, environment=settings.ENVIRONMENT, traces_sample_rate=0.1)
    except Exception:
        import logging

        logging.getLogger(__name__).warning("SENTRY_DSN set but sentry-sdk is not installed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create tables automatically for the zero-setup SQLite mode; Postgres users
    # can additionally run Alembic migrations.
    try:
        await init_models()
    except Exception as exc:
        # Fail fast: a server without a usable schema must not pretend to be healthy.
        import logging

        logging.getLogger(__name__).error("Database init failed: %s", exc)
        raise

    # Startup safety self-check — make the trading mode unmistakable in logs.
    try:
        import logging

        from app.services import safety

        armed, reason = safety.live_trading_armed()
        slog = logging.getLogger("omnitrader.startup")
        if armed:
            slog.warning(
                "### LIVE TRADING ARMED ### broker=%s allowlist=%s max_order_notional=%s",
                settings.BROKER, safety.allowlist(), settings.MAX_ORDER_NOTIONAL,
            )
            if not settings.ENABLE_LIVE_DATA:
                slog.warning("Live broker configured but ENABLE_LIVE_DATA=false; live orders will be blocked on synthetic data")
        else:
            slog.info("Trading safety: SAFE/paper mode (%s)", reason)
    except Exception:
        pass
    # Import the optional ccxt package while startup is still blocking (the app
    # is not accepting requests yet) so its CPU-heavy import can never freeze
    # the serving event loop, then warm the keyless crypto fallback in the
    # background so the first crypto quote doesn't pay Binance's metadata load.
    warm_task = None
    if settings.ENABLE_LIVE_DATA and settings.ENVIRONMENT != "test":
        try:
            from app.services import providers

            providers.preload_provider_clients()
        except Exception:
            pass
        try:
            from app.services import chart_data

            chart_data.preload_chart_clients()
            warm_task = asyncio.create_task(chart_data.warm_chart_clients())
        except Exception:
            warm_task = None
        try:
            from app.services import live_feed

            await live_feed.start()
        except Exception:
            pass
        try:
            from app.services import realtime_tape

            await realtime_tape.start()
        except Exception:
            pass
    # Autonomous Desk: the paper-only $1 → $300 challenge loop. Resumes any
    # running session from the database on startup.
    if settings.ENVIRONMENT != "test":
        try:
            from app.services import desk_engine

            await desk_engine.start()
        except Exception:
            pass
        # Paper execution algos (TWAP/VWAP): background scheduler releases due
        # slices through the order manager + safety guard. Paper accounts only.
        try:
            from app.services.execution import algos as execution_algos

            execution_algos.start_scheduler()
        except Exception:
            pass
    # Optional OpenBB data sidecar (local service): enable the fallback provider
    # in memory when it is reachable. Never edits .env and never blocks startup.
    if settings.ENVIRONMENT != "test":
        try:
            import httpx

            async with httpx.AsyncClient(timeout=1.5) as _ob_client:
                _ob = await _ob_client.get("http://127.0.0.1:6900/openapi.json")
            if _ob.status_code == 200:
                settings.OPENBB_URL = "http://127.0.0.1:6900"
                settings.ENABLE_OPENBB = True
        except Exception:
            pass
    # Telegram level-cross watcher (opt-in; only when a bot token+chat id exist).
    alert_task = None
    if settings.ENVIRONMENT != "test":
        try:
            from app.services.telegram_alerts import start_watcher

            alert_task = start_watcher()
        except Exception:
            alert_task = None
    yield
    try:
        from app.services import live_feed

        await live_feed.stop()
    except Exception:
        pass
    try:
        from app.services import realtime_tape

        await realtime_tape.stop()
    except Exception:
        pass
    try:
        from app.services import desk_engine

        await desk_engine.stop()
    except Exception:
        pass
    try:
        from app.services.execution import algos as execution_algos

        await execution_algos.stop_scheduler()
    except Exception:
        pass
    if alert_task is not None:
        alert_task.cancel()
        try:
            await asyncio.gather(alert_task, return_exceptions=True)
        except Exception:
            pass
    if warm_task is not None:
        warm_task.cancel()
        try:
            await asyncio.gather(warm_task, return_exceptions=True)
        except Exception:
            pass
    try:
        from app.services import chart_data

        await chart_data.close_chart_clients()
    except Exception:
        pass
    try:
        from app.services import providers

        await providers.close_provider_clients()
    except Exception:
        pass
    try:
        from app.services import remote_base

        await remote_base.close_shared_client()
    except Exception:
        pass
    try:
        from app.services.execution.manager import close_brokers

        await close_brokers()
    except Exception:
        pass
    await dispose_engine()


def _docs_urls(environment: str) -> dict:
    """Interactive API docs (Swagger/ReDoc/OpenAPI) only outside production.

    In production the docs would hand an attacker the full API surface —
    every route, parameter and schema — for free; hiding them by default keeps
    the attack footprint smaller while ``development``/``test`` keep them for
    the operator.
    """
    visible = environment.lower() != "production"
    return {
        "docs_url": "/api/docs" if visible else None,
        "redoc_url": "/api/redoc" if visible else None,
        "openapi_url": "/api/openapi.json" if visible else None,
    }


app = FastAPI(
    title="OmniTrader AI",
    description="Unified AI Trading Terminal — multi-agent research, ensemble signals, "
    "risk-controlled backtesting and execution hooks.",
    version=settings.VERSION,
    lifespan=lifespan,
    **_docs_urls(settings.ENVIRONMENT),
)

# Starlette wraps the app in reverse registration order: the LAST middleware
# added is the OUTERMOST one. CORS must therefore be registered last so that
# responses short-circuited by inner layers (429 from RateLimitMiddleware,
# 500 from ErrorHandlingMiddleware) still carry CORS headers and are readable
# by browser clients instead of surfacing as opaque CORS errors.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(ErrorHandlingMiddleware)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=(settings.cors_origins != ["*"]),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    """Return a clean 422 even when the client sent non-finite JSON numbers.

    Python's json parser accepts ``Infinity`` / ``NaN``, which then appear in
    Pydantic's error ``input``. Starlette's JSONResponse rejects those values
    (ValueError), turning a malformed request into an unhandled 500. Sanitize
    floats before serializing the error payload.
    """

    def _safe_float(value: float):
        return value if math.isfinite(value) else str(value)

    errors = jsonable_encoder(exc.errors(), custom_encoder={float: _safe_float})
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc):  # pragma: no cover
    import logging

    from app.utils.security import mask_secret

    logging.getLogger("omnitrader").error(
        "unhandled_exception type=%s path=%s error=%s",
        type(exc).__name__,
        request.url.path,
        mask_secret(str(exc)),
    )
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(dashboard.router, prefix="/api/dashboard", tags=["dashboard"])
app.include_router(market.router, prefix="/api/market", tags=["market"])
app.include_router(chart.router, prefix="/api/chart", tags=["chart"])
app.include_router(analyzer.router, prefix="/api/analyzer", tags=["analyzer"])
app.include_router(stocks.router, prefix="/api/stocks", tags=["stocks"])
app.include_router(crypto.router, prefix="/api/crypto", tags=["crypto"])
app.include_router(forex.router, prefix="/api/forex", tags=["forex"])
app.include_router(prediction.router, prefix="/api/prediction", tags=["prediction"])
app.include_router(signals.router, prefix="/api/signals", tags=["signals"])
app.include_router(agents.router, prefix="/api/agents", tags=["agents"])
app.include_router(backtest.router, prefix="/api/backtest", tags=["backtest"])
app.include_router(sentiment.router, prefix="/api/sentiment", tags=["sentiment"])
app.include_router(portfolio.router, prefix="/api/portfolio", tags=["portfolio"])
app.include_router(execution.router, prefix="/api/execution", tags=["execution"])
app.include_router(forecast.router, prefix="/api/forecast", tags=["forecast"])
app.include_router(desk.router, prefix="/api/desk", tags=["desk"])
app.include_router(llm.router, prefix="/api/llm", tags=["llm"])
app.include_router(council.router, prefix="/api/council", tags=["council"])
app.include_router(community.router, prefix="/api/community", tags=["community"])
app.include_router(models.router, prefix="/api/models", tags=["models"])
app.include_router(settings_router.router, prefix="/api/settings", tags=["settings"])
app.include_router(world_news.router, prefix="/api/world-news", tags=["world-news"])
app.include_router(websocket.router, prefix="/ws", tags=["websocket"])


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "service": "omnitrader-ai",
        "environment": settings.ENVIRONMENT,
        "version": settings.VERSION,
    }


@app.get("/api/ready")
async def ready():
    """Readiness probe: 200 only when the database is reachable, else 503.

    Liveness (`/api/health`) stays dependency-free so a transient DB blip does
    not restart-loop the process; orchestrators should gate traffic on this.
    """
    from sqlalchemy import text

    from app.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - depends on infra
        import logging

        logging.getLogger(__name__).warning("readiness check failed: %s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unavailable"})
    return {"status": "ready", "database": "ok", "service": "omnitrader-ai", "version": settings.VERSION}


def _metrics_authorized(request: Request) -> bool:
    """Allow metrics for a valid token, or for directly-connected private/loopback
    scrapers (Docker network / local Prometheus). Public clients arriving through
    a trusted reverse proxy are rejected unless they present the token."""
    import hmac

    from app.utils.security import _parse_ip, client_ip_from_request

    token = (settings.METRICS_TOKEN or "").strip()
    supplied = ""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        supplied = auth_header[7:].strip()
    if not supplied:
        supplied = request.headers.get("x-metrics-token", "").strip()
    if token and supplied and hmac.compare_digest(supplied, token):
        return True
    ip = _parse_ip(client_ip_from_request(request))
    return bool(ip is not None and (ip.is_loopback or ip.is_private))


@app.get("/api/metrics")
async def metrics(request: Request):
    """Prometheus scrape endpoint (restricted to token or private networks)."""
    from fastapi.responses import JSONResponse

    if not _metrics_authorized(request):
        return JSONResponse(status_code=403, content={"detail": "Metrics endpoint is restricted"})
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        from fastapi.responses import Response

        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    except Exception:
        return {"status": "metrics unavailable"}


@app.get("/api/meta")
async def meta():
    return {
        "name": settings.APP_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "database": "postgres" if settings.is_postgres else "sqlite",
        "agents": [
            "ensemble", "tradingagents", "ai_hedge_fund", "vibe_trading", "finrobot",
            "freqai", "qlib", "finrl", "nautilus", "hummingbot", "octobot", "jesse",
        ],
        "strategies": ["ensemble", "ma_cross", "momentum", "mean_reversion", "breakout", "buy_hold"],
        "asset_classes": ["stock", "crypto", "forex", "commodity", "prediction"],
    }


# --------------------------------------------------------------------------- #
# SPA static hosting (must be registered LAST so it cannot shadow API routes)
# --------------------------------------------------------------------------- #
if getattr(sys, "frozen", False):
    # PyInstaller one-file/one-dir build: the frontend is bundled as data.
    _DIST = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "frontend" / "dist"
else:
    _DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

if (_DIST / "index.html").exists():
    from fastapi.staticfiles import StaticFiles
    from starlette.exceptions import HTTPException as StarletteHTTPException

    class _SPAStaticFiles(StaticFiles):
        @staticmethod
        def _apply_cache_headers(path: str, response):
            # HTML (the SPA shell and the 3D reel page) and the reel's unhashed
            # /desk3d assets must be revalidated on every load so a rebuilt app
            # shows up on a normal refresh instead of a stale in-memory bundle.
            # Vite's /assets/* are content-hashed and stay freely cacheable.
            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type or path.startswith("desk3d/"):
                response.headers["Cache-Control"] = "no-cache, must-revalidate"
            return response

        async def get_response(self, path, scope):
            # Never let the SPA fallback mask missing API/WS routes. Starlette
            # normalizes separators with os.path.normpath, so on Windows the
            # remainder arrives as "api\\foo".
            p = path.replace("\\", "/").strip("/")
            if p == "api" or p.startswith(("api/", "ws/")) or p in ("docs", "redoc", "openapi"):
                raise StarletteHTTPException(status_code=404)
            try:
                response = await super().get_response(path, scope)
            except StarletteHTTPException as exc:
                if exc.status_code == 404:
                    response = await super().get_response("index.html", scope)
                else:
                    raise
            return self._apply_cache_headers(p, response)

    app.mount("/", _SPAStaticFiles(directory=str(_DIST), html=True), name="frontend")
