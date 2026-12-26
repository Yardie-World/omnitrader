from sqlalchemy import JSON, Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Signal(Base):
    """Persisted ensemble trading signal (audit trail for model output)."""

    __tablename__ = "signals"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=True, index=True)
    agent_id = Column(GUID, nullable=True, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    asset_class = Column(String(32), default="stock")
    action = Column(String(8), nullable=False)          # BUY / SELL / HOLD
    confidence = Column(Float, default=0.0)             # 0..1
    score = Column(Float, default=0.0)                  # -1..1
    price = Column(Float, default=0.0)
    components = Column(JSON, default=dict)
    source = Column(String(48), default="ensemble")
    created_at = Column(DateTime, default=_now)
