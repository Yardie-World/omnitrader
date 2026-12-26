from sqlalchemy import JSON, Column, DateTime, Float, Integer, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now

AGENT_TYPES = (
    "tradingagents", "ai_hedge_fund", "vibe_trading", "finrobot",
    "freqai", "qlib", "nautilus", "hummingbot", "octobot", "jesse",
    "nofx", "atlas", "finrl", "ensemble", "custom",
)

AGENT_STATUSES = ("idle", "paper", "live", "error", "starting", "stopping")


class Agent(Base):
    __tablename__ = "agents"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    name = Column(String(64), nullable=False)
    # Plain VARCHAR (not a native Postgres ENUM) to match migration 001 and
    # keep SQLite/Postgres queries identical: filtering an ENUM-declared
    # column against a VARCHAR column fails with "varchar = agent_status".
    agent_type = Column(String(32), nullable=False)
    status = Column(String(16), default="idle")
    config = Column(JSON, default=dict)
    performance = Column(JSON, default=dict)
    last_signal = Column(JSON)
    last_run = Column(DateTime)
    total_trades = Column(Integer, default=0)
    win_rate = Column(Float)
    sharpe = Column(Float)
    max_drawdown = Column(Float)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
