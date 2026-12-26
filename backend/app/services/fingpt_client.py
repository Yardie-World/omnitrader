"""FinGPT-style forecasting facade.

Derives the forecast from the local hybrid engine and FinBERT sentiment. It
never returns random values and never claims an LLM it did not actually call.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Dict

from app.services.finbert_pipeline import get_pipeline
from app.services.local_engine import analyze_symbol

logger = logging.getLogger(__name__)


class FinGPTClient:
    async def generate_forecast(self, symbol: str, prompt: str = "", model: str = "fingpt-7b") -> Dict[str, Any]:
        analysis = await analyze_symbol(symbol, {})
        action = analysis.get("action", "HOLD")
        forecast = {"BUY": "bullish", "SELL": "bearish"}.get(action, "neutral")
        reasoning = prompt or analysis.get("reasoning", "")
        return {
            "symbol": symbol.upper(),
            "forecast": forecast,
            "action": action,
            "confidence": analysis.get("confidence", 0.0),
            "score": analysis.get("score", 0.0),
            "reasoning": reasoning,
            # The forecast is produced locally; report that honestly and keep the
            # caller's requested name separately.
            "model": "local-ensemble",
            "requested_model": model,
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def analyze_news(self, news_text: str, symbol: str) -> Dict[str, Any]:
        result = await asyncio.to_thread(get_pipeline().analyze_text, news_text)
        return {
            "symbol": symbol.upper(),
            "sentiment": result["label"].lower(),
            "score": result["score"],
            "compound": result["compound"],
            "text_preview": news_text[:200],
            "timestamp": datetime.utcnow().isoformat(),
        }

    async def close(self) -> None:
        return None
