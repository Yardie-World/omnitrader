import type { CommunityAction } from '../../types/community';

/** Intervals accepted by the backend `POST /api/community/sessions` endpoint. */
export const INTERVALS: { value: string; label: string }[] = [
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

/** Mirrors the backend symbol validation (1..24 chars, safe charset). */
export const SYMBOL_PATTERN = /^[A-Z0-9^][A-Z0-9./=\-^]{0,23}$/;

export function normalizeSymbol(raw: string): string {
  return raw.trim().toUpperCase();
}

export interface ActionTone {
  text: string;
  bg: string;
  border: string;
  dot: string;
  bar: string;
  softBg: string;
}

/** Shared semantic colors for BUY / SELL / HOLD so every panel agrees. */
export function actionTone(action?: string | null): ActionTone {
  if (action === 'BUY') {
    return {
      text: 'text-accent',
      bg: 'bg-accent/10',
      border: 'border-accent/40',
      dot: 'bg-accent',
      bar: 'bg-accent',
      softBg: 'bg-accent/[0.07]',
    };
  }
  if (action === 'SELL') {
    return {
      text: 'text-danger',
      bg: 'bg-danger/10',
      border: 'border-danger/40',
      dot: 'bg-danger',
      bar: 'bg-danger',
      softBg: 'bg-danger/[0.07]',
    };
  }
  return {
    text: 'text-info',
    bg: 'bg-info/10',
    border: 'border-info/40',
    dot: 'bg-info',
    bar: 'bg-info/75',
    softBg: 'bg-info/[0.07]',
  };
}

export function actionBadgeClass(action?: string | null, size: 'sm' | 'md' = 'sm'): string {
  const tone = actionTone(action);
  const sizing = size === 'md' ? 'px-2.5 py-1 text-xs' : 'px-1.5 py-0.5 text-[10px]';
  return `inline-flex items-center gap-1 rounded-md border font-mono font-bold uppercase tracking-wider ${sizing} ${tone.text} ${tone.bg} ${tone.border}`;
}

export function actionOrDefault(action?: string | null): CommunityAction {
  if (action === 'BUY' || action === 'SELL' || action === 'HOLD') return action;
  return 'HOLD';
}

const GUILD_TONES: Record<string, string> = {
  system: 'border-accent/40 bg-accent/10 text-accent',
  trend: 'border-info/40 bg-info/10 text-info',
  momentum: 'border-purple/40 bg-purple/10 text-purple',
  reversion: 'border-warning/40 bg-warning/10 text-warning',
  volume: 'border-accent/35 bg-accent/[0.07] text-accent',
  risk: 'border-danger/40 bg-danger/10 text-danger',
  macro: 'border-info/35 bg-info/[0.07] text-info',
  news: 'border-purple/35 bg-purple/[0.07] text-purple',
  event: 'border-warning/35 bg-warning/[0.07] text-warning',
  contrarian: 'border-gray-400/40 bg-gray-500/10 text-gray-200',
};

export function guildTone(guildId: string): string {
  return GUILD_TONES[guildId] || 'border-border/70 bg-elevated/60 text-gray-300';
}

export function pct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${Math.round(value * 100)}%`;
}

export function signed(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
}

export function fmtPrice(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1000) return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (abs >= 1) return value.toFixed(2);
  return value.toPrecision(4);
}

export function timeOf(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function dateTimeOf(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export const PHASES: { id: string; label: string; short: string }[] = [
  { id: 'queued', label: 'Queued', short: 'Queued' },
  { id: 'brief', label: 'Market brief', short: 'Brief' },
  { id: 'quant', label: 'Quant roster', short: 'Quant' },
  { id: 'llm', label: 'LLM delegates', short: 'LLM' },
  { id: 'synthesis', label: 'Chair synthesis', short: 'Synthesis' },
  { id: 'consensus', label: 'Consensus', short: 'Consensus' },
  { id: 'done', label: 'Done', short: 'Done' },
];

export function phaseIndex(phase?: string | null): number {
  return PHASES.findIndex((p) => p.id === phase);
}

export function phaseLabel(phase?: string | null): string {
  if (!phase) return 'Idle';
  if (phase === 'failed') return 'Failed';
  const hit = PHASES.find((p) => p.id === phase);
  return hit ? hit.label : phase;
}

export interface ApiErrorInfo {
  message: string;
  status: number | null;
  retryAfter: number | null;
}

/** Turn an axios/fetch error into a short, safe message + retry hint. */
export function extractApiError(err: unknown, fallback: string): ApiErrorInfo {
  const e = err as {
    response?: { status?: number; data?: { detail?: unknown }; headers?: Record<string, unknown> };
    message?: string;
  };
  let message = fallback;
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) {
    message = detail.trim();
  } else if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === 'string' && first.msg.trim()) message = first.msg.trim();
  } else if (typeof e?.message === 'string' && e.message.trim()) {
    message = e.message;
  }
  const headers = e?.response?.headers || {};
  const rawRetry = headers['retry-after'] ?? headers['Retry-After'];
  const retryNum = typeof rawRetry === 'string' || typeof rawRetry === 'number' ? Number(rawRetry) : NaN;
  return {
    message,
    status: typeof e?.response?.status === 'number' ? e.response.status : null,
    retryAfter: Number.isFinite(retryNum) && retryNum > 0 ? Math.ceil(retryNum) : null,
  };
}
