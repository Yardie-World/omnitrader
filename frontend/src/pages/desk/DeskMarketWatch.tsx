import { useMemo, useState } from 'react';
import { clsx } from 'clsx';
import type { DeskMeta, DeskQuote } from '../../types/desk';
import { CLASS_BADGE, CLASS_LABEL, fmtPrice, pct } from './deskShared';

function toneOf(v: number | null): string {
  if (v === null) return 'text-gray-600';
  if (v > 0) return 'text-accent';
  if (v < 0) return 'text-danger';
  return 'text-gray-400';
}

function QuoteStatusBadge({ quote }: { quote: DeskQuote }) {
  const status = (quote.status || '').toLowerCase();
  if (status === 'live') {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[9px] font-semibold uppercase tracking-wider text-accent">
        <span className="h-1.5 w-1.5 rounded-full bg-accent shadow-[0_0_8px_rgb(var(--color-accent)/0.9)]" aria-hidden="true" /> live
      </span>
    );
  }
  if (status === 'stale') {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[9px] font-semibold uppercase tracking-wider text-warning">
        <span className="h-1.5 w-1.5 rounded-full bg-warning" aria-hidden="true" /> stale
      </span>
    );
  }
  if (status === 'synthetic') {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[9px] font-semibold uppercase tracking-wider text-warning">
        <span className="h-1.5 w-1.5 rounded-full bg-warning" aria-hidden="true" /> synthetic
      </span>
    );
  }
  if (status === 'market closed') {
    return (
      <span className="inline-flex items-center gap-1 font-mono text-[9px] font-semibold uppercase tracking-wider text-gray-500">
        <span className="h-1.5 w-1.5 rounded-full bg-gray-600" aria-hidden="true" /> closed
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 font-mono text-[9px] font-semibold uppercase tracking-wider text-gray-600">
      <span className="h-1.5 w-1.5 rounded-full bg-gray-700" aria-hidden="true" /> no data
    </span>
  );
}

export function MarketWatch({ quotes, meta }: { quotes: DeskQuote[]; meta: DeskMeta }) {
  const [filter, setFilter] = useState<string>('all');

  const counts = useMemo(() => {
    const out: Record<string, number> = { all: quotes.length };
    for (const q of quotes) out[q.asset_class] = (out[q.asset_class] ?? 0) + 1;
    return out;
  }, [quotes]);

  const rows = useMemo(
    () => (filter === 'all' ? quotes : quotes.filter((q) => q.asset_class === filter)),
    [quotes, filter],
  );

  const tabs = useMemo(
    () => [
      { id: 'all', label: 'All' },
      ...meta.asset_classes.map((c) => ({ id: c.id, label: CLASS_LABEL[c.id] ?? c.label })),
    ],
    [meta.asset_classes],
  );

  const tradableNow = quotes.filter((q) => q.tradable).length;

  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-1.5" role="group" aria-label="Filter market watch by asset class">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setFilter(t.id)}
            aria-pressed={filter === t.id}
            className={clsx('desk-filter-tab', filter === t.id && 'is-active')}
          >
            {t.label}
            <span className="tabular-nums opacity-70">{counts[t.id] ?? 0}</span>
          </button>
        ))}
      </div>

      <div className="desk-scroll max-h-[430px] overflow-auto rounded-xl border border-border/50 bg-base/20">
        <table className="w-full min-w-[640px] text-left text-[11px]">
          <thead className="sticky top-0 z-10 bg-surface/95 backdrop-blur">
            <tr className="border-b border-border/60 font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
              <th className="py-2 pl-2.5 pr-2 font-medium">Instrument</th>
              <th className="py-2 pr-2 text-right font-medium">Price</th>
              <th className="py-2 pr-2 text-right font-medium">24h</th>
              <th className="py-2 pr-2 text-right font-medium">3m</th>
              <th className="py-2 pr-2 text-right font-medium">15m</th>
              <th className="py-2 pr-2.5 text-right font-medium">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((q) => (
              <tr key={q.symbol} className={clsx('data-row', !q.tradable && 'opacity-60')} title={`${q.name} · ${q.note}`}>
                <td className="py-1.5 pl-2.5 pr-2">
                  <div className="flex items-center gap-1.5">
                    <span className="whitespace-nowrap font-mono text-[10.5px] font-semibold text-gray-200">{q.symbol}</span>
                    <span
                      className={clsx(
                        'rounded border px-1 py-px font-mono text-[8px] uppercase tracking-wider',
                        CLASS_BADGE[q.asset_class] ?? 'border-border/60 bg-elevated/50 text-gray-400',
                      )}
                    >
                      {CLASS_LABEL[q.asset_class] ?? q.asset_class}
                    </span>
                  </div>
                  <div className="max-w-[190px] truncate text-[9.5px] text-gray-500">{q.name}</div>
                </td>
                <td className="py-1.5 pr-2 text-right font-mono tabular-nums text-gray-200">
                  {q.price !== null ? `$${fmtPrice(q.price)}` : '—'}
                </td>
                <td className={clsx('py-1.5 pr-2 text-right font-mono tabular-nums', toneOf(q.change_pct))}>
                  {pct(q.change_pct)}
                </td>
                <td className={clsx('py-1.5 pr-2 text-right font-mono tabular-nums', toneOf(q.mom_3m))}>
                  {pct(q.mom_3m)}
                </td>
                <td className={clsx('py-1.5 pr-2 text-right font-mono tabular-nums', toneOf(q.mom_15m))}>
                  {pct(q.mom_15m)}
                </td>
                <td className="py-1.5 pr-2.5 text-right">
                  <QuoteStatusBadge quote={q} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="mt-2 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
        {quotes.length} instruments · {tradableNow} with a tradable feed now · 3m / 15m momentum shown; SCOUT also needs 1m
        &amp; 60m alignment. Closed, stale, synthetic or illiquid quotes are never traded.
      </p>
    </div>
  );
}
