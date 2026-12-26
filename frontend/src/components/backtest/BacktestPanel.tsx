import { FlaskConical } from 'lucide-react';
import { useBacktest } from '../../hooks/useBacktest';
import BacktestConfig from './BacktestConfig';
import BacktestResults from './BacktestResults';
import FactorResearchPanel from './FactorResearchPanel';
import { Tabs } from '../ui/Tabs';

export default function BacktestPanel() {
  const { run, loading, result, error } = useBacktest();

  const handleRun = async (cfg: any) => {
    try {
      await run(cfg);
    } catch {
      /* failures are surfaced through `error` */
    }
  };

  const tabs = [
    {
      id: 'config',
      label: 'Configuration',
      content: <BacktestConfig onRun={handleRun} loading={loading} />,
    },
    {
      id: 'results',
      label: 'Results',
      content: <BacktestResults result={result} />,
    },
    {
      id: 'factor',
      label: 'Factor research',
      content: <FactorResearchPanel />,
    },
  ];

  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
          <FlaskConical size={18} aria-hidden="true" />
        </div>
        <div>
          <span className="eyebrow">Backtest</span>
          <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Strategy backtests</h2>
          <p className="mt-1 max-w-2xl text-sm text-gray-400">
            Single-run and walk-forward evaluation of the strategy catalogue, with out-of-sample folds.
          </p>
        </div>
      </div>
      {error && (
        <div role="alert" className="rounded-xl border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs text-danger">
          {error}
        </div>
      )}
      <Tabs tabs={tabs} defaultTab="config" />
    </div>
  );
}
