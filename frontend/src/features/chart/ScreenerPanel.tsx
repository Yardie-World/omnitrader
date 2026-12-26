import { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp } from 'lucide-react';
import type { CatalogCategory, ScreenerResponse, ScreenerRow } from './types';
import { TV, formatCompact, formatPct, formatPrice, formatSigned, timeAgo } from './lib/format';

interface Props {
  categories: CatalogCategory[];
  category: string;
  onCategoryChange: (category: string) => void;
  data: ScreenerResponse | null;
  loading: boolean;
  error: string | null;
  onSelectSymbol: (symbol: string) => void;
}

type SortKey = 'symbol' | 'price' | 'change_pct' | 'perf_1w' | 'perf_1m' | 'perf_3m' | 'rsi' | 'vol_ratio' | 'trend';
type SortDir = 'asc' | 'desc';

const TREND_RANK: Record<string, number> = { up: 2, sideways: 1, down: 0 };

function cmp(a: ScreenerRow, b: ScreenerRow, key: SortKey): number {
  if (key === 'symbol') return a.symbol.localeCompare(b.symbol);
  if (key === 'trend') return (TREND_RANK[a.trend] ?? 0) - (TREND_RANK[b.trend] ?? 0);
  const av = a[key] as number | null;
  const bv = b[key] as number | null;
  if (av == null && bv == null) return 0;
  if (av == null) return -1;
  if (bv == null) return 1;
  return av - bv;
}

function PctCell({ value }: { value: number | null }) {
  if (value == null) return <span style={{ color: TV.textMuted }}>—</span>;
  return (
    <span style={{ color: value >= 0 ? TV.up : TV.down }}>
      {formatPct(value)}
    </span>
  );
}

export default function ScreenerPanel({
  categories,
  category,
  onCategoryChange,
  data,
  loading,
  error,
  onSelectSymbol,
}: Props) {
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDir, setSortDir] = useState<SortDir>('desc');

  // Reset sorting when switching category.
  useEffect(() => {
    setSortKey(null);
    setSortDir('desc');
  }, [category]);

  const rows = useMemo(() => {
    if (!data) return [];
    if (!sortKey) return data.rows;
    const sorted = [...data.rows].sort((a, b) => cmp(a, b, sortKey));
    if (sortDir === 'asc') sorted.reverse();
    return sorted;
  }, [data, sortKey, sortDir]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortKey(key);
      setSortDir('desc');
    }
  };

  const SortTh = ({
    label, k, align = 'right',
  }: { label: string; k: SortKey; align?: 'left' | 'right' }) => {
    const active = sortKey === k;
    return (
      <th
        className={`cursor-pointer select-none whitespace-nowrap px-2 py-1.5 text-[10px] font-semibold uppercase tracking-wide ${
          align === 'right' ? 'text-right' : 'text-left'
        }`}
        style={{ color: active ? TV.text : TV.textMuted }}
        onClick={() => toggleSort(k)}
        title={`Sort by ${label}`}
      >
        <span className="inline-flex items-center gap-0.5">
          {align === 'right' && active && (sortDir === 'desc' ? <ArrowDown size={10} /> : <ArrowUp size={10} />)}
          {label}
          {align === 'left' && active && (sortDir === 'desc' ? <ArrowDown size={10} /> : <ArrowUp size={10} />)}
        </span>
      </th>
    );
  };

  const allLive = !!data && data.rows.length > 0 && data.rows.every((r) => r.live);

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="screener-panel">
      {/* Controls */}
      <div className="flex flex-shrink-0 flex-wrap items-center gap-1.5 border-b px-3 py-1.5" style={{ borderColor: TV.border }}>
        {categories.map((c) => {
          const active = c.id === category;
          return (
            <button
              key={c.id}
              type="button"
              onClick={() => onCategoryChange(c.id)}
              className="rounded-full px-2 py-0.5 text-[10px] font-semibold transition-colors"
              style={{
                background: active ? 'rgba(41, 98, 255, 0.22)' : TV.panelAlt,
                color: active ? TV.accentText : TV.textDim,
                border: `1px solid ${active ? 'rgba(41, 98, 255, 0.5)' : TV.border}`,
              }}
            >
              {c.label}
            </button>
          );
        })}
        <div className="ml-auto flex items-center gap-2 text-[10px]" style={{ color: TV.textMuted }}>
          {data && (
            <>
              <span>{rows.length} of {data.total} symbols</span>
              <span>·</span>
              <span>updated {timeAgo(data.generated_at)}</span>
              <span
                className="rounded px-1.5 py-0.5 text-[9px] font-bold tracking-wider"
                style={{
                  background: allLive ? 'rgba(38, 166, 154, 0.16)' : 'rgba(245, 158, 11, 0.16)',
                  color: allLive ? TV.up : TV.warning,
                }}
                title={
                  allLive
                    ? 'All rows are live market data'
                    : 'Some or all rows use deterministic simulated data because live providers are unavailable'
                }
              >
                {allLive ? 'LIVE' : 'MIXED / SYNTHETIC'}
              </span>
            </>
          )}
          {loading && <span className="animate-pulse">loading…</span>}
        </div>
      </div>

      {/* Table */}
      <div className="min-h-0 flex-1 overflow-auto">
        {error && !data ? (
          <div className="px-4 py-6 text-center text-xs" style={{ color: TV.down }}>
            {error}
          </div>
        ) : !data ? (
          <div className="px-4 py-6 text-center text-xs" style={{ color: TV.textMuted }}>
            {loading ? 'Loading screener…' : 'No screener data.'}
          </div>
        ) : (
          <table className="w-full min-w-[820px] border-collapse text-[11px]">
            <thead className="sticky top-0 z-10" style={{ background: TV.panelAlt }}>
              <tr style={{ borderBottom: `1px solid ${TV.border}` }}>
                <SortTh label="Symbol" k="symbol" align="left" />
                <SortTh label="Last" k="price" />
                <SortTh label="Chg %" k="change_pct" />
                <SortTh label="1W %" k="perf_1w" />
                <SortTh label="1M %" k="perf_1m" />
                <SortTh label="3M %" k="perf_3m" />
                <SortTh label="RSI" k="rsi" />
                <SortTh label="Vol x" k="vol_ratio" />
                <SortTh label="Trend" k="trend" align="left" />
                <th className="px-2 py-1.5 text-right text-[10px] font-semibold uppercase tracking-wide" style={{ color: TV.textMuted }}>
                  Volume
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr
                  key={r.symbol}
                  onClick={() => onSelectSymbol(r.symbol)}
                  className="cursor-pointer border-b transition-colors hover:bg-overlay/5"
                  style={{ borderColor: TV.borderSoft }}
                  data-testid={`screener-row-${r.symbol}`}
                >
                  <td className="whitespace-nowrap px-2 py-1">
                    <span className="inline-flex items-center gap-1.5">
                      <span
                        className="inline-block h-1.5 w-1.5 rounded-full"
                        style={{ background: r.live ? TV.up : TV.warning }}
                        title={r.live ? `Live (${r.source})` : 'Simulated data'}
                      />
                      <span className="font-bold" style={{ color: TV.text }}>{r.symbol}</span>
                      <span className="max-w-[170px] truncate text-[10px]" style={{ color: TV.textMuted }}>{r.name}</span>
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums" style={{ color: TV.text }}>
                    {formatPrice(r.price, r.precision)}
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums">
                    <PctCell value={r.change_pct} />
                    <span className="ml-1.5 text-[10px] tabular-nums" style={{ color: TV.textMuted }}>
                      {r.change === 0 ? '' : formatSigned(r.change, r.precision)}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums"><PctCell value={r.perf_1w} /></td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums"><PctCell value={r.perf_1m} /></td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums"><PctCell value={r.perf_3m} /></td>
                  <td
                    className="whitespace-nowrap px-2 py-1 text-right tabular-nums"
                    style={{
                      color: r.rsi == null ? TV.textMuted : r.rsi >= 70 ? TV.down : r.rsi <= 30 ? TV.up : TV.text,
                    }}
                  >
                    {r.rsi == null ? '—' : r.rsi.toFixed(1)}
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums" style={{ color: TV.textDim }}>
                    {r.vol_ratio == null ? '—' : `${r.vol_ratio.toFixed(2)}x`}
                  </td>
                  <td className="whitespace-nowrap px-2 py-1">
                    <span
                      className="rounded px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide"
                      style={{
                        background:
                          r.trend === 'up' ? 'rgba(38, 166, 154, 0.16)' : r.trend === 'down' ? 'rgba(239, 83, 80, 0.16)' : 'rgba(139, 149, 167, 0.14)',
                        color: r.trend === 'up' ? TV.up : r.trend === 'down' ? TV.down : TV.textDim,
                      }}
                    >
                      {r.trend}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums" style={{ color: TV.textDim }}>
                    {formatCompact(r.volume)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
