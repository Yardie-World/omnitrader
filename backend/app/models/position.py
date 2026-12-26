from sqlalchemy import JSON, Boolean, Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Position(Base):
    __tablename__ = "positions"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    asset = Column(String(32), nullable=False, index=True)
    asset_class = Column(String(16), nullable=False)
    side = Column(String(8), nullable=False)
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    current_price = Column(Float)
    unrealized_pnl = Column(Float, default=0.0)
    realized_pnl = Column(Float, default=0.0)
    stop_loss = Column(Float)
    take_profit = Column(Float)
    leverage = Column(Float, default=1.0)
    exchange = Column(String(64))
    agent_id = Column(String(64), index=True)
    extra_data = Column(JSON, default=dict)
    is_open = Column(Boolean, default=True)
    opened_at = Column(DateTime, default=_now)
    closed_at = Column(DateTime)
