"""All-market scanner tests (unit + HTTP API)."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import agents as agents_router
from app.services import local_engine, market_scanner
from app.services.chart_data import CATALOG_GROUPS
from app.services.market_data import MarketDataService


# --------------------------------------------------------------------------- #
# Unit tests: categories / universe / targets
# --------------------------------------------------------------------------- #
def test_normalize_categories_aliases_defaults_and_errors():
    assert market_scanner.normalize_categories(None) == market_scanner.SCAN_CATEGORIES
    assert market_scanner.normalize_categories([]) == market_scanner.SCAN_CATEGORIES
    assert market_scanner.normalize_categories(["  "]) == market_scanner.SCAN_CATEGORIES
    assert market_scanner.normalize_categories(["stock", "FX", "etfs", "Index"]) == [
        "stocks",
        "forex",
        "etf",
        "indices",
    ]
    assert market_scanner.normalize_categories(["prediction_markets"]) == ["prediction"]
    assert market_scanner.normalize_categories(["stocks", "stocks", "crypto"]) == ["stocks", "crypto"]
    assert market_scanner.normalize_categories(["all", "stocks"]) == market_scanner.SCAN_CATEGORIES
    with pytest.raises(ValueError, match="Unknown scan category"):
        market_scanner.normalize_categories(["stocks", "nonsense"])


def test_scan_universe_describes_every_category():
    universe = market_scanner.scan_universe()
    ids = [cat["id"] for cat in universe["categories"]]
    assert ids == market_scanner.SCAN_CATEGORIES
    assert universe["default_limit"] == market_scanner.DEFAULT_SCAN_LIMIT == 24
    assert universe["max_limit"] == market_scanner.MAX_SCAN_LIMIT == 48
    assert universe["concurrency"] == market_scanner.SCAN_CONCURRENCY == 4
    assert universe["symbol_timeout_seconds"] == market_scanner.SYMBOL_TIMEOUT_SECONDS == 25.0

    expected_total = 0
    for cat in universe["categories"]:
        if cat["id"] == "prediction":
            assert cat["live_count"] is True
            assert cat["count"] is None
            assert cat["sample"] == []
        else:
            assert cat["live_count"] is False
            assert cat["count"] == len(CATALOG_GROUPS[cat["id"]]) > 0
            assert cat["sample"] == [sym for sym, _name in CATALOG_GROUPS[cat["id"]][:6]]
            expected_total += cat["count"]
    assert universe["total_symbols"] == expected_total > 100


def test_category_for_symbol_covers_new_asset_classes():
    assert market_scanner.category_for_symbol("AAPL") == "stocks"
    assert market_scanner.category_for_symbol("SPY") == "etf"
    assert market_scanner.category_for_symbol("BTC/USDT") == "crypto"
    assert market_scanner.category_for_symbol("EURUSD") == "forex"
    assert market_scanner.category_for_symbol("^GSPC") == "indices"
    assert market_scanner.category_for_symbol("GC=F") == "commodities"
    assert market_scanner.category_for_symbol("aapl") == "stocks"


def test_build_scan_targets_round_robin_across_categories():
    targets, wanted, prediction_slots = market_scanner.build_scan_targets(
        categories=["stocks", "crypto", "forex"],
        limit=6,
        include_prediction_markets=False,
    )
    assert wanted == ["stocks", "crypto", "forex"]
    assert prediction_slots == 0
    assert [t["category"] for t in targets] == [
        "stocks", "crypto", "forex", "stocks", "crypto", "forex",
    ]
    for offset, cat in enumerate(("stocks", "crypto", "forex")):
        assert [t["symbol"] for t in targets[offset::3]] == [
            sym for sym, _name in CATALOG_GROUPS[cat][:2]
        ]
    assert [t["asset_class"] for t in targets[:3]] == ["stock", "crypto", "forex"]


def test_build_scan_targets_mixes_prediction_slots():
    targets, wanted, pred_slots = market_scanner.build_scan_targets(
        categories=None, limit=12, include_prediction_markets=True
    )
    assert wanted == market_scanner.SCAN_CATEGORIES
    assert pred_slots == 2  # max(1, min(6, 12 // 6))
    assert len(targets) == 10
    assert {t["category"] for t in targets} == set(market_scanner.MARKET_CATEGORIES)

    targets, wanted, pred_slots = market_scanner.build_scan_targets(
        categories=["prediction"], limit=5, include_prediction_markets=True
    )
    assert targets == []
    assert wanted == ["prediction"]
    assert pred_slots == 5

    targets, wanted, pred_slots = market_scanner.build_scan_targets(
        categories=["prediction"], limit=5, include_prediction_markets=False
    )
    assert targets == []
    assert wanted == []
    assert pred_slots == 0


def test_build_scan_targets_explicit_symbols_win_and_validate():
    targets, wanted, pred_slots = market_scanner.build_scan_targets(
        categories=["stocks"],
        symbols=["aapl", "BTC/USDT", "AAPL", "NOSUCH"],
        limit=1,
    )
    assert pred_slots == 0
    assert wanted == ["stocks"]
    assert [t["symbol"] for t in targets] == ["AAPL", "BTC/USDT", "NOSUCH"]
    assert [t["category"] for t in targets] == ["stocks", "crypto", "stocks"]
    assert targets[0]["name"] == dict(CATALOG_GROUPS["stocks"])["AAPL"]
    assert targets[2]["name"] == "NOSUCH"
    assert targets[0]["asset_class"] == "stock"
    assert targets[1]["asset_class"] == "crypto"

    many = [f"S{i}" for i in range(60)]
    capped, _wanted, _slots = market_scanner.build_scan_targets(symbols=many)
    assert len(capped) == market_scanner.MAX_SCAN_LIMIT

    with pytest.raises(ValueError, match="Invalid symbol"):
        market_scanner.build_scan_targets(symbols=["AAPL; DROP TABLE"])
    with pytest.raises(ValueError, match="Invalid symbol"):
        market_scanner.build_scan_targets(symbols=["A" * 25])


# --------------------------------------------------------------------------- #
# Unit tests: prediction markets
# --------------------------------------------------------------------------- #
def test_as_probability_handles_fractions_cents_and_garbage():
    assert market_scanner._as_probability(0.62) == 0.62
    assert market_scanner._as_probability("0.25") == 0.25
    assert market_scanner._as_probability(62) == 0.62
    assert market_scanner._as_probability(100) == 1.0
    assert market_scanner._as_probability(150) == 1.0
    assert market_scanner._as_probability(-3) == 0.0
    assert market_scanner._as_probability(None) is None
    assert market_scanner._as_probability("n/a") is None
    assert market_scanner._as_probability(float("nan")) is None
    assert market_scanner._as_probability(float("inf")) is None


def test_prediction_signal_heuristic_thresholds():
    buy = market_scanner._prediction_signal(
        {"id": "m1", "question": "Q1", "venue": "polymarket", "yes_price": 0.72, "no_price": 0.28}
    )
    assert buy["action"] == "BUY"
    assert buy["asset_class"] == "prediction"
    assert buy["confidence"] == 0.44
    assert buy["score"] == 0.44
    assert buy["price"] == 0.72
    assert buy["source"] == "prediction_market_heuristic"
    assert buy["symbol"] == "M1"
    assert buy["market"]["yes_price"] == 0.72
    assert buy["market"]["no_price"] == 0.28
    assert "heuristic" in buy["reasoning"].lower()

    sell = market_scanner._prediction_signal({"id": "m2", "question": "Q2", "yes_price": 0.25})
    assert sell["action"] == "SELL"
    assert sell["confidence"] == 0.5
    assert sell["score"] == -0.5

    hold = market_scanner._prediction_signal({"id": "m3", "question": "Q3", "yes_price": 0.5})
    assert hold["action"] == "HOLD"
    assert hold["confidence"] == 0.0
    assert hold["score"] == 0.0

    # Thresholds are inclusive at 60% / 40%.
    assert market_scanner._prediction_signal({"yes_price": 0.6})["action"] == "BUY"
    assert market_scanner._prediction_signal({"yes_price": 0.4})["action"] == "SELL"
    # Missing / invalid price falls back to 50% HOLD.
    fallback = market_scanner._prediction_signal({"id": "m4"})
    assert fallback["action"] == "HOLD"
    assert fallback["price"] == 0.5


def test_prediction_row_shape_and_symbol_fallback():
    row = market_scanner._prediction_row(
        {"id": "mkt-abc", "question": "Will it rain?", "venue": "kalshi", "yes_price": 0.72}
    )
    assert row["symbol"] == "MKT-ABC"
    assert row["category"] == "prediction"
    assert row["asset_class"] == "prediction"
    assert row["action"] == "BUY"
    assert row["market_id"] == "mkt-abc"
    assert row["question"] == "Will it rain?"
    assert row["name"] == "Will it rain?"
    assert row["venue"] == "kalshi"
    assert row["yes_price"] == 0.72
    assert row["no_price"] is None
    assert row["price"] == 0.72
    assert row["error"] is None

    # A market without an id still produces a usable symbol from the question.
    no_id = market_scanner._prediction_row({"question": "No id question", "yes_price": 0.2})
    assert no_id["symbol"] == "NO ID QUESTION"
    assert no_id["market_id"] is None


def test_fetch_prediction_markets_never_raises_and_filters(monkeypatch):
    from app.services import prediction_markets

    class FailingClient:
        async def get_markets(self, **kwargs):
            raise RuntimeError("prediction feed down")

    monkeypatch.setattr(prediction_markets, "PredictionMarketClient", FailingClient)
    assert asyncio.run(market_scanner.fetch_prediction_markets(5)) == []
    assert asyncio.run(market_scanner.fetch_prediction_markets(0)) == []

    seen = {}

    class FakeClient:
        async def get_markets(self, **kwargs):
            seen.update(kwargs)
            return [{"id": f"m{i}"} for i in range(8)] + ["bad", None]

    monkeypatch.setattr(prediction_markets, "PredictionMarketClient", FakeClient)
    rows = asyncio.run(market_scanner.fetch_prediction_markets(3))
    assert [r["id"] for r in rows] == ["m0", "m1", "m2"]
    assert seen == {"venue": "auto", "query": "", "limit": 6}


# --------------------------------------------------------------------------- #
# Unit tests: scan_markets execution
# --------------------------------------------------------------------------- #
def _fake_analyze(confidences):
    async def analyze(symbol, _category):
        return {
            "symbol": symbol,
            "asset_class": MarketDataService.classify(symbol),
            "action": "BUY",
            "confidence": confidences.get(symbol, 0.7),
            "score": confidences.get(symbol, 0.7) - 0.5,
            "price": 123.456789123,
            "source": "fake_engine",
            "reasoning": f"reason for {symbol}",
        }

    return analyze


def test_scan_markets_ranks_and_normalizes_rows(monkeypatch):
    async def no_predictions(_limit):
        return []

    monkeypatch.setattr(market_scanner, "fetch_prediction_markets", no_predictions)
    result = asyncio.run(
        market_scanner.scan_markets(
            symbols=["MSFT", "AAPL", "NVDA"],
            include_prediction_markets=False,
            analyze=_fake_analyze({"MSFT": 0.4, "AAPL": 0.9, "NVDA": 0.7}),
        )
    )
    assert result["count"] == 3
    assert result["failed"] == 0
    assert [row["symbol"] for row in result["rows"]] == ["AAPL", "NVDA", "MSFT"]
    assert [row["symbol"] for row in result["top_signals"]] == ["AAPL", "NVDA", "MSFT"]
    assert result["notes"] == []
    assert result["categories"] == market_scanner.MARKET_CATEGORIES
    assert result["include_prediction_markets"] is False
    assert result["limit"] == market_scanner.DEFAULT_SCAN_LIMIT
    assert result["concurrency"] == market_scanner.SCAN_CONCURRENCY
    assert result["timeout_seconds"] == market_scanner.SYMBOL_TIMEOUT_SECONDS
    assert result["scanned_at"]

    first = result["rows"][0]
    assert first["category"] == "stocks"
    assert first["asset_class"] == "stock"
    assert first["action"] == "BUY"
    assert first["confidence"] == 0.9
    assert first["score"] == 0.4
    assert first["price"] == 123.456789
    assert first["source"] == "fake_engine"
    assert first["reasoning"] == "reason for AAPL"
    assert first["error"] is None
    assert first["signal"]["symbol"] == "AAPL"


def test_scan_markets_reports_timeouts_exceptions_and_empty_signals():
    async def slow(_symbol, _category):
        await asyncio.sleep(0.5)
        return {"action": "BUY"}

    async def broken(symbol, _category):
        if symbol == "AAPL":
            raise RuntimeError("exploded")
        if symbol == "MSFT":
            return {}
        return {"action": "sell", "confidence": "0.55", "score": "0.2", "price": "abc", "source": ""}

    result = asyncio.run(
        market_scanner.scan_markets(
            symbols=["AAPL", "MSFT", "NVDA"],
            include_prediction_markets=False,
            analyze=broken,
        )
    )
    assert result["count"] == 1
    assert result["failed"] == 2
    assert [r["symbol"] for r in result["rows"]] == ["NVDA", "AAPL", "MSFT"]
    assert result["rows"][0]["action"] == "SELL"
    assert result["rows"][0]["confidence"] == 0.55
    assert result["rows"][0]["score"] == 0.2
    assert result["rows"][0]["price"] is None
    assert result["rows"][0]["source"] == "agent"
    assert result["top_signals"] == [result["rows"][0]]

    errors = {r["symbol"]: r for r in result["rows"] if r["error"]}
    assert errors["AAPL"]["error"] == "analysis_failed:RuntimeError"
    assert errors["AAPL"]["action"] == "HOLD"
    assert errors["MSFT"]["error"] == "no_signal"
    assert errors["MSFT"]["source"] == "scanner"

    timed = asyncio.run(
        market_scanner.scan_markets(
            symbols=["AAPL"],
            include_prediction_markets=False,
            analyze=slow,
            timeout=0.01,
        )
    )
    assert timed["count"] == 0
    assert timed["failed"] == 1
    assert timed["rows"][0]["error"] == "timeout"
    assert timed["notes"] == []


def test_scan_markets_bounds_concurrency(monkeypatch):
    async def no_predictions(_limit):
        return []

    monkeypatch.setattr(market_scanner, "fetch_prediction_markets", no_predictions)
    state = {"active": 0, "peak": 0}
    lock = asyncio.Lock()

    async def tracked(symbol, _category):
        async with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        await asyncio.sleep(0.02)
        async with lock:
            state["active"] -= 1
        return {"action": "HOLD", "confidence": 0.1, "score": 0.0, "price": 1.0}

    async def run():
        return await market_scanner.scan_markets(
            symbols=[f"S{i}" for i in range(9)],
            include_prediction_markets=False,
            analyze=tracked,
            concurrency=2,
        )

    result = asyncio.run(run())
    assert result["count"] == 9
    assert result["concurrency"] == 2
    assert state["peak"] == 2
    assert state["active"] == 0


def test_scan_markets_adds_prediction_rows_and_notes(monkeypatch):
    calls = []

    async def predictions(limit):
        calls.append(limit)
        return [
            {"id": "mkt-buy", "question": "Buy?", "venue": "polymarket", "yes_price": 0.72},
            {"id": "mkt-sell", "question": "Sell?", "venue": "kalshi", "yes_price": 0.25},
        ]

    monkeypatch.setattr(market_scanner, "fetch_prediction_markets", predictions)
    result = asyncio.run(
        market_scanner.scan_markets(
            categories=["prediction"],
            limit=5,
            include_prediction_markets=True,
        )
    )
    assert calls == [5]
    assert result["count"] == 2
    assert result["failed"] == 0
    assert result["categories"] == ["prediction"]
    by_id = {row["market_id"]: row for row in result["rows"]}
    assert by_id["mkt-buy"]["action"] == "BUY"
    assert by_id["mkt-buy"]["source"] == "prediction_market_heuristic"
    assert by_id["mkt-sell"]["action"] == "SELL"
    assert all(row["category"] == "prediction" for row in result["rows"])
    assert result["notes"] == []

    async def empty_predictions(limit):
        calls.append(limit)
        return []

    monkeypatch.setattr(market_scanner, "fetch_prediction_markets", empty_predictions)
    empty = asyncio.run(
        market_scanner.scan_markets(
            categories=["prediction"], limit=5, include_prediction_markets=True
        )
    )
    assert empty["count"] == 0
    assert empty["rows"] == []
    assert empty["notes"] == ["prediction_markets_unavailable"]


def test_local_engine_scan_universe_dedupes_and_collects_errors(monkeypatch):
    calls = []

    async def fake_analyze(symbol, config=None):
        calls.append(symbol)
        if symbol == "BAD":
            raise RuntimeError("boom")
        return {
            "symbol": symbol,
            "score": 0.2 if symbol == "AAPL" else 0.4,
            "confidence": 0.5,
        }

    monkeypatch.setattr(local_engine, "analyze_symbol", fake_analyze)
    result = asyncio.run(local_engine.scan_universe(["aapl", "AAPL", "MSFT", "BAD", ""], {"k": 1}))
    assert sorted(calls) == ["AAPL", "BAD", "MSFT"]
    assert result["count"] == 3
    assert result["results"]["BAD"]["error"] == "analysis_failed:RuntimeError"
    assert [row["symbol"] for row in result["top_signals"]] == ["MSFT", "AAPL"]


# --------------------------------------------------------------------------- #
# HTTP API tests
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    username = f"scanner_{uuid.uuid4().hex[:8]}"
    client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Secret12345"},
    )
    resp = client.post("/api/auth/login", json={"username": username, "password": "Secret12345"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="module")
def agent_id(client, auth):
    resp = client.post(
        "/api/agents/create",
        headers=auth,
        json={"name": "Scanner Agent", "agent_type": "ensemble", "config": {"symbol": "AAPL"}},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


class _FakeService:
    def __init__(self):
        self.calls = []

    async def get_signal(self, symbol, config):
        self.calls.append((symbol, dict(config or {})))
        confidence = 0.9 if symbol == "AAPL" else 0.6
        return {
            "symbol": symbol,
            "asset_class": MarketDataService.classify(symbol),
            "action": "BUY",
            "confidence": confidence,
            "score": confidence - 0.5,
            "price": 100.5,
            "source": "fake_service",
            "reasoning": f"fake reasoning for {symbol}",
        }


@pytest.fixture()
def fake_service(monkeypatch):
    service = _FakeService()
    monkeypatch.setattr(
        agents_router.AgentRegistry,
        "get_service",
        classmethod(lambda cls, _agent_type: service),
    )
    return service


@pytest.fixture()
def fake_predictions(monkeypatch):
    state = {"calls": [], "markets": []}

    async def fetch(limit):
        state["calls"].append(limit)
        return list(state["markets"])[:limit]

    monkeypatch.setattr(market_scanner, "fetch_prediction_markets", fetch)
    return state


def test_scan_universe_route_requires_auth_and_lists_categories(client, auth):
    assert client.get("/api/agents/scan-universe").status_code == 401
    resp = client.get("/api/agents/scan-universe", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [c["id"] for c in body["categories"]] == market_scanner.SCAN_CATEGORIES
    assert body["max_limit"] == 48
    assert body["default_limit"] == 24
    assert body["concurrency"] == 4
    assert body["total_symbols"] > 100


def test_scan_route_round_robin_uses_agent_config(client, auth, agent_id, fake_service, fake_predictions):
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={
            "categories": ["stocks", "crypto", "forex"],
            "limit": 3,
            "include_prediction_markets": False,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["agent_id"] == agent_id
    assert body["agent_name"] == "Scanner Agent"
    assert body["count"] == 3
    assert body["failed"] == 0
    assert body["categories"] == ["stocks", "crypto", "forex"]
    assert body["include_prediction_markets"] is False
    assert fake_predictions["calls"] == []
    assert {row["category"] for row in body["rows"]} == {"stocks", "crypto", "forex"}
    assert {row["symbol"] for row in body["rows"]} == {
        CATALOG_GROUPS["stocks"][0][0],
        CATALOG_GROUPS["crypto"][0][0],
        CATALOG_GROUPS["forex"][0][0],
    }
    assert all(row["source"] == "fake_service" for row in body["rows"])
    assert all(row["action"] == "BUY" for row in body["rows"])
    # Rows are ranked by confidence; AAPL is boosted by the fake.
    confidences = [row["confidence"] for row in body["rows"]]
    assert confidences == sorted(confidences, reverse=True)
    # Every symbol call received the stored agent config.
    assert len(fake_service.calls) == 3
    assert all(cfg == {"symbol": "AAPL"} for _sym, cfg in fake_service.calls)


def test_scan_route_default_request_mixes_all_markets(client, auth, agent_id, fake_service, fake_predictions):
    fake_predictions["markets"] = [
        {"id": "mkt-buy", "question": "Buy?", "venue": "polymarket", "yes_price": 0.72},
        {"id": "mkt-sell", "question": "Sell?", "venue": "kalshi", "yes_price": 0.25},
    ]
    resp = client.post(f"/api/agents/{agent_id}/scan", headers=auth, json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert fake_predictions["calls"] == [4]  # max(1, min(6, 24 // 6))
    assert len(fake_service.calls) == 20  # 24 budget - 4 prediction slots
    assert body["count"] == 22
    assert body["failed"] == 0
    assert "ai_reviewed" not in body
    assert set(body["categories"]) == set(market_scanner.SCAN_CATEGORIES)
    assert {row["category"] for row in body["rows"]} == set(market_scanner.SCAN_CATEGORIES)
    assert len(body["top_signals"]) == 10
    assert all(row["error"] is None for row in body["rows"])
    assert all(row["source"] in ("fake_service", "prediction_market_heuristic") for row in body["rows"])


def test_scan_route_explicit_symbols_prediction_toggle_and_errors(
    client, auth, agent_id, fake_service, fake_predictions
):
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": ["aapl", "BTC/USDT", "btc/usdt"], "include_prediction_markets": False},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [sym for sym, _cfg in fake_service.calls] == ["AAPL", "BTC/USDT"]
    assert {row["symbol"] for row in body["rows"]} == {"AAPL", "BTC/USDT"}
    assert body["count"] == 2

    # A prediction-only request with prediction markets disabled scans nothing.
    fake_service.calls.clear()
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"categories": ["prediction"], "include_prediction_markets": False},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["rows"] == []
    assert body["count"] == 0
    assert body["categories"] == []
    assert fake_service.calls == []
    assert fake_predictions["calls"] == []

    bad_cat = client.post(
        f"/api/agents/{agent_id}/scan", headers=auth, json={"categories": ["nonsense"]}
    )
    assert bad_cat.status_code == 400
    assert "Unknown scan category" in bad_cat.json()["detail"]

    bad_sym = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": ["BAD SYMBOL!"], "include_prediction_markets": False},
    )
    assert bad_sym.status_code == 400
    assert "Invalid symbol" in bad_sym.json()["detail"]

    too_many = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": [f"S{i}" for i in range(49)]},
    )
    assert too_many.status_code == 422

    missing = client.post(
        "/api/agents/00000000-0000-0000-0000-000000000000/scan",
        headers=auth,
        json={"symbols": ["AAPL"]},
    )
    assert missing.status_code == 404

    assert client.post(f"/api/agents/{agent_id}/scan", json={}).status_code == 401


def test_scan_route_prediction_rows_and_unavailable_note(
    client, auth, agent_id, fake_service, fake_predictions
):
    fake_predictions["markets"] = [
        {"id": "mkt-buy", "question": "Will it rain?", "venue": "polymarket", "yes_price": 0.72},
        {"id": "mkt-sell", "question": "Will X happen?", "venue": "kalshi", "yes_price": 0.25},
    ]
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"categories": ["prediction"], "limit": 5},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert fake_predictions["calls"] == [5]
    assert fake_service.calls == []
    assert body["count"] == 2
    assert body["failed"] == 0
    assert body["notes"] == []
    by_id = {row["market_id"]: row for row in body["rows"]}
    assert by_id["mkt-buy"]["action"] == "BUY"
    assert by_id["mkt-buy"]["question"] == "Will it rain?"
    assert by_id["mkt-buy"]["yes_price"] == 0.72
    assert by_id["mkt-sell"]["action"] == "SELL"
    assert by_id["mkt-sell"]["venue"] == "kalshi"

    fake_predictions["markets"] = []
    empty = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"categories": ["prediction"], "limit": 5},
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["rows"] == []
    assert empty.json()["count"] == 0
    assert empty.json()["notes"] == ["prediction_markets_unavailable"]


def test_scan_route_ai_review_marks_top_three_rows(
    client, auth, agent_id, fake_service, fake_predictions, monkeypatch
):
    calls = []

    async def fake_review(db, user, symbol, signal, config):
        calls.append(symbol)
        return {"provider": "fake-llm", "decision": {"action": "BUY", "rationale": "test"}}

    monkeypatch.setattr(agents_router, "_llm_review", fake_review)
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={
            "symbols": ["AAPL", "MSFT", "NVDA", "TSLA"],
            "include_prediction_markets": False,
            "ai_review": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ai_reviewed"] == 3
    assert len(calls) == 3
    assert set(calls) == {"AAPL", "MSFT", "NVDA"}  # top 3 by confidence
    for row in body["rows"]:
        if row["symbol"] in calls:
            assert row["llm_review"]["provider"] == "fake-llm"
        else:
            assert "llm_review" not in row

    calls.clear()
    off = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": ["AAPL"], "include_prediction_markets": False, "ai_review": False},
    )
    assert off.status_code == 200, off.text
    assert "ai_reviewed" not in off.json()
    assert calls == []
    assert "llm_review" not in off.json()["rows"][0]


def test_scan_route_ai_review_skips_markets_without_signal(
    client, auth, agent_id, fake_predictions, monkeypatch
):
    class _NullSignalService:
        async def get_signal(self, symbol, config):
            return "not-a-dict"

    monkeypatch.setattr(
        agents_router.AgentRegistry,
        "get_service",
        classmethod(lambda cls, _agent_type: _NullSignalService()),
    )
    calls = []

    async def fake_review(*args, **kwargs):
        calls.append(args)
        return {"skipped": "should not run"}

    monkeypatch.setattr(agents_router, "_llm_review", fake_review)
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": ["AAPL"], "include_prediction_markets": False, "ai_review": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == 0
    assert body["failed"] == 1
    assert body["rows"][0]["error"] == "no_signal"
    assert body["ai_reviewed"] == 0
    assert calls == []


def test_scan_route_agent_service_unavailable_returns_500(
    client, auth, agent_id, monkeypatch
):
    monkeypatch.setattr(
        agents_router.AgentRegistry,
        "get_service",
        classmethod(lambda cls, _agent_type: None),
    )
    resp = client.post(
        f"/api/agents/{agent_id}/scan",
        headers=auth,
        json={"symbols": ["AAPL"], "include_prediction_markets": False},
    )
    assert resp.status_code == 500
    assert "not available" in resp.json()["detail"]
