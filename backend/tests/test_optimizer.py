"""Parameter optimizer: grid construction, strict IS/OOS separation, robustness."""
import json
import math

import numpy as np
import pandas as pd
import pytest

from app.services import backtest_optimizer as bo
from app.services.backtest_optimizer import (
    MAX_CANDIDATES,
    OBJECTIVES,
    PARAM_SCHEMAS,
    _build_candidates,
    optimize_strategy,
    optimizer_catalog,
    validate_optimizer_request,
)
from app.services.market_data import MarketDataService


@pytest.fixture(scope="module")
def bars():
    df = MarketDataService.to_frame(MarketDataService.synthetic_bars("MSFT", "2023-01-02", "2024-06-28", "1d"))
    assert 480 < len(df) < 700
    return df


# --------------------------------------------------------------------------- #
# Grid construction
# --------------------------------------------------------------------------- #
def test_optimizer_catalog_describes_method_and_limits():
    cat = optimizer_catalog()
    assert [s["id"] for s in cat["strategies"]] == list(PARAM_SCHEMAS.keys())
    for strat in cat["strategies"]:
        assert strat["params"] and all({"name", "label", "values", "default"} <= set(p) for p in strat["params"])
        for p in strat["params"]:
            assert p["default"] in p["values"], f"{strat['id']}.{p['name']} default missing from its grid"
    assert [o["id"] for o in cat["objectives"]] == list(OBJECTIVES)
    assert cat["max_candidates"] == MAX_CANDIDATES == 36
    assert cat["min_bars"] == 120 and cat["default_is_fraction"] == 0.7
    notes = " ".join(cat["notes"]).lower()
    assert "in-sample" in notes and "holdout" in notes and "deflated" in notes and "not guarantee" in notes


@pytest.mark.parametrize(
    "strategy, expected_count",
    [("ensemble", 8), ("hybrid", 15), ("ml", 8), ("ma_cross", 30), ("momentum", 8), ("mean_reversion", 8), ("breakout", 25)],
)
def test_default_grids_include_defaults_and_respect_caps(strategy, expected_count):
    schema = PARAM_SCHEMAS[strategy]
    cands = _build_candidates(strategy, {}, None)
    assert len(cands) == expected_count <= MAX_CANDIDATES
    defaults = {spec["name"]: spec["default"] for spec in schema}
    assert defaults in cands
    for cand in cands:
        assert set(cand) == {spec["name"] for spec in schema}
        for spec in schema:
            assert cand[spec["name"]] in spec["values"]
        if strategy == "ma_cross":
            assert cand["fast"] < cand["slow"]
        if strategy == "breakout":
            assert cand["breakout_lower"] < cand["breakout_upper"] - 0.05 + 1e-12


def test_base_params_extras_are_preserved_in_candidates():
    cands = _build_candidates("ensemble", {"threshold": 0.12, "weights": {"trend": 0.4}, "note": "x"}, {"threshold": [0.1, 0.2]})
    # The grid omits the default threshold (0.12), so the default candidate is
    # injected first; every candidate keeps the extra base params.
    assert [c["threshold"] for c in cands] == [0.12, 0.1, 0.2]
    assert all(c["weights"] == {"trend": 0.4} and c["note"] == "x" for c in cands)
    # When the grid already contains the default, nothing extra is injected.
    cands2 = _build_candidates("ensemble", {"weights": {"trend": 0.4}}, {"threshold": [0.1, 0.12, 0.2]})
    assert [c["threshold"] for c in cands2] == [0.1, 0.12, 0.2]
    assert all(c["weights"] == {"trend": 0.4} for c in cands2)


def test_partial_grid_uses_schema_values_for_other_axes():
    cands = _build_candidates("ma_cross", {}, {"fast": [5, 10]})
    slows = [spec for spec in PARAM_SCHEMAS["ma_cross"] if spec["name"] == "slow"][0]["values"]
    # 2 fast values x 6 slow values, minus invalid fast >= slow combinations (10>=20 never; 5,10 < all slows) = 12
    assert len(cands) == 12
    assert {c["slow"] for c in cands} == set(slows)


def test_grid_values_are_cleaned_deduplicated_and_sorted_by_product_order():
    cands = _build_candidates("momentum", {}, {"lookback": [5, 5, 10, 10.0, 20]})
    assert [c["lookback"] for c in cands] == [5, 10, 20]
    assert all(isinstance(c["lookback"], int) for c in cands)
    # A scalar is accepted as a single-valued grid.
    one = _build_candidates("momentum", {}, {"lookback": 15})
    assert one == [{"lookback": 15}]


def test_candidate_grid_is_truncated_to_max_keeping_extremes():
    grid = {
        "threshold": [0.05, 0.06, 0.07, 0.08, 0.09, 0.10, 0.11, 0.12, 0.13, 0.14, 0.15, 0.16],
        "ml_weight": [0.1, 0.25, 0.5, 0.75],  # 12 x 4 = 48 > 36
    }
    cands = _build_candidates("hybrid", {}, grid)
    assert len(cands) == MAX_CANDIDATES
    assert cands[0] == {"threshold": 0.05, "ml_weight": 0.1}
    assert cands[-1] == {"threshold": 0.16, "ml_weight": 0.75}
    # Deterministic
    assert cands == _build_candidates("hybrid", {}, grid)


def test_default_parameters_stay_within_cap():
    # ma_cross: 6 fast x 6 slow = 36 combos, 6 have fast >= slow -> 30 valid (under the cap)
    cands = _build_candidates("ma_cross", {}, None)
    assert len(cands) == 30
    assert len({(c["fast"], c["slow"]) for c in cands}) == 30
    # A custom grid that drops the default still builds (default cannot be inserted)
    cands = _build_candidates("momentum", {}, {"lookback": [7, 11]})
    assert [c["lookback"] for c in cands] == [7, 11]


@pytest.mark.parametrize(
    "grid, needle",
    [
        ({"bogus": [1, 2]}, "unknown grid parameter"),
        ({"lookback": "fast"}, "list of numbers"),
        ({"lookback": []}, "must not be empty"),
        ({"lookback": list(range(13))}, "at most 12 values"),
        ({"lookback": [True]}, "only numbers"),
        ({"lookback": ["5"]}, "only numbers"),
        ({"lookback": [float("nan")]}, "finite"),
        ({"lookback": [float("inf")]}, "finite"),
        ({"lookback": {"a": 1}}, "list of numbers"),
    ],
)
def test_build_candidates_rejects_invalid_grids(grid, needle):
    with pytest.raises(ValueError) as exc:
        _build_candidates("momentum", {}, grid)
    assert needle in str(exc.value)


def test_build_candidates_errors_for_incompatible_or_empty_product():
    with pytest.raises(ValueError) as exc:
        _build_candidates("ma_cross", {}, {"fast": [50, 100], "slow": [20, 30]})
    assert "No valid parameter combinations" in str(exc.value)
    with pytest.raises(ValueError):
        _build_candidates("breakout", {}, {"breakout_upper": [0.5], "breakout_lower": [0.45]})
    with pytest.raises(ValueError) as exc:
        _build_candidates("momentum", {}, ["not", "a", "dict"])
    assert "grid must be an object" in str(exc.value)


def test_validate_optimizer_request_fails_fast():
    cands = validate_optimizer_request("momentum", {}, {"lookback": [5, 10]}, "sharpe")
    assert [c["lookback"] for c in cands] == [5, 10]
    with pytest.raises(ValueError) as exc:
        validate_optimizer_request("rules", {}, None, "sharpe")
    assert "no tunable parameters" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        validate_optimizer_request("momentum", {}, None, "magic")
    assert "objective must be one of" in str(exc.value)
    with pytest.raises(ValueError):
        validate_optimizer_request("momentum", {}, {"nope": [1]}, "sharpe")


# --------------------------------------------------------------------------- #
# Input validation & short data
# --------------------------------------------------------------------------- #
def test_optimize_strategy_validates_inputs_before_running():
    df = pd.DataFrame({"close": np.arange(200, dtype=float) + 10})
    with pytest.raises(ValueError) as exc:
        optimize_strategy(df, strategy="rules")
    assert "no tunable parameters" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        optimize_strategy(df, strategy="ensemble", objective="magic")
    assert "objective must be one of" in str(exc.value)
    for frac in (0.49, 0.91, float("nan"), float("inf")):
        with pytest.raises(ValueError) as exc:
            optimize_strategy(df, strategy="ensemble", is_fraction=frac)
        assert "is_fraction" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        optimize_strategy(df, strategy="ensemble", is_fraction="abc")
    assert "is_fraction must be a number" in str(exc.value)
    for k in (0, 11):
        with pytest.raises(ValueError) as exc:
            optimize_strategy(df, strategy="ensemble", top_k=k)
        assert "top_k must be between 1 and 10" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        optimize_strategy(df, strategy="ensemble", top_k="abc")
    assert "top_k must be an integer" in str(exc.value)
    for cap in (0, -5, float("nan")):
        with pytest.raises(ValueError) as exc:
            optimize_strategy(df, strategy="ensemble", initial_capital=cap)
        assert "initial_capital must be a positive number" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        optimize_strategy(df, strategy="ensemble", base_params=["not", "a", "dict"])
    assert "params must be an object" in str(exc.value)
    with pytest.raises(ValueError):
        optimize_strategy(df, strategy="ensemble", grid={"bogus": [1]})


def test_optimize_strategy_returns_structured_error_for_short_data():
    short = pd.DataFrame({"close": np.linspace(10, 20, 60), "open": np.linspace(10, 20, 60), "high": np.linspace(10, 20, 60), "low": np.linspace(10, 20, 60), "volume": np.full(60, 1e6)})
    out = optimize_strategy(short, strategy="momentum", monte_carlo_paths=50)
    assert out["error"].startswith("Not enough data") and out["bars"] == 60
    none = optimize_strategy(None, strategy="momentum")
    assert "error" in none and none["bars"] == 0


# --------------------------------------------------------------------------- #
# IS / OOS methodology (deterministic fake engine)
# --------------------------------------------------------------------------- #
def test_winner_is_chosen_on_in_sample_and_holdout_scored_once(monkeypatch):
    fake_feats = pd.DataFrame(
        {"close": np.linspace(100.0, 130.0, 400)},
        index=pd.date_range("2023-01-02", periods=400, freq="B"),
    )
    monkeypatch.setattr(bo, "compute_features", lambda df: fake_feats)

    is_sharpe = {5: 0.5, 10: 1.8, 20: 1.2, 40: -0.3}
    oos_sharpe = {5: 2.5, 10: 0.8, 20: 1.5, 40: 0.1}
    calls = []

    def fake_run(feats, strategy, params=None, initial_capital=100_000.0, config=None, include_curve=True,
                 monte_carlo_enabled=True, symbol=None, include_returns=False, rules=None):
        params = dict(params or {})
        lb = int(params["lookback"])
        n = len(feats)
        calls.append({"n": n, "params": params, "curve": include_curve, "mc": monte_carlo_enabled, "returns": include_returns})
        if n == 280:  # in-sample prefix (round(400 * 0.7))
            sharpe, ret = is_sharpe[lb], is_sharpe[lb] * 10
        elif n == 120:  # untouched holdout
            sharpe, ret = oos_sharpe[lb], oos_sharpe[lb] * 10
        else:  # pragma: no cover - should never happen
            raise AssertionError(f"unexpected evaluation window of {n} bars")
        res = {
            "mode": "advanced",
            "metrics": {
                "sharpe": sharpe, "total_return_pct": ret, "max_drawdown_pct": -5.0, "sortino": sharpe * 1.2,
                "calmar": sharpe * 0.9, "trades": 12, "win_rate": 55.0, "profit_factor": 1.4, "final_equity": 100_000 * (1 + ret / 100),
                "exposure_pct": 40.0, "bar": "ignored-extra-key",
            },
            "trade_log": [], "warnings": [],
        }
        if include_returns:
            res["_returns"] = [0.004 * (1 if i % 3 else -1) + 0.0015 for i in range(60)]
        return res

    monkeypatch.setattr(bo, "_run_on_features", fake_run)
    raw_df = pd.DataFrame({"close": np.linspace(100.0, 130.0, 400)})

    out = optimize_strategy(
        raw_df,
        strategy="momentum",
        base_params={"extra_scale": 0.7},
        config={"fee_bps": 3},
        objective="sharpe",
        is_fraction=0.7,
        top_k=2,
        grid={"lookback": [5, 10, 20, 40]},
        monte_carlo_paths=75,
        seed=9,
    )
    assert "error" not in out

    # 1) Every candidate scored once in-sample (prefix only, no curve, returns kept internally).
    is_calls = [c for c in calls if c["n"] == 280]
    assert len(is_calls) == 4 and all(c["curve"] is False and c["mc"] is False and c["returns"] is True for c in is_calls)
    assert {c["params"]["lookback"] for c in is_calls} == {5, 10, 20, 40}
    assert all(c["params"]["extra_scale"] == 0.7 for c in is_calls)

    # 2) Exactly one full holdout evaluation for the in-sample winner (lookback=10; best IS sharpe 1.8).
    holdout_calls = [c for c in calls if c["n"] == 120 and c["curve"] is True]
    assert len(holdout_calls) == 1
    assert holdout_calls[0]["params"] == {"extra_scale": 0.7, "lookback": 10}
    assert holdout_calls[0]["returns"] is True and holdout_calls[0]["mc"] is False

    # 3) Top-k OOS comparison: only the remaining k-1 candidates (rank 2 = lookback 20), no curves.
    extra_oos = [c for c in calls if c["n"] == 120 and c["curve"] is False]
    assert len(extra_oos) == 1 and extra_oos[0]["params"]["lookback"] == 20
    assert len(calls) == 6

    # Winner was chosen by IS even though its OOS result is worse than runner-up's.
    assert out["winner"]["params"] == {"lookback": 10}
    assert out["winner"]["objective_value"] == 1.8
    assert out["holdout"]["sharpe"] == 0.8
    assert out["oos_result"]["mode"] == "holdout"
    assert out["oos_result"]["params"]["lookback"] == 10
    assert out["oos_result"]["params"]["extra_scale"] == 0.7
    assert "_returns" not in out["oos_result"]

    lb = out["leaderboard"]
    assert [row["params"]["lookback"] for row in lb] == [10, 20, 5, 40]
    assert [row["objective_value"] for row in lb] == [1.8, 1.2, 0.5, -0.3]
    assert all(set(row["params"]) == {"lookback"} for row in lb)  # extras hidden in public leaderboard
    assert all("bar" not in row["metrics"] and "ignored-extra-key" not in row["metrics"] for row in lb)
    assert all(row["metrics"]["objective_value"] == row["objective_value"] for row in lb)

    top = out["top_oos"]
    assert [t["params"]["lookback"] for t in top] == [10, 20]
    assert [t["is_winner"] for t in top] == [True, False]
    assert top[0]["oos"]["sharpe"] == 0.8 and top[1]["oos"]["sharpe"] == 1.5
    assert top[0]["is_objective"] == 1.8 and top[1]["is_objective"] == 1.2

    d = fake_feats.index
    assert out["split"] == {
        "is_fraction": 0.7,
        "is_start": str(d[0])[:10],
        "is_end": str(d[279])[:10],
        "is_bars": 280,
        "oos_start": str(d[280])[:10],
        "oos_end": str(d[399])[:10],
        "oos_bars": 120,
        "bars": 400,
    }
    assert out["split"]["is_end"] < out["split"]["oos_start"]  # chronological, non-overlapping
    assert out["n_candidates"] == 4 and out["n_valid"] == 4 and out["n_skipped"] == 0
    assert out["deflated_sharpe"]["available"] is True and out["deflated_sharpe"]["n_trials"] == 4
    assert out["monte_carlo"]["available"] is True and out["monte_carlo"]["paths"] == 75 and out["monte_carlo"]["seed"] == 9
    assert out["config"]["fee_bps"] == 3.0
    assert out["objective"] == "sharpe" and out["objective_label"] == "Sharpe ratio"
    assert any("in-sample" in w for w in out["warnings"])
    json.dumps(out, allow_nan=False)


def test_top_k_capped_by_number_of_valid_candidates(monkeypatch):
    fake_feats = pd.DataFrame({"close": np.linspace(10, 20, 200)}, index=pd.date_range("2023-01-02", periods=200, freq="B"))
    monkeypatch.setattr(bo, "compute_features", lambda df: fake_feats)

    def fake_run(feats, strategy, params=None, **kwargs):
        lb = int((params or {})["lookback"])
        res = {"mode": "advanced", "metrics": {"sharpe": float(lb), "total_return_pct": float(lb), "trades": 3}, "warnings": []}
        if kwargs.get("include_returns"):
            res["_returns"] = [0.002 * ((-1) ** i) + 0.001 for i in range(50)]
        return res

    monkeypatch.setattr(bo, "_run_on_features", fake_run)
    out = optimize_strategy(pd.DataFrame({"close": np.linspace(10, 20, 200)}), strategy="momentum", grid={"lookback": [5, 15]}, top_k=8, monte_carlo_paths=50)
    assert len(out["top_oos"]) == 2 and [t["rank"] for t in out["top_oos"]] == [1, 2]
    assert out["n_candidates"] == 2 and out["deflated_sharpe"]["n_trials"] == 2


# --------------------------------------------------------------------------- #
# Real engine integration
# --------------------------------------------------------------------------- #
def test_optimize_strategy_end_to_end(bars):
    out = optimize_strategy(
        bars,
        strategy="mean_reversion",
        config={"fee_bps": 1, "slippage_bps": 1, "sizing": "fixed_fraction", "fixed_fraction_pct": 25},
        objective="sharpe",
        is_fraction=0.65,
        top_k=3,
        initial_capital=50_000.0,
        grid={"z_entry": [0.5, 1.0, 1.5, 2.0]},
        monte_carlo_paths=60,
        seed=5,
        symbol="MSFT",
    )
    assert "error" not in out, out.get("error")
    n = len(bars)
    split = out["split"]
    assert split["bars"] == n and split["is_bars"] == round(n * 0.65) and split["is_bars"] + split["oos_bars"] == n
    assert split["is_start"] == str(bars.index[0])[:10] and split["oos_end"] == str(bars.index[-1])[:10]
    assert split["is_end"] < split["oos_start"]

    assert out["n_candidates"] == 4 and out["n_valid"] == 4 and out["n_skipped"] == 0
    board = out["leaderboard"]
    assert [r["rank"] for r in board] == [1, 2, 3, 4]
    values = [r["objective_value"] for r in board]
    assert values == sorted(values, reverse=True)
    assert all(math.isfinite(v) for v in values)
    assert {r["params"]["z_entry"] for r in board} == {0.5, 1.0, 1.5, 2.0}

    # In-sample winner is scored once on the holdout; holdout period is the untouched suffix.
    assert out["winner"]["params"] == board[0]["params"]
    assert out["winner"]["objective_value"] == board[0]["objective_value"]
    assert out["winner"]["is_metrics"]["sharpe"] == board[0]["metrics"]["sharpe"]
    oos = out["oos_result"]
    assert oos["mode"] == "holdout" and oos["strategy"] == "mean_reversion" and oos["symbol"] == "MSFT"
    assert oos["params"]["z_entry"] == board[0]["params"]["z_entry"]
    assert oos["period"]["bars"] == split["oos_bars"] and oos["period"]["start"] == split["oos_start"]
    assert oos["initial_capital"] == 50_000.0
    assert oos["equity_curve"] and oos["config"]["fixed_fraction_pct"] == 25.0
    assert out["holdout"]["objective_value"] == out["winner"]["oos_metrics"]["objective_value"]
    assert "_returns" not in oos and "_returns" not in out

    top = out["top_oos"]
    assert len(top) == 3 and [t["rank"] for t in top] == [1, 2, 3]
    assert [t["is_winner"] for t in top] == [True, False, False]
    assert [t["params"] for t in top] == [r["params"] for r in board[:3]]
    assert top[0]["oos"]["sharpe"] == out["holdout"]["sharpe"]
    assert all(t["oos"] is not None for t in top)

    assert out["deflated_sharpe"]["available"] is True and out["deflated_sharpe"]["n_trials"] == 4
    assert out["monte_carlo"]["available"] is True and out["monte_carlo"]["paths"] == 60 and out["monte_carlo"]["seed"] == 5
    assert out["warnings"] and any("in-sample" in w for w in out["warnings"])
    json.dumps(out, allow_nan=False)
