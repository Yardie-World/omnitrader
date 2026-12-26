import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { clsx } from 'clsx';
import {
  AlertTriangle,
  Clock,
  ExternalLink,
  Flame,
  Globe2,
  Info,
  Landmark,
  Newspaper,
  Radio,
  RefreshCw,
  Swords,
  WifiOff,
} from 'lucide-react';
import { api } from '../../lib/api';
import type { WorldNewsOverview, WorldNewsTabId } from '../../types/worldNews';
import { formatDateTime, safeHttpUrl, timeAgo } from './worldNewsUtils';
import { Button } from '../ui/Button';
import { Spinner } from '../ui/Spinner';
import NewsFeedView from './NewsFeedView';
import EventsView from './EventsView';
import ConflictsView from './ConflictsView';
import BroadcastsView from './BroadcastsView';
import CountryRiskView from './CountryRiskView';

const AUTO_REFRESH_MS = 60_000;
const CLOCK_TICK_MS = 30_000;

interface TabDef {
  id: WorldNewsTabId;
  label: string;
  icon: typeof Newspaper;
}

const TABS: TabDef[] = [
  { id: 'news', label: 'Global News', icon: Newspaper },
  { id: 'events', label: 'World Events', icon: AlertTriangle },
  { id: 'conflicts', label: 'Conflict Zones', icon: Swords },
  { id: 'broadcasts', label: 'Live Broadcasts', icon: Radio },
  { id: 'risk', label: 'Country Risk', icon: Landmark },
];

interface StatDef {
  key: string;
  tab: WorldNewsTabId;
  label: string;
  value: string;
  sub: string;
  icon: typeof Newspaper;
  tone: string;
}

function describeError(err: unknown): string {
  if (typeof err === 'object' && err !== null) {
    const maybe = err as {
      code?: string;
      message?: string;
      response?: { status?: number; data?: { detail?: unknown } };
    };
    const detail = maybe.response?.data?.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (maybe.code === 'ECONNABORTED') {
      return 'The request timed out. The backend may be busy or OSIRIS is slow to respond.';
    }
    if (!maybe.response) {
      return 'Could not reach the OmniTrader API. Check that the backend is running.';
    }
    if (maybe.response.status) return `The request failed (HTTP ${maybe.response.status}).`;
    if (maybe.message) return maybe.message;
  }
  return 'Failed to load World News.';
}

function WorldNewsSkeleton() {
  return (
    <div className="space-y-4" data-testid="world-news-loading">
      <div className="flex items-start gap-3">
        <div className="h-11 w-11 animate-pulse rounded-xl bg-elevated" />
        <div className="space-y-2">
          <div className="h-5 w-40 animate-pulse rounded bg-elevated" />
          <div className="h-3 w-72 max-w-full animate-pulse rounded bg-elevated" />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
        {Array.from({ length: 6 }).map((_, index) => (
          <div key={index} className="h-24 animate-pulse rounded-xl border border-border bg-surface" />
        ))}
      </div>
      <div className="h-10 w-full animate-pulse rounded-lg bg-surface" />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, index) => (
            <div key={index} className="h-36 animate-pulse rounded-xl border border-border bg-surface" />
          ))}
        </div>
        <div className="hidden h-72 animate-pulse rounded-xl border border-border bg-surface xl:block" />
      </div>
      <div className="flex items-center justify-center gap-2 text-xs text-gray-500">
        <Spinner size="sm" /> Loading global feeds from OSIRIS…
      </div>
    </div>
  );
}

export default function WorldNews() {
  const [overview, setOverview] = useState<WorldNewsOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<WorldNewsTabId>('news');
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [lastLoadedAt, setLastLoadedAt] = useState(0);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  const load = useCallback(async (mode: 'initial' | 'manual' | 'auto' = 'auto') => {
    if (inFlight.current) return;
    inFlight.current = true;
    if (mode === 'initial') setLoading(true);
    if (mode === 'manual') setRefreshing(true);
    try {
      const res = await api.get<WorldNewsOverview>('/world-news/overview', { timeout: 30000 });
      if (!mounted.current) return;
      setOverview(res.data);
      setError('');
      setLastLoadedAt(Date.now());
      setNowMs(Date.now());
    } catch (err) {
      if (!mounted.current) return;
      setError(describeError(err));
    } finally {
      inFlight.current = false;
      if (mounted.current) {
        setLoading(false);
        if (mode === 'manual') setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load('initial');
    const refreshTimer = window.setInterval(() => {
      void load('auto');
    }, AUTO_REFRESH_MS);
    const tickTimer = window.setInterval(() => setNowMs(Date.now()), CLOCK_TICK_MS);
    return () => {
      mounted.current = false;
      window.clearInterval(refreshTimer);
      window.clearInterval(tickTimer);
    };
  }, [load]);

  const counts = useMemo<Record<WorldNewsTabId, number | null>>(() => {
    if (!overview) {
      return { news: null, events: null, conflicts: null, broadcasts: null, risk: null };
    }
    return {
      news: overview.news.available ? overview.news.summary.total : null,
      events: overview.events.available ? overview.events.summary.total : null,
      conflicts: overview.conflicts.available ? overview.conflicts.summary.total : null,
      broadcasts: overview.broadcasts.available ? overview.broadcasts.summary.total : null,
      risk: overview.country_risk.available ? overview.country_risk.items.length : null,
    };
  }, [overview]);

  const staleNames = useMemo(() => {
    if (!overview) return [];
    const names: string[] = [];
    if (overview.news.available && overview.news.stale) names.push('Global News');
    if (overview.events.available && overview.events.stale) names.push('World Events');
    if (overview.conflicts.available && overview.conflicts.stale) names.push('Conflict Zones');
    if (overview.broadcasts.available && overview.broadcasts.stale) names.push('Live Broadcasts');
    if (overview.country_risk.available && overview.country_risk.stale) names.push('Country Risk');
    return names;
  }, [overview]);

  const handleRefresh = useCallback(() => {
    void load('manual');
  }, [load]);

  if (!overview) {
    if (loading) return <WorldNewsSkeleton />;
    return (
      <div className="mx-auto max-w-xl py-16" data-testid="world-news-page">
        <div className="flex flex-col items-center gap-3 rounded-xl border border-border bg-surface p-8 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-danger/10 text-danger">
            <WifiOff size={22} />
          </div>
          <h1 className="text-lg font-bold text-gray-100">World News is unavailable</h1>
          <p className="text-sm leading-relaxed text-gray-400">
            {error || 'Could not load the World News feeds.'}
          </p>
          <Button
            onClick={() => {
              setError('');
              void load('initial');
            }}
            data-testid="world-news-retry"
          >
            Try again
          </Button>
        </div>
      </div>
    );
  }

  const { news, events, conflicts, broadcasts, country_risk: risk, attribution } = overview;
  const attributionUrl = safeHttpUrl(attribution.url) || 'https://osirisai.live';
  const topRisk = risk.available ? risk.items[0] : undefined;

  const stats: StatDef[] = [
    {
      key: 'headlines',
      tab: 'news',
      label: 'Global headlines',
      value: news.available ? String(news.summary.total) : '—',
      sub: news.available ? `${news.summary.sources} OSINT channels` : 'Feed unavailable',
      icon: Newspaper,
      tone: 'bg-info/10 text-info',
    },
    {
      key: 'high-risk',
      tab: 'news',
      label: 'High keyword risk',
      value: news.available ? String(news.summary.high_risk) : '—',
      sub: 'score ≥ 7/10 · keyword count',
      icon: Flame,
      tone: 'bg-danger/10 text-danger',
    },
    {
      key: 'events',
      tab: 'events',
      label: 'Hazard events',
      value: events.available ? String(events.summary.total) : '—',
      sub: events.available ? `${events.summary.orange_or_higher} orange+ alerts` : 'Feed unavailable',
      icon: AlertTriangle,
      tone: 'bg-warning/10 text-warning',
    },
    {
      key: 'conflicts',
      tab: 'conflicts',
      label: 'Conflict zones',
      value: conflicts.available ? String(conflicts.summary.total) : '—',
      sub: conflicts.available
        ? `${conflicts.summary.active_warzones} war · ${conflicts.summary.total_headlines} headlines`
        : 'Feed unavailable',
      icon: Swords,
      tone: 'bg-danger/10 text-danger',
    },
    {
      key: 'broadcasts',
      tab: 'broadcasts',
      label: 'Live broadcasts',
      value: broadcasts.available ? String(broadcasts.summary.total) : '—',
      sub: broadcasts.available
        ? `${new Set(broadcasts.items.map((item) => item.category).filter(Boolean)).size} categories`
        : 'Feed unavailable',
      icon: Radio,
      tone: 'bg-purple/10 text-purple',
    },
    {
      key: 'risk',
      tab: 'risk',
      label: 'Country risk',
      value: risk.available ? String(risk.items.length) : '—',
      sub: risk.available
        ? topRisk
          ? `Top: ${topRisk.code} ${topRisk.risk_score} · ${topRisk.risk_level.toLowerCase()}`
          : 'No countries'
        : 'Feed unavailable',
      icon: Landmark,
      tone: 'bg-accent/10 text-accent',
    },
  ];

  return (
    <div className="space-y-4" data-testid="world-news-page">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <div className="flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-xl border border-accent/30 bg-accent/10 text-accent">
            <Globe2 size={22} />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold tracking-tight text-gray-100">World News</h1>
              <span className="rounded-full border border-border bg-elevated px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-gray-400">
                OSIRIS · MIT
              </span>
              {overview.stale && (
                <span className="rounded-full border border-warning/40 bg-warning/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-warning">
                  Cached copy
                </span>
              )}
            </div>
            <p className="mt-1 max-w-3xl text-xs leading-relaxed text-gray-500">
              Global OSINT headlines, geocoded hazard events, conflict zones, live broadcasts and country
              risk — aggregated from the open-source{' '}
              <a
                href={attributionUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="font-semibold text-accent hover:underline"
              >
                OSIRIS
              </a>{' '}
              platform (public, keyless API). Auto-refreshes every 60 seconds.
            </p>
          </div>
        </div>
        <div className="flex flex-shrink-0 items-center gap-2 sm:pl-4">
          <span
            className="text-[11px] text-gray-500"
            data-testid="world-news-updated"
            title={
              overview.fetched_at ? `Overview assembled ${formatDateTime(overview.fetched_at)}` : undefined
            }
          >
            {lastLoadedAt
              ? `Updated ${timeAgo(new Date(lastLoadedAt).toISOString(), nowMs)}`
              : 'Not updated yet'}
          </span>
          <Button
            variant="secondary"
            size="sm"
            className="inline-flex items-center gap-1.5"
            onClick={handleRefresh}
            loading={refreshing}
            data-testid="world-news-refresh"
            title="Refresh all feeds now (auto-refreshes every 60s)"
          >
            {!refreshing && <RefreshCw size={13} />}
            Refresh
          </Button>
        </div>
      </header>

      {error && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning"
          data-testid="world-news-error-banner"
        >
          <span className="inline-flex items-start gap-2">
            <Info size={14} className="mt-0.5 flex-shrink-0" />
            <span>Refresh failed — showing the last loaded data. {error}</span>
          </span>
          <button
            type="button"
            onClick={handleRefresh}
            className="font-bold underline hover:no-underline"
          >
            Retry
          </button>
        </div>
      )}

      {staleNames.length > 0 && (
        <div
          className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-warning"
          data-testid="world-news-stale-banner"
        >
          <Clock size={14} className="mt-0.5 flex-shrink-0" />
          <span>
            Upstream refresh failed for {staleNames.join(', ')} — showing the last good cached copy.
          </span>
        </div>
      )}

      {!overview.available && (
        <div
          className="flex items-start gap-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger"
          data-testid="world-news-all-unavailable"
        >
          <WifiOff size={14} className="mt-0.5 flex-shrink-0" />
          <span>
            All OSIRIS feeds are unavailable right now. The sections below will recover automatically
            when upstream responds.
          </span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
        {stats.map((stat) => (
          <button
            key={stat.key}
            type="button"
            onClick={() => setTab(stat.tab)}
            data-testid={`world-news-stat-${stat.key}`}
            title={`Open ${stat.label}`}
            className={clsx(
              'flex flex-col rounded-xl border bg-surface p-3 text-left transition',
              tab === stat.tab ? 'border-accent/50' : 'border-border hover:border-gray-500',
            )}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-[11px] font-semibold uppercase tracking-wide text-gray-500">
                {stat.label}
              </span>
              <span className={clsx('flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg', stat.tone)}>
                <stat.icon size={14} />
              </span>
            </div>
            <span className="mt-1.5 text-2xl font-bold leading-none tabular-nums text-gray-100">
              {stat.value}
            </span>
            <span className="mt-1 truncate text-[10px] text-gray-500" title={stat.sub}>
              {stat.sub}
            </span>
          </button>
        ))}
      </div>

      <div
        className="flex items-center gap-1 overflow-x-auto border-b border-border"
        role="tablist"
        aria-label="World News sections"
      >
        {TABS.map((item) => {
          const active = tab === item.id;
          const count = counts[item.id];
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`world-news-tab-${item.id}`}
              onClick={() => setTab(item.id)}
              className={clsx(
                '-mb-px inline-flex flex-shrink-0 items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-semibold transition',
                active
                  ? 'border-accent text-accent'
                  : 'border-transparent text-gray-400 hover:text-gray-100',
              )}
            >
              <item.icon size={14} />
              {item.label}
              {count !== null && (
                <span
                  className={clsx(
                    'rounded-full px-1.5 py-0.5 text-[10px] font-bold tabular-nums',
                    active ? 'bg-accent/15 text-accent' : 'bg-elevated text-gray-500',
                  )}
                >
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div role="tabpanel" data-testid={`world-news-panel-${tab}`} className="min-w-0">
        {tab === 'news' && <NewsFeedView section={news} onRetry={handleRefresh} nowMs={nowMs} />}
        {tab === 'events' && <EventsView section={events} onRetry={handleRefresh} />}
        {tab === 'conflicts' && <ConflictsView section={conflicts} onRetry={handleRefresh} />}
        {tab === 'broadcasts' && <BroadcastsView section={broadcasts} onRetry={handleRefresh} />}
        {tab === 'risk' && <CountryRiskView section={risk} onRetry={handleRefresh} />}
      </div>

      <footer
        className="flex flex-col gap-2 rounded-xl border border-border bg-surface/60 px-4 py-3 text-[11px] leading-relaxed text-gray-500 sm:flex-row sm:items-start sm:justify-between"
        data-testid="world-news-attribution"
      >
        <div className="flex items-start gap-2">
          <Info size={13} className="mt-0.5 flex-shrink-0 text-gray-500" />
          <p className="max-w-4xl">
            <span className="font-semibold text-gray-300">Source: {attribution.name}</span>{' '}
            {attribution.license ? `(${attribution.license} licensed, public keyless API)` : ''} —{' '}
            <a
              href={attributionUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent hover:underline"
            >
              osirisai.live
            </a>
            . {attribution.note}
          </p>
        </div>
        <a
          href={attributionUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex flex-shrink-0 items-center gap-1 font-semibold text-accent hover:underline"
        >
          Open OSIRIS <ExternalLink size={11} />
        </a>
      </footer>
    </div>
  );
}
