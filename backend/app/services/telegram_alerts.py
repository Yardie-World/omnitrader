"""Level-cross alerts, active hours and Telegram bot commands.

A lightweight in-process watcher (no Celery/Redis required) that checks the
configured symbols' live quotes against their structure-based trade-plan levels
(entry, stop, TP1, TP2) on the **chosen timeframes** and pushes a Telegram
message when a level is crossed.

* The symbol list, alert timeframes and active-hours window are stored in the
  DB (``SystemState``) and synced from the chart UI / settings page, so adding
  a market, picking a timeframe or limiting alerts to a time range needs no
  code changes or restart.
* A companion long-polling loop answers Telegram bot commands (``/price``,
  ``/plan``, ``/analyze``, ``/summary``, ``/alerts``, ``/timeframes``,
  ``/window``, ``/help``) — only for the configured chat id(s).
* Opt-in (``TELEGRAM_ALERTS_ENABLED`` / ``TELEGRAM_BOT_COMMANDS_ENABLED``) and
  only runs when a bot token + chat id exist; never in tests. Every failure is
  swallowed and logged with secrets masked.
* A per-(symbol, timeframe, level) cooldown prevents spam; the first
  observation only seeds price. Outside the active-hours window prices are
  still tracked (so no stale cross fires later) but nothing is sent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from app.config import get_settings
from app.utils.security import mask_secret

logger = logging.getLogger(__name__)
settings = get_settings()

LEVEL_LABELS = {"entry": "Entry", "stop": "Stop", "tp1": "TP1", "tp2": "TP2"}
SUMMARY_TIMEFRAMES = ["1h", "4h", "1d"]
ALL_TIMEFRAMES = ("1m", "5m", "15m", "30m", "45m", "1h", "4h", "1d", "1w", "1M")
DEFAULT_ALERT_TIMEFRAMES = ("1d",)
DEFAULT_COMMAND_TIMEFRAMES = ("15m", "45m", "1h", "4h", "1d")
MAX_COMMAND_TIMEFRAMES = 6
DEFAULT_ALERT_WINDOW: Dict[str, Any] = {"enabled": False, "start": "09:00", "end": "17:00"}

QuoteFn = Callable[[str], Awaitable[Optional[float]]]
PlanFn = Callable[[str, str], Awaitable[Optional[Dict[str, Any]]]]
NotifyFn = Callable[[str], Awaitable[bool]]

_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_BOT_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9./=\-]{0,19}$")


def crossed(previous: float, current: float, level: float) -> Optional[str]:
    """Return 'up'/'down' when price moved through ``level``, else ``None``."""
    if previous <= 0 or current <= 0 or level <= 0:
        return None
    if previous < level <= current:
        return "up"
    if previous > level >= current:
        return "down"
    return None


def _symbols(raw: str) -> list[str]:
    out: list[str] = []
    for part in (raw or "").split(","):
        sym = part.strip().upper()
        if sym and sym not in out:
            out.append(sym)
    return out[:40]


def _clean_timeframes(values: Sequence[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        tf = str(value).strip()
        if tf in ALL_TIMEFRAMES and tf not in seen:
            seen.append(tf)
    return seen or list(DEFAULT_ALERT_TIMEFRAMES)


def normalize_timeframe(raw: Any) -> Optional[str]:
    """Resolve a timeframe argument; case-insensitive when unambiguous."""
    tf = str(raw or "").strip()
    if tf in ALL_TIMEFRAMES:
        return tf
    matches = [option for option in ALL_TIMEFRAMES if option.lower() == tf.lower()]
    return matches[0] if len(matches) == 1 else None


def _action_from_bias(bias: Any) -> Optional[str]:
    text = str(bias or "").lower()
    if text == "long":
        return "BUY"
    if text == "short":
        return "SELL"
    return None


def _emoji_for(symbol: str, asset_class: Any) -> str:
    ac = str(asset_class or "").lower()
    sym = (symbol or "").upper()
    if ac == "crypto" or "/" in sym:
        return "🪙"
    if ac == "forex" or sym.endswith("=X") or (len(sym) == 6 and sym.isalpha()):
        return "💱"
    if ac in ("stock", "etf"):
        return "📈"
    if sym.startswith("^"):
        return "📊"
    return "📈"


# --------------------------------------------------------------------------- #
# Active-hours window helpers (server local wall clock, HH:MM 24-hour)
# --------------------------------------------------------------------------- #
def parse_hhmm(value: Any) -> Optional[str]:
    """Normalise a 24-hour ``HH:MM`` string; returns ``None`` when invalid."""
    match = _HHMM_RE.match(str(value or "").strip())
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def validate_window(enabled: Any, start: Any, end: Any) -> Dict[str, Any]:
    start_clean = parse_hhmm(start)
    end_clean = parse_hhmm(end)
    if start_clean is None or end_clean is None:
        raise ValueError("Times must use 24-hour HH:MM, for example 09:30 and 17:00.")
    return {"enabled": bool(enabled), "start": start_clean, "end": end_clean}


def _clean_window(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        try:
            return validate_window(raw.get("enabled"), raw.get("start"), raw.get("end"))
        except ValueError:
            pass
    return dict(DEFAULT_ALERT_WINDOW)


def in_active_window(now: datetime, window: Optional[Dict[str, Any]]) -> bool:
    """True when level alerts may be sent at ``now`` (server local time).

    Disabled/missing window means alerts can fire 24/7. Overnight ranges such
    as 22:00-06:00 wrap past midnight; start == end means all day. The end time
    is exclusive (at 17:00 a 09:00-17:00 window is closed).
    """
    if not window or not window.get("enabled"):
        return True
    start = parse_hhmm(window.get("start"))
    end = parse_hhmm(window.get("end"))
    if start is None or end is None:
        return True
    if start == end:
        return True
    current = now.strftime("%H:%M")
    if start < end:
        return start <= current < end
    return current >= start or current < end


def _clock(now: datetime) -> str:
    offset = now.strftime("%z") if now.tzinfo else ""
    if len(offset) == 5:
        return f"{now.strftime('%H:%M')} (UTC{offset[:3]}:{offset[3:]})"
    return now.strftime("%H:%M")


def _window_log(window: Optional[Dict[str, Any]]) -> str:
    if not window or not window.get("enabled"):
        return "24/7"
    return f"{window.get('start')}-{window.get('end')} server local"


# --------------------------------------------------------------------------- #
# Persistent configuration (symbols, timeframes, active window, bot offset)
# --------------------------------------------------------------------------- #
async def _state_read(key: str) -> Any:
    try:
        from app.database import AsyncSessionLocal
        from app.models.system_state import SystemState

        async with AsyncSessionLocal() as db:
            row = await db.get(SystemState, key)
        return row.value if row is not None else None
    except Exception as exc:  # pragma: no cover - DB best effort
        logger.debug("system state read failed (%s): %s", key, mask_secret(str(exc)))
        return None


async def _state_write(key: str, value: Any) -> None:
    from app.database import AsyncSessionLocal
    from app.models.system_state import SystemState

    async with AsyncSessionLocal() as db:
        row = await db.get(SystemState, key)
        if row is None:
            db.add(SystemState(key=key, value=value))
        else:
            row.value = value
        await db.commit()


async def get_alert_symbols() -> list[str]:
    """Symbols configured for alerts (synced from the watchlist), else env default."""
    raw = await _state_read("telegram_alert_symbols")
    if isinstance(raw, list):
        clean = [str(s).strip().upper() for s in raw if str(s).strip()]
        if clean:
            return clean[:40]
    return _symbols(settings.TELEGRAM_ALERT_SYMBOLS)


async def set_alert_symbols(symbols: Sequence[str]) -> list[str]:
    """Persist the alert symbol list (called when the watchlist changes)."""
    clean = _symbols(",".join(str(s) for s in symbols))
    await _state_write("telegram_alert_symbols", clean)
    return clean


async def get_alert_timeframes() -> list[str]:
    raw = await _state_read("telegram_alert_timeframes")
    if isinstance(raw, list):
        return _clean_timeframes(raw)
    return _clean_timeframes((settings.TELEGRAM_ALERT_TIMEFRAMES or "1d").split(","))


async def set_alert_timeframes(timeframes: Sequence[str]) -> list[str]:
    clean = _clean_timeframes(timeframes)
    await _state_write("telegram_alert_timeframes", clean)
    return clean


async def get_alert_window() -> Dict[str, Any]:
    raw = await _state_read("telegram_alert_window")
    return _clean_window(raw) if raw is not None else dict(DEFAULT_ALERT_WINDOW)


async def set_alert_window(window: Dict[str, Any]) -> Dict[str, Any]:
    clean = validate_window(window.get("enabled"), window.get("start"), window.get("end"))
    await _state_write("telegram_alert_window", clean)
    return clean


async def get_update_offset() -> Optional[int]:
    raw = await _state_read("telegram_update_offset")
    if isinstance(raw, dict):
        raw = raw.get("offset")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


async def set_update_offset(offset: int) -> None:
    await _state_write("telegram_update_offset", {"offset": int(offset)})


# --------------------------------------------------------------------------- #
# Level-cross watcher
# --------------------------------------------------------------------------- #
class LevelWatcher:
    def __init__(
        self,
        notifier: NotifyFn,
        symbols: Sequence[str],
        *,
        timeframes: Sequence[str] = DEFAULT_ALERT_TIMEFRAMES,
        window: Optional[Dict[str, Any]] = None,
        levels: Sequence[str] = ("entry", "stop", "tp1", "tp2"),
        cooldown_seconds: float = 4 * 3600,
        plan_ttl_seconds: float = 1800.0,
        quote_fn: Optional[QuoteFn] = None,
        plan_fn: Optional[PlanFn] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.notifier = notifier
        self.symbols = list(symbols)
        self.timeframes = _clean_timeframes(timeframes)
        self.window = _clean_window(window) if window is not None else None
        self.levels = [lv for lv in levels if lv in LEVEL_LABELS]
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self.plan_ttl_seconds = max(30.0, plan_ttl_seconds)
        self.quote_fn = quote_fn or _live_price
        self.plan_fn = plan_fn or _plan_levels
        self.now_fn = now_fn or datetime.now
        self._last_price: Dict[str, float] = {}
        self._last_alert: Dict[Tuple[str, str, str], float] = {}
        self._plans: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}

    async def _plan(self, symbol: str, timeframe: str) -> Optional[Dict[str, Any]]:
        key = (symbol, timeframe)
        now = time.monotonic()
        cached = self._plans.get(key)
        if cached and cached[0] > now:
            return cached[1]
        try:
            plan = await self.plan_fn(symbol, timeframe)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("plan fetch failed for %s/%s: %s", symbol, timeframe, mask_secret(str(exc)))
            return cached[1] if cached else None
        if not plan:
            return cached[1] if cached else None
        self._plans[key] = (now + self.plan_ttl_seconds, plan)
        return plan

    async def check_once(self) -> int:
        """One pass over symbols × timeframes. Returns the number of alerts sent."""
        sent = 0
        now = time.monotonic()
        active = in_active_window(self.now_fn(), self.window)
        for symbol in self.symbols:
            try:
                price = await self.quote_fn(symbol)
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("quote fetch failed for %s: %s", symbol, mask_secret(str(exc)))
                continue
            if not price or price <= 0:
                continue
            previous = self._last_price.get(symbol)
            self._last_price[symbol] = price
            if previous is None:
                continue  # seed only; no alert on the first observation
            if not active:
                continue  # keep tracking price outside the window, send nothing
            for timeframe in self.timeframes:
                plan = await self._plan(symbol, timeframe)
                if not plan:
                    continue
                action = _action_from_bias(plan.get("bias")) or "—"
                emoji = _emoji_for(symbol, plan.get("asset_class"))
                for level_key in self.levels:
                    level = float(plan.get(level_key) or 0.0)
                    if level <= 0:
                        continue
                    direction = crossed(previous, price, level)
                    if direction is None:
                        continue
                    key = (symbol, timeframe, level_key)
                    last_alert = self._last_alert.get(key)
                    if last_alert is not None and now - last_alert < self.cooldown_seconds:
                        continue
                    self._last_alert[key] = now
                    text = (
                        f"{emoji} OmniTrader Alert\n"
                        f"{symbol} — {action} ({timeframe})\n"
                        f"{LEVEL_LABELS[level_key]} crossed ({direction})\n"
                        f"Price: {price:g}\n"
                        f"Entry: {plan.get('entry', 0):g} · Stop: {plan.get('stop', 0):g}\n"
                        f"TP1: {plan.get('tp1', 0):g} · TP2: {plan.get('tp2', 0):g}\n"
                        "Structure-based plan — not financial advice."
                    )
                    try:
                        if await self.notifier(text):
                            sent += 1
                    except Exception as exc:  # pragma: no cover - defensive
                        logger.debug("telegram notify failed: %s", mask_secret(str(exc)))
        return sent


# --------------------------------------------------------------------------- #
# Default production hooks
# --------------------------------------------------------------------------- #
async def _live_price(symbol: str) -> Optional[float]:
    from app.services.market_data import MarketDataService

    # Prefer a fresh streaming tick when one exists: it is already real-time
    # and costs no vendor credits, leaving free keyed quotas (e.g. Twelve Data
    # free = 8 credits/minute) for the chart workspace.
    try:
        from app.services import live_feed

        asset_class = MarketDataService.classify(symbol)
        tick = live_feed.get_tick(symbol)
        if live_feed.is_tick_usable(
            tick, {"symbol": symbol, "asset_class": asset_class}, 120
        ):
            price = float((tick or {}).get("price") or 0.0)
            if math.isfinite(price) and price > 0:
                return price
    except Exception:  # pragma: no cover - defensive; fall back to the quote service
        pass
    quote = await MarketDataService().get_quote(symbol)
    if not quote:
        return None
    try:
        return float(quote.get("price") or 0.0)
    except (TypeError, ValueError):
        return None


async def _plan_levels(symbol: str, timeframe: str = "1d") -> Optional[Dict[str, Any]]:
    from app.services import trade_plan

    payload = await trade_plan.analyze(symbol, timeframe, risk_pct=1.0, account_size=100_000.0)
    plan = payload.get("plan") or {}
    out: Dict[str, Any] = {k: float(plan.get(k) or 0.0) for k in ("entry", "stop", "tp1", "tp2")}
    out["bias"] = str(plan.get("bias") or "")
    out["asset_class"] = str(payload.get("asset_class") or "")
    return out if out.get("entry") else None


async def _multi_signal(symbol: str) -> Optional[Dict[str, Any]]:
    from app.services import trade_plan

    try:
        return await trade_plan.analyze_multi(symbol, SUMMARY_TIMEFRAMES, risk_pct=1.0, account_size=100_000.0)
    except Exception:  # pragma: no cover - defensive
        return None


async def _telegram(text: str) -> bool:
    from app.services.notification_service import NotificationService

    return await NotificationService().send_telegram("", text)


async def _send_to_chat(chat_id: str, text: str) -> bool:
    from app.services.notification_service import NotificationService

    return await NotificationService().send_telegram(str(chat_id), text)


# --------------------------------------------------------------------------- #
# Daily summary
# --------------------------------------------------------------------------- #
def _should_send_summary(now: datetime, last_sent: Optional[date], hour: int) -> bool:
    """True once per day when the UTC hour matches the configured summary hour."""
    return now.hour == (hour % 24) and last_sent != now.date()


async def build_summary(
    symbols: Sequence[str],
    *,
    quote_fn: Optional[QuoteFn] = None,
    plan_fn: Optional[PlanFn] = None,
    multi_fn: Optional[Callable[[str], Awaitable[Optional[Dict[str, Any]]]]] = None,
) -> Optional[str]:
    """One compact block per symbol: price, action, multi-TF confluence, plan levels."""
    quote_fn = quote_fn or _live_price
    plan_fn = plan_fn or _plan_levels
    multi_fn = multi_fn or _multi_signal
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    blocks: List[str] = []
    for symbol in symbols:
        try:
            price = await quote_fn(symbol)
        except Exception:  # pragma: no cover - defensive
            price = None
        plan = None
        try:
            plan = await plan_fn(symbol, "1d")
        except Exception:  # pragma: no cover - defensive
            plan = None
        signal = None
        try:
            signal = await multi_fn(symbol)
        except Exception:  # pragma: no cover - defensive
            signal = None
        if not price and not plan:
            continue
        emoji = _emoji_for(symbol, (plan or {}).get("asset_class"))
        action = _action_from_bias((plan or {}).get("bias")) or "—"
        lines = [f"{emoji} {symbol} — {action}"]
        if price:
            lines.append(f"Price: {price:g}")
        if plan and plan.get("entry"):
            lines.append(f"Entry: {plan['entry']:g} · Stop: {plan['stop']:g}")
            lines.append(f"TP1: {plan['tp1']:g} · TP2: {plan['tp2']:g}")
        tf = (signal or {}).get("timeframes") or {}
        if tf:
            lines.append("Timeframes: " + " · ".join(f"{iv} {d.get('action', '?')}" for iv, d in tf.items()))
        blocks.append("\n".join(lines))
    if not blocks:
        return None
    header = f"📊 OmniTrader Daily Summary\n📅 {stamp}"
    footer = "Structure-based confluence — not financial advice."
    text = header + "\n\n" + "\n\n".join(blocks) + "\n\n" + footer
    return text[:4000]


async def run_forever() -> None:
    """Background loop: level checks + optional once-a-day summary."""
    interval = max(10, int(settings.TELEGRAM_ALERT_INTERVAL_SECONDS))
    cooldown = max(0, int(settings.TELEGRAM_ALERT_COOLDOWN_MINUTES)) * 60
    summary_hour = int(settings.TELEGRAM_DAILY_SUMMARY_HOUR_UTC)
    watcher: Optional[LevelWatcher] = None
    last_summary: Optional[date] = None
    while True:
        try:
            symbols = await get_alert_symbols()
            timeframes = await get_alert_timeframes()
            window = await get_alert_window()
            if watcher is None and symbols:
                watcher = LevelWatcher(
                    _telegram, symbols, timeframes=timeframes, window=window, cooldown_seconds=cooldown,
                )
                logger.info(
                    "Telegram level watcher started for %s on %s (every %ss, active hours %s)",
                    ", ".join(symbols), ",".join(timeframes), interval, _window_log(window),
                )
            elif watcher is not None:
                if symbols and symbols != watcher.symbols:
                    watcher.symbols = symbols
                    logger.info("Telegram watcher symbols updated: %s", ", ".join(symbols))
                if timeframes != watcher.timeframes:
                    watcher.timeframes = timeframes
                    logger.info("Telegram watcher timeframes updated: %s", ",".join(timeframes))
                if window != watcher.window:
                    watcher.window = window
                    logger.info("Telegram watcher active hours updated: %s", _window_log(window))
            if watcher is not None:
                await watcher.check_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("level watcher cycle failed: %s", mask_secret(str(exc)))

        if settings.TELEGRAM_DAILY_SUMMARY_ENABLED:
            try:
                now = datetime.now(timezone.utc)
                if _should_send_summary(now, last_summary, summary_hour):
                    text = await build_summary(await get_alert_symbols())
                    if text and await _telegram(text):
                        last_summary = now.date()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("daily summary failed: %s", mask_secret(str(exc)))
        await asyncio.sleep(interval)


# --------------------------------------------------------------------------- #
# Bot commands (long polling, configured chat only)
# --------------------------------------------------------------------------- #
def parse_command(text: str) -> Tuple[str, List[str]]:
    """Split ``/cmd@bot args`` into (command, args); plain text -> ("", words)."""
    raw = (text or "").strip()
    if not raw:
        return "", []
    parts = raw.split()
    if not parts[0].startswith("/"):
        return "", parts
    head = parts[0][1:]
    if "@" in head:
        head = head.split("@", 1)[0]
    return head.lower(), parts[1:]


def help_text() -> str:
    return (
        "📊 OmniTrader bot commands\n\n"
        "Quotes & analysis\n"
        "/price SYMBOL — live quote\n"
        "/plan SYMBOL [tf] — structure trade plan (default 1d)\n"
        "/analyze SYMBOL [tf,tf,...] — multi-timeframe confluence (alias /multi)\n"
        "/summary — send the summary for your alert symbols now\n\n"
        "Alert settings\n"
        "/alerts — alert symbols, timeframes and active hours\n"
        "/timeframes [list] — show or set alert timeframes (e.g. /timeframes 45m,1h,4h,1d)\n"
        "/window [HH:MM-HH:MM | on | off] — show or set alert active hours (server local time)\n"
        "/help — this list\n\n"
        f"Timeframes: {', '.join(ALL_TIMEFRAMES)}\n"
        "Examples: /price AAPL · /plan BTC/USDT 1h · /analyze BTC/USDT 15m,1h,4h,1d\n\n"
        "Structure-based analysis — not a prediction. Not financial advice."
    )


def _fmt_number(value: Any, precision: Optional[int] = None) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(num):
        return "—"
    if isinstance(precision, int) and 0 <= precision <= 8:
        return f"{num:,.{precision}f}"
    if abs(num) >= 1000:
        return f"{num:,.2f}".rstrip("0").rstrip(".")
    return f"{num:g}"


def _source_line(source: Any, live: Any) -> str:
    text = str(source or "").strip() or "unknown"
    if text.lower() in ("synthetic", "simulated"):
        tier = "SYNTHETIC"
    elif live is True:
        tier = "LIVE"
    elif live is False:
        tier = "DELAYED"
    else:
        tier = ""
    return f"Source: {text} ({tier})" if tier else f"Source: {text}"


def _clean_symbol_arg(raw: str) -> Optional[str]:
    sym = (raw or "").strip().upper()
    return sym if _BOT_SYMBOL_RE.match(sym) else None


async def _quote_payload(symbol: str) -> Optional[Dict[str, Any]]:
    from app.services import chart_data

    rows = await chart_data.get_quotes([symbol])
    return rows[0] if rows else None


async def _plan_payload(symbol: str, timeframe: str) -> Optional[Dict[str, Any]]:
    from app.services import trade_plan

    return await trade_plan.analyze(symbol, timeframe, risk_pct=1.0, account_size=100_000.0)


async def _multi_payload(symbol: str, intervals: Sequence[str]) -> Optional[Dict[str, Any]]:
    from app.services import trade_plan

    return await trade_plan.analyze_multi(symbol, intervals, risk_pct=1.0, account_size=100_000.0)


async def _summary_payload(symbols: Sequence[str]) -> Optional[str]:
    return await build_summary(list(symbols))


def _reply_price(symbol: str, quote: Dict[str, Any]) -> str:
    emoji = _emoji_for(symbol, quote.get("asset_class"))
    name = str(quote.get("name") or "").strip()
    heading = f"{emoji} {symbol}" + (f" — {name}" if name else " — quote")
    lines = [heading, f"Price: {_fmt_number(quote.get('price'), quote.get('precision'))}"]
    change = quote.get("change")
    pct = quote.get("change_pct")
    if change is not None or pct is not None:
        try:
            ch = float(change or 0.0)
            pc = float(pct or 0.0)
            sign = "+" if ch > 0 else ""
            pct_sign = "+" if pc > 0 else ""
            lines.append(f"Change: {sign}{_fmt_number(ch)} ({pct_sign}{pc:.2f}%)")
        except (TypeError, ValueError):
            pass
    if quote.get("source") is not None or quote.get("live") is not None:
        lines.append(_source_line(quote.get("source"), quote.get("live")))
    return "\n".join(lines) + "\n\nNot financial advice."


def _reply_plan(symbol: str, timeframe: str, payload: Dict[str, Any]) -> str:
    plan = payload.get("plan") or {}
    displayed = str(payload.get("symbol") or symbol)
    emoji = _emoji_for(displayed, payload.get("asset_class"))
    action = str(payload.get("action") or _action_from_bias(plan.get("bias")) or "—")
    precision = payload.get("precision")
    tf = str(payload.get("interval") or timeframe)
    try:
        rr = f"{float(plan.get('risk_reward')):.2f} : 1"
    except (TypeError, ValueError):
        rr = "—"
    lines = [
        f"{emoji} {displayed} — {action} plan ({tf})",
        f"Bias: {plan.get('bias', '—')} · Confidence: {plan.get('confidence', '—')}",
        f"Price: {_fmt_number(payload.get('price'), precision)}",
        f"Entry: {_fmt_number(plan.get('entry'), precision)} · Stop: {_fmt_number(plan.get('stop'), precision)}",
        f"TP1: {_fmt_number(plan.get('tp1'), precision)} · TP2: {_fmt_number(plan.get('tp2'), precision)}",
        f"R:R (TP1): {rr}",
    ]
    if payload.get("source") is not None or payload.get("live") is not None:
        lines.append(_source_line(payload.get("source"), payload.get("live")))
    return "\n".join(lines) + "\n\nStructure-based plan — not a prediction. Not financial advice."


def _reply_multi(symbol: str, payload: Dict[str, Any]) -> str:
    signal = payload.get("signal") or {}
    frames = payload.get("timeframes") or {}
    displayed = str(payload.get("symbol") or symbol)
    emoji = _emoji_for(displayed, payload.get("asset_class"))
    action = signal.get("action") or "HOLD"
    score = signal.get("score")
    score_text = f"{float(score):+.2f}" if isinstance(score, (int, float)) else "—"
    lines = [
        f"{emoji} {displayed} — multi-timeframe confluence",
        f"Signal: {action} (score {score_text} · {signal.get('buy', 0)} buy / {signal.get('sell', 0)} sell / {signal.get('hold', 0)} hold)",
    ]
    for tf, frame in frames.items():
        if not isinstance(frame, dict):
            continue
        lines.append(
            f"{tf}: {frame.get('action') or '—'} · Entry {_fmt_number(frame.get('entry'))}"
            f" · Stop {_fmt_number(frame.get('stop'))} · TP1 {_fmt_number(frame.get('tp1'))}"
        )
    lines.append("Structure-based confluence — not a prediction. Not financial advice.")
    return "\n".join(lines)


def _reply_window(window: Dict[str, Any], now: datetime) -> str:
    start = window.get("start") or DEFAULT_ALERT_WINDOW["start"]
    end = window.get("end") or DEFAULT_ALERT_WINDOW["end"]
    if window.get("enabled"):
        state = "Active now" if in_active_window(now, window) else "Outside active hours (alerts paused)"
        lines = [
            "🕒 Alert active hours",
            f"Window: {start}–{end} server local",
            f"Status: {state}",
        ]
    else:
        lines = [
            "🕒 Alert active hours",
            f"Window: off — alerts run 24/7 (saved range {start}–{end})",
            "Status: Alerts enabled at any hour",
        ]
    lines.append(f"Server time: {_clock(now)}")
    lines.append("Set: /window 09:30-16:00 · /window on · /window off")
    return "\n".join(lines)


def _reply_alerts(
    symbols: Sequence[str], timeframes: Sequence[str], window: Dict[str, Any], now: datetime,
) -> str:
    lines = ["📊 Telegram alerts"]
    lines.append(f"Symbols ({len(symbols)}): " + (", ".join(symbols) if symbols else "none"))
    lines.append("Timeframes: " + ", ".join(timeframes))
    if window.get("enabled"):
        status = "Active now" if in_active_window(now, window) else "Outside active hours"
        lines.append(f"Active hours: {window.get('start')}–{window.get('end')} server local ({status})")
    else:
        lines.append("Active hours: off (alerts run 24/7)")
    lines.append(f"Server time: {_clock(now)}")
    lines.append(
        "Daily summary: "
        + ("on" if settings.TELEGRAM_DAILY_SUMMARY_ENABLED else "off")
        + f" at {int(settings.TELEGRAM_DAILY_SUMMARY_HOUR_UTC):02d}:00 UTC"
    )
    lines.append("Change: /timeframes 45m,1h,4h,1d · /window 09:30-16:00")
    return "\n".join(lines)


async def handle_command(
    text: str,
    *,
    quote_fn: Optional[Callable[[str], Awaitable[Optional[Dict[str, Any]]]]] = None,
    plan_fn: Optional[Callable[[str, str], Awaitable[Optional[Dict[str, Any]]]]] = None,
    multi_fn: Optional[Callable[[str, Sequence[str]], Awaitable[Optional[Dict[str, Any]]]]] = None,
    summary_fn: Optional[Callable[[Sequence[str]], Awaitable[Optional[str]]]] = None,
    get_symbols_fn: Optional[Callable[[], Awaitable[List[str]]]] = None,
    get_timeframes_fn: Optional[Callable[[], Awaitable[List[str]]]] = None,
    set_timeframes_fn: Optional[Callable[[Sequence[str]], Awaitable[List[str]]]] = None,
    get_window_fn: Optional[Callable[[], Awaitable[Dict[str, Any]]]] = None,
    set_window_fn: Optional[Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None,
    now_fn: Optional[Callable[[], datetime]] = None,
) -> Optional[str]:
    """Answer one bot message with plain text (never includes hazard emoji)."""
    raw = (text or "").strip()
    if not raw:
        return None
    cmd, args = parse_command(raw)
    if not cmd:
        return "Send /help to see the OmniTrader bot commands."
    clock = now_fn or (lambda: datetime.now().astimezone())

    if cmd in ("help", "start", "commands"):
        return help_text()

    if cmd in ("price", "quote"):
        if not args:
            return "Usage: /price SYMBOL — e.g. /price AAPL"
        symbol = _clean_symbol_arg(args[0])
        if not symbol:
            return "Invalid symbol. Examples: AAPL, BTC/USDT, EURUSD, XAUUSD."
        fetch_quote = quote_fn or _quote_payload
        try:
            quote = await fetch_quote(symbol)
        except Exception as exc:
            logger.debug("bot quote failed: %s", mask_secret(str(exc)))
            quote = None
        if not quote:
            return f"No quote found for {symbol} right now."
        return _reply_price(symbol, quote)

    if cmd == "plan":
        if not args:
            return "Usage: /plan SYMBOL [timeframe] — e.g. /plan AAPL 1h"
        symbol = _clean_symbol_arg(args[0])
        if not symbol:
            return "Invalid symbol. Examples: AAPL, BTC/USDT, EURUSD, XAUUSD."
        tf_raw = args[1] if len(args) > 1 else "1d"
        timeframe = normalize_timeframe(tf_raw)
        if timeframe is None:
            return f"Unknown timeframe '{tf_raw}'. Use one of: {', '.join(ALL_TIMEFRAMES)}"
        fetch_plan = plan_fn or _plan_payload
        try:
            payload = await fetch_plan(symbol, timeframe)
        except ValueError as exc:
            return f"Could not build a plan for {symbol} ({timeframe}): {exc}"
        except Exception as exc:
            logger.debug("bot plan failed: %s", mask_secret(str(exc)))
            return f"Could not build a plan for {symbol} ({timeframe}) right now."
        if not payload:
            return f"No plan available for {symbol} ({timeframe})."
        return _reply_plan(symbol, timeframe, payload)

    if cmd in ("analyze", "multi"):
        if not args:
            return "Usage: /analyze SYMBOL [tf,tf,...] — e.g. /analyze BTC/USDT 15m,1h,4h,1d"
        symbol = _clean_symbol_arg(args[0])
        if not symbol:
            return "Invalid symbol. Examples: AAPL, BTC/USDT, EURUSD, XAUUSD."
        if len(args) > 1:
            raw_tfs = [c for c in re.split(r"[,\s]+", " ".join(args[1:]).strip()) if c]
        else:
            raw_tfs = []
        if not raw_tfs:
            raw_tfs = list(DEFAULT_COMMAND_TIMEFRAMES)
        tfs: List[str] = []
        invalid: List[str] = []
        for raw_tf in raw_tfs:
            tf = normalize_timeframe(raw_tf)
            if tf is None:
                invalid.append(raw_tf)
            elif tf not in tfs:
                tfs.append(tf)
        if invalid:
            return f"Unknown timeframe(s): {', '.join(invalid)}. Use one of: {', '.join(ALL_TIMEFRAMES)}"
        if len(tfs) > MAX_COMMAND_TIMEFRAMES:
            return f"Choose up to {MAX_COMMAND_TIMEFRAMES} timeframes (got {len(tfs)})."
        fetch_multi = multi_fn or _multi_payload
        try:
            payload = await fetch_multi(symbol, tfs)
        except ValueError as exc:
            return f"Could not analyze {symbol}: {exc}"
        except Exception as exc:
            logger.debug("bot multi failed: %s", mask_secret(str(exc)))
            return f"Could not analyze {symbol} right now."
        if not payload or not (payload.get("timeframes") or {}):
            return f"No timeframe data available for {symbol}."
        return _reply_multi(symbol, payload)

    if cmd == "summary":
        fetch_symbols = get_symbols_fn or get_alert_symbols
        try:
            symbols = list(await fetch_symbols())
        except Exception as exc:
            logger.debug("bot summary symbols failed: %s", mask_secret(str(exc)))
            symbols = []
        if not symbols:
            return "No alert symbols configured. Add markets from the Chart watchlist or Settings → Telegram Alerts."
        fetch_summary = summary_fn or _summary_payload
        try:
            text_out = await fetch_summary(symbols)
        except Exception as exc:
            logger.debug("bot summary failed: %s", mask_secret(str(exc)))
            text_out = None
        return text_out or "Could not build the summary right now."

    if cmd in ("alerts", "watchlist"):
        fetch_symbols = get_symbols_fn or get_alert_symbols
        fetch_timeframes = get_timeframes_fn or get_alert_timeframes
        fetch_window = get_window_fn or get_alert_window
        try:
            symbols = list(await fetch_symbols())
            timeframes = list(await fetch_timeframes())
            window = await fetch_window()
        except Exception as exc:
            logger.debug("bot alerts read failed: %s", mask_secret(str(exc)))
            return "Could not read the alert settings right now."
        return _reply_alerts(symbols, timeframes, window, clock())

    if cmd in ("timeframes", "timeframe", "tf"):
        fetch_timeframes = get_timeframes_fn or get_alert_timeframes
        if not args:
            try:
                current = list(await fetch_timeframes())
            except Exception as exc:
                logger.debug("bot timeframes read failed: %s", mask_secret(str(exc)))
                return "Could not read the alert timeframes right now."
            return (
                f"🕒 Alert timeframes: {', '.join(current)}\n"
                f"Available: {', '.join(ALL_TIMEFRAMES)}\n"
                "Set with: /timeframes 45m,1h,4h,1d"
            )
        chunks = [c for c in re.split(r"[,\s]+", " ".join(args)) if c]
        tfs = []
        invalid = []
        for raw_tf in chunks:
            tf = normalize_timeframe(raw_tf)
            if tf is None:
                invalid.append(raw_tf)
            elif tf not in tfs:
                tfs.append(tf)
        if invalid:
            return f"Unknown timeframe(s): {', '.join(invalid)}. Use one of: {', '.join(ALL_TIMEFRAMES)}"
        if not tfs:
            return "Usage: /timeframes 45m,1h,4h,1d"
        save_timeframes = set_timeframes_fn or set_alert_timeframes
        try:
            saved = list(await save_timeframes(tfs))
        except Exception as exc:
            logger.debug("bot timeframes save failed: %s", mask_secret(str(exc)))
            return "Could not save the alert timeframes right now."
        return (
            f"🕒 Alert timeframes updated: {', '.join(saved)}\n"
            "The watcher applies the change on its next check (within about a minute)."
        )

    if cmd in ("window", "hours"):
        fetch_window = get_window_fn or get_alert_window
        try:
            window = await fetch_window()
        except Exception as exc:
            logger.debug("bot window read failed: %s", mask_secret(str(exc)))
            return "Could not read the alert active hours right now."
        if not args:
            return _reply_window(window, clock())
        first = args[0].strip().lower()
        save_window = set_window_fn or set_alert_window
        if first in ("off", "disable", "disabled", "0", "false"):
            try:
                saved = await save_window(validate_window(False, window.get("start"), window.get("end")))
            except Exception as exc:
                logger.debug("bot window save failed: %s", mask_secret(str(exc)))
                return "Could not save the alert active hours right now."
            return (
                f"🕒 Alert active hours disabled (saved range {saved.get('start')}–{saved.get('end')} kept for later).\n"
                "Level alerts run 24/7 again. Bot commands always work."
            )
        if first in ("on", "enable", "enabled", "1", "true"):
            try:
                saved = await save_window(validate_window(True, window.get("start"), window.get("end")))
            except Exception as exc:
                logger.debug("bot window save failed: %s", mask_secret(str(exc)))
                return "Could not save the alert active hours right now."
            now = clock()
            state = "Active now" if in_active_window(now, saved) else "Outside active hours"
            return (
                f"🕒 Alert active hours enabled: {saved.get('start')}–{saved.get('end')} server local.\n"
                f"Status at {_clock(now)}: {state}"
            )
        joined = " ".join(args).replace("–", "-").replace("—", "-").replace("−", "-")
        match = re.match(r"^\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*$", joined)
        if not match:
            match = re.match(r"^\s*(\d{1,2}:\d{2})\s+(\d{1,2}:\d{2})\s*$", joined)
        if not match:
            return "Usage: /window 09:30-16:00 · /window on · /window off · /window (show current)"
        try:
            updated = validate_window(True, match.group(1), match.group(2))
        except ValueError as exc:
            return str(exc)
        try:
            saved = await save_window(updated)
        except Exception as exc:
            logger.debug("bot window save failed: %s", mask_secret(str(exc)))
            return "Could not save the alert active hours right now."
        now = clock()
        state = "Active now" if in_active_window(now, saved) else "Outside active hours"
        return (
            f"🕒 Alert active hours set: {saved.get('start')}–{saved.get('end')} server local.\n"
            f"Status at {_clock(now)}: {state}\n"
            "Overnight ranges such as 22:00-06:00 are supported."
        )

    return f"Unknown command /{cmd}. Send /help to see the commands."


def _authorized_chat_ids() -> set[str]:
    raw = str(settings.TELEGRAM_CHAT_ID or "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def is_authorized_chat(chat_id: Any) -> bool:
    if chat_id is None:
        return False
    return str(chat_id).strip() in _authorized_chat_ids()


async def process_update(
    update: Dict[str, Any],
    *,
    send_fn: Optional[Callable[[str, str], Awaitable[bool]]] = None,
    **deps: Any,
) -> bool:
    """Handle one Telegram update; ignores other chats and messages without text."""
    message = update.get("message") if isinstance(update, dict) else None
    if not isinstance(message, dict):
        return False
    chat = message.get("chat") or {}
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    text = message.get("text")
    if chat_id is None or not isinstance(text, str) or not text.strip():
        return False
    if not is_authorized_chat(chat_id):
        return False
    sender = send_fn or _send_to_chat
    cmd, _ = parse_command(text)
    if cmd == "summary":
        # Building a summary for many symbols can take a minute; acknowledge first.
        try:
            await sender(str(chat_id), "📊 Building the summary — this can take a minute...")
        except Exception:  # pragma: no cover - best effort
            pass
    try:
        reply = await handle_command(text, **deps)
    except Exception as exc:
        logger.debug("telegram command failed: %s", mask_secret(str(exc)))
        reply = "Could not complete that command right now. Try again shortly."
    if not reply:
        return False
    try:
        return bool(await sender(str(chat_id), reply))
    except Exception as exc:
        logger.debug("telegram reply failed: %s", mask_secret(str(exc)))
        return False


async def fetch_updates(offset: Optional[int], timeout: int = 25) -> List[Dict[str, Any]]:
    """Long-poll Telegram getUpdates; URL/token is never logged."""
    token = (settings.TELEGRAM_BOT_TOKEN or "").strip()
    if not token:
        return []
    import httpx

    params: Dict[str, Any] = {
        "timeout": max(0, int(timeout)),
        "allowed_updates": json.dumps(["message"]),
    }
    if offset is not None:
        params["offset"] = int(offset)
    async with httpx.AsyncClient(timeout=max(5, int(timeout) + 10)) as client:
        resp = await client.get(f"https://api.telegram.org/bot{token}/getUpdates", params=params)
    if resp.status_code == 409:
        logger.debug("telegram getUpdates conflict (another poller is active)")
        return []
    if resp.status_code != 200:
        logger.debug("telegram getUpdates HTTP %s", resp.status_code)
        return []
    try:
        data = resp.json()
    except Exception:
        return []
    if not isinstance(data, dict) or not data.get("ok"):
        logger.debug("telegram getUpdates returned ok=false")
        return []
    result = data.get("result")
    return result if isinstance(result, list) else []


async def run_commands_forever(*, poll_timeout: Optional[int] = None) -> None:
    """Poll getUpdates and answer commands; slow analyses run in background tasks."""
    configured = getattr(settings, "TELEGRAM_BOT_POLL_TIMEOUT_SECONDS", 25)
    timeout = int(configured if poll_timeout is None else poll_timeout)
    timeout = max(0, min(50, timeout))
    offset = await get_update_offset()
    tasks: set[asyncio.Task] = set()
    logger.info("Telegram bot command poller started (authorized chat configured)")
    try:
        while True:
            try:
                updates = await fetch_updates(offset, timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("telegram update poll failed: %s", mask_secret(str(exc)))
                await asyncio.sleep(3)
                continue
            if updates:
                for update in updates:
                    if not isinstance(update, dict):
                        continue
                    try:
                        update_id = int(update.get("update_id"))
                    except (TypeError, ValueError):
                        continue
                    if offset is None or update_id >= offset:
                        offset = update_id + 1
                        try:
                            await set_update_offset(offset)
                        except Exception as exc:  # pragma: no cover - DB best effort
                            logger.debug("telegram offset save failed: %s", mask_secret(str(exc)))
                    task = asyncio.create_task(process_update(update))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
            elif timeout <= 0:
                await asyncio.sleep(1.0)
            else:
                # Long poll normally blocks up to `timeout` seconds; guard
                # against a proxy/server returning immediately with no updates.
                await asyncio.sleep(0.5)
    finally:
        for task in list(tasks):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


# --------------------------------------------------------------------------- #
# Lifecycle
# --------------------------------------------------------------------------- #
def start_watcher() -> Optional[asyncio.Task]:
    """Start the alert watcher and/or command poller when configured."""
    if not (settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID):
        return None
    tasks: List[asyncio.Task] = []
    if settings.TELEGRAM_ALERTS_ENABLED:
        tasks.append(asyncio.create_task(run_forever(), name="telegram-alerts"))
    if getattr(settings, "TELEGRAM_BOT_COMMANDS_ENABLED", True):
        tasks.append(asyncio.create_task(run_commands_forever(), name="telegram-commands"))
    if not tasks:
        return None
    if len(tasks) == 1:
        return tasks[0]

    async def _supervise() -> None:
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                if not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        logger.warning("Telegram background task stopped: %s", mask_secret(str(exc)))
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

    return asyncio.create_task(_supervise(), name="telegram-bot")
