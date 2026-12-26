from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import Optional, Any
from enum import Enum

class AgentType(str, Enum):
    tradingagents = "tradingagents"
    ai_hedge_fund = "ai_hedge_fund"
    vibe_trading = "vibe_trading"
    finrobot = "finrobot"
    freqai = "freqai"
    qlib = "qlib"
    nautilus = "nautilus"
    hummingbot = "hummingbot"
    octobot = "octobot"
    jesse = "jesse"
    nofx = "nofx"
    atlas = "atlas"
    finrl = "finrl"
    custom = "custom"

class AgentStatus(str, Enum):
    idle = "idle"
    paper = "paper"
    live = "live"
    error = "error"
    starting = "starting"
    stopping = "stopping"

class AgentCreate(BaseModel):
    name: str
    agent_type: AgentType
    config: Optional[dict] = {}
    auto_start: bool = False

class AgentUpdate(BaseModel):
    name: Optional[str] = None
    config: Optional[dict] = None
    status: Optional[AgentStatus] = None

class AgentResponse(BaseModel):
    id: UUID
    name: str
    type: AgentType
    status: AgentStatus
    config: dict
    performance: dict
    last_signal: Optional[dict]
    last_run: Optional[datetime]
    total_trades: int
    win_rate: Optional[float]
    sharpe: Optional[float]
    max_drawdown: Optional[float]
    created_at: datetime
    updated_at: datetime

class AgentSignal(BaseModel):
    agent_id: UUID
    symbol: str
    signal: dict
    timestamp: datetime

class AgentPerformance(BaseModel):
    agent_id: UUID
    period: str
    total_trades: int
    win_rate: float
    sharpe: float
    max_drawdown: float
    performance: dict