// Pure helpers that merge a real-time WebSocket tick into the chart payload
// and watchlist quote rows without waiting for the next REST poll.

import type { LiveTick } from '../../../hooks/useMarketStream';
import type { ChartOhlcv, ChartQuoteSummary, WatchQuote } from '../types';

const INTERVAL_SECONDS: Record<string, number> = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
  '30m': 1800,
  '45m': 2700,
  '1h': 3600,
  '4h': 14400,
  '1d': 86400,
  '1w': 604800,
  '1M': 2592000,
};

function finitePositive(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null;
}

function dayKey(tsSeconds: number): string {
  return new Date(tsSeconds * 1000).toISOString().slice(0, 10);
}

/** Apply a tick to a watchlist quote row (keeps prev_close-based change). */
export function applyTickToWatchQuote(row: WatchQuote, tick: LiveTick): WatchQuote {
  const price = finitePositive(tick.price);
  if (!price) return row;
  const prev = finitePositive(row.prev_close);
  const change = prev ? price - prev : row.change;
  const changePct = prev ? (price / prev - 1) * 100 : (tick.change_pct ?? row.change_pct);
  return {
    ...row,
    price,
    change,
    change_pct: changePct,
    source: tick.source || row.source,
    live: true,
    live_tick: true,
    tick_source: tick.source || row.tick_source || row.source,
    tick_at: tick.ts,
    tick_age_seconds: 0,
    updated_at: tick.ts,
    volume: tick.volume != null && Number.isFinite(tick.volume) ? tick.volume : row.volume,
    delayed: false,
  };
}

/** Apply a tick to the current chart payload (quote, legend and forming bar). */
export function applyTickToPayload(payload: ChartOhlcv, tick: LiveTick): ChartOhlcv {
  const price = finitePositive(tick.price);
  if (!price || tick.symbol !== payload.symbol) return payload;
  const quote: ChartQuoteSummary = payload.quote;
  const prev = finitePositive(quote.prev_close);
  const change = prev ? price - prev : (tick.open != null && tick.open > 0 ? price - tick.open : quote.change);
  const changePct = prev
    ? (price / prev - 1) * 100
    : tick.change_pct != null && Number.isFinite(tick.change_pct)
      ? tick.change_pct
      : quote.change_pct;
  const dayHigh = Math.max(
    finitePositive(quote.high) ?? price,
    finitePositive(tick.high) ?? price,
    price,
  );
  const dayLow = Math.min(
    finitePositive(quote.low) ?? price,
    finitePositive(tick.low) ?? price,
    price,
  );
  const nextQuote: ChartQuoteSummary = {
    ...quote,
    price,
    change,
    change_pct: changePct,
    high: dayHigh,
    low: dayLow,
    volume: tick.volume != null && Number.isFinite(tick.volume) ? tick.volume : quote.volume,
    updated_at: tick.ts,
    source: tick.source || quote.source,
    live_tick: true,
    tick_source: tick.source || quote.tick_source,
    tick_at: tick.ts,
    tick_age_seconds: 0,
  };

  const bars = payload.bars;
  let nextBars = bars;
  const barSeconds = INTERVAL_SECONDS[payload.interval] ?? 60;
  if (bars.length > 0) {
    const last = bars[bars.length - 1];
    if (typeof last.time === 'number') {
      if (tick.ts >= last.time && tick.ts < last.time + barSeconds) {
        // Still forming the same bar: update close/high/low only.
        nextBars = [
          ...bars.slice(0, -1),
          {
            ...last,
            high: Math.max(last.high, price),
            low: Math.min(last.low, price),
            close: price,
          },
        ];
      } else if (
        (payload.asset_class === 'crypto' || payload.asset_class === 'forex') &&
        tick.ts >= last.time + barSeconds
      ) {
        // 24/7 markets: open the next bucket immediately; the next REST poll
        // reconciles the authoritative volume/OHLC.
        const steps = Math.floor((tick.ts - last.time) / barSeconds);
        const nextTime = last.time + steps * barSeconds;
        nextBars = [
          ...bars,
          {
            time: nextTime,
            open: price,
            high: price,
            low: price,
            close: price,
            volume: 0,
          },
        ];
      }
      // Other instruments (session gaps, closed markets): let the REST poll
      // append the correctly session-anchored bar.
    } else if (typeof last.time === 'string') {
      // Daily/weekly bars use date keys; only touch today's bar.
      const prefix = last.time.length >= 10 ? last.time.slice(0, 10) : last.time;
      if (prefix === dayKey(tick.ts)) {
        nextBars = [
          ...bars.slice(0, -1),
          {
            ...last,
            high: Math.max(last.high, price),
            low: Math.min(last.low, price),
            close: price,
          },
        ];
      }
    }
  }

  return {
    ...payload,
    bars: nextBars,
    quote: nextQuote,
    live: true,
    delayed: false,
    live_tick: true,
    tick_source: tick.source || payload.tick_source,
    tick_at: tick.ts,
    tick_age_seconds: 0,
  };
}
