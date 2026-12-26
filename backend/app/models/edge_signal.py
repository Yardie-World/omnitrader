from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, UniqueConstraint

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now


class EdgeSignal(Base):
    """Live AI Edge prediction record, graded after ``horizon_bars`` bars."""

    __tablename__ = "edge_signals"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "symbol", "interval", "horizon_bars", "bar_time", "action",
            name="uq_edge_signal_bar",
        ),
    )

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    interval = Column(String(8), nullable=False)
    horizon_bars = Column(Integer, default=5)
    action = Column(String(8), nullable=False)  # BUY / SELL
    price = Column(Float, default=0.0)          # entry price at signal bar
    confidence = Column(Float, default=0.0)
    score = Column(Float, default=0.0)
    checks_passed = Column(Integer, default=0)
    checks_total = Column(Integer, default=0)
    bar_time = Column(DateTime, nullable=True, index=True)
    status = Column(String(12), default="open", index=True)  # open / hit / miss / void
    outcome_price = Column(Float, nullable=True)
    outcome_pct = Column(Float, nullable=True)  # signed in the signal's direction
    evaluated_at = Column(DateTime, nullable=True)
    # NOTE: named extra_data (not "metadata", reserved by SQLAlchemy).
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=_now)
