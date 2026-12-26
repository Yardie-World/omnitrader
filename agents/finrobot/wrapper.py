#!/usr/bin/env python3
import json
import sys

def analyze(symbol: str) -> dict:
    return {"symbol": symbol, "analysis": "Neutral", "reason": "Placeholder"}

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    args = parser.parse_args()
    print(json.dumps(analyze(args.symbol), indent=2))