"""Tests for the AI Council voting, debate consensus and accountability helpers."""
from __future__ import annotations

from app.services import ai_council


def _entry(label, action, confidence, weight=1.0, provider="p", model="m"):
    return {
        "provider": provider, "model": model, "label": label, "weight": weight,
        "round1": {"action": action, "confidence": confidence, "rationale": f"{label} view", "key_risks": [f"{label} risk"]},
        "round2": None,
        "final": {"action": action, "confidence": confidence, "rationale": f"{label} final", "key_risks": [f"{label} risk"]},
        "changed": False,
        "error": None,
    }


def test_normalize_vote_accepts_percent_confidence_and_sanitizes():
    v = ai_council._normalize_vote({
        "action": "buy", "confidence": 82, "rationale": "strong trend",
        "key_risks": ["gap risk", "", 123], "invalidation": "below 3500",
    })
    assert v["action"] == "BUY" and v["confidence"] == 0.82
    assert v["key_risks"] == ["gap risk", "123"]
    bad = ai_council._normalize_vote({"action": "moon", "confidence": "nope"})
    assert bad["action"] == "HOLD" and bad["confidence"] == 0.0
    assert ai_council._normalize_vote("not json")["action"] == "HOLD"


def test_weighted_consensus_picks_majority_and_reports_dissent():
    entries = [
        _entry("A", "BUY", 0.8),
        _entry("B", "BUY", 0.6),
        _entry("C", "SELL", 0.9),
        _entry("D", "HOLD", 0.5),
    ]
    out = ai_council._weighted_consensus(entries)
    assert out["action"] == "BUY"
    assert out["counts"] == {"BUY": 2, "SELL": 1, "HOLD": 1}
    assert out["net_score"] > 0.2
    assert [d["label"] for d in out["dissent"]] == ["C", "D"]
    assert "Council BUY" in out["summary"]
    assert "model confidence" in out["summary"]
    assert out["key_risks"]


def test_weighted_consensus_balanced_split_is_hold():
    entries = [
        _entry("A", "BUY", 0.8),
        _entry("B", "SELL", 0.8),
    ]
    out = ai_council._weighted_consensus(entries)
    assert out["action"] == "HOLD"
    assert abs(out["net_score"]) < 1e-9


def test_reputation_weight_changes_consensus_influence():
    # A high-reputation SELL outweighs two low-reputation BUYs.
    entries = [
        _entry("high-rep", "SELL", 0.8, weight=1.5),
        _entry("low-1", "BUY", 0.8, weight=0.5),
        _entry("low-2", "BUY", 0.8, weight=0.5),
    ]
    out = ai_council._weighted_consensus(entries)
    assert out["action"] == "SELL"


def test_local_engine_vote_uses_high_conviction_or_hold():
    edge = {
        "high_conviction": {"passed": True, "action": "BUY", "checks_total": 6, "checks": []},
        "raw": {"action": "BUY", "confidence": 0.42},
        "historical": {"high_conviction": {"hit_rate": 0.55, "hits": 11, "signals": 20}},
        "notes": ["note one"],
    }
    v = ai_council._local_vote(edge)
    assert v["action"] == "BUY" and v["confidence"] >= 0.5
    hold_edge = {
        "high_conviction": {"passed": False, "action": "HOLD", "checks_total": 6, "checks": []},
        "raw": {"action": "HOLD", "confidence": 0.1},
        "historical": {}, "notes": [],
    }
    assert ai_council._local_vote(hold_edge)["action"] == "HOLD"


def test_reputation_public_snapshot():
    class Rep:
        weight = 1.2
        correct = 3
        wrong = 1
        total = 4

    out = ai_council._rep_public(Rep())
    assert out["weight"] == 1.2 and out["accuracy"] == 0.75
    assert ai_council._rep_public(None)["weight"] == 1.0
