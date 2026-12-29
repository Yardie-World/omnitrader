import type {
  BacktestCatalog,
  BacktestConfigValues,
  ConfigField,
  ConfigValue,
} from '../../types/backtest';

/**
 * Shared helpers for the Backtest Simulator, Strategy Lab and Optimizer.
 * Keeps labels, presets and validation identical across all three forms so
 * the same execution assumptions are sent no matter where a run starts.
 */

export interface ConfigFieldMeta {
  label: string;
  hint?: string;
}

export const CONFIG_FIELD_META: Record<string, ConfigFieldMeta> = {
  fee_bps: { label: 'Commission (bps)', hint: 'Per-side commission in basis points.' },
  slippage_bps: { label: 'Slippage (bps)', hint: 'Per-side slippage applied to every fill.' },
  spread_bps: { label: 'Half-spread (bps)', hint: 'Half the bid/ask spread paid per fill.' },
  impact_coef: {
    label: 'Impact coefficient',
    hint: 'Square-root market impact scaled by order size vs. bar dollar volume. 0 disables.',
  },
  max_participation_pct: {
    label: 'Max bar volume %',
    hint: '0 = off. Cap entry size at this share of bar dollar volume.',
  },
  stop_loss_pct: { label: 'Stop-loss %', hint: '0 = off. Intrabar stop measured from entry.' },
  trailing_stop_pct: {
    label: 'Trailing stop %',
    hint: '0 = off. Ratchets from the best price reached since entry.',
  },
  take_profit_pct: {
    label: 'Take-profit %',
    hint: '0 = off. Intrabar target; if a bar touches both stop and target, the stop fills first.',
  },
  time_stop_bars: { label: 'Time stop (bars)', hint: '0 = off. Close after this many bars.' },
  sizing: { label: 'Sizing model', hint: 'How position size is chosen on each entry.' },
  fixed_fraction_pct: { label: 'Fixed fraction %', hint: 'Share of equity deployed per entry.' },
  vol_target_pct: { label: 'Volatility target %', hint: 'Annualised volatility target for sizing.' },
  risk_per_trade_pct: { label: 'Risk per trade %', hint: 'Equity risked between entry and stop.' },
  kelly_fraction: { label: 'Kelly fraction', hint: 'Fraction of full Kelly to deploy (0–1).' },
  kelly_lookback: { label: 'Kelly lookback (bars)', hint: 'Trailing bars used for win-rate/payoff.' },
  max_position_pct: { label: 'Max position %', hint: 'Cap position notional as a share of equity.' },
  max_drawdown_pct: {
    label: 'Drawdown halt %',
    hint: '0 = off. Circuit breaker flattens the position and pauses trading.',
  },
  dd_pause_bars: { label: 'Halt pause (bars)', hint: 'Bars to sit out after a drawdown halt.' },
  cooldown_bars: { label: 'Cooldown (bars)', hint: 'Bars to wait after a stop-out before re-entry.' },
  long_only: { label: 'Long only', hint: 'Ignore short signals.' },
};

export const CONFIG_GROUPS: Array<{ id: string; title: string; keys: string[] }> = [
  {
    id: 'costs',
    title: 'Costs & execution',
    keys: ['fee_bps', 'slippage_bps', 'spread_bps', 'impact_coef', 'max_participation_pct'],
  },
  {
    id: 'exits',
    title: 'Exits',
    keys: ['stop_loss_pct', 'trailing_stop_pct', 'take_profit_pct', 'time_stop_bars'],
  },
  {
    id: 'sizing',
    title: 'Position sizing',
    keys: [
      'sizing',
      'fixed_fraction_pct',
      'vol_target_pct',
      'risk_per_trade_pct',
      'kelly_fraction',
      'kelly_lookback',
      'max_position_pct',
    ],
  },
  {
    id: 'risk',
    title: 'Risk controls',
    keys: ['max_drawdown_pct', 'dd_pause_bars', 'cooldown_bars', 'long_only'],
  },
];

export const INTEGER_CONFIG_KEYS = new Set([
  'time_stop_bars',
  'kelly_lookback',
  'dd_pause_bars',
  'cooldown_bars',
]);

export function fieldLabel(key: string): string {
  if (CONFIG_FIELD_META[key]?.label) return CONFIG_FIELD_META[key].label;
  return key
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

export type ConfigFormValues = Record<string, string | boolean>;

export interface ConfigPreset {
  id: string;
  label: string;
  description: string;
  overrides: Partial<Record<string, ConfigValue>>;
}

/**
 * Curated assumption presets. All values stay inside the backend's
 * CONFIG_BOUNDS; the catalog defaults remain the neutral baseline.
 */
export const CONFIG_PRESETS: ConfigPreset[] = [
  {
    id: 'defaults',
    label: 'Catalog defaults',
    description: 'Fixed 20% fraction, 1 bp fee + 1 bp slippage, no stops or circuit breaker.',
    overrides: {},
  },
  {
    id: 'conservative',
    label: 'Conservative',
    description:
      'Half-size entries, 5% stop-loss, 10% drawdown halt with pause, long-only, higher cost buffer.',
    overrides: {
      fee_bps: 2,
      slippage_bps: 3,
      spread_bps: 1,
      impact_coef: 0.15,
      max_participation_pct: 1,
      stop_loss_pct: 5,
      trailing_stop_pct: 0,
      take_profit_pct: 0,
      time_stop_bars: 0,
      sizing: 'fixed_fraction',
      fixed_fraction_pct: 10,
      max_position_pct: 50,
      max_drawdown_pct: 10,
      dd_pause_bars: 20,
      cooldown_bars: 3,
      long_only: true,
    },
  },
  {
    id: 'cost_aware',
    label: 'Cost-aware',
    description:
      'Volatility-targeted sizing, 8% stop-loss, 15% drawdown halt, tighter liquidity participation cap.',
    overrides: {
      fee_bps: 1,
      slippage_bps: 2,
      spread_bps: 1,
      impact_coef: 0.1,
      max_participation_pct: 2,
      stop_loss_pct: 8,
      trailing_stop_pct: 0,
      take_profit_pct: 0,
      time_stop_bars: 0,
      sizing: 'vol_target',
      vol_target_pct: 15,
      max_position_pct: 100,
      max_drawdown_pct: 15,
      dd_pause_bars: 15,
      cooldown_bars: 2,
      long_only: false,
    },
  },
  {
    id: 'aggressive',
    label: 'Aggressive',
    description:
      '35% entries, 12% stop-loss, 25% drawdown halt with short 10-bar pause, higher impact assumption.',
    overrides: {
      fee_bps: 1,
      slippage_bps: 2,
      spread_bps: 1,
      impact_coef: 0.25,
      max_participation_pct: 5,
      stop_loss_pct: 12,
      trailing_stop_pct: 0,
      take_profit_pct: 0,
      time_stop_bars: 0,
      sizing: 'fixed_fraction',
      fixed_fraction_pct: 35,
      max_position_pct: 100,
      max_drawdown_pct: 25,
      dd_pause_bars: 10,
      cooldown_bars: 1,
      long_only: false,
    },
  },
];

export const DEFAULT_CONFIG_PRESET = 'defaults';

/** Fill any missing defaults so the UI always sees every catalog field. */
export function defaultConfigValues(catalog: BacktestCatalog): BacktestConfigValues {
  const values: BacktestConfigValues = { ...catalog.config_defaults };
  for (const field of catalog.config_schema) {
    if (!(field.key in values)) values[field.key] = field.default;
  }
  return values;
}

/** Merge a curated preset over the catalog defaults, ignoring unknown keys. */
export function presetConfigValues(catalog: BacktestCatalog, presetId: string): BacktestConfigValues {
  const base = defaultConfigValues(catalog);
  const preset = CONFIG_PRESETS.find((p) => p.id === presetId) ?? CONFIG_PRESETS[0];
  for (const [key, value] of Object.entries(preset.overrides)) {
    if (value !== undefined && key in base) base[key] = value;
  }
  return base;
}

/** Convert numeric config values to strings for controlled text inputs. */
export function formFromConfigValues(catalog: BacktestCatalog, values: BacktestConfigValues): ConfigFormValues {
  const form: ConfigFormValues = {};
  for (const field of catalog.config_schema) {
    const value = values[field.key] ?? field.default;
    form[field.key] = field.type === 'bool' ? Boolean(value) : String(value);
  }
  return form;
}

/** Sizing-model-specific fields are only relevant for their own model. */
export function isConfigFieldVisible(key: string, form: ConfigFormValues): boolean {
  const sizing = typeof form.sizing === 'string' ? form.sizing : 'fixed_fraction';
  switch (key) {
    case 'fixed_fraction_pct':
      return sizing === 'fixed_fraction';
    case 'vol_target_pct':
      return sizing === 'vol_target';
    case 'risk_per_trade_pct':
      return sizing === 'risk_per_trade';
    case 'kelly_fraction':
    case 'kelly_lookback':
      return sizing === 'kelly';
    default:
      return true;
  }
}

export interface ConfigValidationResult {
  config: BacktestConfigValues | null;
  errors: string[];
}

/** Parse and range-check every catalog config field on submit. */
export function validateConfigForm(catalog: BacktestCatalog, form: ConfigFormValues): ConfigValidationResult {
  const config: BacktestConfigValues = {};
  const errors: string[] = [];

  for (const field of catalog.config_schema) {
    const raw = form[field.key];
    const label = fieldLabel(field.key);

    if (field.type === 'bool') {
      config[field.key] = Boolean(raw);
      continue;
    }
    if (field.type === 'select') {
      const value = typeof raw === 'string' ? raw : String(raw ?? '');
      if (!field.options?.includes(value)) {
        errors.push(`${label}: choose one of ${field.options?.join(', ') ?? 'the available options'}.`);
        continue;
      }
      config[field.key] = value;
      continue;
    }

    const text = typeof raw === 'string' ? raw.trim() : String(raw ?? '');
    if (text === '') {
      errors.push(`${label} is required.`);
      continue;
    }
    const num = Number(text);
    if (!Number.isFinite(num)) {
      errors.push(`${label} must be a number.`);
      continue;
    }
    if (typeof field.min === 'number' && num < field.min) {
      errors.push(`${label} must be at least ${field.min}.`);
      continue;
    }
    if (typeof field.max === 'number' && num > field.max) {
      errors.push(`${label} must be at most ${field.max}.`);
      continue;
    }
    if (INTEGER_CONFIG_KEYS.has(field.key) && !Number.isInteger(num)) {
      errors.push(`${label} must be a whole number.`);
      continue;
    }
    config[field.key] = num;
  }

  return { config: errors.length === 0 ? config : null, errors };
}

export function configFieldStep(field: ConfigField): string {
  if (INTEGER_CONFIG_KEYS.has(field.key)) return '1';
  return 'any';
}

// --------------------------------------------------------------------------- //
// Shared base-input validation (symbol, dates, capital)
// --------------------------------------------------------------------------- //

export const SYMBOL_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,19}$/;

export interface BaseInputValues {
  symbol: string;
  startDate: string;
  endDate: string;
  initialCapital: string;
}

export interface BaseValidationResult {
  errors: string[];
  symbol: string;
  capital: number;
  endDate: string | null;
}

function isIsoDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  return (
    parsed.getUTCFullYear() === year &&
    parsed.getUTCMonth() === month - 1 &&
    parsed.getUTCDate() === day
  );
}

export function validateBaseInputs(values: BaseInputValues, maxCapital: number): BaseValidationResult {
  const errors: string[] = [];
  const symbol = values.symbol.trim().toUpperCase();
  const startDate = values.startDate.trim();
  const endDate = values.endDate.trim();
  const capitalText = values.initialCapital.trim();

  if (!SYMBOL_RE.test(symbol)) {
    errors.push('Symbol must be 1–20 chars: letters, digits, . / = -');
  }

  if (!startDate) {
    errors.push('Start date is required (YYYY-MM-DD).');
  } else if (!isIsoDate(startDate)) {
    errors.push('Start date must be a valid YYYY-MM-DD date.');
  }

  let normalizedEnd: string | null = null;
  if (endDate) {
    if (!isIsoDate(endDate)) {
      errors.push('End date must be a valid YYYY-MM-DD date or left blank to use today.');
    } else {
      normalizedEnd = endDate;
      if (isIsoDate(startDate) && endDate < startDate) {
        errors.push('End date must be on or after the start date.');
      }
    }
  }

  const capital = Number(capitalText);
  if (!capitalText || !Number.isFinite(capital) || capital <= 0) {
    errors.push('Initial capital must be a number greater than 0.');
  } else if (capital > maxCapital) {
    errors.push(`Initial capital must be at most ${maxCapital.toLocaleString()}.`);
  }

  return { errors, symbol, capital, endDate: normalizedEnd };
}

export function formatCapital(value: number): string {
  return `$${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}
