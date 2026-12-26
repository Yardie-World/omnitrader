"""Run the OmniTrader AI engine demonstration.

Convenience wrapper so `python scripts/demo.py` works from the repo root.
"""
import runpy
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

runpy.run_module("scripts.demo", run_name="__main__")
