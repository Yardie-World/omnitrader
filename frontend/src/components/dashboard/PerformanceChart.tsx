import { Activity } from 'lucide-react';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';

const fmtUsd = (v: number) => `$${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
const fmtUsdAxis = (v: number) => (Math.abs(v) >= 1000 ? `$${(v / 1000).toFixed(1)}k` : `$${Math.round(v)}`);

export default function PerformanceChart({ data = [] }: { data?: any[] }) {
  const series = Array.isArray(data)
    ? data.filter((d) => d && Number.isFinite(Number(d.value)))
    : [];
  const first = series.length ? Number(series[0].value) : null;
  const last = series.length ? Number(series[series.length - 1].value) : null;
  const pct = first && last !== null && first !== 0 ? ((last - first) / first) * 100 : null;
  const spec: SeriesScene3DProps = {
    labels: series.map((d) => String(d.date ?? '')),
    series: [
      {
        key: 'value',
        name: 'Equity',
        color: 'var(--color-accent)',
        kind: 'area',
        values: series.map((d) => Number(d.value)),
      },
    ],
    valueFormat: fmtUsd,
    axisFormat: fmtUsdAxis,
    ariaLabel: `3D portfolio equity curve — ${series.length} points from ${fmtUsd(Number(first ?? 0))} to ${fmtUsd(Number(last ?? 0))}`,
  };

  return (
    <Card
      title="Portfolio Performance"
      right={
        pct !== null ? (
          <Badge variant={pct >= 0 ? 'success' : 'danger'}>
            {pct >= 0 ? '+' : ''}
            {pct.toFixed(2)}%
          </Badge>
        ) : (
          <Badge variant="neutral">Equity curve</Badge>
        )
      }
    >
      {series.length === 0 ? (
        // Never fabricate performance: show an honest empty state until a
        // real equity history is available.
        <div className="holo-grid-bg flex h-64 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 text-sm text-gray-400">
          <Activity size={22} className="text-gray-500" aria-hidden="true" />
          <span>No performance history yet.</span>
          <span className="text-xs text-gray-500">Closed trades and equity snapshots will chart here.</span>
        </div>
      ) : (
        <SeriesChart spec={spec} hasData={series.length > 1} heightClass="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={series} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="perf-gradient" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#00e5aa" stopOpacity={0.4} />
                  <stop offset="100%" stopColor="#00e5aa" stopOpacity={0} />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="date"
                stroke="var(--chart-axis)"
                fontSize={10}
                tickLine={false}
                axisLine={{ stroke: 'var(--chart-grid)' }}
              />
              <YAxis
                stroke="var(--chart-axis)"
                fontSize={10}
                tickLine={false}
                axisLine={false}
                width={56}
                domain={['auto', 'auto']}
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
              <Area
                type="monotone"
                dataKey="value"
                stroke="#00e5aa"
                strokeWidth={2.2}
                fill="url(#perf-gradient)"
                activeDot={{ r: 4, stroke: '#00e5aa', strokeWidth: 2, fill: 'rgb(var(--color-base))' }}
              />
            </AreaChart>
          </ResponsiveContainer>
        </SeriesChart>
      )}
    </Card>
  );
}
