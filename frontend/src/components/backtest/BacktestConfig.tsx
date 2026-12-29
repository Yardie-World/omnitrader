import { useEffect, useMemo, useState } from 'react';
import { Info, Play, RotateCcw, ShieldCheck, SlidersHorizontal } from 'lucide-react';
import type {
  BacktestCatalog,
  ConfigField,
  SimulatorRunPayload,
} from '../../types/backtest';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import {
  CONFIG_FIELD_META,
  CONFIG_GROUPS,
  CONFIG_PRESETS,
  DEFAULT_CONFIG_PRESET,
  configFieldStep,
  fieldLabel,
  formFromConfigValues,
  isConfigFieldVisible,
  presetConfigValues,
  validateBaseInputs,
  validateConfigForm,
  type ConfigFormValues,
} from './backtestForm';

const SIZING_LABELS: Record<string, string> = {
  signal: 'Signal weight (use raw signal)',
  fixed_fraction: 'Fixed fraction of equity',
  vol_target: 'Volatility target',
  risk_per_trade: 'Fixed risk per trade',
  kelly: 'Fractional Kelly',
};

const MODE_INFO = {
  advanced: {
    label: 'Event-driven single run',
    short: 'Bar-by-bar engine with costs, stops and risk controls',
    bullets: [
      'Signals observed at a bar close are executed at the next bar open — no look-ahead.',
      'Every fill pays commission, slippage, half-spread and optional square-root market impact.',
      'Intrabar stop-loss, trailing stop, take-profit and time stops. If one bar touches both the stop and the target, the stop fills first.',
      'Drawdown circuit breaker flattens and pauses; cooldown bars apply after a stop-out.',
      'A closed-trade ledger, monthly returns, costs, risk events, Monte Carlo and deflated-style diagnostics are produced.',
    ],
  },
  walk_forward: {
    label: 'Walk-forward OOS',
    short: 'Rolling train/test folds, threshold picked on train only',
    bullets: [
      'Rolling chronological folds: the signal threshold is selected on each training window only.',
      'The chosen threshold is then applied out-of-sample to the next test window.',
      'Fold-by-fold OOS results are stitched into a single out-of-sample equity curve.',
      'Uses the vectorized OOS engine (no event-driven cost/exit configuration) and needs at least 250 daily bars.',
    ],
  },
} as const;

interface BacktestConfigProps {
  catalog: BacktestCatalog;
  onRun: (payload: SimulatorRunPayload) => Promise<boolean | void> | boolean | void;
  loading?: boolean;
}

export default function BacktestConfig({ catalog, onRun, loading }: BacktestConfigProps) {
  const strategyOptions = useMemo(
    () => catalog.strategies.filter((option) => option.id !== 'rules'),
    [catalog],
  );

  const [strategy, setStrategy] = useState(
    () => strategyOptions.find((option) => option.id === 'ensemble')?.id ?? strategyOptions[0]?.id ?? 'ensemble',
  );
  const [symbol, setSymbol] = useState('AAPL');
  const [startDate, setStartDate] = useState('2020-01-01');
  const [endDate, setEndDate] = useState('');
  const [initialCapital, setInitialCapital] = useState('100000');
  const [mode, setMode] = useState<'advanced' | 'walk_forward'>('advanced');
  const [nSplits, setNSplits] = useState('5');
  const [monteCarlo, setMonteCarlo] = useState(true);
  const [presetId, setPresetId] = useState(DEFAULT_CONFIG_PRESET);
  const [configForm, setConfigForm] = useState<ConfigFormValues>(() =>
    formFromConfigValues(catalog, presetConfigValues(catalog, DEFAULT_CONFIG_PRESET)),
  );
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    setErrors([]);
  }, [symbol, startDate, endDate, initialCapital, strategy, mode, nSplits, configForm, monteCarlo]);

  const schemaByKey = useMemo(
    () => new Map(catalog.config_schema.map((field) => [field.key, field])),
    [catalog],
  );

  const visibleGroups = useMemo(
    () =>
      CONFIG_GROUPS.map((group) => ({
        ...group,
        fields: group.keys
          .map((key) => schemaByKey.get(key))
          .filter((field): field is ConfigField => Boolean(field))
          .filter((field) => isConfigFieldVisible(field.key, configForm)),
      })).filter((group) => group.fields.length > 0),
    [configForm, schemaByKey],
  );

  const activePreset = CONFIG_PRESETS.find((preset) => preset.id === presetId);
  const selectedStrategy = strategyOptions.find((option) => option.id === strategy);
  const currentMode = MODE_INFO[mode];

  const applyPreset = (id: string) => {
    setPresetId(id);
    setConfigForm(formFromConfigValues(catalog, presetConfigValues(catalog, id)));
  };

  const setConfigField = (key: string, value: string | boolean) => {
    setConfigForm((prev) => ({ ...prev, [key]: value }));
    setPresetId('custom');
  };

  const renderConfigField = (field: ConfigField) => {
    const meta = CONFIG_FIELD_META[field.key];
    const label = meta?.label ?? fieldLabel(field.key);
    const hint = meta?.hint;
    const value = configForm[field.key];

    if (field.type === 'bool') {
      return (
        <div key={field.key} title={hint}>
          <span className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
            {label}
          </span>
          <label className="flex h-[38px] cursor-pointer items-center justify-between gap-2 rounded-xl border border-border/80 bg-base/60 px-3.5 text-xs text-gray-200 transition-colors focus-within:border-accent/80 focus-within:shadow-[0_0_0_3px_rgb(var(--color-accent)/0.14)]">
            <span>{value ? 'Enabled' : 'Disabled'}</span>
            <input
              type="checkbox"
              checked={Boolean(value)}
              onChange={(e) => setConfigField(field.key, e.target.checked)}
              className="h-4 w-4 accent-accent"
              aria-label={label}
            />
          </label>
        </div>
      );
    }

    if (field.type === 'select') {
      return (
        <div key={field.key} title={hint}>
          <label
            htmlFor={`sim-config-${field.key}`}
            className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
          >
            {label}
          </label>
          <Select
            id={`sim-config-${field.key}`}
            value={typeof value === 'string' ? value : String(value ?? '')}
            onChange={(e) => setConfigField(field.key, e.target.value)}
          >
            {(field.options ?? []).map((option) => (
              <option key={option} value={option}>
                {SIZING_LABELS[option] ?? option}
              </option>
            ))}
          </Select>
        </div>
      );
    }

    return (
      <div key={field.key} title={hint}>
        <Input
          label={label}
          type="number"
          value={typeof value === 'string' ? value : String(value ?? '')}
          min={field.min}
          max={field.max}
          step={configFieldStep(field)}
          inputMode={configFieldStep(field) === '1' ? 'numeric' : 'decimal'}
          onChange={(e) => setConfigField(field.key, e.target.value)}
        />
      </div>
    );
  };

  const handleSubmit = async () => {
    const base = validateBaseInputs(
      { symbol, startDate, endDate, initialCapital },
      catalog.limits.max_initial_capital,
    );
    const nextErrors = [...base.errors];

    let splits = 5;
    if (mode === 'walk_forward') {
      const parsed = Number(nSplits.trim());
      if (!nSplits.trim() || !Number.isInteger(parsed) || parsed < 2 || parsed > 20) {
        nextErrors.push('Walk-forward splits must be a whole number between 2 and 20.');
      } else {
        splits = parsed;
      }
    }

    let config = null;
    if (mode === 'advanced') {
      const checked = validateConfigForm(catalog, configForm);
      if (checked.errors.length > 0) nextErrors.push(...checked.errors);
      else config = checked.config;
    }

    if (nextErrors.length > 0) {
      setErrors(nextErrors);
      return;
    }
    setErrors([]);

    const common = {
      symbol: base.symbol,
      strategy,
      start_date: startDate.trim(),
      ...(base.endDate ? { end_date: base.endDate } : {}),
      initial_capital: base.capital,
    };

    if (mode === 'advanced') {
      await onRun({
        mode: 'advanced',
        request: {
          ...common,
          ...(config ? { config } : {}),
          monte_carlo: monteCarlo,
        },
      });
    } else {
      await onRun({
        mode: 'walk_forward',
        request: { ...common, n_splits: splits },
      });
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="xl:col-span-8">
        <Card
          title="Simulator configuration"
          right={<SlidersHorizontal size={15} className="text-accent" aria-hidden="true" />}
        >
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void handleSubmit();
            }}
          >
            <div className="space-y-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2" role="group" aria-label="Evaluation mode">
                {(Object.keys(MODE_INFO) as Array<keyof typeof MODE_INFO>).map((id) => {
                  const info = MODE_INFO[id];
                  const active = mode === id;
                  return (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setMode(id)}
                      className={`rounded-xl border px-3 py-2.5 text-left transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                        active
                          ? 'border-accent/60 bg-accent/[0.08] shadow-[0_0_26px_-16px_rgb(var(--color-accent)/0.9)]'
                          : 'border-border/70 bg-base/30 hover:border-border hover:bg-elevated/40'
                      }`}
                    >
                      <span className={`block text-sm font-semibold ${active ? 'text-accent' : 'text-gray-200'}`}>
                        {info.label}
                      </span>
                      <span className="mt-0.5 block text-[11px] leading-snug text-gray-500">{info.short}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Input
                label="Symbol"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                placeholder="AAPL"
                maxLength={20}
                autoComplete="off"
                spellCheck={false}
              />
              <div className="sm:col-span-1 lg:col-span-1">
                <label
                  htmlFor="sim-strategy"
                  className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
                >
                  Strategy
                </label>
                <Select id="sim-strategy" value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                  {strategyOptions.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </Select>
              </div>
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

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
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
              {mode === 'advanced' ? (
                <label className="flex cursor-pointer items-end gap-2 rounded-xl border border-border/70 bg-base/30 px-3.5 py-2 text-xs text-gray-300 sm:col-span-1 lg:col-span-3">
                  <input
                    type="checkbox"
                    checked={monteCarlo}
                    onChange={(e) => setMonteCarlo(e.target.checked)}
                    className="mb-0.5 h-4 w-4 accent-accent"
                  />
                  <span className="leading-snug">
                    <span className="font-medium text-gray-200">Include Monte Carlo bootstrap</span>
                    <span className="block text-[11px] text-gray-500">
                      Deterministic seed · default {catalog.monte_carlo.default_paths.toLocaleString()} resampled return paths
                    </span>
                  </span>
                </label>
              ) : (
                <>
                  <Input
                    label="Walk-forward splits"
                    type="number"
                    min={2}
                    max={20}
                    step={1}
                    inputMode="numeric"
                    value={nSplits}
                    onChange={(e) => setNSplits(e.target.value)}
                  />
                  <div className="flex items-end sm:col-span-1 lg:col-span-3">
                    <p className="w-full rounded-xl border border-border/60 bg-base/30 px-3.5 py-2 text-[11px] leading-snug text-gray-500">
                      Needs at least 250 daily bars and {nSplits || '—'} chronological folds. Ensures enough bars per fold;
                      returns an explicit error if the window is too short.
                    </p>
                  </div>
                </>
              )}
            </div>

            {mode === 'advanced' ? (
              <>
                <div className="space-y-2.5 border-t border-border/50 pt-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                        Execution assumptions
                      </h3>
                      <p className="mt-0.5 text-[11px] text-gray-500">
                        {activePreset
                          ? activePreset.description
                          : 'Custom assumptions — edit any field below, or reset to catalog defaults.'}
                      </p>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => applyPreset(DEFAULT_CONFIG_PRESET)}
                    >
                      <RotateCcw size={12} aria-hidden="true" /> Reset defaults
                    </Button>
                  </div>
                  <div className="flex flex-wrap gap-1.5" role="group" aria-label="Assumption presets">
                    {CONFIG_PRESETS.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        aria-pressed={presetId === preset.id}
                        title={preset.description}
                        onClick={() => applyPreset(preset.id)}
                        className={`rounded-lg border px-2.5 py-1 font-mono text-[10px] font-medium uppercase tracking-wider transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                          presetId === preset.id
                            ? 'border-accent/60 bg-accent/10 text-accent'
                            : 'border-border/70 bg-base/30 text-gray-400 hover:border-border hover:text-gray-200'
                        }`}
                      >
                        {preset.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2.5">
                  {visibleGroups.map((group) => (
                    <section
                      key={group.id}
                      className="rounded-xl border border-border/60 bg-base/30 p-3"
                      aria-label={group.title}
                    >
                      <h3 className="mb-2.5 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                        {group.title}
                      </h3>
                      <div className="grid grid-cols-2 gap-x-3 gap-y-2.5 md:grid-cols-3">
                        {group.fields.map(renderConfigField)}
                      </div>
                    </section>
                  ))}
                </div>
              </>
            ) : (
              <div className="flex items-start gap-2 rounded-xl border border-border/60 bg-base/30 p-3 text-[11px] leading-relaxed text-gray-400">
                <Info size={14} className="mt-0.5 shrink-0 text-gray-500" aria-hidden="true" />
                <span>
                  Walk-forward uses the vectorized out-of-sample engine and chooses its signal threshold from training
                  folds only. Cost, exit, sizing and risk-control assumptions above apply to the event-driven simulator —
                  switch back to <span className="text-gray-300">Event-driven single run</span> to edit and apply them.
                </span>
              </div>
            )}

            {errors.length > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-warning/40 bg-warning/[0.07] px-3.5 py-2.5 text-xs text-warning"
              >
                <div className="mb-1 font-semibold">Check the configuration before running:</div>
                <ul className="list-inside list-disc space-y-0.5 leading-relaxed">
                  {errors.map((message, i) => (
                    <li key={`${message}-${i}`}>{message}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/50 pt-3.5">
              <p className="text-[11px] leading-relaxed text-gray-500">
                Running <span className="font-mono text-gray-300">{baseSymbol(symbol) || '—'}</span> ·{' '}
                <span className="font-mono text-gray-300">{strategy}</span> ·{' '}
                <span className="text-gray-300">{currentMode.label}</span>
                {mode === 'advanced' && (
                  <>
                    {' '}
                    · needs ≥ {catalog.limits.min_bars_advanced} daily bars
                  </>
                )}
              </p>
              <Button type="submit" loading={loading} className="min-w-[220px]">
                <Play size={15} aria-hidden="true" />
                {mode === 'advanced' ? 'Run event-driven backtest' : 'Run walk-forward analysis'}
              </Button>
            </div>
          </form>
        </Card>
      </div>

      <div className="space-y-4 xl:col-span-4">
        <Card
          title="How this run works"
          right={<Badge variant={mode === 'advanced' ? 'success' : 'info'}>{currentMode.label}</Badge>}
        >
          <div className="space-y-3">
            <div>
              <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">Strategy</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-gray-100">
                {selectedStrategy?.label ?? strategy}
              </div>
            </div>
            <ul className="space-y-2 text-xs leading-relaxed text-gray-400">
              {currentMode.bullets.map((bullet) => (
                <li key={bullet} className="flex gap-2">
                  <ShieldCheck size={13} className="mt-0.5 shrink-0 text-accent/80" aria-hidden="true" />
                  <span>{bullet}</span>
                </li>
              ))}
            </ul>
          </div>
        </Card>

        <Card title="Honest research notes" right={<Info size={14} className="text-gray-500" aria-hidden="true" />}>
          <p className="text-xs leading-relaxed text-gray-400">{catalog.disclaimer}</p>
          <p className="mt-2 text-[11px] leading-relaxed text-gray-500">
            The simulator uses daily OHLCV history from the configured market-data provider. If a symbol has not enough
            bars, the server rejects the run with an explicit error instead of fabricating a result. Paper trading and
            simulated backtests are not investment advice.
          </p>
        </Card>
      </div>
    </div>
  );
}

function baseSymbol(value: string): string {
  return value.trim().toUpperCase();
}
