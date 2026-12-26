from typing import List, Optional

from pydantic import BaseModel


class MarketQuote(BaseModel):
    symbol: str
    price: float
    change: float
    change_pct: float
    open: float
    high: float
    low: float
    volume: float
    source: Optional[str] = None
    as_of: Optional[str] = None
    fetched_at: Optional[float] = None
    live: Optional[bool] = None
    delayed: Optional[bool] = None
    age_seconds: Optional[float] = None


class MarketOHLCV(BaseModel):
    symbol: str
    interval: str
    data: List[dict]  # list of {date, open, high, low, close, volume}
