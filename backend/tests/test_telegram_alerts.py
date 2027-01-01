"""Tests for the Telegram level-cross watcher, active hours and bot commands (no network)."""
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import telegram_alerts
from app.services.telegram_alerts import (
    LevelWatcher,
    _clean_timeframes,
    _should_send_summary,
    _symbols,
    build_summary,
    crossed,
    handle_command,
    help_text,
    in_active_window,
    is_authorized_chat,
    normalize_timeframe,
    parse_command,
    parse_hhmm,
    process_update,
    validate_window,
)

HAZARD_CHARS = ("\u26a0", "\u2757", "\u2755", "\u2754", "\U0001f6a8")


def _assert_no_hazard(text: str) -> None:
    for ch in HAZARD_CHARS:
        assert ch not in text


def test_crossed_detection():
    assert crossed(99, 101, 100) == "up"
    assert crossed(101, 99, 100) == "down"
    assert crossed(100, 101, 100) is None   # already at/above level, no cross
    assert crossed(99, 99.5, 100) is None
    assert crossed(0, 101, 100) is None
    assert crossed(101, 99, 0) is None


def test_symbol_list_parsing():
    assert _symbols(" aapl, MSFT ,,btc/usdt ") == ["AAPL", "MSFT", "BTC/USDT"]


@pytest.mark.asyncio
async def test_watcher_alerts_on_cross_once():
    seq = {"AAPL": [100.0, 105.0, 105.0]}
    sent = []

    async def quote_fn(symbol):
        return seq[symbol].pop(0) if seq[symbol] else 105.0

    async def plan_fn(symbol, timeframe):
        return {"entry": 100.0, "stop": 90.0, "tp1": 104.0, "tp2": 110.0, "bias": "long"}

    async def notifier(text):
        sent.append(text)
        return True

    watcher = LevelWatcher(
        notifier, ["AAPL"], levels=("tp1",), cooldown_seconds=3600,
        quote_fn=quote_fn, plan_fn=plan_fn,
    )
    assert await watcher.check_once() == 0  # seeds price, no alert
    assert await watcher.check_once() == 1  # 100 -> 105 crosses TP1 104
    assert await watcher.check_once() == 0  # no new cross
    assert len(sent) == 1
    assert "AAPL" in sent[0] and "TP1" in sent[0]
    assert "\u26a0" not in sent[0]  # strictly no warning/hazard symbol
    assert sent[0].startswith("📈")  # stock emoji + symbol + action


@pytest.mark.asyncio
async def test_watcher_first_alert_fires_on_fresh_boot(monkeypatch):
    """time.monotonic() starts near zero after boot; that must not act as a cooldown."""
    monkeypatch.setattr(telegram_alerts.time, "monotonic", lambda: 1.0)
    seq = [100.0, 105.0]
    sent = []

    async def quote_fn(symbol):
        return seq.pop(0)

    async def plan_fn(symbol, timeframe):
        return {"entry": 100.0, "stop": 90.0, "tp1": 104.0, "tp2": 110.0, "bias": "long"}

    async def notifier(text):
        sent.append(text)
        return True

    watcher = LevelWatcher(
        notifier, ["AAPL"], levels=("tp1",), cooldown_seconds=3600,
        quote_fn=quote_fn, plan_fn=plan_fn,
    )
    assert await watcher.check_once() == 0
    assert await watcher.check_once() == 1
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_watcher_cooldown_suppresses_repeat_cross():
    seq = [100.0, 105.0, 100.0, 105.0]
    sent = []

    async def quote_fn(symbol):
        return seq.pop(0)

    async def plan_fn(symbol, timeframe):
        return {"entry": 100.0, "stop": 90.0, "tp1": 104.0, "tp2": 110.0, "bias": "long"}

    async def notifier(text):
        sent.append(text)
        return True

    watcher = LevelWatcher(
        notifier, ["AAPL"], levels=("tp1",), cooldown_seconds=3600,
        quote_fn=quote_fn, plan_fn=plan_fn,
    )
    for _ in range(4):
        await watcher.check_once()
    assert len(sent) == 1  # the re-cross inside the cooldown is suppressed


def test_clean_timeframes_validates_and_dedupes():
    assert _clean_timeframes(["1h", "bad", "1h", "4h"]) == ["1h", "4h"]
    assert _clean_timeframes([]) == ["1d"]
    assert _clean_timeframes(["nope"]) == ["1d"]
    assert _clean_timeframes(["45m", "1m"]) == ["45m", "1m"]


@pytest.mark.asyncio
async def test_watcher_respects_selected_timeframes():
    seq = [100.0, 105.0]
    sent = []

    async def quote_fn(symbol):
        return seq.pop(0)

    async def plan_fn(symbol, timeframe):
        return {"entry": 100.0, "stop": 90.0, "tp1": 104.0, "tp2": 110.0,
                "bias": "long", "asset_class": "stock"}

    async def notifier(text):
        sent.append(text)
        return True

    watcher = LevelWatcher(
        notifier, ["AAPL"], timeframes=("1h", "1d"), levels=("tp1",),
        cooldown_seconds=3600, quote_fn=quote_fn, plan_fn=plan_fn,
    )
    assert await watcher.check_once() == 0  # seed
    assert await watcher.check_once() == 2  # one alert per selected timeframe
    assert any("(1h)" in t for t in sent) and any("(1d)" in t for t in sent)
    assert all("TP1 crossed" in t for t in sent)


@pytest.mark.asyncio
async def test_watcher_ignores_missing_quote_and_plan():
    async def quote_fn(symbol):
        return None

    async def plan_fn(symbol, timeframe):
        return None

    async def notifier(text):
        raise AssertionError("must not notify without a quote")

    watcher = LevelWatcher(
        notifier, ["AAPL"], quote_fn=quote_fn, plan_fn=plan_fn,
    )
    assert await watcher.check_once() == 0


def test_should_send_summary_once_per_day():
    now = datetime(2026, 12, 18, 13, 5, tzinfo=timezone.utc)
    assert _should_send_summary(now, None, 13)
    assert not _should_send_summary(now, date(2026, 12, 18), 13)
    assert not _should_send_summary(now, None, 12)


@pytest.mark.asyncio
async def test_build_summary_formats_price_and_plan():
    async def quote_fn(symbol):
        return {"AAPL": 328.73, "BTC/USDT": 45000.0}.get(symbol)

    async def plan_fn(symbol, timeframe):
        if symbol == "AAPL":
            return {"entry": 328.73, "stop": 338.27, "tp1": 324.28, "tp2": 317.73,
                    "bias": "long", "asset_class": "stock"}
        return None

    async def multi_fn(symbol):
        if symbol == "AAPL":
            return {"timeframes": {"1h": {"action": "BUY"}, "1d": {"action": "SELL"}}}
        return None

    text = await build_summary(
        ["AAPL", "BTC/USDT", "ZZZ"], quote_fn=quote_fn, plan_fn=plan_fn, multi_fn=multi_fn,
    )
    assert text
    assert "AAPL" in text and "Entry: 328.73" in text
    assert "BUY" in text                    # action from bias
    assert "1h BUY · 1d SELL" in text       # multi-timeframe confluence
    assert "BTC/USDT" in text
    assert "ZZZ" not in text
    assert "\u26a0" not in text and "\u2757" not in text  # no hazard symbols
    assert "🪙 BTC/USDT" in text  # crypto emoji


# --------------------------------------------------------------------------- #
# Active-hours window
# --------------------------------------------------------------------------- #
def test_hhmm_and_window_validation():
    assert parse_hhmm("9:05") == "09:05"
    assert parse_hhmm("23:59") == "23:59"
    assert parse_hhmm("24:00") is None
    assert parse_hhmm("9am") is None
    assert validate_window(True, "9:00", "17:30") == {"enabled": True, "start": "09:00", "end": "17:30"}
    with pytest.raises(ValueError):
        validate_window(True, "25:00", "17:00")


def test_in_active_window_same_day_overnight_and_disabled():
    day = {"enabled": True, "start": "09:30", "end": "16:00"}
    assert in_active_window(datetime(2026, 12, 18, 9, 29), day) is False
    assert in_active_window(datetime(2026, 12, 18, 9, 30), day) is True
    assert in_active_window(datetime(2026, 12, 18, 15, 59), day) is True
    assert in_active_window(datetime(2026, 12, 18, 16, 0), day) is False
    night = {"enabled": True, "start": "22:00", "end": "06:00"}
    assert in_active_window(datetime(2026, 12, 18, 23, 0), night) is True
    assert in_active_window(datetime(2026, 12, 18, 5, 59), night) is True
    assert in_active_window(datetime(2026, 12, 18, 12, 0), night) is False
    assert in_active_window(datetime(2026, 12, 18, 12, 0), {"enabled": False, "start": "09:00", "end": "10:00"}) is True
    assert in_active_window(datetime(2026, 12, 18, 12, 0), {"enabled": True, "start": "09:00", "end": "09:00"}) is True


@pytest.mark.asyncio
async def test_watcher_pauses_outside_active_window_and_resumes():
    seq = [100.0, 105.0, 106.0, 100.0]
    sent = []
    clock = {"now": datetime(2026, 12, 18, 12, 0)}

    async def quote_fn(symbol):
        return seq.pop(0)

    async def plan_fn(symbol, timeframe):
        return {"entry": 100.0, "stop": 90.0, "tp1": 104.0, "tp2": 110.0, "bias": "long"}

    async def notifier(text):
        sent.append(text)
        return True

    watcher = LevelWatcher(
        notifier, ["AAPL"], levels=("tp1",), cooldown_seconds=3600,
        window={"enabled": True, "start": "09:00", "end": "10:00"},
        quote_fn=quote_fn, plan_fn=plan_fn, now_fn=lambda: clock["now"],
    )
    assert await watcher.check_once() == 0  # seed 100
    assert await watcher.check_once() == 0  # 100 -> 105 crosses TP1, but 12:00 is outside window
    assert await watcher.check_once() == 0  # 105 -> 106 (still outside, no send)
    assert not sent
    clock["now"] = datetime(2026, 12, 18, 9, 30)  # inside window
    assert await watcher.check_once() == 1  # 106 -> 100 crosses TP1 downward
    assert len(sent) == 1 and "TP1 crossed (down)" in sent[0]
    _assert_no_hazard(sent[0])


# --------------------------------------------------------------------------- #
# Bot commands
# --------------------------------------------------------------------------- #
def test_parse_command_and_timeframe_normalisation():
    assert parse_command("/plan@OmniVerseTrader_bot AAPL 1h") == ("plan", ["AAPL", "1h"])
    assert parse_command("  /HELP  ") == ("help", [])
    assert parse_command("plain words") == ("", ["plain", "words"])
    assert normalize_timeframe("1M") == "1M" and normalize_timeframe("1m") == "1m"
    assert normalize_timeframe("1H") == "1h" and normalize_timeframe("bad") is None


def test_help_lists_commands_and_has_no_hazard_emoji():
    text = help_text()
    for command in ("/price", "/plan", "/analyze", "/summary", "/alerts", "/timeframes", "/window", "/help"):
        assert command in text
    _assert_no_hazard(text)


def test_module_source_contains_no_hazard_emoji():
    source = Path(telegram_alerts.__file__).read_text(encoding="utf-8")
    for ch in HAZARD_CHARS:
        assert ch not in source


@pytest.mark.asyncio
async def test_price_command_formats_quote_with_provenance():
    async def quote_fn(symbol):
        assert symbol == "AAPL"
        return {"symbol": "AAPL", "name": "Apple Inc.", "asset_class": "stock", "price": 328.73,
                "change": 2.16, "change_pct": 0.66, "source": "finnhub", "live": True, "precision": 2}

    reply = await handle_command("/price aapl", quote_fn=quote_fn)
    assert reply.startswith("📈 AAPL")
    assert "328.73" in reply and "+2.16" in reply and "+0.66%" in reply
    assert "finnhub (LIVE)" in reply
    _assert_no_hazard(reply)

    crypto = await handle_command(
        "/price BTC/USDT",
        quote_fn=lambda symbol: _async_value(
            {"symbol": "BTC/USDT", "asset_class": "crypto", "price": 45057.46, "change": -120.0,
             "change_pct": -0.27, "source": "binance", "live": True, "precision": 2}
        ),
    )
    assert crypto.startswith("🪙 BTC/USDT")
    assert "binance (LIVE)" in crypto


async def _async_value(value):
    return value


@pytest.mark.asyncio
async def test_plan_and_analyze_commands():
    async def plan_fn(symbol, timeframe):
        assert (symbol, timeframe) == ("AAPL", "1h")
        return {
            "symbol": "AAPL", "asset_class": "stock", "interval": "1h", "price": 328.73, "precision": 2,
            "action": "BUY", "source": "yahoo", "live": True,
            "plan": {"bias": "long", "confidence": "medium", "entry": 328.73, "stop": 320.1,
                     "tp1": 338.0, "tp2": 345.0, "risk_reward": 1.07},
        }

    reply = await handle_command("/plan AAPL 1H", plan_fn=plan_fn)
    assert reply.startswith("📈 AAPL — BUY plan (1h)")
    assert "Entry: 328.73" in reply and "Stop: 320.10" in reply
    assert "R:R (TP1): 1.07 : 1" in reply
    assert "yahoo (LIVE)" in reply
    _assert_no_hazard(reply)

    bad_tf = await handle_command("/plan AAPL 7m", plan_fn=plan_fn)
    assert "Unknown timeframe" in bad_tf

    async def multi_fn(symbol, intervals):
        assert symbol == "BTC/USDT" and list(intervals) == ["15m", "1h", "4h"]
        return {
            "symbol": "BTC/USDT", "asset_class": "crypto",
            "timeframes": {
                "15m": {"action": "BUY", "entry": 45000, "stop": 44500, "tp1": 46200},
                "1h": {"action": "SELL", "entry": 45000, "stop": 45500, "tp1": 44000},
                "4h": {"action": "BUY", "entry": 45000, "stop": 44000, "tp1": 47000},
            },
            "signal": {"action": "BUY", "score": 0.333, "buy": 2, "sell": 1, "hold": 0, "timeframes": 3},
        }

    reply = await handle_command("/analyze btc/usdt 15m,1H,4h", multi_fn=multi_fn)
    assert reply.startswith("🪙 BTC/USDT — multi-timeframe confluence")
    assert "Signal: BUY (score +0.33 · 2 buy / 1 sell / 0 hold)" in reply
    assert "15m: BUY" in reply and "1h: SELL" in reply and "4h: BUY" in reply
    _assert_no_hazard(reply)


@pytest.mark.asyncio
async def test_timeframes_and_window_commands_persist_via_fakes():
    state = {
        "timeframes": ["1d"],
        "window": {"enabled": False, "start": "09:00", "end": "17:00"},
    }

    async def get_timeframes_fn():
        return list(state["timeframes"])

    async def set_timeframes_fn(values):
        state["timeframes"] = _clean_timeframes(values)
        return state["timeframes"]

    async def get_window_fn():
        return dict(state["window"])

    async def set_window_fn(window):
        clean = validate_window(window.get("enabled"), window.get("start"), window.get("end"))
        state["window"] = clean
        return clean

    deps = {
        "get_timeframes_fn": get_timeframes_fn,
        "set_timeframes_fn": set_timeframes_fn,
        "get_window_fn": get_window_fn,
        "set_window_fn": set_window_fn,
    }
    reply = await handle_command("/timeframes 45m,1H,4h", **deps)
    assert "45m, 1h, 4h" in reply
    assert state["timeframes"] == ["45m", "1h", "4h"]
    _assert_no_hazard(reply)

    bad = await handle_command("/timeframes 45m,bogus", **deps)
    assert "Unknown timeframe" in bad and state["timeframes"] == ["45m", "1h", "4h"]

    fixed = datetime(2026, 12, 18, 23, 0, tzinfo=timezone(timedelta(hours=3)))
    reply = await handle_command("/window 22:00-06:00", now_fn=lambda: fixed, **deps)
    assert state["window"] == {"enabled": True, "start": "22:00", "end": "06:00"}
    assert "22:00–06:00" in reply and "Active now" in reply
    _assert_no_hazard(reply)

    reply = await handle_command("/window off", now_fn=lambda: fixed, **deps)
    assert state["window"]["enabled"] is False
    assert "disabled" in reply.lower()

    reply = await handle_command("/window on", now_fn=lambda: fixed, **deps)
    assert state["window"]["enabled"] is True
    assert "Active now" in reply

    reply = await handle_command("/alerts", now_fn=lambda: fixed, get_symbols_fn=lambda: _async_value(["AAPL"]), **deps)
    assert "AAPL" in reply and "45m, 1h, 4h" in reply and "05:00" not in reply
    assert "22:00–06:00" in reply and "Active now" in reply


@pytest.mark.asyncio
async def test_window_command_rejects_bad_time_and_shared_now():
    async def get_window_fn():
        return {"enabled": False, "start": "09:00", "end": "17:00"}

    saved = []
    async def set_window_fn(window):
        saved.append(window)
        return window

    bad = await handle_command("/window 09:00", get_window_fn=get_window_fn, set_window_fn=set_window_fn)
    assert "Usage:" in bad and not saved
    bad2 = await handle_command("/window 25:00-26:00", get_window_fn=get_window_fn, set_window_fn=set_window_fn)
    assert "HH:MM" in bad2 and not saved


@pytest.mark.asyncio
async def test_unknown_command_and_plain_text():
    reply = await handle_command("/nope")
    assert "/help" in reply
    reply = await handle_command("hello there")
    assert "/help" in reply


@pytest.mark.asyncio
async def test_summary_command_uses_symbols():
    async def get_symbols_fn():
        return ["AAPL", "BTC/USDT"]

    async def summary_fn(symbols):
        assert list(symbols) == ["AAPL", "BTC/USDT"]
        return "📊 OmniTrader Daily Summary\n\n📈 AAPL — BUY"

    reply = await handle_command("/summary", get_symbols_fn=get_symbols_fn, summary_fn=summary_fn)
    assert "Daily Summary" in reply and "AAPL" in reply
    _assert_no_hazard(reply)


@pytest.mark.asyncio
async def test_process_update_authorizes_chat_and_acks_summary(monkeypatch):
    monkeypatch.setattr(telegram_alerts.settings, "TELEGRAM_CHAT_ID", "424242")
    assert is_authorized_chat(424242) is True
    assert is_authorized_chat("424242") is True
    assert is_authorized_chat(999) is False

    sent = []

    async def send_fn(chat_id, text):
        sent.append((chat_id, text))
        return True

    async def quote_fn(symbol):
        return {"symbol": symbol, "asset_class": "stock", "price": 10.0, "source": "x", "live": True}

    # Other chats are ignored completely.
    ok = await process_update(
        {"update_id": 1, "message": {"chat": {"id": 999}, "text": "/price AAPL"}},
        send_fn=send_fn, quote_fn=quote_fn,
    )
    assert ok is False and sent == []

    # Authorised chat gets a reply.
    ok = await process_update(
        {"update_id": 2, "message": {"chat": {"id": 424242}, "text": "/price AAPL"}},
        send_fn=send_fn, quote_fn=quote_fn,
    )
    assert ok is True and len(sent) == 1
    assert sent[0][0] == "424242" and "AAPL" in sent[0][1]
    _assert_no_hazard(sent[0][1])

    # /summary acknowledges first, then sends the summary.
    sent.clear()

    async def get_symbols_fn():
        return ["AAPL"]

    async def summary_fn(symbols):
        return "📊 OmniTrader Daily Summary\n\n📈 AAPL — BUY"

    ok = await process_update(
        {"update_id": 3, "message": {"chat": {"id": 424242}, "text": "/summary"}},
        send_fn=send_fn, get_symbols_fn=get_symbols_fn, summary_fn=summary_fn,
    )
    assert ok is True and len(sent) == 2
    assert "Building the summary" in sent[0][1] and "Daily Summary" in sent[1][1]
    _assert_no_hazard(sent[0][1])
    _assert_no_hazard(sent[1][1])


def _promote_superuser(user_id: str) -> None:
    import sqlite3
    from pathlib import Path

    db_path = Path(__file__).resolve().parent / "test_omnitrader.db"
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        conn.execute("UPDATE users SET is_superuser = 1 WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def test_alert_config_shared_global_requires_superuser():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        name = f"alertuser_{uuid.uuid4().hex[:8]}"
        password = "Str0ngPass!2026"
        reg = client.post("/api/auth/register", json={
            "username": name, "email": f"{name}@example.com", "password": password,
        })
        assert reg.status_code == 200, reg.text
        login = client.post("/api/auth/login", json={"username": name, "password": password})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # Reads stay available so the chart/plan UI can show the shared config.
        assert client.get("/api/settings/alerts/config", headers=headers).status_code == 200
        assert client.get("/api/settings/alerts/symbols", headers=headers).status_code == 200
        # Mutations of the process-wide Telegram alert config are admin-only (CWE-862).
        assert client.put(
            "/api/settings/alerts/symbols", headers=headers, json={"symbols": ["AAPL"]}
        ).status_code == 403
        assert client.put(
            "/api/settings/alerts/config",
            headers=headers,
            json={"symbols": ["AAPL"], "timeframes": ["1d"]},
        ).status_code == 403
        assert client.put(
            "/api/settings/alerts/config",
            headers=headers,
            json={"window": {"enabled": False, "start": "09:00", "end": "17:00"}},
        ).status_code == 403


def test_alert_config_api_persists_window():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        name = f"alertcfg_{uuid.uuid4().hex[:8]}"
        password = "Str0ngPass!2026"
        reg = client.post("/api/auth/register", json={
            "username": name, "email": f"{name}@example.com", "password": password,
        })
        assert reg.status_code == 200, reg.text
        _promote_superuser(reg.json()["id"])
        login = client.post("/api/auth/login", json={"username": name, "password": password})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        put = client.put("/api/settings/alerts/config", headers=headers, json={
            "symbols": ["AAPL", "BTC/USDT"],
            "timeframes": ["45m", "1h"],
            "window": {"enabled": True, "start": "9:30", "end": "16:00"},
        })
        assert put.status_code == 200, put.text
        body = put.json()
        assert body["window"] == {"enabled": True, "start": "09:30", "end": "16:00"}
        assert body["timeframes"] == ["45m", "1h"] and body["symbols"] == ["AAPL", "BTC/USDT"]

        got = client.get("/api/settings/alerts/config", headers=headers)
        assert got.status_code == 200, got.text
        cfg = got.json()
        assert cfg["window"] == {"enabled": True, "start": "09:30", "end": "16:00"}
        assert "server_time" in cfg and "server_utc_offset_minutes" in cfg
        assert "window_active" in cfg and "available_timeframes" in cfg
        assert "45m" in cfg["available_timeframes"] and "bot_configured" in cfg

        bad = client.put("/api/settings/alerts/config", headers=headers, json={
            "symbols": ["MSFT"], "window": {"enabled": True, "start": "25:00", "end": "16:00"},
        })
        assert bad.status_code == 400
        # Bad window must not partially overwrite the symbols.
        cfg2 = client.get("/api/settings/alerts/config", headers=headers).json()
        assert cfg2["symbols"] == ["AAPL", "BTC/USDT"]

        reset = client.put("/api/settings/alerts/config", headers=headers, json={
            "window": {"enabled": False, "start": "09:00", "end": "17:00"},
        })
        assert reset.status_code == 200 and reset.json()["window"]["enabled"] is False

@pytest.mark.asyncio
async def test_live_price_prefers_fresh_stream_tick_without_vendor_call(monkeypatch):
    import time as _time

    from app.services import live_feed
    from app.services.market_data import MarketDataService

    now = int(_time.time())
    ticks = {
        "EURUSD": {"symbol": "EURUSD", "price": 1.0712, "ts": now, "source": "twelvedata"},
    }

    monkeypatch.setattr(live_feed, "get_tick", lambda symbol: ticks.get(symbol))
    monkeypatch.setattr(live_feed, "_ticks", ticks)
    # Deterministic market session (independent of the wall-clock date).
    monkeypatch.setattr(live_feed, "tick_market_open", lambda info, now_ts=None: True)

    async def must_not_call(self, symbol):
        raise AssertionError("legacy quote service must not be called when a fresh tick exists")

    monkeypatch.setattr(MarketDataService, "get_quote", must_not_call)
    price = await telegram_alerts._live_price("EURUSD")
    assert price == pytest.approx(1.0712)
