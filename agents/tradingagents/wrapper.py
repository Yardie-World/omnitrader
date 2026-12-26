#!/usr/bin/env python3
"""Thin adapter around the bundled TradingAgents research runner.

This mirrors what the backend's ``TradingAgentsService`` does in external mode.
By default the backend uses its built-in engine, so this is only needed when
``USE_EXTERNAL_AGENTS=true``.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any, Dict

TRADINGAGENTS_PATH = os.getenv("TRADINGAGENTS_PATH", os.path.dirname(os.path.abspath(__file__)))
_SYMBOL_RE = re.compile(r"^[A-Z0-9.\-/]{1,20}$")


def _validate(ticker: str) -> str:
    cleaned = ticker.upper().strip()
    if not _SYMBOL_RE.match(cleaned):
        raise ValueError(f"Invalid ticker symbol: {ticker!r}")
    return cleaned


def run_debate(ticker: str, llm: str = "openai", model: str = "gpt-4") -> Dict[str, Any]:
    ticker = _validate(ticker)
    cmd = [
        sys.executable, os.path.join(TRADINGAGENTS_PATH, "main.py"),
        "--ticker", ticker,
        "--llm", llm,
        "--model", model,
        "--output", "json",
    ]
    result = subprocess.run(cmd, cwd=TRADINGAGENTS_PATH, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"TradingAgents error: {result.stderr[:400]}")
    return json.loads(result.stdout)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--ticker", required=True)
    parser.add_argument("--llm", default="openai")
    parser.add_argument("--model", default="gpt-4")
    args = parser.parse_args()
    print(json.dumps(run_debate(args.ticker, args.llm, args.model), indent=2))
