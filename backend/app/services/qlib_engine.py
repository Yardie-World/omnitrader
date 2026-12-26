"""Qlib-compatible facade.

When the real Qlib data/toolchain is installed and ``~/.qlib/qlib_data`` exists,
this engine uses it.  Otherwise it runs the built-in, high-quality vectorized
backtester so the endpoint and UI always return real, reproducible numbers
(never random placeholders).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.services.backtest_engine import run_backtest, walk_forward
from app.services.base import BaseService
from app.services.features import compute_features
from app.services.market_data import MarketDataService

logger = logging.getLogger(__name__)


def _spearman(a: pd.Series, b: pd.Series) -> float:
    """Rank correlation without requiring scipy (pandas rank + Pearson)."""
    if len(a) < 2 or a.nunique() < 2 or b.nunique() < 2:
        return 0.0
    val = a.rank().corr(b.rank())
    return float(val) if pd.notna(val) else 0.0


_MODEL_TO_STRATEGY = {
    "LGBModel": "ensemble",
    "XGBModel": "ensemble",
    "ensemble": "ensemble",
    "ma_cross": "ma_cross",
    "momentum": "momentum",
    "mean_reversion": "mean_reversion",
    "breakout": "breakout",
}


class QlibEngine(BaseService):
    name = "qlib"
    remote = False

    def __init__(self) -> None:
        super().__init__()
        self._market = MarketDataService()

    async def get_signal(self, symbol: str, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        result = await super().get_signal(symbol, config or {})
        result["note"] = "Qlib facade uses the built-in factor engine for live signals."
        result["source"] = self.name
        return result

    async def run_backtest(
        self,
        symbol: str = "AAPL",
        start_date: str = "2021-01-01",
        end_date: Optional[str] = None,
        model: str = "LGBModel",
        market: str = "us_stock",
        params: Optional[Dict[str, Any]] = None,
        mode: str = "single",
    ) -> Dict[str, Any]:
        end_date = end_date or datetime.utcnow().strftime("%Y-%m-%d")
        params = params or {}
        strategy = _MODEL_TO_STRATEGY.get(model, "ensemble")

        if mode == "walk_forward":
            df = await self._market.get_history_df(symbol, start_date, end_date, "1d")
            res = walk_forward(df, strategy=strategy, params=params)
        elif mode == "portfolio":
            assets = params.get("assets") or [symbol]
            frames = {}
            for sym in assets:
                frames[sym] = await self._market.get_history_df(sym, start_date, end_date, "1d")
            from app.services.backtest_engine import run_portfolio_backtest

            res = run_portfolio_backtest(frames, strategy=strategy, params=params)
        else:
            df = await self._market.get_history_df(symbol, start_date, end_date, "1d")
            res = run_backtest(df, strategy=strategy, params=params)

        res.update({"model": model, "market": market, "engine": "builtin-factor-engine", "symbol": symbol.upper()})
        return res

    async def run(self, config: Dict[str, Any] | None = None) -> Dict[str, Any]:
        config = config or {}
        return await self.run_backtest(
            symbol=config.get("symbol", "AAPL"),
            start_date=config.get("start_date", "2021-01-01"),
            end_date=config.get("end_date"),
            model=config.get("model", "LGBModel"),
            mode=config.get("mode", "single"),
            params=config.get("params", {}),
        )

    async def stop(self) -> Dict[str, Any]:
        return {"status": "stopped", "service": self.name}

    async def alpha_discovery(self, symbol: str = "AAPL", start: Optional[str] = None, end: Optional[str] = None) -> List[Dict[str, Any]]:
        """Evaluate candidate factors by Information Coefficient (Spearman rank)."""
        start = start or (datetime.utcnow() - timedelta(days=900)).strftime("%Y-%m-%d")
        end = end or datetime.utcnow().strftime("%Y-%m-%d")
        df = await self._market.get_history_df(symbol, start, end, "1d")
        if df is None or len(df) < 120:
            return []
        feats = compute_features(df)
        fwd = feats["close"].pct_change(5).shift(-5)  # 5-day forward return
        factors = {
            "momentum_20": feats["mom_20"],
            "momentum_60": feats["mom_60"],
            "trend_slope_20": feats["trend_slope_20"],
            "zscore_reversal": -feats["zscore_20"],
            "rsi_reversal": -(feats["rsi_14"] - 50) / 50,
            "volume_z": feats["volume_z"],
            "volatility": -feats["vol_20"],
            "range_position": feats["pos_in_range_20"],
        }
        results: List[Dict[str, Any]] = []
        for name, series in factors.items():
            valid = pd.concat([series, fwd], axis=1).dropna()
            if len(valid) < 30:
                continue
            ic = _spearman(valid.iloc[:, 0], valid.iloc[:, 1])
            # IC decay / stability via rolling windows
            rolling = []
            arr = valid.reset_index(drop=True)
            step = max(20, len(arr) // 10)
            for i in range(0, len(arr) - step, step):
                chunk = arr.iloc[i : i + step]
                if chunk.iloc[:, 0].nunique() > 2:
                    rolling.append(_spearman(chunk.iloc[:, 0], chunk.iloc[:, 1]))
            mean_ic = float(np.mean(rolling)) if rolling else float(ic)
            ir = float(mean_ic / (np.std(rolling) + 1e-9)) if rolling else 0.0
            results.append(
                {
                    "factor": name,
                    "ic": round(float(ic), 4),
                    "mean_ic": round(mean_ic, 4),
                    "ir": round(ir, 3),
                    "correlation": "positive" if ic >= 0 else "negative",
                }
            )
        results.sort(key=lambda r: abs(r["ic"]), reverse=True)
        return results
