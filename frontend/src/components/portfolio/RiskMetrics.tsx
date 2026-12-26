import { ShieldAlert } from 'lucide-react';
import { Card } from '../ui/Card';

interface RiskMetricsProps {
  metrics: {
    var?: number;
    expectedShortfall?: number;
    beta?: number;
    correlation?: Record<string, number>;
  };
}

export default function RiskMetrics({ metrics }: RiskMetricsProps) {
  const corrValues = Object.values(metrics.correlation ?? {}).filter(
    (v): v is number => typeof v === 'number' && Number.isFinite(v)
  );
  const maxCorr = corrValues.length ? Math.max(...corrValues) : null;

  const tiles = [
    {
      label: 'VaR (95%)',
      value: metrics.var !== undefined ? `${metrics.var.toFixed(2)}%` : 'N/A',
      tone: metrics.var !== undefined ? 'text-danger' : 'text-gray-500',
      hint: 'Daily value at risk',
    },
    {
      label: 'Expected Shortfall',
      value: metrics.expectedShortfall !== undefined ? `${metrics.expectedShortfall.toFixed(2)}%` : 'N/A',
      tone: metrics.expectedShortfall !== undefined ? 'text-danger' : 'text-gray-500',
      hint: 'CVaR beyond 95%',
    },
    {
      label: 'Beta',
      value: metrics.beta !== undefined ? metrics.beta.toFixed(2) : 'N/A',
      tone: metrics.beta !== undefined ? 'text-gray-50' : 'text-gray-500',
      hint: 'Sensitivity to market',
    },
    {
      label: 'Max Correlation',
      value: maxCorr !== null ? maxCorr.toFixed(2) : 'N/A',
      tone: maxCorr !== null ? 'text-info' : 'text-gray-500',
      hint: 'Highest pairwise correlation',
    },
  ];

  return (
    <Card title="Risk Metrics" right={<ShieldAlert size={15} className="text-danger" aria-hidden="true" />} className="h-full">
      <div className="grid grid-cols-2 gap-3">
        {tiles.map((tile) => (
          <div
            key={tile.label}
            className="rounded-xl border border-border/60 bg-base/40 px-3.5 py-4 transition hover:border-accent/30"
          >
            <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">{tile.label}</div>
            <div className={`mt-1.5 font-mono text-2xl font-bold leading-none ${tile.tone}`}>{tile.value}</div>
            <div className="mt-2 text-[10px] text-gray-500">{tile.hint}</div>
          </div>
        ))}
      </div>
      <p className="mt-3 text-[10px] leading-relaxed text-gray-500">
        VaR and CVaR come from the risk engine when enough price history is available; N/A means it is not
        computed rather than zero risk.
      </p>
    </Card>
  );
}
