"""Optional QuantStats integration.

Delegates metric computation to :mod:`app.services.analytics` (always available)
and, when QuantStats is installed, produces an HTML tearsheet on request.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import pandas as pd

from app.services import analytics

logger = logging.getLogger(__name__)


class QuantStatsAnalytics:
    def analyze_returns(self, returns: pd.Series, benchmark: Optional[pd.Series] = None) -> Dict[str, Any]:
        if returns is None or len(returns) == 0:
            return {}
        returns = returns.astype(float).fillna(0.0)
        equity = (1 + returns).cumprod()
        stats = analytics.summarize(returns, equity, [])
        stats["skew"] = round(float(returns.skew()), 3)
        stats["kurtosis"] = round(float(returns.kurtosis()), 3)
        if benchmark is not None and len(benchmark):
            benchmark = benchmark.astype(float).reindex(returns.index).fillna(0.0)
            cov = returns.cov(benchmark)
            var = benchmark.var()
            stats["beta"] = round(float(cov / var), 3) if var > 0 else 0.0
            stats["alpha_pct"] = round(float((returns.mean() - stats["beta"] * benchmark.mean()) * 252 * 100), 2)
        try:
            monthly = returns.resample("ME").apply(lambda x: (1 + x).prod() - 1)
            stats["monthly_returns"] = {str(k)[:7]: round(float(v) * 100, 2) for k, v in monthly.items()}
        except Exception:
            stats["monthly_returns"] = {}
        return stats

    def generate_tearsheet(self, returns: pd.Series, output_path: str, benchmark: Optional[pd.Series] = None):
        try:
            import quantstats as qs

            qs.extend_pandas()
            qs.reports.html(returns, benchmark, output=output_path, title="OmniTrader Portfolio Analytics")
            return output_path
        except Exception as exc:  # pragma: no cover
            logger.warning("QuantStats not available: %s", exc)
            return None
