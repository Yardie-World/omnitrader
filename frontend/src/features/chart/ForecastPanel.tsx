import { useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import type { ChartInterval } from './types';
import { TV } from './lib/format';

interface ForecastBar {
  timestamp: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

interface ForecastResult {
  symbol: string;
  interval: string;
  horizon: number;
  model: string | null;
  device: string | null;
  last_close: number | null;
  expected_return_pct: number | null;
  direction: 'up' | 'down' | 'flat' | null;
  forecast: ForecastBar[];
  bars_used: number;
  source: string | null;
  generated_at: string | null;
  disclaimer: string;
}

interface ForecastStatus {
  available: boolean;
  loaded: boolean;
  model: string | null;
  device: string | null;
  load_error: string | null;
}

interface Props {
  symbol: string;
  interval: ChartInterval;
}

function fmtPrice(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—';
  const abs = Math.abs(v);
  const digits = abs >= 1000 ? 2 : abs >= 1 ? 4 : 6;
  return v.toLocaleString(undefined, { maximumFractionDigits: digits });
}

function fmtWhen(ts: number): string {
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toISOString().slice(5, 16).replace('T', ' ');
}

export default function ForecastPanel({ symbol, interval }: Props) {
  const [status, setStatus] = useState<ForecastStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [horizon, setHorizon] = useState(12);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ForecastResult | null>(null);

  const checkStatus = async () => {
    setStatusLoading(true);
    try {
      const res = await apiHelpers.getForecastStatus();
      setStatus(res.data as ForecastStatus);
    } catch {
      setStatus(null);
    } finally {
      setStatusLoading(false);
    }
  };

  useEffect(() => {
    setResult(null);
    setError(null);
    void checkStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, interval]);

  const run = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiHelpers.runKronosForecast(symbol, interval, horizon);
      setResult(res.data as ForecastResult);
      void checkStatus();
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(detail || 'Forecast request failed.');
    } finally {
      setLoading(false);
    }
  };

  const series = useMemo(() => {
    if (!result) return [];
    const base = result.last_close != null ? [result.last_close] : [];
    return [...base, ...result.forecast.map((b) => b.close)];
  }, [result]);

  const path = useMemo(() => {
    if (series.length < 2) return '';
    const w = 180;
    const h = 46;
    const min = Math.min(...series);
    const max = Math.max(...series);
    const span = max - min || 1;
    return series
      .map((v, i) => {
        const x = (i / (series.length - 1)) * w;
        const y = h - ((v - min) / span) * (h - 6) - 3;
        return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(' ');
  }, [series]);

  const up = (result?.expected_return_pct ?? 0) >= 0;
  const tone = up ? TV.up : TV.down;
  const offline = status !== null && !status.available;

  return (
    <div className="flex h-full min-h-0 gap-3 overflow-x-auto p-3" data-testid="forecast-panel">
      {/* Controls */}
      <div className="flex w-[248px] flex-shrink-0 flex-col">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-semibold" style={{ color: TV.textDim }}>
            Kronos · {symbol} · {interval}
          </span>
          <span
            className="inline-flex items-center gap-1 text-[9px] font-semibold uppercase tracking-wider"
            style={{ color: offline ? TV.textMuted : TV.up }}
          >
            <span
              className="h-1.5 w-1.5 rounded-full"
              style={{ background: offline ? TV.textMuted : TV.up }}
            />
            {offline ? 'offline' : status?.loaded ? 'ready' : status ? 'loading' : 'checking'}
          </span>
        </div>

        <div className="mt-2 flex items-center gap-2">
          <label className="text-[10px]" style={{ color: TV.textMuted }}>
            Horizon
          </label>
          <select
            value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}
            disabled={loading}
            className="rounded border px-1.5 py-0.5 text-[10px] outline-none"
            style={{ background: TV.panelAlt, borderColor: TV.border, color: TV.text }}
          >
            {[6, 12, 24].map((h) => (
              <option key={h} value={h}>
                {h} bars
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => void run()}
            disabled={loading || offline}
            data-testid="forecast-run"
            className="ml-auto flex items-center gap-1 rounded px-2.5 py-1 text-[10px] font-semibold text-white disabled:opacity-50"
            style={{ background: TV.accent }}
          >
            <RefreshCw size={10} className={loading ? 'animate-spin' : ''} />
            {loading ? 'Running…' : 'Run forecast'}
          </button>
        </div>

        <p className="mt-2 text-[10px] leading-snug" style={{ color: TV.textMuted }}>
          {offline
            ? 'The local forecast service is not running, so no forecast can be produced.'
            : status?.loaded
              ? `Local model ready (${status.model ?? 'Kronos'} · ${status.device ?? 'cpu'}). Forecasts are probabilistic model output, not advice.`
              : 'Local model is loading its weights. The first run can take up to a minute.'}
        </p>
        {status?.load_error && (
          <p className="mt-1 text-[10px] leading-snug" style={{ color: TV.down }}>
            {status.load_error}
          </p>
        )}
        {error && (
          <p className="mt-2 text-[10px] leading-snug" style={{ color: TV.down }} role="alert">
            {error}
          </p>
        )}
        {statusLoading && !status && (
          <p className="mt-2 text-[10px]" style={{ color: TV.textMuted }}>
            Checking engine…
          </p>
        )}
      </div>

      {/* Result */}
      {result ? (
        <>
          <div className="flex w-[260px] flex-shrink-0 flex-col justify-center border-l pl-3" style={{ borderColor: TV.border }}>
            <div className="flex items-baseline gap-2">
              <span className="text-[20px] font-semibold leading-none tabular-nums" style={{ color: tone }}>
                {result.expected_return_pct != null
                  ? `${result.expected_return_pct >= 0 ? '+' : ''}${result.expected_return_pct.toFixed(2)}%`
                  : '—'}
              </span>
              <span className="text-[10px] uppercase tracking-wider" style={{ color: TV.textDim }}>
                {result.direction ?? 'flat'} · {result.horizon} bars
              </span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[10px]">
              <span style={{ color: TV.textMuted }}>Last close</span>
              <span className="text-right tabular-nums" style={{ color: TV.text }}>
                {fmtPrice(result.last_close)}
              </span>
              <span style={{ color: TV.textMuted }}>Forecast close</span>
              <span className="text-right tabular-nums" style={{ color: TV.text }}>
                {fmtPrice(result.forecast[result.forecast.length - 1]?.close)}
              </span>
              <span style={{ color: TV.textMuted }}>Bars used</span>
              <span className="text-right tabular-nums" style={{ color: TV.text }}>
                {result.bars_used} · {result.source ?? 'feed'}
              </span>
            </div>
            <svg viewBox="0 0 180 46" className="mt-2 h-[46px] w-[180px]" role="img" aria-label="Forecast path">
              <path d={path} fill="none" stroke={tone} strokeWidth="1.6" />
            </svg>
          </div>

          <div className="flex min-w-[240px] flex-1 flex-col overflow-hidden border-l pl-3" style={{ borderColor: TV.border }}>
            <div className="mb-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
              Forecast bars
            </div>
            <div className="min-h-0 flex-1 overflow-auto">
              <table className="w-full text-left text-[10px]">
                <thead>
                  <tr style={{ color: TV.textMuted }}>
                    <th className="py-0.5 pr-2 font-medium">Time (UTC)</th>
                    <th className="py-0.5 pr-2 text-right font-medium">Open</th>
                    <th className="py-0.5 pr-2 text-right font-medium">High</th>
                    <th className="py-0.5 pr-2 text-right font-medium">Low</th>
                    <th className="py-0.5 text-right font-medium">Close</th>
                  </tr>
                </thead>
                <tbody className="tabular-nums">
                  {result.forecast.map((b) => (
                    <tr key={b.timestamp} style={{ color: TV.text }}>
                      <td className="py-0.5 pr-2" style={{ color: TV.textDim }}>
                        {fmtWhen(b.timestamp)}
                      </td>
                      <td className="py-0.5 pr-2 text-right">{fmtPrice(b.open)}</td>
                      <td className="py-0.5 pr-2 text-right">{fmtPrice(b.high)}</td>
                      <td className="py-0.5 pr-2 text-right">{fmtPrice(b.low)}</td>
                      <td className="py-0.5 text-right font-semibold">{fmtPrice(b.close)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      ) : (
        <div
          className="flex flex-1 items-center justify-center border-l text-xs"
          style={{ borderColor: TV.border, color: TV.textMuted }}
        >
          {loading
            ? 'Running the local K-line model on recent bars…'
            : 'Run a forecast to see the model’s projected path for this symbol.'}
        </div>
      )}
    </div>
  );
}
