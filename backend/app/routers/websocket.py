"""Authenticated market WebSocket.

Pushes real-time ticks collected by ``app.services.live_feed`` (Binance /
Bybit / OKX crypto, Finnhub US stocks, Twelve Data FX/metals, plus the
keyless Swissquote/CNBC/gold-api tape) to subscribed clients within ~0.75s. Quotes are
also refreshed through the REST pipeline every 15s as a safety net for
instruments without a streaming source (indices, futures, etc.).

Protocol (JSON):
  client -> {"action": "subscribe", "symbols": ["BTC/USDT", "EURUSD"]}
  client -> {"action": "quote", "symbol": "AAPL"}
  client -> {"action": "ping"}
  server -> {"type": "subscribed", "symbols": [...]}
  server -> {"type": "ticks", "ticks": [{symbol, price, ts, source, change_pct, ...}], "ts": ...}
  server -> {"type": "data", "quotes": {symbol: quote}, "ts": ...}
  server -> {"type": "heartbeat", "ts": ...} | {"type": "error", "error": ...}
"""
import asyncio
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.user import User
from app.utils.security import decode_token, mask_secret

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_WS_SYMBOLS = 20
MAX_WS_CONNECTIONS_PER_USER = 5
WS_QUOTE_TIMEOUT_SECONDS = 4.0
WS_POLL_TIMEOUT_SECONDS = 6.0
WS_POLL_CONCURRENCY = 4
# How often the socket wakes up to flush freshly-arrived streaming ticks.
WS_TICK_INTERVAL_SECONDS = 0.75
# REST quote refresh cadence for subscribed symbols without streaming ticks.
WS_QUOTE_REFRESH_SECONDS = 15.0
WS_HEARTBEAT_SECONDS = 5.0
WS_TICK_MAX_AGE_SECONDS = 180
WS_TICK_FUTURE_SKEW_SECONDS = 5


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: List[WebSocket] = []
        self._by_user: Dict[str, set[WebSocket]] = {}
        self._conn_user: Dict[WebSocket, str] = {}

    def count_for_user(self, user_id: str) -> int:
        return len(self._by_user.get(str(user_id), ()))

    async def connect(self, websocket: WebSocket, user_id: Optional[str] = None) -> bool:
        """Accept the socket unless the user is already at the connection cap.

        The slot is reserved before ``accept`` yields so concurrent handshakes
        cannot overshoot the per-user cap.
        """
        key = str(user_id) if user_id is not None else None
        if key is not None:
            conns = self._by_user.setdefault(key, set())
            if len(conns) >= MAX_WS_CONNECTIONS_PER_USER:
                if not conns:
                    self._by_user.pop(key, None)
                return False
            conns.add(websocket)
            self._conn_user[websocket] = key
        try:
            await websocket.accept()
        except Exception:
            self.disconnect(websocket)
            raise
        self.active_connections.append(websocket)
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        key = self._conn_user.pop(websocket, None)
        if key is not None:
            conns = self._by_user.get(key)
            if conns is not None:
                conns.discard(websocket)
                if not conns:
                    self._by_user.pop(key, None)

    async def broadcast(self, message: str) -> None:
        for connection in list(self.active_connections):
            try:
                await connection.send_text(message)
            except Exception:
                self.disconnect(connection)


manager = ConnectionManager()


async def _poll_quotes_bounded(symbols: List[str]) -> Dict[str, object]:
    """Fetch subscribed quotes concurrently with per-call and total bounds."""
    from app.services.market_data import MarketDataService

    service = MarketDataService()
    semaphore = asyncio.Semaphore(WS_POLL_CONCURRENCY)

    async def _one(symbol: str) -> Tuple[str, Optional[dict]]:
        async with semaphore:
            try:
                quote = await asyncio.wait_for(
                    service.get_quote(symbol), timeout=WS_QUOTE_TIMEOUT_SECONDS
                )
            except Exception:
                return symbol, None
            return symbol, quote if isinstance(quote, dict) else None

    tasks = [_one(symbol) for symbol in symbols[:MAX_WS_SYMBOLS]]
    if not tasks:
        return {}
    try:
        results = await asyncio.wait_for(
            asyncio.gather(*tasks), timeout=WS_POLL_TIMEOUT_SECONDS
        )
    except Exception:
        return {}
    return {symbol: quote for symbol, quote in results if quote is not None}


WS_SOURCES = ("auto", "binance", "bybit", "okx", "twelvedata", "finnhub", "swissquote", "keyless")


def _collect_ticks(symbols: List[Any], last_sent: Dict[str, int]) -> List[Dict[str, Any]]:
    """Fresh streaming ticks for subscribed (symbol, source) requests.

    Each item may be a plain symbol string (source = ``auto``) or an object
    ``{"symbol": ..., "source": ...}`` (multi-chart panels pin a venue). Reads
    the process-local ``live_feed`` store (no network I/O) so the socket loop
    can flush updates every ``WS_TICK_INTERVAL_SECONDS`` cheaply.
    """
    from app.services import live_feed

    now = int(time.time())
    out: List[Dict[str, Any]] = []
    for item in symbols[:MAX_WS_SYMBOLS]:
        if isinstance(item, dict):
            sym = str(item.get("symbol") or "").strip()
            source = str(item.get("source") or "auto").strip().lower() or "auto"
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            sym = str(item[0] or "").strip()
            source = str(item[1] or "auto").strip().lower() or "auto"
        else:
            sym = str(item or "").strip()
            source = "auto"
        if not sym:
            continue
        tick = live_feed.get_tick_for_source(sym, source)
        if not isinstance(tick, dict):
            continue
        try:
            price = float(tick.get("price") or 0.0)
            ts = int(tick.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0 or ts <= 0:
            continue
        if now - ts > WS_TICK_MAX_AGE_SECONDS or ts > now + WS_TICK_FUTURE_SKEW_SECONDS:
            continue
        # Never stream ticks for a closed market (weekends, FX holidays such
        # as New Year's Day, daily maintenance breaks, US equities after the
        # close): indicator feeds such as gold-api keep stamping a current
        # updatedAt on holidays and must not make a closed chart look live.
        try:
            from app.services import chart_data

            info = chart_data.describe(sym)
            if not live_feed.tick_market_open(info, now):
                continue
        except Exception:
            pass
        sent_key = f"{source}|{sym}"
        if ts <= int(last_sent.get(sent_key) or 0):
            continue
        payload: Dict[str, Any] = {
            "symbol": tick.get("symbol") or sym,
            "price": price,
            "ts": ts,
            "source": str(tick.get("source") or "live"),
            "for_source": source,
        }
        for key in ("open", "high", "low", "volume", "change_pct"):
            value = tick.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                payload[key] = float(value)
        out.append(payload)
        last_sent[sent_key] = ts
    return out


@router.websocket("/market")
async def websocket_market(websocket: WebSocket):
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=1008, reason="Missing token")
        return
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        if not user_id:
            await websocket.close(code=1008, reason="Invalid token")
            return
    except Exception:
        await websocket.close(code=1008, reason="Invalid token")
        return

    # A valid signature is not enough: the account must still exist and be active.
    try:
        async with AsyncSessionLocal() as db:
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    except Exception:
        await websocket.close(code=1008, reason="Authentication unavailable")
        return
    if user is None or not user.is_active:
        await websocket.close(code=1008, reason="User inactive or not found")
        return

    if not await manager.connect(websocket, str(user.id)):
        await websocket.close(code=1008, reason="Too many connections")
        return
    symbols: list[str] = []
    subscriptions: List[Dict[str, str]] = []
    last_sent: Dict[str, int] = {}
    last_quote_poll = 0.0
    last_send_mono = time.monotonic()
    try:
        while True:
            try:
                data = await asyncio.wait_for(
                    websocket.receive_text(), timeout=WS_TICK_INTERVAL_SECONDS
                )
            except asyncio.TimeoutError:
                now_mono = time.monotonic()
                if symbols:
                    ticks = _collect_ticks(subscriptions or symbols, last_sent)
                    if ticks:
                        await websocket.send_text(
                            json.dumps({"type": "ticks", "ticks": ticks, "ts": _iso_now()})
                        )
                        last_send_mono = now_mono
                    if now_mono - last_quote_poll >= WS_QUOTE_REFRESH_SECONDS:
                        # Safety net for instruments with no streaming tick source
                        # and a periodic authoritative quote refresh for the rest.
                        last_quote_poll = now_mono
                        quotes = await _poll_quotes_bounded(symbols)
                        if quotes:
                            await websocket.send_text(
                                json.dumps({"type": "data", "quotes": quotes, "ts": _iso_now()})
                            )
                        last_send_mono = now_mono
                elif now_mono - last_send_mono >= WS_HEARTBEAT_SECONDS:
                    last_send_mono = now_mono
                    await websocket.send_text(
                        json.dumps({"type": "heartbeat", "ts": _iso_now()})
                    )
                continue
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "error": "Invalid JSON"}))
                continue
            if not isinstance(msg, dict):
                await websocket.send_text(json.dumps({"type": "error", "error": "Message must be a JSON object"}))
                continue

            action = msg.get("action")
            if action == "subscribe":
                from app.services.market_data import MarketDataService

                raw_symbols = msg.get("symbols", [])
                if not isinstance(raw_symbols, list):
                    await websocket.send_text(json.dumps({"type": "error", "error": "symbols must be a list"}))
                    continue
                if len(raw_symbols) > MAX_WS_SYMBOLS:
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": f"Too many symbols (max {MAX_WS_SYMBOLS})"})
                    )
                    continue
                cleaned: list[str] = []
                requested: List[Dict[str, str]] = []
                seen_pairs: set[tuple[str, str]] = set()
                invalid: list[str] = []
                for raw in raw_symbols:
                    if isinstance(raw, dict):
                        raw_sym = raw.get("symbol")
                        raw_src = raw.get("source") or "auto"
                    else:
                        raw_sym = raw
                        raw_src = "auto"
                    if not isinstance(raw_sym, str) or not raw_sym.strip():
                        invalid.append(str(raw_sym)[:20])
                        continue
                    src_norm = str(raw_src).strip().lower() if isinstance(raw_src, str) else ""
                    if src_norm not in WS_SOURCES:
                        invalid.append(str(raw_src)[:20])
                        continue
                    try:
                        sym = MarketDataService.validate_symbol(raw_sym)
                    except ValueError:
                        invalid.append(raw_sym[:20])
                        continue
                    if sym not in cleaned:
                        cleaned.append(sym)
                    if (sym, src_norm) not in seen_pairs:
                        seen_pairs.add((sym, src_norm))
                        requested.append({"symbol": sym, "source": src_norm})
                if invalid:
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": f"Invalid symbols: {', '.join(invalid[:5])}"})
                    )
                    continue
                symbols = cleaned
                subscriptions = requested
                last_sent = {}
                last_quote_poll = 0.0
                # A WebSocket subscription is itself an interest: register the
                # symbols with the streaming feeds (and keyless tape) so ticks
                # start flowing even if no REST quote/chart request preceded it.
                try:
                    from app.services import chart_data, live_feed, realtime_tape

                    for sym in symbols:
                        try:
                            info = chart_data.describe(sym)
                            live_feed.note_interest(info)
                            realtime_tape.note_interest(sym, info.get("asset_class"))
                        except Exception:
                            continue
                except Exception:
                    pass
                reply: Dict[str, Any] = {"type": "subscribed", "symbols": symbols}
                # Keep the legacy reply shape for plain symbol lists; only
                # source-aware (object) subscriptions echo the pinned pairs.
                if any(isinstance(raw, dict) for raw in raw_symbols):
                    reply["subscriptions"] = requested
                await websocket.send_text(json.dumps(reply))
            elif action == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
            elif action == "quote":
                from app.services.market_data import MarketDataService

                service = MarketDataService()
                raw_sym = msg.get("symbol")
                if not isinstance(raw_sym, str) or not raw_sym.strip():
                    await websocket.send_text(json.dumps({"type": "error", "error": "symbol is required"}))
                    continue
                try:
                    sym = MarketDataService.validate_symbol(raw_sym)
                except ValueError:
                    await websocket.send_text(json.dumps({"type": "error", "error": "Invalid symbol"}))
                    continue
                try:
                    quote = await service.get_quote(sym)
                except Exception:
                    await websocket.send_text(json.dumps({"type": "error", "error": "Quote unavailable"}))
                    continue
                await websocket.send_text(json.dumps({"type": "data", "symbol": sym, "data": quote}))
            else:
                await websocket.send_text(json.dumps({"type": "error", "error": f"unknown action: {action}"}))
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover
        logger.warning("websocket error: %s", mask_secret(str(exc)))
    finally:
        manager.disconnect(websocket)
