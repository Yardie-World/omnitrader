from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import List, Optional, Any

class BacktestRequest(BaseModel):
    name: str
    engine: str
    strategy: str
    start_date: str
    end_date: str
    initial_capital: float = 100000.0
    assets: List[str]
    params: Optional[dict] = {}

class BacktestResponse(BaseModel):
    id: UUID
    name: str
    engine: str
    strategy: str
    start_date: str
    end_date: str
    initial_capital: float
    status: str
    result: Optional[dict]
    created_at: datetime
    completed_at: Optional[datetime]