import { useState } from 'react';
import { Info, Plus, Star, X } from 'lucide-react';
import type { ChartOhlcv, ChartSource, WatchQuote } from './types';
import {
  TV,
  effectiveAgeSeconds,
  effectiveSource,
  formatCompact,
  formatPct,
  formatPrice,
  formatSigned,
  timeAgo,
  timeAgoFromSeconds,
} from './lib/format';
import { normalizeSymbolInput } from './SymbolSearchModal';

interface Props {
  symbols: string[];
  quotes: Record<string, WatchQuote>;
  activeSymbol: string;
  activePayload: ChartOhlcv | null;
  quotesLoading: boolean;
  sources?: ChartSource[];
  onSelect: (symbol: string) => void;
  onAdd: (symbol: string) => boolean;
  onRemove: (symbol: string) => void;
}

function Sparkline({ values, up }: { values: number[]; up: boolean }) {
  if (!values || values.length < 2) return <svg width={56} height={22} aria-hidden="true" />;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const w = 56;
  const h = 22;
  const pad = 2;
  const pts = values
    .map((v, i) => {
      const x = pad + (i / (values.length - 1)) * (w - pad * 2);
      const y = pad + (1 - (v - min) / span) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" className="flex-shrink-0">
      <polyline
        points={pts}
        fill="none"
        stroke={up ? TV.up : TV.down}
        strokeWidth={1.3}
        strokeLinejoin="round"
        strokeLinecap="round"
        opacity={0.9}
      />
    </svg>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-2 border-b py-1" style={{ borderColor: TV.borderSoft }}>
      <span className="text-[10px]" style={{ color: TV.textMuted }}>{label}</span>
      <span className="truncate text-[11px] font-medium tabular-nums" style={{ color: TV.text }}>{value}</span>
    </div>
  );
}

export default function WatchlistPanel({
  symbols,
  quotes,
  activeSymbol,
  activePayload,
  quotesLoading,
  sources = [],
  onSelect,
  onAdd,
  onRemove,
}: Props) {
  const [tab, setTab] = useState<'watchlist' | 'details'>('watchlist');
  const [draft, setDraft] = useState('');
  const [addError, setAddError] = useState('');

  const submitAdd = () => {
    const raw = draft.trim();
    if (!raw) return;
    const norm = normalizeSymbolInput(raw);
    if (!norm) {
      setAddError('Invalid symbol. Use letters, digits, . / = - ^ (max 24).');
      return;
    }
    const ok = onAdd(norm);
    if (!ok) {
      setAddError(`${norm} is already in the watchlist (or the 40-symbol limit is full).`);
      return;
    }
    setDraft('');
    setAddError('');
    setTab('watchlist');
  };

  return (
    <aside
      className="hidden w-72 flex-shrink-0 flex-col border-l lg:flex"
      style={{ background: TV.panel, borderColor: TV.border }}
      data-testid="watchlist-panel"
    >
      {/* Tabs */}
      <div className="flex flex-shrink-0 items-center border-b" style={{ borderColor: TV.border }}>
        <button
          type="button"
          onClick={() => setTab('watchlist')}
          className="flex h-9 flex-1 items-center justify-center gap-1.5 text-[11px] font-semibold transition-colors"
          style={{
            color: tab === 'watchlist' ? TV.text : TV.textMuted,
            boxShadow: tab === 'watchlist' ? `inset 0 -2px 0 ${TV.accent}` : undefined,
          }}
        >
          <Star size={12} />
          Watchlist
          <span className="rounded px-1 text-[9px]" style={{ background: TV.bg, color: TV.textDim }}>
            {symbols.length}
          </span>
        </button>
        <button
          type="button"
          onClick={() => setTab('details')}
          className="flex h-9 flex-1 items-center justify-center gap-1.5 text-[11px] font-semibold transition-colors"
          style={{
            color: tab === 'details' ? TV.text : TV.textMuted,
            boxShadow: tab === 'details' ? `inset 0 -2px 0 ${TV.accent}` : undefined,
          }}
        >
          <Info size={12} />
          Details
        </button>
      </div>

      {tab === 'watchlist' ? (
        <>
          <div className="min-h-0 flex-1 overflow-y-auto py-1">
            {symbols.length === 0 && (
              <div className="px-4 py-8 text-center text-[11px]" style={{ color: TV.textMuted }}>
                Your watchlist is empty. Add a symbol below.
              </div>
            )}
            {symbols.map((sym) => {
              const q = quotes[sym];
              const active = sym === activeSymbol;
              const up = (q?.change_pct ?? 0) >= 0;
              const color = up ? TV.up : TV.down;
              return (
                <div
                  key={sym}
                  className="group relative flex cursor-pointer items-center gap-2 px-2.5 py-1.5 transition-colors hover:bg-overlay/5"
                  style={{
                    background: active ? 'rgba(41, 98, 255, 0.1)' : undefined,
                    boxShadow: active ? `inset 2px 0 0 ${TV.accent}` : undefined,
                  }}
                  onClick={() => onSelect(sym)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelect(sym);
                    }
                  }}
                  data-testid={`watch-row-${sym}`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[11.5px] font-bold" style={{ color: TV.text }}>
                        {sym}
                      </span>
                      {q && !q.live && (
                        <span
                          className="rounded px-1 text-[8px] font-bold uppercase"
                          style={{ background: 'rgba(245, 158, 11, 0.16)', color: TV.warning }}
                          title="Simulated data — live provider unavailable"
                        >
                          syn
                        </span>
                      )}
                      {q?.live_tick && (
                        <span
                          className="inline-flex items-center gap-0.5 rounded px-1 text-[8px] font-bold uppercase"
                          style={{ background: 'rgba(38, 166, 154, 0.16)', color: TV.up }}
                          title={`Live tick from ${q.tick_source ?? q.source}${
                            typeof q.tick_at === 'number'
                              ? ` · ${timeAgoFromSeconds(Math.max(0, Date.now() / 1000 - q.tick_at))}`
                              : ''
                          }`}
                        >
                          <span
                            className="inline-block h-1 w-1 animate-pulse rounded-full"
                            style={{ background: TV.up }}
                          />
                          tick
                        </span>
                      )}
                      {q?.live && q.delayed && !q.live_tick && (
                        <span
                          className="rounded px-1 text-[8px] font-bold uppercase"
                          style={{ background: 'rgba(245, 158, 11, 0.16)', color: TV.warning }}
                          title="Feed is delayed — not a real-time price"
                        >
                          delayed
                        </span>
                      )}
                    </div>
                    <div className="truncate text-[10px]" style={{ color: TV.textMuted }}>
                      {q?.name ?? '—'}
                    </div>
                  </div>
                  {q ? (
                    <>
                      <Sparkline values={q.spark} up={up} />
                      <div className="w-[86px] flex-shrink-0 text-right">
                        <div className="text-[11px] font-semibold tabular-nums" style={{ color: TV.text }}>
                          {formatPrice(q.price, q.precision)}
                        </div>
                        <div className="text-[10px] font-medium tabular-nums" style={{ color }}>
                          {formatPct(q.change_pct)}
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="text-[10px]" style={{ color: TV.textMuted }}>
                      {quotesLoading ? 'loading…' : '—'}
                    </div>
                  )}
                  <button
                    type="button"
                    aria-label={`Remove ${sym} from watchlist`}
                    title="Remove from watchlist"
                    onClick={(e) => {
                      e.stopPropagation();
                      onRemove(sym);
                    }}
                    className="absolute right-1 top-0.5 hidden h-4 w-4 items-center justify-center rounded bg-black/60 group-hover:flex"
                    style={{ color: TV.textDim }}
                  >
                    <X size={11} />
                  </button>
                </div>
              );
            })}
          </div>
          <div className="flex-shrink-0 border-t p-2" style={{ borderColor: TV.border }}>
            <div className="flex items-center gap-1">
              <input
                value={draft}
                onChange={(e) => {
                  setDraft(e.target.value);
                  if (addError) setAddError('');
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') submitAdd();
                }}
                placeholder="Add symbol…"
                aria-label="Add symbol to watchlist"
                className="h-7 min-w-0 flex-1 rounded border px-2 text-[11px] uppercase outline-none focus:border-blue-500"
                style={{ background: TV.bg, borderColor: TV.border, color: TV.text }}
              />
              <button
                type="button"
                onClick={submitAdd}
                aria-label="Add to watchlist"
                title="Add to watchlist"
                className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded"
                style={{ background: 'rgba(41, 98, 255, 0.2)', color: TV.accentText }}
              >
                <Plus size={14} />
              </button>
            </div>
            {addError && (
              <div className="mt-1 text-[10px]" style={{ color: TV.down }}>
                {addError}
              </div>
            )}
            <div className="mt-1.5 flex items-center justify-between text-[9px]" style={{ color: TV.textMuted }}>
              <span>Quotes refresh every 3s</span>
              <span>{quotesLoading ? 'syncing…' : 'up to date'}</span>
            </div>
          </div>
        </>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {!activePayload ? (
            <div className="py-8 text-center text-[11px]" style={{ color: TV.textMuted }}>
              No instrument data loaded yet.
            </div>
          ) : (() => {
            const p = activePayload;
            const q = p.quote;
            const up = q.change >= 0;
            const color = up ? TV.up : TV.down;
            const dataSource = effectiveSource(p);
            const dataAge = effectiveAgeSeconds(p);
            const dataOk = p.live && !p.delayed;
            return (
              <div>
                <div className="mb-2 flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold" style={{ color: TV.text }}>{p.name}</div>
                    <div className="text-[10px]" style={{ color: TV.textDim }}>
                      {p.symbol} · {p.exchange} · {p.currency}
                    </div>
                  </div>
                  <span
                    className="flex-shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold tracking-wider"
                    style={{
                      background: dataOk ? 'rgba(38, 166, 154, 0.16)' : 'rgba(245, 158, 11, 0.16)',
                      color: dataOk ? TV.up : TV.warning,
                    }}
                    data-testid="details-source-badge"
                  >
                    {p.live
                      ? p.delayed
                        ? `DELAYED ${dataSource.toUpperCase()}`
                        : `LIVE ${dataSource.toUpperCase()}`
                      : 'SYNTHETIC'}
                  </span>
                </div>
                <div className="mb-3">
                  <div className="text-2xl font-bold tabular-nums" style={{ color }}>
                    {formatPrice(q.price, p.precision)}
                  </div>
                  <div className="text-xs font-medium tabular-nums" style={{ color }}>
                    {formatSigned(q.change, p.precision)} ({formatPct(q.change_pct)})
                  </div>
                </div>
                <div className="mb-1 text-[10px] font-bold uppercase tracking-wider" style={{ color: TV.textMuted }}>
                  Session
                </div>
                <Stat label="Open" value={formatPrice(q.open, p.precision)} />
                <Stat label="High" value={formatPrice(q.high, p.precision)} />
                <Stat label="Low" value={formatPrice(q.low, p.precision)} />
                <Stat label="Prev close" value={formatPrice(q.prev_close, p.precision)} />
                <Stat label="Range" value={formatPrice(q.high - q.low, p.precision)} />
                <Stat label="Volume" value={formatCompact(q.volume)} />
                <div className="mb-1 mt-3 text-[10px] font-bold uppercase tracking-wider" style={{ color: TV.textMuted }}>
                  Instrument
                </div>
                <Stat label="Asset class" value={p.asset_class} />
                <Stat label="Category" value={p.category} />
                <Stat label="Exchange" value={p.exchange} />
                <Stat label="Currency" value={p.currency} />
                <Stat label="Precision" value={`${p.precision} decimals`} />
                <div className="mb-1 mt-3 text-[10px] font-bold uppercase tracking-wider" style={{ color: TV.textMuted }}>
                  Data feed
                </div>
                <Stat label="Timeframe" value={p.interval} />
                <Stat label="Bars loaded" value={String(p.bars.length)} />
                <Stat label="Source" value={`${dataSource}${p.live ? ' (live)' : ' (simulated)'}`} />
                {p.live_tick && (
                  <Stat
                    label="Live tick"
                    value={`${p.tick_source ?? dataSource} · ${timeAgoFromSeconds(dataAge)}`}
                  />
                )}
                <Stat label="Series age" value={timeAgoFromSeconds(dataAge)} />
                <Stat label="Updated" value={timeAgo(p.quote.updated_at)} />
                <Stat
                  label="Market"
                  value={p.market_closed ? 'Closed — last session close' : p.live ? 'Open' : '—'}
                />
                {sources.length > 0 && (
                  <>
                    <div className="mb-1 mt-3 text-[10px] font-bold uppercase tracking-wider" style={{ color: TV.textMuted }}>
                      Global data feeds
                    </div>
                    <div className="space-y-1" data-testid="global-feeds">
                      {sources.map((s) => {
                        const blocked = Boolean(s.policy_blocked);
                        const on = s.enabled && s.kind !== 'fallback' && !blocked;
                        return (
                          <div
                            key={s.id}
                            className="flex items-start gap-1.5 rounded border px-1.5 py-1"
                            style={{ borderColor: TV.border, background: on ? 'rgba(38, 166, 154, 0.06)' : TV.rowSubtle }}
                            title={blocked ? s.note || s.coverage : s.coverage}
                            data-testid={`global-feed-${s.id}`}
                            data-feed-state={s.kind === 'fallback' ? 'fallback' : blocked ? 'blocked' : on ? 'active' : s.configured ? 'off' : 'no-key'}
                          >
                            <span
                              className="mt-1 inline-block h-1.5 w-1.5 flex-shrink-0 rounded-full"
                              style={{ background: on ? TV.up : blocked || s.kind === 'fallback' ? TV.warning : TV.textMuted }}
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center justify-between gap-1">
                                <span className="truncate text-[10px] font-semibold" style={{ color: blocked ? TV.textDim : TV.text }}>
                                  {s.label}
                                </span>
                                <span className="flex-shrink-0 text-[8px] font-bold uppercase tracking-wider" style={{ color: on ? TV.up : blocked ? TV.warning : TV.textDim }}>
                                  {s.kind === 'fallback' ? 'fallback' : blocked ? 'blocked' : on ? 'active' : s.configured ? 'off' : 'no key'}
                                </span>
                              </div>
                              <div className="truncate text-[9px]" style={{ color: TV.textMuted }}>
                                {blocked ? 'Excluded by DATA_FEED_POLICY=official' : s.asset_classes.join(' · ')}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </>
                )}
                {!p.live && (
                  <div
                    className="mt-3 rounded border p-2 text-[10px] leading-snug"
                    style={{ borderColor: 'rgba(245, 158, 11, 0.35)', background: 'rgba(245, 158, 11, 0.08)', color: TV.warning }}
                  >
                    Live market data is currently unavailable for this instrument/timeframe, so
                    OmniTrader is showing deterministic simulated bars. Do not trade on this data.
                  </div>
                )}
              </div>
            );
          })()}
        </div>
      )}
    </aside>
  );
}
