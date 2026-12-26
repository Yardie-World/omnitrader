"""All-market scanner for AI agents.

Scans curated symbols across every supported market class (stocks, ETFs,
crypto, forex, indices, commodities) plus prediction markets, using the
agent's own signal service.  Read-only: nothing here places orders or writes
account state.

Design constraints:

* bounded concurrency (``SCAN_CONCURRENCY``) and per-symbol timeout so one
  slow upstream cannot stall the whole scan,
* curated catalog symbols plus explicitly validated user symbols,
* prediction markets are scored with a transparent probability heuristic
  (implied YES probability >= 60% -> BUY, <= 40% -> SELL, else HOLD),
* failures are reported per symbol instead of aborting the scan.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from app.services.chart_data import CATALOG_GROUPS
from app.services.market_data import MarketDataService

logger = logging.getLogger(__name__)

DEFAULT_SCAN_LIMIT = 24
MAX_SCAN_LIMIT = 48
SCAN_CONCURRENCY = 4
SYMBOL_TIMEOUT_SECONDS = 25.0
PREDICTION_TIMEOUT_SECONDS = 10.0

PREDICTION_CATEGORY = "prediction"
MARKET_CATEGORIES: List[str] = ["stocks", "etf", "crypto", "forex", "indices", "commodities"]
SCAN_CATEGORIES: List[str] = [*MARKET_CATEGORIES, PREDICTION_CATEGORY]

CATEGORY_DISPLAY: Dict[str, str] = {
    "stocks": "Stocks",
    "etf": "ETFs",
    "crypto": "Crypto",
    "forex": "Forex",
    "indices": "Indices",
    "commodities": "Commodities",
    "prediction": "Prediction markets",
}

_CATEGORY_DESCRIPTIONS: Dict[str, str] = {
    "stocks": "US and global large-cap equities.",
    "etf": "Broad-market, sector, commodity and leveraged ETFs.",
    "crypto": "Major crypto/USDT pairs (curated spot markets).",
    "forex": "Major, cross and metals FX pairs.",
    "indices": "Global equity indices and volatility benchmarks.",
    "commodities": "Metals, energy and agricultural futures.",
    "prediction": "Event contracts scored from implied YES probability.",
}

_CATEGORY_ALIASES: Dict[str, str] = {
    "stock": "stocks",
    "equities": "stocks",
    "equity": "stocks",
    "etfs": "etf",
    "fx": "forex",
    "index": "indices",
    "commodity": "commodities",
    "predictions": "prediction",
    "prediction_markets": "prediction",
    "event": "prediction",
}

_CATALOG_INDEX: Dict[str, tuple[str, str]] = {
    symbol: (category, name)
    for category, rows in CATALOG_GROUPS.items()
    for symbol, name in rows
}
_CLASS_TO_CATEGORY = {
    "stock": "stocks",
    "etf": "etf",
    "crypto": "crypto",
    "forex": "forex",
    "index": "indices",
    "commodity": "commodities",
}

AnalyzeFn = Callable[[str, str], Awaitable[Dict[str, Any]]]


# --------------------------------------------------------------------------- #
# Categories / universe
# --------------------------------------------------------------------------- #
def normalize_categories(categories: Optional[Sequence[str]]) -> List[str]:
    """Normalize requested scan categories; empty means every category.

    Raises ``ValueError`` on an unknown category so the API can answer 400.
    """
    raw = [str(c).strip().lower() for c in (categories or []) if str(c).strip()]
    if not raw:
        return list(SCAN_CATEGORIES)
    expanded: List[str] = []
    for token in raw:
        if token == "all":
            expanded = list(SCAN_CATEGORIES)
            break
        cat = _CATEGORY_ALIASES.get(token, token)
        if cat not in SCAN_CATEGORIES:
            raise ValueError(f"Unknown scan category: {token}")
        if cat not in expanded:
            expanded.append(cat)
    return expanded or list(SCAN_CATEGORIES)


def category_for_symbol(symbol: str) -> str:
    sym = (symbol or "").strip().upper()
    entry = _CATALOG_INDEX.get(sym)
    if entry:
        return entry[0]
    return _CLASS_TO_CATEGORY.get(MarketDataService.classify(sym), "stocks")


def scan_universe() -> Dict[str, Any]:
    """Describe the categories and symbols available to the scanner."""
    categories: List[Dict[str, Any]] = []
    market_total = 0
    for cat in SCAN_CATEGORIES:
        if cat == PREDICTION_CATEGORY:
            categories.append(
                {
                    "id": cat,
                    "label": CATEGORY_DISPLAY[cat],
                    "description": _CATEGORY_DESCRIPTIONS[cat],
                    "count": None,
                    "sample": [],
                    "live_count": True,
                }
            )
            continue
        rows = CATALOG_GROUPS.get(cat, [])
        market_total += len(rows)
        categories.append(
            {
                "id": cat,
                "label": CATEGORY_DISPLAY[cat],
                "description": _CATEGORY_DESCRIPTIONS[cat],
                "count": len(rows),
                "sample": [sym for sym, _name in rows[:6]],
                "live_count": False,
            }
        )
    return {
        "categories": categories,
        "total_symbols": market_total,
        "default_limit": DEFAULT_SCAN_LIMIT,
        "max_limit": MAX_SCAN_LIMIT,
        "concurrency": SCAN_CONCURRENCY,
        "symbol_timeout_seconds": SYMBOL_TIMEOUT_SECONDS,
    }


def _target(symbol: str, name: str, category: str) -> Dict[str, Any]:
    return {
        "symbol": symbol,
        "name": name or symbol,
        "category": category,
        "asset_class": MarketDataService.classify(symbol),
        "kind": "market",
    }


def build_scan_targets(
    categories: Optional[Sequence[str]] = None,
    symbols: Optional[Sequence[str]] = None,
    limit: int = DEFAULT_SCAN_LIMIT,
    include_prediction_markets: bool = True,
) -> tuple[List[Dict[str, Any]], List[str], int]:
    """Return ``(market_targets, categories, prediction_slots)``.

    Explicit ``symbols`` win over catalog sampling.  Otherwise symbols are
    picked round-robin across the selected market categories so a single
    request covers every chosen market instead of filling up with stocks.
    """
    wanted = normalize_categories(categories)
    if not include_prediction_markets:
        wanted = [c for c in wanted if c != PREDICTION_CATEGORY]
    budget = max(1, min(int(limit or DEFAULT_SCAN_LIMIT), MAX_SCAN_LIMIT))

    explicit = [str(s).strip().upper() for s in (symbols or []) if str(s).strip()]
    if explicit:
        seen: set[str] = set()
        targets: List[Dict[str, Any]] = []
        for sym in explicit:
            clean = MarketDataService.validate_symbol(sym)
            if clean in seen:
                continue
            seen.add(clean)
            category, name = _CATALOG_INDEX.get(clean, (category_for_symbol(clean), clean))
            targets.append(_target(clean, name, category))
            if len(targets) >= MAX_SCAN_LIMIT:
                break
        return targets, wanted, 0

    prediction_requested = PREDICTION_CATEGORY in wanted
    market_cats = [c for c in wanted if c in MARKET_CATEGORIES and CATALOG_GROUPS.get(c)]
    prediction_slots = 0
    if prediction_requested:
        if market_cats:
            prediction_slots = max(1, min(6, budget // 6))
        else:
            prediction_slots = budget
    market_budget = max(0, budget - prediction_slots)

    targets = []
    if not market_cats:
        return targets, wanted, prediction_slots

    cursor = 0
    while len(targets) < market_budget:
        added = False
        for cat in market_cats:
            rows = CATALOG_GROUPS.get(cat) or []
            if cursor < len(rows):
                sym, name = rows[cursor]
                targets.append(_target(sym, name, cat))
                added = True
                if len(targets) >= market_budget:
                    break
        if not added:
            break
        cursor += 1
    return targets, wanted, prediction_slots


# --------------------------------------------------------------------------- #
# Prediction markets
# --------------------------------------------------------------------------- #
def _as_probability(value: Any) -> Optional[float]:
    try:
        prob = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(prob):
        return None
    # Some feeds quote cents (62) instead of fraction (0.62).
    if 1.0 < prob <= 100.0:
        prob = prob / 100.0
    return max(0.0, min(1.0, prob))


def _prediction_signal(market: Dict[str, Any]) -> Dict[str, Any]:
    prob = _as_probability(market.get("yes_price"))
    if prob is None:
        prob = 0.5
    edge = (prob - 0.5) * 2.0
    if prob >= 0.6:
        action = "BUY"
    elif prob <= 0.4:
        action = "SELL"
    else:
        action = "HOLD"
    confidence = round(min(1.0, abs(edge)), 4)
    question = str(market.get("question") or market.get("id") or "Prediction market")
    venue = str(market.get("venue") or "prediction")
    market_id = str(market.get("id") or question)[:64]
    return {
        "symbol": market_id.upper()[:32],
        "asset_class": "prediction",
        "action": action,
        "confidence": confidence,
        "score": round(edge, 4),
        "price": round(prob, 4),
        "source": "prediction_market_heuristic",
        "reasoning": (
            f"Implied YES probability {prob * 100:.0f}% ({venue}) for: {question}. "
            "Heuristic: >=60% BUY, <=40% SELL, otherwise HOLD."
        ),
        "as_of": datetime.now(timezone.utc).isoformat(),
        "market": {
            "id": market.get("id"),
            "venue": venue,
            "question": question,
            "category": market.get("category"),
            "yes_price": round(prob, 4),
            "no_price": _as_probability(market.get("no_price")),
            "volume": market.get("volume"),
            "liquidity": market.get("liquidity"),
        },
    }


def _prediction_row(market: Dict[str, Any]) -> Dict[str, Any]:
    signal = _prediction_signal(market)
    question = str(market.get("question") or market.get("id") or "Prediction market")
    return {
        "symbol": signal["symbol"],
        "name": question,
        "question": question,
        "market_id": market.get("id"),
        "venue": market.get("venue"),
        "yes_price": signal["market"]["yes_price"],
        "no_price": signal["market"]["no_price"],
        "category": PREDICTION_CATEGORY,
        "asset_class": "prediction",
        "action": signal["action"],
        "confidence": signal["confidence"],
        "score": signal["score"],
        "price": signal["price"],
        "source": signal["source"],
        "reasoning": signal["reasoning"],
        "signal": signal,
        "error": None,
    }


async def fetch_prediction_markets(limit: int) -> List[Dict[str, Any]]:
    """Fetch prediction markets with a hard timeout; never raises."""
    if limit <= 0:
        return []
    try:
        from app.services.prediction_markets import PredictionMarketClient

        client = PredictionMarketClient()
        rows = await asyncio.wait_for(
            client.get_markets(venue="auto", query="", limit=max(limit, 6)),
            timeout=PREDICTION_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # pragma: no cover - network dependent
        logger.debug("Prediction market scan fetch failed: %s", type(exc).__name__)
        return []
    return [m for m in (rows or []) if isinstance(m, dict)][:limit]


# --------------------------------------------------------------------------- #
# Market scan
# --------------------------------------------------------------------------- #
def _row_from_signal(target: Dict[str, Any], signal: Dict[str, Any]) -> Dict[str, Any]:
    action = str(signal.get("action") or "HOLD").upper()
    try:
        confidence = float(signal.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    try:
        score = float(signal.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    price = signal.get("price")
    try:
        price = round(float(price), 6) if price is not None and math.isfinite(float(price)) else None
    except (TypeError, ValueError):
        price = None
    return {
        "symbol": target["symbol"],
        "name": target["name"],
        "category": target["category"],
        "asset_class": signal.get("asset_class") or target["asset_class"],
        "action": action,
        "confidence": round(confidence, 4),
        "score": round(score, 4),
        "price": price,
        "source": signal.get("source") or "agent",
        "reasoning": str(signal.get("reasoning") or "")[:600],
        "signal": signal,
        "error": None,
    }


def _error_row(target: Dict[str, Any], detail: str) -> Dict[str, Any]:
    return {
        "symbol": target["symbol"],
        "name": target["name"],
        "category": target["category"],
        "asset_class": target["asset_class"],
        "action": "HOLD",
        "confidence": 0.0,
        "score": 0.0,
        "price": None,
        "source": "scanner",
        "reasoning": "",
        "signal": None,
        "error": detail,
    }


def _rank_key(row: Dict[str, Any]) -> tuple[float, float]:
    return (float(row.get("confidence") or 0.0), abs(float(row.get("score") or 0.0)))


async def _scan_target(
    target: Dict[str, Any],
    analyze: AnalyzeFn,
    semaphore: asyncio.Semaphore,
    timeout: float,
) -> Dict[str, Any]:
    async with semaphore:
        try:
            signal = await asyncio.wait_for(analyze(target["symbol"], target["category"]), timeout=timeout)
        except asyncio.TimeoutError:
            return _error_row(target, "timeout")
        except Exception as exc:
            logger.warning(
                "Market scan failed for %s: %s",
                target["symbol"],
                type(exc).__name__,
            )
            return _error_row(target, f"analysis_failed:{type(exc).__name__}")
    if not isinstance(signal, dict) or not signal:
        return _error_row(target, "no_signal")
    return _row_from_signal(target, signal)


async def scan_markets(
    *,
    categories: Optional[Sequence[str]] = None,
    symbols: Optional[Sequence[str]] = None,
    limit: int = DEFAULT_SCAN_LIMIT,
    include_prediction_markets: bool = True,
    analyze: Optional[AnalyzeFn] = None,
    config: Optional[Dict[str, Any]] = None,
    timeout: float = SYMBOL_TIMEOUT_SECONDS,
    concurrency: int = SCAN_CONCURRENCY,
) -> Dict[str, Any]:
    """Scan the selected markets and return ranked, serializable rows."""
    from app.services import local_engine

    if analyze is None:

        async def analyze(symbol: str, _category: str) -> Dict[str, Any]:  # type: ignore[no-redef]
            return await local_engine.analyze_symbol(symbol, config)

    targets, wanted, prediction_slots = build_scan_targets(
        categories=categories,
        symbols=symbols,
        limit=limit,
        include_prediction_markets=include_prediction_markets,
    )
    semaphore = asyncio.Semaphore(max(1, int(concurrency or SCAN_CONCURRENCY)))
    tasks = [asyncio.create_task(_scan_target(t, analyze, semaphore, timeout)) for t in targets]
    pred_task = (
        asyncio.create_task(fetch_prediction_markets(prediction_slots))
        if prediction_slots > 0
        else None
    )

    rows: List[Dict[str, Any]] = []
    if tasks:
        rows.extend(await asyncio.gather(*tasks))
    notes: List[str] = []
    if pred_task is not None:
        try:
            markets = await pred_task
        except Exception:  # pragma: no cover - defensive
            markets = []
        if not markets:
            notes.append("prediction_markets_unavailable")
        rows.extend(_prediction_row(m) for m in markets)

    ranked = sorted((r for r in rows if not r.get("error")), key=_rank_key, reverse=True)
    failed = [r for r in rows if r.get("error")]
    ordered = [*ranked, *failed]
    return {
        "rows": ordered,
        "top_signals": ranked[:10],
        "count": len(ranked),
        "failed": len(failed),
        "categories": wanted,
        "include_prediction_markets": bool(include_prediction_markets),
        "limit": max(1, min(int(limit or DEFAULT_SCAN_LIMIT), MAX_SCAN_LIMIT)),
        "concurrency": max(1, int(concurrency or SCAN_CONCURRENCY)),
        "timeout_seconds": timeout,
        "notes": notes,
        "scanned_at": datetime.now(timezone.utc).isoformat(),
    }
