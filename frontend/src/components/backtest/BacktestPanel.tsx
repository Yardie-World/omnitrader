import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { FlaskConical, Loader2, TriangleAlert, X } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import { useBacktest } from '../../hooks/useBacktest';
import type {
  AdvancedBacktestRequest,
  BacktestCatalog,
  SimulatorRunPayload,
} from '../../types/backtest';
import { Card } from '../ui/Card';
import { Button } from '../ui/Button';
import { Tabs } from '../ui/Tabs';
import BacktestConfig from './BacktestConfig';
import BacktestResults from './BacktestResults';
import StrategyLabPanel from './StrategyLabPanel';
import OptimizerPanel from './OptimizerPanel';
import FactorResearchPanel from './FactorResearchPanel';
import StrategyPlaybook from './StrategyPlaybook';

export default function BacktestPanel() {
  const [activeTab, setActiveTab] = useState('simulator');
  const [catalog, setCatalog] = useState<BacktestCatalog | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const catalogSeq = useRef(0);

  const { runAdvanced, runWalkForward, loading, result, error, clear } = useBacktest();

  const loadCatalog = useCallback(async () => {
    const seq = ++catalogSeq.current;
    setCatalogLoading(true);
    setCatalogError(null);
    try {
      const res = await apiHelpers.getBacktestCatalog();
      if (seq !== catalogSeq.current) return;
      setCatalog(res.data as BacktestCatalog);
    } catch (err) {
      if (seq !== catalogSeq.current) return;
      setCatalogError(errorDetail(err) || 'Could not load the backtest catalog.');
    } finally {
      if (seq === catalogSeq.current) setCatalogLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCatalog();
    return () => {
      catalogSeq.current += 1;
    };
  }, [loadCatalog]);

  const handleSimulatorRun = useCallback(
    async (payload: SimulatorRunPayload): Promise<boolean> => {
      const ok =
        payload.mode === 'advanced'
          ? await runAdvanced(payload.request)
          : await runWalkForward(payload.request);
      if (ok) setActiveTab('results');
      return ok;
    },
    [runAdvanced, runWalkForward],
  );

  const handleLabRun = useCallback(
    async (request: AdvancedBacktestRequest): Promise<boolean> => {
      const ok = await runAdvanced(request);
      if (ok) setActiveTab('results');
      return ok;
    },
    [runAdvanced],
  );

  const renderWithCatalog = (render: (data: BacktestCatalog) => ReactNode) => {
    if (catalogLoading) {
      return (
        <Card title="Loading research catalog">
          <div className="space-y-3" aria-busy="true">
            <p className="text-xs text-gray-500">
              Fetching strategies, execution assumptions, rule indicators and optimizer grids…
            </p>
            <div className="skeleton h-10 rounded-xl" />
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="skeleton h-16 rounded-xl" />
              <div className="skeleton h-16 rounded-xl" />
              <div className="skeleton h-16 rounded-xl" />
              <div className="skeleton h-16 rounded-xl" />
            </div>
            <div className="skeleton h-32 rounded-xl" />
          </div>
        </Card>
      );
    }
    if (catalogError || !catalog) {
      return (
        <Card title="Backtest catalog unavailable">
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs text-danger"
          >
            <span>{catalogError || 'The server did not return the backtest catalog.'}</span>
            <Button type="button" variant="secondary" size="sm" onClick={() => void loadCatalog()}>
              Retry
            </Button>
          </div>
        </Card>
      );
    }
    return render(catalog);
  };

  const tabs = [
    {
      id: 'simulator',
      label: 'Simulator',
      content: renderWithCatalog((data) => (
        <BacktestConfig catalog={data} onRun={handleSimulatorRun} loading={loading} />
      )),
    },
    {
      id: 'results',
      label: 'Results',
      content: <BacktestResults result={result} />,
    },
    {
      id: 'lab',
      label: 'Strategy Lab',
      content: renderWithCatalog((data) => (
        <StrategyLabPanel catalog={data} onRun={handleLabRun} loading={loading} />
      )),
    },
    {
      id: 'optimizer',
      label: 'Optimizer',
      content: renderWithCatalog((data) => <OptimizerPanel catalog={data} />),
    },
    {
      id: 'playbook',
      label: 'Playbook',
      content: (
        <StrategyPlaybook
          onOpenLab={() => setActiveTab('lab')}
          onOpenOptimizer={() => setActiveTab('optimizer')}
        />
      ),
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
          <span className="eyebrow">Research</span>
          <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">
            Backtest &amp; strategy research
          </h2>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-gray-400">
            Event-driven simulation with realistic frictions and risk controls, declarative rule building in the
            Strategy Lab, walk-forward out-of-sample evaluation, and a conservative optimizer that scores its winner once
            on an untouched holdout. All results are hypothetical simulations — not investment advice.
          </p>
        </div>
      </div>

      {loading && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-border/70 bg-elevated/40 px-3.5 py-2.5 text-xs text-gray-300"
        >
          <Loader2 size={14} className="animate-spin text-accent" aria-hidden="true" />
          <span>
            Running backtest on the server — the Results tab opens automatically when the run finishes.
          </span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs text-danger"
        >
          <span className="flex items-start gap-2">
            <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>
              <span className="font-semibold">Backtest failed: </span>
              {error}
            </span>
          </span>
          <Button type="button" variant="ghost" size="sm" onClick={clear} aria-label="Dismiss backtest error">
            <X size={12} aria-hidden="true" /> Dismiss
          </Button>
        </div>
      )}

      <Tabs
        tabs={tabs}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        defaultTab="simulator"
        keepMounted
      />
    </div>
  );
}
