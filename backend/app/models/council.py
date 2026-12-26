from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, UniqueConstraint

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class CouncilSession(Base):
    """One AI Council debate session (round-1 votes, debate, final consensus)."""

    __tablename__ = "council_sessions"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    interval = Column(String(8), nullable=False)
    horizon_bars = Column(Integer, default=5)
    final_action = Column(String(8), nullable=False)  # BUY / SELL / HOLD
    confidence = Column(Float, default=0.0)
    net_score = Column(Float, default=0.0)
    price = Column(Float, default=0.0)
    bar_time = Column(DateTime, nullable=True, index=True)
    status = Column(String(12), default="open", index=True)  # open / hit / miss / no_call / void
    outcome_price = Column(Float, nullable=True)
    outcome_pct = Column(Float, nullable=True)
    summary = Column(String(1200), default="")
    # Participant list with round1/round2/final votes and reputation snapshots.
    votes = Column(JSON, default=list)
    context = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_now)
    evaluated_at = Column(DateTime, nullable=True)


class AgentReputation(Base):
    """Community accountability: wrong calls lower an agent's future vote weight."""

    __tablename__ = "agent_reputations"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "model", name="uq_agent_reputation"),
    )

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    provider = Column(String(64), nullable=False)
    model = Column(String(128), nullable=False)
    label = Column(String(128), default="")
    weight = Column(Float, default=1.0)
    correct = Column(Integer, default=0)
    wrong = Column(Integer, default=0)
    total = Column(Integer, default=0)
    last_action = Column(String(8), nullable=True)
    updated_at = Column(DateTime, default=_now)
    created_at = Column(DateTime, default=_now)
