import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, List, Optional, Tuple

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
    try:
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
            except asyncio.TimeoutError:
                # Push live quotes for subscribed symbols on each idle tick.
                if symbols:
                    quotes = await _poll_quotes_bounded(symbols)
                    await websocket.send_text(json.dumps({"type": "data", "quotes": quotes, "ts": datetime.utcnow().isoformat()}))
                else:
                    await websocket.send_text(json.dumps({"type": "heartbeat", "ts": datetime.utcnow().isoformat()}))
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
                invalid: list[str] = []
                for raw in raw_symbols:
                    if not isinstance(raw, str):
                        invalid.append(str(raw)[:20])
                        continue
                    try:
                        sym = MarketDataService.validate_symbol(raw)
                    except ValueError:
                        invalid.append(raw[:20])
                        continue
                    if sym not in cleaned:
                        cleaned.append(sym)
                if invalid:
                    await websocket.send_text(
                        json.dumps({"type": "error", "error": f"Invalid symbols: {', '.join(invalid[:5])}"})
                    )
                    continue
                symbols = cleaned
                await websocket.send_text(json.dumps({"type": "subscribed", "symbols": symbols}))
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
