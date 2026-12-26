import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from 'react-query';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import {
  ArrowDownRight,
  ArrowUpRight,
  Clock,
  DollarSign,
  Gauge,
  History,
  Layers,
  Orbit,
  Pause,
  Play,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Square,
  Target,
  Timer,
  TrendingUp,
  TriangleAlert,
  Zap,
} from 'lucide-react';
import { apiHelpers } from '../lib/api';
import { Button } from '../components/ui/Button';
import type { DeskAIState, DeskState } from '../types/desk';
import { AICouncilPanel } from './desk/DeskAICouncil';
import { MarketWatch } from './desk/DeskMarketWatch';
import {
  AgentRail,
  DecisionTape,
  EquityPanel,
  OpenPositionCard,
  ScanPanel,
  TradeJournal,
} from './desk/DeskPanels';
import {
  PanelTitle,
  STATUS,
  StatCard,
  errText,
  fmtDuration,
  fmtMultiple,
  hhmm,
  money,
  pct,
  pnlTone,
  signedMoney,
  useServerNow,
} from './desk/deskShared';

const EMPTY_AI: DeskAIState = {
  mode: 'auto',
  primary_id: null,
  allow_fallback: true,
  candidates: [],
  active_chain: [],
  last_review: null,
  review_deadline_seconds: 20,
  per_call_timeout_seconds: 8,
};

const FUND_PRESETS = [
  { label: '$1 → $300', capital: 1, target: 300 },
  { label: '$1k → $10k', capital: 1000, target: 10000 },
  { label: '$1M → $10M', capital: 1000000, target: 10000000 },
];

export default function DeskPage() {
  const qc = useQueryClient();
  const { data, isLoading, isError, error, refetch, isFetching } = useQuery<DeskState>(
    'desk-state',
    async () => (await apiHelpers.getDeskState()).data as DeskState,
    { refetchInterval: 1500, refetchIntervalInBackground: true, staleTime: 0, retry: 1 },
  );

  const [capitalInput, setCapitalInput] = useState<string | null>(null);
  const [targetInput, setTargetInput] = useState<string | null>(null);
  const [tab, setTab] = useState<'overview' | 'trades' | 'markets' | 'council' | 'activity'>('overview');

  const apply = (d: DeskState) => qc.setQueryData<DeskState>('desk-state', d);
  const onErr = (e: unknown) => {
    toast.error(errText(e));
  };

  const startMut = useMutation(
    async (vars: { capital: number; target: number }) =>
      (await apiHelpers.startDesk(vars.capital, vars.target)).data as DeskState,
    {
      onSuccess: (d, vars) => {
        apply(d);
        toast.success(
          `Desk funded with ${money(vars.capital, 2)} paper capital — SCOUT is scanning ${d.meta.universe_size} instruments.`,
        );
      },
      onError: onErr,
    },
  );
  const pauseMut = useMutation(async () => (await apiHelpers.pauseDesk()).data as DeskState, {
    onSuccess: (d) => {
      apply(d);
      toast.success('Desk paused — agents on standby, any open paper position is held at mark.');
    },
    onError: onErr,
  });
  const resumeMut = useMutation(async () => (await apiHelpers.resumeDesk()).data as DeskState, {
    onSuccess: (d) => {
      apply(d);
      toast.success('Desk resumed — agents are back online.');
    },
    onError: onErr,
  });
  const flattenMut = useMutation(async () => (await apiHelpers.flattenDesk()).data as DeskState, {
    onSuccess: (d) => {
      apply(d);
      toast.success('Open paper position flattened at mark.');
    },
    onError: onErr,
  });
  const resetMut = useMutation(async () => (await apiHelpers.resetDesk()).data as DeskState, {
    onSuccess: (d) => {
      apply(d);
      toast.success('Desk session archived — set new paper capital whenever you are ready.');
    },
    onError: onErr,
  });

  const session = data?.session ?? null;
  const meta = data?.meta;
  const activeClock = !!session && (session.status === 'running' || session.status === 'paused');
  const serverNow = useServerNow(data?.server_time, activeClock);

  if (isLoading && !data) {
    return (
      <div className="space-y-4">
        <div className="holo-panel h-[320px] p-6">
          <div className="skeleton h-3 w-40 rounded" />
          <div className="skeleton mt-5 h-12 w-64 rounded" />
          <div className="skeleton mt-5 h-2 w-full rounded" />
          <div className="skeleton mt-6 h-10 w-56 rounded-xl" />
        </div>
        <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="holo-panel h-[116px] p-4">
              <div className="skeleton h-3 w-24 rounded" />
              <div className="skeleton mt-4 h-7 w-28 rounded" />
            </div>
          ))}
        </div>
      </div>
    );
  }

  if ((isError && !data) || !data || !meta) {
    return (
      <div className="holo-panel p-6">
        <PanelTitle icon={<Orbit size={14} />} title="Autonomous Desk" />
        <p className="mt-3 text-sm text-danger">
          Could not load the desk state{error instanceof Error ? `: ${error.message}` : ''}.
        </p>
        <Button variant="secondary" className="mt-4" onClick={() => refetch()}>
          <RefreshCw size={14} aria-hidden="true" /> Retry
        </Button>
      </div>
    );
  }

  const ai = data.ai ?? EMPTY_AI;
  const start = session?.starting_capital ?? meta.default_capital;
  const target = session?.target_equity ?? meta.default_target;
  const equity = session?.equity ?? start;
  const progress = session?.progress_pct ?? 0;
  const status = session?.status ?? null;
  const running = status === 'running';
  const paused = status === 'paused';
  const finished = status === 'goal_hit' || status === 'ended' || status === 'stopped';
  const hasPosition = !!session?.position;
  const busy = startMut.isLoading || resetMut.isLoading;
  const remainingMs = session ? Math.max(0, new Date(session.day_end_at).getTime() - serverNow) : 0;
  const equityDigits = Math.abs(equity) < 10 ? 4 : 2;
  const statusInfo = status ? STATUS[status] : null;
  const universeSize = meta.universe_size ?? meta.universe.length;
  const classCount = meta.asset_classes.length;
  const fundingOpen = !session || finished;

  const capitalText = capitalInput ?? String(meta.default_capital);
  const targetText = targetInput ?? String(meta.default_target);
  const capitalValue = Number(capitalText);
  const targetValue = Number(targetText);
  const validCapital =
    Number.isFinite(capitalValue) && capitalValue >= 1 && capitalValue <= meta.max_capital;
  const validTarget =
    Number.isFinite(targetValue) && targetValue > capitalValue && targetValue <= meta.max_target;
  const fundError = !validCapital
    ? `Capital must be between $1 and ${money(meta.max_capital, 0)}.`
    : !validTarget
      ? `Target must be greater than capital and at most ${money(meta.max_target, 0)}.`
      : null;
  const canFund = !fundError && !busy;

  const feedLabel =
    meta.quote_source === 'binance+yahoo'
      ? 'Binance crypto + Yahoo multi-market'
      : meta.quote_source === 'binance'
        ? 'Binance live quotes'
        : meta.quote_source === 'yahoo'
          ? 'Yahoo multi-market'
          : meta.quote_source === 'mixed'
            ? 'Mixed quote feed'
            : meta.quote_source === 'none'
              ? 'Quotes loading…'
              : `Feed: ${meta.quote_source}`;

  const handleReset = () => {
    if (
      window.confirm(
        'Reset the desk? Any open paper position is closed at mark and the session is archived.',
      )
    ) {
      resetMut.mutate();
    }
  };

  return (
    <div className="relative isolate space-y-4 md:space-y-5">
      {/* Page header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
            <Orbit size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="eyebrow">Autonomous Desk</span>
            <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Paper trading desk</h2>
            <p className="mt-1 max-w-3xl text-sm leading-relaxed text-gray-400">
              Systematic paper trading across {universeSize} instruments and {classCount} markets, with visible
              reasoning, risk-first sizing and an AI review before each entry.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => refetch()}
            loading={isFetching && !isLoading}
            title="Refresh now"
          >
            {!(isFetching && !isLoading) && <RefreshCw size={13} aria-hidden="true" />} Refresh
          </Button>
        </div>
      </div>

      {/* Hero */}
      <section className="holo-panel p-5 md:p-6" aria-labelledby="desk-hero-title">
        <div className="relative z-10 min-w-0 space-y-4">
          <div className="min-w-0 space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              {statusInfo ? (
                <span
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] font-semibold uppercase tracking-[0.14em]',
                    statusInfo.cls,
                  )}
                >
                  <span
                    className={clsx('h-1.5 w-1.5 rounded-full', statusInfo.dot, running && 'animate-pulse')}
                    aria-hidden="true"
                  />
                  {statusInfo.label}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/50 px-2.5 py-1 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-gray-300">
                  <span className="h-1.5 w-1.5 rounded-full bg-gray-500" aria-hidden="true" /> Idle
                </span>
              )}
              <span className="holo-chip">
                <ShieldCheck size={12} className="text-gray-400" aria-hidden="true" /> Paper only
              </span>
              <span className="holo-chip">
                <Radio size={12} className="text-gray-400" aria-hidden="true" /> {feedLabel}
              </span>
              <span className="holo-chip">
                <Layers size={12} className="text-gray-400" aria-hidden="true" /> {universeSize} instruments ·{' '}
                {classCount} markets
              </span>
              <span className="holo-chip">
                <Gauge size={12} className="text-gray-400" aria-hidden="true" /> ≤{meta.risk_per_trade_pct}% risk/trade ·
                up to {meta.max_leverage}× paper · {meta.take_profit_rr}R target
              </span>
            </div>

            <div>
              <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                {session ? 'Paper equity · live mark' : 'Starting paper capital'}
              </div>
              <div className="mt-1 flex flex-wrap items-end gap-x-4 gap-y-2">
                <div
                  id="desk-hero-title"
                  className="font-display text-[40px] font-semibold leading-none tracking-tight tabular-nums text-gray-50 md:text-[44px]"
                >
                  {money(equity, equityDigits)}
                </div>
                {session ? (
                  <div
                    className={clsx(
                      'mb-1 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[11px] font-semibold tabular-nums',
                      session.pnl >= 0
                        ? 'border-accent/35 bg-accent/10 text-accent'
                        : 'border-danger/35 bg-danger/10 text-danger',
                    )}
                  >
                    {session.pnl >= 0 ? (
                      <ArrowUpRight size={13} aria-hidden="true" />
                    ) : (
                      <ArrowDownRight size={13} aria-hidden="true" />
                    )}
                    {signedMoney(session.pnl)} · {pct(session.pnl_pct)}
                  </div>
                ) : (
                  <div className="mb-1 inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/50 px-2.5 py-1 font-mono text-[11px] font-semibold text-gray-300">
                    <Target size={12} className="text-accent" aria-hidden="true" /> Goal {money(target, 2)} ·{' '}
                    {fmtMultiple(target, start)}
                  </div>
                )}
              </div>
            </div>

            {/* Progress to goal */}
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                <span>Start {money(start, 2)}</span>
                <span className="text-gray-300">
                  {progress.toFixed(progress < 1 ? 3 : 2)}% to goal · {fmtMultiple(target, start)}
                </span>
                <span>Target {money(target, 2)}</span>
              </div>
              <div
                className="progress-track !h-2"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(progress)}
                aria-label={`Progress toward the ${money(target, 2)} goal`}
              >
                <div
                  className="progress-fill transition-[width] duration-700 ease-out"
                  style={{ width: `${progress > 0 ? Math.max(progress, 1.2) : 0}%` }}
                />
              </div>
            </div>

            {/* Day clock / end state */}
            {session && activeClock && (
              <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-400">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/40 px-2.5 py-1">
                  <Clock size={12} className="text-accent" aria-hidden="true" /> Ends {hhmm(session.day_end_at)} local
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/40 px-2.5 py-1 text-gray-200">
                  <Timer size={12} className="text-info" aria-hidden="true" />
                  {remainingMs > 0 ? `${fmtDuration(remainingMs)} left` : 'closing…'}
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/40 px-2.5 py-1">
                  Started {hhmm(session.started_at)}
                </span>
              </div>
            )}

            {session?.status === 'goal_hit' && (
              <div className="flex items-start gap-2 rounded-xl border border-accent/40 bg-accent/10 px-3 py-2 text-xs leading-snug text-accent">
                <Zap size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>
                  Goal cleared — the paper desk turned {money(start, 2)} into {money(session.equity)} and stopped. Start a
                  new paper session to run it again; a past result is not a promise of future performance.
                </span>
              </div>
            )}
            {session && (session.status === 'ended' || session.status === 'stopped') && (
              <div className="flex items-start gap-2 rounded-xl border border-border/70 bg-elevated/40 px-3 py-2 text-xs leading-snug text-gray-300">
                <Clock size={14} className="mt-0.5 shrink-0 text-gray-400" aria-hidden="true" />
                <span>
                  Session finished · final paper equity {money(session.equity)} ({signedMoney(session.pnl)},{' '}
                  {pct(session.pnl_pct)}) · {session.end_reason || 'closed'}. The target was a goal, not a guarantee.
                </span>
              </div>
            )}

            {/* Funding / restart */}
            {fundingOpen && (
              <div className="space-y-3">
                <div className="rounded-xl border border-border/50 bg-base/25 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-gray-500">
                      {finished ? 'Fund the next paper session' : 'Fund the paper desk'}
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-[8.5px] uppercase tracking-[0.12em] text-gray-500">Presets</span>
                      {FUND_PRESETS.map((p) => (
                        <button
                          key={p.label}
                          type="button"
                          onClick={() => {
                            setCapitalInput(String(p.capital));
                            setTargetInput(String(p.target));
                          }}
                          className="desk-filter-tab"
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
                    <label className="block" htmlFor="desk-capital-input">
                      <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
                        Paper capital (USD)
                      </span>
                      <div className="relative mt-1">
                        <span className="pointer-events-none absolute inset-y-0 left-2.5 flex items-center font-mono text-[11px] text-gray-500">
                          $
                        </span>
                        <input
                          id="desk-capital-input"
                          type="number"
                          inputMode="decimal"
                          min={1}
                          max={meta.max_capital}
                          step="any"
                          value={capitalText}
                          onChange={(e) => setCapitalInput(e.target.value)}
                          className="desk-input w-full rounded-lg border border-border/70 bg-base/40 py-1.5 pl-5 pr-2.5 font-mono text-[12px] tabular-nums text-gray-100 outline-none"
                        />
                      </div>
                    </label>
                    <label className="block" htmlFor="desk-target-input">
                      <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
                        Paper target (USD)
                      </span>
                      <div className="relative mt-1">
                        <span className="pointer-events-none absolute inset-y-0 left-2.5 flex items-center font-mono text-[11px] text-gray-500">
                          $
                        </span>
                        <input
                          id="desk-target-input"
                          type="number"
                          inputMode="decimal"
                          min={2}
                          max={meta.max_target}
                          step="any"
                          value={targetText}
                          onChange={(e) => setTargetInput(e.target.value)}
                          className="desk-input w-full rounded-lg border border-border/70 bg-base/40 py-1.5 pl-5 pr-2.5 font-mono text-[12px] tabular-nums text-gray-100 outline-none"
                        />
                      </div>
                    </label>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
                    <span>Paper only · $1 – {money(meta.max_capital, 0)} capital</span>
                    <span>Target &gt; capital · up to {money(meta.max_target, 0)}</span>
                    <span>Ends 23:59 local</span>
                  </div>
                  {fundError && <p className="mt-1.5 text-[10.5px] text-warning">{fundError}</p>}
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <Button
                    size="lg"
                    onClick={() => startMut.mutate({ capital: capitalValue, target: targetValue })}
                    loading={startMut.isLoading}
                    disabled={!canFund}
                  >
                    {!startMut.isLoading && <Play size={16} aria-hidden="true" />}{' '}
                    {finished ? 'Start new paper session' : 'Fund paper desk'}
                  </Button>
                  <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                    {money(capitalValue, 2)} paper → {money(targetValue, 2)} goal
                  </span>
                </div>

              </div>
            )}

            {running && (
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" onClick={() => pauseMut.mutate()} loading={pauseMut.isLoading}>
                  {!pauseMut.isLoading && <Pause size={14} aria-hidden="true" />} Pause desk
                </Button>
                {hasPosition && (
                  <Button variant="secondary" onClick={() => flattenMut.mutate()} loading={flattenMut.isLoading}>
                    {!flattenMut.isLoading && <Square size={13} aria-hidden="true" />} Flatten position
                  </Button>
                )}
                <Button variant="ghost" onClick={handleReset} loading={resetMut.isLoading}>
                  {!resetMut.isLoading && <RotateCcw size={14} aria-hidden="true" />} Reset
                </Button>
              </div>
            )}
            {paused && (
              <div className="flex flex-wrap items-center gap-2">
                <Button onClick={() => resumeMut.mutate()} loading={resumeMut.isLoading}>
                  {!resumeMut.isLoading && <Play size={14} aria-hidden="true" />} Resume desk
                </Button>
                {hasPosition && (
                  <Button variant="secondary" onClick={() => flattenMut.mutate()} loading={flattenMut.isLoading}>
                    {!flattenMut.isLoading && <Square size={13} aria-hidden="true" />} Flatten position
                  </Button>
                )}
                <Button variant="ghost" onClick={handleReset} loading={resetMut.isLoading}>
                  {!resetMut.isLoading && <RotateCcw size={14} aria-hidden="true" />} Reset
                </Button>
              </div>
            )}
            {finished && (
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="ghost" onClick={handleReset} loading={resetMut.isLoading}>
                  {!resetMut.isLoading && <RotateCcw size={14} aria-hidden="true" />} Clear result
                </Button>
              </div>
            )}
          </div>
        </div>
      </section>

      {running && !meta.engine_running && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning"
        >
          <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            The desk engine is offline on the server (it runs inside the API process). Restart the API to resume ticking —
            the session and paper position are saved.
          </span>
        </div>
      )}

      {/* Stat cards */}
      <div className="grid grid-cols-2 gap-3 md:gap-4 xl:grid-cols-4">
        <StatCard
          icon={<DollarSign size={14} />}
          label="Paper equity"
          value={money(equity, equityDigits)}
          sub={
            session
              ? `peak ${money(session.peak_equity, equityDigits)} · cash ${money(session.cash, equityDigits)}`
              : 'fund the desk to start'
          }
        />
        <StatCard
          icon={<TrendingUp size={14} />}
          label="Net P&L"
          value={session ? signedMoney(session.pnl) : '—'}
          sub={
            session
              ? `realized ${signedMoney(session.realized_pnl)} · fees ${money(session.fees_paid, 4)}`
              : 'unrealized + realized'
          }
          tone={session ? pnlTone(session.pnl) : 'text-gray-500'}
        />
        <StatCard
          icon={<History size={14} />}
          label="Trades closed"
          value={session ? String(session.trades_count) : '—'}
          sub={session ? `${session.wins}W · ${session.losses}L` : 'round-trips'}
        />
        <StatCard
          icon={<Target size={14} />}
          label="Win rate"
          value={session && session.trades_count > 0 ? `${session.win_rate.toFixed(0)}%` : '—'}
          sub={
            session
              ? session.trades_count > 0
                ? `${session.wins} of ${session.trades_count} closed green`
                : 'no closed trades yet'
              : 'fills are journalled here'
          }
        />
      </div>

      {/* Workspace tabs */}
      <div
        role="tablist"
        aria-label="Desk workspace"
        className="flex items-center gap-1 overflow-x-auto border-b border-border/70"
      >
        {(
          [
            { id: 'overview', label: 'Overview' },
            { id: 'trades', label: 'Trades', badge: data.trades.length },
            { id: 'markets', label: 'Markets', badge: universeSize },
            { id: 'council', label: 'AI Council' },
            { id: 'activity', label: 'Activity', badge: data.events.length },
          ] as const
        ).map((t) => {
          const active = tab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setTab(t.id)}
              className={clsx(
                '-mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
                active ? 'border-accent text-gray-50' : 'border-transparent text-gray-400 hover:text-gray-200',
              )}
            >
              {t.label}
              {'badge' in t && (
                <span className="rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-gray-400">
                  {t.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {tab === 'overview' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="space-y-4 xl:col-span-8 xl:space-y-5">
            <EquityPanel session={session} meta={meta} start={start} equityDigits={equityDigits} />
            <OpenPositionCard session={session} meta={meta} />
          </div>
          <div className="space-y-4 xl:col-span-4 xl:space-y-5">
            <section className="holo-panel p-4 sm:p-5" aria-labelledby="desk-agents-title">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <PanelTitle id="desk-agents-title" icon={<Gauge size={14} />} title="Agents" />
                <span className="holo-chip !py-0.5">{running ? 'online' : paused ? 'standby' : 'idle'}</span>
              </div>
              <AgentRail
                events={data.events}
                running={running}
                phase={running ? 'running' : paused ? 'paused' : session ? 'finished' : 'idle'}
              />
            </section>
          </div>
        </div>
      )}

      {tab === 'trades' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-8">
            <TradeJournal trades={data.trades} />
          </div>
          <div className="xl:col-span-4">
            <OpenPositionCard session={session} meta={meta} />
          </div>
        </div>
      )}

      {tab === 'markets' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-7">
            <ScanPanel
              scan={session?.scan ?? null}
              meta={meta}
              cooldownSeconds={session?.cooldown_seconds ?? 0}
              lastCouncil={session?.last_council ?? null}
            />
          </div>
          <div className="xl:col-span-5">
            <section className="holo-panel p-4 sm:p-5" aria-labelledby="desk-market-title">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <PanelTitle id="desk-market-title" icon={<Layers size={14} />} title="Market watch" />
                <span className="holo-chip !py-0.5">{universeSize} instruments</span>
              </div>
              <MarketWatch quotes={data.quotes} meta={meta} />
            </section>
          </div>
        </div>
      )}

      {tab === 'council' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-8">
            <AICouncilPanel ai={ai} sessionCouncil={session?.last_council ?? null} />
          </div>
          <div className="xl:col-span-4">
            <section className="holo-panel p-4 sm:p-5" aria-labelledby="desk-agents-title-council">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <PanelTitle id="desk-agents-title-council" icon={<Gauge size={14} />} title="Agent activity" />
                <span className="holo-chip !py-0.5">{running ? 'online' : paused ? 'standby' : 'idle'}</span>
              </div>
              <AgentRail
                events={data.events}
                running={running}
                phase={running ? 'running' : paused ? 'paused' : session ? 'finished' : 'idle'}
              />
            </section>
          </div>
        </div>
      )}

      {tab === 'activity' && (
        <section className="holo-panel p-4 sm:p-5" aria-labelledby="desk-tape-title">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <PanelTitle id="desk-tape-title" icon={<History size={14} />} title="Decision tape" />
            <span className="holo-chip !py-0.5">{data.events.length} events</span>
          </div>
          <DecisionTape events={data.events} />
        </section>
      )}

      <p className="flex items-start gap-2 border-t border-border/60 pt-3 text-[11px] leading-relaxed text-gray-500">
        <TriangleAlert size={13} className="mt-0.5 shrink-0 text-gray-500" aria-hidden="true" />
        <span>
          <span className="font-medium text-gray-400">Paper-only simulation.</span> Fees and slippage are modeled per
          asset class; nothing here is investment advice.
        </span>
      </p>
    </div>
  );
}
