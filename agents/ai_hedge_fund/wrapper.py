#!/usr/bin/env python3
import subprocess
import json
import os
import sys

AI_HF_PATH = os.getenv("AI_HEDGE_FUND_PATH", "/app/agents/ai_hedge_fund")

def analyze(ticker: str, show_reasoning: bool = True) -> Dict:
    if not ticker.isalnum() and not all(c in ".-" for c in ticker):
        raise ValueError("Invalid ticker")
    cmd = [
        sys.executable, "src/main.py",
        "--ticker", ticker,
        "--show-reasoning", str(show_reasoning).lower(),
    ]
    result = subprocess.run(
        cmd,
        cwd=AI_HF_PATH,
        capture_output=True,
        text=True,
        timeout=300
    )
    if result.returncode != 0:
        raise RuntimeError(f"ai-hedge-fund error: {result.stderr}")
    return {"ticker": ticker, "output": result.stdout, "status": "success"}

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticker", required=True)
    args = parser.parse_args()
    print(json.dumps(analyze(args.ticker), indent=2))