from sqlalchemy import JSON, Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Order(Base):
    __tablename__ = "orders"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    client_order_id = Column(String(64), index=True)
    broker_order_id = Column(String(64), index=True)
    broker = Column(String(32), default="paper")
    symbol = Column(String(32), nullable=False, index=True)
    asset_class = Column(String(16), default="stock")
    side = Column(String(8), nullable=False)          # buy / sell
    order_type = Column(String(16), default="market")
    quantity = Column(Float, nullable=False)
    limit_price = Column(Float)
    filled_quantity = Column(Float, default=0.0)
    avg_fill_price = Column(Float, default=0.0)
    status = Column(String(24), default="new")        # new/filled/rejected/canceled
    reason = Column(String(256))
    raw = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
