from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from enum import Enum

class TradeSide(str, Enum):
    buy = "buy"
    sell = "sell"

class TradeResponse(BaseModel):
    id: UUID
    position_id: UUID
    asset: str
    side: TradeSide
    quantity: float
    price: float
    fee: float
    pnl: float
    exchange: str | None
    executed_at: datetime