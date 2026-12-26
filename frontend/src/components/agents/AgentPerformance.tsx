import { Card } from '../ui/Card';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';

interface AgentPerformanceProps {
  data: Array<{ date: string; value: number }>;
  metrics: {
    sharpe: number;
    winRate: number;
    maxDrawdown: number;
    totalTrades: number;
  };
}

const fmtValue = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const fmtValueAxis = (v: number) => {
  const abs = Math.abs(v);
  if (abs >= 10000) return `${(v / 1000).toFixed(1)}k`;
  if (abs >= 100) return Math.round(v).toLocaleString();
  return v.toFixed(1);
};

export default function AgentPerformance({ data = [], metrics }: AgentPerformanceProps) {
  const rows = Array.isArray(data) ? data.filter((d) => d && Number.isFinite(Number(d.value))) : [];
  const spec: SeriesScene3DProps = {
    labels: rows.map((d) => String(d.date ?? '')),
    series: [
      {
        key: 'value',
        name: 'Equity',
        color: 'var(--color-accent)',
        kind: 'line',
        values: rows.map((d) => Number(d.value)),
      },
    ],
    valueFormat: fmtValue,
    axisFormat: fmtValueAxis,
    ariaLabel: `3D agent equity curve — ${rows.length} points`,
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-4 gap-4">
        <Card>
          <div className="text-xs text-gray-400">Sharpe</div>
          <div className="text-2xl font-bold font-mono">{metrics.sharpe?.toFixed(2) || 'N/A'}</div>
        </Card>
        <Card>
          <div className="text-xs text-gray-400">Win Rate</div>
          <div className="text-2xl font-bold font-mono text-accent">{metrics.winRate?.toFixed(1) || 'N/A'}%</div>
        </Card>
        <Card>
          <div className="text-xs text-gray-400">Max Drawdown</div>
          <div className="text-2xl font-bold font-mono text-danger">{metrics.maxDrawdown?.toFixed(1) || 'N/A'}%</div>
        </Card>
        <Card>
          <div className="text-xs text-gray-400">Total Trades</div>
          <div className="text-2xl font-bold font-mono">{metrics.totalTrades || 0}</div>
        </Card>
      </div>

      <Card title="Equity Curve">
        <SeriesChart spec={spec} hasData={rows.length > 1} heightClass="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={rows}>
              <XAxis dataKey="date" stroke="var(--chart-axis)" fontSize={10} />
              <YAxis stroke="var(--chart-axis)" fontSize={10} />
              <Tooltip contentStyle={{ background: 'rgb(var(--color-elevated))', border: '1px solid rgb(var(--color-border))', color: 'rgb(var(--gray-100))', borderRadius: '8px' }} />
              <Line type="monotone" dataKey="value" stroke="#10b981" strokeWidth={2} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </SeriesChart>
      </Card>
    </div>
  );
}
