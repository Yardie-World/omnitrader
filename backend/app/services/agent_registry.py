"""Registry mapping agent types to their service implementations.

Every agent type resolves to a working service.  Types that wrap an external
open-source framework degrade gracefully to the built-in engine when the
external dependency/service is not configured.
"""
from __future__ import annotations

from typing import Dict, Optional, Type

from app.services.ai_hedge_fund import AIHedgeFundService
from app.services.base import BaseService
from app.services.ensemble import EnsembleService, FinRLService
from app.services.finrobot import FinRobotService
from app.services.freqtrade_client import FreqtradeClient
from app.services.hummingbot_client import HummingbotClient
from app.services.jesse_client import JesseClient
from app.services.nautilus_adapter import NautilusAdapter
from app.services.octobot_client import OctobotClient
from app.services.qlib_engine import QlibEngine
from app.services.trading_agents import TradingAgentsService
from app.services.vibe_trading import VibeTradingService

# type -> (service class, human label, description)
_REGISTRY: Dict[str, tuple[Type[BaseService], str, str]] = {
    "ensemble": (EnsembleService, "OmniTrader Ensemble", "Built-in multi-factor ensemble (recommended, always available)"),
    "tradingagents": (TradingAgentsService, "TradingAgents", "Multi-agent LLM research framework (LangGraph-style)"),
    "ai_hedge_fund": (AIHedgeFundService, "AI Hedge Fund", "Value + momentum agent ensemble"),
    "vibe_trading": (VibeTradingService, "Vibe Trading", "Sentiment/flow driven agent"),
    "finrobot": (FinRobotService, "FinRobot", "Autonomous financial analysis agent"),
    "freqai": (FreqtradeClient, "FreqAI (Freqtrade)", "Adaptive ML strategy engine"),
    "qlib": (QlibEngine, "Qlib", "Alpha discovery + factor backtesting"),
    "finrl": (FinRLService, "FinRL", "Reinforcement-learning trading agent"),
    "nautilus": (NautilusAdapter, "NautilusTrader", "High-performance execution engine"),
    "hummingbot": (HummingbotClient, "Hummingbot", "Market-making / execution bot"),
    "octobot": (OctobotClient, "OctoBot", "Automated trading bot"),
    "jesse": (JesseClient, "Jesse", "Strategy research + backtesting"),
    "nofx": (EnsembleService, "NOFX", "Signal aggregation"),
    "atlas": (EnsembleService, "Atlas", "Portfolio construction"),
    "custom": (EnsembleService, "Custom", "User-defined local strategy"),
}


class AgentRegistry:
    @classmethod
    def get_available_types(cls) -> list:
        return list(_REGISTRY.keys())

    @classmethod
    def get_service(cls, agent_type: str) -> Optional[BaseService]:
        entry = _REGISTRY.get(agent_type)
        if entry:
            return entry[0]()
        return None

    @classmethod
    def describe(cls) -> list:
        return [
            {"type": t, "label": label, "description": desc}
            for t, (_, label, desc) in _REGISTRY.items()
        ]

    @classmethod
    async def initialize(cls):
        return None
