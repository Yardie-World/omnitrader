from sqlalchemy import JSON, Column, DateTime, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class MarketDataCache(Base):
    __tablename__ = "market_data_cache"

    id = Column(GUID, primary_key=True, default=new_id)
    symbol = Column(String(32), nullable=False, index=True)
    asset_class = Column(String(32), nullable=False)
    interval = Column(String(10), nullable=False)
    data = Column(JSON, nullable=False)
    fetched_at = Column(DateTime, default=_now)
