import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, Info, Play, Target, TriangleAlert } from 'lucide-react';
import toast from 'react-hot-toast';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import type {
  BacktestCatalog,
  DeflatedSharpe,
  MonteCarloResult,
  OptimizerResult,
  OptimizerStrategy,
} from '../../types/backtest';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import {
  CONFIG_PRESETS,
  DEFAULT_CONFIG_PRESET,
  formatCapital,
  presetConfigValues,
  validateBaseInputs,
} from './backtestForm';
import BacktestResults from './BacktestResults';
import MonteCarloCard, { DeflatedSharpeCard } from './MonteCarloCard';

type GridSelections = Record<string, number[]>;

function fullGrid(strategy: OptimizerStrategy | undefined): GridSelections {
  const grid: GridSelections = {};
  if (!strategy) return grid;
  for (const param of strategy.params) grid[param.name] = [...param.values];
  return grid;
}

function fmtParam(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return String(value);
  if (Number.isInteger(value)) return String(value);
  return String(Number(value.toFixed(4)));
}

function fmtParams(params: Record<string, number>): string {
  const entries = Object.entries(params ?? {});
  if (entries.length === 0) return '—';
  return entries.map(([key, value]) => `${key}=${fmtParam(value)}`).join(' · ');
}

const SIGNED_PCT_KEYS = new Set([
  'total_return_pct',
  'cagr_pct',
  'max_drawdown_pct',
  'volatility_pct',
  'exposure_pct',
  'benchmark_return_pct',
  'excess_return_pct',
  'alpha_annual_pct',
  'turnover_annual_pct',
  'avg_trade',
  'best_trade',
  'worst_trade',
]);

function fmtMetric(key: string, value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (SIGNED_PCT_KEYS.has(key)) return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
  if (key === 'win_rate') return `${value.toFixed(1)}%`;
  if (key === 'final_equity') return `$${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  if (key === 'trades') return String(Math.round(value));
  if (key === 'profit_factor') return value.toFixed(2);
  return value.toFixed(3);
}

function fmtObjective(objective: string, value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (objective.endsWith('_pct')) return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
  if (objective === 'profit_factor') return value.toFixed(2);
  return value.toFixed(3);
}

function fmtDelta(key: string, delta: number | null): string {
  if (delta === null || !Number.isFinite(delta)) return '—';
  const sign = delta >= 0 ? '+' : '';
  if (key === 'trades') return `${sign}${Math.round(delta)}`;
  if (key === 'final_equity') return `${sign}$${Math.abs(delta).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
  if (key === 'win_rate') return `${sign}${delta.toFixed(1)} pp`;
  if (SIGNED_PCT_KEYS.has(key)) return `${sign}${delta.toFixed(2)} pp`;
  if (key === 'profit_factor') return `${sign}${delta.toFixed(2)}`;
  return `${sign}${delta.toFixed(3)}`;
}

const COMPARE_ROWS: Array<{ key: string; label: string; precision?: string }> = [
  { key: 'objective_value', label: 'Objective' },
  { key: 'total_return_pct', label: 'Total return' },
  { key: 'cagr_pct', label: 'CAGR' },
  { key: 'sharpe', label: 'Sharpe' },
  { key: 'sortino', label: 'Sortino' },
  { key: 'calmar', label: 'Calmar' },
  { key: 'max_drawdown_pct', label: 'Max drawdown' },
  { key: 'profit_factor', label: 'Profit factor' },
  { key: 'trades', label: 'Closed trades' },
  { key: 'win_rate', label: 'Win rate' },
  { key: 'final_equity', label: 'Final equity' },
];

function ParamChips({ params, winner = false }: { params: Record<string, number>; winner?: boolean }) {
  return (
    <span className="flex flex-wrap gap-1">
      {Object.entries(params ?? {}).map(([key, value]) => (
        <span
          key={key}
          className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[10px] ${
            winner
              ? 'border-accent/35 bg-accent/10 text-accent'
              : 'border-border/70 bg-elevated/50 text-gray-300'
          }`}
        >
          <span className="text-gray-500">{key}</span>
          <span>{fmtParam(value)}</span>
        </span>
      ))}
    </span>
  );
}

function Tile({
  label,
  value,
  hint,
  tone = 'text-gray-100',
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: string;
}) {
  return (
    <div className="rounded-lg border border-border/60 bg-base/30 px-3 py-2">
      <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-sm font-semibold tabular-nums ${tone}`}>{value}</div>
      {hint && <div className="mt-0.5 text-[10px] leading-snug text-gray-500">{hint}</div>}
    </div>
  );
}

interface OptimizerPanelProps {
  catalog: BacktestCatalog;
}

export default function OptimizerPanel({ catalog }: OptimizerPanelProps) {
  const optimizerStrategies = catalog.optimizer.strategies;

  const initialStrategy = useMemo(
    () =>
      optimizerStrategies.find((item) => item.id === 'hybrid') ??
      optimizerStrategies.find((item) => item.id === 'ensemble') ??
      optimizerStrategies[0],
    [optimizerStrategies],
  );

  const [strategy, setStrategy] = useState(initialStrategy?.id ?? '');
  const [grid, setGrid] = useState<GridSelections>(() => fullGrid(initialStrategy));

  const [symbol, setSymbol] = useState('AAPL');
  const [startDate, setStartDate] = useState('2018-01-01');
  const [endDate, setEndDate] = useState('');
  const [initialCapital, setInitialCapital] = useState('100000');
  const [objective, setObjective] = useState(
    () =>
      catalog.optimizer.objectives.find((item) => item.id === 'sharpe')?.id ??
      catalog.optimizer.objectives[0]?.id ??
      'sharpe',
  );
  const [isFraction, setIsFraction] = useState(String(catalog.optimizer.default_is_fraction ?? 0.7));
  const [topK, setTopK] = useState('5');
  const [configPresetId, setConfigPresetId] = useState(DEFAULT_CONFIG_PRESET);
  const [mcPaths, setMcPaths] = useState(String(catalog.monte_carlo.default_paths ?? 1000));
  const [seed, setSeed] = useState(String(catalog.monte_carlo.default_seed ?? 42));

  const [errors, setErrors] = useState<string[]>([]);
  const [apiError, setApiError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<OptimizerResult | null>(null);

  const mountedRef = useRef(true);
  const runSeq = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    setErrors([]);
  }, [
    strategy,
    grid,
    symbol,
    startDate,
    endDate,
    initialCapital,
    objective,
    isFraction,
    topK,
    configPresetId,
    mcPaths,
    seed,
  ]);

  const selectedStrategy = optimizerStrategies.find((item) => item.id === strategy);
  const candidateCount = selectedStrategy
    ? selectedStrategy.params.reduce((count, param) => count * ((grid[param.name] ?? []).length), 1)
    : 0;
  const activeConfigPreset = CONFIG_PRESETS.find((preset) => preset.id === configPresetId);
  const minBars = Math.max(catalog.limits.min_bars_optimizer, catalog.optimizer.min_bars);

  const changeStrategy = (id: string) => {
    setStrategy(id);
    setGrid(fullGrid(optimizerStrategies.find((item) => item.id === id)));
  };

  const toggleGridValue = (paramName: string, value: number) => {
    setGrid((prev) => {
      const current = prev[paramName] ?? [];
      const next = current.includes(value)
        ? current.filter((item) => item !== value)
        : [...current, value];
      return { ...prev, [paramName]: next };
    });
  };

  const resetGrid = () => setGrid(fullGrid(selectedStrategy));

  const handleOptimize = async () => {
    const nextErrors: string[] = [];
    const base = validateBaseInputs(
      { symbol, startDate, endDate, initialCapital },
      catalog.limits.max_initial_capital,
    );
    nextErrors.push(...base.errors);

    if (!selectedStrategy) {
      nextErrors.push('Choose a tunable strategy.');
    }
    if (!catalog.optimizer.objectives.some((item) => item.id === objective)) {
      nextErrors.push('Choose a valid optimization objective.');
    }

    const gridPayload: Record<string, number[]> = {};
    if (selectedStrategy) {
      for (const param of selectedStrategy.params) {
        const chosen = new Set(grid[param.name] ?? []);
        const ordered = param.values.filter((value) => chosen.has(value));
        if (ordered.length === 0) {
          nextErrors.push(`${param.label}: select at least one value.`);
        }
        gridPayload[param.name] = ordered;
      }
    }
    if (candidateCount > catalog.optimizer.max_candidates) {
      nextErrors.push(
        `The selected grid has ${candidateCount} combinations; the maximum is ${catalog.optimizer.max_candidates}. Deselect some values.`,
      );
    }

    const fraction = Number(isFraction.trim());
    if (!isFraction.trim() || !Number.isFinite(fraction) || fraction < 0.5 || fraction > 0.9) {
      nextErrors.push('In-sample fraction must be between 0.5 (50%) and 0.9 (90%).');
    }

    const k = Number(topK.trim());
    if (!topK.trim() || !Number.isInteger(k) || k < 1 || k > 10) {
      nextErrors.push('Top-k OOS candidates must be a whole number between 1 and 10.');
    }

    const paths = Number(mcPaths.trim());
    if (
      !mcPaths.trim() ||
      !Number.isInteger(paths) ||
      paths < catalog.monte_carlo.min_paths ||
      paths > catalog.monte_carlo.max_paths
    ) {
      nextErrors.push(
        `Monte Carlo paths must be a whole number between ${catalog.monte_carlo.min_paths} and ${catalog.monte_carlo.max_paths}.`,
      );
    }

    const seedValue = Number(seed.trim());
    if (
      !seed.trim() ||
      !Number.isInteger(seedValue) ||
      seedValue < 0 ||
      seedValue > 2_147_483_647
    ) {
      nextErrors.push('Seed must be a whole number between 0 and 2147483647.');
    }

    if (nextErrors.length > 0 || !selectedStrategy) {
      setErrors(nextErrors);
      return;
    }
    setErrors([]);
    setApiError(null);

    const seq = ++runSeq.current;
    setLoading(true);
    setResult(null);
    try {
      const res = await apiHelpers.optimizeBacktest({
        symbol: base.symbol,
        strategy,
        start_date: startDate.trim(),
        ...(base.endDate ? { end_date: base.endDate } : {}),
        initial_capital: base.capital,
        config: presetConfigValues(catalog, configPresetId),
        objective,
        is_fraction: fraction,
        top_k: k,
        grid: gridPayload,
        monte_carlo_paths: paths,
        seed: seedValue,
      });
      if (!mountedRef.current || seq !== runSeq.current) return;
      setResult(res.data as OptimizerResult);
      toast.success('Optimization complete — holdout evaluated once');
    } catch (err) {
      if (!mountedRef.current || seq !== runSeq.current) return;
      const detail = errorDetail(err) || 'Optimization failed';
      setApiError(detail);
      toast.error(detail);
    } finally {
      if (mountedRef.current && seq === runSeq.current) setLoading(false);
    }
  };

  const fractionNumber = Number(isFraction);
  const fractionHint =
    Number.isFinite(fractionNumber) && fractionNumber >= 0.5 && fractionNumber <= 0.9
      ? `First ${(fractionNumber * 100).toFixed(0)}% in-sample · final ${((1 - fractionNumber) * 100).toFixed(0)}% untouched holdout`
      : 'Must be between 0.5 and 0.9';

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="xl:col-span-4">
        <Card
          title="Optimizer setup"
          right={<Target size={15} className="text-accent" aria-hidden="true" />}
        >
          <form
            className="space-y-3.5"
            onSubmit={(e) => {
              e.preventDefault();
              void handleOptimize();
            }}
          >
            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Symbol"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                placeholder="AAPL"
                maxLength={20}
                autoComplete="off"
                spellCheck={false}
              />
              <div>
                <label
                  htmlFor="opt-strategy"
                  className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
                >
                  Strategy
                </label>
                <Select
                  id="opt-strategy"
                  value={strategy}
                  onChange={(e) => changeStrategy(e.target.value)}
                >
                  {optimizerStrategies.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Start date"
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
              <Input
                label="End date (blank = today)"
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Initial capital (USD)"
                type="number"
                min={1}
                max={catalog.limits.max_initial_capital}
                step="any"
                inputMode="decimal"
                value={initialCapital}
                onChange={(e) => setInitialCapital(e.target.value)}
              />
              <div>
                <label
                  htmlFor="opt-objective"
                  className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
                >
                  Objective
                </label>
                <Select
                  id="opt-objective"
                  value={objective}
                  onChange={(e) => setObjective(e.target.value)}
                >
                  {catalog.optimizer.objectives.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <Input
                  label="In-sample fraction"
                  type="number"
                  min={0.5}
                  max={0.9}
                  step={0.05}
                  inputMode="decimal"
                  value={isFraction}
                  onChange={(e) => setIsFraction(e.target.value)}
                />
                <p className="mt-1 text-[10px] leading-snug text-gray-500">{fractionHint}</p>
              </div>
              <div>
                <Input
                  label="Top-k OOS candidates"
                  type="number"
                  min={1}
                  max={10}
                  step={1}
                  inputMode="numeric"
                  value={topK}
                  onChange={(e) => setTopK(e.target.value)}
                />
                <p className="mt-1 text-[10px] leading-snug text-gray-500">
                  In-sample leaders also scored on holdout for overfit visibility.
                </p>
              </div>
            </div>

            <div>
              <label
                htmlFor="opt-config-preset"
                className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
              >
                Execution assumptions
              </label>
              <Select
                id="opt-config-preset"
                value={configPresetId}
                onChange={(e) => setConfigPresetId(e.target.value)}
              >
                {CONFIG_PRESETS.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.label}
                  </option>
                ))}
              </Select>
              <p className="mt-1 text-[10px] leading-snug text-gray-500">
                {activeConfigPreset?.description ?? 'Shared event-driven cost, exit and risk assumptions.'}
              </p>
            </div>

            <div className="rounded-xl border border-border/60 bg-base/30 p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                  Parameter grid
                </h3>
                <div className="flex items-center gap-2">
                  <span
                    className={`font-mono text-[10px] ${
                      candidateCount > catalog.optimizer.max_candidates
                        ? 'text-danger'
                        : candidateCount === 0
                          ? 'text-warning'
                          : 'text-gray-300'
                    }`}
                  >
                    {candidateCount} / {catalog.optimizer.max_candidates} candidates
                  </span>
                  <Button type="button" variant="ghost" size="sm" onClick={resetGrid}>
                    Reset grid
                  </Button>
                </div>
              </div>

              <div className="space-y-3">
                {selectedStrategy?.params.map((param) => {
                  const chosen = new Set(grid[param.name] ?? []);
                  return (
                    <div key={param.name}>
                      <div className="mb-1 flex items-center justify-between gap-2">
                        <span className="font-mono text-[11px] text-gray-300">{param.label}</span>
                        <span className="font-mono text-[10px] text-gray-500">
                          default {fmtParam(param.default)}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1" role="group" aria-label={`${param.label} values`}>
                        {param.values.map((value) => {
                          const active = chosen.has(value);
                          return (
                            <button
                              key={value}
                              type="button"
                              aria-pressed={active}
                              onClick={() => toggleGridValue(param.name, value)}
                              className={`rounded-md border px-2 py-1 font-mono text-[10px] tabular-nums transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                                active
                                  ? 'border-accent/55 bg-accent/10 text-accent'
                                  : 'border-border/70 bg-base/40 text-gray-500 hover:border-border hover:text-gray-300'
                              }`}
                            >
                              {fmtParam(value)}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
              <p className="mt-2.5 text-[10px] leading-snug text-gray-500">
                Curated grids only. Every grid includes the strategy&apos;s default parameter set.
              </p>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <Input
                label="Monte Carlo paths"
                type="number"
                min={catalog.monte_carlo.min_paths}
                max={catalog.monte_carlo.max_paths}
                step={1}
                inputMode="numeric"
                value={mcPaths}
                onChange={(e) => setMcPaths(e.target.value)}
              />
              <Input
                label="Seed"
                type="number"
                min={0}
                max={2_147_483_647}
                step={1}
                inputMode="numeric"
                value={seed}
                onChange={(e) => setSeed(e.target.value)}
              />
            </div>

            {errors.length > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-warning/40 bg-warning/[0.07] px-3.5 py-2.5 text-xs text-warning"
              >
                <div className="mb-1 font-semibold">Check the optimizer settings:</div>
                <ul className="list-inside list-disc space-y-0.5 leading-relaxed">
                  {errors.map((message, i) => (
                    <li key={`${message}-${i}`}>{message}</li>
                  ))}
                </ul>
              </div>
            )}

            <Button type="submit" className="w-full" loading={loading}>
              <Play size={15} aria-hidden="true" /> Optimize &amp; evaluate holdout
            </Button>

            <p className="text-[11px] leading-relaxed text-gray-500">
              Candidates are scored on the in-sample window only — the holdout is never used to pick the winner. Needs ≥{' '}
              {minBars} daily bars ({formatCapital(Number(initialCapital) || 0)} starting capital). Past performance does
              not guarantee future results.
            </p>
          </form>
        </Card>
      </div>

      <div className="space-y-4 xl:col-span-8">
        {apiError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs text-danger"
          >
            <span>Optimization failed: {apiError}</span>
            <Button type="button" variant="ghost" size="sm" onClick={() => setApiError(null)}>
              Dismiss
            </Button>
          </div>
        )}

        {loading && (
          <Card title="Optimizing" right={<Badge variant="info">Running</Badge>}>
            <div className="space-y-3" aria-busy="true">
              <p className="text-xs leading-relaxed text-gray-400">
                Scoring up to {candidateCount || '—'} candidates on the in-sample window, then evaluating the winner once
                on the untouched holdout with {mcPaths || '—'} Monte Carlo paths. This can take from a few seconds up to a
                minute for multi-parameter grids.
              </p>
              <div className="skeleton h-20 rounded-xl" />
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="skeleton h-16 rounded-xl" />
                <div className="skeleton h-16 rounded-xl" />
                <div className="skeleton h-16 rounded-xl" />
                <div className="skeleton h-16 rounded-xl" />
              </div>
              <div className="skeleton h-40 rounded-xl" />
            </div>
          </Card>
        )}

        {!loading && !result && (
          <Card
            title="What the optimizer does"
            right={<Badge variant="success">Strict in-sample / holdout split</Badge>}
          >
            <p className="text-sm leading-relaxed text-gray-300">
              This is a conservative parameter search: the winner is chosen without looking at the holdout, then tested
              exactly once on data the search never saw.
            </p>
            <ol className="mt-4 space-y-2.5 text-xs leading-relaxed text-gray-400">
              {[
                'Chronologically split the history into an in-sample prefix and an untouched final holdout segment.',
                'Evaluate every candidate parameter set from the curated grid on the in-sample prefix with the event-driven engine and shared cost model.',
                'Pick the in-sample winner by the chosen objective — without touching holdout data.',
                'Evaluate that winner once on the holdout, and also score the top-k in-sample candidates out-of-sample so overfitting is visible rather than hidden.',
                'Deflate the holdout Sharpe for the number of trials (Bailey & López de Prado, 2014) and bootstrap the holdout return series with Monte Carlo.',
              ].map((step, i) => (
                <li key={i} className="flex gap-2.5">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-md border border-accent/35 bg-accent/10 font-mono text-[10px] font-semibold text-accent">
                    {i + 1}
                  </span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>
            <div className="mt-4 rounded-xl border border-border/60 bg-base/30 p-3">
              <div className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                Notes &amp; limitations
              </div>
              <ul className="list-inside list-disc space-y-1 text-[11px] leading-relaxed text-gray-500">
                {catalog.optimizer.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </div>
            <p className="mt-3 flex items-start gap-1.5 text-[11px] leading-relaxed text-gray-500">
              <Info size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>{catalog.disclaimer}</span>
            </p>
          </Card>
        )}

        {!loading && result && (
          <>
            <Card
              title="Optimizer verdict"
              right={
                <Badge variant="success">
                  Holdout evaluated once
                </Badge>
              }
            >
              <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
                <span className="font-mono text-sm font-semibold text-gray-100">{result.strategy_label}</span>
                {result.symbol && (
                  <>
                    <span className="text-gray-600">·</span>
                    <span className="font-mono text-gray-300">{result.symbol}</span>
                  </>
                )}
                <span className="text-gray-600">·</span>
                <span>
                  Objective: <span className="font-mono text-gray-200">{result.objective_label}</span>
                </span>
                <span className="text-gray-600">·</span>
                <span className="font-mono">
                  {result.n_valid} valid / {result.n_candidates} candidates
                  {result.n_skipped > 0 ? ` · ${result.n_skipped} skipped` : ''}
                </span>
              </div>

              <div className="mt-3 grid gap-2 sm:grid-cols-3">
                <Tile
                  label="In-sample search window"
                  value={`${result.split.is_start} → ${result.split.is_end}`}
                  hint={`${result.split.is_bars} bars · ${(result.split.is_fraction * 100).toFixed(0)}% of history · used for selection`}
                />
                <Tile
                  label="Untouched holdout"
                  value={`${result.split.oos_start} → ${result.split.oos_end}`}
                  hint={`${result.split.oos_bars} bars · ${(100 - result.split.is_fraction * 100).toFixed(0)}% · winner scored once`}
                  tone="text-accent"
                />
                <Tile
                  label="Winner parameters"
                  value={fmtParams(result.winner.params)}
                  hint="Selected on in-sample data only"
                />
              </div>

              {result.warnings.length > 0 && (
                <div className="mt-3 rounded-xl border border-warning/35 bg-warning/[0.06] px-3.5 py-2.5 text-xs text-warning">
                  <div className="mb-1 flex items-center gap-1.5 font-semibold">
                    <TriangleAlert size={13} aria-hidden="true" /> Caveats
                  </div>
                  <ul className="list-inside list-disc space-y-0.5 leading-relaxed text-warning/90">
                    {result.warnings.map((warning, i) => (
                      <li key={i}>{warning}</li>
                    ))}
                  </ul>
                </div>
              )}
            </Card>

            <Card
              title="Winner: in-sample → holdout"
              right={
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  same winner, no re-selection
                </span>
              }
            >
              <div className="overflow-x-auto">
                <table className="table-holo w-full min-w-[680px] text-xs font-mono">
                  <caption className="sr-only">
                    In-sample metrics of the selected winner compared with its single holdout evaluation
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col" className="p-2 text-left font-semibold">Metric</th>
                      <th scope="col" className="p-2 text-right font-semibold">In-sample (selected)</th>
                      <th scope="col" className="p-2 text-right font-semibold">Holdout (OOS)</th>
                      <th scope="col" className="p-2 text-right font-semibold">Holdout − IS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {COMPARE_ROWS.map((row) => {
                      const isKey = row.key === 'objective_value';
                      const isValue = isKey ? result.winner.objective_value : result.winner.is_metrics[row.key];
                      const oosValue = isKey
                        ? result.holdout.objective_value
                        : (result.winner.oos_metrics[row.key] ?? result.holdout[row.key]);
                      const numericIs = typeof isValue === 'number' && Number.isFinite(isValue) ? isValue : null;
                      const numericOos = typeof oosValue === 'number' && Number.isFinite(oosValue) ? oosValue : null;
                      const delta =
                        numericIs !== null && numericOos !== null ? numericOos - numericIs : null;
                      const format = (value: unknown) =>
                        isKey ? fmtObjective(result.objective, value) : fmtMetric(row.key, value);
                      return (
                        <tr key={row.key} className={`data-row ${isKey ? 'bg-accent/[0.04]' : ''}`}>
                          <td className={`p-2 ${isKey ? 'font-semibold text-gray-100' : 'text-gray-300'}`}>
                            {isKey ? `${row.label} (${result.objective_label})` : row.label}
                          </td>
                          <td className="p-2 text-right tabular-nums text-gray-300">{format(isValue)}</td>
                          <td
                            className={`p-2 text-right font-semibold tabular-nums ${
                              numericOos === null
                                ? 'text-gray-500'
                                : isKey
                                  ? numericOos >= 0
                                    ? 'text-accent'
                                    : 'text-danger'
                                  : 'text-gray-100'
                            }`}
                          >
                            {format(oosValue)}
                          </td>
                          <td
                            className={`p-2 text-right tabular-nums ${
                              delta === null
                                ? 'text-gray-500'
                                : delta > 0
                                  ? 'text-accent'
                                  : delta < 0
                                    ? 'text-danger'
                                    : 'text-gray-400'
                            }`}
                          >
                            {isKey
                              ? fmtDelta(
                                  result.objective.endsWith('_pct')
                                    ? 'total_return_pct'
                                    : result.objective === 'profit_factor'
                                      ? 'profit_factor'
                                      : 'sharpe',
                                  delta,
                                )
                              : fmtDelta(row.key, delta)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-[11px] leading-relaxed text-gray-500">
                Selection optimism is visible when in-sample metrics (left) deteriorate on the holdout (middle). Positive
                delta (green) means the holdout was better; negative (red) means worse. This is one holdout path, not a
                guarantee.
              </p>
            </Card>

            <DeflatedSharpeCard ds={result.deflated_sharpe as DeflatedSharpe | null} />

            <MonteCarloCard mc={result.monte_carlo as MonteCarloResult} />

            <Card
              title="Top-k in-sample vs out-of-sample"
              right={
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  top {result.top_oos.length} of {result.n_valid} in-sample candidates re-scored on holdout
                </span>
              }
            >
              <div className="overflow-x-auto">
                <table className="table-holo w-full min-w-[900px] text-xs font-mono">
                  <caption className="sr-only">
                    Top in-sample parameter sets compared with their out-of-sample holdout performance
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col" className="p-2 text-left font-semibold">Rank</th>
                      <th scope="col" className="p-2 text-left font-semibold">Parameters</th>
                      <th scope="col" className="p-2 text-right font-semibold">
                        IS {result.objective_label}
                      </th>
                      <th scope="col" className="p-2 text-right font-semibold">IS Sharpe</th>
                      <th scope="col" className="p-2 text-right font-semibold">IS Return</th>
                      <th scope="col" className="p-2 text-right font-semibold">
                        OOS {result.objective_label}
                      </th>
                      <th scope="col" className="p-2 text-right font-semibold">OOS Sharpe</th>
                      <th scope="col" className="p-2 text-right font-semibold">OOS Return</th>
                      <th scope="col" className="p-2 text-right font-semibold">OOS Max DD</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.top_oos.length === 0 && (
                      <tr>
                        <td colSpan={9} className="p-5 text-center text-gray-500">
                          No candidates were scored out-of-sample.
                        </td>
                      </tr>
                    )}
                    {result.top_oos.map((row) => (
                      <tr
                        key={row.rank}
                        className={`data-row ${row.is_winner ? 'bg-accent/[0.07]' : ''}`}
                      >
                        <td className="p-2">
                          <span className="flex items-center gap-1.5">
                            <span className="text-gray-300">#{row.rank}</span>
                            {row.is_winner && <Badge variant="success">Winner</Badge>}
                          </span>
                        </td>
                        <td className="p-2">
                          <ParamChips params={row.params} winner={row.is_winner} />
                        </td>
                        <td className="p-2 text-right tabular-nums text-gray-200">
                          {fmtObjective(result.objective, row.is_objective)}
                        </td>
                        <td className="p-2 text-right tabular-nums text-gray-300">
                          {fmtMetric('sharpe', row.is_sharpe)}
                        </td>
                        <td
                          className={`p-2 text-right tabular-nums ${
                            row.is_total_return_pct >= 0 ? 'text-accent' : 'text-danger'
                          }`}
                        >
                          {fmtMetric('total_return_pct', row.is_total_return_pct)}
                        </td>
                        {row.oos ? (
                          <>
                            <td className="p-2 text-right font-semibold tabular-nums text-gray-100">
                              {fmtObjective(result.objective, row.oos.objective_value)}
                            </td>
                            <td className="p-2 text-right tabular-nums text-gray-300">
                              {fmtMetric('sharpe', row.oos.sharpe)}
                            </td>
                            <td
                              className={`p-2 text-right tabular-nums ${
                                row.oos.total_return_pct >= 0 ? 'text-accent' : 'text-danger'
                              }`}
                            >
                              {fmtMetric('total_return_pct', row.oos.total_return_pct)}
                            </td>
                            <td className="p-2 text-right tabular-nums text-danger">
                              {fmtMetric('max_drawdown_pct', row.oos.max_drawdown_pct)}
                            </td>
                          </>
                        ) : (
                          <td colSpan={4} className="p-2 text-right text-gray-500">
                            Not scored on holdout
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-[11px] leading-relaxed text-gray-500">
                Rows are ranked by in-sample objective. The winner (highlighted) is chosen before the holdout is scored;
                the remaining top-k rows show whether nearby parameter choices held up out-of-sample or were overfit.
              </p>
            </Card>

            <Card
              title="In-sample leaderboard"
              right={
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  {result.n_valid} valid candidate{result.n_valid === 1 ? '' : 's'}
                </span>
              }
            >
              {result.leaderboard.length === 0 ? (
                <p className="py-4 text-center text-xs text-gray-500">No valid candidates were evaluated.</p>
              ) : (
                <>
                  <div className="max-h-[420px] overflow-auto rounded-lg border border-border/60">
                    <table className="table-holo w-full min-w-[780px] text-xs font-mono">
                      <caption className="sr-only">All valid candidates ranked by in-sample objective value</caption>
                      <thead className="sticky top-0 z-10 bg-elevated/95 backdrop-blur">
                        <tr>
                          <th scope="col" className="p-2 text-left font-semibold">Rank</th>
                          <th scope="col" className="p-2 text-left font-semibold">Parameters</th>
                          <th scope="col" className="p-2 text-right font-semibold">
                            {result.objective_label}
                          </th>
                          <th scope="col" className="p-2 text-right font-semibold">Sharpe</th>
                          <th scope="col" className="p-2 text-right font-semibold">Return</th>
                          <th scope="col" className="p-2 text-right font-semibold">Max DD</th>
                          <th scope="col" className="p-2 text-right font-semibold">Trades</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.leaderboard.map((entry) => (
                          <tr
                            key={entry.rank}
                            className={`data-row ${entry.rank === 1 ? 'bg-accent/[0.06]' : ''}`}
                          >
                            <td className="p-2 text-gray-300">
                              #{entry.rank}
                              {entry.rank === 1 && (
                                <span className="ml-1.5 text-[9px] uppercase tracking-wider text-accent">winner</span>
                              )}
                            </td>
                            <td className="p-2">
                              <ParamChips params={entry.params} winner={entry.rank === 1} />
                            </td>
                            <td className="p-2 text-right font-semibold tabular-nums text-gray-100">
                              {fmtObjective(result.objective, entry.objective_value)}
                            </td>
                            <td className="p-2 text-right tabular-nums text-gray-300">
                              {fmtMetric('sharpe', entry.metrics.sharpe)}
                            </td>
                            <td
                              className={`p-2 text-right tabular-nums ${
                                (entry.metrics.total_return_pct ?? 0) >= 0 ? 'text-accent' : 'text-danger'
                              }`}
                            >
                              {fmtMetric('total_return_pct', entry.metrics.total_return_pct)}
                            </td>
                            <td className="p-2 text-right tabular-nums text-danger">
                              {fmtMetric('max_drawdown_pct', entry.metrics.max_drawdown_pct)}
                            </td>
                            <td className="p-2 text-right tabular-nums text-gray-400">
                              {fmtMetric('trades', entry.metrics.trades)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <p className="mt-2 text-[11px] leading-relaxed text-gray-500">
                    In-sample ranking only. Leaderboard position is not a prediction of holdout or future performance.
                  </p>
                </>
              )}
            </Card>

            <div className="rounded-xl border border-border/60 bg-base/30 p-3.5 text-[11px] leading-relaxed text-gray-500">
              <div className="mb-1 flex items-center gap-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                <Activity size={13} aria-hidden="true" /> Method &amp; assumptions
              </div>
              <p>{result.method}</p>
              <p className="mt-1.5">{catalog.disclaimer}</p>
            </div>

            <div className="space-y-3">
              <div className="flex flex-wrap items-end justify-between gap-2 border-b border-border/60 pb-2">
                <div>
                  <span className="eyebrow">Holdout detail</span>
                  <h3 className="mt-1 font-display text-xl font-semibold tracking-tight text-gray-50">
                    Winner evaluated once on the untouched holdout
                  </h3>
                </div>
                <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                  {result.split.oos_start} → {result.split.oos_end} · {result.split.oos_bars} bars
                </span>
              </div>
              <BacktestResults result={result.oos_result} />
            </div>
          </>
        )}
      </div>
    </div>
  );
}
