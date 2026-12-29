import { RefreshCw } from 'lucide-react';
import type { ChartInterval, EdgeCalendarEvent, EdgeResult, EdgeStats } from './types';
import { TV, safeExternalUrl } from './lib/format';

interface Props {
  data: EdgeResult | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  symbol: string;
  interval: ChartInterval;
}

function actionColor(action: string): string {
  if (action === 'BUY') return TV.up;
  if (action === 'SELL') return TV.down;
  return TV.textDim;
}

function pct(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '—' : `${(value * 100).toFixed(0)}%`;
}

function statsText(s: EdgeStats | null | undefined): string {
  if (!s || !s.signals) return 'no signals';
  return `${pct(s.hit_rate)} (${s.hits}/${s.signals})${s.low_sample ? ' · low sample' : ''}`;
}

function eventWhen(e: EdgeCalendarEvent): string {
  const mins = e.minutes_until;
  if (mins != null && mins >= 0 && mins < 60) return `in ${mins}m`;
  if (mins != null && mins >= 0 && mins < 24 * 60) return `in ${Math.round(mins / 60)}h`;
  const d = new Date(e.date);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.toISOString().slice(5, 10)} ${d.toISOString().slice(11, 16)} UTC`;
}

function impactColor(impact: string): string {
  if (impact === 'high') return TV.down;
  if (impact === 'medium') return TV.warning;
  return TV.textDim;
}

export default function EdgePanel({ data, loading, error, onRefresh, symbol, interval }: Props) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-xs" style={{ color: TV.down }}>
        {error}
        <button type="button" onClick={onRefresh} className="rounded border px-1.5 py-0.5" style={{ borderColor: TV.border, color: TV.textDim }}>
          Retry
        </button>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="flex h-full items-center justify-center text-xs" style={{ color: TV.textMuted }}>
        {loading ? 'Evaluating multi-timeframe confluence and historical hit rate…' : 'No edge analysis available.'}
      </div>
    );
  }

  const hc = data.high_conviction;
  const hist = data.historical || {};
  const ind = data.indicators || {};
  const hcColor = actionColor(hc.action);
  const rawColor = actionColor(data.raw.action);

  return (
    <div className="flex h-full min-h-0 gap-3 overflow-x-auto p-3" data-testid="edge-panel">
      {/* ---- Verdict + checklist ---- */}
      <div className="flex w-[280px] flex-shrink-0 flex-col overflow-y-auto pr-1">
        <div className="mb-1 flex items-center justify-between gap-2">
          <span className="text-[10px] font-semibold" style={{ color: TV.textDim }}>
            {symbol} · {interval} · high-conviction filter
          </span>
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            data-testid="edge-refresh"
            className="flex items-center gap-1 rounded border px-1.5 py-0.5 text-[9px] font-semibold disabled:opacity-50"
            style={{ borderColor: TV.border, color: TV.textDim }}
            title="Re-run the confluence filter and historical hit-rate check"
          >
            <RefreshCw size={10} className={loading ? 'animate-spin' : ''} />
            Refresh
          </button>
        </div>
        <div className="flex items-center gap-2">
          <span
            className="rounded px-2 py-0.5 text-[13px] font-bold tracking-wide"
            data-testid="edge-verdict"
            style={{
              background: hc.action === 'HOLD' ? 'rgba(139,149,167,0.16)' : `${hcColor}22`,
              color: hcColor,
            }}
          >
            {hc.passed ? hc.action : 'HOLD'}
          </span>
          <span className="text-[10px]" style={{ color: TV.textDim }}>
            {hc.checks_passed}/{hc.checks_total} checks · raw{' '}
            <span style={{ color: rawColor }}>{data.raw.action}</span> {Math.round((data.raw.confidence || 0) * 100)}%
          </span>
        </div>
        <div className="mt-1.5 space-y-1" data-testid="edge-checks">
          {(hc.checks || []).map((c) => (
            <div key={c.key} className="flex items-start justify-between gap-2 text-[10px] leading-tight">
              <span style={{ color: c.passed ? TV.text : TV.textDim }}>
                <span style={{ color: c.passed ? TV.up : TV.down }}>{c.passed ? '✓' : '✗'}</span> {c.label}
              </span>
              <span className="shrink-0 text-right tabular-nums" style={{ color: TV.textMuted }}>{c.detail}</span>
            </div>
          ))}
        </div>
      </div>

      {/* ---- Historical hit rate (no look-ahead) ---- */}
      <div className="flex w-[300px] flex-shrink-0 flex-col overflow-y-auto pr-1">
        <div className="mb-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
          Historical hit rate · next {hist.horizon_bars ?? data.horizon_bars} bars
        </div>
        {data.insufficient_history ? (
          <div className="text-[10px]" style={{ color: TV.textMuted }}>
            {(data.notes || [])[0] || 'Not enough history.'}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-1.5 text-[10px]">
              <div className="rounded border px-1.5 py-1" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-hist-hc">
                <div style={{ color: TV.textMuted }}>Filtered (high conviction)</div>
                <div className="text-[12px] font-bold tabular-nums" style={{ color: TV.text }}>{statsText(hist.high_conviction)}</div>
              </div>
              <div className="rounded border px-1.5 py-1" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-hist-raw">
                <div style={{ color: TV.textMuted }}>Raw ensemble</div>
                <div className="text-[12px] font-bold tabular-nums" style={{ color: TV.text }}>{statsText(hist.raw)}</div>
              </div>
            </div>
            <div className="mt-1 text-[9px] tabular-nums" style={{ color: TV.textDim }}>
              Baseline up-rate {pct(hist.baseline_up_rate)} · {hist.evaluated_bars ?? 0} of {hist.bars_tested ?? 0} bars evaluated
            </div>
            <table className="mt-1.5 w-full text-[9px] tabular-nums">
              <thead style={{ color: TV.textMuted }}>
                <tr>
                  <th className="text-left font-normal">Confidence ≥</th>
                  <th className="text-right font-normal">Signals</th>
                  <th className="text-right font-normal">Hit rate</th>
                </tr>
              </thead>
              <tbody>
                {(hist.buckets || []).map((b) => (
                  <tr key={b.min_confidence} style={{ color: TV.textDim }}>
                    <td className="py-0.5">{Math.round(b.min_confidence * 100)}%</td>
                    <td className="py-0.5 text-right">{b.signals}</td>
                    <td className="py-0.5 text-right" style={{ color: TV.text }}>
                      {b.signals ? pct(b.hit_rate) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
              Measured on the loaded history with no look-ahead. Past frequency only — not a promise of future accuracy.
            </div>
          </>
        )}
      </div>

      {/* ---- Context: live record, Forex Factory, macro tape, news ---- */}
      <div className="flex min-w-[320px] flex-1 flex-col overflow-y-auto pr-1">
        <div className="mb-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
          Context
        </div>
        <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] tabular-nums" style={{ color: TV.text }}>
          <span>RSI {ind.rsi != null ? ind.rsi.toFixed(1) : '—'}</span>
          <span>ADX {ind.adx != null ? ind.adx.toFixed(1) : '—'}</span>
          <span>ATR {ind.atr_pct != null ? `${ind.atr_pct.toFixed(2)}%` : '—'}</span>
          {(ind.higher_timeframes || []).map((h) => (
            <span key={h.interval} style={{ color: h.direction === 'UP' ? TV.up : h.direction === 'DOWN' ? TV.down : TV.textDim }}>
              {h.interval} {h.direction}
            </span>
          ))}
        </div>

        {/* Live prediction track record (realised hits/misses since first use) */}
        {data.track_record && (
          <div className="mt-1.5 rounded border px-1.5 py-1 text-[9px] leading-tight" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-track-record">
            <span className="font-semibold" style={{ color: TV.textDim }}>LIVE RECORD · </span>
            {data.track_record.overall.evaluated > 0 ? (
              <span style={{ color: TV.text }}>
                {pct(data.track_record.overall.hit_rate)} hit ({data.track_record.overall.hits}/{data.track_record.overall.evaluated})
                {' · '}open {data.track_record.overall.open}
                {data.track_record.avg_outcome_pct != null ? ` · avg ${data.track_record.avg_outcome_pct >= 0 ? '+' : ''}${data.track_record.avg_outcome_pct.toFixed(2)}%` : ''}
              </span>
            ) : (
              <span style={{ color: TV.textDim }}>
                {data.track_record.overall.open > 0
                  ? `${data.track_record.overall.open} open signal(s) waiting for ${data.horizon_bars} bars to close`
                  : 'no high-conviction signals recorded yet'}
              </span>
            )}
          </div>
        )}

        {/* Forex Factory economic calendar */}
        {(() => {
          const ff = data.context?.forex_factory;
          if (!ff) return null;
          const events = ff.events || [];
          return (
            <div className="mt-1.5 rounded border px-1.5 py-1 text-[9px] leading-tight" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-forex-factory">
              <div className="mb-0.5 flex items-center justify-between">
                <span className="font-semibold uppercase tracking-wide" style={{ color: TV.textDim }}>Forex Factory calendar</span>
                <span style={{ color: TV.textMuted }}>{ff.available ? `${events.length} event(s)` : 'unavailable'}</span>
              </div>
              {ff.risk_note && (
                <div className="mb-1 rounded border px-1 py-0.5" style={{ borderColor: 'rgba(239,83,80,0.4)', background: 'rgba(239,83,80,0.12)', color: TV.down }}>
                  {ff.risk_note}
                </div>
              )}
              {ff.available && events.length === 0 && (
                <div style={{ color: TV.textMuted }}>No medium/high-impact events for this pair in the next 7 days.</div>
              )}
              {events.slice(0, 6).map((e, i) => (
                <div key={`${e.date}-${e.title}-${i}`} className="flex items-baseline justify-between gap-1">
                  <span className="truncate" style={{ color: TV.text }}>
                    <span style={{ color: impactColor(e.impact), fontWeight: 700 }}>{e.currency || '—'} {e.impact.toUpperCase()}</span>
                    {' '}{e.title}
                  </span>
                  <span className="shrink-0 tabular-nums" style={{ color: e.minutes_until != null && e.minutes_until >= 0 && e.minutes_until < 60 ? TV.warning : TV.textMuted }}>
                    {eventWhen(e)}
                  </span>
                </div>
              ))}
            </div>
          );
        })()}

        {/* Macro tape */}
        {(() => {
          const m = data.context?.macro;
          if (!m) return null;
          return (
            <div className="mt-1.5 rounded border px-1.5 py-1 text-[9px] leading-tight" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-macro">
              <div className="mb-0.5 flex items-center justify-between">
                <span className="font-semibold uppercase tracking-wide" style={{ color: TV.textDim }}>Macro tape</span>
                {m.available ? (
                  <span style={{ color: (m.score || 0) > 0 ? TV.up : (m.score || 0) < 0 ? TV.down : TV.textDim }}>
                    {m.stance} {m.score != null ? `${m.score >= 0 ? '+' : ''}${m.score.toFixed(2)}` : ''}
                  </span>
                ) : (
                  <span style={{ color: TV.textMuted }}>unavailable</span>
                )}
              </div>
              {m.available && (
                <>
                  <div className="flex flex-wrap gap-x-1.5 gap-y-0.5 tabular-nums">
                    {(m.items || []).map((it) => (
                      <span key={it.key} style={{ color: TV.textDim }}>
                        {it.label}{' '}
                        <span style={{ color: (it.change_5d_pct || 0) > 0 ? TV.up : (it.change_5d_pct || 0) < 0 ? TV.down : TV.textDim }}>
                          {it.change_5d_pct != null ? `${it.change_5d_pct >= 0 ? '+' : ''}${it.change_5d_pct.toFixed(1)}%` : '—'}
                        </span>
                      </span>
                    ))}
                  </div>
                  {(m.drivers || []).length > 0 && (
                    <div style={{ color: TV.textMuted }}>{(m.drivers || []).join(' · ')}</div>
                  )}
                </>
              )}
            </div>
          );
        })()}

        {/* News headlines */}
        {(() => {
          const n = data.context?.news;
          if (!n) return null;
          return (
            <div className="mt-1.5 rounded border px-1.5 py-1 text-[9px] leading-tight" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="edge-news">
              <div className="mb-0.5 flex items-center justify-between">
                <span className="font-semibold uppercase tracking-wide" style={{ color: TV.textDim }}>News sentiment</span>
                {n.available ? (
                  <span style={{ color: (n.score || 0) > 0.15 ? TV.up : (n.score || 0) < -0.15 ? TV.down : TV.textDim }}>
                    {n.sentiment} {n.score != null ? `${n.score >= 0 ? '+' : ''}${n.score.toFixed(2)}` : ''} ({n.count ?? 0})
                  </span>
                ) : (
                  <span style={{ color: TV.textMuted }}>unavailable</span>
                )}
              </div>
              {n.available && (n.headlines || []).length === 0 && (
                <div style={{ color: TV.textMuted }}>No relevant recent headlines.</div>
              )}
              {(n.headlines || []).slice(0, 5).map((h, i) => (
                <div key={i} className="truncate" style={{ color: TV.textDim }} title={h.headline}>
                  <span style={{ color: (h.compound || 0) > 0.15 ? TV.up : (h.compound || 0) < -0.15 ? TV.down : TV.textMuted }}>
                    {h.compound != null ? `${h.compound >= 0 ? '+' : ''}${h.compound.toFixed(1)}` : '·'}
                  </span>{' '}
                  {safeExternalUrl(h.url) ? (
                    <a href={safeExternalUrl(h.url) ?? undefined} target="_blank" rel="noreferrer" style={{ color: TV.text }} className="hover:underline">{h.headline}</a>
                  ) : (
                    <span style={{ color: TV.text }}>{h.headline}</span>
                  )}
                  {h.source ? <span style={{ color: TV.textMuted }}> — {h.source}</span> : null}
                </div>
              ))}
            </div>
          );
        })()}

        <div className="mt-1.5 space-y-1">
          {(data.notes || []).map((note, i) => (
            <div key={i} className="rounded border px-1.5 py-1 text-[9px] leading-tight" style={{ borderColor: TV.border, color: TV.textDim, background: TV.panelAlt }}>
              {note}
            </div>
          ))}
        </div>
        <div className="mt-1.5 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
          {data.disclaimer || 'Historical frequency is not a guarantee. Not financial advice.'}
        </div>
      </div>
    </div>
  );
}
