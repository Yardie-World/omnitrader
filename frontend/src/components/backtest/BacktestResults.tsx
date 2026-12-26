import { FlaskConical } from 'lucide-react';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { AreaChart, Area, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend } from 'recharts';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';

const fmtEquity = (v: number) => `$${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
const fmtEquityAxis = (v: number) => (Math.abs(v) >= 1000 ? `$${(v / 1000).toFixed(1)}k` : `$${Math.round(v)}`);
const finiteOrNull = (v: unknown): number | null => {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

interface BacktestResultsProps {
  result: any;
}

function Stat({ label, value, tone = '', accent = false }: { label: string; value: string; tone?: string; accent?: boolean }) {
  return (
    <div
      className={`holo-panel relative overflow-hidden p-4 ${
        accent ? 'shadow-[0_0_34px_-16px_rgb(var(--color-accent)/0.9)]' : ''
      }`}
    >
      <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">{label}</div>
      <div className={`mt-1.5 font-mono text-2xl font-bold leading-none ${tone || 'text-gray-50'}`}>{value}</div>
    </div>
  );
}

const fmtPct = (v: any) => (typeof v === 'number' ? `${v >= 0 ? '+' : ''}${v.toFixed(2)}%` : '—');
const fmtNum = (v: any, d = 2) => (typeof v === 'number' ? v.toFixed(d) : '—');

export default function BacktestResults({ result }: BacktestResultsProps) {
  if (!result) {
    return (
      <Card>
        <div className="holo-grid-bg flex flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 py-10 text-center text-sm text-gray-400">
          <FlaskConical size={22} className="text-gray-500" aria-hidden="true" />
          No results yet — run a backtest.
        </div>
      </Card>
    );
  }
  if (result.error) {
    return (
      <Card>
        <div role="alert" className="text-danger">
          {result.error}
        </div>
      </Card>
    );
  }

  const totalReturn = result.total_return_pct ?? result.oos_return_pct;
  const sharpe = result.oos_sharpe ?? result.sharpe;
  const isWF = result.mode === 'walk_forward';
  const equityRows: any[] = Array.isArray(result.equity_curve) ? result.equity_curve : [];
  const hasBenchmark = equityRows.some((d) => finiteOrNull(d?.benchmark) !== null);
  const equitySpec: SeriesScene3DProps = {
    labels: equityRows.map((d) => String(d?.date ?? '')),
    series: [
      {
        key: 'equity',
        name: 'Strategy',
        color: 'var(--color-accent)',
        kind: 'area',
        values: equityRows.map((d) => finiteOrNull(d?.equity)),
      },
      ...(hasBenchmark
        ? [
            {
              key: 'benchmark',
              name: 'Buy & Hold',
              color: 'var(--color-info)',
              kind: 'line' as const,
              values: equityRows.map((d) => finiteOrNull(d?.benchmark)),
            },
          ]
        : []),
    ],
    valueFormat: fmtEquity,
    axisFormat: fmtEquityAxis,
    ariaLabel: `${isWF ? 'Out-of-sample equity curve' : 'Equity curve'} in 3D — ${equityRows.length} points${hasBenchmark ? ', strategy versus buy and hold benchmark' : ''}`,
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat
          label={isWF ? 'OOS Return' : 'Total Return'}
          value={fmtPct(totalReturn)}
          tone={totalReturn >= 0 ? 'text-accent' : 'text-danger'}
          accent
        />
        <Stat label="Sharpe" value={fmtNum(sharpe)} tone={sharpe >= 1 ? 'text-accent' : ''} />
        <Stat label="Max Drawdown" value={fmtPct(result.max_drawdown_pct)} tone="text-danger" />
        <Stat label="Win Rate" value={typeof result.win_rate === 'number' ? `${result.win_rate.toFixed(1)}%` : '—'} />
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="CAGR" value={fmtPct(result.cagr_pct)} />
        <Stat label="Sortino" value={fmtNum(result.sortino)} />
        <Stat label="Calmar" value={fmtNum(result.calmar)} />
        <Stat label="Trades" value={String(result.trades ?? '—')} />
      </div>

      {result.benchmark_return_pct !== undefined && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
          <Badge variant="neutral">Strategy</Badge>
          <span className="text-gray-200">{result.strategy_label || result.strategy}</span>
          <span className="text-gray-600">·</span>
          <span>Benchmark buy &amp; hold</span>
          <span className={result.benchmark_return_pct >= 0 ? 'font-mono text-accent' : 'font-mono text-danger'}>
            {fmtPct(result.benchmark_return_pct)}
          </span>
          {result.exposure_pct !== undefined && (
            <>
              <span className="text-gray-600">·</span>
              <span>Exposure {fmtNum(result.exposure_pct, 1)}%</span>
            </>
          )}
        </div>
      )}

      {equityRows.length > 1 && (
        <Card title={isWF ? 'Out-of-sample Equity Curve' : 'Equity Curve'}>
          <SeriesChart spec={equitySpec} hasData={equityRows.length > 1} heightClass="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={equityRows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id="bt-equity-gradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#00e5aa" stopOpacity={0.42} />
                    <stop offset="100%" stopColor="#00e5aa" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                <XAxis
                  dataKey="date"
                  stroke="var(--chart-axis)"
                  fontSize={10}
                  minTickGap={40}
                  tickLine={false}
                  axisLine={{ stroke: 'var(--chart-grid)' }}
                />
                <YAxis
                  stroke="var(--chart-axis)"
                  fontSize={10}
                  domain={['auto', 'auto']}
                  tickLine={false}
                  axisLine={false}
                  width={58}
                  tickFormatter={(v) => `$${Number(v).toLocaleString()}`}
                />
                <Tooltip
                  contentStyle={{
                    background: 'rgb(var(--color-elevated) / 0.95)',
                    border: '1px solid rgb(var(--color-border))',
                    color: 'rgb(var(--gray-100))',
                    borderRadius: '12px',
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 12,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Area
                  type="monotone"
                  dataKey="equity"
                  name="Strategy"
                  stroke="#00e5aa"
                  strokeWidth={2.2}
                  fill="url(#bt-equity-gradient)"
                  activeDot={{ r: 4, stroke: '#00e5aa', strokeWidth: 2, fill: 'rgb(var(--color-base))' }}
                />
                <Line type="monotone" dataKey="benchmark" name="Buy & Hold" stroke="#38bdf8" strokeDasharray="4 4" dot={false} />
              </AreaChart>
            </ResponsiveContainer>
          </SeriesChart>
        </Card>
      )}

      {Array.isArray(result.folds) && result.folds.length > 0 && (
        <Card title="Walk-forward Folds">
          <div className="overflow-x-auto">
            <table className="table-holo w-full text-xs font-mono">
              <thead>
                <tr>
                  <th className="p-2 text-left font-semibold">Fold</th>
                  <th className="p-2 text-left font-semibold">Train</th>
                  <th className="p-2 text-left font-semibold">Test</th>
                  <th className="p-2 text-right font-semibold">Threshold</th>
                  <th className="p-2 text-right font-semibold">Return</th>
                  <th className="p-2 text-right font-semibold">Sharpe</th>
                  <th className="p-2 text-right font-semibold">MaxDD</th>
                </tr>
              </thead>
              <tbody>
                {result.folds.map((f: any) => (
                  <tr key={f.fold} className="data-row">
                    <td className="p-2">{f.fold}</td>
                    <td className="p-2">{f.train?.[0]} → {f.train?.[1]}</td>
                    <td className="p-2">{f.test?.[0]} → {f.test?.[1]}</td>
                    <td className="p-2 text-right">{f.threshold}</td>
                    <td className={`p-2 text-right ${f.return_pct >= 0 ? 'text-accent' : 'text-danger'}`}>{fmtPct(f.return_pct)}</td>
                    <td className="p-2 text-right">{fmtNum(f.sharpe)}</td>
                    <td className="p-2 text-right text-danger">{fmtPct(f.max_drawdown_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
