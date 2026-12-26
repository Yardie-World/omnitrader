import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import { useMutation, useQuery, useQueryClient } from 'react-query';
import { useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import {
  BrainCircuit,
  Check,
  CircleAlert,
  Clock,
  Info,
  Radio,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  Users,
} from 'lucide-react';
import { apiHelpers } from '../lib/api';
import type {
  CommunityDelegateResult,
  CommunityLimits,
  CommunityOverview,
  CommunityProviderPublic,
  CommunitySessionDetail,
} from '../types/community';
import { Button } from '../components/ui/Button';
import { Input } from '../components/ui/Input';
import { Select } from '../components/ui/Select';
import { Spinner } from '../components/ui/Spinner';
import HiveCanvas from '../features/community/HiveCanvas';
import {
  AgentExplorerPanel,
  BriefPanel,
  ConsensusPanel,
  DelegatesPanel,
  EventTimelinePanel,
  EvidenceTrustPanel,
  GuildBoardPanel,
  HiveCore,
  MethodologyPanel,
  RecentSessionsPanel,
  RunStatusPanel,
} from '../features/community/CommunityPanels';
import {
  INTERVALS,
  PHASES,
  SYMBOL_PATTERN,
  actionBadgeClass,
  extractApiError,
  normalizeSymbol,
  pct,
  phaseIndex,
  phaseLabel,
} from '../features/community/ui';

const HORIZON_OPTIONS = Array.from({ length: 30 }, (_, i) => i + 1);
const QUICK_SYMBOLS = ['AAPL', 'NVDA', 'BTC/USDT', 'EURUSD', '^GSPC'];

function normalizeInterval(raw: string | null): string {
  if (!raw) return '1h';
  const hit = INTERVALS.find((item) => item.value.toLowerCase() === raw.toLowerCase());
  return hit ? hit.value : '1h';
}

function HeroStat({
  label,
  value,
  icon,
  hint,
}: {
  label: string;
  value: string;
  icon: ReactNode;
  hint?: string;
}) {
  return (
    <div className="min-w-0 rounded-lg border border-border/70 bg-base/30 px-3 py-2.5">
      <div className="flex items-center gap-1.5 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
        <span className="shrink-0 text-gray-500">{icon}</span>
        <span className="truncate">{label}</span>
      </div>
      <div className="mt-1 font-display text-xl font-semibold leading-none tabular-nums text-gray-50">{value}</div>
      {hint && <div className="mt-1 truncate font-mono text-[9px] text-gray-500">{hint}</div>}
    </div>
  );
}

interface RunConsoleProps {
  defaultSymbol: string;
  defaultInterval: string;
  limits: CommunityLimits;
  enabled: boolean;
  submitting: boolean;
  runActive: boolean;
  cooldown: number;
  hourlyRemaining: number | null;
  errorMessage: string | null;
  onSubmit: (payload: { symbol: string; interval: string; horizon: number }) => void;
}

function RunConsole({
  defaultSymbol,
  defaultInterval,
  limits,
  enabled,
  submitting,
  runActive,
  cooldown,
  hourlyRemaining,
  errorMessage,
  onSubmit,
}: RunConsoleProps) {
  const [symbol, setSymbol] = useState(defaultSymbol);
  const [interval, setIntervalValue] = useState(defaultInterval);
  const [horizon, setHorizon] = useState(5);
  const [localError, setLocalError] = useState<string | null>(null);

  const hourlyExhausted = hourlyRemaining != null && hourlyRemaining <= 0;
  const blocked = !enabled || submitting || runActive || cooldown > 0 || hourlyExhausted;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const clean = normalizeSymbol(symbol);
    if (!SYMBOL_PATTERN.test(clean)) {
      setLocalError('Enter a valid symbol, e.g. AAPL, BTC/USDT, EURUSD or ^GSPC.');
      return;
    }
    if (!INTERVALS.some((item) => item.value === interval)) {
      setLocalError('Choose a supported interval.');
      return;
    }
    const h = Number(horizon);
    if (!Number.isInteger(h) || h < 1 || h > 30) {
      setLocalError('Choose a horizon between 1 and 30 bars.');
      return;
    }
    setLocalError(null);
    setSymbol(clean);
    onSubmit({ symbol: clean, interval, horizon: h });
  };

  let label: ReactNode;
  if (!enabled) label = 'Community disabled';
  else if (submitting) label = 'Convening…';
  else if (runActive) label = 'Run in progress…';
  else if (cooldown > 0) label = `Next run in ${cooldown}s`;
  else if (hourlyExhausted) label = 'Hourly limit reached';
  else
    label = (
      <>
        <Sparkles size={15} aria-hidden="true" /> Convene the community
      </>
    );

  const message = localError || errorMessage;
  const showRetry = !localError && Boolean(errorMessage) && cooldown > 0 && !/wait/i.test(errorMessage || '');

  return (
    <form
      onSubmit={submit}
      noValidate
      className="rounded-2xl border border-border/60 bg-base/50 p-3.5 backdrop-blur-xl sm:p-4"
      aria-label="Convene the AI community"
    >
      <div className="grid gap-3 sm:grid-cols-2 sm:items-end lg:grid-cols-[minmax(0,1.3fr)_minmax(0,0.7fr)_minmax(0,0.8fr)_auto]">
        <Input
          label="Symbol"
          value={symbol}
          onChange={(e) => {
            setSymbol(e.target.value);
            setLocalError(null);
          }}
          placeholder="AAPL, BTC/USDT, EURUSD…"
          maxLength={24}
          autoComplete="off"
          spellCheck={false}
          aria-label="Symbol to analyze"
          className="font-mono uppercase"
        />
        <div>
          <label
            htmlFor="community-run-interval"
            className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
          >
            Interval
          </label>
          <Select
            id="community-run-interval"
            value={interval}
            onChange={(e) => setIntervalValue(e.target.value)}
          >
            {INTERVALS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label
            htmlFor="community-run-horizon"
            className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
          >
            Horizon
          </label>
          <Select
            id="community-run-horizon"
            value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}
          >
            {HORIZON_OPTIONS.map((h) => (
              <option key={h} value={h}>
                {h} bar{h === 1 ? '' : 's'}
              </option>
            ))}
          </Select>
        </div>
        <div className="sm:col-span-2 lg:col-span-1">
          <Button
            type="submit"
            size="md"
            loading={submitting}
            disabled={blocked}
            className="w-full sm:min-w-[212px] lg:w-auto"
          >
            {label}
          </Button>
        </div>
      </div>

      {message && (
        <div
          role="alert"
          className="mt-3 flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-xs leading-snug text-danger"
        >
          <CircleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            {message}
            {showRetry ? ` Try again in ${cooldown}s.` : ''}
          </span>
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-[10px] text-gray-500">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-mono uppercase tracking-wider">Try</span>
          {QUICK_SYMBOLS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => {
                setSymbol(s);
                setLocalError(null);
              }}
              className="rounded-md border border-border/70 bg-elevated/40 px-2 py-0.5 font-mono text-[10px] text-gray-300 transition-colors hover:border-accent/45 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
            >
              {s}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[9px] uppercase tracking-wider">
          <span className="inline-flex items-center gap-1">
            <Clock size={11} aria-hidden="true" /> Cooldown {limits.cooldown_seconds}s
          </span>
          <span>
            {hourlyRemaining == null ? limits.max_sessions_per_hour : hourlyRemaining} of{' '}
            {limits.max_sessions_per_hour} runs left this hour
          </span>
          <span className="inline-flex items-center gap-1">
            <ShieldCheck size={11} aria-hidden="true" /> Paper-only · research
          </span>
        </div>
      </div>
    </form>
  );
}

export default function CommunityPage() {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const [initialSymbol] = useState(() => {
    const raw = normalizeSymbol(searchParams.get('symbol') || '');
    return SYMBOL_PATTERN.test(raw) ? raw : 'AAPL';
  });
  const [initialInterval] = useState(() => normalizeInterval(searchParams.get('interval')));

  const [pickedId, setPickedId] = useState<string | null>(null);
  const [tab, setTab] = useState<'hive' | 'verdict' | 'agents' | 'session' | 'method'>('hive');
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [hiveReveal, setHiveReveal] = useState<{ id: string; tick: number } | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [cooldownUntil, setCooldownUntil] = useState(0);
  const [cooldown, setCooldown] = useState(0);
  const explorerRef = useRef<HTMLDivElement>(null);

  const overviewQuery = useQuery('community-overview', () => apiHelpers.getCommunityOverview(), {
    refetchInterval: (data) => (data?.data?.active_session ? 3000 : false),
  });
  const overview = (overviewQuery.data?.data ?? undefined) as CommunityOverview | undefined;

  const activeId: string | null = pickedId ?? overview?.active_session?.id ?? overview?.recent?.[0]?.id ?? null;

  const detailQuery = useQuery(
    ['community-session', activeId],
    () => apiHelpers.getCommunitySession(activeId as string),
    {
      enabled: Boolean(activeId),
      staleTime: 0,
      refetchInterval: (data) => {
        const status = data?.data?.status as string | undefined;
        return status === 'queued' || status === 'running' ? 900 : false;
      },
      retry: (failureCount, error: unknown) => {
        const status = (error as { response?: { status?: number } })?.response?.status;
        if (status === 404) return false;
        return failureCount < 1;
      },
    }
  );
  const detail = activeId ? ((detailQuery.data?.data ?? null) as CommunitySessionDetail | null) : null;
  const detailError = detailQuery.isError
    ? extractApiError(detailQuery.error, 'Could not load that community run.')
    : null;

  const createMutation = useMutation(
    (payload: { symbol: string; interval: string; horizon: number }) =>
      apiHelpers.createCommunitySession(payload),
    {
      onSuccess: (res) => {
        const data = res.data as CommunitySessionDetail;
        setSubmitError(null);
        setSelectedAgentId(null);
        setPickedId(data.id);
        queryClient.setQueryData(['community-session', data.id], res);
        const cd = overview?.limits.cooldown_seconds ?? 0;
        if (cd > 0) setCooldownUntil(Date.now() + cd * 1000);
        setSearchParams({ symbol: data.symbol, interval: data.interval }, { replace: true });
        queryClient.invalidateQueries('community-overview');
        toast.success(`${data.symbol} convened — ${data.agent_count} agents reasoning`);
      },
      onError: (err) => {
        const info = extractApiError(err, 'Could not start a community run.');
        setSubmitError(info.message);
        if (info.status === 429 && info.retryAfter && !/hourly/i.test(info.message)) {
          setCooldownUntil(Date.now() + info.retryAfter * 1000);
        }
        toast.error(info.message);
      },
    }
  );

  // Sync the countdown with the server's cooldown clock whenever overview refreshes.
  const serverCooldown = overview?.cooldown_remaining_seconds ?? 0;
  const latestOverviewId = overview?.recent?.[0]?.id ?? null;
  useEffect(() => {
    if (serverCooldown > 0) {
      setCooldownUntil((prev) => Math.max(prev, Date.now() + serverCooldown * 1000));
    }
  }, [serverCooldown, latestOverviewId]);

  // Local 1s countdown ticker for the cooldown window.
  useEffect(() => {
    if (cooldownUntil <= Date.now()) {
      setCooldown(0);
      return;
    }
    let timer = 0;
    const tick = () => {
      const remaining = Math.max(0, Math.ceil((cooldownUntil - Date.now()) / 1000));
      setCooldown(remaining);
      if (remaining <= 0) window.clearInterval(timer);
    };
    tick();
    timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [cooldownUntil]);

  // When the viewed run finishes, refresh overview (recent list, cooldown, hourly quota, active run).
  const detailId = detail?.id ?? null;
  const detailStatus = detail?.status ?? null;
  useEffect(() => {
    if (detailId && (detailStatus === 'completed' || detailStatus === 'failed')) {
      queryClient.invalidateQueries('community-overview');
    }
  }, [detailId, detailStatus, queryClient]);

  const configuredDelegates = useMemo<CommunityDelegateResult[]>(() => {
    const providers = overview?.providers ?? [];
    return providers.map((p: CommunityProviderPublic) => ({
      key: p.key,
      provider: p.provider,
      model: p.model,
      label: p.label,
      source: p.source,
      is_free: p.is_free,
      status: p.status || 'configured',
      latency_ms: null,
      action: null,
      confidence: null,
      rationale: '',
      key_risks: [],
      invalidation: '',
      error: null,
    }));
  }, [overview?.providers]);

  const handleSelectFromHive = useCallback((agentId: string) => {
    setSelectedAgentId(agentId);
    setHiveReveal((prev) => ({ id: agentId, tick: (prev?.tick ?? 0) + 1 }));
    setTab('agents');
    const reduce =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.setTimeout(() => {
      explorerRef.current?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    }, 60);
  }, []);

  if (!overview) {
    if (overviewQuery.isError) {
      const info = extractApiError(overviewQuery.error, 'Could not load the AI Community.');
      return (
        <div className="holo-panel mx-auto max-w-lg p-6 text-center">
          <CircleAlert className="mx-auto text-danger" size={26} aria-hidden="true" />
          <h1 className="mt-3 font-display text-lg font-semibold text-gray-50">AI Community unavailable</h1>
          <p className="mt-1.5 text-xs leading-relaxed text-gray-400">{info.message}</p>
          <Button
            className="mt-4"
            variant="secondary"
            onClick={() => overviewQuery.refetch()}
            loading={overviewQuery.isFetching}
          >
            <RefreshCw size={14} aria-hidden="true" /> Try again
          </Button>
        </div>
      );
    }
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 text-center">
        <Spinner size="lg" />
        <p className="font-mono text-[10px] uppercase tracking-[0.22em] text-gray-500">
          Assembling the AI community…
        </p>
      </div>
    );
  }

  const sessionDelegates = detail?.delegates ?? [];
  const hasSessionDelegates = sessionDelegates.length > 0;
  const fallbackDelegates =
    detail && detail.status === 'completed' && !hasSessionDelegates ? [] : configuredDelegates;
  const panelDelegates = hasSessionDelegates ? sessionDelegates : fallbackDelegates;
  const liveDelegates = Boolean(detail && hasSessionDelegates);

  const detailRunning = detail?.status === 'queued' || detail?.status === 'running';
  const runActive = Boolean(overview.active_session) || detailRunning || createMutation.isLoading;
  const hourlyRemaining = overview.hourly_remaining;
  const running = detail?.status === 'running' || detail?.status === 'queued';
  const completed = detail?.status === 'completed';
  const curIdx = phaseIndex(detail?.phase);
  const agentVotes = detail?.agents ?? [];

  const statusLine = detail
    ? completed
      ? `Complete — consensus ${detail.final_action ?? 'HOLD'} at ${pct(detail.confidence)} model confidence`
      : detail.status === 'failed'
        ? 'Run failed before a verdict was produced'
        : running
          ? `${phaseLabel(detail.phase)} · ${detail.progress}%`
          : detail.status
    : '';
  const detailLoading = Boolean(activeId && detailQuery.isLoading && !detail);

  return (
    <div className="space-y-4 md:space-y-5">
      <section className="holo-panel p-5 sm:p-6" aria-labelledby="community-hero-title">
        <div className="space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-5">
            <div className="max-w-2xl">
              <span className="eyebrow">AI Community</span>
              <h1
                id="community-hero-title"
                className="mt-1.5 font-display text-2xl font-semibold tracking-tight text-gray-50"
              >
                Multi-agent research
              </h1>
              <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-gray-400">
                {overview.agent_count} analyst personas across {overview.guilds.length} guilds and every configured LLM
                delegate review the same market brief, then combine into one auditable verdict.
              </p>
            </div>
            <div className="grid w-full grid-cols-3 gap-2 sm:w-auto sm:shrink-0">
              <HeroStat
                label="Agents"
                value={String(overview.agent_count)}
                icon={<Users size={12} aria-hidden="true" />}
                hint={`${overview.guilds.length} guilds`}
              />
              <HeroStat
                label="LLM delegates"
                value={String(overview.provider_count)}
                icon={<Radio size={12} aria-hidden="true" />}
                hint={
                  overview.free_llm_available
                    ? 'free route'
                    : overview.provider_count === 0
                      ? 'quant only'
                      : 'configured'
                }
              />
              <HeroStat
                label="Runs left"
                value={String(overview.hourly_remaining)}
                icon={<Clock size={12} aria-hidden="true" />}
                hint={`${overview.limits.cooldown_seconds}s cooldown`}
              />
            </div>
          </div>

          {!overview.enabled && (
            <div className="flex items-start gap-2 rounded-lg border border-warning/35 bg-warning/[0.07] px-3 py-2 text-xs leading-snug text-warning">
              <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>
                AI Community is currently disabled on this server (COMMUNITY_ENABLED=false). Existing runs remain
                readable.
              </span>
            </div>
          )}

          <RunConsole
            defaultSymbol={initialSymbol}
            defaultInterval={initialInterval}
            limits={overview.limits}
            enabled={overview.enabled}
            submitting={createMutation.isLoading}
            runActive={runActive}
            cooldown={cooldown}
            hourlyRemaining={hourlyRemaining}
            errorMessage={submitError}
            onSubmit={(payload) => {
              if (createMutation.isLoading) return;
              setSubmitError(null);
              createMutation.mutate(payload);
            }}
          />
        </div>
      </section>

      {detailError && pickedId && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger"
        >
          <CircleAlert size={14} className="shrink-0" aria-hidden="true" />
          <span>Could not load the selected run: {detailError.message}</span>
          <button
            type="button"
            onClick={() => setPickedId(null)}
            className="ml-auto rounded-md border border-danger/40 px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-danger transition-colors hover:bg-danger/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-danger/60"
          >
            Back to latest
          </button>
        </div>
      )}

      <div
        role="tablist"
        aria-label="Community workspace"
        className="flex items-center gap-1 overflow-x-auto border-b border-border/70"
      >
        {(
          [
            { id: 'hive', label: 'Hive' },
            { id: 'verdict', label: 'Verdict' },
            { id: 'agents', label: 'Agents', badge: overview.agent_count },
            { id: 'session', label: 'Session', badge: overview.recent.length },
            { id: 'method', label: 'Method' },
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
              className={`-mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                active ? 'border-accent text-gray-50' : 'border-transparent text-gray-400 hover:text-gray-200'
              }`}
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

      {tab === 'hive' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-8">
            <section className="holo-panel relative overflow-hidden p-4 sm:p-5" aria-labelledby="community-hive-title">
              <div className="mb-2.5 flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <h2
                    id="community-hive-title"
                    className="flex flex-wrap items-center gap-2 font-display text-base font-semibold tracking-tight text-gray-50"
                  >
                    <span
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-elevated/60 text-gray-400"
                      aria-hidden="true"
                    >
                      <BrainCircuit size={15} />
                    </span>
                    The Hive
                    <span className="holo-chip !py-0.5">
                      {overview.agent_count} agents · {overview.guilds.length} guilds
                    </span>
                  </h2>
                  <p className="mt-1 text-[11px] leading-snug text-gray-500">
                    {detail
                      ? `${detail.symbol} · ${detail.interval} · ${detail.horizon_bars}-bar horizon — ${statusLine}`
                      : 'Standby — every guild and configured LLM delegate is shown until you start a run.'}
                  </p>
                </div>
                <div className="flex items-center gap-2 font-mono text-[9px] uppercase tracking-wider">
                  {completed && detail?.final_action ? (
                    <span className={actionBadgeClass(detail.final_action, 'md')}>
                      {detail.final_action} · {pct(detail.confidence)}
                    </span>
                  ) : running ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent/10 px-2.5 py-1 text-accent">
                      <span className="status-dot" aria-hidden="true" /> {phaseLabel(detail?.phase)} · {detail?.progress ?? 0}%
                    </span>
                  ) : detail?.status === 'failed' ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-danger/40 bg-danger/10 px-2.5 py-1 text-danger">
                      <CircleAlert size={11} aria-hidden="true" /> Failed
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-border/70 bg-elevated/50 px-2.5 py-1 text-gray-400">
                      <span className="h-1.5 w-1.5 rounded-full bg-gray-500" aria-hidden="true" /> Standby
                    </span>
                  )}
                </div>
              </div>

              {detail && !detailLoading && (
                <ol className="mb-2.5 flex flex-wrap gap-1.5" aria-label="Community reasoning phases">
                  {PHASES.map((p, i) => {
                    const skipped = completed && p.id === 'synthesis' && !detail.synthesis?.used;
                    const active = running && i === curIdx;
                    const done = completed ? !skipped : running && curIdx >= 0 && i < curIdx;
                    const cls = active
                      ? 'border-accent/60 bg-accent/15 text-accent'
                      : done
                        ? 'border-accent/30 bg-accent/[0.07] text-accent/90'
                        : skipped
                          ? 'border-border/50 bg-transparent text-gray-600'
                          : 'border-border/50 bg-base/30 text-gray-500';
                    return (
                      <li
                        key={p.id}
                        title={skipped ? `${p.label} — skipped (no healthy LLM delegate)` : p.label}
                        className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[9px] uppercase tracking-wider ${cls}`}
                      >
                        {active ? (
                          <span className="status-dot" aria-hidden="true" />
                        ) : done ? (
                          <Check size={10} aria-hidden="true" />
                        ) : (
                          <span className="h-1.5 w-1.5 rounded-full border border-current" aria-hidden="true" />
                        )}
                        {p.short}
                      </li>
                    );
                  })}
                </ol>
              )}

              <div className="relative overflow-hidden rounded-xl border border-border/60 bg-base/35">
                <HiveCanvas
                  roster={overview.roster}
                  guilds={overview.guilds}
                  agents={agentVotes}
                  delegates={panelDelegates}
                  phase={detail?.phase ?? 'idle'}
                  status={detail?.status ?? 'idle'}
                  finalAction={detail?.final_action ?? null}
                  confidence={detail?.confidence ?? null}
                  progress={detail?.progress ?? 0}
                  selectedAgentId={selectedAgentId}
                  onSelectAgent={handleSelectFromHive}
                >
                  <HiveCore
                    detail={detail}
                    agentCount={overview.agent_count}
                    delegateCount={overview.provider_count}
                  />
                </HiveCanvas>
              </div>

              {detail?.status === 'failed' && detail.error && (
                <div
                  role="alert"
                  className="mt-2.5 flex items-start gap-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-[11px] leading-snug text-danger"
                >
                  <CircleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
                  <span>{detail.error}</span>
                </div>
              )}

              <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[10px] text-gray-500">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-accent" aria-hidden="true" /> BUY vote
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-danger" aria-hidden="true" /> SELL vote
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-gray-500" aria-hidden="true" /> HOLD vote
                </span>
                <span className="ml-auto hidden items-center gap-1 sm:inline-flex">
                  <Info size={11} aria-hidden="true" /> Drag to orbit · scroll to zoom · click a node to inspect
                </span>
              </div>
            </section>
          </div>
          <div className="space-y-4 xl:col-span-4 xl:space-y-5">
            {detailLoading ? (
              <div className="holo-panel flex items-center gap-2 p-4 text-xs text-gray-400">
                <Spinner size="sm" /> Loading selected run…
              </div>
            ) : (
              <RunStatusPanel detail={detail} />
            )}
            <DelegatesPanel
              delegates={panelDelegates}
              live={liveDelegates}
              status={detail?.status}
              providerCount={overview.provider_count}
              maxDelegates={overview.limits.max_llm_delegates}
            />
          </div>
        </div>
      )}

      {tab === 'verdict' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-7">
            <ConsensusPanel detail={detail} />
          </div>
          <div className="xl:col-span-5">
            <EvidenceTrustPanel detail={detail} configuredDelegateCount={overview.provider_count} />
          </div>
        </div>
      )}

      {tab === 'agents' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="xl:col-span-5">
            <GuildBoardPanel guilds={overview.guilds} tallies={detail?.consensus?.guilds} />
          </div>
          <div ref={explorerRef} className="scroll-mt-4 xl:col-span-7">
            <AgentExplorerPanel
              roster={overview.roster}
              agents={agentVotes}
              guilds={overview.guilds}
              selectedAgentId={selectedAgentId}
              onSelect={setSelectedAgentId}
              revealRequest={hiveReveal}
            />
          </div>
        </div>
      )}

      {tab === 'session' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:gap-5">
          <div className="space-y-4 xl:col-span-8 xl:space-y-5">
            <BriefPanel summary={detail?.context_summary} />
            <EventTimelinePanel events={detail?.events ?? []} />
          </div>
          <div className="xl:col-span-4">
            <RecentSessionsPanel
              sessions={overview.recent}
              activeId={activeId}
              onSelect={(id) => setPickedId(id)}
            />
          </div>
        </div>
      )}

      {tab === 'method' && (
        <div className="max-w-3xl">
          <MethodologyPanel limits={overview.limits} note={overview.note} />
        </div>
      )}
    </div>
  );
}
