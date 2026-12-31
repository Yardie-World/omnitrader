import type { BarTime, ChartInterval } from '../types';
import { useThemeStore, type Theme } from '../../../stores/themeStore';

/**
 * CSS-variable charting-workspace tokens for DOM styling. The concrete values
 * live in index.css under [data-theme='dark'] / [data-theme='light'] so all
 * inline chart styles flip with the app theme without re-rendering constants.
 */
export const TV = {
  bg: 'var(--tv-bg)',
  panel: 'var(--tv-panel)',
  panelAlt: 'var(--tv-panel-alt)',
  border: 'var(--tv-border)',
  borderLight: 'var(--tv-border-light)',
  borderSoft: 'var(--tv-border-soft)',
  grid: 'var(--tv-grid)',
  text: 'var(--tv-text)',
  textDim: 'var(--tv-text-dim)',
  textMuted: 'var(--tv-text-muted)',
  textStrong: 'var(--tv-text-strong)',
  up: 'var(--tv-up)',
  down: 'var(--tv-down)',
  upSoft: 'var(--tv-up-soft)',
  downSoft: 'var(--tv-down-soft)',
  accent: 'var(--tv-accent)',
  accentSoft: 'var(--tv-accent-soft)',
  accentText: 'var(--tv-accent-text)',
  warning: 'var(--tv-warning)',
  purple: 'var(--tv-purple)',
  glass: 'var(--tv-glass)',
  glassStrong: 'var(--tv-glass-strong)',
  rowHover: 'var(--tv-row-hover)',
  rowSubtle: 'var(--tv-row-subtle)',
  ringStrong: 'var(--tv-ring-strong)',
  ringSoft: 'var(--tv-ring-soft)',
} as const;

/** Resolved hex/rgba palette for canvas 2D and lightweight-charts (no CSS vars). */
export interface ChartPalette {
  isLight: boolean;
  bg: string;
  panel: string;
  panelAlt: string;
  border: string;
  borderLight: string;
  grid: string;
  text: string;
  textDim: string;
  textMuted: string;
  textStrong: string;
  up: string;
  down: string;
  upSoft: string;
  downSoft: string;
  accent: string;
  accentSoft: string;
  accentText: string;
  warning: string;
  purple: string;
  crosshair: string;
  tagBg: string;
  handleFill: string;
  ringSoft: string;
  areaTop: string;
  areaBottom: string;
}

const DARK_PALETTE: ChartPalette = {
  isLight: false,
  bg: '#0b0e14',
  panel: '#0e131d',
  panelAlt: '#111826',
  border: '#1f2733',
  borderLight: '#2a3444',
  grid: 'rgba(42, 52, 68, 0.45)',
  text: '#d1d4dc',
  textDim: '#8b95a7',
  textMuted: '#5d6779',
  textStrong: '#e5e9f0',
  up: '#26a69a',
  down: '#ef5350',
  upSoft: 'rgba(38, 166, 154, 0.45)',
  downSoft: 'rgba(239, 83, 80, 0.45)',
  accent: '#2962ff',
  accentSoft: 'rgba(41, 98, 255, 0.18)',
  accentText: '#7aa2ff',
  warning: '#f59e0b',
  purple: '#ab47bc',
  crosshair: '#4b5563',
  tagBg: 'rgba(11, 14, 20, 0.82)',
  handleFill: '#0b0e14',
  ringSoft: 'rgba(255, 255, 255, 0.25)',
  areaTop: 'rgba(41, 98, 255, 0.3)',
  areaBottom: 'rgba(41, 98, 255, 0.02)',
};

const LIGHT_PALETTE: ChartPalette = {
  isLight: true,
  bg: '#ffffff',
  panel: '#f8fafc',
  panelAlt: '#f1f5f9',
  border: '#e2e8f0',
  borderLight: '#cbd5e1',
  grid: 'rgba(100, 116, 139, 0.16)',
  text: '#0f172a',
  textDim: '#475569',
  textMuted: '#64748b',
  textStrong: '#0f172a',
  up: '#089981',
  down: '#f23645',
  upSoft: 'rgba(8, 153, 129, 0.35)',
  downSoft: 'rgba(242, 54, 69, 0.35)',
  accent: '#2962ff',
  accentSoft: 'rgba(41, 98, 255, 0.10)',
  accentText: '#1d4ed8',
  warning: '#d97706',
  purple: '#9333ea',
  crosshair: '#94a3b8',
  tagBg: 'rgba(255, 255, 255, 0.9)',
  handleFill: '#ffffff',
  ringSoft: 'rgba(15, 23, 42, 0.25)',
  areaTop: 'rgba(41, 98, 255, 0.22)',
  areaBottom: 'rgba(41, 98, 255, 0.01)',
};

export function getTV(theme?: Theme): ChartPalette {
  const resolved = theme ?? useThemeStore.getState().theme;
  return resolved === 'light' ? LIGHT_PALETTE : DARK_PALETTE;
}

export const CHART_INTERVALS: { value: ChartInterval; label: string }[] = [
  { value: '1m', label: '1m' },
  { value: '5m', label: '5m' },
  { value: '15m', label: '15m' },
  { value: '30m', label: '30m' },
  { value: '45m', label: '45m' },
  { value: '1h', label: '1H' },
  { value: '4h', label: '4H' },
  { value: '1d', label: '1D' },
  { value: '1w', label: '1W' },
  { value: '1M', label: '1M' },
];

export function isIntradayInterval(interval: ChartInterval): boolean {
  return interval !== '1d' && interval !== '1w' && interval !== '1M';
}

/**
 * Human labels for the upstream that produced a series. The UI badge shows
 * provenance — `LIVE · YAHOO` means those bars came from Yahoo Finance's global
 * feed, not that Yahoo is the only feed. See GET /api/chart/sources for the
 * full chain (keyed providers → Yahoo → CCXT exchanges → simulator).
 */
export const SOURCE_LABELS: Record<string, string> = {
  yahoo: 'Yahoo Finance (unofficial, keyless)',
  ccxt: 'CCXT spot exchange (direct venue API)',
  polygon: 'Massive (formerly Polygon.io)',
  twelvedata: 'Twelve Data',
  alpaca: 'Alpaca Market Data',
  tiingo: 'Tiingo',
  alphavantage: 'Alpha Vantage',
  finnhub: 'Finnhub',
  binance: 'Binance spot exchange (public WebSocket)',
  bybit: 'Bybit public exchange feed (fallback)',
  okx: 'OKX public exchange feed (fallback)',
  swissquote: 'Swissquote public BBO (keyless, real-time)',
  cnbc: 'CNBC quote cache (keyless)',
  goldapi: 'gold-api.com spot metals (keyless)',
  openbb: 'OpenBB Platform',
  synthetic: 'Deterministic simulator',
};

export function intervalSeconds(interval: ChartInterval): number {
  return { '1m': 60, '5m': 300, '15m': 900, '30m': 1800, '45m': 2700, '1h': 3600, '4h': 14400, '1d': 86400, '1w': 604800, '1M': 2592000 }[interval];
}

export function formatPrice(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toLocaleString('en-US', { minimumFractionDigits: precision, maximumFractionDigits: precision });
}

export function formatSigned(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : value < 0 ? '−' : '';
  return `${sign}${Math.abs(value).toLocaleString('en-US', { minimumFractionDigits: precision, maximumFractionDigits: precision })}`;
}

export function formatPct(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : value < 0 ? '−' : '';
  return `${sign}${Math.abs(value).toFixed(digits)}%`;
}

export function formatCompact(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e12) return `${(value / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(2)}K`;
  return value.toFixed(abs < 1 ? 4 : 2);
}

export function formatCompactPrice(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e4) return `${(value / 1e3).toFixed(1)}K`;
  return formatPrice(value, precision);
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** Parse a bar time into a UTC-based millisecond timestamp for formatting. */
export function timeToMs(t: BarTime): number {
  if (typeof t === 'number') return t * 1000;
  const [y, m, d] = t.split('-').map(Number);
  return Date.UTC(y || 1970, (m || 1) - 1, d || 1);
}

/** Full tooltip/legend label for a bar time. */
export function formatBarTime(t: BarTime, interval: ChartInterval): string {
  const ms = timeToMs(t);
  const d = new Date(ms);
  if (typeof t === 'number') {
    const time = `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
    if (interval === '1d' || interval === '1w' || interval === '1M') {
      return `${WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
    }
    return `${String(d.getUTCDate()).padStart(2, '0')} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()} ${time} UTC`;
  }
  return `${WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** Short label for a bar time (used in the measure tool / tooltips). */
export function formatBarTimeShort(t: BarTime, interval: ChartInterval): string {
  const d = new Date(timeToMs(t));
  if (typeof t === 'number' && interval !== '1d' && interval !== '1w' && interval !== '1M') {
    return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
  }
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** Human-readable age from a number of seconds (null/undefined -> em dash). */
export function timeAgoFromSeconds(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '—';
  const diff = Math.max(0, Math.floor(seconds));
  if (diff < 5) return 'just now';
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export function timeAgo(epochSeconds: number): string {
  return timeAgoFromSeconds(Date.now() / 1000 - epochSeconds);
}

/** Effective provenance: a live-tick overlay came from the tick source. */
export function effectiveSource(payload: {
  source: string;
  live_tick?: boolean;
  tick_source?: string;
}): string {
  return payload.live_tick && payload.tick_source ? payload.tick_source : payload.source;
}

/** Effective series age in seconds (live tick wins; otherwise bar age + time since fetch). */
export function effectiveAgeSeconds(payload: {
  age_seconds?: number;
  fetched_at?: number;
  live_tick?: boolean;
  tick_at?: number;
  tick_age_seconds?: number;
}): number | null {
  const now = Date.now() / 1000;
  if (payload.live_tick && typeof payload.tick_at === 'number' && Number.isFinite(payload.tick_at)) {
    return Math.max(0, now - payload.tick_at);
  }
  if (typeof payload.age_seconds === 'number' && Number.isFinite(payload.age_seconds)) {
    const drift =
      typeof payload.fetched_at === 'number' && Number.isFinite(payload.fetched_at)
        ? Math.max(0, now - payload.fetched_at)
        : 0;
    return Math.max(0, payload.age_seconds + drift);
  }
  if (typeof payload.tick_age_seconds === 'number' && Number.isFinite(payload.tick_age_seconds)) {
    return Math.max(0, payload.tick_age_seconds);
  }
  return null;
}

/** Return an absolute http(s) URL, or null for unsafe/malformed schemes
 * (e.g. javascript:/data:) coming from external feeds. */
export function safeExternalUrl(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const raw = value.trim();
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

export function newId(prefix: string): string {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

// ---- Local storage helpers (safe against quota / corrupted JSON) ----------
export function loadJSON<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function saveJSON(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage unavailable or full - ignore */
  }
}
