import { useEffect, useState } from 'react';
import type { ChartBar, ChartInterval } from './types';
import { TV } from './lib/format';
import {
  computeRatingAccuracy,
  type RatingAccuracy,
  type Signal,
  type TechnicalGroupSummary,
  type TechnicalSummary,
} from './lib/indicators';

interface Props {
  summary: TechnicalSummary | null;
  symbol: string;
  interval: ChartInterval;
  loading: boolean;
  bars: ChartBar[];
  precision: number;
}

const SIGNAL_COLOR: Record<Signal, string> = {
  buy: TV.up,
  sell: TV.down,
  neutral: TV.textDim,
};

function recColor(score: number): string {
  if (score >= 0.12) return TV.up;
  if (score <= -0.12) return TV.down;
  return TV.textDim;
}

function Gauge({ score, label }: { score: number; label: string }) {
  const cx = 76;
  const cy = 66;
  const r = 54;
  const clamped = Math.max(-1, Math.min(1, score));
  const angleDeg = 180 - ((clamped + 1) / 2) * 180; // -1 -> 180deg (left), +1 -> 0deg (right)
  const rad = (angleDeg * Math.PI) / 180;
  const nx = cx + Math.cos(rad) * (r - 12);
  const ny = cy - Math.sin(rad) * (r - 12);
  const arc = (startDeg: number, endDeg: number) => {
    const a1 = (startDeg * Math.PI) / 180;
    const a2 = (endDeg * Math.PI) / 180;
    const x1 = cx + Math.cos(a1) * r;
    const y1 = cy - Math.sin(a1) * r;
    const x2 = cx + Math.cos(a2) * r;
    const y2 = cy - Math.sin(a2) * r;
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  };
  const color = recColor(score);
  return (
    <div className="flex flex-col items-center">
      <svg width={152} height={80} viewBox="0 0 152 80" aria-label={`Overall recommendation: ${label}`}>
        <path d={arc(180, 126)} fill="none" stroke="rgba(239, 83, 80, 0.75)" strokeWidth={8} strokeLinecap="round" />
        <path d={arc(120, 60)} fill="none" stroke="rgba(139, 149, 167, 0.35)" strokeWidth={8} />
        <path d={arc(54, 0)} fill="none" stroke="rgba(38, 166, 154, 0.75)" strokeWidth={8} strokeLinecap="round" />
        <line x1={cx} y1={cy} x2={nx.toFixed(1)} y2={ny.toFixed(1)} stroke={color} strokeWidth={3} strokeLinecap="round" />
        <circle cx={cx} cy={cy} r={5} fill={color} />
      </svg>
      <div className="-mt-2 text-base font-bold" style={{ color }} data-testid="technicals-overall">
        {label}
      </div>
    </div>
  );
}

function GroupCard({ title, g }: { title: string; g: TechnicalGroupSummary }) {
  const total = Math.max(1, g.buy + g.sell + g.neutral);
  const label = g.label ?? (g.score >= 0.12 ? 'Buy' : g.score <= -0.12 ? 'Sell' : 'Neutral');
  return (
    <div className="min-w-[180px] flex-1 rounded border p-2" style={{ borderColor: TV.border, background: TV.panelAlt }}>
      <div className="mb-1 flex items-center justify-between text-[10px] font-bold uppercase tracking-wider">
        <span style={{ color: TV.textMuted }}>{title}</span>
        <span style={{ color: recColor(g.score) }}>{label}</span>
      </div>
      <div className="flex h-1.5 w-full overflow-hidden rounded-full" style={{ background: 'rgba(139, 149, 167, 0.2)' }}>
        <div style={{ width: `${(g.sell / total) * 100}%`, background: TV.down }} />
        <div style={{ width: `${(g.neutral / total) * 100}%`, background: 'rgba(139, 149, 167, 0.45)' }} />
        <div style={{ width: `${(g.buy / total) * 100}%`, background: TV.up }} />
      </div>
      <div className="mt-1 flex justify-between text-[10px] tabular-nums">
        <span style={{ color: TV.down }}>Sell {g.sell}</span>
        <span style={{ color: TV.textDim }}>Neutral {g.neutral}</span>
        <span style={{ color: TV.up }}>Buy {g.buy}</span>
      </div>
    </div>
  );
}

export default function TechnicalsPanel({ summary, symbol, interval, loading, bars, precision }: Props) {
  const [accuracy, setAccuracy] = useState<RatingAccuracy | null>(null);
  const [accuracyBusy, setAccuracyBusy] = useState(false);

  useEffect(() => {
    setAccuracy(null);
    setAccuracyBusy(false);
  }, [symbol, interval]);

  if (!summary) {
    return (
      <div className="flex h-full items-center justify-center text-xs" style={{ color: TV.textMuted }}>
        {loading ? 'Computing technicals…' : 'No data to evaluate.'}
      </div>
    );
  }
  const maRows = summary.rows.filter((r) => r.group === 'ma');
  const oscRows = summary.rows.filter((r) => r.group === 'oscillator');
  const overallLabel = summary.overall.label;
  const context = summary.context;

  const runAccuracy = () => {
    if (!bars.length || accuracyBusy) return;
    setAccuracyBusy(true);
    window.setTimeout(() => {
      try {
        setAccuracy(computeRatingAccuracy(bars, interval, precision, 5));
      } catch {
        setAccuracy(null);
      } finally {
        setAccuracyBusy(false);
      }
    }, 20);
  };

  return (
    <div className="flex h-full min-h-0 gap-3 overflow-x-auto p-3" data-testid="technicals-panel">
      {/* Summary column */}
      <div className="flex w-[250px] flex-shrink-0 flex-col overflow-y-auto pr-1">
        <div className="mb-1.5 text-[10px] font-semibold" style={{ color: TV.textDim }}>
          {symbol} · {interval} · lagging 22-indicator snapshot (not a forecast)
        </div>
        <div className="flex items-start gap-2">
          <Gauge score={summary.overall.score} label={overallLabel} />
          <div className="mt-1 flex flex-col gap-1 text-[10px]">
            <span style={{ color: TV.up }}>Buy {summary.overall.buy}</span>
            <span style={{ color: TV.textDim }}>Neutral {summary.overall.neutral}</span>
            <span style={{ color: TV.down }}>Sell {summary.overall.sell}</span>
            <span className="mt-1 max-w-[96px] leading-tight" style={{ color: TV.textMuted }}>
              Lagging snapshot — not a prediction. No accuracy is guaranteed.
            </span>
          </div>
        </div>
        <div className="mt-1 flex gap-2">
          <GroupCard title="Oscillators" g={summary.oscillator} />
          <GroupCard title="Moving avg" g={summary.ma} />
        </div>
        {context && (
          <div className="mt-1.5 space-y-1" data-testid="technicals-context">
            <div className="text-[9px] font-semibold uppercase tracking-wide" style={{ color: TV.textMuted }}>
              Signal risk check
              {context.rsi != null ? ` · RSI ${context.rsi.toFixed(1)}` : ''}
              {context.adx != null ? ` · ADX ${context.adx.toFixed(1)}` : ''}
            </div>
            {context.warnings.map((warning, i) => (
              <div
                key={i}
                data-testid="technicals-context-warning"
                className="rounded border px-1.5 py-1 text-[9px] leading-tight"
                style={{
                  borderColor: 'rgba(245, 158, 11, 0.35)',
                  background: 'rgba(245, 158, 11, 0.10)',
                  color: TV.warning,
                }}
              >
                {warning}
              </div>
            ))}
          </div>
        )}
        <div className="mt-1.5" data-testid="technicals-accuracy">
          <button
            type="button"
            onClick={runAccuracy}
            disabled={accuracyBusy || !bars.length}
            data-testid="technicals-accuracy-btn"
            className="rounded border px-1.5 py-0.5 text-[9px] font-semibold disabled:opacity-50"
            style={{
              borderColor: TV.border,
              color: TV.accentText,
              background: 'rgba(41, 98, 255, 0.12)',
            }}
            title="Evaluate this exact rating on recent history: at each past bar, what happened over the next 5 bars?"
          >
            {accuracyBusy ? 'Testing history…' : 'Check historical hit rate (next 5 bars)'}
          </button>
          {accuracy && (
            <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textDim }} data-testid="technicals-accuracy-result">
              {accuracy.accuracy != null ? (
                <>
                  <span style={{ color: TV.text }}>
                    {Math.round(accuracy.accuracy * 100)}% hit ({accuracy.hits}/{accuracy.directional})
                  </span>
                  {' · '}Buy {accuracy.buySignals ? `${Math.round((accuracy.buyHits / accuracy.buySignals) * 100)}%` : '—'} ({accuracy.buySignals})
                  {' · '}Sell {accuracy.sellSignals ? `${Math.round((accuracy.sellHits / accuracy.sellSignals) * 100)}%` : '—'} ({accuracy.sellSignals})
                  {' · '}baseline up {accuracy.baselineUpRate != null ? `${Math.round(accuracy.baselineUpRate * 100)}%` : '—'}
                  <div style={{ color: TV.textMuted }}>
                    Last {accuracy.windowBars} bars, sampled every 4. Past frequency only — not a promise.
                  </div>
                </>
              ) : (
                'Not enough directional signals in the recent window to measure.'
              )}
            </div>
          )}
        </div>
      </div>

      {/* Detail tables */}
      <div className="grid min-w-0 flex-1 grid-cols-1 gap-3 overflow-y-auto pr-1 xl:grid-cols-2">
        {[{ title: 'Moving averages', rows: maRows }, { title: 'Oscillators', rows: oscRows }].map((group) => (
          <div key={group.title} className="rounded border" style={{ borderColor: TV.border, background: TV.panelAlt }}>
            <div
              className="sticky top-0 flex items-center justify-between border-b px-2 py-1 text-[10px] font-bold uppercase tracking-wider"
              style={{ borderColor: TV.border, background: TV.panelAlt, color: TV.textDim }}
            >
              <span>{group.title}</span>
              <span>Value · Signal</span>
            </div>
            <table className="w-full border-collapse text-[11px]">
              <tbody>
                {group.rows.map((r, i) => (
                  <tr key={`${r.name}-${i}`} className="border-b last:border-b-0" style={{ borderColor: TV.borderSoft }}>
                    <td className="whitespace-nowrap px-2 py-1" style={{ color: TV.text }}>{r.name}</td>
                    <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums" style={{ color: TV.textDim }}>{r.value}</td>
                    <td className="whitespace-nowrap px-2 py-1 text-right">
                      <span className="text-[10px] font-semibold uppercase tracking-wide" style={{ color: SIGNAL_COLOR[r.signal] }}>
                        {r.signal}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </div>
    </div>
  );
}
