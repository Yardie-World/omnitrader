import { Card } from '../ui/Card';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';

interface SentimentChartProps {
  data: Array<{ date: string; positive: number; negative: number; neutral: number }>;
}

const fmtCount = (v: number) => Math.round(v).toLocaleString();
const fmtCountAxis = (v: number) => {
  if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(Math.abs(v) >= 10000 ? 0 : 1)}k`;
  return String(Math.round(v));
};

export default function SentimentChart({ data = [] }: SentimentChartProps) {
  const rows = Array.isArray(data) ? data : [];
  const num = (v: unknown) => {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
  };
  const spec: SeriesScene3DProps = {
    labels: rows.map((d) => String(d.date ?? '')),
    stacked: true,
    series: [
      { key: 'positive', name: 'Positive', color: 'var(--color-accent)', kind: 'bar', values: rows.map((d) => num(d.positive)) },
      { key: 'neutral', name: 'Neutral', color: 'var(--chart-axis)', kind: 'bar', values: rows.map((d) => num(d.neutral)) },
      { key: 'negative', name: 'Negative', color: 'var(--color-danger)', kind: 'bar', values: rows.map((d) => num(d.negative)) },
    ],
    valueFormat: fmtCount,
    axisFormat: fmtCountAxis,
    ariaLabel: `3D stacked sentiment distribution across ${rows.length} periods`,
  };

  return (
    <Card title="Sentiment Distribution">
      {rows.length === 0 ? (
        <div className="holo-grid-bg flex h-64 items-center justify-center rounded-xl border border-dashed border-border/70 text-sm text-gray-400">
          No sentiment history yet.
        </div>
      ) : (
        <SeriesChart spec={spec} hasData={rows.length > 1} heightClass="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows}>
              <XAxis dataKey="date" stroke="var(--chart-axis)" fontSize={10} />
              <YAxis stroke="var(--chart-axis)" fontSize={10} />
              <Tooltip contentStyle={{ background: 'rgb(var(--color-elevated))', border: '1px solid rgb(var(--color-border))', color: 'rgb(var(--gray-100))', borderRadius: '8px' }} />
              <Bar dataKey="positive" stackId="a" fill="#10b981" />
              <Bar dataKey="neutral" stackId="a" fill="var(--chart-axis)" />
              <Bar dataKey="negative" stackId="a" fill="#ef4444" />
            </BarChart>
          </ResponsiveContainer>
        </SeriesChart>
      )}
    </Card>
  );
}
