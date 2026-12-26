import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from 'react-query';
import toast from 'react-hot-toast';
import { ShieldCheck, ShieldAlert, Orbit, Lock, Landmark } from 'lucide-react';
import { api } from '../lib/api';
import MetricCard from '../components/dashboard/MetricCard';
import MarketOverview from '../components/dashboard/MarketOverview';
import AgentStatus from '../components/dashboard/AgentStatus';
import RecentTrades from '../components/dashboard/RecentTrades';
import PerformanceChart from '../components/dashboard/PerformanceChart';
import { useAgentStore } from '../stores/agentStore';
import { useAccountStore } from '../stores/accountStore';

export default function DashboardPage() {
  const [metrics, setMetrics] = useState<any[]>([]);
  const { agents, fetchAgents } = useAgentStore();
  const accountMode = useAccountStore((s) => s.mode);
  const accountInfo = useAccountStore((s) => s.info);
  const realReady = !!accountInfo?.real.ready;

  const { data: dashboardData, isLoading } = useQuery(
    'dashboard',
    async () => {
      const res = await api.get('/dashboard/metrics');
      return res.data;
    },
    {
      onError: () => toast.error('Failed to load dashboard data'),
      refetchInterval: 30000,
    }
  );

  // Real market series (SPY as the market proxy) instead of a synthesized point.
  const { data: marketSeries } = useQuery(
    'dashboard-market',
    async () => {
      const res = await api.get('/chart/ohlcv', { params: { symbol: 'SPY', interval: '1d', limit: 90 }, timeout: 45000 });
      const bars = res.data?.bars ?? res.data?.data ?? [];
      return bars.map((b: any) => ({
        date: typeof b.time === 'number' ? new Date(b.time * 1000).toISOString().slice(0, 10) : String(b.time).slice(0, 10),
        close: b.close,
      }));
    },
    { refetchInterval: 60000 }
  );

  const { data: trades } = useQuery(
    'dashboard-trades',
    async () => {
      const res = await api.get('/portfolio/trades');
      return res.data;
    },
    { refetchInterval: 60000 }
  );

  useEffect(() => {
    fetchAgents();
  }, []);

  useEffect(() => {
    if (dashboardData) setMetrics(dashboardData);
  }, [dashboardData]);

  // The SPY closes already loaded for Market Overview also drive the
  // sparklines on the value/P&L cards (last 30 sessions) — one cached feed
  // instead of a second slow upstream fetch on the metrics endpoint.
  const marketSpark = useMemo(() => {
    const series = marketSeries ?? [];
    if (series.length < 2) return [];
    return series.slice(-30).map((d: { close: number }) => Number(d.close));
  }, [marketSeries]);
  const marketSparkLabel = marketSpark.length > 1 ? 'SPY · 30d' : null;

  return (
    <div className="space-y-5">
      <section className="holo-panel p-5 md:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <span className="eyebrow">Overview</span>
            <h1 className="mt-2 font-display text-2xl font-semibold tracking-tight text-gray-50">Market dashboard</h1>
            <p className="mt-1.5 text-sm leading-relaxed text-gray-400">
              Live multi-asset quotes, portfolio performance and AI-assisted signals in one workspace.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/desk"
              className="btn-glow inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium"
            >
              <Orbit size={15} aria-hidden="true" /> Open trading desk
            </Link>
            <Link
              to="/execution"
              className="inline-flex items-center gap-2 rounded-lg border border-border/80 bg-elevated/40 px-3.5 py-2 text-sm text-gray-300 transition hover:border-accent/50 hover:text-gray-100"
            >
              <Landmark size={14} aria-hidden="true" /> Execution
            </Link>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
          {accountMode === 'demo' ? (
            <span className="holo-chip">
              <ShieldCheck size={12} className="text-accent" aria-hidden="true" /> Demo account
            </span>
          ) : realReady ? (
            <span className="holo-chip !border-danger/40 !text-danger">
              <ShieldAlert size={12} aria-hidden="true" /> Real account active
            </span>
          ) : (
            <span className="holo-chip !border-warning/40 !text-warning">
              <Lock size={12} aria-hidden="true" /> Real account locked
            </span>
          )}
          <span className="holo-chip">Multi-asset market data</span>
          <span className="holo-chip">AI signals</span>
          <span className="holo-chip">World news</span>
        </div>
      </section>

      {/* Metrics */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {isLoading && metrics.length === 0
          ? Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="holo-panel h-[168px] p-4">
                <div className="skeleton h-3 w-24 rounded" />
                <div className="skeleton mt-4 h-8 w-32 rounded" />
                <div className="skeleton mt-3 h-3 w-20 rounded" />
                <div className="skeleton mt-5 h-9 w-full rounded-lg" />
              </div>
            ))
          : metrics.map((metric, index) => (
              <MetricCard
                key={index}
                {...metric}
                spark={metric.market_spark ? marketSpark : metric.spark}
                spark_label={metric.market_spark ? marketSparkLabel : metric.spark_label}
              />
            ))}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <PerformanceChart />
        </div>
        <div>
          <AgentStatus agents={agents} />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <MarketOverview data={marketSeries ?? []} />
        <RecentTrades trades={trades ?? []} />
      </div>
    </div>
  );
}
