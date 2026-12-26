"""Lightweight model registry.

Persists trained ML meta-models (scaler + coefficients + metadata) as JSON under
``data/models`` and exposes listing/loading. Keeps experiment history without a
heavy MLflow dependency.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.config import DATA_DIR

MODELS_DIR = DATA_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)


def _path(name: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
    return str(MODELS_DIR / f"{safe}.json")


def save_model(name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = {**payload, "name": name, "saved_at": datetime.utcnow().isoformat()}
    with open(_path(name), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    return payload


def load_model(name: str) -> Optional[Dict[str, Any]]:
    try:
        with open(_path(name), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        # Missing, unreadable or corrupt model file -> treated as not found.
        return None


def list_models() -> List[Dict[str, Any]]:
    out = []
    for p in sorted(MODELS_DIR.glob("*.json")):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            out.append({
                "name": data.get("name", p.stem),
                "symbol": data.get("symbol"),
                "horizon": data.get("horizon"),
                "metrics": data.get("metrics"),
                "saved_at": data.get("saved_at"),
                "features": list((data.get("coefficients") or {}).keys()),
            })
        except Exception:
            continue
    return out


def train_and_register_sync(symbol: str, horizon: int = 5, n_splits: int = 6) -> Dict[str, Any]:
    """Synchronous wrapper for CLI/scripts (runs its own event loop)."""
    import asyncio

    return asyncio.run(train_and_register_async(symbol, horizon, n_splits))


async def train_and_register_async(symbol: str, horizon: int = 5, n_splits: int = 6) -> Dict[str, Any]:
    from datetime import date, timedelta

    from app.services import ml_model
    from app.services.market_data import MarketDataService

    end = date.today()
    start = end - timedelta(days=8 * 365)
    df = await MarketDataService().get_history_df(symbol, start.isoformat(), end.isoformat(), "1d")
    scaler, model = ml_model.fit_full(df, horizon)
    metrics = ml_model.evaluate(df, horizon=horizon, n_splits=n_splits)
    payload = {
        "symbol": symbol.upper(),
        "horizon": horizon,
        "features": ml_model.FEATURE_COLUMNS,
        "scaler_mean": list(map(float, scaler.mean_)),
        "scaler_std": list(map(float, scaler.std_)),
        "coefficients": model.feature_importance(ml_model.FEATURE_COLUMNS),
        "bias": float(model.b),
        "metrics": metrics,
    }
    return save_model(f"ml_{symbol.upper().replace('/', '_')}_h{horizon}", payload)
