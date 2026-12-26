from sqlalchemy import JSON, Column, DateTime, Float, Integer, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class CommunitySession(Base):
    """One AI Community run: quant-lens roster + live LLM delegates + consensus."""

    __tablename__ = "community_sessions"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    interval = Column(String(8), nullable=False)
    horizon_bars = Column(Integer, default=5)
    status = Column(String(12), default="queued", index=True)  # queued / running / completed / failed
    phase = Column(String(20), default="queued")
    progress = Column(Integer, default=0)
    agent_count = Column(Integer, default=0)
    delegate_count = Column(Integer, default=0)
    llm_used = Column(Integer, default=0)  # 0/1 portable across SQLite/Postgres
    free_llm_used = Column(Integer, default=0)
    degraded = Column(Integer, default=0)
    price = Column(Float, nullable=True)
    as_of = Column(String(64), nullable=True)
    final_action = Column(String(8), nullable=True)
    confidence = Column(Float, nullable=True)
    summary = Column(String(1600), default="")
    consensus = Column(JSON, default=dict)
    synthesis = Column(JSON, default=dict)
    delegates = Column(JSON, default=list)
    agents = Column(JSON, default=list)
    context_summary = Column(JSON, default=dict)
    events = Column(JSON, default=list)
    error = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=_now, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
