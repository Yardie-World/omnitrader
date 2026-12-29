import { useEffect, useRef, useState } from 'react';
import { useAuthStore } from '../stores/authStore';

/** One real-time tick pushed by /ws/market (from live_feed: Binance/Bybit/OKX,
 * Finnhub, Twelve Data or the keyless CNBC/gold-api tape). */
export interface LiveTick {
  symbol: string;
  price: number;
  /** Unix epoch seconds (exchange / tick source timestamp). */
  ts: number;
  source: string;
  open?: number;
  high?: number;
  low?: number;
  volume?: number;
  change_pct?: number;
}

const MAX_STREAM_SYMBOLS = 20;

/**
 * Subscribe to the authenticated market WebSocket and deliver live ticks.
 *
 * - No-ops when there is no auth token.
 * - Re-subscribes when the symbol list changes (max 20 per socket, matching
 *   the backend cap; the rest of a large watchlist still updates via polling).
 * - Reconnects with exponential backoff (1s → 20s) and closes cleanly on unmount.
 */
export function useMarketStream(
  symbols: string[],
  onTick: (tick: LiveTick) => void,
  enabled = true,
): { connected: boolean } {
  const token = useAuthStore((s) => s.token);
  const handlerRef = useRef(onTick);
  handlerRef.current = onTick;
  const symbolsRef = useRef<string[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);

  const list = symbols.slice(0, MAX_STREAM_SYMBOLS);
  const key = list.join(',');
  symbolsRef.current = list;

  useEffect(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ action: 'subscribe', symbols: symbolsRef.current }));
      } catch {
        /* socket is closing; reconnect handler will resubscribe */
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    if (!enabled || !token) {
      setConnected(false);
      return;
    }
    let closed = false;
    let attempts = 0;
    let timer: number | null = null;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      let ws: WebSocket;
      try {
        ws = new WebSocket(
          `${proto}://${window.location.host}/ws/market?token=${encodeURIComponent(token)}`,
        );
      } catch {
        attempts += 1;
        timer = window.setTimeout(connect, Math.min(1000 * Math.pow(1.6, attempts), 20000));
        return;
      }
      wsRef.current = ws;
      ws.onopen = () => {
        if (closed) {
          try {
            ws.close();
          } catch {
            /* ignore */
          }
          return;
        }
        attempts = 0;
        setConnected(true);
        if (symbolsRef.current.length > 0) {
          try {
            ws.send(JSON.stringify({ action: 'subscribe', symbols: symbolsRef.current }));
          } catch {
            /* ignore */
          }
        }
      };
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data as string);
          if (msg?.type === 'ticks' && Array.isArray(msg.ticks)) {
            for (const t of msg.ticks) {
              if (t && typeof t.symbol === 'string' && typeof t.price === 'number' && Number.isFinite(t.price)) {
                handlerRef.current(t as LiveTick);
              }
            }
          } else if (msg?.type === 'tick' && msg.tick) {
            const t = msg.tick;
            if (typeof t.symbol === 'string' && typeof t.price === 'number' && Number.isFinite(t.price)) {
              handlerRef.current(t as LiveTick);
            }
          }
        } catch {
          /* ignore malformed frames */
        }
      };
      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null;
        if (closed) return;
        setConnected(false);
        attempts += 1;
        const delay = Math.min(1000 * Math.pow(1.6, Math.min(attempts, 6)), 20000);
        timer = window.setTimeout(connect, delay);
      };
      ws.onerror = () => {
        try {
          ws.close();
        } catch {
          /* ignore */
        }
      };
    };

    connect();
    return () => {
      closed = true;
      setConnected(false);
      if (timer != null) window.clearTimeout(timer);
      const ws = wsRef.current;
      wsRef.current = null;
      try {
        ws?.close();
      } catch {
        /* ignore */
      }
    };
  }, [token, enabled]);

  return { connected };
}
