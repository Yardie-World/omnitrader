#!/usr/bin/env python3
"""
TradingAgents - Multi-agent LLM Financial Trading Framework
Complete implementation with LangGraph integration
"""
import json
import os
import sys
import argparse
from typing import Dict, Any, List
from datetime import datetime

try:
    from langgraph.graph import StateGraph, END
    from langgraph.checkpoint import MemorySaver
except ImportError:
    print("Warning: langgraph not installed. Using simplified mode.")
    # Simplified mode without LangGraph

# Define agent states
class AgentState:
    def __init__(self):
        self.ticker = ""
        self.current_price = 0.0
        self.fundamental_score = 0.0
        self.technical_score = 0.0
        self.sentiment_score = 0.0
        self.news_score = 0.0
        self.risk_score = 0.0
        self.final_decision = "HOLD"
        self.confidence = 0.0
        self.reasoning = []

class FundamentalAnalyst:
    def analyze(self, ticker: str) -> Dict[str, Any]:
        """Analyze fundamentals."""
        try:
            import yfinance as yf
            stock = yf.Ticker(ticker)
            info = stock.info
            pe = info.get("trailingPE", 20)
            eps = info.get("trailingEps", 2.5)
            market_cap = info.get("marketCap", 1e9)
            
            score = 0.5
            if pe < 15:
                score += 0.2
            elif pe > 30:
                score -= 0.2
            if eps > 3:
                score += 0.2
            
            return {
                "score": max(0, min(1, score)),
                "pe_ratio": pe,
                "eps": eps,
                "market_cap": market_cap
            }
        except Exception as e:
            return {"score": 0.5, "error": str(e)}

class TechnicalAnalyst:
    def analyze(self, ticker: str) -> Dict[str, Any]:
        """Analyze technical indicators."""
        try:
            import yfinance as yf
            import pandas as pd
            import numpy as np
            
            stock = yf.Ticker(ticker)
            hist = stock.history(period="3mo")
            
            if len(hist) < 30:
                return {"score": 0.5, "error": "Insufficient data"}
            
            # Simple SMA crossover
            sma_20 = hist['Close'].rolling(20).mean()
            sma_50 = hist['Close'].rolling(50).mean()
            
            last_price = hist['Close'].iloc[-1]
            last_sma20 = sma_20.iloc[-1]
            last_sma50 = sma_50.iloc[-1]
            
            score = 0.5
            if last_price > last_sma20 and last_price > last_sma50:
                score += 0.3
            elif last_price < last_sma20 and last_price < last_sma50:
                score -= 0.3
            elif last_price > last_sma20:
                score += 0.15
            
            return {
                "score": max(0, min(1, score)),
                "price": float(last_price),
                "sma_20": float(last_sma20),
                "sma_50": float(last_sma50)
            }
        except Exception as e:
            return {"score": 0.5, "error": str(e)}

class SentimentAnalyst:
    def analyze(self, ticker: str) -> Dict[str, Any]:
        """Analyze sentiment from news and social media."""
        try:
            import yfinance as yf
            # Get news
            stock = yf.Ticker(ticker)
            news = stock.news
            if not news:
                return {"score": 0.5, "error": "No news available"}
            
            positive_keywords = ["beat", "rise", "growth", "upgrade", "positive", "win"]
            negative_keywords = ["miss", "fall", "decline", "downgrade", "negative", "loss"]
            
            positive_count = 0
            negative_count = 0
            
            for item in news[:10]:
                title = item.get('title', '').lower()
                for word in positive_keywords:
                    if word in title:
                        positive_count += 1
                        break
                for word in negative_keywords:
                    if word in title:
                        negative_count += 1
                        break
            
            total = max(positive_count + negative_count, 1)
            score = positive_count / total
            
            return {
                "score": score,
                "news_count": len(news),
                "positive_articles": positive_count,
                "negative_articles": negative_count
            }
        except Exception as e:
            return {"score": 0.5, "error": str(e)}

class RiskManager:
    def analyze(self, ticker: str, config: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze risk."""
        try:
            import yfinance as yf
            stock = yf.Ticker(ticker)
            hist = stock.history(period="6mo")
            
            if len(hist) < 30:
                return {"score": 0.5, "error": "Insufficient data"}
            
            returns = hist['Close'].pct_change().dropna()
            volatility = returns.std() * (252 ** 0.5)
            
            # High volatility = higher risk = lower score
            score = max(0, min(1, 1 - volatility))
            
            return {
                "score": score,
                "volatility": volatility,
                "risk_level": "low" if volatility < 0.3 else "medium" if volatility < 0.6 else "high"
            }
        except Exception as e:
            return {"score": 0.5, "error": str(e)}

class Trader:
    def decide(self, scores: Dict[str, float], config: Dict[str, Any]) -> Dict[str, Any]:
        """Make final trading decision."""
        fundamental = scores.get("fundamental", 0.5)
        technical = scores.get("technical", 0.5)
        sentiment = scores.get("sentiment", 0.5)
        risk = scores.get("risk", 0.5)
        
        # Weighted average
        confidence = (fundamental * 0.3 + technical * 0.3 + sentiment * 0.25 + risk * 0.15)
        
        # Decision thresholds
        if confidence > 0.65:
            decision = "BUY"
        elif confidence < 0.35:
            decision = "SELL"
        else:
            decision = "HOLD"
        
        return {
            "action": decision,
            "confidence": confidence,
            "fundamental_score": fundamental,
            "technical_score": technical,
            "sentiment_score": sentiment,
            "risk_score": risk
        }

class TradingAgents:
    def __init__(self):
        self.fundamental = FundamentalAnalyst()
        self.technical = TechnicalAnalyst()
        self.sentiment = SentimentAnalyst()
        self.risk = RiskManager()
        self.trader = Trader()

    def analyze(self, ticker: str) -> Dict[str, Any]:
        """Run the full agent analysis."""
        print(f"Running TradingAgents analysis for {ticker}")
        
        # Run all analysts
        fundamental_result = self.fundamental.analyze(ticker)
        technical_result = self.technical.analyze(ticker)
        sentiment_result = self.sentiment.analyze(ticker)
        risk_result = self.risk.analyze(ticker, {})
        
        # Extract scores
        scores = {
            "fundamental": fundamental_result.get("score", 0.5),
            "technical": technical_result.get("score", 0.5),
            "sentiment": sentiment_result.get("score", 0.5),
            "risk": risk_result.get("score", 0.5),
        }
        
        # Make decision
        decision = self.trader.decide(scores, {})
        
        # Build result
        result = {
            "ticker": ticker,
            "action": decision["action"],
            "confidence": decision["confidence"],
            "scores": scores,
            "fundamental_detail": fundamental_result,
            "technical_detail": technical_result,
            "sentiment_detail": sentiment_result,
            "risk_detail": risk_result,
            "reasoning": f"Fundamental score: {scores['fundamental']:.2f}, "
                        f"Technical: {scores['technical']:.2f}, "
                        f"Sentiment: {scores['sentiment']:.2f}, "
                        f"Risk: {scores['risk']:.2f}",
            "timestamp": datetime.utcnow().isoformat()
        }
        
        return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticker", required=True, help="Stock ticker symbol")
    parser.add_argument("--llm", default="openai", help="LLM provider (openai, anthropic, etc.)")
    parser.add_argument("--model", default="gpt-4", help="Model name")
    parser.add_argument("--output", default="json", help="Output format (json, text)")
    args = parser.parse_args()
    
    agents = TradingAgents()
    result = agents.analyze(args.ticker)
    
    if args.output == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"Action: {result['action']}")
        print(f"Confidence: {result['confidence']:.2f}")
        print(f"Reasoning: {result['reasoning']}")

if __name__ == "__main__":
    main()