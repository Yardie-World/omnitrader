"""Broker execution abstractions.

A uniform async interface over paper trading, Alpaca and CCXT exchanges so the
rest of the platform can place/cancel orders and reconcile positions without
knowing the venue.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class OrderRequest:
    symbol: str
    side: str                      # "buy" | "sell"
    quantity: float
    order_type: str = "market"     # market | limit | stop | stop_limit | trailing_stop (advanced: paper only)
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    trail_percent: Optional[float] = None
    asset_class: str = "stock"
    client_order_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OrderResult:
    status: str                    # filled | new | rejected | canceled
    symbol: str
    side: str
    quantity: float
    filled_quantity: float = 0.0
    avg_fill_price: float = 0.0
    broker_order_id: Optional[str] = None
    reason: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_filled(self) -> bool:
        return self.status == "filled" and self.filled_quantity > 0


@dataclass
class AccountSnapshot:
    cash: float
    equity: float
    buying_power: float
    currency: str = "USD"
    broker: str = "paper"


@dataclass
class PositionSnapshot:
    symbol: str
    quantity: float
    avg_price: float
    current_price: float
    market_value: float
    unrealized_pnl: float
    side: str = "long"
    asset_class: str = "stock"


class Broker(ABC):
    name: str = "broker"

    @abstractmethod
    async def submit_order(self, req: OrderRequest) -> OrderResult: ...

    @abstractmethod
    async def cancel_order(self, order_id: str) -> bool: ...

    @abstractmethod
    async def get_account(self) -> AccountSnapshot: ...

    @abstractmethod
    async def get_positions(self) -> List[PositionSnapshot]: ...

    async def list_orders(self) -> List[Dict[str, Any]]:
        return []

    async def get_order(self, order_id: str) -> Dict[str, Any]:
        """Return the latest state of an order (for lifecycle polling)."""
        return {}

    async def close(self) -> None:  # pragma: no cover - optional cleanup
        return None
