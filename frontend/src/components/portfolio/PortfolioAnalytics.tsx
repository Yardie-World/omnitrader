import { useEffect, useState } from 'react';
import { PieChart } from 'lucide-react';
import { api } from '../../lib/api';
import { usePortfolioStore } from '../../stores/portfolioStore';
import PositionList from './PositionList';
import AllocationChart from './AllocationChart';
import RiskMetrics from './RiskMetrics';

export default function PortfolioAnalytics() {
  const { positions, fetchPositions } = usePortfolioStore();
  const [risk, setRisk] = useState<any>(null);

  useEffect(() => {
    fetchPositions();
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await api.get('/portfolio/risk-analytics');
        if (alive) setRisk(res.data);
      } catch {
        if (alive) setRisk(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, [positions.length]);

  const allocationData = positions.map((p) => ({
    name: p.asset,
    value: p.quantity * p.current_price,
  }));

  // Real VaR/CVaR from the risk engine; undefined renders as "N/A" instead of a
  // hardcoded placeholder.
  const riskMetrics = {
    var: typeof risk?.var_95_daily_pct === 'number' ? Math.abs(risk.var_95_daily_pct) : undefined,
    expectedShortfall: typeof risk?.cvar_95_daily_pct === 'number' ? Math.abs(risk.cvar_95_daily_pct) : undefined,
    beta: undefined,
    correlation: (risk?.correlation ?? {}) as Record<string, number>,
  };

  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
          <PieChart size={18} aria-hidden="true" />
        </div>
        <div>
          <span className="eyebrow">Portfolio</span>
          <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Portfolio analytics</h2>
          <p className="mt-1 max-w-2xl text-sm text-gray-400">
            Live exposure, risk analytics and open positions across your paper book.
          </p>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <AllocationChart data={allocationData} />
        <RiskMetrics metrics={riskMetrics} />
      </div>
      <PositionList positions={positions} />
    </div>
  );
}
