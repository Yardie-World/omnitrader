"""Tests for the cross-market macro research overlay and its integration.

Covers provenance handling (LIVE / DELAYED / excluded SYNTHETIC / UNKNOWN /
stale / missing), insufficient-coverage gating, asset-class bias profiles,
snapshot caching, bounded blending in the local engine, insufficient-history
safety, and the LLM prompt's non-truncated macro context.
"""
from __future__ import annotations

import copy
import json
import time

import pandas as pd
import pytest

from app.services import chart_data, llm_client, local_engine, macro_research, ml_model


@pytest.fixture(autouse=True)
def _clear_macro_cache():
    macro_research.clear_cache()
    yield
    macro_research.clear_cache()


def _good_quotes(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    quotes = []
    for idx, info in enumerate(macro_research.MACRO_UNIVERSE):
        sign = 1.0 if float(info.get("risk_sign") or 0.0) >= 0 else -1.0
        daily = sign * (0.8 + (idx % 3) * 0.2)
        mom = sign * (1.8 + (idx % 4) * 0.3)
        price = 100.0 + idx
        base = price / (1.0 + mom / 100.0)
        quotes.append(
            {
                "symbol": info["symbol"],
                "price": price,
                "change_pct": daily,
                "spark": [round(base, 6)] * 5 + [round(price, 6)],
                "source": "yahoo" if idx % 2 == 0 else "polygon",
                "live": True,
                "delayed": False,
                "updated_at": int(now),
            }
        )
    return quotes


def _fake_quotes(quotes: list[dict]):
    async def _get_quotes(symbols):
        wanted = set(symbols)
        return [copy.deepcopy(q) for q in quotes if q.get("symbol") in wanted]

    return _get_quotes


def _macro_stub(*, available: bool = True, bias: float = 1.0, confidence: float = 1.0) -> dict:
    return {
        "available": available,
        "status": "ok" if available else "insufficient_macro_data",
        "regime": "risk_on" if available else "unknown",
        "regime_score": 0.4 if available else 0.0,
        "regime_confidence": 0.6 if available else 0.0,
        "bias": bias if available else 0.0,
        "bias_confidence": confidence if available else 0.0,
        "bias_profile": "equity",
        "drivers": ["S&P 500 (^GSPC) +1.00% 1d +2.00% 5d [LIVE]"] if available else [],
        "coverage": {
            "usable_instruments": 14 if available else 0,
            "universe": len(macro_research.MACRO_UNIVERSE),
            "usable_groups": 7 if available else 0,
            "groups_total": 10,
        },
        "provenance": {"source": "chart_data.get_quotes"},
    }


# --------------------------------------------------------------------------- #
# Snapshot coverage / provenance
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_macro_snapshot_unavailable_without_genuine_coverage(monkeypatch):
    monkeypatch.setattr(chart_data, "get_quotes", _fake_quotes([]))
    snapshot = await macro_research.get_macro_snapshot()

    assert snapshot["available"] is False
    assert snapshot["status"] == "insufficient_macro_data"
    assert snapshot["regime"] == "unknown"
    assert snapshot["coverage"]["usable_instruments"] == 0
    assert snapshot["coverage"]["usable_groups"] == 0
    assert snapshot["coverage"]["universe"] == len(macro_research.MACRO_UNIVERSE)
    assert "usable_macro_coverage_too_low" in snapshot["insufficient_reason"]
    assert snapshot["signals"]["risk_on"]["score"] == 0.0
    assert snapshot["signals"]["risk_on"]["confidence"] == 0.0

    bias = await macro_research.get_macro_bias("AAPL")
    assert bias["available"] is False
    assert bias["bias"] == 0.0
    assert bias["bias_score"] == 0.0
    assert bias["bias_confidence"] == 0.0
    assert bias["drivers"] == []
    assert bias["insufficient_reason"] == snapshot["insufficient_reason"]


@pytest.mark.asyncio
async def test_macro_snapshot_excludes_all_synthetic_quotes(monkeypatch):
    quotes = _good_quotes()
    for quote in quotes:
        quote["source"] = "synthetic"
        quote["live"] = False
    monkeypatch.setattr(chart_data, "get_quotes", _fake_quotes(quotes))

    snapshot = await macro_research.get_macro_snapshot()
    assert snapshot["available"] is False
    assert snapshot["status"] == "insufficient_macro_data"
    assert snapshot["provenance"]["synthetic_excluded"] == len(macro_research.MACRO_UNIVERSE)
    assert snapshot["provenance"]["live"] == 0
    assert all(row["usable"] is False for row in snapshot["instruments"])
    assert all(row["provenance"] == "SYNTHETIC" for row in snapshot["instruments"])
    assert snapshot["drivers"] == []


@pytest.mark.asyncio
async def test_macro_snapshot_quote_fetch_failure_is_contained_and_masked(monkeypatch):
    secret = "sk-abcdefgh12345"

    async def boom(symbols):
        raise RuntimeError(f"upstream failed https://example.test/?apikey={secret}")

    monkeypatch.setattr(chart_data, "get_quotes", boom)
    snapshot = await macro_research.get_macro_snapshot()

    assert snapshot["available"] is False
    assert snapshot["status"] == "macro_data_unavailable"
    assert snapshot["insufficient_reason"] == "quote_fetch_failed:RuntimeError"
    assert secret not in json.dumps(snapshot)


@pytest.mark.asyncio
async def test_macro_snapshot_provenance_exclusions_and_bias(monkeypatch):
    now = time.time()
    quotes = _good_quotes(now)
    by_symbol = {q["symbol"]: q for q in quotes}

    by_symbol["^GSPC"]["source"] = "synthetic"
    by_symbol["^GSPC"]["live"] = False

    by_symbol["^NDX"]["source"] = "mystery_feed"
    by_symbol["^NDX"].pop("live", None)

    by_symbol["^VIX"]["updated_at"] = int(now) - 90_000  # > 24h stale

    by_symbol["TLT"]["source"] = "twelvedata"
    by_symbol["TLT"]["live"] = True
    by_symbol["TLT"]["delayed"] = True

    by_symbol["HYG"]["price"] = 0.0
    quotes = [q for q in quotes if q["symbol"] != "UUP"]

    monkeypatch.setattr(chart_data, "get_quotes", _fake_quotes(quotes))
    snapshot = await macro_research.get_macro_snapshot()

    assert snapshot["available"] is True
    assert snapshot["status"] == "ok"
    assert snapshot["regime"] == "risk_on"
    assert snapshot["regime_score"] > 0.25
    assert snapshot["coverage"]["usable_instruments"] == 14
    assert snapshot["coverage"]["universe"] == 19
    assert snapshot["coverage"]["usable_groups"] == 7
    assert snapshot["coverage"]["groups_total"] == 10
    assert set(snapshot["coverage"]["missing"]) == {"^GSPC", "^NDX", "^VIX", "HYG", "UUP"}

    prov = snapshot["provenance"]
    assert prov["live"] == 15
    assert prov["delayed"] == 1
    assert prov["synthetic_excluded"] == 1
    assert prov["unknown_excluded"] == 2  # ^NDX unknown + UUP missing

    rows = {row["symbol"]: row for row in snapshot["instruments"]}
    assert rows["^GSPC"]["provenance"] == "SYNTHETIC"
    assert rows["^GSPC"]["usable"] is False
    assert rows["^GSPC"]["reason"] == "synthetic_or_non_live_source"
    assert rows["^NDX"]["provenance"] == "UNKNOWN"
    assert rows["^NDX"]["usable"] is False
    assert rows["^NDX"]["reason"] == "unknown_provenance"
    assert rows["^VIX"]["provenance"] == "LIVE"
    assert rows["^VIX"]["usable"] is False
    assert rows["^VIX"]["reason"] == "stale_quote"
    assert rows["^VIX"]["age_seconds"] > macro_research.MAX_QUOTE_AGE_SECONDS
    assert rows["TLT"]["provenance"] == "DELAYED"
    assert rows["TLT"]["usable"] is True
    assert rows["HYG"]["provenance"] == "LIVE"
    assert rows["HYG"]["usable"] is False
    assert rows["HYG"]["reason"] == "invalid_price"
    assert rows["UUP"]["provenance"] == "MISSING"
    assert rows["UUP"]["usable"] is False
    assert rows["UUP"]["reason"] == "missing_quote"
    assert rows["^RUT"]["provenance"] == "LIVE"
    assert rows["^RUT"]["usable"] is True

    assert snapshot["drivers"]
    for driver in snapshot["drivers"]:
        assert "[LIVE]" in driver or "[DELAYED]" in driver
        assert "[SYNTHETIC]" not in driver
        assert "[UNKNOWN]" not in driver

    aapl = await macro_research.get_macro_bias("AAPL")
    assert aapl["available"] is True
    assert aapl["bias_profile"] == "equity"
    assert -1.0 <= aapl["bias"] <= 1.0
    assert 0.0 < aapl["bias_confidence"] <= 0.95
    assert aapl["coverage"]["usable_instruments"] == 14
    assert aapl["matched_instrument"] is None

    gold = await macro_research.get_macro_bias("XAUUSD")
    assert gold["available"] is True
    assert gold["bias_profile"] == "precious_metals"
    assert gold["matched_instrument"]["symbol"] == "XAUUSD"
    assert gold["matched_instrument"]["provenance"] == "LIVE"
    assert -1.0 <= gold["bias"] <= 1.0
    assert 0.0 < gold["bias_confidence"] <= 0.95


# --------------------------------------------------------------------------- #
# Asset profiles
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_macro_asset_profiles(monkeypatch):
    monkeypatch.setattr(chart_data, "get_quotes", _fake_quotes(_good_quotes()))
    expected = {
        "XAUUSD": "precious_metals",
        "CL=F": "energy",
        "HG=F": "industrial_metals",
        "TLT": "rates",
        "HYG": "credit",
        "UUP": "usd",
        "^VIX": "volatility",
        "^TNX": "yields",
        "EURUSD": "forex",
        "BTC/USDT": "crypto",
        "AAPL": "equity",
        "XLU": "defensive_equity",
        "XOM": "energy_equity",
        "QQQ": "growth_equity",
    }
    for symbol, profile in expected.items():
        ctx = await macro_research.get_macro_bias(symbol)
        assert ctx["available"] is True, symbol
        assert ctx["bias_profile"] == profile, (symbol, ctx["bias_profile"])
        assert -1.0 <= ctx["bias"] <= 1.0, symbol
        assert 0.0 <= ctx["bias_confidence"] <= 0.95, symbol


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_macro_cache_ttl_force_and_clear(monkeypatch):
    calls = {"n": 0}

    async def counting_quotes(symbols):
        calls["n"] += 1
        return []

    monkeypatch.setattr(chart_data, "get_quotes", counting_quotes)

    first = await macro_research.get_macro_snapshot()
    second = await macro_research.get_macro_snapshot()
    assert first["generated_at_epoch"] == second["generated_at_epoch"]
    assert calls["n"] == 1

    await macro_research.get_macro_snapshot(force=True)
    assert calls["n"] == 2

    macro_research.clear_cache()
    await macro_research.get_macro_bias("AAPL")
    assert calls["n"] == 3

    macro_research._CACHE["expires"] = time.time() - 1.0
    await macro_research.get_macro_snapshot()
    assert calls["n"] == 4

    macro_research.clear_cache()
    assert macro_research._CACHE["data"] is None


# --------------------------------------------------------------------------- #
# Local engine blending
# --------------------------------------------------------------------------- #
def _df(n: int = 100) -> pd.DataFrame:
    close = pd.Series([100.0 + i * 0.1 for i in range(n)])
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": [1000.0] * n,
        }
    )


def _install_engine_stubs(monkeypatch, *, tech_score: float, macro: dict, df=None):
    async def fake_history(symbol, start, end, interval="1d"):
        return _df() if df is None else df

    monkeypatch.setattr(local_engine._market, "get_history_df", fake_history)

    def fake_signal(frame, long_only=False, sentiment=None):
        action = "BUY" if tech_score > 0.1 else "SELL" if tech_score < -0.1 else "HOLD"
        return {
            "score": tech_score,
            "action": action,
            "components": {"momentum": 0.2, "trend": 0.3},
            "as_of": "2024-01-02",
        }

    monkeypatch.setattr(local_engine._engine, "signal", fake_signal)
    monkeypatch.setattr(local_engine, "DEFAULT_ML_WEIGHT", 0.0)
    monkeypatch.setattr(
        ml_model, "predict_latest", lambda frame, horizon=5: {"available": False, "probability": 0.5}
    )

    async def fake_macro(symbol):
        return dict(macro)

    monkeypatch.setattr(local_engine.macro_research, "get_macro_bias", fake_macro)


@pytest.mark.asyncio
async def test_local_engine_macro_blend_default_and_bounds(monkeypatch):
    _install_engine_stubs(monkeypatch, tech_score=0.30, macro=_macro_stub(bias=1.0, confidence=1.0))
    res = await local_engine.analyze_symbol("AAPL", {})

    assert res["action"] == "BUY"
    assert res["pre_macro_score"] == 0.30
    assert res["macro_applied"] is True
    assert res["macro_weight"] == 0.15
    assert res["macro_score"] == 1.0
    assert res["macro_delta"] == 0.15
    assert res["score"] == 0.45
    assert res["components"]["macro"] == 1.0
    assert res["sub_agents"]["macro"]["score"] == 0.15
    assert res["sub_agents"]["macro"]["available"] is True
    assert res["macro_research"]["available"] is True
    assert 0.0 < res["confidence"] <= 0.99

    huge = await local_engine.analyze_symbol("AAPL", {"macro_weight": 9.0})
    assert huge["macro_weight"] == macro_research.MAX_MACRO_WEIGHT == 0.35
    assert huge["macro_delta"] == 0.35
    assert huge["score"] == 0.65

    zero = await local_engine.analyze_symbol("AAPL", {"macro_weight": -1.0})
    assert zero["macro_weight"] == 0.0
    assert zero["macro_delta"] == 0.0
    assert zero["score"] == 0.30
    assert zero["macro_applied"] is True

    fallback = await local_engine.analyze_symbol("AAPL", {"macro_weight": "not-a-number"})
    assert fallback["macro_weight"] == macro_research.DEFAULT_MACRO_WEIGHT

    # Bias/confidence from the research layer are clipped before blending.
    _install_engine_stubs(
        monkeypatch, tech_score=0.30, macro=_macro_stub(bias=9.0, confidence=9.0)
    )
    clipped = await local_engine.analyze_symbol("AAPL", {"macro_weight": "nan"})
    assert clipped["macro_weight"] == 0.15
    assert clipped["macro_score"] == 1.0
    assert clipped["macro_delta"] == 0.15


@pytest.mark.asyncio
async def test_local_engine_macro_blend_clips_final_score(monkeypatch):
    _install_engine_stubs(monkeypatch, tech_score=0.95, macro=_macro_stub(bias=1.0, confidence=1.0))
    high = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})
    assert high["pre_macro_score"] == 0.95
    assert high["macro_delta"] == 0.35
    assert high["score"] == 1.0
    assert high["action"] == "BUY"

    _install_engine_stubs(monkeypatch, tech_score=-0.95, macro=_macro_stub(bias=-1.0, confidence=1.0))
    low = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})
    assert low["pre_macro_score"] == -0.95
    assert low["macro_delta"] == -0.35
    assert low["score"] == -1.0
    assert low["action"] == "SELL"


@pytest.mark.asyncio
async def test_local_engine_ignores_unavailable_macro(monkeypatch):
    _install_engine_stubs(
        monkeypatch, tech_score=0.30, macro=_macro_stub(available=False, bias=1.0, confidence=1.0)
    )
    res = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})

    assert res["pre_macro_score"] == 0.30
    assert res["macro_applied"] is False
    assert res["macro_delta"] == 0.0
    assert res["macro_score"] == 0.0
    assert res["score"] == 0.30
    assert res["components"]["macro"] == 0.0
    assert res["sub_agents"]["macro"]["score"] == 0.0
    assert res["macro_research"]["available"] is False


@pytest.mark.asyncio
async def test_local_engine_insufficient_history_stays_hold_with_macro(monkeypatch):
    _install_engine_stubs(
        monkeypatch,
        tech_score=0.9,
        macro=_macro_stub(available=True, bias=1.0, confidence=1.0),
        df=_df(40),
    )
    res = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})

    assert res["action"] == "HOLD"
    assert res["confidence"] == 0.0
    assert res["score"] == 0.0
    assert res["reason"] == "insufficient history"
    assert res["macro_research"]["available"] is True
    assert res["macro_applied"] is False
    assert res["macro_delta"] == 0.0
    assert res["macro_weight"] == 0.0

    async def no_history(symbol, start, end, interval="1d"):
        return None

    monkeypatch.setattr(local_engine._market, "get_history_df", no_history)
    res_none = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})
    assert res_none["action"] == "HOLD"
    assert res_none["score"] == 0.0
    assert res_none["macro_research"]["available"] is True


@pytest.mark.asyncio
async def test_local_engine_macro_failure_is_contained(monkeypatch):
    _install_engine_stubs(monkeypatch, tech_score=0.30, macro=_macro_stub(), df=_df(40))
    secret = "sk-abcdefgh12345"

    async def boom(symbol):
        raise RuntimeError(f"macro failed with {secret}")

    monkeypatch.setattr(local_engine.macro_research, "get_macro_bias", boom)
    res = await local_engine.analyze_symbol("AAPL", {"macro_weight": 0.35})

    assert res["action"] == "HOLD"
    assert res["macro_research"]["available"] is False
    assert res["macro_research"]["status"] == "macro_data_unavailable"
    assert res["macro_research"]["insufficient_reason"] == "macro_research_failed"
    assert res["macro_delta"] == 0.0
    assert res["macro_applied"] is False
    assert secret not in json.dumps(res)


@pytest.mark.asyncio
async def test_scan_universe_masks_analysis_exceptions(monkeypatch):
    secret = "sk-abcdefgh12345"

    async def boom(symbol, config=None):
        raise RuntimeError(f"provider failed https://x.test?apikey={secret}")

    monkeypatch.setattr(local_engine, "analyze_symbol", boom)
    out = await local_engine.scan_universe(["AAPL"], {})
    assert out["results"]["AAPL"]["error"] == "analysis_failed:RuntimeError"
    assert secret not in json.dumps(out)


# --------------------------------------------------------------------------- #
# LLM prompt integration
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_llm_prompt_carries_full_compact_macro_context():
    client = llm_client.LLMClient(
        config=llm_client.ProviderConfig(
            name="test",
            kind="openai_compatible",
            base_url="https://api.example.com/v1",
            model="m",
            api_key="sk-test-123456789",
        )
    )
    captured: list[list[dict]] = []

    async def fake_chat(messages):
        captured.append(messages)
        return {
            "text": '{"action":"HOLD","confidence":0.4,"horizon":"5d","key_risks":["x"],"rationale":"ok","macro_used":true,"macro_assessment":"ok","data_quality":"MIXED"}',
            "provider": "test",
            "model": "m",
        }

    client.chat = fake_chat  # type: ignore[method-assign]

    driver = "Gold spot (XAUUSD) +1.23% 1d +2.34% 5d [LIVE]"
    macro = {
        "available": True,
        "status": "ok",
        "regime": "risk_on",
        "regime_score": 0.42,
        "regime_confidence": 0.71,
        "bias": 0.37,
        "bias_confidence": 0.64,
        "bias_profile": "growth_equity",
        "drivers": [driver] * 12,  # sliced to 6 in the compact block
        "coverage": {"usable_instruments": 14, "universe": 19},
        "provenance": {"live": 12, "delayed": 2},
        "notes": ["note one"],
    }
    analysis = {
        "symbol": "AAPL",
        "action": "BUY",
        "confidence": 0.6,
        "score": 0.4,
        "macro_research": macro,
        "macro_applied": True,
        "macro_weight": 0.15,
        "macro_delta": 0.0355,
        "padding": "x" * 6000,
    }
    out = await client.analyze_symbol("AAPL", analysis)
    assert out["parsed"]["action"] == "HOLD"
    assert out["parsed"]["macro_used"] is True
    assert len(captured) == 1 and len(captured[0]) == 2
    system = captured[0][0]["content"]
    user = captured[0][1]["content"]

    assert "cross-market" in system.lower()
    assert "macro_research.available" in system
    assert "Cross-market deep research" in user
    assert '"regime": "risk_on"' in user
    assert '"bias": 0.37' in user
    assert driver in user
    assert "applied=True" in user
    assert "delta=0.0355" in user
    # The macro block is emitted before the truncated analysis dump.
    assert user.index("Cross-market deep research") < user.index("Signal/analysis JSON:")
    assert user.index(driver) < user.index("Signal/analysis JSON:")
    # Full raw macro_research is excluded from the analysis dump (compact copy only).
    analysis_part = user.split("Signal/analysis JSON:", 1)[1]
    assert "macro_research" not in analysis_part


@pytest.mark.asyncio
async def test_llm_prompt_marks_unavailable_macro_as_insufficient():
    client = llm_client.LLMClient(
        config=llm_client.ProviderConfig(
            name="test",
            kind="openai_compatible",
            base_url="https://api.example.com/v1",
            model="m",
            api_key="sk-test-123456789",
        )
    )
    captured: list[list[dict]] = []

    async def fake_chat(messages):
        captured.append(messages)
        return {"text": '{"action":"HOLD","confidence":0.2,"horizon":"5d","key_risks":[],"rationale":"insufficient macro","macro_used":false,"macro_assessment":"insufficient","data_quality":"INSUFFICIENT"}', "provider": "test", "model": "m"}

    client.chat = fake_chat  # type: ignore[method-assign]
    analysis = {
        "symbol": "AAPL",
        "action": "HOLD",
        "confidence": 0.0,
        "score": 0.0,
        "macro_research": {
            "available": False,
            "status": "macro_data_unavailable",
            "regime": "unknown",
            "bias": 0.88,  # must not leak as a usable bias
            "bias_confidence": 0.9,
            "insufficient_reason": "macro_research_failed",
            "notes": ["Cross-market macro research was unavailable for this analysis."],
        },
        "macro_applied": False,
        "macro_weight": 0.15,
        "macro_delta": 0.0,
    }
    out = await client.analyze_symbol("AAPL", analysis)
    assert out["parsed"]["macro_used"] is False
    user = captured[0][1]["content"]
    assert '"available": false' in user
    assert '"status": "macro_data_unavailable"' in user
    assert '"bias": 0.0' in user
    assert '"bias_confidence": 0.0' in user
    assert "applied=False" in user
    assert "macro_research_failed" in user
