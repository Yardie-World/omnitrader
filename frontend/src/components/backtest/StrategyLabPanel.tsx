import { useEffect, useMemo, useState } from 'react';
import { Beaker, Copy, Info, Play, Plus, Trash2 } from 'lucide-react';
import toast from 'react-hot-toast';
import type {
  AdvancedBacktestRequest,
  BacktestCatalog,
  IndicatorInfo,
  OperatorInfo,
  RuleConditionJson,
  RuleGroupJson,
  RulesetJson,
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

// --------------------------------------------------------------------------- //
// Draft model (stable ids for React keys)
// --------------------------------------------------------------------------- //

interface ConditionDraft {
  id: string;
  left: string;
  op: string;
  rightKind: 'indicator' | 'number';
  rightIndicator: string;
  rightNumber: string;
}

interface GroupDraft {
  id: string;
  mode: 'all' | 'any';
  conditions: ConditionDraft[];
}

let draftSeq = 0;
function nextDraftId(prefix: string): string {
  draftSeq += 1;
  return `${prefix}-${draftSeq}`;
}

function makeCondition(
  left: string,
  op: string,
  right: string | number,
  fallbackIndicator: string,
): ConditionDraft {
  const numeric = typeof right === 'number';
  return {
    id: nextDraftId('cond'),
    left,
    op,
    rightKind: numeric ? 'number' : 'indicator',
    rightIndicator: numeric ? fallbackIndicator : right,
    rightNumber: numeric ? String(right) : '',
  };
}

function makeGroup(
  mode: 'all' | 'any',
  conditions: Array<[string, string, string | number]>,
  fallbackIndicator: string,
): GroupDraft {
  return {
    id: nextDraftId('group'),
    mode,
    conditions: conditions.map(([left, op, right]) => makeCondition(left, op, right, fallbackIndicator)),
  };
}

// --------------------------------------------------------------------------- //
// Presets
// --------------------------------------------------------------------------- //

interface StrategyPreset {
  id: string;
  label: string;
  description: string;
  name: string;
  allowShort: boolean;
  longEntry: { mode: 'all' | 'any'; conditions: Array<[string, string, string | number]> };
  longExit: { mode: 'all' | 'any'; conditions: Array<[string, string, string | number]> };
  shortEntry?: { mode: 'all' | 'any'; conditions: Array<[string, string, string | number]> };
  shortExit?: { mode: 'all' | 'any'; conditions: Array<[string, string, string | number]> };
}

const DEFAULT_SHORT_ENTRY: Array<[string, string, string | number]> = [['rsi_14', 'gt', 70]];
const DEFAULT_SHORT_EXIT: Array<[string, string, string | number]> = [['rsi_14', 'lt', 50]];

const STRATEGY_PRESETS: StrategyPreset[] = [
  {
    id: 'rsi_pullback',
    label: 'RSI pullback in uptrend',
    description: 'Buy weakness while price is above its 200-bar trend; exit on RSI recovery or trend break.',
    name: 'RSI pullback in uptrend',
    allowShort: false,
    longEntry: {
      mode: 'all',
      conditions: [
        ['close', 'gt', 'sma_200'],
        ['rsi_14', 'lt', 35],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['rsi_14', 'gt', 60],
        ['close', 'cross_below', 'sma_50'],
      ],
    },
  },
  {
    id: 'golden_cross',
    label: 'Golden cross trend',
    description: 'Classic 50/200-bar moving-average crossover with the opposite cross as the exit.',
    name: 'Golden cross trend',
    allowShort: false,
    longEntry: { mode: 'all', conditions: [['sma_50', 'cross_above', 'sma_200']] },
    longExit: { mode: 'all', conditions: [['sma_50', 'cross_below', 'sma_200']] },
  },
  {
    id: 'macd_momentum',
    label: 'MACD momentum (long & short)',
    description: 'Trade MACD signal-line crosses in both directions.',
    name: 'MACD momentum — long & short',
    allowShort: true,
    longEntry: { mode: 'all', conditions: [['macd', 'cross_above', 'macd_signal']] },
    longExit: { mode: 'all', conditions: [['macd', 'cross_below', 'macd_signal']] },
    shortEntry: { mode: 'all', conditions: [['macd', 'cross_below', 'macd_signal']] },
    shortExit: { mode: 'all', conditions: [['macd', 'cross_above', 'macd_signal']] },
  },
  {
    id: 'bb_reversion',
    label: 'Bollinger reversion (long & short)',
    description: 'Fade closes outside the Bollinger bands and exit at the 20-bar mean.',
    name: 'Bollinger band reversion — long & short',
    allowShort: true,
    longEntry: { mode: 'all', conditions: [['close', 'cross_below', 'bb_lower']] },
    longExit: { mode: 'all', conditions: [['close', 'cross_above', 'sma_20']] },
    shortEntry: { mode: 'all', conditions: [['close', 'cross_above', 'bb_upper']] },
    shortExit: { mode: 'all', conditions: [['close', 'cross_below', 'sma_20']] },
  },
  {
    id: 'breakout_volume',
    label: 'Volume-confirmed breakout',
    description: 'Long above the 20-bar mean with positive 5-bar momentum and a volume surge.',
    name: 'Volume-confirmed breakout',
    allowShort: false,
    longEntry: {
      mode: 'all',
      conditions: [
        ['close', 'gt', 'sma_20'],
        ['roc_5', 'gt', 0.02],
        ['volume_z', 'gt', 0.5],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['close', 'cross_below', 'sma_20'],
        ['rsi_14', 'gt', 75],
      ],
    },
  },
  {
    id: 'supertrend_adx',
    label: 'Supertrend + ADX regime filter',
    description:
      'Follow the ATR Supertrend only when ADX confirms a real trend (ADX ≥ 20) and +DI/−DI agree. Exits when Supertrend flips or the trend dies.',
    name: 'Supertrend + ADX trend',
    allowShort: true,
    longEntry: {
      mode: 'all',
      conditions: [
        ['supertrend_dir', 'gt', 0],
        ['adx_14', 'gte', 20],
        ['plus_di_14', 'gt', 'minus_di_14'],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['supertrend_dir', 'lt', 0],
        ['adx_14', 'lt', 15],
      ],
    },
    shortEntry: {
      mode: 'all',
      conditions: [
        ['supertrend_dir', 'lt', 0],
        ['adx_14', 'gte', 20],
        ['minus_di_14', 'gt', 'plus_di_14'],
      ],
    },
    shortExit: {
      mode: 'any',
      conditions: [
        ['supertrend_dir', 'gt', 0],
        ['adx_14', 'lt', 15],
      ],
    },
  },
  {
    id: 'turtle_donchian',
    label: 'Turtle / Donchian breakout',
    description:
      'Classic channel breakout: enter when close clears the previous 20-bar high (or low for shorts); exit when close crosses back through the opposite prior 20-bar channel bound.',
    name: 'Donchian / Turtle breakout',
    allowShort: true,
    longEntry: {
      mode: 'all',
      conditions: [['close', 'cross_above', 'donchian_upper_20_prev']],
    },
    longExit: {
      mode: 'all',
      conditions: [['close', 'cross_below', 'donchian_lower_20_prev']],
    },
    shortEntry: {
      mode: 'all',
      conditions: [['close', 'cross_below', 'donchian_lower_20_prev']],
    },
    shortExit: {
      mode: 'all',
      conditions: [['close', 'cross_above', 'donchian_upper_20_prev']],
    },
  },
  {
    id: 'connors_rsi2',
    label: 'Connors RSI-2 pullback',
    description:
      'Buy short-term panic (RSI-2 < 10) only inside a 200-bar uptrend; exit on the first bounce above the 5-bar SMA or RSI-2 > 70. Long-only by design.',
    name: 'Connors RSI-2 pullback',
    allowShort: false,
    longEntry: {
      mode: 'all',
      conditions: [
        ['close', 'gt', 'sma_200'],
        ['rsi_2', 'lt', 10],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['close', 'cross_above', 'sma_5'],
        ['rsi_2', 'gt', 70],
      ],
    },
  },
  {
    id: 'macd_trend_filter',
    label: 'MACD crossover + 200-SMA filter',
    description:
      'Trade MACD signal crosses only in the direction of the 200-bar trend (longs above, shorts below) to cut range-bound whipsaws.',
    name: 'MACD + 200-SMA trend filter',
    allowShort: true,
    longEntry: {
      mode: 'all',
      conditions: [
        ['macd', 'cross_above', 'macd_signal'],
        ['close', 'gt', 'sma_200'],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['macd', 'cross_below', 'macd_signal'],
        ['close', 'cross_below', 'sma_200'],
      ],
    },
    shortEntry: {
      mode: 'all',
      conditions: [
        ['macd', 'cross_below', 'macd_signal'],
        ['close', 'lt', 'sma_200'],
      ],
    },
    shortExit: {
      mode: 'any',
      conditions: [
        ['macd', 'cross_above', 'macd_signal'],
        ['close', 'cross_above', 'sma_200'],
      ],
    },
  },
  {
    id: 'keltner_breakout_lab',
    label: 'Keltner channel breakout',
    description:
      'Enter on a close outside the Keltner channel (EMA-20 ± 2×ATR-10) in either direction and exit on the return to the EMA-20 midline.',
    name: 'Keltner channel breakout',
    allowShort: true,
    longEntry: { mode: 'all', conditions: [['close', 'cross_above', 'keltner_upper_20']] },
    longExit: { mode: 'all', conditions: [['close', 'cross_below', 'keltner_mid_20']] },
    shortEntry: { mode: 'all', conditions: [['close', 'cross_below', 'keltner_lower_20']] },
    shortExit: { mode: 'all', conditions: [['close', 'cross_above', 'keltner_mid_20']] },
  },
  {
    id: 'ts_momentum_adx',
    label: 'Time-series momentum + ADX',
    description:
      'Long when 60-bar momentum is positive, price is above the 200-bar SMA and ADX > 20; the mirror for shorts. Trend-following with a regime filter.',
    name: 'Time-series momentum + ADX',
    allowShort: true,
    longEntry: {
      mode: 'all',
      conditions: [
        ['mom_60', 'gt', 0],
        ['close', 'gt', 'sma_200'],
        ['adx_14', 'gt', 20],
      ],
    },
    longExit: {
      mode: 'any',
      conditions: [
        ['mom_60', 'lt', 0],
        ['close', 'cross_below', 'sma_200'],
      ],
    },
    shortEntry: {
      mode: 'all',
      conditions: [
        ['mom_60', 'lt', 0],
        ['close', 'lt', 'sma_200'],
        ['adx_14', 'gt', 20],
      ],
    },
    shortExit: {
      mode: 'any',
      conditions: [
        ['mom_60', 'gt', 0],
        ['close', 'cross_above', 'sma_200'],
      ],
    },
  },
];

function defaultRightIndicator(catalog: BacktestCatalog): string {
  return (
    catalog.rules.indicators.find((indicator) => indicator.key === 'sma_50')?.key ??
    catalog.rules.indicators[0]?.key ??
    'sma_50'
  );
}

function draftsFromPreset(preset: StrategyPreset, catalog: BacktestCatalog) {
  const fallbackRight = defaultRightIndicator(catalog);
  return {
    longEntry: makeGroup(preset.longEntry.mode, preset.longEntry.conditions, fallbackRight),
    longExit: makeGroup(preset.longExit.mode, preset.longExit.conditions, fallbackRight),
    shortEntry: makeGroup(
      preset.shortEntry?.mode ?? 'all',
      preset.shortEntry?.conditions ?? DEFAULT_SHORT_ENTRY,
      fallbackRight,
    ),
    shortExit: makeGroup(
      preset.shortExit?.mode ?? 'all',
      preset.shortExit?.conditions ?? DEFAULT_SHORT_EXIT,
      fallbackRight,
    ),
  };
}

// --------------------------------------------------------------------------- //
// Group editor
// --------------------------------------------------------------------------- //

const CONDITION_GRID =
  'grid grid-cols-1 gap-2 md:grid-cols-[minmax(0,1.15fr)_minmax(0,0.9fr)_minmax(0,0.8fr)_minmax(0,1.1fr)_auto] md:items-end';

interface GroupEditorProps {
  title: string;
  description: string;
  tone: 'long' | 'short';
  group: GroupDraft;
  indicators: IndicatorInfo[];
  indicatorGroups: Array<[string, IndicatorInfo[]]>;
  operators: OperatorInfo[];
  totalConditions: number;
  maxConditions: number;
  onChange: (group: GroupDraft) => void;
}

function GroupEditor({
  title,
  description,
  tone,
  group,
  indicators,
  indicatorGroups,
  operators,
  totalConditions,
  maxConditions,
  onChange,
}: GroupEditorProps) {
  const leftDefault = indicators.find((indicator) => indicator.key === 'close')?.key ?? indicators[0]?.key ?? 'close';
  const rightDefault =
    indicators.find((indicator) => indicator.key === 'sma_50')?.key ?? indicators[0]?.key ?? 'sma_50';
  const addDisabled = totalConditions >= maxConditions;
  const activeTone = tone === 'long' ? 'text-accent' : 'text-danger';
  const activePill = tone === 'long' ? 'bg-accent/15 text-accent' : 'bg-danger/15 text-danger';

  const updateCondition = (id: string, patch: Partial<ConditionDraft>) => {
    onChange({
      ...group,
      conditions: group.conditions.map((condition) =>
        condition.id === id ? { ...condition, ...patch } : condition,
      ),
    });
  };

  const removeCondition = (id: string) => {
    if (group.conditions.length <= 1) return;
    onChange({ ...group, conditions: group.conditions.filter((condition) => condition.id !== id) });
  };

  const addCondition = () => {
    if (addDisabled) return;
    onChange({
      ...group,
      conditions: [
        ...group.conditions,
        {
          id: nextDraftId('cond'),
          left: leftDefault,
          op: operators[0]?.key ?? 'gt',
          rightKind: 'indicator',
          rightIndicator: rightDefault,
          rightNumber: '',
        },
      ],
    });
  };

  const indicatorSelect = (
    value: string,
    onChangeValue: (value: string) => void,
    ariaLabel: string,
  ) => (
    <Select value={value} onChange={(e) => onChangeValue(e.target.value)} aria-label={ariaLabel}>
      {indicatorGroups.map(([category, items]) => (
        <optgroup key={category} label={category}>
          {items.map((indicator) => (
            <option key={indicator.key} value={indicator.key}>
              {indicator.label}
            </option>
          ))}
        </optgroup>
      ))}
    </Select>
  );

  return (
    <section
      className={`rounded-xl border p-3.5 ${
        tone === 'long' ? 'border-border/70 bg-base/30' : 'border-danger/25 bg-danger/[0.025]'
      }`}
      aria-label={title}
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className={`font-mono text-[11px] font-semibold uppercase tracking-[0.16em] ${activeTone}`}>
            {title}
          </h4>
          <p className="mt-0.5 text-[11px] leading-snug text-gray-500">{description}</p>
        </div>
        <div
          className="inline-flex rounded-lg border border-border/70 bg-base/60 p-0.5"
          role="group"
          aria-label={`${title} match mode`}
        >
          {(['all', 'any'] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={group.mode === mode}
              onClick={() => onChange({ ...group, mode })}
              className={`rounded-md px-2.5 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                group.mode === mode ? activePill : 'text-gray-500 hover:text-gray-300'
              }`}
            >
              {mode === 'all' ? 'All (AND)' : 'Any (OR)'}
            </button>
          ))}
        </div>
      </div>

      <div className={`${CONDITION_GRID} hidden pb-1 md:grid`} aria-hidden="true">
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">Indicator</span>
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">Operator</span>
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">Compare to</span>
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">Value</span>
        <span className="w-[34px]" />
      </div>

      <div className="space-y-2">
        {group.conditions.map((condition, index) => (
          <div
            key={condition.id}
            className={`${CONDITION_GRID} rounded-lg border border-border/50 bg-base/40 p-2.5 md:border-0 md:bg-transparent md:p-0`}
          >
            <div>
              <span className="mb-1 block font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500 md:hidden">
                Indicator
              </span>
              {indicatorSelect(
                condition.left,
                (value) => updateCondition(condition.id, { left: value }),
                `${title} condition ${index + 1} left indicator`,
              )}
            </div>
            <div>
              <span className="mb-1 block font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500 md:hidden">
                Operator
              </span>
              <Select
                value={condition.op}
                onChange={(e) => updateCondition(condition.id, { op: e.target.value })}
                aria-label={`${title} condition ${index + 1} operator`}
              >
                {operators.map((operator) => (
                  <option key={operator.key} value={operator.key}>
                    {operator.label}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <span className="mb-1 block font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500 md:hidden">
                Compare to
              </span>
              <Select
                value={condition.rightKind}
                onChange={(e) =>
                  updateCondition(condition.id, {
                    rightKind: e.target.value as 'indicator' | 'number',
                    rightIndicator: condition.rightIndicator || rightDefault,
                  })
                }
                aria-label={`${title} condition ${index + 1} right-hand side type`}
              >
                <option value="indicator">Indicator</option>
                <option value="number">Number</option>
              </Select>
            </div>
            <div>
              <span className="mb-1 block font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500 md:hidden">
                Value
              </span>
              {condition.rightKind === 'indicator' ? (
                indicatorSelect(
                  condition.rightIndicator || rightDefault,
                  (value) => updateCondition(condition.id, { rightIndicator: value }),
                  `${title} condition ${index + 1} right indicator`,
                )
              ) : (
                <Input
                  type="number"
                  step="any"
                  inputMode="decimal"
                  value={condition.rightNumber}
                  onChange={(e) => updateCondition(condition.id, { rightNumber: e.target.value })}
                  placeholder="e.g. 50"
                  aria-label={`${title} condition ${index + 1} numeric value`}
                />
              )}
            </div>
            <div className="flex md:justify-end">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-[38px] px-2.5 text-gray-500 hover:text-danger"
                disabled={group.conditions.length <= 1}
                onClick={() => removeCondition(condition.id)}
                aria-label={`Remove condition ${index + 1} from ${title}`}
                title={
                  group.conditions.length <= 1
                    ? 'A group needs at least one condition'
                    : 'Remove condition'
                }
              >
                <Trash2 size={14} aria-hidden="true" />
              </Button>
            </div>
          </div>
        ))}
      </div>

      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={addDisabled}
          onClick={addCondition}
          title={
            addDisabled
              ? `Maximum ${maxConditions} conditions across the whole ruleset`
              : 'Add another condition to this group'
          }
        >
          <Plus size={13} aria-hidden="true" /> Add condition
        </Button>
        <span className="font-mono text-[10px] text-gray-500">
          {group.mode === 'all'
            ? 'Every condition must be true'
            : 'At least one condition must be true'}
        </span>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Draft -> JSON conversion
// --------------------------------------------------------------------------- //

interface RulesetDraft {
  name: string;
  allowShort: boolean;
  longEntry: GroupDraft;
  longExit: GroupDraft;
  shortEntry: GroupDraft;
  shortExit: GroupDraft;
}

function groupToJson(group: GroupDraft, label: string, errors: string[]): RuleGroupJson | null {
  if (group.conditions.length === 0) {
    errors.push(`${label}: add at least one condition.`);
    return null;
  }
  const items: RuleConditionJson[] = [];
  let ok = true;
  group.conditions.forEach((condition, index) => {
    if (condition.rightKind === 'number') {
      const text = condition.rightNumber.trim();
      const value = Number(text);
      if (!text || !Number.isFinite(value)) {
        errors.push(`${label}, condition ${index + 1}: enter a finite number to compare against.`);
        ok = false;
        return;
      }
      items.push({ left: condition.left, op: condition.op, right: value });
    } else {
      items.push({
        left: condition.left,
        op: condition.op,
        right: condition.rightIndicator || condition.left,
      });
    }
  });
  if (!ok) return null;
  return group.mode === 'all' ? { all: items } : { any: items };
}

function buildRulesetJson(draft: RulesetDraft, errors: string[]): RulesetJson | null {
  const longEntry = groupToJson(draft.longEntry, 'Long entry', errors);
  const longExit = groupToJson(draft.longExit, 'Long exit', errors);
  if (!longEntry || !longExit) return null;

  const ruleset: RulesetJson = {
    ...(draft.name.trim() ? { name: draft.name.trim().slice(0, 120) } : {}),
    long_entry: longEntry,
    long_exit: longExit,
    allow_short: draft.allowShort,
  };

  if (draft.allowShort) {
    const shortEntry = groupToJson(draft.shortEntry, 'Short entry', errors);
    const shortExit = groupToJson(draft.shortExit, 'Short exit', errors);
    if (!shortEntry || !shortExit) return null;
    ruleset.short_entry = shortEntry;
    ruleset.short_exit = shortExit;
  }
  return ruleset;
}

function groupToPreview(group: GroupDraft): Record<string, unknown> {
  return {
    [group.mode]: group.conditions.map((condition) => {
      let right: unknown;
      if (condition.rightKind === 'indicator') {
        right = condition.rightIndicator || condition.left;
      } else {
        const text = condition.rightNumber.trim();
        right = text === '' ? null : Number.isFinite(Number(text)) ? Number(text) : text;
      }
      return { left: condition.left, op: condition.op, right };
    }),
  };
}

function rulesetPreview(draft: RulesetDraft): Record<string, unknown> {
  const preview: Record<string, unknown> = {
    ...(draft.name.trim() ? { name: draft.name.trim() } : {}),
    long_entry: groupToPreview(draft.longEntry),
    long_exit: groupToPreview(draft.longExit),
    allow_short: draft.allowShort,
  };
  if (draft.allowShort) {
    preview.short_entry = groupToPreview(draft.shortEntry);
    preview.short_exit = groupToPreview(draft.shortExit);
  }
  return preview;
}

// --------------------------------------------------------------------------- //
// Panel
// --------------------------------------------------------------------------- //

interface StrategyLabPanelProps {
  catalog: BacktestCatalog;
  onRun: (request: AdvancedBacktestRequest) => Promise<boolean | void> | boolean | void;
  loading?: boolean;
}

export default function StrategyLabPanel({ catalog, onRun, loading }: StrategyLabPanelProps) {
  const initialPreset = STRATEGY_PRESETS[0];
  const initialDrafts = useMemo(() => draftsFromPreset(initialPreset, catalog), [catalog]);

  const [presetId, setPresetId] = useState(initialPreset.id);
  const [name, setName] = useState(initialPreset.name);
  const [allowShort, setAllowShort] = useState(initialPreset.allowShort);
  const [longEntry, setLongEntry] = useState<GroupDraft>(initialDrafts.longEntry);
  const [longExit, setLongExit] = useState<GroupDraft>(initialDrafts.longExit);
  const [shortEntry, setShortEntry] = useState<GroupDraft>(initialDrafts.shortEntry);
  const [shortExit, setShortExit] = useState<GroupDraft>(initialDrafts.shortExit);

  const [symbol, setSymbol] = useState('AAPL');
  const [startDate, setStartDate] = useState('2020-01-01');
  const [endDate, setEndDate] = useState('');
  const [initialCapital, setInitialCapital] = useState('100000');
  const [configPresetId, setConfigPresetId] = useState(DEFAULT_CONFIG_PRESET);
  const [monteCarlo, setMonteCarlo] = useState(true);
  const [errors, setErrors] = useState<string[]>([]);

  const indicatorGroups = useMemo(() => {
    const grouped = new Map<string, IndicatorInfo[]>();
    for (const indicator of catalog.rules.indicators) {
      const bucket = grouped.get(indicator.category) ?? [];
      bucket.push(indicator);
      grouped.set(indicator.category, bucket);
    }
    return Array.from(grouped.entries());
  }, [catalog]);

  useEffect(() => {
    setErrors([]);
  }, [name, allowShort, longEntry, longExit, shortEntry, shortExit, symbol, startDate, endDate, initialCapital, configPresetId, monteCarlo]);

  const activeGroups = allowShort ? [longEntry, longExit, shortEntry, shortExit] : [longEntry, longExit];
  const totalConditions = activeGroups.reduce((sum, group) => sum + group.conditions.length, 0);

  const draft: RulesetDraft = { name, allowShort, longEntry, longExit, shortEntry, shortExit };
  const preview = useMemo(() => rulesetPreview(draft), [
    name,
    allowShort,
    longEntry,
    longExit,
    shortEntry,
    shortExit,
  ]);
  const previewText = useMemo(() => JSON.stringify(preview, null, 2), [preview]);
  const previewBytes = useMemo(() => new TextEncoder().encode(previewText).length, [previewText]);

  const markCustom = () => setPresetId('custom');
  const activePreset = STRATEGY_PRESETS.find((preset) => preset.id === presetId);
  const activeConfigPreset = CONFIG_PRESETS.find((preset) => preset.id === configPresetId);

  const loadPreset = (id: string) => {
    const preset = STRATEGY_PRESETS.find((item) => item.id === id);
    if (!preset) return;
    const drafts = draftsFromPreset(preset, catalog);
    setPresetId(preset.id);
    setName(preset.name);
    setAllowShort(preset.allowShort);
    setLongEntry(drafts.longEntry);
    setLongExit(drafts.longExit);
    setShortEntry(drafts.shortEntry);
    setShortExit(drafts.shortExit);
  };

  const copyJson = async () => {
    try {
      if (!navigator.clipboard) throw new Error('Clipboard unavailable');
      await navigator.clipboard.writeText(previewText);
      toast.success('Ruleset JSON copied');
    } catch {
      toast.error('Could not copy to clipboard');
    }
  };

  const handleRun = async () => {
    const nextErrors: string[] = [];
    const base = validateBaseInputs(
      { symbol, startDate, endDate, initialCapital },
      catalog.limits.max_initial_capital,
    );
    nextErrors.push(...base.errors);

    if (totalConditions > catalog.rules.max_conditions) {
      nextErrors.push(
        `A ruleset may contain at most ${catalog.rules.max_conditions} conditions (currently ${totalConditions}).`,
      );
    }

    const ruleset = buildRulesetJson(draft, nextErrors);
    if (ruleset) {
      const bytes = new TextEncoder().encode(JSON.stringify(ruleset)).length;
      if (bytes > catalog.rules.max_bytes) {
        nextErrors.push(
          `Ruleset JSON is ${bytes} bytes, above the ${catalog.rules.max_bytes}-byte server limit.`,
        );
      }
    }

    if (nextErrors.length > 0 || !ruleset) {
      setErrors(nextErrors);
      return;
    }
    setErrors([]);

    await onRun({
      symbol: base.symbol,
      strategy: 'rules',
      start_date: startDate.trim(),
      ...(base.endDate ? { end_date: base.endDate } : {}),
      initial_capital: base.capital,
      rules: ruleset,
      config: presetConfigValues(catalog, configPresetId),
      monte_carlo: monteCarlo,
    });
  };

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <div className="space-y-4 xl:col-span-8">
        <Card
          title="Strategy Lab — rule builder"
          right={
            <Badge variant="success">
              <Beaker size={11} aria-hidden="true" /> Declarative rules · no code execution
            </Badge>
          }
        >
          <div className="space-y-4">
            <div>
              <div className="mb-1.5 font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
                Start from a preset
              </div>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Ruleset presets">
                {STRATEGY_PRESETS.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    aria-pressed={presetId === preset.id}
                    title={preset.description}
                    onClick={() => loadPreset(preset.id)}
                    className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                      presetId === preset.id
                        ? 'border-accent/60 bg-accent/10 text-accent'
                        : 'border-border/70 bg-base/30 text-gray-400 hover:border-border hover:text-gray-200'
                    }`}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
              <p className="mt-1.5 text-[11px] leading-snug text-gray-500">
                {activePreset ? activePreset.description : 'Custom ruleset — edit any condition below.'}
              </p>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Input
                label="Ruleset name"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  markCustom();
                }}
                placeholder="My strategy rules"
                maxLength={120}
              />
              <div>
                <span className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
                  Short side
                </span>
                <label className="flex h-[38px] cursor-pointer items-center justify-between gap-2 rounded-xl border border-border/80 bg-base/60 px-3.5 text-xs text-gray-200 transition-colors focus-within:border-accent/80 focus-within:shadow-[0_0_0_3px_rgb(var(--color-accent)/0.14)]">
                  <span>{allowShort ? 'Enabled — short entry & exit active' : 'Disabled — long-only ruleset'}</span>
                  <input
                    type="checkbox"
                    checked={allowShort}
                    onChange={(e) => {
                      setAllowShort(e.target.checked);
                      markCustom();
                    }}
                    className="h-4 w-4 accent-accent"
                    aria-label="Enable short side"
                  />
                </label>
              </div>
            </div>

            <GroupEditor
              title="Long entry"
              description="Conditions that open a long position."
              tone="long"
              group={longEntry}
              indicators={catalog.rules.indicators}
              indicatorGroups={indicatorGroups}
              operators={catalog.rules.operators}
              totalConditions={totalConditions}
              maxConditions={catalog.rules.max_conditions}
              onChange={(group) => {
                setLongEntry(group);
                markCustom();
              }}
            />

            <GroupEditor
              title="Long exit"
              description="Conditions that close an open long position."
              tone="long"
              group={longExit}
              indicators={catalog.rules.indicators}
              indicatorGroups={indicatorGroups}
              operators={catalog.rules.operators}
              totalConditions={totalConditions}
              maxConditions={catalog.rules.max_conditions}
              onChange={(group) => {
                setLongExit(group);
                markCustom();
              }}
            />

            {allowShort && (
              <>
                <div className="border-t border-border/50 pt-3">
                  <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-gray-400">
                    Short side
                  </h3>
                  <p className="mt-0.5 text-[11px] text-gray-500">
                    Short rules require an explicit exit; the engine is long/short unless risk controls override it.
                  </p>
                </div>
                <GroupEditor
                  title="Short entry"
                  description="Conditions that open a short position."
                  tone="short"
                  group={shortEntry}
                  indicators={catalog.rules.indicators}
                  indicatorGroups={indicatorGroups}
                  operators={catalog.rules.operators}
                  totalConditions={totalConditions}
                  maxConditions={catalog.rules.max_conditions}
                  onChange={(group) => {
                    setShortEntry(group);
                    markCustom();
                  }}
                />
                <GroupEditor
                  title="Short exit"
                  description="Conditions that close an open short position."
                  tone="short"
                  group={shortExit}
                  indicators={catalog.rules.indicators}
                  indicatorGroups={indicatorGroups}
                  operators={catalog.rules.operators}
                  totalConditions={totalConditions}
                  maxConditions={catalog.rules.max_conditions}
                  onChange={(group) => {
                    setShortExit(group);
                    markCustom();
                  }}
                />
              </>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/50 pt-3 text-[11px] text-gray-500">
              <span>
                {totalConditions} / {catalog.rules.max_conditions} conditions ·{' '}
                {allowShort ? '4 groups' : '2 groups'} · flat AND/OR groups
              </span>
              <span className="font-mono">
                JSON {previewBytes.toLocaleString()} / {catalog.rules.max_bytes.toLocaleString()} bytes
              </span>
            </div>
          </div>
        </Card>
      </div>

      <div className="space-y-4 xl:col-span-4">
        <Card
          title="Run settings"
          right={<Badge variant="info">{formatCapital(Number(initialCapital) || 0)}</Badge>}
        >
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              void handleRun();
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
                  htmlFor="lab-strategy"
                  className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
                >
                  Engine strategy
                </label>
                <Select id="lab-strategy" value="rules" disabled>
                  <option value="rules">Custom rules (Strategy Lab)</option>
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
                htmlFor="lab-config-preset"
                className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
              >
                Execution assumptions
              </label>
              <Select
                id="lab-config-preset"
                value={configPresetId}
                onChange={(e) => setConfigPresetId(e.target.value)}
              >
                {CONFIG_PRESETS.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.label}
                  </option>
                ))}
              </Select>
              <p className="mt-1.5 text-[11px] leading-relaxed text-gray-500">
                {activeConfigPreset?.description ?? 'Curated execution assumptions applied to the event-driven engine.'}
              </p>
            </div>

            <label className="flex cursor-pointer items-start gap-2 rounded-xl border border-border/70 bg-base/30 px-3.5 py-2.5 text-xs text-gray-300">
              <input
                type="checkbox"
                checked={monteCarlo}
                onChange={(e) => setMonteCarlo(e.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 accent-accent"
              />
              <span className="leading-snug">
                <span className="font-medium text-gray-200">Include Monte Carlo bootstrap</span>
                <span className="block text-[11px] text-gray-500">
                  Deterministic seed · {catalog.monte_carlo.default_paths.toLocaleString()} resampled paths
                </span>
              </span>
            </label>

            {errors.length > 0 && (
              <div
                role="alert"
                className="rounded-xl border border-warning/40 bg-warning/[0.07] px-3.5 py-2.5 text-xs text-warning"
              >
                <div className="mb-1 font-semibold">Fix these before running:</div>
                <ul className="list-inside list-disc space-y-0.5 leading-relaxed">
                  {errors.map((message, i) => (
                    <li key={`${message}-${i}`}>{message}</li>
                  ))}
                </ul>
              </div>
            )}

            <Button type="submit" className="w-full" loading={loading}>
              <Play size={15} aria-hidden="true" /> Run ruleset
            </Button>

            <p className="text-[11px] leading-relaxed text-gray-500">
              Rules observe bar-close values and execute at the next bar open — no look-ahead. Indicators are causal;
              needs ≥ {catalog.limits.min_bars_advanced} daily bars. Results are hypothetical and not investment advice.
            </p>
          </form>
        </Card>

        <Card
          title="Ruleset JSON"
          right={
            <Button type="button" variant="ghost" size="sm" onClick={() => void copyJson()}>
              <Copy size={12} aria-hidden="true" /> Copy
            </Button>
          }
        >
          <pre className="max-h-72 overflow-auto rounded-lg border border-border/60 bg-base/50 p-3 font-mono text-[11px] leading-relaxed text-gray-300">
            {previewText}
          </pre>
          <p className="mt-2 flex items-start gap-1.5 text-[11px] leading-snug text-gray-500">
            <Info size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>
              This exact JSON is validated server-side before any market data is fetched. Only the rule DSL is accepted —
              no Python or JavaScript is evaluated.
            </span>
          </p>
        </Card>
      </div>
    </div>
  );
}
