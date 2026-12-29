import { useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, ReceiptText } from 'lucide-react';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import type { TradeRecord } from '../../types/backtest';

const MAX_ROWS = 200;

type SortKey = 'entry_date' | 'exit_date' | 'bars_held' | 'notional' | 'pnl' | 'return_pct' | 'mfe_pct' | 'mae_pct' | 'fees';

const EXIT_META: Record<string, { label: string; variant: 'success' | 'danger' | 'warning' | 'neutral' | 'info' }> = {
  signal: { label: 'Signal', variant: 'neutral' },
  stop_loss: { label: 'Stop-loss', variant: 'danger' },
  trailing_stop: { label: 'Trailing stop', variant: 'warning' },
  take_profit: { label: 'Take-profit', variant: 'success' },
  time_stop: { label: 'Time stop', variant: 'info' },
  drawdown_halt: { label: 'DD halt', variant: 'danger' },
};

function fmtPrice(v: unknown): string {
  return typeof v === 'number' && Number.isFinite(v)
    ? v.toLocaleString(undefined, { maximumFractionDigits: 4 })
    : '—';
}

function fmtQty(v: unknown): string {
  return typeof v === 'number' && Number.isFinite(v)
    ? v.toLocaleString(undefined, { maximumFractionDigits: 6 })
    : '—';
}

function fmtMoney(v: unknown, signed = false): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  const body = `$${Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (!signed) return body;
  return `${v >= 0 ? '+' : '-'}${body}`;
}

function fmtSignedPct(v: unknown, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

function fmtNum(v: unknown, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function MiniStat({ label, value, tone = 'text-gray-100' }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-lg border border-border/60 bg-base/30 px-3 py-2">
      <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-sm font-semibold tabular-nums ${tone}`}>{value}</div>
    </div>
  );
}

interface TradeLedgerProps {
  trades: TradeRecord[];
  stats?: Record<string, any>;
}

/** Honest closed-trade ledger for the event-driven engine. */
export default function TradeLedger({ trades, stats }: TradeLedgerProps) {
  const [sort, setSort] = useState<{ key: SortKey; dir: 'asc' | 'desc' } | null>(null);

  const sorted = useMemo(() => {
    if (!sort) return trades;
    const copy = [...trades];
    copy.sort((a, b) => {
      const av = a[sort.key];
      const bv = b[sort.key];
      const cmp =
        typeof av === 'number' && typeof bv === 'number' ? av - bv : String(av).localeCompare(String(bv));
      return sort.dir === 'asc' ? cmp : -cmp;
    });
    return copy;
  }, [trades, sort]);

  const toggleSort = (key: SortKey) => {
    setSort((current) => {
      if (!current || current.key !== key) return { key, dir: 'desc' };
      if (current.dir === 'desc') return { key, dir: 'asc' };
      return null;
    });
  };

  const SortHeader = ({
    label,
    sortKey,
    align = 'right',
  }: {
    label: string;
    sortKey: SortKey;
    align?: 'left' | 'right';
  }) => {
    const active = sort?.key === sortKey;
    return (
      <th scope="col" className={`p-2 font-semibold ${align === 'right' ? 'text-right' : 'text-left'}`}>
        <button
          type="button"
          onClick={() => toggleSort(sortKey)}
          className={`inline-flex items-center gap-1 uppercase tracking-wider transition-colors hover:text-gray-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
            active ? 'text-accent' : 'text-gray-400'
          }`}
          aria-label={`Sort by ${label}`}
        >
          {label}
          {active ? (
            sort?.dir === 'asc' ? (
              <ArrowUp size={10} aria-hidden="true" />
            ) : (
              <ArrowDown size={10} aria-hidden="true" />
            )
          ) : null}
        </button>
      </th>
    );
  };

  if (trades.length === 0) {
    return (
      <Card title="Trade ledger">
        <div className="holo-grid-bg flex flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 py-8 text-center text-xs text-gray-500">
          <ReceiptText size={18} className="text-gray-500" aria-hidden="true" />
          No closed trades in this period — try a longer window or check the entry/exit thresholds.
        </div>
      </Card>
    );
  }

  const displayed = sorted.slice(0, MAX_ROWS);
  const exitMix: Array<{
    key: string;
    label: string;
    variant: 'success' | 'danger' | 'warning' | 'neutral' | 'info';
    count: number | undefined;
  }> = [
    { key: 'take_profit', label: 'Take-profit', variant: 'success', count: stats?.target_exits },
    { key: 'stop_loss', label: 'Stop / trailing', variant: 'danger', count: stats?.stop_exits },
    { key: 'signal', label: 'Signal', variant: 'neutral', count: stats?.signal_exits },
    { key: 'time_stop', label: 'Time stop', variant: 'info', count: stats?.time_exits },
    { key: 'drawdown_halt', label: 'DD halt', variant: 'danger', count: stats?.halt_exits },
  ];

  return (
    <Card
      title="Trade ledger"
      right={
        <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
          {trades.length} closed trade{trades.length === 1 ? '' : 's'}
          {sort ? ` · sorted by ${sort.key.replace('_pct', '')} ${sort.dir === 'desc' ? '↓' : '↑'}` : ''}
        </span>
      }
    >
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <MiniStat label="Avg win" value={fmtSignedPct(stats?.avg_win_pct)} tone="text-accent" />
        <MiniStat label="Avg loss" value={fmtSignedPct(stats?.avg_loss_pct)} tone="text-danger" />
        <MiniStat label="Payoff ratio" value={fmtNum(stats?.payoff_ratio)} />
        <MiniStat
          label="Expectancy / trade"
          value={fmtSignedPct(stats?.expectancy_pct)}
          tone={(stats?.expectancy_pct ?? 0) >= 0 ? 'text-accent' : 'text-danger'}
        />
        <MiniStat label="Avg bars held" value={fmtNum(stats?.avg_bars_held, 1)} />
        <MiniStat
          label="Max losing streak"
          value={typeof stats?.max_consecutive_losses === 'number' ? String(stats.max_consecutive_losses) : '—'}
          tone={(stats?.max_consecutive_losses ?? 0) >= 5 ? 'text-danger' : 'text-gray-100'}
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px] text-gray-500">
        <span>Avg MFE {fmtSignedPct(stats?.avg_mfe_pct)}</span>
        <span className="text-gray-700">·</span>
        <span>Avg MAE {fmtSignedPct(stats?.avg_mae_pct)}</span>
        <span className="text-gray-700">·</span>
        <span>Exit mix:</span>
        {exitMix.map((e) =>
          typeof e.count === 'number' && e.count > 0 ? (
            <Badge key={e.key} variant={e.variant}>
              {e.label} {e.count}
            </Badge>
          ) : null,
        )}
      </div>

      <div className="mt-3 max-h-[440px] overflow-auto rounded-lg border border-border/60">
        <table className="table-holo w-full min-w-[1040px] text-xs font-mono">
          <caption className="sr-only">Closed trade ledger with entry, exit, return and exit reason</caption>
          <thead className="sticky top-0 z-10 bg-elevated/95 backdrop-blur">
            <tr>
              <th scope="col" className="p-2 text-left font-semibold">
                #
              </th>
              <th scope="col" className="p-2 text-left font-semibold">
                Side
              </th>
              <SortHeader label="Entry" sortKey="entry_date" align="left" />
              <SortHeader label="Exit" sortKey="exit_date" align="left" />
              <SortHeader label="Bars" sortKey="bars_held" />
              <th scope="col" className="p-2 text-right font-semibold">
                Entry px
              </th>
              <th scope="col" className="p-2 text-right font-semibold">
                Exit px
              </th>
              <th scope="col" className="p-2 text-right font-semibold">
                Qty
              </th>
              <SortHeader label="Notional" sortKey="notional" />
              <SortHeader label="Fees" sortKey="fees" />
              <SortHeader label="P&L" sortKey="pnl" />
              <SortHeader label="Return" sortKey="return_pct" />
              <SortHeader label="MFE" sortKey="mfe_pct" />
              <SortHeader label="MAE" sortKey="mae_pct" />
              <th scope="col" className="p-2 text-left font-semibold">
                Exit
              </th>
            </tr>
          </thead>
          <tbody>
            {displayed.map((t, i) => {
              const meta = EXIT_META[t.exit_reason] ?? { label: t.exit_reason || '—', variant: 'neutral' as const };
              return (
                <tr key={`${t.entry_date}-${t.exit_date}-${i}`} className="data-row">
                  <td className="p-2 text-gray-500">{i + 1}</td>
                  <td className={`p-2 font-semibold ${t.side === 'long' ? 'text-accent' : 'text-danger'}`}>
                    {t.side}
                  </td>
                  <td className="whitespace-nowrap p-2 text-gray-300">{t.entry_date}</td>
                  <td className="whitespace-nowrap p-2 text-gray-300">{t.exit_date}</td>
                  <td className="p-2 text-right tabular-nums text-gray-400">{t.bars_held}</td>
                  <td className="p-2 text-right tabular-nums text-gray-300">{fmtPrice(t.entry_price)}</td>
                  <td className="p-2 text-right tabular-nums text-gray-300">{fmtPrice(t.exit_price)}</td>
                  <td className="p-2 text-right tabular-nums text-gray-400">{fmtQty(t.quantity)}</td>
                  <td className="p-2 text-right tabular-nums text-gray-400">{fmtMoney(t.notional)}</td>
                  <td className="p-2 text-right tabular-nums text-gray-500">{fmtMoney(t.fees)}</td>
                  <td className={`p-2 text-right font-semibold tabular-nums ${t.pnl >= 0 ? 'text-accent' : 'text-danger'}`}>
                    {fmtMoney(t.pnl, true)}
                  </td>
                  <td className={`p-2 text-right font-semibold tabular-nums ${t.return_pct >= 0 ? 'text-accent' : 'text-danger'}`}>
                    {fmtSignedPct(t.return_pct)}
                  </td>
                  <td className="p-2 text-right tabular-nums text-gray-400">{fmtSignedPct(t.mfe_pct, 1)}</td>
                  <td className="p-2 text-right tabular-nums text-gray-500">{fmtSignedPct(t.mae_pct, 1)}</td>
                  <td className="p-2">
                    <Badge variant={meta.variant}>{meta.label}</Badge>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[11px] text-gray-500">
        Closed trades only — an open position at the end of the window is marked in the summary and excluded from the
        ledger. Click a column header to sort.
        {sorted.length > MAX_ROWS ? ` Showing the first ${MAX_ROWS} of ${sorted.length} trades.` : ''}
      </p>
    </Card>
  );
}
