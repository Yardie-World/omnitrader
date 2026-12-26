from sqlalchemy import JSON, Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Backtest(Base):
    __tablename__ = "backtests"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    engine = Column(String(64), nullable=False)
    strategy = Column(String(128), nullable=False)
    start_date = Column(String(32), nullable=False)
    end_date = Column(String(32), nullable=False)
    initial_capital = Column(Float, nullable=False)
    assets = Column(JSON, default=list)
    params = Column(JSON, default=dict)
    result = Column(JSON)
    status = Column(String(32), default="pending")
    created_at = Column(DateTime, default=_now)
    completed_at = Column(DateTime)
