"""Autonomous Desk — multi-market paper engine with configurable AI council.

Network access is never used here: quotes, 1m bars and multi-timeframe history
are seeded deterministically, and the AI council is stubbed so each gate,
sizing rule, exit, failover path and operator control can be asserted exactly.
"""
from __future__ import annotations

import time
import uuid
from collections import deque

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.database import AsyncSessionLocal, init_models
from app.models.desk import DeskAIPreference, DeskEvent, DeskSession, DeskTrade
from app.services import desk_engine as de

# Default timeframe moves (1m, 3m, 15m, 60m in %) that clear each class gate.
_CLASS_MOVES = {
    "crypto": (0.20, 0.45, 1.00, 1.40),
    "memecoin": (0.45, 0.90, 1.80, 2.20),
    "forex": (0.015, 0.035, 0.10, 0.14),
    "metal": (0.05, 0.12, 0.35, 0.45),
    "energy": (0.08, 0.18, 0.50, 0.65),
    "index": (0.04, 0.09, 0.28, 0.35),
    "stock": (0.06, 0.14, 0.40, 0.50),
}


@pytest.fixture(autouse=True)
async def _desk_env(monkeypatch):
    """Fresh market cache + desk schema per test; remove throwaway-user rows after."""
    from app.models.user import User

    de.clear_for_tests()
    await init_models()

    # Every market session is treated as open unless a test says otherwise.
    monkeypatch.setattr(de, "_market_session_open", lambda inst, now: True)

    async def _approve(db, user_id, context, threshold):
        return {
            "verdict": "APPROVE", "confidence": 84, "thesis": "Aligned trend with controlled risk.",
            "risk": "Momentum can reverse quickly.", "provider": "test", "provider_label": "Test AI",
            "model": "test-1", "label": "Test AI · test-1", "candidate_id": "test:1",
            "fallback": False, "fallback_reason": None, "attempts": [], "latency_ms": 1.0,
        }

    monkeypatch.setattr(de, "_run_council_review", _approve)
    yield
    de.clear_for_tests()
    async with AsyncSessionLocal() as db:
        # Engine tests use random uuid user ids that have no `users` row; drop
        # those rows so a running session can never leak into the next test.
        known = select(User.id)
        for model in (DeskEvent, DeskTrade, DeskSession, DeskAIPreference):
            await db.execute(delete(model).where(~model.user_id.in_(known)))
        await db.commit()


def _uid() -> str:
    return str(uuid.uuid4())


def _seed(
    symbol: str,
    now: float,
    direction: str = "up",
    price: float = 100.0,
    *,
    pcts: tuple[float, float, float, float] | None = None,
    volume: float | None = None,
    quote_ts: float | None = None,
    synthetic: bool = False,
    source: str | None = None,
) -> None:
    """Seed one instrument with aligned multi-timeframe trend + 1m bars."""
    inst = de.INSTRUMENTS[symbol]
    m1, m3, m15, m60 = pcts or _CLASS_MOVES[inst.asset_class]
    sign = 1.0 if direction == "up" else -1.0
    m1, m3, m15, m60 = (sign * m for m in (m1, m3, m15, m60))

    def _past(pct: float) -> float:
        # pct is signed: for down trends it is negative, so the past price is higher.
        return price / (1.0 + pct / 100.0)

    hist = deque([
        (now - 3600.0, _past(m60)),
        (now - 900.0, _past(m15)),
        (now - 180.0, _past(m3)),
        (now - 60.0, _past(m1)),
        (now, price),
    ], maxlen=1500)
    de._HISTORY[symbol] = hist

    # 1m bars with ~0.10% per-bar moves → 15m ATR ≈ 0.39% (class-appropriate).
    step = 0.001 if direction == "up" else -0.001
    bars = []
    cur = price
    for i in range(31, 0, -1):
        cur = price / ((1.0 + abs(step)) ** i) if direction == "up" else price / ((1.0 - abs(step)) ** i)
        bars.append((now - i * 60.0, cur))
    bars.append((now, price))
    de._BARS[symbol] = deque(bars[-60:], maxlen=150)

    qts = now if quote_ts is None else quote_ts
    if volume is None:
        volume = 100_000_000.0 if inst.feed == "binance" else 0.0
    de._QUOTES[symbol] = {
        "symbol": symbol, "price": price, "change_pct": 1.0 if direction == "up" else -1.0,
        "high": price * 1.02, "low": price * 0.98, "quote_volume": volume,
        "source": source or ("binance" if inst.feed == "binance" else "yahoo"),
        "feed": inst.feed, "ts": qts, "quote_ts": qts, "live": True,
        "delayed": False, "synthetic": synthetic,
    }


def _set_price(symbol: str, price: float) -> None:
    now = time.time()
    de._QUOTES[symbol].update({"price": price, "ts": now, "quote_ts": now})
    de._HISTORY[symbol].append((now, price))


def _eval(symbol: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    return de._evaluate(de.INSTRUMENTS[symbol], de._QUOTES.get(symbol), now)


async def _session(sid):
    async with AsyncSessionLocal() as db:
        return await db.get(DeskSession, sid)


async def _events(uid: str):
    async with AsyncSessionLocal() as db:
        return (
            await db.execute(select(DeskEvent).where(DeskEvent.user_id == uid).order_by(DeskEvent.ts.asc()))
        ).scalars().all()


async def _trades(uid: str):
    async with AsyncSessionLocal() as db:
        return (
            await db.execute(select(DeskTrade).where(DeskTrade.user_id == uid).order_by(DeskTrade.ts.asc()))
        ).scalars().all()


# --------------------------------------------------------------------------- #
# Universe, gates and scoring
# --------------------------------------------------------------------------- #
def test_universe_covers_all_markets_and_meta_is_paper_only():
    classes = {i.asset_class for i in de._INSTRUMENT_LIST}
    assert classes == {"crypto", "memecoin", "forex", "metal", "energy", "index", "stock"}
    for expected in ("BTC/USDT", "PEPE/USDT", "EUR/USD", "GBP/USD", "XAU/USD", "WTI/USD", "SPX500", "AAPL"):
        assert expected in de.UNIVERSE
    assert de.INSTRUMENTS["EUR/USD"].feed_symbol == "EURUSD=X"

    meta = de.meta()
    assert meta["paper_only"] is True and meta["broker"] == "desk-paper"
    assert meta["default_capital"] == 1.0 and meta["default_target"] == 300.0
    assert meta["max_capital"] == 10_000_000.0 and meta["max_target"] == 10_000_000.0
    assert meta["universe_size"] == len(de.UNIVERSE) == len(meta["universe"])
    assert {c["id"] for c in meta["asset_classes"]} == classes
    assert sum(c["count"] for c in meta["asset_classes"]) == len(de.UNIVERSE)
    assert "goal" in meta["disclaimer"] and "Paper-only" in meta["disclaimer"]

    rows = de.quote_rows()
    assert len(rows) == len(de.UNIVERSE)
    by_symbol = {r["symbol"]: r for r in rows}
    assert by_symbol["EUR/USD"]["asset_class"] == "forex" and by_symbol["EUR/USD"]["status"] == "no data"
    assert by_symbol["PEPE/USDT"]["asset_class"] == "memecoin" and by_symbol["PEPE/USDT"]["tradable"] is False


def test_evaluation_long_short_and_multi_market():
    now = time.time()
    for symbol in ("BTC/USDT", "PEPE/USDT", "EUR/USD", "XAU/USD", "WTI/USD", "SPX500", "AAPL"):
        _seed(symbol, now, "up")
        ev = _eval(symbol, now)
        assert ev["eligible"] is True and ev["side"] == "long", (symbol, ev["reason"])
        assert ev["score"] >= de.MIN_QUANT_SCORE
        assert ev["stop_pct"] >= de.INSTRUMENTS[symbol].min_stop_pct
        assert ev["take_profit_pct"] == pytest.approx(ev["stop_pct"] * de.TAKE_PROFIT_RR, rel=1e-3)
        assert ev["leverage"] <= de.INSTRUMENTS[symbol].leverage_cap
        assert ev["risk_pct"] <= de.RISK_PER_TRADE_PCT + 0.011
        assert "aligned long" in ev["reason"]

    de.clear_for_tests()
    now = time.time()
    for symbol in ("BTC/USDT", "EUR/USD"):
        _seed(symbol, now, "down")
        ev = _eval(symbol, now)
        assert ev["eligible"] is True and ev["side"] == "short", (symbol, ev["reason"])
        assert "aligned short" in ev["reason"]

    # EUR/USD is a real tradable candidate when its feed is fresh, not just decoration.
    de.clear_for_tests()
    now = time.time()
    _seed("EUR/USD", now, "up")
    pick = de._pick_candidate(now)
    assert pick and pick["symbol"] == "EUR/USD" and pick["asset_class"] == "forex"

    # EUR/USD short is picked when it is the aligned down-trend.
    de.clear_for_tests()
    now = time.time()
    _seed("EUR/USD", now, "down")
    pick = de._pick_candidate(now)
    assert pick and pick["symbol"] == "EUR/USD" and pick["side"] == "short"


def test_gates_reject_stale_closed_synthetic_illiquid_and_chasing(monkeypatch):
    now = time.time()
    _seed("BTC/USDT", now, "up")
    assert _eval("BTC/USDT", now)["eligible"] is True

    # Stale quote (older than class threshold).
    _seed("BTC/USDT", now, "up", quote_ts=now - 900)
    ev = _eval("BTC/USDT", now)
    assert ev["eligible"] is False and ev["status"] == "stale" and "stale" in ev["reason"]

    # Closed market for non-crypto.
    _seed("EUR/USD", now, "up")
    monkeypatch.setattr(de, "_market_session_open", lambda inst, ts: inst.feed == "binance")
    ev = _eval("EUR/USD", now)
    assert ev["eligible"] is False and ev["status"] == "market closed" and ev["market_open"] is False
    monkeypatch.setattr(de, "_market_session_open", lambda inst, ts: True)

    # Synthetic feeds are never traded.
    _seed("PEPE/USDT", now, "up", synthetic=True)
    ev = _eval("PEPE/USDT", now)
    assert ev["eligible"] is False and ev["status"] == "synthetic"

    # Liquidity floor on Binance symbols.
    _seed("SOL/USDT", now, "up", volume=50_000.0)
    ev = _eval("SOL/USDT", now)
    assert ev["eligible"] is False and "liquidity" in ev["reason"]

    # Overextended 1m spike is chasing, not a setup.
    _seed("ETH/USDT", now, "up", pcts=(2.5, 0.5, 0.8, 1.0))
    ev = _eval("ETH/USDT", now)
    assert ev["eligible"] is False and "overextended" in ev["reason"]

    # Conflicting 60m timeframe blocks an otherwise strong 3m/15m bounce.
    _seed("ETH/USDT", now, "up", pcts=(0.2, 0.5, 1.2, 1.4))
    # Make the 60m look negative by placing the 60m price above the current price.
    de._HISTORY["ETH/USDT"][0] = (now - 3600.0, 120.0)
    ev = _eval("ETH/USDT", now)
    assert ev["eligible"] is False and "conflict" in ev["reason"]

    # Sharp 1m reversal against the setup → wait.
    _seed("XRP/USDT", now, "up", pcts=(0.5, 0.5, 0.8, 1.0))
    # Flip the 1m point so the 1m return is negative.
    de._HISTORY["XRP/USDT"][3] = (now - 60.0, 101.0)
    ev = _eval("XRP/USDT", now)
    assert ev["eligible"] is False and "reversal" in ev["reason"]


# --------------------------------------------------------------------------- #
# Entries, risk sizing, exits and goal
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_entry_risk_sizing_take_profit_and_goal_hit():
    uid = _uid()
    now = time.time()
    _seed("BTC/USDT", now, "up", price=100.0)
    async with AsyncSessionLocal() as db:
        s = await de.start_session(db, uid)
        sid = s.id
        assert s.status == "running" and s.cash == 1.0 and s.target_equity == 300.0
        assert s.day_end_at.hour == 20 and s.day_end_at.minute == 59  # 23:59 local (UTC+3 here, naive UTC)

    assert await de.tick_once() >= 1
    s = await _session(sid)
    pos = s.position
    assert pos and pos["symbol"] == "BTC/USDT" and pos["side"] == "long"
    assert pos["leverage"] <= de.INSTRUMENTS["BTC/USDT"].leverage_cap
    notional = 1.0 * pos["leverage"]
    assert pos["notional"] == pytest.approx(notional)
    assert pos["margin"] == pytest.approx(notional / de.INSTRUMENTS["BTC/USDT"].leverage_cap)
    entry_fee = notional * de.INSTRUMENTS["BTC/USDT"].fee_rate
    assert s.cash == pytest.approx(1.0 - entry_fee, abs=1e-9)
    assert s.fees_paid == pytest.approx(entry_fee, abs=1e-9)
    slip = de.INSTRUMENTS["BTC/USDT"].slippage_bps / 10_000.0
    fill = 100.0 * (1.0 + slip)
    assert pos["entry_price"] == pytest.approx(fill)
    assert pos["initial_stop_loss"] == pytest.approx(fill * (1.0 - pos_stop_frac(pos)))
    assert pos["take_profit"] == pytest.approx(fill * (1.0 + pos_stop_frac(pos) * de.TAKE_PROFIT_RR))
    assert pos["trailing"] is False
    assert pos["liquidation_price"] < pos["stop_loss"] < pos["entry_price"] < pos["take_profit"]
    assert pos["council_verdict"] == "APPROVE" and pos["council_label"] == "Test AI · test-1"
    assert pos["asset_class"] == "crypto"
    assert s.state["entries"] == 1

    tags = [f"{e.agent}:{e.tag}" for e in await _events(uid)]
    for expected in ("LEDGER:FUND", "SCOUT:SCAN", "SCOUT:SIGNAL", "GUARDIAN:GATE", "COUNCIL:VERDICT",
                     "ALLOCATOR:SIZE", "ROUTER:FILL", "SCRIBE:LOG"):
        assert expected in tags

    # Price clears the target → take profit fills, win is booked, cooldown starts.
    _set_price("BTC/USDT", pos["take_profit"] * 1.002)
    await de.tick_once()
    s = await _session(sid)
    assert s.position is None
    assert (s.trades_count, s.wins, s.losses) == (1, 1, 0)
    assert s.realized_pnl > 0.0
    assert s.cash == pytest.approx(1.0 + s.realized_pnl - entry_fee, abs=1e-9)
    assert s.fees_paid > entry_fee
    assert s.state["cooldown_until"] > time.time()
    trades = await _trades(uid)
    assert [(t.action, t.side) for t in trades] == [("open", "buy"), ("close", "sell")]
    assert trades[1].pnl == pytest.approx(s.realized_pnl, abs=1e-9)
    assert trades[1].reason == "take-profit hit"
    assert any(e.tag == "EXIT" and e.agent == "ROUTER" for e in await _events(uid))

    # Crossing the target finalises the session as goal_hit and stops trading.
    async with AsyncSessionLocal() as db:
        row = await db.get(DeskSession, sid)
        row.cash = 305.0
        row.equity = 305.0
        row.state = {**row.state, "cooldown_until": time.time() + 3600}
        await db.commit()
    await de.tick_once()
    s = await _session(sid)
    assert s.status == "goal_hit" and s.ended_at is not None
    assert s.state["end_reason"] == "Target reached"
    final = de.serialize_session(s)
    assert final["progress_pct"] == 100.0 and final["equity"] == pytest.approx(305.0)
    assert any(e.tag == "CLOSE" and e.level == "success" and "GOAL HIT" in e.message for e in await _events(uid))


def pos_stop_frac(pos: dict) -> float:
    entry = float(pos["entry_price"])
    return 1.0 - float(pos["initial_stop_loss"]) / entry


@pytest.mark.asyncio
async def test_short_trailing_breakeven_stop_loss_and_end_of_day():
    uid = _uid()
    now = time.time()
    _seed("BTC/USDT", now, "down", price=100.0)
    async with AsyncSessionLocal() as db:
        s = await db.get(DeskSession, (await de.start_session(db, uid)).id)
        sid = s.id
    await de.tick_once()
    s = await _session(sid)
    pos = s.position
    assert pos and pos["side"] == "short"
    assert pos["take_profit"] < pos["entry_price"] < pos["stop_loss"]
    assert pos["liquidation_price"] > pos["stop_loss"]
    entry = pos["entry_price"]
    R = pos["stop_loss"] - entry

    # +1.2R in favour → stop moves to breakeven (for a short: just below entry).
    _set_price("BTC/USDT", entry - R * 1.2)
    await de.tick_once()
    s = await _session(sid)
    assert s.position is not None and s.position["trailing"] is True
    assert s.position["stop_loss"] < entry
    assert s.position["stop_loss"] > entry - R * 0.5
    assert any(e.tag == "TRAIL" for e in await _events(uid))

    # Price ticks back through the breakeven stop → trailing stop exit at a small profit.
    _set_price("BTC/USDT", s.position["stop_loss"] * 1.0002)
    await de.tick_once()
    s = await _session(sid)
    assert s.position is None and s.trades_count == 1 and s.wins == 1
    close_trade = [t for t in await _trades(uid) if t.action == "close"][0]
    assert close_trade.side == "buy" and close_trade.reason == "trailing stop hit"
    assert close_trade.pnl > 0

    # Long stop-loss: -2% blows through the stop, loss booked, symbol cooled down.
    async with AsyncSessionLocal() as db:
        await de.reset_session(db, uid)
        now2 = time.time()
        _seed("BTC/USDT", now2, "up", price=100.0)
        s2 = await de.start_session(db, uid)
        sid2 = s2.id
    await de.tick_once()
    s2 = await _session(sid2)
    assert s2.position and s2.position["side"] == "long"
    _set_price("BTC/USDT", 98.0)
    await de.tick_once()
    s2 = await _session(sid2)
    assert s2.position is None and (s2.trades_count, s2.wins, s2.losses) == (1, 0, 1)
    loss_trade = [t for t in await _trades(uid) if t.session_id == sid2 and t.action == "close"][0]
    assert loss_trade.reason == "stop-loss hit" and loss_trade.pnl < 0
    assert s2.state["symbol_cooldown"]["BTC/USDT"] > time.time()
    # Even when price gaps through the stop, risk-first sizing keeps the loss far from a wipeout
    # (the old all-in 10x lottery ticket would have lost ~20% here; the account stays > 85%).
    assert 0.85 < s2.cash < 0.95

    # Fresh session short: end-of-day flattens the position.
    async with AsyncSessionLocal() as db:
        await de.reset_session(db, uid)
        now3 = time.time()
        _seed("BTC/USDT", now3, "down", price=100.0)
        s3 = await de.start_session(db, uid)
        sid3 = s3.id
    await de.tick_once()
    assert (await _session(sid3)).position["side"] == "short"
    async with AsyncSessionLocal() as db:
        row = await db.get(DeskSession, sid3)
        row.day_end_at = de.utcnow() - de.timedelta(seconds=1)
        await db.commit()
    await de.tick_once()
    s3 = await _session(sid3)
    assert s3.status == "ended" and s3.position is None and s3.ended_at is not None
    assert s3.state["end_reason"] == "End of day reached" and s3.trades_count == 1
    assert any("end of day" in t.reason for t in await _trades(uid) if t.session_id == sid3 and t.action == "close")


# --------------------------------------------------------------------------- #
# AI council: reject/wait/fallback/cache
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_council_reject_wait_fallback_and_cache(monkeypatch):
    calls = []

    async def _verdict(verdict: str, fallback: bool = False, label: str = "Test AI · test-1"):
        async def _review(db, user_id, context, threshold):
            calls.append((context["symbol"], context["side"], threshold))
            return {
                "verdict": verdict, "confidence": 61 if verdict != "APPROVE" else 77,
                "thesis": "Setup is extended into resistance." if verdict == "REJECT" else "Trend intact but entry is early.",
                "risk": "Chasing a late move.",
                "provider": "quant-fallback" if fallback else "test",
                "provider_label": "Deterministic quant rules" if fallback else "Test AI",
                "model": "quant-fallback" if fallback else "test-1",
                "label": "Quant rules fallback" if fallback else label,
                "fallback": fallback, "fallback_reason": "all providers failed" if fallback else None,
                "attempts": [], "latency_ms": 1.0,
            }
        return _review

    # REJECT blocks the entry and starts a longer cooldown; no duplicate LLM call.
    uid = _uid()
    monkeypatch.setattr(de, "_run_council_review", await _verdict("REJECT"))
    now = time.time()
    _seed("BTC/USDT", now, "up")
    async with AsyncSessionLocal() as db:
        sid = (await de.start_session(db, uid)).id
    await de.tick_once()
    s = await _session(sid)
    assert s.position is None and s.status == "running"
    assert s.state["cooldown_until"] - time.time() > de.COUNCIL_REJECT_COOLDOWN - 10
    # The desk-wide pause is short and the rejected symbol is paused longer, so
    # other gate-cleared symbols can still be reviewed instead of going dormant.
    assert de.COUNCIL_REJECT_COOLDOWN <= 60
    assert s.state["symbol_cooldown"]["BTC/USDT"] - time.time() > de.COUNCIL_REJECT_SYMBOL_COOLDOWN - 10
    assert s.state["last_council"]["verdict"] == "REJECT"
    events = await _events(uid)
    assert sum(1 for e in events if e.agent == "COUNCIL" and e.tag == "VERDICT") == 1
    assert any(e.agent == "SCRIBE" and "stood aside" in e.message for e in events)
    await de.tick_once()
    assert len(calls) == 1  # cooldown prevents another council call
    assert s.trades_count == 0

    # WAIT uses the shorter cooldown and also does not open a position.
    async with AsyncSessionLocal() as db:
        await de.reset_session(db, uid)
        now2 = time.time()
        _seed("BTC/USDT", now2, "up")
        sid2 = (await de.start_session(db, uid)).id
    monkeypatch.setattr(de, "_run_council_review", await _verdict("WAIT"))
    await de.tick_once()
    s2 = await _session(sid2)
    assert s2.position is None
    wait = s2.state["cooldown_until"] - time.time()
    assert de.COUNCIL_WAIT_COOLDOWN - 10 < wait < de.COUNCIL_WAIT_COOLDOWN + 5

    # Deterministic fallback when every model is down: approval still opens a paper trade.
    async with AsyncSessionLocal() as db:
        await de.reset_session(db, uid)
        now3 = time.time()
        _seed("BTC/USDT", now3, "up")
        sid3 = (await de.start_session(db, uid)).id
    monkeypatch.setattr(de, "_run_council_review", await _verdict("APPROVE", fallback=True))
    await de.tick_once()
    s3 = await _session(sid3)
    assert s3.position is not None and s3.position["side"] == "long"
    assert s3.position["council_fallback"] is True
    assert s3.state["last_council"]["fallback"] is True
    assert s3.state["class_last_entry"]["crypto"] > 0  # entry timestamp feeds class rotation
    assert any(e.agent == "COUNCIL" and "quant fallback" in e.message for e in await _events(uid))
    assert calls and calls[-1][2] == de.MIN_QUANT_SCORE + de.COUNCIL_FALLBACK_MARGIN

    # Cached approvals are reused instead of calling the council every tick.
    assert await de.tick_once() >= 1
    n_before = len(calls)
    async with AsyncSessionLocal() as db:
        row = await db.get(DeskSession, sid3)
        row.position = None  # simulate a flat session still inside the review cache window
        row.state = {**row.state, "cooldown_until": 0.0}
        await db.commit()
    await de.tick_once()
    assert len(calls) == n_before  # fresh cached verdict reused


# --------------------------------------------------------------------------- #
# Operator controls and limits
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_pause_resume_flatten_reset_guards_and_limits():
    uid = _uid()
    now = time.time()
    _seed("BTC/USDT", now, "up")
    async with AsyncSessionLocal() as db:
        s = await de.start_session(db, uid)
        sid = s.id
        with pytest.raises(ValueError, match="already active"):
            await de.start_session(db, uid)
        other = _uid()
        with pytest.raises(ValueError):
            await de.start_session(db, other, capital=0.5)
        with pytest.raises(ValueError):
            await de.start_session(db, other, target=1.0)
        with pytest.raises(ValueError):
            await de.start_session(db, other, capital=10_000_001, target=10_000_000)
        with pytest.raises(ValueError):
            await de.start_session(db, other, capital=1_000, target=10_000_001)
    await de.tick_once()
    assert (await _session(sid)).position is not None

    async with AsyncSessionLocal() as db:
        paused = await de.pause_session(db, uid)
        assert paused.status == "paused"
    before = await _session(sid)
    await de.tick_once()  # paused sessions are skipped by the tick loop
    after = await _session(sid)
    assert after.status == "paused" and after.position == before.position

    async with AsyncSessionLocal() as db:
        resumed = await de.resume_session(db, uid)
        assert resumed.status == "running"
        flat = await de.flatten_session(db, uid)
        assert flat.position is None
    s = await _session(sid)
    assert s.status == "running" and s.trades_count == 1 and s.state["cooldown_until"] > time.time()

    async with AsyncSessionLocal() as db:
        await de.reset_session(db, uid)
        s = await db.get(DeskSession, sid)
        assert s.archived is True and s.status == "stopped" and s.ended_at is not None
        fresh = await de.start_session(db, uid)
        assert fresh.id != sid and fresh.status == "running"
        assert de.serialize_session(fresh)["trades_count"] == 0
        await de.reset_session(db, uid)

    # Larger paper sizes are allowed up to $10M (no artificial low cap).
    big_user = _uid()
    async with AsyncSessionLocal() as db:
        big = await de.start_session(db, big_user, capital=5_000_000.0, target=10_000_000.0)
        assert big.cash == 5_000_000.0 and big.target_equity == 10_000_000.0
        await de.reset_session(db, big_user)


# --------------------------------------------------------------------------- #
# HTTP API + AI configuration endpoints
# --------------------------------------------------------------------------- #
def test_desk_api_flow_and_ai_config():
    from app.main import app

    username = "desk_" + uuid.uuid4().hex[:10]
    with TestClient(app) as client:
        reg = client.post("/api/auth/register", json={"username": username, "email": f"{username}@example.com", "password": "DeskCheck12345"})
        assert reg.status_code in (200, 201), reg.text
        token = client.post("/api/auth/login", json={"username": username, "password": "DeskCheck12345"}).json()["access_token"]
        h = {"Authorization": f"Bearer {token}"}

        assert client.get("/api/desk/state").status_code == 401
        assert client.get("/api/desk/ai").status_code == 401
        state = client.get("/api/desk/state", headers=h).json()
        assert state["session"] is None and state["meta"]["paper_only"] is True
        assert len(state["quotes"]) == len(de.UNIVERSE)
        assert any(q["symbol"] == "EUR/USD" for q in state["quotes"])
        assert "ai" in state and state["ai"]["mode"] == "auto" and isinstance(state["ai"]["candidates"], list)

        # --- AI council configuration (no network probe here) ---
        ai = client.get("/api/desk/ai", headers=h).json()
        assert ai["mode"] == "auto" and ai["allow_fallback"] is True
        cands = ai["candidates"]
        assert cands, "expected at least one configured provider candidate in the test environment"
        ids = [c["id"] for c in cands]
        assert ai["active_chain"] and set(ai["active_chain"]).issubset(ids)

        bad = client.put("/api/desk/ai", json={"mode": "manual", "primary_id": "does-not-exist", "allow_fallback": True}, headers=h)
        assert bad.status_code == 400
        chosen = ids[-1]  # e.g. a non-first (fallback) model from another provider
        manual = client.put("/api/desk/ai", json={"mode": "manual", "primary_id": chosen, "allow_fallback": False}, headers=h)
        assert manual.status_code == 200, manual.text
        body = manual.json()
        assert body["mode"] == "manual" and body["primary_id"] == chosen and body["allow_fallback"] is False
        assert body["active_chain"] == [chosen]
        assert any(c["id"] == chosen and c["is_primary"] for c in body["candidates"])

        manual_fb = client.put("/api/desk/ai", json={"mode": "manual", "primary_id": chosen, "allow_fallback": True}, headers=h)
        assert manual_fb.status_code == 200
        chain = manual_fb.json()["active_chain"]
        assert chain[0] == chosen and len(chain) >= 1
        auto = client.put("/api/desk/ai", json={"mode": "auto", "allow_fallback": True}, headers=h)
        assert auto.status_code == 200 and auto.json()["mode"] == "auto"
        assert client.post("/api/desk/ai/test", json={"candidate_id": "nope"}, headers=h).status_code == 400

        # --- Session lifecycle ---
        started = client.post("/api/desk/start", json={"capital": 1, "target": 300}, headers=h)
        assert started.status_code == 200, started.text
        sess = started.json()["session"]
        assert sess["status"] == "running" and sess["starting_capital"] == 1.0 and sess["target_equity"] == 300.0

        dup = client.post("/api/desk/start", json={"capital": 1, "target": 300}, headers=h)
        assert dup.status_code == 409
        too_big = client.post("/api/desk/start", json={"capital": 10_000_001, "target": 20_000_000}, headers=h)
        assert too_big.status_code == 422

        assert client.post("/api/desk/pause", headers=h).json()["session"]["status"] == "paused"
        assert client.post("/api/desk/resume", headers=h).json()["session"]["status"] == "running"
        events = client.get("/api/desk/state", headers=h).json()["events"]
        assert any(e["tag"] == "FUND" for e in events)

        reset = client.post("/api/desk/reset", headers=h)
        assert reset.status_code == 200
        # Reset archives the session, so the active-session payload is empty (idle).
        assert reset.json()["session"] is None
        assert client.post("/api/desk/pause", headers=h).status_code == 409
        assert client.get("/api/desk/state", headers=h).json()["session"] is None
        fresh = client.post("/api/desk/start", json={"capital": 1, "target": 300}, headers=h)
        assert fresh.status_code == 200 and fresh.json()["session"]["status"] == "running"
        assert fresh.json()["session"]["id"] != sess["id"]
        assert client.post("/api/desk/reset", headers=h).status_code == 200


# --------------------------------------------------------------------------- #
# Multi-market coverage: Yahoo history accumulation, class rotation, radar
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_yahoo_history_accumulates_live_prices_across_refreshes():
    """Sparse/delayed Yahoo bars must still build 1m/3m/15m/60m momentum.

    Regression: every spark refresh replaced _HISTORY with bars + one live point,
    so non-crypto symbols stayed "warming up multi-timeframe history" forever.
    """
    now = time.time()
    # Sparse FX-style bars: one every 2 minutes, ending 5 minutes ago.
    times = [now - 7500.0 + i * 120.0 for i in range(61)]
    closes = [1.10 + i * 0.00002 for i in range(len(times))]
    payload = {"EURUSD=X": {"timestamp": times, "close": closes, "previousClose": 1.10}}

    class _Resp:
        status_code = 200

        def json(self):
            return payload

    class _Client:
        async def get(self, *args, **kwargs):
            return _Resp()

    client = _Client()
    await de._refresh_yahoo(client, now - 60.0, force=True)
    await de._refresh_yahoo(client, now, force=True)

    hist = de._HISTORY["EUR/USD"]
    stamps = [t for t, _ in hist]
    assert stamps == sorted(stamps)
    assert len(hist) >= len(times) + 2  # bars merged once + both live points kept
    assert any(abs(t - (now - 60.0)) < 1e-6 for t in stamps)
    assert any(abs(t - now) < 1e-6 for t in stamps)

    mom = de._momentum("EUR/USD", now)
    assert mom is not None
    assert mom["r_1m"] is not None and mom["r_3m"] is not None
    assert mom["r_15m"] is not None and mom["r_60m"] is not None
    # Quote freshness now sees the live price appended on the latest refresh.
    assert de._QUOTES["EUR/USD"]["quote_ts"] == times[-1]


def test_candidate_rotation_spreads_entries_across_asset_classes():
    now = time.time()
    for symbol in ("BTC/USDT", "EUR/USD", "AAPL", "XAU/USD"):
        _seed(symbol, now, "up")
    evals = de._scan(now)
    eligible_classes = {e["asset_class"] for e in evals if e["eligible"]}
    assert {"crypto", "forex", "stock", "metal"} <= eligible_classes

    first = de._pick_candidate(now, evals=evals, state={})
    assert first is not None and first["eligible"]

    # The class that just traded steps back when another eligible class exists.
    state = {"class_last_entry": {first["asset_class"]: now}}
    second = de._pick_candidate(now, evals=evals, state=state)
    assert second is not None and second["eligible"]
    assert second["asset_class"] != first["asset_class"]

    # Never-traded classes outrank recently traded ones; once only stocks are
    # untraded, the stock setup is selected even if another class scores higher.
    state2 = {"class_last_entry": {"crypto": now, "forex": now, "metal": now}}
    third = de._pick_candidate(now, evals=evals, state=state2)
    assert third is not None and third["asset_class"] == "stock"

    # A single eligible class is still picked when nothing else qualifies.
    de.clear_for_tests()
    now2 = time.time()
    _seed("BTC/USDT", now2, "up")
    only = de._pick_candidate(now2, state={"class_last_entry": {"crypto": now2}})
    assert only is not None and only["symbol"] == "BTC/USDT" and only["asset_class"] == "crypto"


def test_scan_snapshot_shows_best_setup_for_every_market():
    now = time.time()
    for symbol in ("BTC/USDT", "ETH/USDT", "EUR/USD", "AAPL"):
        _seed(symbol, now, "up")
    evals = de._scan(now)
    snap = de._scan_snapshot(evals, now)
    classes = [row["asset_class"] for row in snap["top"]]
    assert len(classes) == 7
    assert set(classes) == {"crypto", "memecoin", "forex", "metal", "energy", "index", "stock"}
    # Best per class: only one crypto row (the higher-scoring one), not two.
    assert sum(1 for c in classes if c == "crypto") == 1
    assert snap["eligible_counts"]["crypto"] >= 2
    assert snap["eligible_counts"]["forex"] >= 1
    assert snap["eligible_counts"]["stock"] >= 1
    crypto_row = next(row for row in snap["top"] if row["asset_class"] == "crypto")
    assert crypto_row["symbol"] == "BTC/USDT"  # equal scores: first seeded symbol wins the tie
