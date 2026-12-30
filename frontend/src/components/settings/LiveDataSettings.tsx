import { useCallback, useEffect, useState } from 'react';
import { Activity, RefreshCw, Radio, ShieldCheck, TriangleAlert, Wifi, WifiOff } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

interface FeedHealth {
  provider: string;
  connected: boolean;
  interests: number;
  cap: number;
  keys_configured: number;
  keys_available: number;
  last_tick_at: number | null;
  last_error: string | null;
  reconnects: number;
  primary?: string;
  fallbacks?: string[];
  failovers?: number;
}

interface LiveStatus {
  enabled: boolean;
  running: boolean;
  feeds: Record<string, FeedHealth>;
  tick_count: number;
}

interface TapeStatus {
  running: boolean;
  interests: number;
  max_interests: number;
  poll_seconds: number;
  swiss_poll_seconds?: number;
  swissquote_running?: boolean;
  sources: string[];
  swissquote_symbols?: number;
  swissquote_polls?: number;
  swissquote_ticks?: number;
  last_swissquote_ok_at?: number | null;
  swissquote_error?: string | null;
  cnbc_symbols: number;
  gold_symbols: number;
  polls: number;
  ticks: number;
  last_poll_at: number | null;
  last_ok_at: number | null;
  last_error: string | null;
  note?: string;
}

const FEED_META: Record<string, { label: string; free: string; detail: string }> = {
  crypto: {
    label: 'Crypto',
    free: 'Free · keyless',
    detail: 'Binance public WebSocket is primary; Bybit and OKX take over automatically if Binance is blocked or silent.',
  },
  stocks: {
    label: 'US stocks / ETFs',
    free: 'Optional Finnhub key',
    detail: 'Tick-by-tick US trades via Finnhub WebSocket. Without a key the keyless CNBC tape (below) keeps on-screen quotes updating.',
  },
  forex: {
    label: 'Forex & spot metals',
    free: 'Keyless Swissquote BBO (~2s) + optional Twelve Data key',
    detail: 'Spot metals (XAUUSD, XAGUSD, XPTUSD, XPDUSD) and FX pairs stream from Swissquote’s public BBO every ~2s; Twelve Data WebSocket adds vendor ticks when keyed, with CNBC/gold-api as always-on fallbacks.',
  },
};

const TAPE_LABELS: Record<string, string> = {
  swissquote: 'Swissquote public BBO (spot metals + FX, ~2s real-time)',
  cnbc: 'CNBC quote cache (FX, indices, futures, US stocks)',
  goldapi: 'gold-api.com spot metals fallback (XAU/XAG/XPT/XPD)',
};

function ago(ts: number | null | undefined): string {
  if (ts == null) return '—';
  const secs = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (secs < 2) return 'just now';
  if (secs < 60) return `${secs}s ago`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
  return `${Math.floor(secs / 3600)}h ago`;
}

export default function LiveDataSettings() {
  const [live, setLive] = useState<LiveStatus | null>(null);
  const [tape, setTape] = useState<TapeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      const [liveRes, tapeRes] = await Promise.all([
        apiHelpers.getChartLiveStatus(),
        apiHelpers.getChartTapeStatus(),
      ]);
      setLive(liveRes.data as LiveStatus);
      setTape(tapeRes.data as TapeStatus);
      setError(null);
      setUpdatedAt(Date.now());
    } catch {
      setError('Live feed status is unavailable right now.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => {
      if (!document.hidden) void load();
    }, 10000);
    return () => window.clearInterval(id);
  }, [load]);

  const feeds = live?.feeds ?? {};
  const feedOrder = ['crypto', 'stocks', 'forex'].filter((k) => feeds[k]);

  return (
    <div className="space-y-4" data-testid="live-data-settings">
      <Card
        title="Live data feeds"
        right={
          <div className="flex items-center gap-2">
            {live && (
              <Badge variant={live.enabled && live.running ? 'success' : live.enabled ? 'warning' : 'neutral'}>
                {live.enabled ? (live.running ? 'streaming engine running' : 'starting…') : 'live data disabled'}
              </Badge>
            )}
            <Button type="button" variant="secondary" size="sm" loading={loading} onClick={() => void load()}>
              <RefreshCw size={12} aria-hidden="true" /> Refresh
            </Button>
          </div>
        }
      >
        <div className="space-y-3">
          <div className="flex items-start gap-2 rounded-xl border border-accent/30 bg-accent/[0.05] px-3 py-2 text-[11px] leading-relaxed text-gray-300">
            <ShieldCheck size={13} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
            <span>
              Tick streaming is free for crypto (Binance/Bybit/OKX public WebSockets) and works for forex &amp; spot
              metals (XAUUSD, XAGUSD, EURUSD, GBPUSD…) with the keyless Swissquote BBO (~2s) + CNBC/gold-api tape even
              without any API key. Optional free keys (Finnhub, Twelve Data) add direct vendor WebSockets. Tokens and
              keys are never shown here.
            </span>
          </div>

          {error && (
            <div role="alert" className="rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">
              {error}
            </div>
          )}

          {!live && loading && (
            <div className="grid grid-cols-1 gap-2 md:grid-cols-3" aria-busy="true">
              {[0, 1, 2].map((i) => (
                <div key={i} className="skeleton h-32 rounded-xl" />
              ))}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
            {feedOrder.map((key) => {
              const feed = feeds[key];
              const meta = FEED_META[key] ?? { label: key, free: '', detail: '' };
              const connected = !!feed.connected;
              return (
                <div
                  key={key}
                  className="rounded-xl border border-border/60 bg-base/30 p-3.5"
                  data-testid={`live-feed-${key}`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-1.5">
                        {connected ? (
                          <Wifi size={13} className="text-accent" aria-hidden="true" />
                        ) : (
                          <WifiOff size={13} className="text-gray-500" aria-hidden="true" />
                        )}
                        <span className="text-sm font-semibold text-gray-100">{meta.label}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                        {meta.free}
                      </div>
                    </div>
                    <Badge variant={connected ? 'success' : 'neutral'}>{connected ? 'connected' : 'idle'}</Badge>
                  </div>

                  <div className="mt-2.5 flex items-baseline gap-2">
                    <span className="font-mono text-lg font-bold uppercase text-gray-100">{feed.provider}</span>
                    {key === 'crypto' && feed.primary && feed.provider !== feed.primary && (
                      <Badge variant="warning">failover from {feed.primary}</Badge>
                    )}
                  </div>

                  <p className="mt-1.5 text-[11px] leading-relaxed text-gray-500">{meta.detail}</p>

                  <dl className="mt-2.5 space-y-1 font-mono text-[11px]">
                    <div className="flex justify-between gap-2">
                      <dt className="text-gray-500">Watched symbols</dt>
                      <dd className="text-gray-200">
                        {feed.interests} / {feed.cap}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-gray-500">Last tick</dt>
                      <dd className="text-gray-200">{ago(feed.last_tick_at)}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-gray-500">Reconnects</dt>
                      <dd className="text-gray-200">{feed.reconnects}</dd>
                    </div>
                    {key !== 'crypto' && (
                      <div className="flex justify-between gap-2">
                        <dt className="text-gray-500">API keys</dt>
                        <dd className="text-gray-200">
                          {feed.keys_available} / {feed.keys_configured} available
                        </dd>
                      </div>
                    )}
                    {key === 'crypto' && (
                      <>
                        <div className="flex justify-between gap-2">
                          <dt className="text-gray-500">Failover venues</dt>
                          <dd className="text-gray-200">{(feed.fallbacks || []).join(' / ') || '—'}</dd>
                        </div>
                        <div className="flex justify-between gap-2">
                          <dt className="text-gray-500">Failovers taken</dt>
                          <dd className="text-gray-200">{feed.failovers ?? 0}</dd>
                        </div>
                      </>
                    )}
                  </dl>

                  {feed.last_error && (
                    <div className="mt-2 flex items-center gap-1.5 font-mono text-[10px] text-warning">
                      <TriangleAlert size={11} aria-hidden="true" /> last error: {feed.last_error}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {live && (
            <div className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
              {live.tick_count} symbols in the in-memory tick store
            </div>
          )}
        </div>
      </Card>

      <Card
        title="Keyless fallback tape"
        right={
          <div className="flex items-center gap-2">
            {tape && (
              <Badge variant={tape.running ? 'success' : 'neutral'}>{tape.running ? 'polling' : 'idle'}</Badge>
            )}
            <Activity size={15} className="text-accent" aria-hidden="true" />
          </div>
        }
      >
        {!tape && loading && <div className="skeleton h-24 rounded-xl" aria-busy="true" />}
        {tape && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              {(tape.sources || []).map((source) => (
                <Badge key={source} variant="info">
                  <Radio size={10} aria-hidden="true" /> {TAPE_LABELS[source] ?? source}
                </Badge>
              ))}
              <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                FX/metals every {tape.swiss_poll_seconds ?? 2}s · CNBC/gold-api every {tape.poll_seconds}s · only symbols
                on screen
              </span>
            </div>
            <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              {[
                ['Watched', `${tape.interests} / ${tape.max_interests}`],
                ['Swissquote symbols', String(tape.swissquote_symbols ?? 0)],
                ['Swissquote ticks', String(tape.swissquote_ticks ?? 0)],
                ['Swiss shows last OK', ago(tape.last_swissquote_ok_at)],
                ['CNBC symbols', String(tape.cnbc_symbols)],
                ['Gold symbols', String(tape.gold_symbols)],
                ['Ticks stored', String(tape.ticks)],
                ['Last OK', ago(tape.last_ok_at)],
              ].map(([label, value]) => (
                <div key={label} className="rounded-lg border border-border/60 bg-base/30 px-2.5 py-2">
                  <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
                  <div className="mt-0.5 font-mono text-xs font-semibold text-gray-100">{value}</div>
                </div>
              ))}
            </dl>
            {tape.last_error && (
              <div className="font-mono text-[10px] text-warning">last error: {tape.last_error}</div>
            )}
            {tape.swissquote_error && (
              <div className="font-mono text-[10px] text-warning">Swissquote error: {tape.swissquote_error}</div>
            )}
            {tape.note && <p className="text-[11px] leading-relaxed text-gray-500">{tape.note}</p>}
          </div>
        )}
        {updatedAt && (
          <p className="mt-2 font-mono text-[10px] uppercase tracking-wider text-gray-500">
            auto-refreshes every 10s while this tab is visible · updated {new Date(updatedAt).toLocaleTimeString()}
          </p>
        )}
      </Card>
    </div>
  );
}
