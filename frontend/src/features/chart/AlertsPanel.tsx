import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bell, Trash2 } from 'lucide-react';
import type { PriceAlert } from './types';
import { TV, formatPrice, newId, timeAgo } from './lib/format';

interface Props {
  alerts: PriceAlert[];
  activeSymbol: string;
  currentPrice: number | null;
  precision: number;
  onCreate: (condition: 'above' | 'below', price: number, note: string) => boolean;
  onRemove: (id: string) => void;
  onClearInactive: () => void;
}

export function makeAlert(
  symbol: string, condition: 'above' | 'below', price: number, note: string, precision: number, name?: string,
): PriceAlert {
  return {
    id: newId('alrt'),
    symbol,
    name,
    condition,
    price,
    note,
    createdAt: Date.now(),
    active: true,
    precision,
  };
}

export default function AlertsPanel({
  alerts,
  activeSymbol,
  currentPrice,
  precision,
  onCreate,
  onRemove,
  onClearInactive,
}: Props) {
  const [condition, setCondition] = useState<'above' | 'below'>('above');
  const [priceDraft, setPriceDraft] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');

  // Reset the price field whenever the active instrument (or its precision) changes.
  useEffect(() => {
    setPriceDraft(currentPrice != null ? currentPrice.toFixed(precision) : '');
    setError('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSymbol, precision]);

  const submit = () => {
    const price = Number(priceDraft);
    if (!Number.isFinite(price) || price <= 0) {
      setError('Enter a positive alert price.');
      return;
    }
    const ok = onCreate(condition, price, note.trim().slice(0, 80));
    if (ok) {
      setNote('');
      setError('');
      setPriceDraft(currentPrice != null ? currentPrice.toFixed(precision) : '');
    }
  };

  const activeCount = alerts.filter((a) => a.active).length;
  const hasInactive = alerts.some((a) => !a.active);

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="alerts-panel">
      {/* Create form */}
      <div className="flex flex-shrink-0 flex-wrap items-center gap-2 border-b px-3 py-2" style={{ borderColor: TV.border }}>
        <span className="text-[11px] font-bold" style={{ color: TV.text }}>{activeSymbol}</span>
        <select
          aria-label="Alert condition"
          value={condition}
          onChange={(e) => setCondition(e.target.value as 'above' | 'below')}
          className="h-7 rounded border px-1.5 text-[11px] outline-none"
          style={{ background: TV.bg, borderColor: TV.border, color: TV.text }}
        >
          <option value="above">Crossing above</option>
          <option value="below">Crossing below</option>
        </select>
        <input
          type="number"
          step="any"
          min="0"
          value={priceDraft}
          onChange={(e) => {
            setPriceDraft(e.target.value);
            if (error) setError('');
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') submit();
          }}
          aria-label="Alert price"
          placeholder="Price"
          className="h-7 w-28 rounded border px-2 text-[11px] tabular-nums outline-none focus:border-blue-500"
          style={{ background: TV.bg, borderColor: TV.border, color: TV.text }}
        />
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') submit();
          }}
          maxLength={80}
          aria-label="Alert note"
          placeholder="Note (optional)"
          className="h-7 min-w-[140px] flex-1 rounded border px-2 text-[11px] outline-none focus:border-blue-500"
          style={{ background: TV.bg, borderColor: TV.border, color: TV.text }}
        />
        <button
          type="button"
          onClick={submit}
          disabled={currentPrice == null}
          className="flex h-7 items-center gap-1 rounded px-3 text-[11px] font-semibold text-white transition-opacity disabled:opacity-40"
          style={{ background: TV.accent }}
          data-testid="create-alert"
        >
          <Bell size={12} />
          Create alert
        </button>
        {error && <span className="text-[10px]" style={{ color: TV.down }}>{error}</span>}
        <Link
          to="/settings?tab=telegram"
          data-testid="alerts-telegram-link"
          className="ml-auto flex h-7 shrink-0 items-center gap-1 rounded border px-2 text-[11px] font-semibold transition-opacity hover:opacity-80"
          style={{ borderColor: TV.accent, color: TV.accentText, background: 'rgba(41, 98, 255, 0.12)' }}
          title="Open Settings → Telegram Alerts: active hours window and bot commands"
        >
          Telegram alerts &amp; active hours
        </Link>
      </div>

      {/* List */}
      <div className="flex flex-shrink-0 items-center justify-between px-3 pt-1.5 text-[10px]" style={{ color: TV.textMuted }}>
        <span>
          Price alerts — {activeCount} active · {alerts.length - activeCount} triggered. Browser notification + in-app toast fire when the last price crosses the level (checked every 15s).
        </span>
        {hasInactive && (
          <button
            type="button"
            onClick={onClearInactive}
            className="rounded px-2 py-0.5 text-[10px] font-semibold hover:bg-overlay/5"
            style={{ color: TV.textDim }}
          >
            Clear triggered
          </button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-2">
        {alerts.length === 0 ? (
          <div className="py-4 text-center text-[11px]" style={{ color: TV.textMuted }}>
            No alerts yet. Create one above for {activeSymbol} (or any watchlist instrument).
          </div>
        ) : (
          <table className="w-full border-collapse text-[11px]">
            <tbody>
              {[...alerts].reverse().map((a) => {
                const up = a.condition === 'above';
                return (
                  <tr key={a.id} className="border-b last:border-b-0" style={{ borderColor: TV.borderSoft }}>
                    <td className="w-6 whitespace-nowrap py-1">
                      <Bell size={12} style={{ color: a.active ? (up ? TV.up : TV.down) : TV.textMuted }} />
                    </td>
                    <td className="whitespace-nowrap py-1 pr-2 font-bold" style={{ color: TV.text }}>{a.symbol}</td>
                    <td className="whitespace-nowrap py-1 pr-2" style={{ color: TV.textDim }}>
                      {a.name ? <span className="mr-1 text-[10px] opacity-70">{a.name}</span> : null}
                      crossing {up ? 'above' : 'below'}{' '}
                      <span className="font-semibold tabular-nums" style={{ color: TV.text }}>
                        {formatPrice(a.price, a.precision)}
                      </span>
                    </td>
                    <td className="max-w-[220px] truncate py-1 pr-2 text-[10px]" style={{ color: TV.textMuted }}>
                      {a.note || '—'}
                    </td>
                    <td className="whitespace-nowrap py-1 pr-2 text-right">
                      {a.active ? (
                        <span className="rounded px-1.5 py-0.5 text-[9px] font-bold uppercase" style={{ background: 'rgba(41, 98, 255, 0.18)', color: TV.accentText }}>
                          Active
                        </span>
                      ) : (
                        <span
                          className="rounded px-1.5 py-0.5 text-[9px] font-bold"
                          style={{ background: 'rgba(245, 158, 11, 0.16)', color: TV.warning }}
                        >
                          Triggered {a.triggeredPrice != null ? `@ ${formatPrice(a.triggeredPrice, a.precision)}` : ''}
                          {a.triggeredAt ? ` · ${timeAgo(Math.floor(a.triggeredAt / 1000))}` : ''}
                        </span>
                      )}
                    </td>
                    <td className="w-6 whitespace-nowrap py-1 text-right">
                      <button
                        type="button"
                        onClick={() => onRemove(a.id)}
                        aria-label={`Delete alert for ${a.symbol}`}
                        title="Delete alert"
                        className="rounded p-0.5 hover:bg-overlay/10"
                        style={{ color: TV.textMuted }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
