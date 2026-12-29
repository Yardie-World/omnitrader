import { useState } from 'react';
import { Activity, Info, Layers3, Play, ShieldAlert, XCircle } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import type { AlgoListResponse, AlgoSnapshot, AlgoType } from '../../types/execution';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Input } from '../ui/Input';

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,19}$/;
const MAX_VISIBLE_ALGOS = 8;

function fmtQty(value: unknown, digits: number): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : '—';
}

function fmtMoney(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '0.00';
}

function fmtClock(value: unknown): string {
  if (typeof value !== 'string' || !value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function fmtInterval(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—';
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${minutes}m ${rem.toString().padStart(2, '0')}s`;
}

function algoStatusVariant(status: string): 'success' | 'danger' | 'warning' | 'info' | 'neutral' {
  if (status === 'completed') return 'success';
  if (status === 'running') return 'info';
  if (status === 'halted' || status === 'failed') return 'danger';
  return 'neutral';
}

function sliceTickClass(status: string): string {
  switch (status) {
    case 'filled':
      return 'border-accent/50 bg-accent/15 text-accent';
    case 'submitted':
      return 'border-info/40 bg-info/10 text-info';
    case 'retrying':
      return 'border-warning/45 bg-warning/15 text-warning';
    case 'rejected':
    case 'failed':
      return 'border-danger/45 bg-danger/15 text-danger';
    case 'canceled':
      return 'border-border/70 bg-elevated/40 text-gray-500 line-through';
    default:
      return 'border-border/60 bg-base/50 text-gray-500';
  }
}

interface AlgoTradingCardProps {
  symbol: string;
  side: 'buy' | 'sell';
  quantityInput: string;
  assetClass: string;
  data: AlgoListResponse | null;
  loaded?: boolean;
  killSwitch?: boolean;
  rateLimit?: number | null;
  onChanged: () => Promise<void> | void;
}

/**
 * Paper-only TWAP/VWAP execution algorithms. Reuses the order ticket's symbol,
 * side, quantity and asset class; each slice is submitted as a child paper
 * order through the full safety guard by the backend scheduler.
 */
export default function AlgoTradingCard({
  symbol,
  side,
  quantityInput,
  assetClass,
  data,
  loaded = true,
  killSwitch = false,
  rateLimit = null,
  onChanged,
}: AlgoTradingCardProps) {
  const [algoType, setAlgoType] = useState<AlgoType>('twap');
  const [durationInput, setDurationInput] = useState('10');
  const [slicesInput, setSlicesInput] = useState('5');
  const [limitInput, setLimitInput] = useState('');
  const [creating, setCreating] = useState(false);
  const [cancelingId, setCancelingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  const quantity = Number(quantityInput);
  const cleanSymbol = symbol.trim().toUpperCase();
  const symbolValid = SYMBOL_RE.test(cleanSymbol);
  const quantityValid = Number.isFinite(quantity) && quantity > 0;

  const duration = Number(durationInput.trim());
  const durationValid = durationInput.trim() !== '' && Number.isInteger(duration) && duration >= 1 && duration <= 240;
  const slices = Number(slicesInput.trim());
  const slicesValid = slicesInput.trim() !== '' && Number.isInteger(slices) && slices >= 2 && slices <= 100;
  const trimmedLimit = limitInput.trim();
  const limitValue = trimmedLimit === '' ? null : Number(trimmedLimit);
  const limitValid = trimmedLimit === '' || (Number.isFinite(limitValue) && (limitValue as number) > 0);

  const maxPerMinute = data?.max_slices_per_minute ?? rateLimit ?? null;
  const sliceCapacity =
    maxPerMinute !== null && Number.isFinite(maxPerMinute) && durationValid
      ? Math.max(1, duration) * Math.max(1, maxPerMinute)
      : null;
  const capacityExceeded = sliceCapacity !== null && slicesValid && slices > sliceCapacity;

  let validationHint: string | null = null;
  if (!symbolValid || !quantityValid) {
    validationHint = 'Enter a valid symbol and positive quantity in the order ticket first.';
  } else if (!durationValid) {
    validationHint = 'Duration must be a whole number of minutes between 1 and 240.';
  } else if (!slicesValid) {
    validationHint = 'Slices must be a whole number between 2 and 100.';
  } else if (!limitValid) {
    validationHint = 'Limit price must be greater than 0, or leave it blank for market child orders.';
  } else if (capacityExceeded) {
    validationHint = `Too many slices for the duration: ${slices} slices over ${duration} min exceeds the order-rate capacity of ${sliceCapacity} (${maxPerMinute}/min).`;
  }

  const formValid = validationHint === null;
  const canSubmit = formValid && !killSwitch && !creating;

  const intervalSeconds = durationValid && slicesValid ? (duration * 60) / slices : NaN;
  const sliceQty = quantityValid && slicesValid ? quantity / slices : NaN;
  const algos = data?.algos ?? [];
  const visibleAlgos = showAll ? algos : algos.slice(0, MAX_VISIBLE_ALGOS);

  const handleCreate = async () => {
    if (!canSubmit) return;
    setCreating(true);
    setError(null);
    try {
      const res = await apiHelpers.createAlgo({
        symbol: cleanSymbol,
        side,
        quantity,
        asset_class: assetClass,
        algo_type: algoType,
        duration_minutes: duration,
        slices,
        ...(limitValue !== null ? { limit_price: limitValue } : {}),
      });
      const created = res.data?.algo as AlgoSnapshot | undefined;
      toast.success(
        `${algoType.toUpperCase()} algo scheduled — ${created?.slices ?? slices} ${side} slice${slices === 1 ? '' : 's'} for ${cleanSymbol} (paper only)`,
      );
      setLimitInput('');
      await onChanged();
    } catch (err) {
      const detail = errorDetail(err) || 'Could not create the execution algo';
      setError(detail);
      toast.error(detail);
    } finally {
      setCreating(false);
    }
  };

  const handleCancel = async (algo: AlgoSnapshot) => {
    setCancelingId(algo.id);
    setError(null);
    try {
      await apiHelpers.cancelAlgo(algo.id);
      toast.success(`Canceled ${algo.algo_type.toUpperCase()} algo for ${algo.symbol} — pending slices will not be sent`);
      await onChanged();
    } catch (err) {
      const detail = errorDetail(err) || 'Could not cancel the algo';
      setError(detail);
      toast.error(detail);
    } finally {
      setCancelingId(null);
    }
  };

  return (
    <Card
      title="Execution algorithms · TWAP / VWAP"
      right={
        <div className="flex items-center gap-2">
          <Badge variant="success">Demo (paper) only</Badge>
          <Layers3 size={15} className="text-accent" aria-hidden="true" />
        </div>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-5">
            <div className="flex items-start gap-2 rounded-xl border border-border/60 bg-base/30 px-3 py-2 text-[11px] leading-snug text-gray-400">
              <Info size={13} className="mt-0.5 shrink-0 text-gray-500" aria-hidden="true" />
              <span>
                Slices the order ticket&apos;s <span className="font-mono text-gray-200">{side.toUpperCase()}</span>{' '}
                <span className="font-mono text-gray-200">{quantityValid ? fmtQty(quantity, 6) : '—'}</span>{' '}
                <span className="font-mono text-gray-200">{cleanSymbol || '—'}</span> ({assetClass}) over time. Every
                child order goes through the full safety guard as a paper order.
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2" role="group" aria-label="Algo type">
              {(
                [
                  { id: 'twap' as const, label: 'TWAP', detail: 'Equal-sized slices over the duration' },
                  { id: 'vwap' as const, label: 'VWAP', detail: 'U-shaped volume profile (heavier open/close)' },
                ]
              ).map((option) => {
                const active = algoType === option.id;
                return (
                  <button
                    key={option.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setAlgoType(option.id)}
                    className={`rounded-xl border px-3 py-2 text-left transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                      active
                        ? 'border-accent/60 bg-accent/[0.08] shadow-[0_0_26px_-16px_rgb(var(--color-accent)/0.9)]'
                        : 'border-border/70 bg-base/30 hover:border-border hover:bg-elevated/40'
                    }`}
                  >
                    <span className={`block font-mono text-sm font-semibold ${active ? 'text-accent' : 'text-gray-200'}`}>
                      {option.label}
                    </span>
                    <span className="mt-0.5 block text-[10px] leading-snug text-gray-500">{option.detail}</span>
                  </button>
                );
              })}
            </div>

            <div className="grid grid-cols-3 gap-2.5">
              <Input
                label="Duration (min)"
                type="number"
                min={1}
                max={240}
                step={1}
                inputMode="numeric"
                value={durationInput}
                onChange={(e) => setDurationInput(e.target.value)}
              />
              <Input
                label="Slices"
                type="number"
                min={2}
                max={100}
                step={1}
                inputMode="numeric"
                value={slicesInput}
                onChange={(e) => setSlicesInput(e.target.value)}
              />
              <Input
                label="Limit (optional)"
                type="number"
                min={0.0001}
                step="any"
                inputMode="decimal"
                value={limitInput}
                onChange={(e) => setLimitInput(e.target.value)}
                placeholder="Market"
              />
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] text-gray-500">
              {durationValid && slicesValid && (
                <>
                  <span>
                    {slices} slices · ~{fmtQty(sliceQty, 6)} {cleanSymbol || 'shares'} each
                  </span>
                  <span>· one every {fmtInterval(intervalSeconds)}</span>
                </>
              )}
              {sliceCapacity !== null && (
                <>
                  <span>·</span>
                  <span className={capacityExceeded ? 'text-danger' : ''}>
                    rate capacity {sliceCapacity} slices ({maxPerMinute}/min)
                  </span>
                </>
              )}
              {trimmedLimit !== '' && limitValid && <span>· child orders limit @ {fmtQty(limitValue, 6)}</span>}
              {trimmedLimit === '' && <span>· child orders market</span>}
            </div>

            {killSwitch && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-xs leading-snug text-danger"
              >
                <ShieldAlert size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>Kill switch is active — no algo slices can be sent until it is cleared.</span>
              </div>
            )}

            {validationHint && !killSwitch && (
              <p className="text-xs text-warning" role="status">
                {validationHint}
              </p>
            )}

            {error && (
              <div role="alert" className="rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">
                {error}
              </div>
            )}

            <Button
              type="button"
              className="w-full"
              loading={creating}
              disabled={!canSubmit}
              onClick={() => void handleCreate()}
            >
              <Play size={14} aria-hidden="true" /> Start {algoType.toUpperCase()} algo · {side} {cleanSymbol || '—'}
            </Button>

            <p className="text-[11px] leading-relaxed text-gray-500">
              {algoType === 'twap'
                ? 'TWAP splits quantity into equal slices at a steady interval over the duration.'
                : 'VWAP weights slices along a U-shaped intraday volume profile — heavier near the start and end of the window.'}{' '}
              Rate-limited slices are retried automatically; any other rejection halts the algo. Demo account only.
            </p>
          </div>

          <div className="lg:col-span-7">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Activity size={14} className="text-accent" aria-hidden="true" />
                <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                  Scheduled algos
                </span>
                <Badge variant="neutral">{algos.length}</Badge>
              </div>
              {data && (
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  max {data.max_slices_per_minute}/min
                </span>
              )}
            </div>

            {data === null && !loaded && (
              <div className="space-y-2" aria-busy="true">
                <div className="skeleton h-24 rounded-xl" />
                <div className="skeleton h-24 rounded-xl" />
              </div>
            )}

            {data === null && loaded && (
              <div className="rounded-xl border border-warning/35 bg-warning/[0.06] px-3.5 py-3 text-xs text-warning">
                Algo status is unavailable right now. Use Refresh or wait for the next auto-refresh.
              </div>
            )}

            {data !== null && algos.length === 0 && (
              <div className="holo-grid-bg flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 px-4 text-center text-sm text-gray-400">
                <Layers3 size={20} className="text-gray-500" aria-hidden="true" />
                No TWAP/VWAP algos yet
                <span className="max-w-md text-xs leading-relaxed text-gray-500">
                  Choose a duration and slice count on the left to schedule a sliced paper order.
                </span>
              </div>
            )}

            {data !== null && algos.length > 0 && (
              <div className="space-y-2.5">
                {visibleAlgos.map((algo) => {
                  const progress = Math.max(0, Math.min(100, Number(algo.progress_pct) || 0));
                  const running = algo.status === 'running';
                  const children = Array.isArray(algo.children) ? algo.children : [];
                  return (
                    <div key={algo.id} className="rounded-xl border border-border/60 bg-base/30 p-3">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge variant={algo.side === 'buy' ? 'success' : 'danger'}>{algo.side}</Badge>
                            <span className="font-mono text-sm font-semibold text-gray-100">{algo.symbol}</span>
                            <Badge variant="neutral">{algo.algo_type.toUpperCase()}</Badge>
                            <Badge variant={algoStatusVariant(algo.status)}>{algo.status}</Badge>
                          </div>
                          <div className="mt-1 font-mono text-[11px] text-gray-400">
                            {fmtQty(algo.filled_quantity, 6)} / {fmtQty(algo.quantity, 6)} filled
                            {algo.avg_fill_price > 0 && <> @ avg {fmtQty(algo.avg_fill_price, 6)}</>} · notional $
                            {fmtMoney(algo.notional_filled)} ·{' '}
                            {algo.limit_price ? `limit ${fmtQty(algo.limit_price, 6)}` : 'market slices'}
                          </div>
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[11px] text-gray-400">
                            {algo.slices_done}/{algo.slices} slices · {progress.toFixed(0)}%
                          </span>
                          {running && (
                            <Button
                              type="button"
                              variant="secondary"
                              size="sm"
                              loading={cancelingId === algo.id}
                              disabled={cancelingId !== null}
                              onClick={() => void handleCancel(algo)}
                              aria-label={`Cancel ${algo.algo_type} algo for ${algo.symbol}`}
                            >
                              <XCircle size={12} aria-hidden="true" /> Cancel
                            </Button>
                          )}
                        </div>
                      </div>

                      <div
                        className="progress-track mt-2"
                        role="progressbar"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={Math.round(progress)}
                        aria-label={`${algo.algo_type.toUpperCase()} algo progress for ${algo.symbol}`}
                      >
                        <div className="progress-fill" style={{ width: `${progress}%` }} />
                      </div>

                      <div className="mt-2 flex flex-wrap items-center justify-between gap-1 font-mono text-[10px] text-gray-500">
                        <span>
                          Duration {algo.duration_minutes}m · slice every{' '}
                          {fmtInterval(Number(algo.slice_interval_seconds))}
                          {running && algo.next_due_at ? ` · next slice ${fmtClock(algo.next_due_at)}` : ''}
                        </span>
                        <span>
                          Created {fmtClock(algo.created_at)}
                          {algo.completed_at ? ` · finished ${fmtClock(algo.completed_at)}` : ''}
                        </span>
                      </div>

                      {algo.error && (
                        <div
                          role="status"
                          className="mt-2 rounded-lg border border-danger/35 bg-danger/10 px-2.5 py-1.5 text-[11px] leading-snug text-danger"
                        >
                          {algo.error}
                        </div>
                      )}

                      {children.length > 0 && (
                        <div className="mt-2.5 flex flex-wrap gap-1" aria-label="Slice status ticks">
                          {children.map((child) => {
                            const reason = child.last_error
                              ? ` · ${child.last_error}`
                              : typeof child.reason === 'string' && child.reason
                                ? ` · ${child.reason}`
                                : '';
                            return (
                              <span
                                key={child.index}
                                title={`Slice ${child.index + 1}: ${child.status} · qty ${fmtQty(child.quantity, 6)}${
                                  child.attempts > 0 ? ` · attempts ${child.attempts}` : ''
                                }${child.filled_quantity ? ` · filled ${fmtQty(child.filled_quantity, 6)}` : ''}${reason}`}
                                className={`inline-flex h-5 min-w-[1.55rem] items-center justify-center rounded border px-1 font-mono text-[9px] font-semibold tabular-nums ${sliceTickClass(
                                  child.status,
                                )}`}
                              >
                                {child.index + 1}
                              </span>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}

                {algos.length > MAX_VISIBLE_ALGOS && (
                  <div className="flex justify-center">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowAll((value) => !value)}
                    >
                      {showAll ? `Show latest ${MAX_VISIBLE_ALGOS}` : `Show all ${algos.length} algos`}
                    </Button>
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border/50 pt-2 font-mono text-[9px] uppercase tracking-wider text-gray-500">
                  <span className="text-gray-400">Slice ticks:</span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-border/60 bg-base/50" /> Pending
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-info/40 bg-info/20" /> Submitted
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-accent/50 bg-accent/25" /> Filled
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-warning/45 bg-warning/25" /> Retrying
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-danger/45 bg-danger/25" /> Rejected
                    / failed
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-sm border border-border/70 bg-elevated/50" /> Canceled
                  </span>
                </div>
              </div>
            )}

            {data?.note && <p className="mt-3 text-[11px] leading-relaxed text-gray-500">{data.note}</p>}
          </div>
        </div>
      </div>
    </Card>
  );
}
