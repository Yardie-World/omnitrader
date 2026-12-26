from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from enum import Enum

class AssetClass(str, Enum):
    stock = "stock"
    crypto = "crypto"
    forex = "forex"
    commodity = "commodity"
    prediction = "prediction"

class Side(str, Enum):
    long = "long"
    short = "short"

class PositionCreate(BaseModel):
    asset: str
    asset_class: AssetClass
    side: Side
    quantity: float
    entry_price: float
    stop_loss: float | None = None
    take_profit: float | None = None
    leverage: float = 1.0
    exchange: str | None = None
    agent_id: str | None = None

class PositionUpdate(BaseModel):
    stop_loss: float | None
    take_profit: float | None
    quantity: float | None

class PositionResponse(BaseModel):
    id: UUID
    asset: str
    asset_class: AssetClass
    side: Side
    quantity: float
    entry_price: float
    current_price: float | None
    unrealized_pnl: float
    realized_pnl: float
    stop_loss: float | None
    take_profit: float | None
    leverage: float
    exchange: str | None
    is_open: bool
    opened_at: datetime