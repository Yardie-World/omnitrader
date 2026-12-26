from sqlalchemy import Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Trade(Base):
    __tablename__ = "trades"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    position_id = Column(GUID, nullable=False, index=True)
    asset = Column(String(32), nullable=False)
    side = Column(String(8), nullable=False)
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    fee = Column(Float, default=0.0)
    pnl = Column(Float, default=0.0)
    exchange = Column(String(64))
    executed_at = Column(DateTime, default=_now)
