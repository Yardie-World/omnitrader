from pydantic import BaseModel
from typing import Dict, List, Optional

class PortfolioAnalytics(BaseModel):
    total_value: float
    total_pnl: float
    pnl_pct: float
    positions: int
    trades: int
    sharpe: Optional[float]
    sortino: Optional[float]
    max_drawdown: Optional[float]
    win_rate: Optional[float]
    cagr: Optional[float]
    volatility: Optional[float]

class PortfolioOptimizationRequest(BaseModel):
    method: str  # "mean_variance", "hrp", "black_litterman"
    assets: List[str]
    start_date: str
    end_date: str
    risk_free_rate: float = 0.02
    target_return: Optional[float] = None
    views: Optional[Dict[str, float]] = None
    view_confidences: Optional[List[float]] = None