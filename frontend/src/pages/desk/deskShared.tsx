import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from 'react';
import { clsx } from 'clsx';
import { CheckCircle2, Clock, XCircle } from 'lucide-react';
import type { DeskAICandidate, DeskStatus } from '../../types/desk';

/* ------------------------------------------------------------------ */
/* Constants                                                          */
/* ------------------------------------------------------------------ */
export const AGENTS = [
  { name: 'SCOUT', tag: 'SCAN', role: 'Momentum sweep · 1m/3m/15m/60m · all markets', color: '#8b98ad' },
  { name: 'GUARDIAN', tag: 'GATE', role: 'Freshness, liquidity, cost & volatility gate', color: '#8b98ad' },
  { name: 'COUNCIL', tag: 'VERDICT', role: 'Configurable AI review · automatic failover', color: '#8b98ad' },
  { name: 'ALLOCATOR', tag: 'SIZE', role: 'Risk-first size · leverage cap · long/short', color: '#8b98ad' },
  { name: 'ROUTER', tag: 'FILL', role: 'Paper fills · class fee + slippage', color: '#8b98ad' },
  { name: 'SCRIBE', tag: 'LOG', role: 'Decision journal', color: '#8b98ad' },
  { name: 'LEDGER', tag: 'MARK', role: 'Breakeven / trailing marks & exits', color: '#8b98ad' },
] as const;

export const AGENT_COLOR: Record<string, string> = Object.fromEntries(AGENTS.map((a) => [a.name, a.color]));

export const STATUS: Record<DeskStatus, { label: string; cls: string; dot: string }> = {
  running: { label: 'Running', cls: 'border-accent/45 bg-accent/10 text-accent', dot: 'bg-accent' },
  paused: { label: 'Paused', cls: 'border-warning/45 bg-warning/10 text-warning', dot: 'bg-warning' },
  goal_hit: { label: 'Goal hit', cls: 'border-accent/60 bg-accent/15 text-accent', dot: 'bg-accent' },
  ended: { label: 'Session ended', cls: 'border-border/70 bg-elevated/60 text-gray-300', dot: 'bg-gray-500' },
  stopped: { label: 'Stopped', cls: 'border-border/70 bg-elevated/60 text-gray-300', dot: 'bg-gray-500' },
};

export const CLASS_LABEL: Record<string, string> = {
  crypto: 'Crypto',
  memecoin: 'Memecoin',
  forex: 'Forex',
  metal: 'Metals',
  energy: 'Energy',
  index: 'Indices',
  stock: 'Stocks',
};

export const CLASS_BADGE: Record<string, string> = {
  crypto: 'border-border/70 bg-elevated/60 text-gray-300',
  memecoin: 'border-border/70 bg-elevated/60 text-gray-300',
  forex: 'border-border/70 bg-elevated/60 text-gray-300',
  metal: 'border-border/70 bg-elevated/60 text-gray-300',
  energy: 'border-border/70 bg-elevated/60 text-gray-300',
  index: 'border-border/70 bg-elevated/60 text-gray-300',
  stock: 'border-border/70 bg-elevated/60 text-gray-300',
};

/* ------------------------------------------------------------------ */
/* Formatting helpers                                                 */
/* ------------------------------------------------------------------ */
export function money(v: number, digits?: number): string {
  const n = Number.isFinite(v) ? v : 0;
  const d = digits ?? (Math.abs(n) < 10 ? 4 : 2);
  return `${n < 0 ? '-' : ''}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })}`;
}

export function signedMoney(v: number, digits?: number): string {
  const n = Number.isFinite(v) ? v : 0;
  const d = digits ?? (Math.abs(n) < 10 ? 4 : 2);
  const sign = n > 0 ? '+' : n < 0 ? '-' : '';
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })}`;
}

export function fmtPrice(p: number): string {
  if (!Number.isFinite(p) || p <= 0) return '—';
  if (p >= 1000) return p.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (p >= 1) return p.toFixed(4);
  return p.toFixed(6);
}

export function fmtQty(q: number): string {
  if (!Number.isFinite(q) || q <= 0) return '—';
  if (q >= 1000) return q.toLocaleString('en-US', { maximumFractionDigits: 2 });
  if (q >= 1) return q.toFixed(4);
  return q.toFixed(6);
}

export function pct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

export function hhmmss(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

export function hhmm(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}

export function pnlTone(v: number): string {
  if (v > 0) return 'text-accent';
  if (v < 0) return 'text-danger';
  return 'text-gray-300';
}

export function fmtDuration(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m ${String(s).padStart(2, '0')}s`;
  return `${m}m ${String(s).padStart(2, '0')}s`;
}

export function fmtCooldown(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  return `${Math.ceil(s / 60)}m`;
}

export function fmtMultiple(target: number, start: number): string {
  if (!Number.isFinite(target) || !Number.isFinite(start) || start <= 0) return '—';
  return `${(target / start).toLocaleString('en-US', { maximumFractionDigits: 2 })}×`;
}

export function errText(e: unknown): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : 'Request failed — check the API log.';
}

/** Server-aligned clock that ticks once a second while a desk session is live. */
export function useServerNow(serverTime: string | undefined, ticking: boolean): number {
  const offsetRef = useRef(0);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!serverTime) return;
    const t = new Date(serverTime).getTime();
    if (Number.isFinite(t)) {
      offsetRef.current = t - Date.now();
      setNow(Date.now() + offsetRef.current);
    }
  }, [serverTime]);
  useEffect(() => {
    if (!ticking) return;
    const id = window.setInterval(() => setNow(Date.now() + offsetRef.current), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);
  return now;
}

/* ------------------------------------------------------------------ */
/* 3D primitives                                                      */
/* ------------------------------------------------------------------ */
export function TiltCard({
  children,
  className,
  maxTilt = 3.2,
}: {
  children: ReactNode;
  className?: string;
  maxTilt?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [tilting, setTilting] = useState(false);

  const handleMove = (e: ReactMouseEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    if (window.matchMedia('(hover: none)').matches) return;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    const px = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const py = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    el.style.setProperty('--tilt-rx', `${((0.5 - py) * maxTilt * 2).toFixed(2)}deg`);
    el.style.setProperty('--tilt-ry', `${((px - 0.5) * maxTilt * 2).toFixed(2)}deg`);
    el.style.setProperty('--tilt-mx', `${(px * 100).toFixed(1)}%`);
    el.style.setProperty('--tilt-my', `${(py * 100).toFixed(1)}%`);
    el.style.setProperty('--holo-mx', `${(px * 100).toFixed(1)}%`);
    el.style.setProperty('--holo-my', `${(py * 100).toFixed(1)}%`);
    setTilting(true);
  };

  const handleLeave = () => {
    const el = ref.current;
    if (el) {
      el.style.removeProperty('--tilt-rx');
      el.style.removeProperty('--tilt-ry');
    }
    setTilting(false);
  };

  return (
    <div
      ref={ref}
      className={clsx('tilt-shell desk-tilt', tilting && 'is-tilting', className)}
      onMouseMove={handleMove}
      onMouseLeave={handleLeave}
    >
      {children}
      <div className="tilt-glare" aria-hidden="true" />
    </div>
  );
}

export function PanelTitle({ icon, title, id }: { icon: ReactNode; title: string; id?: string }) {
  return (
    <h3 id={id} className="flex items-center gap-2 font-display text-sm font-semibold tracking-tight text-gray-50">
      <span
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-elevated/60 text-gray-400"
        aria-hidden="true"
      >
        {icon}
      </span>
      {title}
    </h3>
  );
}

export function StatCard({
  icon,
  label,
  value,
  sub,
  tone,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  sub: string;
  tone?: string;
}) {
  return (
    <div className="holo-panel p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-500">{label}</span>
        <span
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-elevated/60 text-gray-400"
          aria-hidden="true"
        >
          {icon}
        </span>
      </div>
      <div className={clsx('mt-2 font-display text-2xl font-semibold leading-none tabular-nums text-gray-50', tone)}>
        {value}
      </div>
      <div className="mt-2 truncate text-[11px] text-gray-500" title={sub}>
        {sub}
      </div>
    </div>
  );
}

export function PosStat({ label, value, tone, title }: { label: string; value: string; tone?: string; title?: string }) {
  return (
    <div className="rounded-lg border border-border/50 bg-base/25 px-2.5 py-2">
      <dt className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">{label}</dt>
      <dd
        className={clsx('mt-0.5 truncate font-mono text-[11.5px] font-semibold tabular-nums text-gray-100', tone)}
        title={title ?? value}
      >
        {value}
      </dd>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Badges                                                             */
/* ------------------------------------------------------------------ */
export function VerdictBadge({ verdict, className }: { verdict: string; className?: string }) {
  const v = (verdict || '').toUpperCase();
  const base =
    'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[9px] font-bold uppercase tracking-[0.12em]';
  if (v === 'APPROVE') {
    return (
      <span className={clsx(base, 'border-accent/40 bg-accent/10 text-accent', className)}>
        <CheckCircle2 size={11} aria-hidden="true" /> Approve
      </span>
    );
  }
  if (v === 'REJECT') {
    return (
      <span className={clsx(base, 'border-danger/40 bg-danger/10 text-danger', className)}>
        <XCircle size={11} aria-hidden="true" /> Reject
      </span>
    );
  }
  return (
    <span className={clsx(base, 'border-warning/40 bg-warning/10 text-warning', className)}>
      <Clock size={11} aria-hidden="true" /> Wait
    </span>
  );
}

export function AIStatusBadge({ candidate }: { candidate: DeskAICandidate }) {
  const base =
    'inline-flex items-center gap-1 whitespace-nowrap font-mono text-[9px] font-semibold uppercase tracking-wider';
  if (!candidate.available || candidate.status === 'unavailable') {
    return (
      <span className={clsx(base, 'text-gray-500')} title={candidate.detail || undefined}>
        <span className="h-1.5 w-1.5 rounded-full bg-gray-600" aria-hidden="true" /> unavailable
      </span>
    );
  }
  if (candidate.status === 'ok') {
    return (
      <span className={clsx(base, 'text-accent')}>
        <span className="h-1.5 w-1.5 rounded-full bg-accent shadow-[0_0_8px_rgb(var(--color-accent)/0.9)]" aria-hidden="true" />{' '}
        healthy
      </span>
    );
  }
  if (candidate.status === 'cooldown') {
    return (
      <span className={clsx(base, 'text-warning')}>
        <Clock size={10} aria-hidden="true" /> cooling {fmtCooldown(candidate.cooldown_seconds)}
      </span>
    );
  }
  if (candidate.status === 'failed') {
    return (
      <span className={clsx(base, 'text-danger')}>
        <XCircle size={10} aria-hidden="true" /> failed
      </span>
    );
  }
  return (
    <span className={clsx(base, 'text-gray-500')}>
      <span className="h-1.5 w-1.5 rounded-full bg-gray-500" aria-hidden="true" /> untested
    </span>
  );
}

export function ScoreBar({ score }: { score: number }) {
  const w = Math.max(0, Math.min(100, Number.isFinite(score) ? score : 0));
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-border/50">
      <div
        className="h-full rounded-full bg-gradient-to-r from-info via-accent to-accent shadow-[0_0_12px_rgb(var(--color-accent)/0.55)]"
        style={{ width: `${Math.max(w, 2)}%` }}
      />
    </div>
  );
}
