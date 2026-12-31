// Client-side technical indicator math for the chart workspace.
// Every function is pure and returns arrays aligned 1:1 with the input bars
// (null while warming up / undefined values), so results can be unit tested
// and rendered directly on the chart.

import type { BarTime, ChartBar, ChartInterval, IndicatorInstance } from '../types';
import { isIntradayInterval, timeToMs } from './format';

export type Series = (number | null)[];
export type Signal = 'buy' | 'sell' | 'neutral';

export const UP = '#26a69a';
export const DOWN = '#ef5350';
export const UP_SOFT = 'rgba(38, 166, 154, 0.55)';
export const DOWN_SOFT = 'rgba(239, 83, 80, 0.55)';
export const NEUTRAL = '#8b95a7';

export function withAlpha(hex: string, alpha: number): string {
  const h = (hex || '').replace('#', '');
  const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  if (full.length !== 6 || /[^0-9a-fA-F]/.test(full)) return hex;
  const num = parseInt(full, 16);
  const r = (num >> 16) & 255;
  const g = (num >> 8) & 255;
  const b = num & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// --------------------------------------------------------------------------- //
// Core moving averages / smoothing
// --------------------------------------------------------------------------- //
export function sma(values: number[], period: number): Series {
  return smaNullable(values, period);
}

export function smaNullable(values: Series, period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0) return out;
  let sum = 0;
  let run = 0;
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (v == null || !Number.isFinite(v)) {
      sum = 0;
      run = 0;
      continue;
    }
    sum += v;
    run++;
    if (run > period) {
      sum -= values[i - period] as number;
      run = period;
    }
    if (run === period) out[i] = sum / period;
  }
  return out;
}

export function emaNullable(values: Series, period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0) return out;
  const k = 2 / (period + 1);
  let prev: number | null = null;
  let seedSum = 0;
  let seedCount = 0;
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (v == null || !Number.isFinite(v)) continue;
    if (prev == null) {
      seedSum += v;
      seedCount++;
      if (seedCount === period) {
        prev = seedSum / period;
        out[i] = prev;
      }
    } else {
      prev = v * k + prev * (1 - k);
      out[i] = prev;
    }
  }
  return out;
}

export function ema(values: number[], period: number): Series {
  return emaNullable(values, period);
}

/** Wilder's smoothing (RMA): first value is the SMA of the first `period` values. */
export function rmaNullable(values: Series, period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0) return out;
  let first = -1;
  for (let i = 0; i < n; i++) {
    if (values[i] != null && Number.isFinite(values[i] as number)) {
      first = i;
      break;
    }
  }
  if (first < 0 || first + period > n) return out;
  let sum = 0;
  for (let i = first; i < first + period; i++) sum += values[i] as number;
  let prev = sum / period;
  out[first + period - 1] = prev;
  for (let i = first + period; i < n; i++) {
    const v = values[i];
    prev = (prev * (period - 1) + (v == null ? prev : v)) / period;
    out[i] = prev;
  }
  return out;
}

export function wma(values: number[], period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0) return out;
  const denom = (period * (period + 1)) / 2;
  for (let i = period - 1; i < n; i++) {
    let sum = 0;
    for (let j = 0; j < period; j++) sum += values[i - period + 1 + j] * (j + 1);
    out[i] = sum / denom;
  }
  return out;
}

export function hma(values: number[], period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period < 2) return out;
  const half = Math.max(1, Math.floor(period / 2));
  const root = Math.max(1, Math.round(Math.sqrt(period)));
  const w1 = wma(values, half);
  const w2 = wma(values, period);
  const diff: Series = new Array(n).fill(null);
  let first = -1;
  for (let i = 0; i < n; i++) {
    if (w1[i] != null && w2[i] != null) {
      diff[i] = 2 * (w1[i] as number) - (w2[i] as number);
      if (first < 0) first = i;
    }
  }
  if (first < 0) return out;
  const sub: number[] = [];
  for (let i = first; i < n; i++) sub.push(diff[i] as number);
  const smoothed = wma(sub, root);
  for (let j = 0; j < smoothed.length; j++) {
    if (smoothed[j] != null) out[first + j] = smoothed[j];
  }
  return out;
}

export function stdev(values: number[], period: number): Series {
  const n = values.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0) return out;
  for (let i = period - 1; i < n; i++) {
    let mean = 0;
    for (let j = i - period + 1; j <= i; j++) mean += values[j];
    mean /= period;
    let variance = 0;
    for (let j = i - period + 1; j <= i; j++) {
      const d = values[j] - mean;
      variance += d * d;
    }
    out[i] = Math.sqrt(variance / period);
  }
  return out;
}

// --------------------------------------------------------------------------- //
// Momentum oscillators
// --------------------------------------------------------------------------- //
export function rsi(closes: number[], period = 14): Series {
  const n = closes.length;
  const out: Series = new Array(n).fill(null);
  if (period <= 0 || n <= period) return out;
  let gain = 0;
  let loss = 0;
  for (let i = 1; i <= period; i++) {
    const d = closes[i] - closes[i - 1];
    if (d >= 0) gain += d;
    else loss -= d;
  }
  let avgGain = gain / period;
  let avgLoss = loss / period;
  const value = () => {
    if (avgLoss === 0) return avgGain === 0 ? 50 : 100;
    if (avgGain === 0) return 0;
    return 100 - 100 / (1 + avgGain / avgLoss);
  };
  out[period] = value();
  for (let i = period + 1; i < n; i++) {
    const d = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(d, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = value();
  }
  return out;
}

export function trueRange(bars: ChartBar[]): number[] {
  const out: number[] = [];
  for (let i = 0; i < bars.length; i++) {
    const b = bars[i];
    if (i === 0) {
      out.push(b.high - b.low);
      continue;
    }
    const pc = bars[i - 1].close;
    out.push(Math.max(b.high - b.low, Math.abs(b.high - pc), Math.abs(b.low - pc)));
  }
  return out;
}

export function atr(bars: ChartBar[], period = 14): Series {
  return rmaNullable(trueRange(bars), period);
}

export function adx(bars: ChartBar[], diLength = 14, adxSmoothing = 14): { adx: Series; plusDi: Series; minusDi: Series } {
  const n = bars.length;
  const plusDm: number[] = new Array(n).fill(0);
  const minusDm: number[] = new Array(n).fill(0);
  for (let i = 1; i < n; i++) {
    const up = bars[i].high - bars[i - 1].high;
    const down = bars[i - 1].low - bars[i].low;
    plusDm[i] = up > down && up > 0 ? up : 0;
    minusDm[i] = down > up && down > 0 ? down : 0;
  }
  const trS = rmaNullable(trueRange(bars), diLength);
  const pS = rmaNullable(plusDm, diLength);
  const mS = rmaNullable(minusDm, diLength);
  const plusDi: Series = new Array(n).fill(null);
  const minusDi: Series = new Array(n).fill(null);
  const dx: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    const tr = trS[i];
    if (tr == null || tr <= 0 || pS[i] == null || mS[i] == null) continue;
    const p = (100 * (pS[i] as number)) / tr;
    const m = (100 * (mS[i] as number)) / tr;
    plusDi[i] = p;
    minusDi[i] = m;
    dx[i] = p + m === 0 ? 0 : (100 * Math.abs(p - m)) / (p + m);
  }
  return { adx: rmaNullable(dx, adxSmoothing), plusDi, minusDi };
}

export function macd(closes: number[], fast = 12, slow = 26, signalPeriod = 9): { macd: Series; signal: Series; hist: Series } {
  const n = closes.length;
  const fastE = ema(closes, fast);
  const slowE = ema(closes, slow);
  const line: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (fastE[i] != null && slowE[i] != null) line[i] = (fastE[i] as number) - (slowE[i] as number);
  }
  const signal = emaNullable(line, signalPeriod);
  const hist: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (line[i] != null && signal[i] != null) hist[i] = (line[i] as number) - (signal[i] as number);
  }
  return { macd: line, signal, hist };
}

export function bollinger(closes: number[], period = 20, mult = 2): { upper: Series; middle: Series; lower: Series } {
  const middle = sma(closes, period);
  const sd = stdev(closes, period);
  const n = closes.length;
  const upper: Series = new Array(n).fill(null);
  const lower: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (middle[i] != null && sd[i] != null) {
      upper[i] = (middle[i] as number) + mult * (sd[i] as number);
      lower[i] = (middle[i] as number) - mult * (sd[i] as number);
    }
  }
  return { upper, middle, lower };
}

export function stochastic(bars: ChartBar[], kPeriod = 14, dPeriod = 3, smooth = 3): { k: Series; d: Series } {
  const n = bars.length;
  const raw: Series = new Array(n).fill(null);
  for (let i = kPeriod - 1; i < n; i++) {
    let hh = -Infinity;
    let ll = Infinity;
    for (let j = i - kPeriod + 1; j <= i; j++) {
      if (bars[j].high > hh) hh = bars[j].high;
      if (bars[j].low < ll) ll = bars[j].low;
    }
    raw[i] = hh === ll ? 50 : ((bars[i].close - ll) / (hh - ll)) * 100;
  }
  const k = smaNullable(raw, smooth);
  const d = smaNullable(k, dPeriod);
  return { k, d };
}

export function stochRsi(closes: number[], rsiPeriod = 14, stochPeriod = 14, kSmooth = 3, dSmooth = 3): { k: Series; d: Series } {
  const n = closes.length;
  const r = rsi(closes, rsiPeriod);
  const raw: Series = new Array(n).fill(null);
  for (let i = rsiPeriod + stochPeriod - 1; i < n; i++) {
    let lo = Infinity;
    let hi = -Infinity;
    let ok = true;
    for (let j = i - stochPeriod + 1; j <= i; j++) {
      const v = r[j];
      if (v == null) {
        ok = false;
        break;
      }
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
    if (ok) raw[i] = hi === lo ? 50 : (((r[i] as number) - lo) / (hi - lo)) * 100;
  }
  const k = smaNullable(raw, kSmooth);
  const d = smaNullable(k, dSmooth);
  return { k, d };
}

export function kdj(bars: ChartBar[], period = 9, kSmooth = 3, dSmooth = 3): { k: Series; d: Series; j: Series } {
  const n = bars.length;
  const rsv: Series = new Array(n).fill(null);
  for (let i = period - 1; i < n; i++) {
    let hh = -Infinity;
    let ll = Infinity;
    for (let j = i - period + 1; j <= i; j++) {
      if (bars[j].high > hh) hh = bars[j].high;
      if (bars[j].low < ll) ll = bars[j].low;
    }
    rsv[i] = hh === ll ? 50 : ((bars[i].close - ll) / (hh - ll)) * 100;
  }
  const k = smaNullable(rsv, kSmooth);
  const d = smaNullable(k, dSmooth);
  const j: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (k[i] != null && d[i] != null) j[i] = 3 * (k[i] as number) - 2 * (d[i] as number);
  }
  return { k, d, j };
}

export function cci(bars: ChartBar[], period = 20): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  const tp = bars.map((b) => (b.high + b.low + b.close) / 3);
  const ma = sma(tp, period);
  for (let i = period - 1; i < n; i++) {
    const mean = ma[i];
    if (mean == null) continue;
    let dev = 0;
    for (let j = i - period + 1; j <= i; j++) dev += Math.abs(tp[j] - mean);
    dev /= period;
    out[i] = dev === 0 ? 0 : (tp[i] - mean) / (0.015 * dev);
  }
  return out;
}

export function williamsR(bars: ChartBar[], period = 14): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  for (let i = period - 1; i < n; i++) {
    let hh = -Infinity;
    let ll = Infinity;
    for (let j = i - period + 1; j <= i; j++) {
      if (bars[j].high > hh) hh = bars[j].high;
      if (bars[j].low < ll) ll = bars[j].low;
    }
    out[i] = hh === ll ? -50 : ((hh - bars[i].close) / (hh - ll)) * -100;
  }
  return out;
}

export function mfi(bars: ChartBar[], period = 14): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  if (n <= period) return out;
  const tp = bars.map((b) => (b.high + b.low + b.close) / 3);
  const pos: number[] = new Array(n).fill(0);
  const neg: number[] = new Array(n).fill(0);
  for (let i = 1; i < n; i++) {
    const flow = tp[i] * (bars[i].volume || 0);
    if (tp[i] > tp[i - 1]) pos[i] = flow;
    else if (tp[i] < tp[i - 1]) neg[i] = flow;
  }
  let sumP = 0;
  let sumN = 0;
  for (let i = 1; i < n; i++) {
    sumP += pos[i];
    sumN += neg[i];
    if (i > period) {
      sumP -= pos[i - period];
      sumN -= neg[i - period];
    }
    if (i >= period) {
      if (sumN === 0) out[i] = sumP === 0 ? 50 : 100;
      else out[i] = 100 - 100 / (1 + sumP / sumN);
    }
  }
  return out;
}

export function roc(closes: number[], period = 12): Series {
  const n = closes.length;
  const out: Series = new Array(n).fill(null);
  for (let i = period; i < n; i++) {
    const base = closes[i - period];
    if (base !== 0) out[i] = ((closes[i] - base) / base) * 100;
  }
  return out;
}

export function momentum(closes: number[], period = 10): Series {
  const n = closes.length;
  const out: Series = new Array(n).fill(null);
  for (let i = period; i < n; i++) out[i] = closes[i] - closes[i - period];
  return out;
}

export function obv(bars: ChartBar[]): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  let acc = 0;
  for (let i = 0; i < n; i++) {
    if (i > 0) {
      if (bars[i].close > bars[i - 1].close) acc += bars[i].volume || 0;
      else if (bars[i].close < bars[i - 1].close) acc -= bars[i].volume || 0;
    }
    out[i] = acc;
  }
  return out;
}

export function awesomeOscillator(bars: ChartBar[], fast = 5, slow = 34): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  const hl2 = bars.map((b) => (b.high + b.low) / 2);
  const f = sma(hl2, fast);
  const s = sma(hl2, slow);
  for (let i = 0; i < n; i++) {
    if (f[i] != null && s[i] != null) out[i] = (f[i] as number) - (s[i] as number);
  }
  return out;
}

// --------------------------------------------------------------------------- //
// Overlays
// --------------------------------------------------------------------------- //
export function vwap(bars: ChartBar[], interval: ChartInterval): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  const tp = (b: ChartBar) => (b.high + b.low + b.close) / 3;
  if (isIntradayInterval(interval)) {
    let day = '';
    let pv = 0;
    let vol = 0;
    for (let i = 0; i < n; i++) {
      const b = bars[i];
      const key = new Date(timeToMs(b.time)).toISOString().slice(0, 10);
      if (key !== day) {
        day = key;
        pv = 0;
        vol = 0;
      }
      const v = b.volume || 0;
      pv += tp(b) * v;
      vol += v;
      out[i] = vol > 0 ? pv / vol : tp(b);
    }
  } else {
    const period = 20;
    for (let i = 0; i < n; i++) {
      let pv = 0;
      let vol = 0;
      for (let j = Math.max(0, i - period + 1); j <= i; j++) {
        const v = bars[j].volume || 0;
        pv += tp(bars[j]) * v;
        vol += v;
      }
      out[i] = vol > 0 ? pv / vol : tp(bars[i]);
    }
  }
  return out;
}

export function superTrend(bars: ChartBar[], period = 10, mult = 3): { line: Series; dir: Series } {
  const n = bars.length;
  const atrS = atr(bars, period);
  const line: Series = new Array(n).fill(null);
  const dirS: Series = new Array(n).fill(null);
  let fu = 0;
  let fl = 0;
  let dir = 1;
  let started = false;
  for (let i = 0; i < n; i++) {
    const a = atrS[i];
    if (a == null) continue;
    const hl2 = (bars[i].high + bars[i].low) / 2;
    const upper = hl2 + mult * a;
    const lower = hl2 - mult * a;
    if (!started) {
      fu = upper;
      fl = lower;
      dir = bars[i].close >= hl2 ? 1 : -1;
      started = true;
    } else {
      const prevClose = bars[i - 1].close;
      fu = upper < fu || prevClose > fu ? upper : fu;
      fl = lower > fl || prevClose < fl ? lower : fl;
      if (dir === 1) dir = bars[i].close < fl ? -1 : 1;
      else dir = bars[i].close > fu ? 1 : -1;
    }
    dirS[i] = dir;
    line[i] = dir === 1 ? fl : fu;
  }
  return { line, dir: dirS };
}

export function psar(bars: ChartBar[], step = 0.02, maxStep = 0.2): Series {
  const n = bars.length;
  const out: Series = new Array(n).fill(null);
  if (n < 2) return out;
  let up = bars[1].close >= bars[0].close;
  let af = step;
  let ep = up ? Math.max(bars[0].high, bars[1].high) : Math.min(bars[0].low, bars[1].low);
  let sar = up ? Math.min(bars[0].low, bars[1].low) : Math.max(bars[0].high, bars[1].high);
  out[0] = sar;
  for (let i = 1; i < n; i++) {
    const b = bars[i];
    const prev = bars[i - 1];
    const prev2 = i >= 2 ? bars[i - 2] : prev;
    let next = sar + af * (ep - sar);
    if (up) {
      next = Math.min(next, prev.low, prev2.low);
      if (b.low < next) {
        up = false;
        next = ep;
        ep = b.low;
        af = step;
      } else if (b.high > ep) {
        ep = b.high;
        af = Math.min(maxStep, af + step);
      }
    } else {
      next = Math.max(next, prev.high, prev2.high);
      if (b.high > next) {
        up = true;
        next = ep;
        ep = b.high;
        af = step;
      } else if (b.low < ep) {
        ep = b.low;
        af = Math.min(maxStep, af + step);
      }
    }
    sar = next;
    out[i] = sar;
  }
  return out;
}

export function donchian(bars: ChartBar[], period = 20): { upper: Series; middle: Series; lower: Series } {
  const n = bars.length;
  const upper: Series = new Array(n).fill(null);
  const lower: Series = new Array(n).fill(null);
  const middle: Series = new Array(n).fill(null);
  for (let i = period - 1; i < n; i++) {
    let hh = -Infinity;
    let ll = Infinity;
    for (let j = i - period + 1; j <= i; j++) {
      if (bars[j].high > hh) hh = bars[j].high;
      if (bars[j].low < ll) ll = bars[j].low;
    }
    upper[i] = hh;
    lower[i] = ll;
    middle[i] = (hh + ll) / 2;
  }
  return { upper, middle, lower };
}

export function keltner(bars: ChartBar[], period = 20, atrPeriod = 10, mult = 2): { upper: Series; middle: Series; lower: Series } {
  const n = bars.length;
  const closes = bars.map((b) => b.close);
  const mid = ema(closes, period);
  const a = atr(bars, atrPeriod);
  const upper: Series = new Array(n).fill(null);
  const lower: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    if (mid[i] != null && a[i] != null) {
      upper[i] = (mid[i] as number) + mult * (a[i] as number);
      lower[i] = (mid[i] as number) - mult * (a[i] as number);
    }
  }
  return { upper, middle: mid, lower };
}

export function shiftBarTime(t: BarTime, interval: ChartInterval, steps: number): BarTime {
  if (typeof t === 'number') {
    const secs = { '1m': 60, '5m': 300, '15m': 900, '30m': 1800, '45m': 2700, '1h': 3600, '4h': 14400, '1d': 86400, '1w': 604800, '1M': 2592000 }[interval];
    return t + secs * steps;
  }
  const [y, m, d] = t.split('-').map(Number);
  const dt = new Date(Date.UTC(y || 1970, (m || 1) - 1, d || 1));
  if (interval === '1M') dt.setUTCMonth(dt.getUTCMonth() + steps);
  else if (interval === '1w') dt.setUTCDate(dt.getUTCDate() + steps * 7);
  else dt.setUTCDate(dt.getUTCDate() + steps);
  return dt.toISOString().slice(0, 10);
}

export function ichimoku(bars: ChartBar[], tenkanPeriod = 9, kijunPeriod = 26, senkouBPeriod = 52) {
  const n = bars.length;
  const mid = (period: number, i: number): number | null => {
    if (i < period - 1) return null;
    let hh = -Infinity;
    let ll = Infinity;
    for (let j = i - period + 1; j <= i; j++) {
      if (bars[j].high > hh) hh = bars[j].high;
      if (bars[j].low < ll) ll = bars[j].low;
    }
    return (hh + ll) / 2;
  };
  const tenkan: Series = new Array(n).fill(null);
  const kijun: Series = new Array(n).fill(null);
  const spanA: Series = new Array(n).fill(null);
  const spanB: Series = new Array(n).fill(null);
  const chikou: Series = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    tenkan[i] = mid(tenkanPeriod, i);
    kijun[i] = mid(kijunPeriod, i);
    spanB[i] = mid(senkouBPeriod, i);
    if (tenkan[i] != null && kijun[i] != null) spanA[i] = ((tenkan[i] as number) + (kijun[i] as number)) / 2;
    if (i >= kijunPeriod) chikou[i - kijunPeriod] = bars[i].close;
  }
  return { tenkan, kijun, spanA, spanB, chikou };
}

export interface PivotResult {
  p: Series;
  r1: Series;
  r2: Series;
  r3: Series;
  s1: Series;
  s2: Series;
  s3: Series;
}

export function pivotKey(t: BarTime, interval: ChartInterval): string {
  const d = new Date(timeToMs(t));
  const y = d.getUTCFullYear();
  if (interval === '1M') return `${y}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
  if (interval === '1w') {
    const day = d.getUTCDay();
    const monday = new Date(Date.UTC(y, d.getUTCMonth(), d.getUTCDate() - day + (day === 0 ? -6 : 1)));
    return monday.toISOString().slice(0, 10);
  }
  return d.toISOString().slice(0, 10);
}

/** Classic floor-trader pivots computed from the *previous* period's H/L/C. */
export function pivotLevels(bars: ChartBar[], interval: ChartInterval): PivotResult {
  const n = bars.length;
  const mk = (): Series => new Array(n).fill(null);
  const res: PivotResult = { p: mk(), r1: mk(), r2: mk(), r3: mk(), s1: mk(), s2: mk(), s3: mk() };
  const groups: { key: string; h: number; l: number; c: number; start: number; end: number }[] = [];
  for (let i = 0; i < n; i++) {
    const key = pivotKey(bars[i].time, interval);
    const last = groups[groups.length - 1];
    if (!last || last.key !== key) {
      groups.push({ key, h: bars[i].high, l: bars[i].low, c: bars[i].close, start: i, end: i });
    } else {
      last.h = Math.max(last.h, bars[i].high);
      last.l = Math.min(last.l, bars[i].low);
      last.c = bars[i].close;
      last.end = i;
    }
  }
  for (let g = 1; g < groups.length; g++) {
    const prev = groups[g - 1];
    const p = (prev.h + prev.l + prev.c) / 3;
    const r1 = 2 * p - prev.l;
    const s1 = 2 * p - prev.h;
    const r2 = p + (prev.h - prev.l);
    const s2 = p - (prev.h - prev.l);
    const r3 = prev.h + 2 * (p - prev.l);
    const s3 = prev.l - 2 * (prev.h - p);
    for (let i = groups[g].start; i <= groups[g].end; i++) {
      res.p[i] = p;
      res.r1[i] = r1;
      res.s1[i] = s1;
      res.r2[i] = r2;
      res.s2[i] = s2;
      res.r3[i] = r3;
      res.s3[i] = s3;
    }
  }
  return res;
}

// --------------------------------------------------------------------------- //
// Indicator registry / compute layer
// --------------------------------------------------------------------------- //
export type PlotType = 'line' | 'histogram' | 'dots';

export interface IndicatorPlot {
  key: string;
  title: string;
  type: PlotType;
  data: { time: BarTime; value: number; color?: string }[];
  color: string;
  pane: 'main' | 'sub';
  lineType?: 'simple' | 'steps';
  lineWidth?: 1 | 2 | 3;
  priceFormat?: 'price' | 'volume' | 'plain';
  lastValueVisible?: boolean;
  priceLineVisible?: boolean;
  base?: number;
  /** Title shown at the top-left of a sub pane (first plot only). */
  paneTitle?: string;
  /** Attach the indicator's reference levels to this plot's series. */
  levels?: { price: number; color: string; title?: string }[];
}

export interface LegendValue {
  label: string;
  value: string;
  color?: string;
}

export interface IndicatorComputeResult {
  plots: IndicatorPlot[];
  values: LegendValue[];
  signal?: Signal;
  signalGroup?: 'ma' | 'oscillator';
}

export interface ParamDef {
  key: string;
  label: string;
  def: number;
  min: number;
  max: number;
  step: number;
}

export type IndicatorCategory = 'Trend' | 'Momentum' | 'Volatility' | 'Volume';

export interface IndicatorContext {
  bars: ChartBar[];
  times: BarTime[];
  closes: number[];
  interval: ChartInterval;
  precision: number;
  params: Record<string, number>;
  color: string;
}

export interface IndicatorDef {
  id: string;
  name: string;
  category: IndicatorCategory;
  pane: 'main' | 'sub';
  description: string;
  params: ParamDef[];
  label: (p: Record<string, number>) => string;
  compute: (ctx: IndicatorContext) => IndicatorComputeResult;
}

export interface ComputedIndicator extends IndicatorComputeResult {
  id: string;
  defId: string;
  defName: string;
  pane: 'main' | 'sub';
  label: string;
}

// Mid-tone hues chosen to stay legible on both the dark and light chart canvases.
export const INDICATOR_PALETTE = [
  '#2962ff', '#d97706', '#9333ea', '#0d9488', '#dc2626',
  '#0891b2', '#db2777', '#65a30d', '#ea580c', '#4f46e5',
];

const lineData = (times: BarTime[], values: Series) => {
  const out: { time: BarTime; value: number }[] = [];
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (v != null && Number.isFinite(v)) out.push({ time: times[i], value: v });
  }
  return out;
};

const coloredData = (times: BarTime[], values: Series, colorAt: (i: number) => string) => {
  const out: { time: BarTime; value: number; color?: string }[] = [];
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (v != null && Number.isFinite(v)) out.push({ time: times[i], value: v, color: colorAt(i) });
  }
  return out;
};

const shiftedData = (times: BarTime[], values: Series, shift: number, interval: ChartInterval) => {
  const out: { time: BarTime; value: number }[] = [];
  for (let i = 0; i < times.length; i++) {
    const v = values[i];
    if (v != null && Number.isFinite(v)) out.push({ time: shiftBarTime(times[i], interval, shift), value: v });
  }
  out.sort((a, b) => timeToMs(a.time) - timeToMs(b.time));
  return out;
};

const lastOf = (values: Series): number | null => {
  for (let i = values.length - 1; i >= 0; i--) {
    const v = values[i];
    if (v != null && Number.isFinite(v)) return v;
  }
  return null;
};

const fmt = (v: number | null | undefined, digits = 2): string => (v == null || !Number.isFinite(v) ? '—' : v.toFixed(digits));
const compact = (v: number | null | undefined): string => {
  if (v == null || !Number.isFinite(v)) return '—';
  const abs = Math.abs(v);
  if (abs >= 1e12) return `${(v / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(v / 1e3).toFixed(2)}K`;
  return v.toFixed(2);
};

const trendSignal = (cond: boolean | null): Signal => (cond == null ? 'neutral' : cond ? 'buy' : 'sell');

const linePlot = (
  key: string, title: string, times: BarTime[], values: Series, color: string, pane: 'main' | 'sub',
  extra: Partial<IndicatorPlot> = {},
): IndicatorPlot => ({
  key, title, type: 'line', data: lineData(times, values), color, pane,
  lineWidth: 2, lastValueVisible: pane === 'main', priceLineVisible: false, ...extra,
});

export const INDICATOR_DEFS: IndicatorDef[] = [
  // ---------------------------- Moving averages ----------------------------
  {
    id: 'sma', name: 'SMA', category: 'Trend', pane: 'main',
    description: 'Simple Moving Average — arithmetic mean of the last N closes.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 1, max: 500, step: 1 }],
    label: (p) => `SMA ${p.length}`,
    compute: ({ times, closes, params, color, precision }) => {
      const s = sma(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('sma', 'SMA', times, s, color, 'main')],
        values: [{ label: `SMA ${params.length}`, value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : closes[closes.length - 1] > v),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'ema', name: 'EMA', category: 'Trend', pane: 'main',
    description: 'Exponential Moving Average — weights recent prices more heavily.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 1, max: 500, step: 1 }],
    label: (p) => `EMA ${p.length}`,
    compute: ({ times, closes, params, color, precision }) => {
      const s = ema(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('ema', 'EMA', times, s, color, 'main')],
        values: [{ label: `EMA ${params.length}`, value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : closes[closes.length - 1] > v),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'wma', name: 'WMA', category: 'Trend', pane: 'main',
    description: 'Weighted Moving Average — linearly weighted by recency.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 1, max: 500, step: 1 }],
    label: (p) => `WMA ${p.length}`,
    compute: ({ times, closes, params, color, precision }) => {
      const s = wma(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('wma', 'WMA', times, s, color, 'main')],
        values: [{ label: `WMA ${params.length}`, value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : closes[closes.length - 1] > v),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'hma', name: 'Hull MA', category: 'Trend', pane: 'main',
    description: 'Hull Moving Average — smoothed, low-lag trend line.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 2, max: 500, step: 1 }],
    label: (p) => `HMA ${p.length}`,
    compute: ({ times, closes, params, color, precision }) => {
      const s = hma(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('hma', 'HMA', times, s, color, 'main')],
        values: [{ label: `HMA ${params.length}`, value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : closes[closes.length - 1] > v),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'vwap', name: 'VWAP', category: 'Volume', pane: 'main',
    description: 'Volume Weighted Average Price (session-anchored intraday, rolling 20 bars on daily+).',
    params: [],
    label: () => 'VWAP',
    compute: ({ bars, times, closes, interval, color, precision }) => {
      const s = vwap(bars, interval);
      const v = lastOf(s);
      return {
        plots: [linePlot('vwap', 'VWAP', times, s, color, 'main')],
        values: [{ label: 'VWAP', value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : closes[closes.length - 1] > v),
        signalGroup: 'ma',
      };
    },
  },

  // ------------------------------ Volatility ------------------------------
  {
    id: 'bb', name: 'Bollinger Bands', category: 'Volatility', pane: 'main',
    description: 'Volatility envelope: SMA ± N standard deviations.',
    params: [
      { key: 'length', label: 'Length', def: 20, min: 2, max: 500, step: 1 },
      { key: 'mult', label: 'StdDev', def: 2, min: 0.1, max: 10, step: 0.1 },
    ],
    label: (p) => `BB ${p.length} ${p.mult}`,
    compute: ({ times, closes, params, color, precision }) => {
      const { upper, middle, lower } = bollinger(closes, params.length, params.mult);
      const u = lastOf(upper);
      const m = lastOf(middle);
      const l = lastOf(lower);
      const price = closes[closes.length - 1];
      let signal: Signal = 'neutral';
      if (u != null && l != null) {
        if (price > u) signal = 'sell';
        else if (price < l) signal = 'buy';
      }
      return {
        plots: [
          linePlot('middle', 'Basis', times, middle, color, 'main', { lineWidth: 2 }),
          linePlot('upper', 'Upper', times, upper, withAlpha(color, 0.75), 'main', { lineWidth: 1 }),
          linePlot('lower', 'Lower', times, lower, withAlpha(color, 0.75), 'main', { lineWidth: 1 }),
        ],
        values: [
          { label: 'BB Upper', value: fmt(u, precision), color: withAlpha(color, 0.75) },
          { label: 'Basis', value: fmt(m, precision), color },
          { label: 'Lower', value: fmt(l, precision), color: withAlpha(color, 0.75) },
        ],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'ichimoku', name: 'Ichimoku Cloud', category: 'Trend', pane: 'main',
    description: 'Tenkan, Kijun, leading Span A/B cloud and lagging span.',
    params: [
      { key: 'tenkan', label: 'Conversion', def: 9, min: 2, max: 200, step: 1 },
      { key: 'kijun', label: 'Base', def: 26, min: 2, max: 300, step: 1 },
      { key: 'senkouB', label: 'Lagging Span 2', def: 52, min: 2, max: 500, step: 1 },
    ],
    label: (p) => `Ichimoku ${p.tenkan} ${p.kijun} ${p.senkouB}`,
    compute: ({ bars, times, params, color, interval, precision }) => {
      const { tenkan, kijun, spanA, spanB, chikou } = ichimoku(bars, params.tenkan, params.kijun, params.senkouB);
      const tv = lastOf(tenkan);
      const kv = lastOf(kijun);
      return {
        plots: [
          linePlot('tenkan', 'Conversion', times, tenkan, color, 'main', { lineWidth: 1 }),
          linePlot('kijun', 'Base', times, kijun, '#ef5350', 'main', { lineWidth: 1 }),
          {
            key: 'spanA', title: 'Span A', type: 'line', data: shiftedData(times, spanA, params.kijun, interval),
            color: 'rgba(38, 166, 154, 0.75)', pane: 'main', lineWidth: 1, lastValueVisible: false, priceLineVisible: false,
          },
          {
            key: 'spanB', title: 'Span B', type: 'line', data: shiftedData(times, spanB, params.kijun, interval),
            color: 'rgba(239, 83, 80, 0.75)', pane: 'main', lineWidth: 1, lastValueVisible: false, priceLineVisible: false,
          },
          linePlot('chikou', 'Lagging', times, chikou, withAlpha(color, 0.55), 'main', { lineWidth: 1 }),
        ],
        values: [
          { label: 'Tenkan', value: fmt(tv, precision), color },
          { label: 'Kijun', value: fmt(kv, precision), color: '#ef5350' },
        ],
        signal: trendSignal(tv == null || kv == null ? null : tv > kv),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'supertrend', name: 'SuperTrend', category: 'Trend', pane: 'main',
    description: 'ATR trailing stop that flips between bullish and bearish regimes.',
    params: [
      { key: 'atrPeriod', label: 'ATR Length', def: 10, min: 1, max: 100, step: 1 },
      { key: 'factor', label: 'Factor', def: 3, min: 0.1, max: 20, step: 0.1 },
    ],
    label: (p) => `SuperTrend ${p.atrPeriod} ${p.factor}`,
    compute: ({ bars, times, params, color, precision }) => {
      const { line, dir } = superTrend(bars, params.atrPeriod, params.factor);
      const v = lastOf(line);
      const lastDir = lastOf(dir);
      let lastColor = color;
      const data = coloredData(times, line, (i) => {
        const d = dir[i];
        return d != null && d < 0 ? DOWN : UP;
      });
      if (data.length) lastColor = data[data.length - 1].color || color;
      const plot: IndicatorPlot = {
        key: 'st', title: 'SuperTrend', type: 'line', data, color, pane: 'main',
        lineWidth: 2, lastValueVisible: true, priceLineVisible: false,
      };
      return {
        plots: [plot],
        values: [{ label: `SuperTrend ${params.atrPeriod} ${params.factor}`, value: fmt(v, precision), color: lastColor }],
        signal: trendSignal(lastDir == null ? null : lastDir > 0),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'psar', name: 'Parabolic SAR', category: 'Trend', pane: 'main',
    description: 'Stop-and-reverse trailing dots that accelerate with the trend.',
    params: [
      { key: 'step', label: 'Step', def: 0.02, min: 0.001, max: 0.2, step: 0.01 },
      { key: 'maxStep', label: 'Max', def: 0.2, min: 0.01, max: 1, step: 0.01 },
    ],
    label: (p) => `PSAR ${p.step} ${p.maxStep}`,
    compute: ({ bars, times, closes, params, color, precision }) => {
      const s = psar(bars, params.step, params.maxStep);
      const v = lastOf(s);
      const price = closes[closes.length - 1];
      return {
        plots: [{
          key: 'psar', title: 'PSAR', type: 'dots', data: lineData(times, s), color, pane: 'main',
          lineWidth: 1, lastValueVisible: false, priceLineVisible: false,
        }],
        values: [{ label: `PSAR ${params.step} ${params.maxStep}`, value: fmt(v, precision), color }],
        signal: trendSignal(v == null ? null : price > v),
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'donchian', name: 'Donchian Channels', category: 'Volatility', pane: 'main',
    description: 'Highest high / lowest low channel over N bars with a midline.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 2, max: 500, step: 1 }],
    label: (p) => `Donchian ${p.length}`,
    compute: ({ bars, times, closes, params, color, precision }) => {
      const { upper, middle, lower } = donchian(bars, params.length);
      const u = lastOf(upper);
      const m = lastOf(middle);
      const l = lastOf(lower);
      const price = closes[closes.length - 1];
      let signal: Signal = 'neutral';
      if (u != null && l != null) {
        if (price >= u) signal = 'buy';
        else if (price <= l) signal = 'sell';
      }
      return {
        plots: [
          linePlot('upper', 'Upper', times, upper, color, 'main', { lineWidth: 1 }),
          linePlot('middle', 'Middle', times, middle, withAlpha(color, 0.6), 'main', { lineWidth: 1 }),
          linePlot('lower', 'Lower', times, lower, color, 'main', { lineWidth: 1 }),
        ],
        values: [
          { label: 'Upper', value: fmt(u, precision), color },
          { label: 'Middle', value: fmt(m, precision), color: withAlpha(color, 0.6) },
          { label: 'Lower', value: fmt(l, precision), color },
        ],
        signal,
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'keltner', name: 'Keltner Channels', category: 'Volatility', pane: 'main',
    description: 'EMA midline with ATR-based upper and lower bands.',
    params: [
      { key: 'length', label: 'Length', def: 20, min: 2, max: 500, step: 1 },
      { key: 'atrPeriod', label: 'ATR Length', def: 10, min: 1, max: 200, step: 1 },
      { key: 'mult', label: 'Multiplier', def: 2, min: 0.1, max: 10, step: 0.1 },
    ],
    label: (p) => `KC ${p.length} ${p.mult}`,
    compute: ({ bars, times, closes, params, color, precision }) => {
      const { upper, middle, lower } = keltner(bars, params.length, params.atrPeriod, params.mult);
      const u = lastOf(upper);
      const m = lastOf(middle);
      const l = lastOf(lower);
      const price = closes[closes.length - 1];
      let signal: Signal = 'neutral';
      if (u != null && l != null) {
        if (price > u) signal = 'buy';
        else if (price < l) signal = 'sell';
      }
      return {
        plots: [
          linePlot('upper', 'Upper', times, upper, withAlpha(color, 0.75), 'main', { lineWidth: 1 }),
          linePlot('middle', 'Basis', times, middle, color, 'main', { lineWidth: 2 }),
          linePlot('lower', 'Lower', times, lower, withAlpha(color, 0.75), 'main', { lineWidth: 1 }),
        ],
        values: [
          { label: 'KC Upper', value: fmt(u, precision), color: withAlpha(color, 0.75) },
          { label: 'Basis', value: fmt(m, precision), color },
          { label: 'Lower', value: fmt(l, precision), color: withAlpha(color, 0.75) },
        ],
        signal,
        signalGroup: 'ma',
      };
    },
  },
  {
    id: 'pivots', name: 'Pivot Points (Standard)', category: 'Trend', pane: 'main',
    description: 'Classic floor-trader pivots (P, R1-R3, S1-S3) from the previous session/week/month.',
    params: [],
    label: () => 'Pivots',
    compute: ({ bars, times, closes, interval, color, precision }) => {
      const pv = pivotLevels(bars, interval);
      const price = closes[closes.length - 1];
      const pV = lastOf(pv.p);
      const levels: { key: keyof PivotResult; title: string; color: string }[] = [
        { key: 'r3', title: 'R3', color: 'rgba(239, 83, 80, 0.55)' },
        { key: 'r2', title: 'R2', color: 'rgba(239, 83, 80, 0.75)' },
        { key: 'r1', title: 'R1', color: '#ef5350' },
        { key: 'p', title: 'P', color },
        { key: 's1', title: 'S1', color: '#26a69a' },
        { key: 's2', title: 'S2', color: 'rgba(38, 166, 154, 0.75)' },
        { key: 's3', title: 'S3', color: 'rgba(38, 166, 154, 0.55)' },
      ];
      return {
        plots: levels.map((lv) => linePlot(lv.key, lv.title, times, pv[lv.key], lv.color, 'main', {
          lineType: 'steps', lineWidth: 1, lastValueVisible: false,
        })),
        values: [
          { label: 'P', value: fmt(pV, precision), color },
          { label: 'R1', value: fmt(lastOf(pv.r1), precision), color: '#ef5350' },
          { label: 'S1', value: fmt(lastOf(pv.s1), precision), color: '#26a69a' },
        ],
        signal: trendSignal(pV == null ? null : price > pV),
        signalGroup: 'ma',
      };
    },
  },

  // ------------------------------ Oscillators -----------------------------
  {
    id: 'rsi', name: 'Relative Strength Index', category: 'Momentum', pane: 'sub',
    description: 'Momentum oscillator (0-100). Above 70 overbought, below 30 oversold.',
    params: [{ key: 'length', label: 'Length', def: 14, min: 2, max: 200, step: 1 }],
    label: (p) => `RSI ${p.length}`,
    compute: ({ times, closes, params, color }) => {
      const s = rsi(closes, params.length);
      const v = lastOf(s);
      let signal: Signal = 'neutral';
      if (v != null) {
        if (v < 30) signal = 'buy';
        else if (v > 70) signal = 'sell';
      }
      const levels = [
        { price: 70, color: 'rgba(239, 83, 80, 0.55)', title: '' },
        { price: 50, color: 'rgba(139, 149, 167, 0.35)', title: '' },
        { price: 30, color: 'rgba(38, 166, 154, 0.55)', title: '' },
      ];
      return {
        plots: [linePlot('rsi', 'RSI', times, s, color, 'sub', { paneTitle: `RSI ${params.length}`, levels })],
        values: [{ label: `RSI ${params.length}`, value: fmt(v, 2), color }],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'macd', name: 'MACD', category: 'Momentum', pane: 'sub',
    description: 'Moving Average Convergence Divergence with signal line and histogram.',
    params: [
      { key: 'fast', label: 'Fast', def: 12, min: 1, max: 100, step: 1 },
      { key: 'slow', label: 'Slow', def: 26, min: 2, max: 200, step: 1 },
      { key: 'signal', label: 'Signal', def: 9, min: 1, max: 100, step: 1 },
    ],
    label: (p) => `MACD ${p.fast} ${p.slow} ${p.signal}`,
    compute: ({ times, closes, params, color }) => {
      const fast = Math.max(1, Math.min(params.fast, params.slow - 1));
      const { macd: m, signal: sg, hist } = macd(closes, fast, params.slow, params.signal);
      const mv = lastOf(m);
      const sv = lastOf(sg);
      const hv = lastOf(hist);
      const histData = coloredData(times, hist, (i) => ((hist[i] as number) >= 0 ? UP_SOFT : DOWN_SOFT));
      return {
        plots: [
          {
            key: 'hist', title: 'Histogram', type: 'histogram', data: histData, color: UP_SOFT, pane: 'sub',
            base: 0, lastValueVisible: false, priceLineVisible: false, priceFormat: 'plain',
          },
          linePlot('macd', 'MACD', times, m, color, 'sub', { paneTitle: `MACD ${fast} ${params.slow} ${params.signal}`, lineWidth: 2, priceFormat: 'plain' }),
          linePlot('signal', 'Signal', times, sg, '#ffb74d', 'sub', { lineWidth: 1, priceFormat: 'plain' }),
        ],
        values: [
          { label: 'MACD', value: fmt(mv, 4), color },
          { label: 'Signal', value: fmt(sv, 4), color: '#ffb74d' },
          { label: 'Hist', value: fmt(hv, 4), color: hv != null && hv >= 0 ? UP : DOWN },
        ],
        signal: trendSignal(mv == null || sv == null ? null : mv > sv),
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'stoch', name: 'Stochastic', category: 'Momentum', pane: 'sub',
    description: 'Compares close to the high-low range. Above 80 overbought, below 20 oversold.',
    params: [
      { key: 'k', label: '%K Length', def: 14, min: 1, max: 200, step: 1 },
      { key: 'd', label: '%D Smoothing', def: 3, min: 1, max: 50, step: 1 },
      { key: 'smooth', label: '%K Smoothing', def: 3, min: 1, max: 50, step: 1 },
    ],
    label: (p) => `Stoch ${p.k} ${p.d} ${p.smooth}`,
    compute: ({ bars, times, params, color }) => {
      const { k, d } = stochastic(bars, params.k, params.d, params.smooth);
      const kv = lastOf(k);
      const dv = lastOf(d);
      let signal: Signal = 'neutral';
      if (kv != null) {
        if (kv < 20) signal = 'buy';
        else if (kv > 80) signal = 'sell';
      }
      const levels = [
        { price: 80, color: 'rgba(239, 83, 80, 0.55)', title: '' },
        { price: 20, color: 'rgba(38, 166, 154, 0.55)', title: '' },
      ];
      return {
        plots: [
          linePlot('k', 'K', times, k, color, 'sub', { paneTitle: `Stoch ${params.k} ${params.d} ${params.smooth}`, priceFormat: 'plain', levels }),
          linePlot('d', 'D', times, d, '#ffb74d', 'sub', { lineWidth: 1, priceFormat: 'plain' }),
        ],
        values: [
          { label: '%K', value: fmt(kv, 2), color },
          { label: '%D', value: fmt(dv, 2), color: '#ffb74d' },
        ],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'stochrsi', name: 'Stochastic RSI', category: 'Momentum', pane: 'sub',
    description: 'Stochastic oscillator applied to RSI values.',
    params: [
      { key: 'rsiLength', label: 'RSI Length', def: 14, min: 2, max: 200, step: 1 },
      { key: 'stochLength', label: 'Stoch Length', def: 14, min: 2, max: 200, step: 1 },
      { key: 'k', label: '%K Smoothing', def: 3, min: 1, max: 50, step: 1 },
      { key: 'd', label: '%D Smoothing', def: 3, min: 1, max: 50, step: 1 },
    ],
    label: (p) => `Stoch RSI ${p.rsiLength} ${p.stochLength} ${p.k} ${p.d}`,
    compute: ({ times, closes, params, color }) => {
      const { k, d } = stochRsi(closes, params.rsiLength, params.stochLength, params.k, params.d);
      const kv = lastOf(k);
      const dv = lastOf(d);
      let signal: Signal = 'neutral';
      if (kv != null) {
        if (kv < 20) signal = 'buy';
        else if (kv > 80) signal = 'sell';
      }
      const levels = [
        { price: 80, color: 'rgba(239, 83, 80, 0.55)', title: '' },
        { price: 20, color: 'rgba(38, 166, 154, 0.55)', title: '' },
      ];
      return {
        plots: [
          linePlot('k', 'K', times, k, color, 'sub', { paneTitle: `Stoch RSI ${params.rsiLength} ${params.stochLength} ${params.k} ${params.d}`, priceFormat: 'plain', levels }),
          linePlot('d', 'D', times, d, '#ffb74d', 'sub', { lineWidth: 1, priceFormat: 'plain' }),
        ],
        values: [
          { label: '%K', value: fmt(kv, 2), color },
          { label: '%D', value: fmt(dv, 2), color: '#ffb74d' },
        ],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'kdj', name: 'KDJ', category: 'Momentum', pane: 'sub',
    description: 'Stochastic variant with a J line (3K - 2D) for faster signals.',
    params: [
      { key: 'period', label: 'Period', def: 9, min: 2, max: 200, step: 1 },
      { key: 'kSmooth', label: 'K Smoothing', def: 3, min: 1, max: 50, step: 1 },
      { key: 'dSmooth', label: 'D Smoothing', def: 3, min: 1, max: 50, step: 1 },
    ],
    label: (p) => `KDJ ${p.period} ${p.kSmooth} ${p.dSmooth}`,
    compute: ({ bars, times, params, color }) => {
      const { k, d, j } = kdj(bars, params.period, params.kSmooth, params.dSmooth);
      const kv = lastOf(k);
      const dv = lastOf(d);
      const jv = lastOf(j);
      let signal: Signal = 'neutral';
      if (kv != null && jv != null) {
        if (kv < 20 || jv < 0) signal = 'buy';
        else if (kv > 80 || jv > 100) signal = 'sell';
      }
      const levels = [
        { price: 80, color: 'rgba(239, 83, 80, 0.55)', title: '' },
        { price: 20, color: 'rgba(38, 166, 154, 0.55)', title: '' },
      ];
      return {
        plots: [
          linePlot('k', 'K', times, k, color, 'sub', { paneTitle: `KDJ ${params.period} ${params.kSmooth} ${params.dSmooth}`, priceFormat: 'plain', levels }),
          linePlot('d', 'D', times, d, '#ffb74d', 'sub', { lineWidth: 1, priceFormat: 'plain' }),
          linePlot('j', 'J', times, j, '#ab47bc', 'sub', { lineWidth: 1, priceFormat: 'plain' }),
        ],
        values: [
          { label: 'K', value: fmt(kv, 2), color },
          { label: 'D', value: fmt(dv, 2), color: '#ffb74d' },
          { label: 'J', value: fmt(jv, 2), color: '#ab47bc' },
        ],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'cci', name: 'Commodity Channel Index', category: 'Momentum', pane: 'sub',
    description: 'Deviation of typical price from its average. Above +100 / below -100 signal strength.',
    params: [{ key: 'length', label: 'Length', def: 20, min: 2, max: 200, step: 1 }],
    label: (p) => `CCI ${p.length}`,
    compute: ({ bars, times, params, color }) => {
      const s = cci(bars, params.length);
      const v = lastOf(s);
      let signal: Signal = 'neutral';
      if (v != null) {
        if (v < -100) signal = 'buy';
        else if (v > 100) signal = 'sell';
      }
      const levels = [
        { price: 100, color: 'rgba(239, 83, 80, 0.5)', title: '' },
        { price: -100, color: 'rgba(38, 166, 154, 0.5)', title: '' },
      ];
      return {
        plots: [linePlot('cci', 'CCI', times, s, color, 'sub', { paneTitle: `CCI ${params.length}`, priceFormat: 'plain', levels })],
        values: [{ label: `CCI ${params.length}`, value: fmt(v, 2), color }],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'williams', name: 'Williams %R', category: 'Momentum', pane: 'sub',
    description: 'Inverted stochastic (-100..0). Below -80 oversold, above -20 overbought.',
    params: [{ key: 'length', label: 'Length', def: 14, min: 2, max: 200, step: 1 }],
    label: (p) => `Williams %R ${p.length}`,
    compute: ({ bars, times, params, color }) => {
      const s = williamsR(bars, params.length);
      const v = lastOf(s);
      let signal: Signal = 'neutral';
      if (v != null) {
        if (v < -80) signal = 'buy';
        else if (v > -20) signal = 'sell';
      }
      const levels = [
        { price: -20, color: 'rgba(239, 83, 80, 0.5)', title: '' },
        { price: -80, color: 'rgba(38, 166, 154, 0.5)', title: '' },
      ];
      return {
        plots: [linePlot('wr', 'Williams %R', times, s, color, 'sub', { paneTitle: `Williams %R ${params.length}`, priceFormat: 'plain', levels })],
        values: [{ label: `%R ${params.length}`, value: fmt(v, 2), color }],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'adx', name: 'ADX / DMI', category: 'Trend', pane: 'sub',
    description: 'Average Directional Index with +DI and -DI trend strength lines.',
    params: [
      { key: 'diLength', label: 'DI Length', def: 14, min: 2, max: 200, step: 1 },
      { key: 'adxSmoothing', label: 'ADX Smoothing', def: 14, min: 2, max: 200, step: 1 },
    ],
    label: (p) => `ADX ${p.diLength} ${p.adxSmoothing}`,
    compute: ({ bars, times, params, color }) => {
      const { adx: a, plusDi, minusDi } = adx(bars, params.diLength, params.adxSmoothing);
      const av = lastOf(a);
      const pv = lastOf(plusDi);
      const mv = lastOf(minusDi);
      return {
        plots: [
          linePlot('adx', 'ADX', times, a, color, 'sub', { paneTitle: `ADX ${params.diLength} ${params.adxSmoothing}`, priceFormat: 'plain', lineWidth: 2 }),
          linePlot('plusDi', '+DI', times, plusDi, UP, 'sub', { lineWidth: 1, priceFormat: 'plain' }),
          linePlot('minusDi', '-DI', times, minusDi, DOWN, 'sub', { lineWidth: 1, priceFormat: 'plain' }),
        ],
        values: [
          { label: 'ADX', value: fmt(av, 2), color },
          { label: '+DI', value: fmt(pv, 2), color: UP },
          { label: '-DI', value: fmt(mv, 2), color: DOWN },
        ],
        signal: trendSignal(pv == null || mv == null ? null : pv > mv),
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'atr', name: 'Average True Range', category: 'Volatility', pane: 'sub',
    description: 'Wilder volatility measure (average true range) in price units.',
    params: [{ key: 'length', label: 'Length', def: 14, min: 1, max: 200, step: 1 }],
    label: (p) => `ATR ${p.length}`,
    compute: ({ bars, times, params, color }) => {
      const s = atr(bars, params.length);
      return {
        plots: [linePlot('atr', 'ATR', times, s, color, 'sub', { paneTitle: `ATR ${params.length}`, priceFormat: 'plain' })],
        values: [{ label: `ATR ${params.length}`, value: fmt(lastOf(s), 4), color }],
      };
    },
  },
  {
    id: 'roc', name: 'Rate of Change', category: 'Momentum', pane: 'sub',
    description: 'Percentage price change over N bars.',
    params: [{ key: 'length', label: 'Length', def: 12, min: 1, max: 200, step: 1 }],
    label: (p) => `ROC ${p.length}`,
    compute: ({ times, closes, params, color }) => {
      const s = roc(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('roc', 'ROC', times, s, color, 'sub', {
          paneTitle: `ROC ${params.length}`, priceFormat: 'plain',
          levels: [{ price: 0, color: 'rgba(139, 149, 167, 0.45)', title: '' }],
        })],
        values: [{ label: `ROC ${params.length}`, value: `${fmt(v, 2)}%`, color }],
        signal: trendSignal(v == null ? null : v > 0),
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'momentum', name: 'Momentum', category: 'Momentum', pane: 'sub',
    description: 'Difference between the current close and the close N bars ago.',
    params: [{ key: 'length', label: 'Length', def: 10, min: 1, max: 200, step: 1 }],
    label: (p) => `Momentum ${p.length}`,
    compute: ({ times, closes, params, color }) => {
      const s = momentum(closes, params.length);
      const v = lastOf(s);
      return {
        plots: [linePlot('mom', 'Momentum', times, s, color, 'sub', {
          paneTitle: `Momentum ${params.length}`, priceFormat: 'plain',
          levels: [{ price: 0, color: 'rgba(139, 149, 167, 0.45)', title: '' }],
        })],
        values: [{ label: `Mom ${params.length}`, value: fmt(v, 4), color }],
        signal: trendSignal(v == null ? null : v > 0),
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'ao', name: 'Awesome Oscillator', category: 'Momentum', pane: 'sub',
    description: 'SMA(5) - SMA(34) of median price, histogram coloured by momentum.',
    params: [
      { key: 'fast', label: 'Fast', def: 5, min: 1, max: 100, step: 1 },
      { key: 'slow', label: 'Slow', def: 34, min: 2, max: 300, step: 1 },
    ],
    label: (p) => `AO ${p.fast} ${p.slow}`,
    compute: ({ bars, times, params, color }) => {
      const s = awesomeOscillator(bars, params.fast, Math.max(params.slow, params.fast + 1));
      const v = lastOf(s);
      const histData = coloredData(times, s, (i) => {
        const cur = s[i] as number;
        const prev = i > 0 ? s[i - 1] : null;
        return prev != null && cur < prev ? DOWN_SOFT : UP_SOFT;
      });
      return {
        plots: [{
          key: 'ao', title: 'AO', type: 'histogram', data: histData, color, pane: 'sub', base: 0,
          paneTitle: `AO ${params.fast} ${params.slow}`, priceFormat: 'plain', lastValueVisible: true, priceLineVisible: false,
        }],
        values: [{ label: `AO ${params.fast} ${params.slow}`, value: fmt(v, 4), color }],
        signal: trendSignal(v == null ? null : v > 0),
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'mfi', name: 'Money Flow Index', category: 'Volume', pane: 'sub',
    description: 'Volume-weighted RSI (0-100). Above 80 overbought, below 20 oversold.',
    params: [{ key: 'length', label: 'Length', def: 14, min: 2, max: 200, step: 1 }],
    label: (p) => `MFI ${p.length}`,
    compute: ({ bars, times, params, color }) => {
      const s = mfi(bars, params.length);
      const v = lastOf(s);
      let signal: Signal = 'neutral';
      if (v != null) {
        if (v < 20) signal = 'buy';
        else if (v > 80) signal = 'sell';
      }
      const levels = [
        { price: 80, color: 'rgba(239, 83, 80, 0.5)', title: '' },
        { price: 20, color: 'rgba(38, 166, 154, 0.5)', title: '' },
      ];
      return {
        plots: [linePlot('mfi', 'MFI', times, s, color, 'sub', { paneTitle: `MFI ${params.length}`, priceFormat: 'plain', levels })],
        values: [{ label: `MFI ${params.length}`, value: fmt(v, 2), color }],
        signal,
        signalGroup: 'oscillator',
      };
    },
  },
  {
    id: 'obv', name: 'On Balance Volume', category: 'Volume', pane: 'sub',
    description: 'Cumulative volume flow: adds volume on up closes, subtracts on down closes.',
    params: [],
    label: () => 'OBV',
    compute: ({ bars, times, color }) => {
      const s = obv(bars);
      const v = lastOf(s);
      const obvSma = smaNullable(s, 20);
      const m = lastOf(obvSma);
      return {
        plots: [linePlot('obv', 'OBV', times, s, color, 'sub', { paneTitle: 'OBV', priceFormat: 'volume', lastValueVisible: true })],
        values: [{ label: 'OBV', value: compact(v), color }],
        signal: trendSignal(v == null || m == null ? null : v > m),
      };
    },
  },
];

export const INDICATOR_MAP: Record<string, IndicatorDef> = Object.fromEntries(
  INDICATOR_DEFS.map((d) => [d.id, d]),
);

export function defaultParams(def: IndicatorDef): Record<string, number> {
  const out: Record<string, number> = {};
  for (const p of def.params) out[p.key] = p.def;
  return out;
}

export function sanitizeParams(def: IndicatorDef, params: Record<string, number> | undefined): Record<string, number> {
  const out: Record<string, number> = {};
  for (const p of def.params) {
    const raw = params ? params[p.key] : undefined;
    const v = typeof raw === 'number' && Number.isFinite(raw) ? raw : p.def;
    out[p.key] = Math.min(p.max, Math.max(p.min, v));
  }
  return out;
}

export function makeIndicatorInstance(defId: string, existingCount: number): IndicatorInstance | null {
  const def = INDICATOR_MAP[defId];
  if (!def) return null;
  return {
    id: `ind_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`,
    defId,
    params: defaultParams(def),
    color: INDICATOR_PALETTE[existingCount % INDICATOR_PALETTE.length],
  };
}

function runDefinition(
  def: IndicatorDef,
  bars: ChartBar[],
  times: BarTime[],
  closes: number[],
  interval: ChartInterval,
  precision: number,
  params: Record<string, number>,
  color: string,
): IndicatorComputeResult | null {
  try {
    return def.compute({ bars, times, closes, interval, precision, params, color });
  } catch {
    return null;
  }
}

export function computeIndicator(
  instance: IndicatorInstance,
  bars: ChartBar[],
  interval: ChartInterval,
  precision: number,
): ComputedIndicator | null {
  const def = INDICATOR_MAP[instance.defId];
  if (!def || bars.length === 0) return null;
  const params = sanitizeParams(def, instance.params);
  const times = bars.map((b) => b.time);
  const closes = bars.map((b) => b.close);
  const res = runDefinition(def, bars, times, closes, interval, precision, params, instance.color);
  if (!res) return null;
  return {
    ...res,
    id: instance.id,
    defId: def.id,
    defName: def.name,
    pane: def.pane,
    label: def.label(params),
  };
}

export function computeIndicators(
  instances: IndicatorInstance[],
  bars: ChartBar[],
  interval: ChartInterval,
  precision: number,
): ComputedIndicator[] {
  const out: ComputedIndicator[] = [];
  for (const inst of instances) {
    const c = computeIndicator(inst, bars, interval, precision);
    if (c) out.push(c);
  }
  return out;
}

// --------------------------------------------------------------------------- //
// Technical summary (fixed evaluation set, TradingView-style gauge)
// --------------------------------------------------------------------------- //
export interface TechnicalRow {
  group: 'ma' | 'oscillator';
  name: string;
  value: string;
  signal: Signal;
}

export interface TechnicalGroupSummary {
  label: string;
  buy: number;
  sell: number;
  neutral: number;
  score: number;
}

export interface TechnicalContext {
  rsi: number | null;
  adx: number | null;
  atrPct: number | null;
  ema20DistAtr: number | null;
  momentum3Pct: number | null;
  regime: 'trending' | 'weak' | 'ranging';
  warnings: string[];
}

export interface TechnicalSummary {
  rows: TechnicalRow[];
  ma: TechnicalGroupSummary;
  oscillator: TechnicalGroupSummary;
  overall: TechnicalGroupSummary;
  context: TechnicalContext;
  updatedAt: number;
}

export interface RatingAccuracy {
  horizon: number;
  windowBars: number;
  evaluated: number;
  directional: number;
  hits: number;
  accuracy: number | null;
  baselineUpRate: number | null;
  buySignals: number;
  buyHits: number;
  sellSignals: number;
  sellHits: number;
}

export function recommendationLabel(buy: number, sell: number, neutral: number): { label: string; score: number } {
  const total = buy + sell + neutral;
  if (!total) return { label: 'Neutral', score: 0 };
  const score = (buy - sell) / total;
  let label = 'Neutral';
  if (score >= 0.45) label = 'Strong buy';
  else if (score >= 0.12) label = 'Buy';
  else if (score <= -0.45) label = 'Strong sell';
  else if (score <= -0.12) label = 'Sell';
  return { label, score };
}

const TECH_MA: { defId: string; params?: Record<string, number> }[] = [
  { defId: 'ema', params: { length: 10 } },
  { defId: 'sma', params: { length: 20 } },
  { defId: 'ema', params: { length: 30 } },
  { defId: 'sma', params: { length: 50 } },
  { defId: 'sma', params: { length: 100 } },
  { defId: 'sma', params: { length: 200 } },
  { defId: 'ichimoku' },
  { defId: 'vwap' },
  { defId: 'supertrend' },
  { defId: 'psar' },
];

const TECH_OSC: { defId: string; params?: Record<string, number> }[] = [
  { defId: 'rsi' },
  { defId: 'macd' },
  { defId: 'stoch' },
  { defId: 'stochrsi' },
  { defId: 'kdj' },
  { defId: 'cci' },
  { defId: 'williams' },
  { defId: 'adx' },
  { defId: 'momentum' },
  { defId: 'roc' },
  { defId: 'mfi' },
  { defId: 'ao' },
];

function buildTechnicalContext(
  bars: ChartBar[],
  closes: number[],
  overall: TechnicalGroupSummary,
): TechnicalContext {
  const rsiVal = lastOf(rsi(closes, 14));
  const adxVal = lastOf(adx(bars, 14, 14).adx);
  const atrVal = lastOf(atr(bars, 14));
  const ema20Val = lastOf(emaNullable(closes, 20));
  const lastClose = closes.length ? closes[closes.length - 1] : null;
  const atrPct = atrVal != null && lastClose != null && lastClose > 0 ? (atrVal / lastClose) * 100 : null;
  const ema20DistAtr =
    atrVal != null && atrVal > 0 && ema20Val != null && lastClose != null
      ? (lastClose - ema20Val) / atrVal
      : null;
  const momentum3Pct =
    closes.length >= 4 && closes[closes.length - 4] > 0 && lastClose != null
      ? (lastClose / closes[closes.length - 4] - 1) * 100
      : null;
  const regime: TechnicalContext['regime'] =
    adxVal == null ? 'weak' : adxVal >= 25 ? 'trending' : adxVal >= 20 ? 'weak' : 'ranging';
  const bias: Signal = overall.score >= 0.12 ? 'buy' : overall.score <= -0.12 ? 'sell' : 'neutral';
  const warnings: string[] = [];

  if (rsiVal != null) {
    if (bias === 'sell' && rsiVal <= 32) {
      warnings.push(
        `RSI ${rsiVal.toFixed(1)} is oversold while the rating is Sell — the move may already be stretched, so this sell reading can be late. Wait for a pullback or confirmation.`,
      );
    } else if (bias === 'buy' && rsiVal >= 68) {
      warnings.push(
        `RSI ${rsiVal.toFixed(1)} is overbought while the rating is Buy — the move may already be stretched, so this buy reading can be late. Wait for a pullback or confirmation.`,
      );
    }
  }
  if (adxVal != null && adxVal < 20) {
    warnings.push(
      `ADX ${adxVal.toFixed(1)}: weak trend / range conditions — moving-average signals whipsaw often here.`,
    );
  }
  if (ema20DistAtr != null && bias !== 'neutral') {
    const stretch = Math.abs(ema20DistAtr);
    if (stretch >= 2 && ((bias === 'sell' && ema20DistAtr < 0) || (bias === 'buy' && ema20DistAtr > 0))) {
      warnings.push(
        `Price is ${stretch.toFixed(1)} ATR ${ema20DistAtr < 0 ? 'below' : 'above'} EMA20 — stretched from the mean; reversal risk is elevated.`,
      );
    }
  }
  if (momentum3Pct != null) {
    if (bias === 'sell' && momentum3Pct >= 0.4) {
      warnings.push(
        `Last 3 bars are up ${momentum3Pct.toFixed(2)}% against the Sell rating — short-term momentum is already turning.`,
      );
    } else if (bias === 'buy' && momentum3Pct <= -0.4) {
      warnings.push(
        `Last 3 bars are down ${Math.abs(momentum3Pct).toFixed(2)}% against the Buy rating — short-term momentum is already turning.`,
      );
    }
  }
  if (!warnings.length) {
    warnings.push(
      'No exhaustion or momentum-conflict flag right now. This is still a lagging indicator snapshot, not a forecast.',
    );
  }
  return {
    rsi: rsiVal,
    adx: adxVal,
    atrPct,
    ema20DistAtr,
    momentum3Pct,
    regime,
    warnings: warnings.slice(0, 3),
  };
}

export function computeTechnicals(
  bars: ChartBar[], interval: ChartInterval, precision: number,
): TechnicalSummary {
  const times = bars.map((b) => b.time);
  const closes = bars.map((b) => b.close);
  const rows: TechnicalRow[] = [];
  const evaluate = (group: 'ma' | 'oscillator', entries: { defId: string; params?: Record<string, number> }[]) => {
    for (const entry of entries) {
      const def = INDICATOR_MAP[entry.defId];
      if (!def) continue;
      const params = sanitizeParams(def, entry.params);
      const res = runDefinition(def, bars, times, closes, interval, precision, params, '#2962ff');
      if (!res) continue;
      rows.push({
        group,
        name: def.label(params),
        value: res.values[0]?.value ?? '—',
        signal: res.signal ?? 'neutral',
      });
    }
  };
  evaluate('ma', TECH_MA);
  evaluate('oscillator', TECH_OSC);

  const summarize = (list: TechnicalRow[]): TechnicalGroupSummary => {
    const buy = list.filter((r) => r.signal === 'buy').length;
    const sell = list.filter((r) => r.signal === 'sell').length;
    const neutral = list.length - buy - sell;
    return { ...recommendationLabel(buy, sell, neutral), buy, sell, neutral };
  };
  const ma = summarize(rows.filter((r) => r.group === 'ma'));
  const oscillator = summarize(rows.filter((r) => r.group === 'oscillator'));
  const overall = summarize(rows);
  const context = buildTechnicalContext(bars, closes, overall);
  return { rows, ma, oscillator, overall, context, updatedAt: Date.now() };
}

/**
 * Historical frequency of this same 22-indicator rating on the loaded series.
 *
 * For sampled historical bars it computes the rating using only bars available
 * at that moment (no look-ahead) and checks the direction of the next
 * ``horizon`` bars. This is an honest track record, not a promise — short-term
 * market direction is probabilistic and accuracy is usually near 50-60%.
 */
export function computeRatingAccuracy(
  bars: ChartBar[],
  interval: ChartInterval,
  precision: number,
  horizon = 5,
  maxWindow = 600,
): RatingAccuracy {
  const h = Math.max(1, Math.floor(horizon));
  const windowBars = bars.slice(-Math.max(1, Math.floor(maxWindow)));
  const result: RatingAccuracy = {
    horizon: h,
    windowBars: windowBars.length,
    evaluated: 0,
    directional: 0,
    hits: 0,
    accuracy: null,
    baselineUpRate: null,
    buySignals: 0,
    buyHits: 0,
    sellSignals: 0,
    sellHits: 0,
  };
  const warmup = 210; // SMA200 needs 200 bars before a rating is meaningful
  if (windowBars.length < warmup + h + 5) return result;

  const step = 4;
  let sampled = 0;
  let ups = 0;
  for (let i = warmup; i + h < windowBars.length; i += step) {
    const prefix = windowBars.slice(0, i + 1);
    const summary = computeTechnicals(prefix, interval, precision);
    const score = summary.overall.score;
    const fwd = windowBars[i + h].close - windowBars[i].close;
    if (!Number.isFinite(fwd)) continue;
    sampled += 1;
    if (fwd > 0) ups += 1;
    if (score >= 0.12) {
      result.buySignals += 1;
      result.directional += 1;
      if (fwd > 0) {
        result.buyHits += 1;
        result.hits += 1;
      }
    } else if (score <= -0.12) {
      result.sellSignals += 1;
      result.directional += 1;
      if (fwd < 0) {
        result.sellHits += 1;
        result.hits += 1;
      }
    }
  }
  result.evaluated = sampled;
  result.accuracy = result.directional > 0 ? result.hits / result.directional : null;
  result.baselineUpRate = sampled > 0 ? ups / sampled : null;
  return result;
}
