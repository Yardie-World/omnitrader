import { useState } from 'react';
import { Play } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import { Button } from '../ui/Button';

interface FactorRow {
  factor: string;
  ic: number;
  mean_ic: number;
  ir: number;
  correlation: string;
}

interface FactorResponse {
  symbol: string;
  start_date: string;
  end_date: string;
  model: string;
  method: string;
  backtest: {
    strategy_label?: string;
    total_return_pct?: number;
    cagr_pct?: number;
    sharpe?: number;
    max_drawdown_pct?: number;
    benchmark_return_pct?: number;
    final_equity?: number;
    trades?: number;
    win_rate_pct?: number;
    period?: { start: string; end: string; bars: number };
  };
  factors: FactorRow[];
}

const MODELS = [
  { value: 'LGBModel', label: 'LGBModel (factor ensemble)' },
  { value: 'XGBModel', label: 'XGBModel (factor ensemble)' },
  { value: 'momentum', label: 'Momentum' },
  { value: 'mean_reversion', label: 'Mean reversion' },
  { value: 'breakout', label: 'Breakout' },
  { value: 'ma_cross', label: 'MA crossover' },
];

function fmtPct(v: number | undefined | null): string {
  if (v == null || !Number.isFinite(v)) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`;
}

export default function FactorResearchPanel() {
  const [symbol, setSymbol] = useState('AAPL');
  const [startDate, setStartDate] = useState('2021-01-01');
  const [endDate, setEndDate] = useState('');
  const [model, setModel] = useState('LGBModel');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<FactorResponse | null>(null);

  const run = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiHelpers.runFactorResearch({
        symbol: symbol.trim().toUpperCase(),
        start_date: startDate,
        ...(endDate ? { end_date: endDate } : {}),
        model,
      });
      setData(res.data as FactorResponse);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(detail || 'Factor research request failed.');
      setData(null);
    } finally {
      setLoading(false);
    }
  };

  const bt = data?.backtest;
  const metrics: { label: string; value: string }[] = bt
    ? [
        { label: 'Strategy return', value: fmtPct(bt.total_return_pct) },
        { label: 'Benchmark return', value: fmtPct(bt.benchmark_return_pct) },
        { label: 'CAGR', value: fmtPct(bt.cagr_pct) },
        { label: 'Sharpe', value: bt.sharpe != null ? bt.sharpe.toFixed(2) : '—' },
        { label: 'Max drawdown', value: fmtPct(bt.max_drawdown_pct) },
        { label: 'Final equity', value: bt.final_equity != null ? `$${bt.final_equity.toLocaleString()}` : '—' },
      ]
    : [];

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="xl:col-span-4">
        <Card title="Factor research">
          <div className="space-y-3.5">
            <Input
              label="Symbol"
              value={symbol}
              onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              placeholder="AAPL"
            />
            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Start date"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
              <Input
                label="End date"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
                Model
              </label>
              <Select value={model} onChange={(e) => setModel(e.target.value)}>
                {MODELS.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </Select>
            </div>
            <Button type="button" className="w-full" onClick={() => void run()} loading={loading}>
              <Play size={14} aria-hidden="true" /> Run factor research
            </Button>
            <p className="text-[11px] leading-relaxed text-gray-500">
              Runs a vectorized backtest and ranks factors by their 5-day forward-return information coefficient (IC).
              Uses the built-in factor engine on daily history; results are historical, not a forecast.
            </p>
            {error && (
              <p role="alert" className="text-xs text-danger">
                {error}
              </p>
            )}
          </div>
        </Card>
      </div>

      <div className="space-y-4 xl:col-span-8">
        {data ? (
          <>
            <Card
              title={`${data.symbol} · ${data.model}`}
              right={
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  {bt?.period ? `${bt.period.start} → ${bt.period.end} · ${bt.period.bars} bars` : `${data.start_date} → ${data.end_date}`}
                </span>
              }
            >
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                {metrics.map((m) => (
                  <div key={m.label} className="rounded-lg border border-border/60 bg-base/30 px-3 py-2">
                    <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{m.label}</div>
                    <div className="mt-1 font-mono text-sm font-semibold tabular-nums text-gray-100">{m.value}</div>
                  </div>
                ))}
              </div>
              <p className="mt-3 text-[11px] text-gray-500">{data.method}</p>
            </Card>

            <Card title="Factor information coefficient">
              <div className="overflow-x-auto">
                <table className="w-full min-w-[520px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-border/60 font-mono text-[10px] uppercase tracking-[0.12em] text-gray-500">
                      <th className="py-2 pr-3 font-medium">Factor</th>
                      <th className="py-2 pr-3 text-right font-medium">IC</th>
                      <th className="py-2 pr-3 text-right font-medium">Mean IC</th>
                      <th className="py-2 pr-3 text-right font-medium">IR</th>
                      <th className="py-2 font-medium">Direction</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.factors.map((f) => (
                      <tr key={f.factor} className="border-b border-border/40 last:border-0">
                        <td className="py-2 pr-3 font-mono text-[11px] text-gray-200">{f.factor}</td>
                        <td
                          className={`py-2 pr-3 text-right font-mono tabular-nums ${
                            f.ic >= 0 ? 'text-accent' : 'text-danger'
                          }`}
                        >
                          {f.ic.toFixed(4)}
                        </td>
                        <td className="py-2 pr-3 text-right font-mono tabular-nums text-gray-300">
                          {f.mean_ic.toFixed(4)}
                        </td>
                        <td className="py-2 pr-3 text-right font-mono tabular-nums text-gray-300">{f.ir.toFixed(2)}</td>
                        <td className="py-2 text-gray-400">{f.correlation}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </>
        ) : (
          <Card title="Results">
            <p className="py-6 text-center text-xs text-gray-500">
              {loading ? 'Running backtest and factor evaluation…' : 'Run factor research to see backtest metrics and factor ICs.'}
            </p>
          </Card>
        )}
      </div>
    </div>
  );
}
