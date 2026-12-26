from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import Optional

class SentimentRequest(BaseModel):
    asset: str
    text: str
    source: str = "user_input"

class SentimentResponse(BaseModel):
    id: UUID
    asset: str
    text: str
    label: str
    score: float
    compound: float
    created_at: datetime