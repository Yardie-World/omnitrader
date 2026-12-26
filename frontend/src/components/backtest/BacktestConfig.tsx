import { useState } from 'react';
import { Rocket, SlidersHorizontal } from 'lucide-react';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

interface BacktestConfigProps {
  onRun: (config: any) => void;
  loading?: boolean;
}

const STRATEGIES = [
  { value: 'hybrid', label: 'Hybrid (technical + ML) — recommended' },
  { value: 'ensemble', label: 'Technical ensemble' },
  { value: 'ml', label: 'ML meta-model' },
  { value: 'momentum', label: 'Momentum' },
  { value: 'ma_cross', label: 'MA Crossover 20/50' },
  { value: 'mean_reversion', label: 'Mean Reversion' },
  { value: 'breakout', label: 'Range Breakout' },
  { value: 'buy_hold', label: 'Buy & Hold (benchmark)' },
];

export default function BacktestConfig({ onRun, loading }: BacktestConfigProps) {
  const [config, setConfig] = useState({
    name: 'My Backtest',
    engine: 'builtin',
    strategy: 'ensemble',
    mode: 'single',
    start_date: '2018-01-01',
    end_date: '2025-12-31',
    initial_capital: 100000,
    n_splits: 5,
    assets: ['AAPL'],
  });

  const set = (patch: Record<string, any>) => setConfig({ ...config, ...patch });

  return (
    <Card title="Backtest Configuration" right={<SlidersHorizontal size={15} className="text-accent" aria-hidden="true" />}>
      <div className="space-y-3.5">
        <Input label="Name" value={config.name} onChange={(e) => set({ name: e.target.value })} placeholder="My Backtest" />

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
              Mode
            </label>
            <Select value={config.mode} onChange={(e) => set({ mode: e.target.value })}>
              <option value="single">Single run</option>
              <option value="walk_forward">Walk-forward (out-of-sample)</option>
            </Select>
          </div>
          <div>
            <label className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
              Strategy
            </label>
            <Select value={config.strategy} onChange={(e) => set({ strategy: e.target.value })}>
              {STRATEGIES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </Select>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Input label="Start Date" type="date" value={config.start_date} onChange={(e) => set({ start_date: e.target.value })} />
          <Input label="End Date" type="date" value={config.end_date} onChange={(e) => set({ end_date: e.target.value })} />
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Input
            label="Initial Capital"
            type="number"
            value={config.initial_capital}
            onChange={(e) => set({ initial_capital: parseFloat(e.target.value) })}
          />
          {config.mode === 'walk_forward' ? (
            <Input
              label="Splits"
              type="number"
              value={config.n_splits}
              onChange={(e) => set({ n_splits: parseInt(e.target.value) })}
            />
          ) : (
            <div className="hidden md:block" />
          )}
        </div>

        <Input
          label="Assets (comma separated)"
          value={config.assets.join(', ')}
          onChange={(e) => set({ assets: e.target.value.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean) })}
          placeholder="AAPL, MSFT, BTC/USDT"
        />

        <Button type="button" className="w-full" onClick={() => onRun(config)} loading={loading}>
          <Rocket size={15} aria-hidden="true" /> Run Backtest
        </Button>
      </div>
    </Card>
  );
}
