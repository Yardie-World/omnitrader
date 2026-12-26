from sqlalchemy import JSON, Column, DateTime, Float, String

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class Sentiment(Base):
    __tablename__ = "sentiment_analyses"

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    asset = Column(String(32), nullable=False, index=True)
    source = Column(String(64), nullable=False)
    text = Column(String(1000))
    label = Column(String(32))
    score = Column(Float)
    compound = Column(Float)
    # NOTE: named extra_data (not "metadata", which is reserved by SQLAlchemy).
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_now)
