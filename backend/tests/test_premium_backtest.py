"""Premium backtester: event-driven engine, robustness analytics and research API."""
import json
import math
import uuid
from collections import Counter

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import robustness
from app.services.advanced_backtest import (
    CONFIG_DEFAULTS,
    SIZING_MODES,
    normalize_config,
    run_advanced_backtest,
)
from app.services.market_data import MarketDataService
from app.services.strategy_rules import validate_rules

RULES_ALWAYS_LONG = validate_rules(
    {
        "name": "Always long test",
        "long_entry": {"left": "close", "op": "gt", "right": 0},
        "long_exit": {"left": "close", "op": "lt", "right": 0},
    }
)


@pytest.fixture(scope="module")
def bars():
    df = MarketDataService.to_frame(MarketDataService.synthetic_bars("AAPL", "2022-01-03", "2024-06-28", "1d"))
    assert len(df) > 800
    return df


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client):
    name = "pb_" + uuid.uuid4().hex[:8]
    reg = client.post(
        "/api/auth/register",
        json={"username": name, "email": f"{name}@example.com", "password": "Secret12345"},
    )
    assert reg.status_code == 200, reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _run(bars, **kwargs):
    kwargs.setdefault("monte_carlo", False)
    kwargs.setdefault("include_curve", False)
    res = run_advanced_backtest(bars, **kwargs)
    assert isinstance(res, dict) and not res.get("error"), res.get("error") if isinstance(res, dict) else res
    return res


# --------------------------------------------------------------------------- #
# Config validation
# --------------------------------------------------------------------------- #
def test_normalize_config_merges_defaults_and_casts():
    cfg = normalize_config({"fee_bps": 5, "time_stop_bars": 5.0, "long_only": True, "sizing": "kelly"})
    assert cfg["fee_bps"] == 5.0 and isinstance(cfg["fee_bps"], float)
    assert cfg["time_stop_bars"] == 5 and isinstance(cfg["time_stop_bars"], int)
    assert cfg["long_only"] is True and cfg["sizing"] == "kelly"
    assert cfg["slippage_bps"] == CONFIG_DEFAULTS["slippage_bps"]
    assert normalize_config(None) == CONFIG_DEFAULTS
    assert normalize_config({}) == CONFIG_DEFAULTS
    assert normalize_config({"fee_bps": None})["fee_bps"] == CONFIG_DEFAULTS["fee_bps"]
    # Float values for integer fields are rounded to int.
    assert normalize_config({"time_stop_bars": 2.7})["time_stop_bars"] == 3


@pytest.mark.parametrize(
    "raw, needle",
    [
        ([], "config must be an object"),
        ({"bogus": 1}, "unknown config field"),
        ({"sizing": "martingale"}, "sizing must be one of"),
        ({"long_only": "yes"}, "long_only must be a boolean"),
        ({"fee_bps": -1}, "between"),
        ({"fee_bps": 500}, "between"),
        ({"fee_bps": float("nan")}, "finite"),
        ({"fee_bps": "abc"}, "must be a number"),
        ({"time_stop_bars": True}, "must be a number"),
        ({"time_stop_bars": 1001}, "between 0 and 1000"),
        ({"max_drawdown_pct": 95}, "between 0.0 and 90.0"),
        ({"cooldown_bars": 101}, "between 0 and 100"),
        ({"fee_bps": None, "bogus": 1}, "unknown config field"),
    ],
)
def test_normalize_config_rejects_bad_values(raw, needle):
    with pytest.raises(ValueError) as exc:
        normalize_config(raw)
    assert needle in str(exc.value)


# --------------------------------------------------------------------------- #
# Engine behaviour
# --------------------------------------------------------------------------- #
def test_advanced_engine_result_contract(bars):
    res = run_advanced_backtest(
        bars,
        strategy="ensemble",
        symbol="AAPL",
        config={
            "stop_loss_pct": 5,
            "trailing_stop_pct": 8,
            "take_profit_pct": 20,
            "sizing": "vol_target",
            "impact_coef": 0.1,
            "max_participation_pct": 5,
        },
        monte_carlo=True,
        include_curve=True,
    )
    assert not res.get("error")
    assert res["mode"] == "advanced" and res["engine"] == "event_driven"
    assert res["symbol"] == "AAPL" and res["strategy"] == "ensemble"
    assert res["initial_capital"] == 100_000.0
    assert res["config"]["sizing"] == "vol_target" and res["config"]["stop_loss_pct"] == 5.0
    assert res["period"]["bars"] == len(bars) and res["period"]["start"] == "2022-01-03"
    assert isinstance(res["trade_log"], list) and len(res["trade_log"]) > 10
    assert isinstance(res["risk_events"], list)
    assert res["data_quality"]["bars"] == len(bars)

    # Trade ledger entries are complete and coherent.
    for t in res["trade_log"]:
        assert set(t) >= {
            "side", "entry_date", "exit_date", "entry_price", "exit_price", "quantity",
            "notional", "pnl", "return_pct", "bars_held", "exit_reason", "fees", "mfe_pct", "mae_pct",
        }
        assert t["side"] in ("long", "short") and t["bars_held"] >= 0 and t["quantity"] > 0
        assert t["exit_date"] >= t["entry_date"]
        assert t["pnl"] == pytest.approx((t["exit_price"] - t["entry_price"]) * t["quantity"] * (1 if t["side"] == "long" else -1) - t["fees"], abs=0.05)

    # Cost accounting is internally consistent: closed trades plus the entry fee
    # already paid on a still-open position (if any) equal total fees paid.
    costs = res["costs"]
    open_pos = res["open_position"]
    open_fee = open_pos["quantity"] * open_pos["entry_price"] * res["config"]["fee_bps"] / 10_000.0 if open_pos else 0.0
    assert costs["fees_paid"] == pytest.approx(sum(t["fees"] for t in res["trade_log"]) + open_fee, abs=0.5)
    assert costs["fees_paid"] == res["fees_paid"]
    assert costs["slippage_estimate"] > 0 and costs["impact_estimate"] > 0
    assert costs["total_friction_estimate"] == pytest.approx(costs["fees_paid"] + costs["slippage_estimate"], abs=0.02)

    # Equity curve points carry equity, benchmark, drawdown and rolling Sharpe.
    curve = res["equity_curve"]
    assert 100 <= len(curve) < len(bars)  # downsampled for the chart payload
    assert len(curve) <= 800
    assert curve[0]["date"] == "2022-01-03" and curve[-1]["date"] == "2024-06-28"
    assert all(p["drawdown_pct"] <= 0.0 for p in curve)
    assert any(p["rolling_sharpe_63"] is not None for p in curve[100:])
    assert curve[0]["equity"] == pytest.approx(100_000.0)

    # Monthly returns grid: 12 month slots per year, None for empty months.
    monthly = res["monthly_returns"]
    assert [row["year"] for row in monthly] == [2022, 2023, 2024]
    assert all(len(row["months"]) == 12 for row in monthly)
    assert res["best_month_pct"] >= res["worst_month_pct"]

    # Benchmark-relative metrics.
    for key in ("benchmark_return_pct", "excess_return_pct", "alpha_annual_pct", "beta", "information_ratio", "turnover_annual_pct"):
        assert key in res and math.isfinite(float(res[key]))
    assert res["benchmark_return_pct"] == pytest.approx((bars["close"].iloc[-1] / bars["close"].iloc[0] - 1) * 100, abs=0.05)
    assert res["metrics"]["sharpe"] == res["sharpe"]

    # Monte Carlo block present and in range.
    mc = res["monte_carlo"]
    assert mc["available"] is True and mc["paths"] == 1000 and mc["seed"] == 42
    assert mc["final_equity"]["p5"] <= mc["final_equity"]["p50"] <= mc["final_equity"]["p95"]
    assert sum(mc["histogram"]["counts"]) == mc["paths"]
    assert 0 <= mc["prob_profit_pct"] <= 100 and 0 <= mc["prob_dd_breach_pct"] <= 100

    # Everything must survive a strict JSON round-trip (no numpy scalars / NaN).
    json.dumps(res, allow_nan=False)
    assert "warnings" in res and isinstance(res["warnings"], list)


def test_costs_reduce_returns(bars):
    cheap = _run(bars, strategy="ensemble", config={"fee_bps": 0, "slippage_bps": 0, "spread_bps": 0, "impact_coef": 0})
    pricey = _run(
        bars,
        strategy="ensemble",
        config={"fee_bps": 50, "slippage_bps": 50, "spread_bps": 20, "impact_coef": 0.5, "max_participation_pct": 5},
    )
    assert cheap["costs"]["fees_paid"] == 0.0
    assert cheap["costs"]["slippage_estimate"] == 0.0 and cheap["costs"]["impact_estimate"] == 0.0
    assert pricey["costs"]["fees_paid"] > 0 and pricey["costs"]["slippage_estimate"] > 0 and pricey["costs"]["impact_estimate"] > 0
    assert pricey["final_equity"] < cheap["final_equity"]
    assert pricey["total_return_pct"] < cheap["total_return_pct"]
    # The cheapest possible execution must still yield non-negative fee totals.
    assert cheap["fees_paid"] == 0.0


def test_liquidity_cap_limits_fill_size(bars):
    cfg = {"max_participation_pct": 0.5, "sizing": "fixed_fraction", "fixed_fraction_pct": 100, "fee_bps": 0, "slippage_bps": 0}
    res = _run(bars, strategy="ensemble", config=cfg)
    assert res["data_quality"]["liquidity_capped_entries"] > 0
    # No trade notional can exceed 0.5 % of the entry bar's dollar volume
    # (volume x open, which is the price used to size the cap).
    volume = bars["volume"].to_numpy(dtype=float)
    open_px = bars["open"].to_numpy(dtype=float)
    vol_by_date = {str(d)[:10]: v * o for d, v, o in zip(bars.index, volume, open_px)}
    for t in res["trade_log"]:
        assert t["notional"] <= vol_by_date[t["entry_date"]] * 0.005 + 1.0


@pytest.mark.parametrize("mode", SIZING_MODES)
def test_every_sizing_mode_produces_valid_results(bars, mode):
    cfg = {"sizing": mode, "stop_loss_pct": 4, "cooldown_bars": 2}
    res = _run(bars, strategy="ensemble", config=cfg)
    assert res["config"]["sizing"] == mode
    assert res["final_equity"] > 0
    assert res["trades"] == len(res["trade_log"])
    assert 0.0 <= res["exposure_pct"] <= 100.0 * 1.2
    assert res["max_drawdown_pct"] <= 0.0
    assert math.isfinite(res["sharpe"]) and math.isfinite(res["total_return_pct"])
    if res["trades"]:
        assert res["avg_bars_held"] > 0 or res["trade_log"][0]["bars_held"] == 0


def test_fixed_fraction_scales_position_size(bars):
    small = _run(bars, strategy="ensemble", config={"fixed_fraction_pct": 10, "fee_bps": 0, "slippage_bps": 0})
    large = _run(bars, strategy="ensemble", config={"fixed_fraction_pct": 60, "fee_bps": 0, "slippage_bps": 0})
    assert small["exposure_pct"] < large["exposure_pct"]
    if small["trade_log"] and large["trade_log"]:
        assert max(t["notional"] for t in large["trade_log"]) > max(t["notional"] for t in small["trade_log"])


def test_long_only_never_shorts(bars):
    res = _run(bars, strategy="ensemble", config={"long_only": True})
    assert res["trades"] > 0
    assert {t["side"] for t in res["trade_log"]} == {"long"}
    both = _run(bars, strategy="ensemble", config={"long_only": False})
    assert "short" in {t["side"] for t in both["trade_log"]}


def test_time_stop_exits_after_exact_holding_period(bars):
    res = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"time_stop_bars": 5, "fee_bps": 0, "slippage_bps": 0})
    assert len(res["trade_log"]) > 20
    assert {t["exit_reason"] for t in res["trade_log"]} == {"time_stop"}
    assert {t["bars_held"] for t in res["trade_log"]} == {5}
    assert res["time_exits"] == len(res["trade_log"])


@pytest.mark.parametrize(
    "config, reason",
    [
        ({"stop_loss_pct": 2.0}, "stop_loss"),
        ({"trailing_stop_pct": 3.0}, "trailing_stop"),
        ({"take_profit_pct": 3.0}, "take_profit"),
    ],
)
def test_protective_exits_fire_with_expected_reason(bars, config, reason):
    res = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config=config)
    reasons = Counter(t["exit_reason"] for t in res["trade_log"])
    assert reasons[reason] > 5, reasons
    assert set(reasons) == {reason}  # no signal exits: the rule never exits by itself
    if reason == "trailing_stop":
        assert res["stop_exits"] >= reasons[reason]
    if reason == "take_profit":
        assert res["target_exits"] == reasons[reason]
        assert all(t["return_pct"] > 0 for t in res["trade_log"] if t["exit_reason"] == "take_profit")
    if reason == "stop_loss":
        assert all(t["return_pct"] < 0 for t in res["trade_log"])


def test_cooldown_blocks_immediate_reentry_after_stop(bars):
    no_cool = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"stop_loss_pct": 2.0, "cooldown_bars": 0})
    cooled = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"stop_loss_pct": 2.0, "cooldown_bars": 10})
    assert len(cooled["trade_log"]) < len(no_cool["trade_log"])
    # After a stop-out with a 10-bar cooldown, entries cannot happen within the next 10 bars.
    entries = [t["entry_date"] for t in cooled["trade_log"]]
    exits = [t["exit_date"] for t in cooled["trade_log"]]
    idx = {str(d)[:10]: i for i, d in enumerate(bars.index)}
    for exit_date in exits[:-1]:
        nxt = min((idx[e] for e in entries if idx[e] > idx[exit_date]), default=None)
        if nxt is not None:
            assert nxt - idx[exit_date] >= 11


def test_drawdown_circuit_breaker_halts_and_records_risk_events(bars):
    res = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"max_drawdown_pct": 1.0, "dd_pause_bars": 5})
    assert res["halt_exits"] > 0
    hazards = [t for t in res["trade_log"] if t["exit_reason"] == "drawdown_halt"]
    assert len(hazards) == res["halt_exits"]
    assert res["risk_events"] and all(ev["event"] == "drawdown_halt" for ev in res["risk_events"])
    assert all(ev["drawdown_pct"] <= -1.0 and ev["pause_bars"] == 5 for ev in res["risk_events"])
    assert len({ev["date"] for ev in res["risk_events"]}) == len(res["risk_events"])  # no duplicate dates


def test_engine_reports_errors_instead_of_raising(bars):
    assert "No price data" in run_advanced_backtest(bars.iloc[:0])["error"]
    assert "Not enough data" in run_advanced_backtest(bars.head(20))["error"]
    assert "Unknown strategy" in run_advanced_backtest(bars, strategy="does-not-exist")["error"]
    assert "rules are required" in run_advanced_backtest(bars, strategy="rules")["error"]
    # A rule referencing a valid indicator that the engine cannot supply never crashes silently.
    res = run_advanced_backtest(bars, strategy="rules", rules={"long_entry": {"left": "nope", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}})
    assert "error" in res


def test_rules_strategy_echoes_description_and_rules(bars):
    res = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"time_stop_bars": 10})
    assert res["strategy"] == "rules" and res["strategy_label"] == "Custom rules (Strategy Lab)"
    assert "Always long test" in res["rules_description"] and "Long entry" in res["rules_description"]
    assert res["rules"]["name"] == "Always long test"
    assert res["trades"] == len(res["trade_log"]) > 0
    plain = _run(bars, strategy="ensemble")
    assert plain["rules_description"] is None and "rules" not in plain


def test_open_position_marked_to_market(bars):
    res = _run(bars, strategy="rules", rules=RULES_ALWAYS_LONG, config={"fee_bps": 0, "slippage_bps": 0})
    op = res["open_position"]
    assert op is not None and op["side"] == "long"
    assert op["marked_price"] == pytest.approx(float(bars["close"].iloc[-1]), abs=1e-6)
    assert op["entry_date"] <= "2024-06-28"
    # Open position is marked at the last close and its unrealized move is in final equity.
    expected_open_pnl = (op["marked_price"] - op["entry_price"]) * op["quantity"]
    assert op["unrealized_pnl"] == pytest.approx(expected_open_pnl, abs=0.05)
    assert res["final_equity"] > 0


# --------------------------------------------------------------------------- #
# Robustness analytics
# --------------------------------------------------------------------------- #
def test_monte_carlo_deterministic_and_bounded():
    rng = np.random.default_rng(7)
    returns = rng.normal(0.0006, 0.012, 260)
    a = robustness.monte_carlo(returns, initial_capital=50_000, n_paths=300, seed=11)
    b = robustness.monte_carlo(returns, initial_capital=50_000, n_paths=300, seed=11)
    c = robustness.monte_carlo(returns, initial_capital=50_000, n_paths=300, seed=12)
    assert a == b  # reproducible from the seed
    assert a["histogram"]["counts"] != c["histogram"]["counts"]
    assert a["available"] is True and a["paths"] == 300 and a["horizon_bars"] == 260
    eq = a["final_equity"]
    assert eq["p1"] <= eq["p5"] <= eq["p25"] <= eq["p50"] <= eq["p75"] <= eq["p95"] <= eq["p99"]
    dd = a["max_drawdown_pct"]
    assert -100.0 <= dd["worst"] <= dd["p5"] <= dd["p50"] <= dd["p95"] <= 0.0
    assert 0.0 <= a["prob_profit_pct"] <= 100.0 and 0.0 <= a["prob_dd_breach_pct"] <= 100.0
    assert "not a forecast" in a["note"].lower()
    json.dumps(a, allow_nan=False)


def test_monte_carlo_paths_clamped_and_short_series_rejected():
    short = robustness.monte_carlo([0.01] * 9)
    assert short["available"] is False and "at least 10" in short["reason"]
    res = robustness.monte_carlo([0.001] * 40, n_paths=5)
    assert res["paths"] == 50  # clamped to the minimum
    big = robustness.monte_carlo([0.001, -0.002] * 30, n_paths=99999)
    assert big["paths"] == 5000  # clamped to the maximum


def test_deflated_sharpe_adjusts_for_trials_and_shape():
    assert robustness.deflated_sharpe([0.01] * 19) is None  # too few observations
    flat = robustness.deflated_sharpe([0.0] * 60)
    assert flat["available"] is False and "zero variance" in flat["reason"]

    rng = np.random.default_rng(3)
    good = rng.normal(0.0012, 0.008, 500)
    one = robustness.deflated_sharpe(good, n_trials=1)
    many = robustness.deflated_sharpe(good, n_trials=80)
    assert one["available"] and many["available"]
    assert one["n_trials"] == 1 and many["n_trials"] == 80
    assert 0.0 <= many["probability"] <= one["probability"] <= 1.0
    assert many["expected_max_sharpe_annual"] > one["expected_max_sharpe_annual"]
    assert many["deflated_sharpe"] == many["probability"]
    assert "Bailey" in many["method"]
    json.dumps(many, allow_nan=False)

    # Negative-edge series must not appear significant.
    bad = rng.normal(-0.0008, 0.01, 500)
    assert robustness.deflated_sharpe(bad, n_trials=20)["probability"] < 0.5


# --------------------------------------------------------------------------- #
# Research API
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fake_history(monkeypatch, bars):
    calls = {"n": 0}

    async def _fake(self, symbol, *args, **kwargs):
        calls["n"] += 1
        return bars.copy()

    monkeypatch.setattr(MarketDataService, "get_history_df", _fake)
    return calls


def test_catalog_requires_auth(client):
    assert client.get("/api/backtest/catalog").status_code == 401


def test_catalog_lists_engine_and_optimizer_schema(client, auth):
    r = client.get("/api/backtest/catalog", headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    ids = [s["id"] for s in body["strategies"]]
    assert {"hybrid", "ensemble", "ml", "ma_cross", "rules"} <= set(ids)
    rules_entry = next(s for s in body["strategies"] if s["id"] == "rules")
    assert rules_entry["custom"] is True

    schema = {c["key"]: c for c in body["config_schema"]}
    assert set(schema) == set(CONFIG_DEFAULTS)
    assert schema["sizing"]["options"] == list(SIZING_MODES)
    assert schema["long_only"]["type"] == "bool" and schema["long_only"]["default"] is False
    assert schema["fee_bps"]["min"] == 0.0 and schema["fee_bps"]["max"] == 200.0
    assert body["config_defaults"]["fixed_fraction_pct"] == 20.0

    indicator_keys = {i["key"] for i in body["rules"]["indicators"]}
    assert len(indicator_keys) >= 60
    assert {
        "supertrend_dir", "adx_14", "rsi_2", "donchian_upper_20",
        "keltner_upper_20", "vwap_20", "obv_ema_20", "stoch_k_14",
    } <= indicator_keys
    assert {o["key"] for o in body["rules"]["operators"]} == {"gt", "gte", "lt", "lte", "cross_above", "cross_below"}
    assert body["rules"]["max_conditions"] == 24 and body["rules"]["max_depth"] == 4

    opt = body["optimizer"]
    assert {
        "ensemble", "hybrid", "ml", "ma_cross", "momentum", "mean_reversion", "breakout",
        "supertrend", "donchian", "rsi2", "macd_trend", "adx_trend", "keltner_breakout", "trend_momentum",
    } <= {s["id"] for s in opt["strategies"]}
    assert "rules" not in body["optimizer_strategies"]
    assert {o["id"] for o in opt["objectives"]} >= {"sharpe", "calmar", "total_return_pct"}
    assert opt["max_candidates"] == 36 and opt["default_is_fraction"] == 0.7
    assert "hypothetical" in body["disclaimer"].lower() or "do not predict" in body["disclaimer"].lower()
    assert body["limits"]["min_bars_advanced"] == 80 and body["limits"]["min_bars_optimizer"] == 300


def test_advanced_endpoint_runs_strategy(client, auth, fake_history):
    r = client.post(
        "/api/backtest/advanced",
        json={
            "symbol": "AAPL",
            "strategy": "ensemble",
            "start_date": "2022-01-03",
            "end_date": "2024-06-28",
            "initial_capital": 50_000,
            "config": {"fee_bps": 2, "stop_loss_pct": 5, "sizing": "risk_per_trade"},
            "monte_carlo": False,
        },
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "advanced" and body["symbol"] == "AAPL"
    assert body["initial_capital"] == 50_000.0
    assert body["start_date"] == "2022-01-03" and body["end_date"] == "2024-06-28"
    assert body["data_source"] == "market_data_service"
    assert body["config"]["stop_loss_pct"] == 5.0 and body["config"]["sizing"] == "risk_per_trade"
    assert body["trades"] == len(body["trade_log"]) > 0
    assert body["equity_curve"] and "monte_carlo" not in body
    assert "_returns" not in body
    assert fake_history["n"] == 1


def test_advanced_endpoint_defaults_end_date_and_returns_monte_carlo(client, auth, fake_history):
    r = client.post(
        "/api/backtest/advanced",
        json={"symbol": "AAPL", "strategy": "momentum", "start_date": "2022-01-03", "monte_carlo": True},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["end_date"]) == 10 and body["end_date"] >= "2022-01-03"
    assert body["monte_carlo"]["available"] is True
    assert body["strategy"] == "momentum"


def test_advanced_endpoint_rules_strategy(client, auth, fake_history):
    rules = {
        "name": "API rules",
        "long_entry": {"all": [{"left": "close", "op": "gt", "right": "sma_50"}, {"left": "rsi_14", "op": "lt", "right": 65}]},
        "long_exit": {"any": [{"left": "close", "op": "cross_below", "right": "sma_50"}, {"left": "rsi_14", "op": "gt", "right": 75}]},
    }
    r = client.post(
        "/api/backtest/advanced",
        json={"symbol": "AAPL", "strategy": "rules", "rules": rules, "config": {"long_only": True}, "monte_carlo": False},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy"] == "rules" and "API rules" in body["rules_description"]
    assert body["rules"]["name"] == "API rules"
    assert {t["side"] for t in body["trade_log"]} <= {"long"}


@pytest.mark.parametrize(
    "payload, status, needle",
    [
        ({"symbol": "AAPL", "strategy": "nope"}, 400, "Unknown strategy"),
        ({"symbol": "AAPL", "strategy": "rules"}, 400, "rules are required"),
        ({"symbol": "AAPL", "strategy": "rules", "rules": {"long_entry": {"left": "nope", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}}, 400, "unknown indicator"),
        ({"symbol": "AAPL", "strategy": "rules", "rules": {"long_entry": {"left": "close", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}, "config": {"fee_bps": 99999}}, 400, "between"),
        ({"symbol": "AAPL", "strategy": "ensemble", "config": {"bogus": 1}}, 400, "unknown config field"),
        ({"symbol": "AAPL", "strategy": "ensemble", "rules": {"long_entry": {"left": "close", "op": "gt", "right": 1}, "long_exit": {"left": "close", "op": "lt", "right": 1}}}, 400, "only be used"),
        ({"symbol": "!!", "strategy": "ensemble"}, 400, "Invalid symbol"),
        ({"symbol": "AAPL", "strategy": "ensemble", "start_date": "2024-01-01", "end_date": "2022-01-01"}, 400, "end_date"),
        ({"symbol": "AAPL", "strategy": "ensemble", "start_date": "not-a-date"}, 400, "Invalid start_date"),
        ({"symbol": "AAPL", "strategy": "ensemble", "config": {"fee_bps": 1e309}}, 400, "finite"),
        ({"symbol": "AAPL", "strategy": "ensemble", "initial_capital": 0}, 422, "greater than 0"),
    ],
)
def test_advanced_endpoint_validation(client, auth, fake_history, payload, status, needle):
    r = client.post("/api/backtest/advanced", json=payload, headers=auth)
    assert r.status_code == status, r.text
    assert needle.lower() in r.text.lower()
    assert fake_history["n"] == 0  # invalid requests are rejected before any market data fetch


def test_advanced_endpoint_needs_enough_history(client, auth, monkeypatch, bars):
    async def _short(self, symbol, *args, **kwargs):
        return bars.head(40).copy()

    monkeypatch.setattr(MarketDataService, "get_history_df", _short)
    r = client.post("/api/backtest/advanced", json={"symbol": "AAPL", "strategy": "ensemble"}, headers=auth)
    assert r.status_code == 400
    assert "Not enough history" in r.text


def test_optimize_endpoint_returns_holdout_and_robustness(client, auth, fake_history):
    r = client.post(
        "/api/backtest/optimize",
        json={
            "symbol": "AAPL",
            "strategy": "ma_cross",
            "start_date": "2022-01-03",
            "end_date": "2024-06-28",
            "objective": "sharpe",
            "is_fraction": 0.7,
            "top_k": 2,
            "grid": {"fast": [5, 10], "slow": [20, 40]},
            "monte_carlo_paths": 80,
            "seed": 7,
        },
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "optimizer" and body["mode"] == "optimizer"
    assert body["strategy"] == "ma_cross" and body["objective"] == "sharpe"
    assert body["n_candidates"] == 4 and body["n_valid"] == 4 and body["n_skipped"] == 0
    split = body["split"]
    assert split["is_end"] < split["oos_start"] and split["is_bars"] + split["oos_bars"] == split["bars"]
    assert split["is_fraction"] == 0.7

    board = body["leaderboard"]
    assert len(board) == 4 and [row["rank"] for row in board] == [1, 2, 3, 4]
    values = [row["objective_value"] for row in board]
    assert values == sorted(values, reverse=True)
    assert all(set(row["params"]) == {"fast", "slow"} for row in board)
    assert board[0]["rank"] == 1

    # Winner = in-sample leader; holdout evaluated once for it.
    assert body["winner"]["params"] == board[0]["params"]
    assert body["winner"]["objective_value"] == board[0]["objective_value"]
    assert body["holdout"]["sharpe"] == body["winner"]["oos_metrics"]["sharpe"]
    oos = body["oos_result"]
    assert oos["mode"] == "holdout" and oos["strategy"] == "ma_cross"
    assert oos["params"] == board[0]["params"]
    assert oos["equity_curve"] and oos["period"]["bars"] == split["oos_bars"]
    assert oos["period"]["start"] == split["oos_start"] and oos["period"]["end"] == split["oos_end"]
    assert "_returns" not in oos and "_returns" not in body

    top = body["top_oos"]
    assert len(top) == 2 and top[0]["is_winner"] is True and top[1]["is_winner"] is False
    assert top[0]["params"] == board[0]["params"]
    assert top[0]["oos"]["sharpe"] == body["holdout"]["sharpe"]
    assert all(x["oos"] is not None for x in top)

    dsr = body["deflated_sharpe"]
    assert dsr["available"] is True and dsr["n_trials"] == 4
    mc = body["monte_carlo"]
    assert mc["available"] is True and mc["paths"] == 80 and mc["seed"] == 7
    assert body["warnings"] and any("in-sample" in w for w in body["warnings"])
    assert "Bailey" in body["method"]
    json.dumps(body, allow_nan=False)


@pytest.mark.parametrize(
    "payload, status, needle",
    [
        ({"strategy": "rules"}, 400, "no tunable parameters"),
        ({"strategy": "momentum", "objective": "magic"}, 400, "objective must be one of"),
        ({"strategy": "ma_cross", "grid": {"bogus": [1, 2]}}, 400, "unknown grid parameter"),
        ({"strategy": "ma_cross", "grid": {"fast": "fast"}}, 400, "list of numbers"),
        ({"strategy": "ma_cross", "grid": {"fast": []}}, 400, "must not be empty"),
        ({"strategy": "ma_cross", "grid": {"fast": list(range(13))}}, 400, "at most 12 values"),
        ({"strategy": "ma_cross", "is_fraction": 0.3}, 422, "greater than or equal to 0.5"),
        ({"strategy": "ma_cross", "is_fraction": 0.95}, 422, "less than or equal to 0.9"),
        ({"strategy": "ma_cross", "top_k": 0}, 422, "greater than or equal to 1"),
        ({"strategy": "ma_cross", "monte_carlo_paths": 1}, 422, "greater than or equal to 50"),
        ({"strategy": "ma_cross", "grid": {"fast": [50], "slow": [20]}}, 400, "No valid parameter combinations"),
        ({"strategy": "ma_cross", "params": {"note": "x" * 9000}}, 400, "too large"),
    ],
)
def test_optimize_endpoint_validation(client, auth, fake_history, payload, status, needle):
    r = client.post("/api/backtest/optimize", json={"symbol": "AAPL", **payload}, headers=auth)
    assert r.status_code == status, r.text
    assert needle.lower() in r.text.lower()
    assert fake_history["n"] == 0


def test_optimize_endpoint_needs_enough_history(client, auth, monkeypatch, bars):
    async def _short(self, symbol, *args, **kwargs):
        return bars.head(120).copy()

    monkeypatch.setattr(MarketDataService, "get_history_df", _short)
    r = client.post("/api/backtest/optimize", json={"symbol": "AAPL", "strategy": "momentum"}, headers=auth)
    assert r.status_code == 400
    assert "Not enough history" in r.text


def test_optimize_and_advanced_require_auth(client):
    assert client.post("/api/backtest/advanced", json={"symbol": "AAPL"}).status_code == 401
    assert client.post("/api/backtest/optimize", json={"symbol": "AAPL"}).status_code == 401
