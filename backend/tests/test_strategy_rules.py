"""Strategy Lab declarative rule DSL: validation, limits, evaluation, no look-ahead."""
import numpy as np
import pandas as pd
import pytest

from app.services.features import compute_features
from app.services.market_data import MarketDataService
from app.services.strategy_rules import (
    INDICATOR_CATALOG,
    MAX_CONDITIONS,
    OPERATORS,
    RuleError,
    describe_rules,
    evaluate_rules,
    indicator_catalog,
    operator_catalog,
    validate_rules,
)


def _frame(**cols):
    n = len(next(iter(cols.values())))
    idx = pd.date_range("2022-01-03", periods=n, freq="B")
    return pd.DataFrame(cols, index=idx)


def _simple(name="simple", op="gt", right=0):
    return {
        "name": name,
        "long_entry": {"left": "close", "op": op, "right": right},
        "long_exit": {"left": "close", "op": "lt", "right": right},
    }


# --------------------------------------------------------------------------- #
# Catalog & validation
# --------------------------------------------------------------------------- #
def test_catalog_lists_indicators_and_operators():
    cats = indicator_catalog()
    keys = {c["key"] for c in cats}
    assert keys == set(INDICATOR_CATALOG)
    assert {"close", "sma_50", "rsi_14", "macd_hist", "atr_pct", "vol_20", "zscore_20"} <= keys
    assert all({"key", "label", "category", "description"} <= set(c) for c in cats)
    ops = operator_catalog()
    assert {o["key"] for o in ops} == set(OPERATORS) == {"gt", "gte", "lt", "lte", "cross_above", "cross_below"}


def test_every_catalog_indicator_exists_in_computed_features():
    df = MarketDataService.to_frame(MarketDataService.synthetic_bars("AAPL", "2022-01-03", "2023-06-30", "1d"))
    feats = compute_features(df)
    missing = set(INDICATOR_CATALOG) - set(feats.columns)
    assert not missing, f"catalog lists indicators the feature engine does not produce: {sorted(missing)}"


def test_validate_normalises_ruleset():
    raw = {
        "name": "  Pullback  ",
        "long_entry": {"all": [{"left": "close", "op": "gt", "right": "sma_50"}, {"left": "rsi_14", "op": "lt", "right": 35}]},
        "long_exit": {"any": [{"left": "rsi_14", "op": "gte", "right": 65}, {"left": "close", "op": "cross_below", "right": "sma_50"}]},
        "notes": "kept out of the normalised object",
    }
    out = validate_rules(raw)
    assert out["name"] == "Pullback"
    assert out["allow_short"] is False
    assert out["long_entry"]["all"][1]["right"] == 35.0 and isinstance(out["long_entry"]["all"][1]["right"], float)
    assert out["long_exit"]["any"][1]["op"] == "cross_below"
    # normalization returns a fresh object; input is not mutated
    assert raw["long_entry"]["all"][1]["right"] == 35


def test_validate_accepts_not_groups_and_nesting():
    rules = _simple()
    rules["long_entry"] = {
        "all": [
            {"not": {"left": "rsi_14", "op": "gt", "right": 70}},
            {"any": [{"left": "close", "op": "gt", "right": "sma_20"}, {"left": "mom_20", "op": "gt", "right": 0.02}]},
        ]
    }
    out = validate_rules(rules)
    assert "not" in out["long_entry"]["all"][0]


def test_validate_default_name_applied():
    out = validate_rules(_simple(name="   "))
    assert out["name"] == "Custom rules"


@pytest.mark.parametrize(
    "rules, needle",
    [
        ([], "rules must be an object"),
        ({}, "requires 'long_entry'"),
        ({"long_entry": {"left": "close", "op": "gt", "right": 1}}, "requires 'long_exit'"),
        ({"name": "x", "long_entry": {"left": "close", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}, "evil": 1}, "unknown ruleset field"),
        ({"long_entry": {"left": "nope", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "unknown indicator"),
        ({"long_entry": {"left": "close", "op": "gt", "right": "nope"}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "unknown indicator"),
        ({"long_entry": {"left": "close", "op": "eval", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "unknown operator"),
        ({"long_entry": {"left": "close", "op": "gt", "right": 1, "extra": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "exactly left, op and right"),
        ({"long_entry": {"left": "close", "op": "gt", "right": float("nan")}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "JSON-serialisable"),
        ({"long_entry": {"left": "close", "op": "gt", "right": float("inf")}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "JSON-serialisable"),
        ({"long_entry": {"left": "close", "op": "gt", "right": True}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "must be a number"),
        ({"long_entry": {"left": "close", "op": "gt", "right": "1"}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "unknown indicator"),
        ({"long_entry": {"all": []}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "non-empty list"),
        ({"long_entry": {"all": {"left": "close", "op": "gt", "right": 1}}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "non-empty list"),
        ({"long_entry": {"xor": [{"left": "close", "op": "gt", "right": 1}]}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "exactly one of 'all', 'any' or 'not'"),
        ({"long_entry": {"all": [{"left": "close", "op": "gt", "right": 1}], "any": []}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "exactly one of"),
        ({"long_entry": {"left": "close", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}, "name": "x" * 81}, "at most 80"),
        ({"long_entry": {"left": "close", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}, "notes": "x" * 17000}, "too large"),
    ],
)
def test_validate_rejects_malformed_rules(rules, needle):
    with pytest.raises(RuleError) as exc:
        validate_rules(rules)
    assert needle in str(exc.value)


def test_validate_limits_condition_count():
    cond = {"left": "close", "op": "gt", "right": 1}
    ok = {"long_entry": {"any": [cond] * 12}, "long_exit": {"any": [cond] * (MAX_CONDITIONS - 12)}}
    validate_rules(ok)
    too_many = {"long_entry": {"any": [cond] * 13}, "long_exit": {"any": [cond] * (MAX_CONDITIONS - 12)}}
    with pytest.raises(RuleError) as exc:
        validate_rules(too_many)
    assert "at most 24 conditions" in str(exc.value)


def test_validate_limits_list_items_and_depth():
    cond = {"left": "close", "op": "gt", "right": 1}
    with pytest.raises(RuleError) as exc:
        validate_rules({"long_entry": {"any": [cond] * 25}, "long_exit": cond})
    assert "at most 24 items" in str(exc.value)

    deep = cond
    for _ in range(5):
        deep = {"not": deep}
    with pytest.raises(RuleError) as exc:
        validate_rules({"long_entry": deep, "long_exit": cond})
    assert "nested at most" in str(exc.value)

    ok_deep = cond
    for _ in range(4):
        ok_deep = {"all": [ok_deep]}
    validate_rules({"long_entry": ok_deep, "long_exit": cond})


def test_validate_short_rules_requirements():
    cond = {"left": "close", "op": "gt", "right": 1}
    base = {"long_entry": cond, "long_exit": cond}
    # Disabled: short rules are validated but optional.
    out = validate_rules({**base, "allow_short": False})
    assert out["allow_short"] is False and "short_entry" not in out
    # Enabled without short rules -> error.
    with pytest.raises(RuleError) as exc:
        validate_rules({**base, "allow_short": True})
    assert "short rules require" in str(exc.value)
    # Malformed short rule is never silently ignored, even when shorting is off.
    with pytest.raises(RuleError):
        validate_rules({**base, "short_entry": {"left": "nope", "op": "gt", "right": 1}})
    # Enabled with both short rules -> normalised.
    both = {"short_entry": {"left": "rsi_14", "op": "gt", "right": 70}, "short_exit": {"left": "rsi_14", "op": "lt", "right": 50}}
    out = validate_rules({**base, "allow_short": True, **both})
    assert out["allow_short"] is True and "short_entry" in out and "short_exit" in out


# --------------------------------------------------------------------------- #
# Evaluation semantics
# --------------------------------------------------------------------------- #
def test_evaluate_long_entry_exit_state_machine():
    feats = _frame(close=[1.0, 2.0, 3.0, 4.0, 3.0, 2.0, 1.0, 2.0, 3.0])
    rules = validate_rules({"long_entry": {"left": "close", "op": "gt", "right": 2.5}, "long_exit": {"left": "close", "op": "lt", "right": 2.5}})
    pos = evaluate_rules(feats, rules)
    assert pos.tolist() == [0.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0]


def test_evaluate_cross_semantics_touch_counts_as_cross():
    # Two real catalog indicators: close crossing its 50-bar SMA (flat at 2.0 here).
    feats = _frame(close=[1.0, 2.0, 3.0, 2.0, 1.0, 2.0, 3.0], sma_50=[2.0] * 7)
    up = validate_rules({"long_entry": {"left": "close", "op": "cross_above", "right": "sma_50"}, "long_exit": {"left": "close", "op": "lt", "right": 0}})
    cross_up = evaluate_rules(feats, up)
    # Entry fires when close crosses above 2.0 (touching counts as being at the level): i2 (2->3).
    # State persists after entry (exit never triggers).
    assert cross_up.tolist() == [0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0]
    down = validate_rules({"long_entry": {"left": "close", "op": "gt", "right": 0}, "long_exit": {"left": "close", "op": "cross_below", "right": "sma_50"}})
    cross_dn = evaluate_rules(feats, down)
    # Long from i0; cross_below fires at i4 (prev 2 >= 2, then 1 < 2) -> flat at i4, re-enters at i5.
    assert cross_dn.tolist() == [1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0]


def test_evaluate_not_group_inverts_and_operator_variants():
    feats = _frame(close=[4.0, 5.0, 6.0, 7.0, 8.0])
    rules = validate_rules(
        {
            "long_entry": {"not": {"left": "close", "op": "lt", "right": 5.0}},
            "long_exit": {"left": "close", "op": "gte", "right": 8.0},
        }
    )
    assert evaluate_rules(feats, rules).tolist() == [0.0, 1.0, 1.0, 1.0, 0.0]
    lte = validate_rules({"long_entry": {"left": "close", "op": "lte", "right": 5.0}, "long_exit": {"left": "close", "op": "gt", "right": 7.0}})
    assert evaluate_rules(feats, lte).tolist() == [1.0, 1.0, 1.0, 1.0, 0.0]


def test_evaluate_short_rules_and_long_only_override():
    feats = _frame(close=[1.0, 2.0, 3.0, 2.0, 1.0, 2.0])
    rules = validate_rules(
        {
            "allow_short": True,
            "long_entry": {"left": "close", "op": "gt", "right": 2.5},
            "long_exit": {"left": "close", "op": "lt", "right": 1.5},
            "short_entry": {"left": "close", "op": "lt", "right": 1.5},
            "short_exit": {"left": "close", "op": "gt", "right": 2.5},
        }
    )
    pos = evaluate_rules(feats, rules)
    # i0: short entry (<1.5); i2: short exit (>2.5) flips straight to long; i4: long exit (<1.5) flips back to short.
    assert pos.tolist() == [-1.0, -1.0, 1.0, 1.0, -1.0, -1.0]
    long_only = evaluate_rules(feats, rules, long_only=True)
    assert long_only.tolist() == [0.0, 0.0, 1.0, 1.0, 0.0, 0.0]


def test_evaluate_missing_feature_column_raises():
    feats = _frame(close=[1.0, 2.0, 3.0])
    rules = validate_rules({"long_entry": {"left": "rsi_14", "op": "gt", "right": 50}, "long_exit": {"left": "close", "op": "lt", "right": 1}})
    with pytest.raises(RuleError) as exc:
        evaluate_rules(feats, rules)
    assert "not available in feature frame" in str(exc.value)


def test_evaluate_is_causal_prefix_invariant():
    """Rules use only data up to bar t: truncating or mutating the future cannot
    change past signals (the engine separately executes at t+1 open)."""
    df = MarketDataService.to_frame(MarketDataService.synthetic_bars("AAPL", "2022-01-03", "2023-12-29", "1d"))
    feats = compute_features(df)
    rules = validate_rules(
        {
            "name": "causal",
            "long_entry": {"all": [{"left": "close", "op": "cross_above", "right": "sma_20"}, {"left": "rsi_14", "op": "lt", "right": 65}]},
            "long_exit": {"any": [{"left": "close", "op": "cross_below", "right": "sma_50"}, {"left": "rsi_14", "op": "gt", "right": 75}]},
        }
    )
    full = evaluate_rules(feats, rules)
    cut = 180
    prefix = evaluate_rules(feats.iloc[:cut], rules)
    assert prefix.tolist() == full.iloc[:cut].tolist()

    mutated = feats.copy()
    mutated.iloc[cut:, mutated.columns.get_loc("close")] *= 3.0
    mutated_series = evaluate_rules(mutated, rules)
    assert mutated_series.iloc[:cut].tolist() == full.iloc[:cut].tolist()


def test_describe_rules_is_readable():
    rules = validate_rules(
        {
            "name": "Trend pullback",
            "long_entry": {"all": [{"left": "close", "op": "gt", "right": "sma_200"}, {"not": {"left": "rsi_14", "op": "gt", "right": 70}}]},
            "long_exit": {"any": [{"left": "close", "op": "cross_below", "right": "sma_50"}, {"left": "rsi_14", "op": "lt", "right": 40}]},
        }
    )
    text = describe_rules(rules)
    assert text.startswith("Trend pullback |")
    assert "Long entry: (close > sma_200 AND not(rsi_14 > 70.0))" in text
    assert "Long exit: (close crosses below sma_50 OR rsi_14 < 40.0)" in text
    assert "Short entry" not in text


def test_evaluate_empty_frame_returns_empty_series():
    rules = validate_rules(_simple())
    out = evaluate_rules(pd.DataFrame({"close": pd.Series(dtype=float)}), rules)
    assert len(out) == 0
