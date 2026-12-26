"""Autonomous Desk AI council — roster, manual pinning and automatic failover.

No network is used: chat calls are stubbed so we can assert that a dead or
rate-limited model is replaced automatically, that a manual primary is honoured
and that deterministic quant rules only take over when every model fails.
"""
from __future__ import annotations

import json

import pytest

from app.models.desk import DeskAIPreference
from app.services import desk_ai
from app.services.llm_client import LLMError


def _cand(cid: str, order: int, provider: str = "groq", model: str = "model-x") -> desk_ai.AICandidate:
    return desk_ai.AICandidate(
        id=cid, provider=provider, provider_label=provider.title(), model=model,
        label=f"{provider.title()} · {model}", source="env", available=True, order=order,
    )


def _pref(mode: str = "auto", primary_id: str | None = None, allow_fallback: bool = True) -> DeskAIPreference:
    return DeskAIPreference(user_id="u1", mode=mode, primary_id=primary_id, allow_fallback=allow_fallback)


def _context(score: float = 78.0, symbol: str = "BTC/USDT", side: str = "long") -> dict:
    return {
        "symbol": symbol, "name": "Bitcoin", "asset_class": "crypto", "side": side,
        "score": score, "price": 100.0, "r_1m_pct": 0.2, "r_3m_pct": 0.45, "r_15m_pct": 1.0,
        "r_60m_pct": 1.4, "atr_pct": 0.45, "quote_volume": 1e9, "round_trip_cost_pct": 0.1,
        "stop_pct": 0.35, "take_profit_pct": 0.7, "rr": 2.0, "leverage": 5.0,
        "trades_count": 0, "wins": 0, "losses": 0, "equity": 1.0,
        "starting_capital": 1.0, "target_equity": 300.0,
    }


class _FakeDB:
    async def get(self, model, key):
        return None


@pytest.fixture(autouse=True)
def _fresh_health():
    desk_ai.clear_health_for_tests()
    yield
    desk_ai.clear_health_for_tests()


def test_auto_chain_skips_failed_and_cooling_models():
    import time

    a, b, c, d = _cand("a", 0), _cand("b", 1), _cand("c", 2, "tokenharbor", "deepseek"), _cand("d", 3)
    pref = _pref("auto")
    now = time.time()
    assert [x.id for x in desk_ai._order_chain([a, b, c, d], pref, now)] == ["a", "b", "c", "d"]

    # A quota/billing error cools a down; an auth failure cools b down.
    desk_ai._mark_fail(a, "429 rate limit: quota exceeded")
    desk_ai._mark_fail(b, "401 unauthorized")
    assert desk_ai._is_cooling(a, now)
    assert desk_ai._is_cooling(b, now)
    chain = [x.id for x in desk_ai._order_chain([a, b, c, d], pref, now)]
    assert chain == ["c", "d"]

    # After cooldown expires the model returns to the roster; healthy models still rank first.
    later = now + 700.0
    desk_ai._mark_ok(c, 420.0)
    chain_later = [x.id for x in desk_ai._order_chain([a, b, c, d], pref, later)]
    assert chain_later[0] == "c"
    assert set(chain_later) == {"a", "b", "c", "d"}


def test_manual_primary_respects_allow_fallback():
    a, b, c = _cand("a", 0), _cand("b", 1), _cand("c", 2, "tokenharbor", "deepseek")
    now = 1000.0

    pinned = _pref("manual", "c", allow_fallback=False)
    assert [x.id for x in desk_ai._order_chain([a, b, c], pinned, now)] == ["c"]

    # Primary goes down: with failover off the council has no candidate; with it on, it auto-replaces.
    desk_ai._mark_fail(c, "402 insufficient balance")
    assert desk_ai._order_chain([a, b, c], pinned, now) == []
    pinned_fb = _pref("manual", "c", allow_fallback=True)
    assert [x.id for x in desk_ai._order_chain([a, b, c], pinned_fb, now)] == ["a", "b"]

    # A healthy manual primary is always attempted first, even if it is not the highest-ranked.
    desk_ai._mark_ok(b, 300.0)
    pinned_b = _pref("manual", "b", allow_fallback=True)
    chain = [x.id for x in desk_ai._order_chain([a, b, c], pinned_b, now)]
    assert chain[0] == "b" and "c" not in chain


@pytest.mark.asyncio
async def test_review_fails_over_automatically_and_returns_valid_verdict(monkeypatch):
    a, b, c, d = _cand("a", 0), _cand("b", 1), _cand("c", 2, "tokenharbor", "deepseek"), _cand("d", 3)
    candidates = [a, b, c, d]
    calls: list[str] = []

    async def _fake_list(db, user_id):
        return candidates

    async def _fake_chat(db, user, cand, messages, *, max_tokens, temperature, timeout):
        calls.append(cand.id)
        if cand.id == "a":
            raise LLMError("429 rate limit exceeded")
        if cand.id == "b":
            raise LLMError("timed out waiting for provider")
        return {"text": '```json\n{"verdict":"APPROVE","confidence":73,"thesis":"Aligned multi-timeframe trend.","risk":"Reversal risk."}\n```'}

    monkeypatch.setattr(desk_ai, "list_candidates", _fake_list)
    monkeypatch.setattr(desk_ai, "_chat_with_candidate", _fake_chat)

    result = await desk_ai.review_candidate(_FakeDB(), "u1", _context(), fallback_threshold=62.0)
    assert result["verdict"] == "APPROVE" and result["confidence"] == 73
    assert result["candidate_id"] == "c" and result["fallback"] is True
    assert "replaced automatically" in (result["fallback_reason"] or "")
    assert result["thesis"] == "Aligned multi-timeframe trend."
    assert [x["candidate_id"] for x in result["attempts"]] == ["a", "b", "c"]
    assert [x["ok"] for x in result["attempts"]] == [False, False, True]
    # The two broken models are now cooling; the next review should go straight to the healthy one.
    assert calls == ["a", "b", "c"]
    chain = [x.id for x in desk_ai._order_chain(candidates, _pref("auto"), __import__("time").time())]
    assert chain and chain[0] == "c"
    calls.clear()
    second = await desk_ai.review_candidate(_FakeDB(), "u1", _context(), fallback_threshold=62.0)
    assert second["verdict"] == "APPROVE" and second["candidate_id"] == "c" and second["fallback"] is False
    assert calls == ["c"]


@pytest.mark.asyncio
async def test_review_falls_back_to_quant_rules_when_all_models_fail(monkeypatch):
    cands = [_cand("a", 0), _cand("b", 1)]

    async def _fake_list(db, user_id):
        return cands

    async def _fake_chat(*args, **kwargs):
        raise LLMError("402 insufficient balance")

    monkeypatch.setattr(desk_ai, "list_candidates", _fake_list)
    monkeypatch.setattr(desk_ai, "_chat_with_candidate", _fake_chat)

    weak = await desk_ai.review_candidate(_FakeDB(), "u1", _context(score=55.0), fallback_threshold=62.0)
    assert weak["fallback"] is True and weak["provider"] == "quant-fallback"
    assert weak["verdict"] == "WAIT" and weak["confidence"] == 55.0
    assert len(weak["attempts"]) == 2 and all(not x["ok"] for x in weak["attempts"])
    assert "all AI providers failed" in (weak["fallback_reason"] or "")

    desk_ai.clear_health_for_tests()
    strong = await desk_ai.review_candidate(_FakeDB(), "u1", _context(score=75.0), fallback_threshold=62.0)
    assert strong["fallback"] is True and strong["verdict"] == "APPROVE" and strong["confidence"] == 75.0


def test_verdict_parser_rejects_bad_responses():
    parsed = desk_ai._parse_verdict('{"verdict":"reject","confidence":140,"thesis":"t","risk":"r"}')
    assert parsed["verdict"] == "REJECT" and parsed["confidence"] == 100.0
    with pytest.raises(LLMError):
        desk_ai._parse_verdict("I'm sorry, but I can't help with that.")
    with pytest.raises(LLMError):
        desk_ai._parse_verdict('{"verdict":"MAYBE","confidence":50}')
    with pytest.raises(LLMError):
        desk_ai._parse_verdict("")


def _facts(messages):
    return json.loads(messages[1]["content"].split("JSON):\n", 1)[1])


def test_review_messages_state_momentum_signs_explicitly():
    """Small models must not flip falling returns into 'positive momentum'."""
    msgs = desk_ai._review_messages({
        "symbol": "ADA/USDT", "name": "Cardano", "asset_class": "crypto", "side": "short", "score": 81.8,
        "price": 0.1324, "r_1m_pct": -0.04, "r_3m_pct": -0.15, "r_15m_pct": -0.45, "r_60m_pct": -0.38,
        "atr_pct": 0.18, "quote_volume": 16_100_000.0, "round_trip_cost_pct": 0.10, "stop_pct": 0.35,
        "take_profit_pct": 0.70, "rr": 2.0, "leverage": 5.0, "trades_count": 4, "wins": 1, "losses": 3,
        "equity": 0.913, "starting_capital": 1.0, "target_equity": 300.0,
    })
    system, facts = msgs[0]["content"], _facts(msgs)
    assert "Read return signs literally" in system
    assert "NOT by themselves grounds to reject" in system
    assert facts["quant_gate_passed"] is True
    assert facts["momentum_summary"].startswith("1m -0.04% (falling), 3m -0.15% (falling)")
    assert "supporting the proposed SHORT" in facts["momentum_summary"]
    assert facts["session"]["note"].startswith("context only")

    mixed = _facts(desk_ai._review_messages({
        "side": "short", "r_1m_pct": 0.0, "r_3m_pct": 0.10, "r_15m_pct": -0.40, "r_60m_pct": -0.20,
    }))
    assert "not all of 3m/15m/60m agree" in mixed["momentum_summary"]

    long_setup = _facts(desk_ai._review_messages({
        "side": "long", "r_1m_pct": 0.05, "r_3m_pct": 0.11, "r_15m_pct": 0.40, "r_60m_pct": 0.60,
    }))
    assert "all aligned UP, supporting the proposed LONG" in long_setup["momentum_summary"]
