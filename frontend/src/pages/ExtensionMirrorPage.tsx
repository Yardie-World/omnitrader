import { useEffect, useMemo, useRef, useState } from 'react';
import { Radio, Video, WifiOff } from 'lucide-react';
import { Card } from '../components/ui/Card';

type MirrorQuote = {
  price?: number | null;
  bid?: number | null;
  ask?: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  prev_close?: number | null;
  change?: number | null;
  change_pct?: number | null;
  volume?: number | null;
  ts?: number | null;
  updated_at?: number | null;
  via?: string;
  source_text?: string;
  received_at?: number;
  symbol?: string;
};

type MirrorBar = {
  ts: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  tf: string;
  received_at: number;
  via?: string;
  source_text?: string;
};

type MirrorSource = {
  tab_id: number;
  first_at: number;
  updated_at: number;
  connected?: boolean;
  adapter: string;
  adapter_label: string;
  page_host: string;
  page_url: string;
  page_title: string;
  chart_symbol: string;
  chart_tf: string;
  quote: MirrorQuote | null;
  ticks: MirrorQuote[];
  bars: Record<string, MirrorBar>;
  bar_events: MirrorBar[];
  events: number;
};

type MirrorStream = {
  sources: MirrorSource[];
  ts?: number;
};

type ConnectionState = 'connecting' | 'connected' | 'not_connected';

function postToExtension(payload: Record<string, unknown>) {
  try {
    window.postMessage(payload, window.location.origin);
  } catch {
    try {
      window.postMessage(payload, '*');
    } catch {
      /* ignore */
    }
  }
}

function quotePrice(q: MirrorQuote | null | undefined): number | null {
  if (!q) return null;
  if (typeof q.price === 'number' && Number.isFinite(q.price) && q.price > 0) return q.price;
  const bid = typeof q.bid === 'number' && Number.isFinite(q.bid) && q.bid > 0 ? q.bid : null;
  const ask = typeof q.ask === 'number' && Number.isFinite(q.ask) && q.ask > 0 ? q.ask : null;
  if (bid !== null && ask !== null) return (bid + ask) / 2;
  return bid ?? ask ?? null;
}

function priceDigits(value: number | null | undefined): number {
  if (value == null || !Number.isFinite(value)) return 2;
  const abs = Math.abs(value);
  if (abs < 1) return 5;
  if (abs < 10) return 4;
  return 2;
}

function fmtPrice(value: number | null | undefined, digits?: number): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const d = digits ?? priceDigits(value);
  return value.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtSigned(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(digits)}`;
}

function fmtPct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(2)}%`;
}

function fmtClock(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms <= 0) return '—';
  return new Date(ms).toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function fmtDuration(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function fmtHostQuoteTime(q: MirrorQuote | null | undefined): string {
  if (!q) return '—';
  const stamp = q.updated_at ?? q.ts;
  if (stamp == null || !Number.isFinite(stamp) || stamp <= 0) return '—';
  return fmtClock(stamp * 1000);
}

function fmtBarTime(tsSec: number, tf: string): string {
  if (!Number.isFinite(tsSec) || tsSec <= 0) return '—';
  const d = new Date(tsSec * 1000);
  if (tf === '1d' || tf === '1w' || tf === '1M') {
    return d.toLocaleDateString([], { year: 'numeric', month: 'short', day: '2-digit' });
  }
  return d.toLocaleString([], { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function fmtAge(ms: number): string {
  if (ms < 1000) return `${Math.max(0, Math.round(ms))} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)}m ${Math.floor((ms % 60_000) / 1000)}s`;
  return `${Math.floor(ms / 3_600_000)}h ${Math.floor((ms % 3_600_000) / 60_000)}m`;
}

function LiveTickChart({ ticks }: { ticks: MirrorQuote[] }) {
  const points = ticks
    .map((t) => ({ x: typeof t.received_at === 'number' && t.received_at > 0 ? t.received_at : 0, y: quotePrice(t) }))
    .filter((p): p is { x: number; y: number } => typeof p.y === 'number');

  if (!points.length) {
    return (
      <div
        className="flex h-60 items-center justify-center rounded-lg border border-dashed border-border/70 text-sm text-gray-500"
        data-testid="mirror-chart-empty"
      >
        Waiting for live ticks from the host page…
      </div>
    );
  }

  const W = 800;
  const H = 240;
  const PAD = 12;
  const ys = points.map((p) => p.y);
  const actualMin = Math.min(...ys);
  const actualMax = Math.max(...ys);
  let min = actualMin;
  let max = actualMax;
  if (max - min < 1e-9) {
    const pad = Math.max(Math.abs(max) * 0.0005, 0.01);
    min -= pad;
    max += pad;
  } else {
    const pad = (max - min) * 0.08;
    min -= pad;
    max += pad;
  }
  const x0 = points[0].x;
  const x1 = points[points.length - 1].x;
  const xy = points.map((p, i) => {
    const x =
      points.length === 1
        ? W - PAD
        : x1 > x0
          ? PAD + ((p.x - x0) / (x1 - x0)) * (W - 2 * PAD)
          : PAD + (i / (points.length - 1)) * (W - 2 * PAD);
    const y = H - PAD - ((p.y - min) / (max - min)) * (H - 2 * PAD);
    return [x, y];
  });
  const line = xy.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area =
    `M ${xy[0][0].toFixed(1)} ${H - PAD} L ` +
    xy.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(' L ') +
    ` L ${xy[xy.length - 1][0].toFixed(1)} ${H - PAD} Z`;
  const up = points.length > 1 ? points[points.length - 1].y >= points[0].y : true;
  const stroke = up ? '#34d399' : '#fb7185';
  const fill = up ? 'rgba(52, 211, 153, 0.14)' : 'rgba(251, 113, 133, 0.14)';
  const last = xy[xy.length - 1];

  return (
    <div className="relative h-60 w-full" data-testid="mirror-chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-full w-full overflow-visible">
        {[0.25, 0.5, 0.75].map((f) => (
          <line
            key={f}
            x1={PAD}
            x2={W - PAD}
            y1={PAD + (H - 2 * PAD) * f}
            y2={PAD + (H - 2 * PAD) * f}
            stroke="rgba(148, 163, 184, 0.14)"
            strokeDasharray="3 5"
          />
        ))}
        <path d={area} fill={fill} />
        {points.length > 1 && (
          <polyline
            points={line}
            fill="none"
            stroke={stroke}
            strokeWidth="2"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        )}
        <circle cx={last[0]} cy={last[1]} r="4" fill={stroke} stroke="#0b0f17" strokeWidth="1.5" />
      </svg>
      <div className="pointer-events-none absolute left-2 top-1 text-[10px] tabular-nums text-gray-500">
        {points.length} live ticks
      </div>
      <div className="pointer-events-none absolute right-2 top-1 text-[10px] tabular-nums text-gray-500">
        high {fmtPrice(actualMax)}
      </div>
      <div className="pointer-events-none absolute bottom-1 right-2 text-[10px] tabular-nums text-gray-500">
        low {fmtPrice(actualMin)}
      </div>
    </div>
  );
}

export default function ExtensionMirrorPage() {
  const [connection, setConnection] = useState<ConnectionState>('connecting');
  const [stream, setStream] = useState<MirrorStream>({ sources: [] });
  const [now, setNow] = useState<number>(() => Date.now());
  const [selectedTabId, setSelectedTabId] = useState<number | null>(null);
  const lastSeenRef = useRef<number>(0);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window) return;
      const data = event.data as { __otMirror?: string; stream?: MirrorStream } | null;
      if (!data || typeof data !== 'object') return;
      if (data.__otMirror === 'stream' && data.stream && Array.isArray(data.stream.sources)) {
        lastSeenRef.current = Date.now();
        setConnection('connected');
        setStream(data.stream);
      } else if (data.__otMirror === 'disconnected') {
        setConnection((prev) => (prev === 'connected' ? 'connecting' : prev));
      }
    };
    const subscribe = () => postToExtension({ __otMirror: 'subscribe' });
    const onVisibility = () => {
      if (document.visibilityState === 'visible') subscribe();
    };
    window.addEventListener('message', onMessage);
    document.addEventListener('visibilitychange', onVisibility);
    subscribe();
    const heartbeat = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (Date.now() - lastSeenRef.current > 3000) {
        setConnection((prev) => (prev === 'connected' || prev === 'connecting' ? 'not_connected' : prev));
      }
      subscribe();
    }, 1200);
    const clock = window.setInterval(() => setNow(Date.now()), 300);
    return () => {
      window.removeEventListener('message', onMessage);
      document.removeEventListener('visibilitychange', onVisibility);
      window.clearInterval(heartbeat);
      window.clearInterval(clock);
      postToExtension({ __otMirror: 'unsubscribe' });
    };
  }, []);

  const sources = stream.sources;
  const source = useMemo(() => {
    if (!sources.length) return null;
    return sources.find((s) => s.tab_id === selectedTabId) ?? sources[0];
  }, [sources, selectedTabId]);

  const quote = source?.quote ?? null;
  const price = quotePrice(quote);
  const ticks = source?.ticks ?? [];
  const lastTick = ticks.length ? ticks[ticks.length - 1] : null;
  const prevTick = ticks.length > 1 ? ticks[ticks.length - 2] : null;
  const lastTickPrice = quotePrice(lastTick);
  const prevTickPrice = quotePrice(prevTick);
  const tickDelta = lastTickPrice != null && prevTickPrice != null ? lastTickPrice - prevTickPrice : null;
  const change = quote?.change ?? (tickDelta != null ? tickDelta : null);
  const changePct = quote?.change_pct ?? null;
  const colorClass =
    change == null || change === 0 ? 'text-gray-100' : change > 0 ? 'text-emerald-400' : 'text-rose-400';
  const bid = quote?.bid ?? null;
  const ask = quote?.ask ?? null;
  const ageMs = source ? Math.max(0, now - source.updated_at) : 0;
  const isConnected = connection === 'connected';
  const hostTabConnected = Boolean(source && source.connected !== false);
  const isLive = isConnected && Boolean(source) && hostTabConnected && ageMs <= 5000;
  const isOffline = Boolean(source) && !hostTabConnected;
  const elapsedMs = source ? Math.max(0, now - source.first_at) : 0;
  const latestBars = Object.values(source?.bars ?? {}).sort((a, b) => b.received_at - a.received_at);
  const recentBarEvents = (source?.bar_events ?? []).slice().reverse().slice(0, 30);
  const recentTicks = ticks.slice().reverse().slice(0, 40);

  return (
    <div className="space-y-4" data-testid="extension-live-mirror">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="relative flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-xl border border-rose-500/40 bg-rose-500/10 text-rose-400">
            <Video size={20} aria-hidden="true" />
            {isLive && (
              <span className="absolute -right-1 -top-1 h-2.5 w-2.5 animate-pulse rounded-full bg-rose-500 ring-2 ring-surface" />
            )}
          </div>
          <div>
            <h1 className="font-display text-xl font-semibold tracking-tight text-gray-50">
              Extension Live Mirror
            </h1>
            <p className="max-w-3xl text-sm text-gray-400">
              Strictly live feed from the OmniTrader extension. It films the host chart page&apos;s own live updates
              as they arrive — no backend market feed and no saved snapshots.
            </p>
          </div>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold ${
            isConnected
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : connection === 'connecting'
                ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
                : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
          }`}
          data-testid="mirror-connection"
        >
          <Radio size={12} aria-hidden="true" />
          {isConnected
            ? 'Extension connected'
            : connection === 'connecting'
              ? 'Connecting to extension…'
              : 'Extension not connected'}
        </span>
      </div>

      {!isConnected && connection !== 'connecting' && (
        <Card title="Connect the extension">
          <div className="flex items-start gap-3 text-sm text-gray-300">
            <WifiOff size={18} className="mt-0.5 flex-shrink-0 text-rose-400" aria-hidden="true" />
            <div className="space-y-1.5">
              <p>
                This tab shows a live mirror only when the OmniTrader extension is installed in this browser and
                this tab is reloaded after loading the extension.
              </p>
              <ol className="list-decimal space-y-1 pl-5 text-gray-400">
                <li>Load the unpacked extension from the OmniTrader <code className="text-gray-300">extension</code> folder.</li>
                <li>Reload this tab and sign in to the extension popup.</li>
                <li>Open a chart page (TradingView, HFM, Exness, MT5 WebTrader, HeatCharting) in another tab.</li>
                <li>The extension streams that page&apos;s live feed here while the page keeps updating.</li>
              </ol>
              <p className="text-xs text-gray-500">
                OmniTrader&apos;s backend market data is never used as a fallback on this page.
              </p>
            </div>
          </div>
        </Card>
      )}

      {connection === 'connecting' && !source && (
        <Card title="Connecting to the extension…">
          <p className="text-sm text-gray-400">
            Waiting for the extension&apos;s live mirror relay. If the extension is not loaded, this tab will report
            it as not connected.
          </p>
        </Card>
      )}

      {isConnected && !source && (
        <Card title="Waiting for a live host chart feed">
          <div className="space-y-2 text-sm text-gray-300">
            <p>
              The extension is connected, but no chart tab is sending live host-page updates yet.
            </p>
            <p className="text-gray-400">
              Open a chart page in another tab (TradingView, HFM, Exness, MT5 WebTrader, HeatCharting) with the
              OmniTrader floating panel active. This mirror only shows the live stream captured from that page — it
              never falls back to OmniTrader&apos;s own market feed.
            </p>
          </div>
        </Card>
      )}

      {source && (
        <>
          {sources.length > 1 && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] uppercase tracking-wider text-gray-500">Live sources</span>
              {sources.map((s) => (
                <button
                  key={s.tab_id}
                  type="button"
                  onClick={() => setSelectedTabId(s.tab_id)}
                  className={`rounded-lg border px-2.5 py-1 text-[11px] transition-colors ${
                    s.tab_id === source.tab_id
                      ? 'border-accent/60 bg-accent/15 text-gray-50'
                      : 'border-border/70 bg-surface text-gray-400 hover:text-gray-200'
                  }`}
                >
                  {s.chart_symbol || s.page_host || `tab ${s.tab_id}`}
                </button>
              ))}
            </div>
          )}

          <div className="grid gap-4 xl:grid-cols-3">
            <Card
              className="xl:col-span-2"
              title="Live host quote"
              right={
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wider ${
                    isLive
                      ? 'bg-emerald-500/15 text-emerald-300'
                      : isOffline
                        ? 'bg-rose-500/15 text-rose-300'
                        : 'bg-amber-500/15 text-amber-300'
                  }`}
                  data-testid="mirror-live-status"
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      isLive ? 'animate-pulse bg-emerald-400' : isOffline ? 'bg-rose-400' : 'bg-amber-400'
                    }`}
                  />
                  {isLive ? 'LIVE STREAM' : isOffline ? 'HOST TAB OFFLINE' : 'IDLE · WAITING FOR HOST UPDATES'}
                </span>
              }
            >
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <div className="flex flex-wrap items-baseline gap-2">
                    <span
                      className={`font-display text-4xl font-bold tabular-nums ${colorClass}`}
                      data-testid="mirror-price"
                    >
                      {price != null ? fmtPrice(price) : '—'}
                    </span>
                    <span className="text-sm font-medium text-gray-300" data-testid="mirror-symbol">
                      {source.chart_symbol || '—'}
                    </span>
                    {source.chart_tf && <span className="text-xs text-gray-500">· {source.chart_tf}</span>}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-3 text-sm">
                    <span className={`tabular-nums ${colorClass}`}>
                      {fmtSigned(change)} {changePct != null ? `(${fmtPct(changePct)})` : ''}
                    </span>
                    <span className="text-xs text-gray-400">
                      Bid {fmtPrice(bid)} <span className="text-gray-600">/</span> Ask {fmtPrice(ask)}
                    </span>
                  </div>
                  {quote && (quote.open != null || quote.high != null || quote.low != null) && (
                    <div className="mt-1 flex flex-wrap gap-3 text-[11px] text-gray-500">
                      <span>O {fmtPrice(quote.open)}</span>
                      <span>H {fmtPrice(quote.high)}</span>
                      <span>L {fmtPrice(quote.low)}</span>
                      {quote.prev_close != null && <span>Prev {fmtPrice(quote.prev_close)}</span>}
                    </div>
                  )}
                </div>
                <div className="text-right text-[11px] leading-5 text-gray-400">
                  <div>
                    Feed: {quote?.source_text || 'Host chart page live feed'}{' '}
                    <span className="text-gray-500">({quote?.via || 'live'})</span>
                  </div>
                  <div>
                    Extension saw {fmtClock(quote?.received_at)} · host time {fmtHostQuoteTime(quote)}
                  </div>
                  <div data-testid="mirror-age">
                    Last update {fmtAge(ageMs)} ago · {source.events} live updates filmed
                  </div>
                </div>
              </div>
            </Card>

            <Card
              title="Filming host page"
              right={
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-bold tracking-wider ${
                    isLive ? 'bg-rose-500/15 text-rose-300' : 'bg-gray-500/15 text-gray-400'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${isLive ? 'animate-pulse bg-rose-500' : 'bg-gray-500'}`}
                  />
                  REC {fmtDuration(elapsedMs)}
                </span>
              }
            >
              <div className="space-y-1.5 text-xs text-gray-300">
                <div className="font-medium text-gray-100" data-testid="mirror-page-title">
                  {source.page_title || source.page_host || 'Host chart page'}
                </div>
                <div className="break-all text-[11px] text-gray-500" data-testid="mirror-page-url">
                  {source.page_url || '—'}
                </div>
                <div>
                  Adapter: <span className="text-gray-100">{source.adapter_label || source.adapter}</span> · Symbol:{' '}
                  <span className="text-gray-100">{source.chart_symbol || '—'}</span> · Timeframe:{' '}
                  <span className="text-gray-100">{source.chart_tf || '—'}</span>
                </div>
                <div>
                  Live ticks buffered: <span className="tabular-nums text-gray-100">{ticks.length}</span> · Live host
                  bars: <span className="tabular-nums text-gray-100">{latestBars.length}</span>
                </div>
                <p className="pt-1 text-[11px] text-gray-500">
                  Streaming only the host chart page&apos;s own live feed. OmniTrader&apos;s backend market data is
                  not used on this page.
                </p>
              </div>
            </Card>
          </div>

          <Card
            title="Live price stream"
            right={
              <span className="text-[11px] text-gray-500">
                {isLive ? 'streaming host ticks' : isOffline ? 'host tab disconnected' : 'last update ' + fmtAge(ageMs) + ' ago'}
              </span>
            }
          >
            <LiveTickChart ticks={ticks} />
          </Card>

          <div className="grid gap-4 xl:grid-cols-2">
            <Card
              title="Live quote tape"
              right={<span className="text-[11px] text-gray-500">newest first · {ticks.length} buffered</span>}
            >
              <div className="max-h-[360px] overflow-auto rounded-lg border border-border/60">
                <table className="w-full min-w-[560px] text-left text-[11px]" data-testid="mirror-ticks">
                  <thead className="sticky top-0 bg-surface/95 text-gray-500">
                    <tr>
                      <th className="px-2 py-1.5 font-medium">Seen</th>
                      <th className="px-2 py-1.5 text-right font-medium">Price</th>
                      <th className="px-2 py-1.5 text-right font-medium">Bid</th>
                      <th className="px-2 py-1.5 text-right font-medium">Ask</th>
                      <th className="px-2 py-1.5 text-right font-medium">Change</th>
                      <th className="px-2 py-1.5 text-right font-medium">Host time</th>
                      <th className="px-2 py-1.5 font-medium">Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentTicks.map((t, i) => {
                      const p = quotePrice(t);
                      const ch = t.change ?? null;
                      const tone = ch == null || ch === 0 ? 'text-gray-200' : ch > 0 ? 'text-emerald-400' : 'text-rose-400';
                      return (
                        <tr
                          key={`${t.received_at ?? i}-${i}`}
                          className="border-t border-border/40 hover:bg-elevated/40"
                          data-testid={i === 0 ? 'mirror-tick-latest' : undefined}
                        >
                          <td className="px-2 py-1.5 tabular-nums text-gray-400">{fmtClock(t.received_at)}</td>
                          <td className={`px-2 py-1.5 text-right font-semibold tabular-nums ${tone}`}>{fmtPrice(p)}</td>
                          <td className="px-2 py-1.5 text-right tabular-nums text-gray-300">{fmtPrice(t.bid)}</td>
                          <td className="px-2 py-1.5 text-right tabular-nums text-gray-300">{fmtPrice(t.ask)}</td>
                          <td className={`px-2 py-1.5 text-right tabular-nums ${tone}`}>
                            {fmtSigned(ch)} {t.change_pct != null ? `(${fmtPct(t.change_pct)})` : ''}
                          </td>
                          <td className="px-2 py-1.5 text-right tabular-nums text-gray-500">{fmtHostQuoteTime(t)}</td>
                          <td className="px-2 py-1.5 text-gray-500">
                            {t.source_text || 'host feed'} {t.via ? `· ${t.via}` : ''}
                          </td>
                        </tr>
                      );
                    })}
                    {!recentTicks.length && (
                      <tr>
                        <td colSpan={7} className="px-3 py-6 text-center text-gray-500">
                          Waiting for live quotes from the host page…
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Card>

            <Card
              title="Live host bars"
              right={<span className="text-[11px] text-gray-500">{recentBarEvents.length} recent updates</span>}
            >
              {latestBars.length > 0 && (
                <div className="mb-3 grid gap-2 sm:grid-cols-2" data-testid="mirror-latest-bars">
                  {latestBars.map((b) => (
                    <div key={b.tf} className="rounded-lg border border-border/60 bg-elevated/30 p-2.5 text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="rounded bg-accent/15 px-1.5 py-0.5 text-[10px] font-bold text-accent">
                          {b.tf}
                        </span>
                        <span className="text-gray-500">{fmtBarTime(b.ts, b.tf)}</span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 tabular-nums text-gray-300">
                        <span>O {fmtPrice(b.open)}</span>
                        <span>H {fmtPrice(b.high)}</span>
                        <span>L {fmtPrice(b.low)}</span>
                        <span className="font-semibold text-gray-100">C {fmtPrice(b.close)}</span>
                      </div>
                      <div className="mt-1 text-[10px] text-gray-500">
                        seen {fmtClock(b.received_at)} · {b.source_text || 'host feed'}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <div className="max-h-[260px] overflow-auto rounded-lg border border-border/60">
                <table className="w-full min-w-[520px] text-left text-[11px]" data-testid="mirror-bar-updates">
                  <thead className="sticky top-0 bg-surface/95 text-gray-500">
                    <tr>
                      <th className="px-2 py-1.5 font-medium">Seen</th>
                      <th className="px-2 py-1.5 font-medium">TF</th>
                      <th className="px-2 py-1.5 font-medium">Bar time</th>
                      <th className="px-2 py-1.5 text-right font-medium">O</th>
                      <th className="px-2 py-1.5 text-right font-medium">H</th>
                      <th className="px-2 py-1.5 text-right font-medium">L</th>
                      <th className="px-2 py-1.5 text-right font-medium">C</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentBarEvents.map((b, i) => (
                      <tr key={`${b.tf}-${b.ts}-${b.received_at}-${i}`} className="border-t border-border/40 hover:bg-elevated/40">
                        <td className="px-2 py-1.5 tabular-nums text-gray-400">{fmtClock(b.received_at)}</td>
                        <td className="px-2 py-1.5 text-accent">{b.tf}</td>
                        <td className="px-2 py-1.5 tabular-nums text-gray-400">{fmtBarTime(b.ts, b.tf)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-gray-300">{fmtPrice(b.open)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-gray-300">{fmtPrice(b.high)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-gray-300">{fmtPrice(b.low)}</td>
                        <td className="px-2 py-1.5 text-right font-semibold tabular-nums text-gray-100">
                          {fmtPrice(b.close)}
                        </td>
                      </tr>
                    ))}
                    {!recentBarEvents.length && (
                      <tr>
                        <td colSpan={7} className="px-3 py-6 text-center text-gray-500">
                          Waiting for live bar updates from the host page…
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
        </>
      )}

      <p className="text-[11px] text-gray-500">
        Live mirror only · Paper-only educational display · Not investment advice · No orders are placed.
      </p>
    </div>
  );
}
