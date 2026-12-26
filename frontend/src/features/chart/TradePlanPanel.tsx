import { Link } from 'react-router-dom';
import { TV } from './lib/format';
import type { MultiTimeframePlan, TradePlan } from './types';

interface Props {
  data: TradePlan | null;
  loading: boolean;
  error: string | null;
  riskPct: number;
  onRiskChange: (value: number) => void;
  accountSize: number;
  onAccountChange: (value: number) => void;
  showLines: boolean;
  onToggleLines: (next: boolean) => void;
  multi: MultiTimeframePlan | null;
  alertTimeframes: string[];
  onToggleAlertTimeframe: (tf: string) => void;
}

const TF_OPTIONS = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];

function fmt(value: number | null | undefined, precision = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return Number(value).toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: precision });
}

function PlanRow({ label, value, color, sub }: { label: string; value: string; color?: string; sub?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-2 py-0.5">
      <span className="text-[10px] uppercase tracking-wide" style={{ color: TV.textMuted }}>{label}</span>
      <span className="text-right text-[11px] font-semibold tabular-nums" style={{ color: color ?? TV.text }}>
        {value}
        {sub && <span className="ml-1 text-[9px] font-normal" style={{ color: TV.textDim }}>{sub}</span>}
      </span>
    </div>
  );
}

export default function TradePlanPanel({
  data, loading, error, riskPct, onRiskChange, accountSize, onAccountChange,
  showLines, onToggleLines, multi, alertTimeframes, onToggleAlertTimeframe,
}: Props) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-xs" style={{ color: TV.down }}>
        {error}
      </div>
    );
  }
  if (!data) {
    return (
      <div className="flex h-full items-center justify-center text-xs" style={{ color: TV.textMuted }}>
        {loading ? 'Building trade plan…' : 'No plan available.'}
      </div>
    );
  }

  const { plan, levels, sessions } = data;
  const p = data.precision;
  const long = plan.bias === 'long';
  const biasColor = long ? TV.up : TV.down;

  return (
    <div className="flex h-full min-h-0 gap-3 overflow-x-auto p-3" data-testid="trade-plan-panel">
      {/* ---- Plan column ---- */}
      <div className="flex w-[250px] flex-shrink-0 flex-col overflow-y-auto">
        <div className="mb-1 flex items-center justify-between">
          <span className="text-[10px] font-semibold" style={{ color: TV.textDim }}>
            {data.symbol} · {data.interval} · conditional structure plan (not a forecast)
          </span>
          <span
            className="rounded px-1.5 py-0.5 text-[10px] font-bold uppercase"
            style={{ background: long ? 'rgba(38,166,154,0.16)' : 'rgba(239,83,80,0.16)', color: biasColor }}
          >
            {long ? 'BUY' : 'SELL'} bias · {plan.confidence}
          </span>
        </div>

        {multi && (
          <div className="mt-1 flex items-center gap-1 overflow-x-auto whitespace-nowrap text-[10px]" style={{ color: TV.textDim }}>
            <span className="rounded px-1 font-bold" style={{
              background: multi.signal.action === 'BUY' ? 'rgba(38,166,154,0.16)'
                : multi.signal.action === 'SELL' ? 'rgba(239,83,80,0.16)' : 'rgba(139,149,167,0.16)',
              color: multi.signal.action === 'BUY' ? TV.up : multi.signal.action === 'SELL' ? TV.down : TV.textDim,
            }}>
              MTF {multi.signal.action}
            </span>
            {Object.entries(multi.timeframes).map(([iv, f]) => (
              <span key={iv} className="rounded px-1 tabular-nums" style={{
                color: f.action === 'BUY' ? TV.up : f.action === 'SELL' ? TV.down : TV.textDim,
              }}>
                {iv}:{f.action ?? '—'}
              </span>
            ))}
          </div>
        )}

        <div className="mt-1 flex items-center gap-1 overflow-x-auto whitespace-nowrap text-[10px]" style={{ color: TV.textMuted }}>
          <span className="shrink-0">Alerts:</span>
          {TF_OPTIONS.map((tf) => {
            const on = alertTimeframes.includes(tf);
            return (
              <button
                key={tf}
                type="button"
                onClick={() => onToggleAlertTimeframe(tf)}
                aria-pressed={on}
                data-testid={`alert-tf-${tf}`}
                className="rounded border px-1 tabular-nums"
                style={{
                  borderColor: on ? TV.accent : TV.border,
                  color: on ? TV.accentText : TV.textDim,
                  background: on ? 'rgba(41, 98, 255, 0.16)' : 'transparent',
                }}
              >
                {tf}
              </button>
            );
          })}
          <Link
            to="/settings?tab=telegram"
            data-testid="plan-telegram-settings-link"
            className="ml-1 shrink-0 rounded border px-1 font-semibold hover:opacity-80"
            style={{ borderColor: TV.accent, color: TV.accentText, background: 'rgba(41, 98, 255, 0.10)' }}
            title="Open Settings → Telegram Alerts: active hours window, bot commands and test message"
          >
            Alert hours →
          </Link>
        </div>

        <div className="rounded border p-2" style={{ borderColor: TV.border, background: TV.panelAlt }}>
          <PlanRow label="Entry" value={fmt(plan.entry, p)} />
          <PlanRow label="Stop" value={fmt(plan.stop, p)} color={TV.down}
            sub={plan.stop_pips != null ? `${plan.stop_pips} pips` : `${plan.stop_pct}%`} />
          <PlanRow label="Take 1" value={fmt(plan.tp1, p)} color={TV.up}
            sub={plan.tp1_pips != null ? `${plan.tp1_pips} pips` : `${plan.tp1_pct}%`} />
          <PlanRow label="Take 2" value={fmt(plan.tp2, p)} color={TV.up}
            sub={plan.tp2_pips != null ? `${plan.tp2_pips} pips` : undefined} />
          <PlanRow label="R:R (TP1)" value={`${plan.risk_reward.toFixed(2)} : 1`}
            color={plan.risk_reward >= 1.5 ? TV.up : TV.warning} />
          <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
            Conditional scenario, not a prediction. Invalid if price {long ? 'closes below' : 'closes above'} the stop.
          </div>
        </div>

        <button
          type="button"
          onClick={() => onToggleLines(!showLines)}
          aria-pressed={showLines}
          data-testid="plan-draw-lines"
          className="mt-1.5 flex items-center justify-center gap-1 rounded border px-2 py-1 text-[10px] font-semibold transition-colors"
          style={{
            borderColor: showLines ? TV.accent : TV.border,
            color: showLines ? TV.accentText : TV.textDim,
            background: showLines ? 'rgba(41, 98, 255, 0.16)' : 'transparent',
          }}
        >
          {showLines ? 'Hide entry / stop / TP lines' : 'Draw entry / stop / TP on chart'}
        </button>

        <div className="mt-1.5 flex items-center gap-1.5 text-[10px]" style={{ color: TV.textDim }}>
          <label className="flex items-center gap-1">
            Risk %
            <input
              type="number" min={0.1} max={10} step={0.1} value={riskPct}
              onChange={(e) => onRiskChange(Math.max(0.1, Math.min(10, Number(e.target.value) || 0.1)))}
              className="w-12 rounded border bg-transparent px-1 py-0.5 text-[10px] tabular-nums"
              style={{ borderColor: TV.border, color: TV.text }}
              aria-label="Risk percent per trade"
            />
          </label>
          <label className="flex items-center gap-1">
            Acct
            <input
              type="number" min={100} step={1000} value={accountSize}
              onChange={(e) => onAccountChange(Math.max(100, Number(e.target.value) || 100000))}
              className="w-20 rounded border bg-transparent px-1 py-0.5 text-[10px] tabular-nums"
              style={{ borderColor: TV.border, color: TV.text }}
              aria-label="Account size"
            />
          </label>
        </div>
        <div className="mt-1 text-[10px]" style={{ color: TV.textMuted }}>
          Risk {fmt(plan.risk_amount, 2)} · Size {fmt(plan.position_size, 4)} · Notional {fmt(plan.notional, 2)}
        </div>
        <div className="mt-0.5 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
          {plan.basis}. Not investment advice.
        </div>
      </div>

      {/* ---- Key levels column ---- */}
      <div className="flex min-w-[300px] flex-1 flex-col">
        <div className="mb-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
          Key levels (nearest first)
        </div>
        <div className="grid flex-1 grid-cols-2 gap-3 overflow-y-auto">
          <div className="rounded border" style={{ borderColor: TV.border, background: TV.panelAlt }}>
            <div className="border-b px-2 py-1 text-[10px] font-bold uppercase tracking-wider"
              style={{ borderColor: TV.border, color: TV.down }}>
              Resistance
            </div>
            {levels.resistances.length === 0 && (
              <div className="px-2 py-1 text-[10px]" style={{ color: TV.textMuted }}>none detected</div>
            )}
            {levels.resistances.map((r, i) => (
              <div key={`r-${i}`} className="flex justify-between px-2 py-0.5 text-[11px] tabular-nums"
                style={{ color: TV.text }}>
                <span>{fmt(r.price, p)}</span>
                <span style={{ color: TV.textDim }}>{r.distance_pct > 0 ? '+' : ''}{r.distance_pct}% · {r.kind}</span>
              </div>
            ))}
          </div>
          <div className="rounded border" style={{ borderColor: TV.border, background: TV.panelAlt }}>
            <div className="border-b px-2 py-1 text-[10px] font-bold uppercase tracking-wider"
              style={{ borderColor: TV.border, color: TV.up }}>
              Support
            </div>
            {levels.supports.length === 0 && (
              <div className="px-2 py-1 text-[10px]" style={{ color: TV.textMuted }}>none detected</div>
            )}
            {levels.supports.map((s, i) => (
              <div key={`s-${i}`} className="flex justify-between px-2 py-0.5 text-[11px] tabular-nums"
                style={{ color: TV.text }}>
                <span>{fmt(s.price, p)}</span>
                <span style={{ color: TV.textDim }}>{s.distance_pct}% · {s.kind}</span>
              </div>
            ))}
          </div>
        </div>
        {(levels.pivots.p || levels.prev_day.high || levels.prev_week.high) && (
          <div className="mt-1 text-[10px]" style={{ color: TV.textMuted }}>
            {levels.pivots.p ? `Pivot ${fmt(levels.pivots.p, p)} · ` : ''}
            {levels.prev_day.high ? `Prev day ${fmt(Number(levels.prev_day.low), p)}–${fmt(Number(levels.prev_day.high), p)} · ` : ''}
            {levels.prev_week.high ? `Prev week ${fmt(Number(levels.prev_week.low), p)}–${fmt(Number(levels.prev_week.high), p)}` : ''}
          </div>
        )}
      </div>

      {/* ---- Session activity column ---- */}
      <div className="flex w-[220px] flex-shrink-0 flex-col">
        <div className="mb-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
          Most active {sessions.basis === 'hour' ? 'hours (UTC)' : 'weekdays'}
        </div>
        <div className="flex-1 space-y-1 overflow-y-auto">
          {sessions.buckets.slice(0, 10).map((b) => (
            <div key={b.label} className="flex items-center gap-1.5">
              <span className="w-16 shrink-0 text-[10px] tabular-nums" style={{ color: TV.textDim }}>{b.label}</span>
              <div className="h-1.5 flex-1 overflow-hidden rounded-full" style={{ background: 'rgba(139,149,167,0.18)' }}>
                <div className="h-full rounded-full" style={{ width: `${Math.round(b.activity * 100)}%`, background: TV.accent }} />
              </div>
            </div>
          ))}
        </div>
        <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
          {sessions.note}
        </div>
      </div>
    </div>
  );
}