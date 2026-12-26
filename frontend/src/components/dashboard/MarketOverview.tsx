import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { AreaChart, Area, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';

interface MarketOverviewProps {
  data: any[];
}

const fmtClose = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const fmtCloseAxis = (v: number) => {
  const abs = Math.abs(v);
  if (abs >= 10000) return `${(v / 1000).toFixed(1)}k`;
  if (abs >= 100) return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
  return v.toFixed(2);
};

export default function MarketOverview({ data = [] }: MarketOverviewProps) {
  const clean = data.filter((d) => d && Number.isFinite(Number(d.close)));
  if (!clean.length) {
    return (
      <Card title="Market Overview">
        <div className="holo-grid-bg flex h-64 items-center justify-center rounded-xl border border-dashed border-border/70 text-sm text-gray-400">
          No market data
        </div>
      </Card>
    );
  }
  const first = Number(clean[0].close);
  const last = Number(clean[clean.length - 1].close);
  const changePct = first ? ((last - first) / first) * 100 : 0;
  const min = Math.min(...clean.map((d) => Number(d.close)));
  const max = Math.max(...clean.map((d) => Number(d.close)));
  const spec: SeriesScene3DProps = {
    labels: clean.map((d) => String(d.date ?? '')),
    series: [
      {
        key: 'close',
        name: 'SPY close',
        color: 'var(--color-info)',
        kind: 'area',
        values: clean.map((d) => Number(d.close)),
      },
    ],
    valueFormat: fmtClose,
    axisFormat: fmtCloseAxis,
    ariaLabel: `3D market overview for SPY — ${clean.length} sessions, last close ${fmtClose(last)}, change ${changePct.toFixed(2)} percent`,
  };

  return (
    <Card
      title="Market Overview"
      right={
        <div className="flex items-center gap-2">
          <span className="hidden font-mono text-[10px] uppercase tracking-wider text-gray-500 sm:inline">
            SPY · {clean.length > 1 ? `${clean.length} sessions` : 'daily'}
          </span>
          <Badge variant={changePct >= 0 ? 'success' : 'danger'}>
            {changePct >= 0 ? '+' : ''}
            {changePct.toFixed(2)}%
          </Badge>
        </div>
      }
    >
      <div className="mb-2 flex items-baseline gap-3">
        <span className="font-mono text-2xl font-bold text-gray-50">
          {last.toLocaleString(undefined, { maximumFractionDigits: 2 })}
        </span>
        <span className="font-mono text-[10px] text-gray-500">
          range {min.toLocaleString(undefined, { maximumFractionDigits: 2 })} –{' '}
          {max.toLocaleString(undefined, { maximumFractionDigits: 2 })}
        </span>
      </div>
      <SeriesChart spec={spec} hasData={clean.length > 1} heightClass="h-56">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={clean} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
            <defs>
              <linearGradient id="market-gradient" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#38bdf8" stopOpacity={0.42} />
                <stop offset="100%" stopColor="#38bdf8" stopOpacity={0} />
              </linearGradient>
            </defs>
            <XAxis
              dataKey="date"
              stroke="var(--chart-axis)"
              fontSize={10}
              tickLine={false}
              axisLine={{ stroke: 'var(--chart-grid)' }}
              minTickGap={36}
            />
            <YAxis
              stroke="var(--chart-axis)"
              fontSize={10}
              tickLine={false}
              axisLine={false}
              width={48}
              domain={['auto', 'auto']}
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
              dataKey="close"
              stroke="#38bdf8"
              strokeWidth={2.2}
              fill="url(#market-gradient)"
              activeDot={{ r: 4, stroke: '#38bdf8', strokeWidth: 2, fill: 'rgb(var(--color-base))' }}
            />
          </AreaChart>
        </ResponsiveContainer>
      </SeriesChart>
    </Card>
  );
}
