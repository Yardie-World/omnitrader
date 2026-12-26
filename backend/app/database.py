"""Async database engine/session factory.

Works against SQLite (default, zero-setup) and Postgres/TimescaleDB.  The rest
of the application only depends on ``Base``, ``get_db`` and ``async_session``.
"""
from __future__ import annotations

import logging

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db_base import Base

logger = logging.getLogger(__name__)

settings = get_settings()

_engine_kwargs: dict = {
    "echo": False,
    "future": True,
    "pool_pre_ping": True,
}

if settings.is_sqlite:
    # SQLite does not support connection pooling options the same way, but a
    # generous busy timeout lets concurrent writers (request handlers, the
    # supervisor's background watcher, Celery-style workers) wait for the WAL
    # lock instead of failing with "database is locked" under load.
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
else:
    _engine_kwargs["pool_size"] = 10
    _engine_kwargs["max_overflow"] = 20
    # Bound every DB wait so a saturated or restarting database fails fast
    # instead of hanging a request (and its pooled connection) for minutes.
    _engine_kwargs["pool_timeout"] = 10
    _engine_kwargs["pool_recycle"] = 1800
    _engine_kwargs["connect_args"] = {"command_timeout": 15, "timeout": 10}

engine = create_async_engine(settings.DATABASE_URL, **_engine_kwargs)


if settings.is_sqlite:
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

AsyncSessionLocal = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)
# Backwards-compatible alias used by Celery tasks / scripts.
async_session = AsyncSessionLocal


async def get_db():
    """FastAPI dependency yielding a scoped async session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def init_models() -> None:
    """Create all tables. Safe to call repeatedly."""
    # Import models so they register on ``Base.metadata``.
    from app import models  # noqa: F401  (side-effect import)

    async with engine.begin() as conn:
        if settings.is_sqlite:
            from sqlalchemy import text

            await conn.execute(text("PRAGMA journal_mode=WAL"))
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database schema ensured (%s)", settings.DATABASE_URL.split("://", 1)[0])


async def dispose_engine() -> None:
    await engine.dispose()
