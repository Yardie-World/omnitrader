import { Activity, Info, ReceiptText, TriangleAlert } from 'lucide-react';
import type { AccountMode } from '../../stores/accountStore';
import { ORDER_TYPE_LABELS, type TcaResponse } from '../../types/execution';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';

function fmtMoney(value: unknown, maxDigits = 2): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: maxDigits })}`;
}

function fmtSignedMoney(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (value === 0) return '$0.00';
  const sign = value > 0 ? '+' : '-';
  return `${sign}$${Math.abs(value).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  })}`;
}

function fmtBps(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(2)} bps`;
}

function shortfallTone(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return 'text-gray-200';
  return value > 0 ? 'text-danger' : 'text-accent';
}

function fmtQty(value: unknown, digits: number): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : '—';
}

function fmtPrice(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (value === 0) return '0';
  const abs = Math.abs(value);
  const digits = abs >= 1 ? 4 : abs >= 0.01 ? 6 : 10;
  return value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

function fmtTime(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

function Tile({
  label,
  value,
  hint,
  tone = 'text-gray-100',
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: string;
}) {
  return (
    <div className="rounded-lg border border-border/60 bg-base/30 px-3 py-2.5">
      <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-lg font-semibold leading-none tabular-nums ${tone}`}>{value}</div>
      {hint && <div className="mt-1.5 text-[10px] leading-snug text-gray-500">{hint}</div>}
    </div>
  );
}

interface TcaCardProps {
  data: TcaResponse | null;
  loaded?: boolean;
  mode: AccountMode;
}

/**
 * Transaction cost analysis for filled orders: implementation shortfall vs. the
 * reference price captured at placement, grouped by order type and listed per
 * fill. Positive bps means the fill was worse than the placement reference.
 */
export default function TcaCard({ data, loaded = true, mode }: TcaCardProps) {
  const isReal = mode === 'real';
  const summary = data?.summary ?? null;

  return (
    <Card
      title="Transaction cost analysis · TCA"
      right={
        <div className="flex items-center gap-2">
          <Badge variant={isReal ? 'danger' : 'success'}>{isReal ? 'Real account fills' : 'Demo · paper fills'}</Badge>
          <Activity size={15} className="text-accent" aria-hidden="true" />
        </div>
      }
    >
      <div className="space-y-4">
        {data === null && !loaded && (
          <div className="space-y-3" aria-busy="true">
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
              {Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="skeleton h-[68px] rounded-lg" />
              ))}
            </div>
            <div className="skeleton h-32 rounded-xl" />
          </div>
        )}

        {data === null && loaded && (
          <div
            role="status"
            className="rounded-xl border border-warning/35 bg-warning/[0.06] px-3.5 py-3 text-xs leading-relaxed text-warning"
          >
            Transaction cost analysis is unavailable right now. Use Refresh or wait for the next auto-refresh.
          </div>
        )}

        {data !== null && summary !== null && (
          <>
            {summary.n_filled_orders === 0 ? (
              <div className="holo-grid-bg flex min-h-[200px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 px-4 text-center">
                <ReceiptText size={20} className="text-gray-500" aria-hidden="true" />
                <div className="text-sm text-gray-300">No filled orders to analyze yet</div>
                <p className="max-w-xl text-xs leading-relaxed text-gray-500">
                  TCA compares each completed order&apos;s fill price with the reference price captured at placement.
                  Once orders fill on the {isReal ? 'Real' : 'Demo (paper)'} account, implementation shortfall, fees
                  and all-in bps appear here automatically.
                </p>
              </div>
            ) : summary.n_covered === 0 ? (
              <div
                role="status"
                className="flex items-start gap-2 rounded-xl border border-warning/40 bg-warning/[0.07] px-3.5 py-3 text-xs leading-relaxed text-warning"
              >
                <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>
                  {summary.n_filled_orders} filled {summary.n_filled_orders === 1 ? 'order' : 'orders'} in this
                  account, but none had a usable placement reference price ({summary.n_uncovered} uncovered). Shortfall
                  statistics need a stored reference price. Reported fees:{' '}
                  <span className="font-mono font-semibold">{fmtMoney(summary.total_fees, 4)}</span>.
                </span>
              </div>
            ) : (
              <>
                <p className="text-[11px] leading-relaxed text-gray-500">
                  Implementation shortfall vs. the placement reference price.{' '}
                  <span className="text-danger">Positive bps = worse</span> than reference;{' '}
                  <span className="text-accent">negative bps = price improvement</span>. Fees are reported separately
                  and included in all-in bps.
                </p>

                {summary.n_uncovered > 0 && (
                  <div
                    role="status"
                    className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/[0.06] px-3 py-2 text-[11px] leading-relaxed text-warning"
                  >
                    <TriangleAlert size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
                    <span>
                      {summary.n_uncovered} of {summary.n_filled_orders} filled order
                      {summary.n_filled_orders === 1 ? '' : 's'} had no usable placement reference price. Those fills
                      are excluded from shortfall statistics, though any reported fees are still counted in broker
                      fees. Coverage: {summary.coverage_pct.toFixed(1)}%.
                    </span>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
                  <Tile
                    label="Weighted avg shortfall"
                    value={fmtBps(summary.avg_shortfall_bps)}
                    hint="Notional-weighted, excludes fees"
                    tone={shortfallTone(summary.avg_shortfall_bps)}
                  />
                  <Tile
                    label="All-in cost"
                    value={fmtBps(summary.all_in_bps)}
                    hint="Shortfall + fees, weighted"
                    tone={shortfallTone(summary.all_in_bps)}
                  />
                  <Tile
                    label="Median shortfall"
                    value={fmtBps(summary.median_shortfall_bps)}
                    hint="Typical covered fill"
                    tone={shortfallTone(summary.median_shortfall_bps)}
                  />
                  <Tile
                    label="90th percentile"
                    value={fmtBps(summary.p90_shortfall_bps)}
                    hint="Tail execution drag"
                    tone={shortfallTone(summary.p90_shortfall_bps)}
                  />
                  <Tile
                    label="Worst fill"
                    value={fmtBps(summary.worst_shortfall_bps)}
                    hint="Largest shortfall"
                    tone={shortfallTone(summary.worst_shortfall_bps)}
                  />
                  <Tile
                    label="Best fill"
                    value={fmtBps(summary.best_shortfall_bps)}
                    hint="Largest price improvement"
                    tone={shortfallTone(summary.best_shortfall_bps)}
                  />
                  <Tile
                    label="Total shortfall cost"
                    value={fmtSignedMoney(summary.total_shortfall_cost)}
                    hint="Dollar impact vs. placement reference"
                    tone={shortfallTone(summary.total_shortfall_cost)}
                  />
                  <Tile
                    label="Broker fees"
                    value={fmtMoney(summary.total_fees, 4)}
                    hint="Reported fees, separate from shortfall"
                  />
                  <Tile
                    label="Covered notional"
                    value={fmtMoney(summary.total_notional, 2)}
                    hint={`${summary.n_covered} covered fill${summary.n_covered === 1 ? '' : 's'}`}
                  />
                  <Tile
                    label="Coverage"
                    value={`${summary.coverage_pct.toFixed(1)}%`}
                    hint={`${summary.n_covered} of ${summary.n_filled_orders} filled orders · ${summary.n_uncovered} uncovered`}
                    tone={summary.n_uncovered > 0 ? 'text-warning' : 'text-accent'}
                  />
                </div>

                <div>
                  <div className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                    Shortfall by order type
                  </div>
                  {summary.by_order_type.length === 0 ? (
                    <p className="text-xs text-gray-500">No covered fills by order type.</p>
                  ) : (
                    <div className="overflow-x-auto rounded-lg border border-border/60">
                      <table className="table-holo w-full min-w-[560px] text-xs font-mono">
                        <caption className="sr-only">Implementation shortfall grouped by order type</caption>
                        <thead>
                          <tr>
                            <th scope="col" className="p-2 text-left font-semibold">
                              Order type
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Fills
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Notional
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Shortfall cost
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Shortfall (bps)
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {summary.by_order_type.map((bucket) => (
                            <tr key={bucket.order_type} className="data-row">
                              <td className="p-2 text-gray-200">
                                {ORDER_TYPE_LABELS[bucket.order_type] ?? bucket.order_type}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-300">{bucket.count}</td>
                              <td className="p-2 text-right tabular-nums text-gray-300">
                                {fmtMoney(bucket.notional, 2)}
                              </td>
                              <td
                                className={`p-2 text-right tabular-nums ${shortfallTone(bucket.shortfall_cost)}`}
                              >
                                {fmtSignedMoney(bucket.shortfall_cost)}
                              </td>
                              <td
                                className={`p-2 text-right font-semibold tabular-nums ${shortfallTone(
                                  bucket.shortfall_bps,
                                )}`}
                              >
                                {fmtBps(bucket.shortfall_bps)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                <div>
                  <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                      Recent covered fills
                    </span>
                    <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                      showing {data.orders.length} of {summary.n_covered} covered · newest first
                    </span>
                  </div>
                  {data.orders.length === 0 ? (
                    <p className="text-xs text-gray-500">No covered fills in the returned window.</p>
                  ) : (
                    <div className="overflow-x-auto rounded-lg border border-border/60">
                      <table className="table-holo w-full min-w-[1020px] text-xs font-mono">
                        <caption className="sr-only">
                          Recent filled orders compared with their placement reference price
                        </caption>
                        <thead>
                          <tr>
                            <th scope="col" className="p-2 text-left font-semibold">
                              Time
                            </th>
                            <th scope="col" className="p-2 text-left font-semibold">
                              Symbol
                            </th>
                            <th scope="col" className="p-2 text-left font-semibold">
                              Side
                            </th>
                            <th scope="col" className="p-2 text-left font-semibold">
                              Type
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Qty
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Ref
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Fill
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Shortfall
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Cost
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Notional
                            </th>
                            <th scope="col" className="p-2 text-right font-semibold">
                              Fee
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {data.orders.map((order) => (
                            <tr key={order.order_id} className="data-row">
                              <td className="p-2 text-gray-400">{fmtTime(order.created_at)}</td>
                              <td className="p-2 font-semibold text-gray-100">{order.symbol}</td>
                              <td
                                className={`p-2 font-semibold ${
                                  order.side === 'buy' ? 'text-accent' : 'text-danger'
                                }`}
                              >
                                {order.side}
                              </td>
                              <td className="p-2 text-gray-300">
                                {ORDER_TYPE_LABELS[order.order_type] ?? order.order_type}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-300">
                                {fmtQty(order.quantity, 6)}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-300">
                                {fmtPrice(order.reference_price)}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-100">
                                {fmtPrice(order.fill_price)}
                              </td>
                              <td
                                className={`p-2 text-right font-semibold tabular-nums ${shortfallTone(
                                  order.shortfall_bps,
                                )}`}
                              >
                                {fmtBps(order.shortfall_bps)}
                              </td>
                              <td
                                className={`p-2 text-right tabular-nums ${shortfallTone(order.cost)}`}
                              >
                                {fmtSignedMoney(order.cost)}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-300">
                                {fmtMoney(order.notional, 2)}
                              </td>
                              <td className="p-2 text-right tabular-nums text-gray-300">
                                {order.fee === null || order.fee === undefined
                                  ? '—'
                                  : fmtMoney(order.fee, 4)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </>
            )}

            <div className="rounded-xl border border-border/60 bg-base/30 p-3 text-[11px] leading-relaxed text-gray-500">
              <div className="mb-1 flex items-center gap-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                <Info size={13} aria-hidden="true" /> Method &amp; assumptions
              </div>
              <p>{data.method}</p>
              <p className="mt-1.5">{data.note}</p>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
