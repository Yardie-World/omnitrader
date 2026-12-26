"""Seed the database. Works from the repo root or the backend directory."""
import runpy
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

runpy.run_module("scripts.seed_db", run_name="__main__")
