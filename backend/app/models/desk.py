"""Autonomous Desk — persistent paper-trading challenge sessions.

A session starts with a small paper bankroll (default $1.00) and a target
(default $300.00 by the end of the local day). The desk engine trades it in
paper mode only; these tables are the durable record of that run.
"""
from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class DeskSession(Base):
    __tablename__ = "desk_sessions"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    # running | paused | goal_hit | ended | stopped
    status = Column(String(16), default="running", nullable=False, index=True)
    starting_capital = Column(Float, default=1.0, nullable=False)
    target_equity = Column(Float, default=300.0, nullable=False)
    cash = Column(Float, default=1.0, nullable=False)
    equity = Column(Float, default=1.0, nullable=False)
    peak_equity = Column(Float, default=1.0, nullable=False)
    realized_pnl = Column(Float, default=0.0, nullable=False)
    fees_paid = Column(Float, default=0.0, nullable=False)
    trades_count = Column(Integer, default=0, nullable=False)
    wins = Column(Integer, default=0, nullable=False)
    losses = Column(Integer, default=0, nullable=False)
    # Single active paper position (symbol, side, qty, entry, TP/SL, ...) or NULL.
    position = Column(JSON, default=None, nullable=True)
    # Cooldown timestamps, last scan/mark log clocks, end reason, quote source.
    state = Column(JSON, default=dict)
    # Bounded [[epoch_ms, equity], ...] mark-to-market history for the chart.
    equity_curve = Column(JSON, default=list)
    started_at = Column(DateTime, default=_now, nullable=False)
    day_end_at = Column(DateTime, nullable=False)
    ended_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
    archived = Column(Boolean, default=False, nullable=False, index=True)


class DeskTrade(Base):
    __tablename__ = "desk_trades"

    id = Column(GUID, primary_key=True, default=new_id)
    session_id = Column(GUID, nullable=False, index=True)
    user_id = Column(GUID, nullable=False, index=True)
    ts = Column(DateTime, default=_now, nullable=False)
    symbol = Column(String(32), nullable=False)
    side = Column(String(8), nullable=False)        # buy / sell
    action = Column(String(12), nullable=False)     # open / close
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    notional = Column(Float, nullable=False)
    leverage = Column(Float, default=1.0)
    fee = Column(Float, default=0.0)
    pnl = Column(Float, default=0.0)
    reason = Column(String(256))
    agent = Column(String(24))
    source = Column(String(32))


class DeskEvent(Base):
    __tablename__ = "desk_events"

    id = Column(GUID, primary_key=True, default=new_id)
    session_id = Column(GUID, nullable=False, index=True)
    user_id = Column(GUID, nullable=False, index=True)
    ts = Column(DateTime, default=_now, nullable=False)
    agent = Column(String(24), nullable=False)      # SCOUT / GUARDIAN / COUNCIL / ALLOCATOR / ROUTER / SCRIBE / LEDGER / SYSTEM
    tag = Column(String(16))
    message = Column(String(400), nullable=False)
    level = Column(String(12), default="info")      # info / success / warning / danger


class DeskAIPreference(Base):
    """Per-user AI council routing for the desk.

    ``auto`` lets the engine rank healthy models and fail over automatically.
    ``manual`` pins ``primary_id``; when ``allow_fallback`` is on (default) the
    engine still replaces a failing primary with the next healthy model.
    """

    __tablename__ = "desk_ai_preferences"

    user_id = Column(GUID, primary_key=True)
    mode = Column(String(12), default="auto", nullable=False)          # auto | manual
    primary_id = Column(String(200), nullable=True)
    allow_fallback = Column(Boolean, default=True, nullable=False)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
