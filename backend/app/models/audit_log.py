from sqlalchemy import JSON, Column, DateTime, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=True, index=True)
    action = Column(String(64), nullable=False)
    resource = Column(String(64), nullable=False)
    resource_id = Column(String(64))
    details = Column(JSON, default=dict)
    ip_address = Column(String(45))
    user_agent = Column(String(256))
    created_at = Column(DateTime, default=_now)
