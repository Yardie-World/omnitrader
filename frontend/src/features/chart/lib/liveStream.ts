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

const ET_PARTS_FORMATTER = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  weekday: 'short',
  hourCycle: 'h23',
});

const ET_WEEKDAY: Record<string, number> = {
  Sun: 0,
  Mon: 1,
  Tue: 2,
  Wed: 3,
  Thu: 4,
  Fri: 5,
  Sat: 6,
};

function etParts(
  tsSeconds: number,
): { year: number; month: number; day: number; hour: number; minute: number; second: number; weekday: number } | null {
  if (!Number.isFinite(tsSeconds)) return null;
  const date = new Date(tsSeconds * 1000);
  if (Number.isNaN(date.getTime())) return null;
  const map: Record<string, string> = {};
  for (const part of ET_PARTS_FORMATTER.formatToParts(date)) {
    if (part.type !== 'literal') map[part.type] = part.value;
  }
  const parsed = {
    year: Number(map.year),
    month: Number(map.month),
    day: Number(map.day),
    hour: Number(map.hour),
    minute: Number(map.minute),
    second: Number(map.second),
    weekday: ET_WEEKDAY[map.weekday],
  };
  if (
    !Number.isFinite(parsed.year) ||
    !Number.isFinite(parsed.month) ||
    !Number.isFinite(parsed.day) ||
    !Number.isFinite(parsed.hour) ||
    !Number.isFinite(parsed.minute) ||
    !Number.isFinite(parsed.second) ||
    !Number.isFinite(parsed.weekday)
  ) {
    return null;
  }
  return parsed;
}

// FX / spot-gold full-day holidays (New Year's Day, Good Friday, Christmas
// Day) — mirrors backend live_feed.FX_HOLIDAYS. No spot-gold session exists
// on these dates, so ticks on a holiday or its eve evening are ignored.
const FX_HOLIDAYS = new Set<string>([
  '2024-01-01', '2024-03-29', '2024-12-25',
  '2025-01-01', '2025-04-18', '2025-12-25',
  '2026-01-01', '2026-04-03', '2026-12-25',
  '2027-01-01', '2027-03-26', '2027-12-25',
  '2028-01-01', '2028-04-14', '2028-12-25',
]);

/**
 * Spot-gold (XAUUSD) session key for a unix timestamp, or null while closed.
 *
 * Trading days follow the 17:00-17:00 ET session: trading day D opens at
 * 18:00 ET on D-1 (after the 17:00-18:00 ET maintenance break) and runs to
 * 17:00 ET on D. The market is closed on weekends and FX full-day holidays
 * (New Year's Day, Good Friday, Christmas Day), so no session opens on a
 * holiday eve. The key is the evening date D-1, matching the backend daily
 * spot-gold bars (and TradingView's 17:00 ET daily bar timestamp).
 */
export function spotGoldSessionKey(tsSeconds: number): string | null {
  const parts = etParts(tsSeconds);
  if (!parts) return null;
  const secs = parts.hour * 3600 + parts.minute * 60 + parts.second;
  if (secs >= 17 * 3600 && secs < 18 * 3600) return null; // maintenance break
  const wallMs = Date.UTC(
    parts.year,
    parts.month - 1,
    parts.day,
    parts.hour,
    parts.minute,
    parts.second,
  );
  const tradingDayMs = wallMs + 6 * 3600 * 1000;
  const tradingDay = new Date(tradingDayMs);
  const weekday = tradingDay.getUTCDay();
  if (weekday === 0 || weekday === 6) return null;
  const tradingDayKey = tradingDay.toISOString().slice(0, 10);
  if (FX_HOLIDAYS.has(tradingDayKey)) return null;
  return new Date(tradingDayMs - 24 * 3600 * 1000).toISOString().slice(0, 10);
}

function isSpotGold(symbol: unknown, assetClass: unknown): boolean {
  return (
    String(assetClass || '').toLowerCase() === 'forex' &&
    String(symbol || '').replace(/[\/-]/g, '').toUpperCase() === 'XAUUSD'
  );
}

/** Apply a tick to a watchlist quote row (keeps prev_close-based change). */
export function applyTickToWatchQuote(row: WatchQuote, tick: LiveTick): WatchQuote {
  const price = finitePositive(tick.price);
  if (!price) return row;
  if (isSpotGold(row.symbol, row.asset_class)) {
    const tickKey = spotGoldSessionKey(tick.ts);
    if (!tickKey) return row; // closed/break tick: leave the row untouched
    const rowKey = typeof row.session_date === 'string' ? row.session_date.trim().slice(0, 10) : '';
    if (rowKey && tickKey < rowKey) return row; // older session tick
    const rollover = !!rowKey && tickKey > rowKey;
    const prev = rollover ? finitePositive(row.price) : finitePositive(row.prev_close);
    const change = prev ? price - prev : row.change;
    const changePct = prev ? (price / prev - 1) * 100 : (tick.change_pct ?? row.change_pct);
    const tickVol =
      tick.volume != null && Number.isFinite(tick.volume) && tick.volume >= 0 ? tick.volume : null;
    const oldSpark = Array.isArray(row.spark) ? row.spark : [];
    const spark = rollover
      ? [...oldSpark, price].slice(-22)
      : oldSpark.length > 0
        ? [...oldSpark.slice(0, -1), price]
        : [price];
    return {
      ...row,
      price,
      change,
      change_pct: changePct,
      prev_close: prev ?? row.prev_close,
      session_date: tickKey,
      spark,
      source: tick.source || row.source,
      live: true,
      live_tick: true,
      tick_source: tick.source || row.tick_source || row.source,
      tick_at: tick.ts,
      tick_age_seconds: 0,
      updated_at: tick.ts,
      volume: tickVol ?? (rollover ? 0 : row.volume),
      delayed: false,
      market_closed: false,
    };
  }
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
  const bars = payload.bars;
  const spotGold = isSpotGold(payload.symbol, payload.asset_class);
  const spotGoldKey = spotGold ? spotGoldSessionKey(tick.ts) : null;
  // Closed/break/holiday spot-gold tick: never mark a closed chart live or
  // update an intraday bar/quote from an off-session indicator print.
  if (spotGold && !spotGoldKey) return payload;

  if (payload.interval === '1d' && spotGold && bars.length > 0) {
    const last = bars[bars.length - 1];
    if (typeof last.time === 'string') {
      // Spot-gold daily bars are 18:00 ET sessions keyed by session-open date.
      const tickKey = spotGoldKey;
      if (!tickKey) return payload;
      const lastKey = last.time.trim().slice(0, 10);
      if (tickKey < lastKey) return payload; // older session tick
      const tickHigh = finitePositive(tick.high);
      const tickLow = finitePositive(tick.low);
      const tickVol =
        tick.volume != null && Number.isFinite(tick.volume) && tick.volume >= 0 ? tick.volume : null;
      let nextBars = bars;
      let nextQuote: ChartQuoteSummary;
      if (tickKey === lastKey) {
        const high = Math.max(last.high, price, tickHigh ?? price);
        const low = Math.min(last.low, price, tickLow ?? price);
        nextBars = [...bars.slice(0, -1), { ...last, high, low, close: price }];
        const priorClose =
          finitePositive(quote.prev_close) ??
          (bars.length > 1 ? finitePositive(bars[bars.length - 2].close) : null) ??
          finitePositive(last.open);
        const change = priorClose ? price - priorClose : quote.change;
        const changePct = priorClose ? (price / priorClose - 1) * 100 : quote.change_pct;
        nextQuote = {
          ...quote,
          price,
          change,
          change_pct: changePct,
          prev_close: priorClose ?? quote.prev_close,
          open: finitePositive(quote.open) ?? last.open,
          high,
          low,
          volume: tickVol ?? quote.volume,
          updated_at: tick.ts,
          source: tick.source || quote.source,
          live_tick: true,
          tick_source: tick.source || quote.tick_source,
          tick_at: tick.ts,
          tick_age_seconds: 0,
        };
      } else {
        // New session: open at the prior session close, reset the daily change
        // against that close, and start volume from the tick's volume.
        const open = last.close;
        const high = Math.max(open, price, tickHigh ?? price);
        const low = Math.min(open, price, tickLow ?? price);
        const vol = tickVol ?? 0;
        nextBars = [...bars, { time: tickKey, open, high, low, close: price, volume: vol }];
        nextQuote = {
          ...quote,
          price,
          change: price - open,
          change_pct: open ? (price / open - 1) * 100 : 0,
          prev_close: open,
          open,
          high,
          low,
          volume: vol,
          updated_at: tick.ts,
          source: tick.source || quote.source,
          live_tick: true,
          tick_source: tick.source || quote.tick_source,
          tick_at: tick.ts,
          tick_age_seconds: 0,
        };
      }
      return {
        ...payload,
        bars: nextBars,
        quote: nextQuote,
        live: true,
        delayed: false,
        market_closed: false,
        live_tick: true,
        tick_source: tick.source || payload.tick_source,
        tick_at: tick.ts,
        tick_age_seconds: 0,
      };
    }
  }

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
