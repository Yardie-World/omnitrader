import { useEffect, useRef, useState } from 'react';
import { useAuthStore } from '../stores/authStore';

/** One real-time tick pushed by /ws/market (from live_feed: Binance/Bybit/OKX,
 * Finnhub, Twelve Data or the keyless Swissquote/CNBC/gold-api tape). */
export interface LiveTick {
  symbol: string;
  price: number;
  /** Unix epoch seconds (exchange / tick source timestamp). */
  ts: number;
  source: string;
  /** The source requested in the subscription ("auto" or binance/bybit/okx/…). */
  for_source?: string;
  open?: number;
  high?: number;
  low?: number;
  volume?: number;
  change_pct?: number;
}

/** A symbol, optionally pinned to one live source (multi-chart panels). */
export type StreamItem = string | { symbol: string; source?: string };

const MAX_STREAM_SYMBOLS = 20;
const VALID_SOURCES = new Set(['auto', 'binance', 'bybit', 'okx', 'twelvedata', 'finnhub', 'swissquote', 'keyless']);

interface Subscription {
  symbol: string;
  source: string;
}

function normalizeSubscriptions(items: StreamItem[]): Subscription[] {
  const out: Subscription[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    const rawSymbol = typeof item === 'string' ? item : item?.symbol;
    const rawSource = typeof item === 'string' ? 'auto' : item?.source || 'auto';
    const symbol = String(rawSymbol || '').trim().toUpperCase();
    if (!symbol) continue;
    let source = String(rawSource).trim().toLowerCase() || 'auto';
    if (!VALID_SOURCES.has(source)) source = 'auto';
    const key = `${source}|${symbol}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ symbol, source });
    if (out.length >= MAX_STREAM_SYMBOLS) break;
  }
  return out;
}

/**
 * Subscribe to the authenticated market WebSocket and deliver live ticks.
 *
 * Accepts plain symbols (`"BTC/USDT"` → newest venue) or pinned subscriptions
 * (`{ symbol: "BTC/USDT", source: "bybit" }`) so several charts can show
 * different venues side by side. No-ops without a token; re-subscribes when
 * the list changes (max 20 per socket); reconnects with exponential backoff.
 */
export function useMarketStream(
  symbols: StreamItem[],
  onTick: (tick: LiveTick) => void,
  enabled = true,
): { connected: boolean } {
  const token = useAuthStore((s) => s.token);
  const handlerRef = useRef(onTick);
  handlerRef.current = onTick;
  const symbolsRef = useRef<Subscription[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);

  const list = normalizeSubscriptions(symbols);
  const key = list.map((s) => `${s.source}|${s.symbol}`).join(',');
  symbolsRef.current = list;

  const sendSubscribe = (ws: WebSocket | null) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    try {
      ws.send(JSON.stringify({ action: 'subscribe', symbols: symbolsRef.current }));
    } catch {
      /* socket is closing; reconnect handler will resubscribe */
    }
  };

  useEffect(() => {
    sendSubscribe(wsRef.current);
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
        sendSubscribe(ws);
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
