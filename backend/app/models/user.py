from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, JSON, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class User(Base):
    __tablename__ = "users"

    id = Column(GUID, primary_key=True, default=new_id)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(128), unique=True, nullable=False)
    hashed_password = Column(String(256), nullable=False)
    full_name = Column(String(128))
    is_active = Column(Boolean, default=True)
    is_superuser = Column(Boolean, default=False)
    preferences = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
