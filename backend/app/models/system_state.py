from sqlalchemy import JSON, Column, DateTime, String

from app.db_base import Base
from app.models.types import utcnow as _now


class SystemState(Base):
    """Persistent key/value store for safety state (kill switch, peak equity,
    circuit-breaker flags). Survives restarts so a halt cannot be bypassed by
    restarting the service.
    """

    __tablename__ = "system_state"

    key = Column(String(64), primary_key=True)
    value = Column(JSON, default=dict)
    updated_at = Column(DateTime, default=_now, onupdate=_now)